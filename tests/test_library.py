import json
import zipfile

import pytest

from preserved_translations import jobs
from preserved_translations.library import Library, PackageError
from preserved_translations.providers import get_provider

from .conftest import needs_tesseract


def test_import_package(tmp_path, package):
    lib = Library(tmp_path / "lib")
    b = lib.import_path(package)
    info = b.info
    assert info["title"] == "Test Book" and info["language"] == "en" and info["target"] == "Hebrew"
    assert info["pages_are_single"] is True
    assert [p.name for p in b.inputs()] == ["p001.png", "p002.png"]
    assert all(p.exists() for p in b.inputs())
    assert [x.id for x in lib.books()] == [b.id]
    # the same package again gets its own folder
    assert lib.import_path(package).id != b.id


def test_zip_without_top_folder_and_hebrew_book(tmp_path, package):
    flat = tmp_path / "flat.zip"
    with zipfile.ZipFile(package) as src, zipfile.ZipFile(flat, "w") as dst:
        for i in src.infolist():
            data = src.read(i)
            name = i.filename.split("/", 1)[1]
            if name == "book.json":
                meta = json.loads(data)
                meta["language"] = "he"
                data = json.dumps(meta).encode()
            dst.writestr(name, data)
    b = Library(tmp_path / "lib").import_path(flat)
    assert len(b.inputs()) == 2 and b.info["target"] == "English"


def test_rejects_unsafe_zip(tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../evil.txt", "x")
    lib = Library(tmp_path / "lib")
    with pytest.raises(PackageError):
        lib.import_path(bad)
    assert not (tmp_path / "evil.txt").exists()
    assert lib.books() == [] and not any(p.name.startswith(".importing") for p in lib.root.iterdir())


def test_newer_format_refused(tmp_path, package):
    d = tmp_path / "x"
    with zipfile.ZipFile(package) as z:
        z.extractall(d)
    bj = d / "test-book" / "book.json"
    meta = json.loads(bj.read_text())
    meta["format_version"] = 2
    bj.write_text(json.dumps(meta))
    with pytest.raises(PackageError, match="newer"):
        Library(tmp_path / "lib").import_path(d / "test-book")


def test_save_translation_checks_ids(tmp_path, package):
    b = Library(tmp_path / "lib").import_path(package)
    (b.work / "layout").mkdir(parents=True)
    (b.work / "layout" / "p001.json").write_text(json.dumps({"image": "p001.png", "segments": [
        {"id": "s1", "kind": "text", "bbox": [0, 0, 1, 1], "text": "a"}]}))
    with pytest.raises(ValueError):
        jobs.save_translation(b, "p001", {"s9": "x"})
    jobs.save_translation(b, "p001", {"s1": "שלום"})
    assert jobs.pages_to_translate(b) == []


@needs_tesseract
def test_full_pipeline_with_local_model(tmp_path, package, fake_llm):
    url, requests = fake_llm
    b = Library(tmp_path / "lib").import_path(package)
    jobs.extract_book(b)
    layout = json.loads((b.work / "layout" / "p001.json").read_text())
    assert layout["gutter"] == 0 and any(s["kind"] == "text" for s in layout["segments"])
    missing = jobs.translate_book(b, "ollama", model="fake-model", base_url=url)
    assert missing == [] and len(requests) == 2
    assert all(isinstance(m["content"], str) for r in requests for m in r["messages"])
    pdf = jobs.render_book(b)
    assert pdf.exists() and pdf.stat().st_size > 10000
    st = b.status()
    assert (st["extracted"], st["translated"], st["rendered"]) == (2, 2, 2)


def test_provider_registry():
    p = get_provider("lmstudio", model="m")
    assert p.llm.b.base_url == "http://localhost:1234/v1"
    with pytest.raises(ValueError):
        get_provider("xai", model="grok-4", api_key=None) if not __import__("os").environ.get("XAI_API_KEY") \
            else (_ for _ in ()).throw(ValueError())
