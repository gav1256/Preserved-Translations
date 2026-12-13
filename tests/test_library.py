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


@needs_tesseract
def test_full_pipeline_with_local_model(tmp_path, package, fake_llm):
    url, requests = fake_llm
    b = Library(tmp_path / "lib").import_path(package)
    jobs.extract_book(b)
    layout = json.loads((b.work / "layout" / "p001.json").read_text())
    assert layout["gutter"] == 0 and layout["extractor"] == 3
    assert any(s["kind"] == "text" for s in layout["segments"])
    missing = jobs.translate_book(b, "ollama", model="fake-model", base_url=url)
    assert missing == [] and len(requests) >= 2
    assert all(isinstance(m["content"], str) for r in requests for m in r["messages"])
    pdf = jobs.render_book(b)
    assert pdf.exists() and pdf.stat().st_size > 10000
    st = b.status()
    assert (st["extracted"], st["translated"], st["rendered"]) == (2, 2, 2)


def test_provider_registry(monkeypatch):
    p = get_provider("lmstudio", model="m")
    assert p.llm.b.base_url == "http://localhost:1234/v1" and hasattr(p, "complete")
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="no API key"):
        get_provider("xai", model="grok-4")


def _images(folder, names, start=1):
    from .conftest import make_page
    folder.mkdir(parents=True, exist_ok=True)
    for i, n in enumerate(names, start):
        make_page(folder / n, i)
    return [folder / n for n in names]


def test_several_images_are_one_book_in_natural_order(tmp_path):
    files = _images(tmp_path / "Shaarei Orah", ["page10.jpg", "page2.png", "page1.png"])
    lib = Library(tmp_path / "lib")
    books = lib.import_any(files)
    assert len(books) == 1
    b = books[0]
    assert b.info["title"] == "Shaarei Orah"
    assert b.info["page_sources"] == ["page1.png", "page2.png", "page10.jpg"]
    assert len(b.inputs()) == 3


def test_same_names_from_two_folders_are_kept(tmp_path):
    a = _images(tmp_path / "a", ["1.png"])
    c = _images(tmp_path / "c", ["1.png"], start=2)      # another page, same file name
    b = Library(tmp_path / "lib").import_any(a + c)[0]
    assert len(b.inputs()) == 2
    d = _images(tmp_path / "d", ["1.png"])                # the same picture again: left out
    b = Library(tmp_path / "lib").import_any(a + d)[0]
    assert len(b.inputs()) == 1 and len(b.info["dropped_copies"]) == 1


def test_folder_of_book_folders(tmp_path, package):
    shelf = tmp_path / "VFlat_Scans"
    _images(shelf / "Book 2", ["IMG_2.jpg", "IMG_10.jpg"])
    _images(shelf / "Book 10", ["1.png"])
    _images(shelf / "Book 1" / "scans", ["1.png"])          # pages one folder down
    (shelf / "empty").mkdir()
    (shelf / "test-book.zip").write_bytes(package.read_bytes())
    lib = Library(tmp_path / "lib")
    books = lib.import_any([shelf])
    assert [b.info["title"] for b in books] == ["Book 1", "Book 2", "Book 10", "Test Book"]
    assert books[1].info["page_sources"] == ["IMG_2.jpg", "IMG_10.jpg"]


def test_one_book_folder_stays_one_book(tmp_path):
    folder = tmp_path / "My Sefer"
    _images(folder, ["2.png", "1.png"])
    _images(folder / "extra", ["3.png"])      # images of its own: the folder is one book
    books = Library(tmp_path / "lib").import_any([folder])
    assert len(books) == 1 and books[0].info["title"] == "My Sefer"


def test_dropping_several_folders_makes_a_book_each(tmp_path):
    a = tmp_path / "Alpha"
    b = tmp_path / "Beta"
    _images(a, ["1.png"])
    _images(b, ["1.png", "2.png"])
    (tmp_path / "Broken").mkdir()
    (tmp_path / "Broken" / "notes.txt").write_text("x")
    problems = []
    books = Library(tmp_path / "lib").import_any([a, b, tmp_path / "Broken"], errors=problems)
    assert [x.info["title"] for x in books] == ["Alpha", "Beta"]
    assert [len(x.inputs()) for x in books] == [1, 2]
    assert len(problems) == 1 and problems[0].startswith("Broken")
