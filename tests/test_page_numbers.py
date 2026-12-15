"""The first check of a book's pages: page numbers read from the pictures
page by page with progress, kept by the picture's stamp (a layout changed by
a fix does not make the number be read again), in the window as a background
job with Stop, and in the chat tools a part at a time."""
import json
import os
import time

import pytest
from PIL import Image

from preserved_translations import jobs
from preserved_translations.library import Library

from .conftest import needs_tesseract
from .test_app_window import window  # noqa: F401  (the desktop window, offscreen)


def _book(tmp_path, n=3, spread_at=None):
    lib = Library(tmp_path / "lib")
    root = lib.root / "b"
    (root / "work" / "layout").mkdir(parents=True)
    (root / "work" / "pages").mkdir()
    (root / "book.json").write_text(json.dumps({"title": "B", "language": "he"}), encoding="utf-8")
    for i in range(1, n + 1):
        key = f"p{i:03d}"
        lay = {"image": f"{key}.png", "size": [400, 600], "direction": "rtl", "segments": [], "streams": []}
        if i == spread_at:
            lay["size"], lay["gutter"] = [800, 600], 400
        (root / "work" / "layout" / f"{key}.json").write_text(json.dumps(lay), encoding="utf-8")
        Image.new("L", tuple(lay["size"]), i).save(root / "work" / "pages" / f"{key}.png")
    return lib, lib.get("b")


@pytest.fixture
def reader(monkeypatch):
    from sefer_ocr import rescan
    calls = []

    def fake(gray, box):
        calls.append(list(box))
        return [(10 + int(gray[0, 0]), 2.0)]
    monkeypatch.setattr(rescan, "printed_number", fake)
    return calls


def test_numbers_read_with_progress_and_kept_by_the_picture(tmp_path, reader):
    lib, b = _book(tmp_path, 3, spread_at=2)
    assert jobs.numbers_to_read(b) == 4                       # a spread is two pages
    seen = []
    r = jobs.read_page_numbers(b, progress=lambda d, t, note="": seen.append((d, t)), threads=1)
    assert r == {"read": 4, "kept": 0, "pages": 4}
    assert seen[0] == (0, 4) and seen[-1] == (4, 4)
    # the spread's parts as the engine's check makes them: right half first in a right-to-left book
    assert [400, 0, 800, 600] in reader and [0, 0, 400, 600] in reader
    eng = json.loads((b.work / "rescan" / "numbers.json").read_text(encoding="utf-8"))
    assert set(eng) == {"p001:0", "p002:0", "p002:1", "p003:0"}
    assert eng["p002:0"]["stamp"] == (b.work / "layout" / "p002.json").stat().st_mtime
    assert jobs.numbers_to_read(b) == 0
    # a fix changes the layouts: nothing read again, the engine's store follows the new stamps
    later = time.time() + 5
    for lp in (b.work / "layout").glob("*.json"):
        os.utime(lp, (later, later))
    n = len(reader)
    assert jobs.numbers_to_read(b) == 0
    assert jobs.read_page_numbers(b, threads=1) == {"read": 0, "kept": 4, "pages": 4}
    assert len(reader) == n
    eng2 = json.loads((b.work / "rescan" / "numbers.json").read_text(encoding="utf-8"))
    assert eng2["p001:0"]["stamp"] == later and eng2["p001:0"]["cands"] == eng["p001:0"]["cands"]
    # a new picture of a page is read again; a page whose number the person typed is not read
    Image.new("L", (400, 600), 50).save(b.work / "pages" / "p003.png")
    os.utime(b.work / "pages" / "p003.png", (later + 9, later + 9))
    (b.work / "page_numbers.json").write_text(json.dumps({"p001": 7}), encoding="utf-8")
    assert jobs.numbers_to_read(b) == 1
    r = jobs.read_page_numbers(b, threads=1)
    assert r["read"] == 1 and reader[-1] == [0, 0, 400, 600]
    eng = json.loads((b.work / "rescan" / "numbers.json").read_text(encoding="utf-8"))
    assert eng["p003:0"]["cands"] == [[60, 2.0]]


def test_a_changed_reader_reads_again(tmp_path, reader, monkeypatch):
    lib, b = _book(tmp_path, 2)
    jobs.read_page_numbers(b, threads=2)
    later = time.time() + 5
    for lp in (b.work / "layout").glob("*.json"):
        os.utime(lp, (later, later))
    monkeypatch.setattr(jobs, "_number_reader_tag", lambda: "another")
    assert jobs.read_page_numbers(b)["read"] == 2


def test_stopped_reading_keeps_what_was_read(tmp_path, reader):
    from preserved_translations.errors import Stopped
    lib, b = _book(tmp_path, 5)

    def progress(done, total, note=""):
        if done >= 2:
            raise Stopped()
    with pytest.raises(Stopped):
        jobs.read_page_numbers(b, progress=progress, threads=1)
    assert jobs.numbers_to_read(b) == 3
    assert jobs.read_page_numbers(b, threads=1)["read"] == 3
    assert jobs.numbers_to_read(b) == 0


@needs_tesseract
def test_check_takes_the_numbers_read_before(tmp_path, reader):
    lib, b = _book(tmp_path, 3)
    seen = []
    rep = jobs.check_pages(b, quiet=True, progress=lambda d, t, note="": seen.append(d))
    n = len(reader)
    assert n == 3 and seen[-1] == 3
    assert rep["numbering"]["first"] == "p. 11" and rep["numbering"]["last"] == "p. 13"
    later = time.time() + 5
    for lp in (b.work / "layout").glob("*.json"):
        os.utime(lp, (later, later))
    jobs.check_pages(b, quiet=True)
    assert len(reader) == n                                     # the check read nothing again


def test_chat_tool_reads_a_part_at_a_time(tmp_path, reader, monkeypatch):
    pytest.importorskip("mcp")
    from preserved_translations import mcp_server
    from .test_mcp_tools import caller
    lib, b = _book(tmp_path, 7)
    monkeypatch.setattr(jobs, "check_pages", lambda book, quiet=False, progress=None: {"rescan": [], "images": 7})
    monkeypatch.setattr(jobs, "rescan_report", lambda book: {"rescan": [], "images": 7, "pages": 7})
    call = caller(mcp_server.build(lib))
    # 7 pictures, 40 at a time: read at once
    assert "Checking the pages" not in call("pages_to_rescan", book_id="b")
    lib2, b2 = _book(tmp_path / "big", 45)
    call2 = caller(mcp_server.build(lib2))
    said = call2("unclear_spots", book_id="b")
    assert "Checking the pages" in said and "Call this tool again" in said
    left = jobs.numbers_to_read(b2)
    assert 0 < left < 45
    assert "Checking the pages" not in call2("unclear_spots", book_id="b")   # the rest in the check itself


def test_window_checks_a_new_book_in_the_background(window, monkeypatch, tmp_path):  # noqa: F811
    from tests.test_app_window import shot, wait_for
    w = window
    b = w.book()
    (b.work / "rescan.json").unlink()
    monkeypatch.setattr(jobs, "numbers_to_read", lambda book: 200)
    gate = {"go": False}

    def check(book, quiet=False, progress=None):
        for i in range(200):
            progress(i, 200, "")
            if i == 40:
                while not gate["go"]:
                    time.sleep(0.01)
        (book.work / "rescan.json").write_text(json.dumps({"rescan": []}), encoding="utf-8")
        return {"rescan": []}
    monkeypatch.setattr(jobs, "check_pages", check)
    w.show_book()
    assert w.thread is not None and w._job[0] == "Check the pages"
    assert wait_for(w.qapp, lambda: "page 41 of 200" in w.progress_lbl.text())
    assert w.b_stop.isVisible() and w.progress_lbl.text().startswith("Reading page numbers")
    shot(w, "first-check-progress", tmp_path)
    gate["go"] = True
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert (b.work / "rescan.json").exists()
    # stopped: kept, and not started again while the app is open
    (b.work / "rescan.json").unlink()
    gate["go"] = False
    w.show_book()
    assert wait_for(w.qapp, lambda: "page 41" in w.progress_lbl.text())
    w.stop_job()
    gate["go"] = True
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert b.id in w._not_checked
    w.show_book()
    assert w.thread is None and not (b.work / "rescan.json").exists()
