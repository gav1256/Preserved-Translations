"""Every kind of book is read through the engine's one entry
(sefer_ocr.extract.read_book): a scanner app's single pages too."""
import json

from sefer_ocr import extract as ex

from preserved_translations import jobs
from preserved_translations.desktop.settings import Settings
from preserved_translations.library import Library

from .conftest import make_page, needs_tesseract


def _calls(monkeypatch):
    calls = []

    def read_book(inputs, work, dpi=150, langs="eng+heb", **kw):
        calls.append({"inputs": [p.name for p in inputs], "dpi": dpi, **kw})
        return []
    monkeypatch.setattr(ex, "read_book", read_book)
    monkeypatch.setattr(jobs, "check_pages", lambda book, quiet=False: {})
    monkeypatch.setattr(jobs, "english_reader", lambda: "tesseract")
    # the books' language is not what these tests are about: without
    # tesseract (Windows CI) a photo's script cannot be detected
    monkeypatch.setattr(jobs, "detect_script", lambda book, *a, **k: None)
    monkeypatch.setattr(jobs, "languages", lambda book: ("Hebrew", "English"))
    return calls


def test_single_pages_and_photos_use_the_same_engine_entry(tmp_path, package, monkeypatch):
    calls = _calls(monkeypatch)
    monkeypatch.setattr(jobs, "page_workers", lambda: 1)
    lib = Library(tmp_path / "lib")
    single = lib.import_path(package)                       # a Sefer Scanner package: flat single pages
    photo = tmp_path / "photo.png"
    make_page(photo, 1)
    photos = lib.import_files([photo])                      # loose photos: may be spreads
    jobs._extract(single, None, "eng+heb", None)
    jobs._extract(photos, None, "eng+heb", None)
    a, b = calls
    assert a["single_pages"] is True and b["single_pages"] is False
    assert a["inputs"] == ["p001.png", "p002.png"] and a["workers"] == b["workers"] == 1
    # the same options but for that one
    assert {k: v for k, v in a.items() if k not in ("single_pages", "inputs", "dpi")} == \
           {k: v for k, v in b.items() if k not in ("single_pages", "inputs", "dpi")}


def test_pages_read_at_once_is_a_setting_and_one_by_default(tmp_path, package, monkeypatch, capsys):
    st = Settings(tmp_path / "settings.json")
    assert st.page_workers == 1
    for raw, want in ((3, 3), ("2", 2), (0, 1), (-4, 1), (99, Settings.MAX_PAGE_WORKERS), ("many", 1), (None, 1)):
        st.data["page_workers"] = raw
        assert st.page_workers == want
    calls = _calls(monkeypatch)
    monkeypatch.setattr(jobs, "page_workers", lambda: 3)
    book = Library(tmp_path / "lib").import_path(package)
    jobs._extract(book, None, "eng+heb", None)
    assert calls[0]["workers"] == 3
    # pages read in other processes do not write to the log: the count is shown instead
    calls[0]["progress"](2, 5, "p002.png")
    assert "read 2 of 5 pages (p002.png)" in capsys.readouterr().out
    # the caller's own count, and its own number of workers, win
    mine = lambda done, total, name: None   # noqa: E731
    jobs._extract(book, None, "eng+heb", None, progress=mine, workers=1)
    assert calls[1]["workers"] == 1 and calls[1]["progress"] is mine


@needs_tesseract
def test_single_pages_added_later_are_read_alone(tmp_path, package, monkeypatch):
    monkeypatch.setattr(jobs, "page_workers", lambda: 1)
    book = Library(tmp_path / "lib").import_path(package)
    seen = []
    jobs.extract_book(book, english_ocr="tesseract", progress=lambda *a: seen.append(a))
    assert seen == [(1, 2, "p001.png"), (2, 2, "p002.png")]
    def read(k):
        return json.loads((book.work / "layout" / f"{k}.json").read_text(encoding="utf-8"))
    first = {k: read(k)["segments"] for k in ("p001", "p002")}
    lay = read("p001")
    assert lay["gutter"] == 0 and lay["curl"] == [] and lay["extractor"] == 3     # not split, not straightened
    new = tmp_path / "new.png"
    make_page(new, 3)
    key, = book.add_pages("p002", [new])
    del seen[:]
    jobs.extract_book(book, english_ocr="tesseract", progress=lambda *a: seen.append(a))
    assert seen == [(1, 1, f"{key}.png")]                                          # only the new page is read
    assert read(key)["segments"]
    for k, segs in first.items():
        assert read(k)["segments"] == segs                                         # (the check adds page numbers)
