"""Fixes from the first Linux try-out: a new PDF's languages and page count
at import, tesseract's own error in the setup check, the reason a read_pages
batch failed, the packaged app's environment for child programs and SSL."""
import os
import sys

import pytest

from preserved_translations import jobs, library, native, scripts
from preserved_translations.library import Library


def _pdf(path, pages):
    import fitz
    doc = fitz.open()
    for _ in range(pages):
        doc.new_page()
    doc.save(path)


@pytest.mark.detect_at_import
def test_new_pdf_has_its_page_count_and_languages_at_import(tmp_path, monkeypatch):
    pdf = tmp_path / "sefer.pdf"
    _pdf(pdf, 5)
    monkeypatch.setattr(jobs, "find_tesseract", lambda extra=None: "/usr/bin/tesseract")
    monkeypatch.setattr(scripts, "detect", lambda inputs: {"script": "hebrew", "why": "test"})
    b = Library(tmp_path / "lib").import_any([pdf])[0]
    st = b.status()
    assert st["pages"] == 5 and st["extracted"] == 0
    assert (st["from"], st["target"]) == ("Hebrew", "English")
    assert jobs.languages(b) == ("Hebrew", "English")


@pytest.mark.detect_at_import
def test_no_tesseract_yet_leaves_detection_to_the_reading_step(tmp_path, monkeypatch):
    pdf = tmp_path / "book.pdf"
    _pdf(pdf, 2)
    monkeypatch.setattr(jobs, "find_tesseract", lambda extra=None: None)
    monkeypatch.setattr(scripts, "detect", lambda inputs: pytest.fail("needs tesseract"))
    b = Library(tmp_path / "lib").import_any([pdf])[0]
    assert b.info.get("script_detected") is None and b.status()["pages"] == 2


def test_setup_check_shows_why_tesseract_did_not_start(tmp_path, monkeypatch):
    fake = tmp_path / "tesseract"
    fake.write_text("#!/bin/sh\necho \"tesseract: /x/libstdc++.so.6: version 'GLIBCXX_3.4.32' not found\" >&2\n"
                    "exit 1\n")
    fake.chmod(0o755)
    if sys.platform == "win32":
        pytest.skip("a shell script stands in for tesseract")
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))   # find_tesseract adds the fake's folder
    problems = jobs.check_setup(str(fake))
    t = [p for p in problems if "Tesseract" in p]
    assert len(t) == 1 and "GLIBCXX_3.4.32" in t[0] and "has no" not in t[0]


def test_packaged_app_gives_child_programs_the_original_library_path(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/daflingo/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/local/lib")
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "x.pem"))
    (tmp_path / "x.pem").write_text("")
    native.fix_frozen_env()
    assert os.environ["LD_LIBRARY_PATH"] == "/usr/local/lib"
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/daflingo/_internal")
    native.fix_frozen_env()
    assert "LD_LIBRARY_PATH" not in os.environ


def test_packaged_app_finds_certificates(monkeypatch, tmp_path):
    import ssl
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", os.environ.get("LD_LIBRARY_PATH", ""))
    # the bundled OpenSSL's own folder does not exist (Arch, Fedora)
    monkeypatch.setattr(ssl, "get_default_verify_paths",
                        lambda: ssl.DefaultVerifyPaths(None, None, "", "", "", "/usr/lib/ssl/certs"))
    bundle = tmp_path / "ca.pem"
    bundle.write_text("x")
    monkeypatch.setattr(native, "CA_BUNDLES", [str(tmp_path / "missing.pem"), str(bundle)])
    native.fix_frozen_env()
    assert os.environ["SSL_CERT_FILE"] == str(bundle)
    monkeypatch.delenv("SSL_CERT_FILE")
    monkeypatch.setattr(native, "CA_BUNDLES", [])
    native.fix_frozen_env()
    import certifi
    assert os.environ["SSL_CERT_FILE"] == certifi.where()


def test_read_pages_failure_says_why(tmp_path, monkeypatch, package):
    from preserved_translations import mcp_server
    lib = Library(tmp_path / "lib")
    b = lib.import_path(package)
    monkeypatch.setattr(jobs, "check_setup", lambda *a, **k: [])

    def boom(book, progress=None):
        print("read 1 of 3 pages (p001)")
        raise KeyError("p002")
    monkeypatch.setattr(jobs, "extract_book", boom)
    server = mcp_server.build(lib)
    tool = server._tool_manager.get_tool("read_pages") if hasattr(server, "_tool_manager") else None
    fn = tool.fn if tool else None
    if fn is None:
        pytest.skip("this mcp version keeps its tools elsewhere")
    with pytest.raises(mcp_server.ToolError) as e:
        fn(b.id)
    msg = str(e.value)
    assert "KeyError" in msg and "p002" in msg and "read 1 of 3 pages" in msg and "0 of" in msg
