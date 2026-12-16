"""Page pictures found again in a folder of photos by the pages' own text
lines (pictures.py): a photo of the page's size as it is, a photo cropped and
scaled another way fitted to the page, a neighbouring page with lines in
much the same places not taken."""
import json

import numpy as np
import pytest
from PIL import Image

from preserved_translations import pictures
from preserved_translations.library import Library

W, H = 800, 1100


def _lines(seed):
    """A page of lines: full lines with a short last line per paragraph and a heading."""
    rng = np.random.default_rng(seed)
    out, y = [[300, 80, 500, 120]], 160
    while y < H - 120:
        for _ in range(int(rng.integers(3, 7))):
            out.append([80, y, 720, y + 30])
            y += 46
        out[-1][0] = int(720 - rng.integers(120, 560))          # the paragraph's short last line (right to left)
        y += int(rng.integers(14, 60))                           # the space between paragraphs
    return out[:-1]


def _draw(lines, size=(W, H)):
    a = np.full((size[1], size[0]), 240, np.uint8)
    for x0, y0, x1, y1 in lines:
        for x in range(int(x0), int(x1) - 8, 14):
            a[int(y0) + 6:int(y1) - 6, x:x + 9] = 20
    return Image.fromarray(a)


def _book(tmp_path, seeds):
    lib = Library(tmp_path / "lib")
    root = lib.root / "b"
    (root / "work" / "layout").mkdir(parents=True)
    (root / "book.json").write_text(json.dumps({"title": "B", "language": "he"}), encoding="utf-8")
    for i, seed in enumerate(seeds, 1):
        segs = [{"id": f"s{j}", "role": "", "bbox": ln, "text": "x",
                 "lines": [{"bbox": ln, "text": "מילים בשורה"}]} for j, ln in enumerate(_lines(seed))]
        lay = {"image": f"p{i:03d}.png", "size": [W, H], "segments": segs}
        (root / "work" / "layout" / f"p{i:03d}.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    return lib.get("b")


def test_pictures_found_as_they_are_and_fitted(tmp_path):
    b = _book(tmp_path, [1, 2, 3, 4])
    photos = tmp_path / "photos"
    photos.mkdir()
    _draw(_lines(1)).save(photos / "IMG_1.png")                              # p001 as it is
    # p002 photographed wider and smaller: 60 px more on the left, 40 above, at 0.9 of the size
    big = Image.new("L", (W + 60, H + 40), 240)
    big.paste(_draw(_lines(2)), (60, 40))
    big.resize((int((W + 60) * 0.9), int((H + 40) * 0.9))).save(photos / "IMG_2.png")
    other = [[150, y, 650 - (y % 7) * 40, y + 40] for y in range(100, 1000, 75)]
    _draw(other).save(photos / "IMG_3.png")                                   # a page of another book: none of them
    _draw(_lines(4)).save(photos / "IMG_10.png")                             # p004 (name order: after IMG_3)
    assert pictures.missing(b) == ["p001", "p002", "p003", "p004"]
    seen = []
    r = pictures.find_in_folder(b, photos, progress=lambda d, t, note="": seen.append((d, t)))
    assert r["found"] == 3 and r["by_size"] == 2 and r["not_found"] == ["p003"]
    assert seen[0] == (0, 4) and seen[-1] == (4, 4)
    assert pictures.missing(b) == ["p003"]
    found = json.loads(pictures.found_path(b.work).read_text(encoding="utf-8"))
    assert found["p001"]["how"] == "as it is" and found["p004"]["photo"].endswith("IMG_10.png")
    sx, sy, tx, ty = found["p002"]["tf"]
    assert found["p002"]["how"] == "fitted" and abs(sx - 0.9) < 0.02 and abs(sy - 0.9) < 0.02
    assert abs(tx - 54) <= 8 and abs(ty - 36) <= 8
    # the fitted picture is in the page's frame: its lines stand where the layout's are
    with Image.open(b.work / "pages" / "p002.png") as im:
        assert im.size == (W, H)
        a = np.array(im.convert("L"))
    ink = (a < 128).astype(float)
    on = np.mean([ink[y0 + 8:y1 - 8, x0:x1].mean() for x0, y0, x1, y1 in _lines(2)])
    off = np.mean([ink[y1 + 4:y1 + 12, x0:x1].mean() for x0, y0, x1, y1 in _lines(2)])
    assert on > 0.4 and off < 0.05
    assert "Pictures found for 3 of the 4 pages without one, among 4 photos (1 cut and scaled to fit the page). " \
           "Not found: p003." == pictures.said(r)
    # again: only the page still without a picture is looked for, and the photos used are not tried again
    r = pictures.find_in_folder(b, photos)
    assert r["pages"] == 1 and r["found"] == 0


def test_a_neighbouring_page_is_not_taken(tmp_path):
    b = _book(tmp_path, [5])
    photos = tmp_path / "photos"
    photos.mkdir()
    _draw(_lines(6)).save(photos / "a.png")                                   # same size, lines in other places
    r = pictures.find_in_folder(b, photos)
    assert r["found"] == 0 and r["not_found"] == ["p001"]
    lines = [[v / pictures.D for v in x] for x in _lines(5)]
    right = pictures.line_fit(pictures.Photo(photos / "a.png").ink, lines)
    _draw(_lines(5)).save(photos / "b.png")
    assert pictures.line_fit(pictures.Photo(photos / "b.png").ink, lines) > pictures.MIN_FIT > right


def test_window_finds_pictures(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from .test_heads import _window
    b = _book(tmp_path, [1])
    photos = tmp_path / "photos"
    photos.mkdir()
    _draw(_lines(1)).save(photos / "1.png")
    w, qapp = _window(tmp_path, monkeypatch, Library(b.root.parent))
    try:
        w._menu_state()
        assert w.a_pictures.isEnabled() or w.thread is not None
        while w.thread is not None:
            qapp.processEvents()
        w.find_pictures(str(photos))
        while w.thread is not None:
            qapp.processEvents()
        assert "Pictures found for 1 of the 1 pages without one, among 1 photos." in w.log.toPlainText()
        assert (b.work / "pages" / "p001.png").exists()
        w.find_pictures(str(photos))
        assert "Every page of this book has its picture." in w.log.toPlainText()
    finally:
        w.close()
        qapp.processEvents()


def test_a_photo_taken_sideways_is_turned(tmp_path):
    b = _book(tmp_path, [7, 8])
    photos = tmp_path / "photos"
    photos.mkdir()
    _draw(_lines(7)).rotate(90, expand=True).save(photos / "1.png")         # on its side
    _draw(_lines(8)).rotate(270, expand=True).save(photos / "2.png")
    r = pictures.find_in_folder(b, photos)
    assert r["found"] == 2
    found = json.loads(pictures.found_path(b.work).read_text(encoding="utf-8"))
    assert (found["p001"]["how"], found["p001"]["turned"]) == ("turned", 270)
    assert found["p002"]["turned"] == 90
    with Image.open(b.work / "pages" / "p001.png") as im:
        assert im.size == (W, H)
        a = np.array(im.convert("L"))
    x0, y0, x1, y1 = _lines(7)[3]
    assert (a[y0 + 8:y1 - 8, x0:x1] < 128).mean() > 0.4


# --- round 15: the last look, by size --------------------------------------------------------------------------
def _sized_book(tmp_path, n=14):
    """N pages, each of a size of its own (as a flattening app makes them); p006 a title page with no line read,
    p008 a contents page (a title and a page number on each line)."""
    lib = Library(tmp_path / "lib")
    root = lib.root / "b"
    (root / "work" / "layout").mkdir(parents=True)
    (root / "book.json").write_text(json.dumps({"title": "B", "language": "he"}), encoding="utf-8")
    contents = [b for y in range(160, 900, 50) for b in ([80, y, 300, y + 30], [650, y, 720, y + 30])]
    for i in range(1, n + 1):
        lines = [] if i == 6 else contents if i == 8 else _lines(i)
        segs = [{"id": f"s{j}", "role": "", "bbox": ln, "text": "x", "lines": [{"bbox": ln, "text": "מילים"}]}
                for j, ln in enumerate(lines)]
        lay = {"image": f"p{i:03d}.png", "size": [W + 7 * i, H + 5 * i], "segments": segs}
        (root / "work" / "layout" / f"p{i:03d}.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    return lib.get("b"), contents


def test_a_title_page_and_a_contents_page_are_found_by_their_size(tmp_path):
    b, contents = _sized_book(tmp_path)
    photos = tmp_path / "photos"
    photos.mkdir()
    for i in range(1, 15):
        size = (W + 7 * i, H + 5 * i)
        if i == 6:                                                            # a title, no line read
            im = _draw([[200, 300, 600, 420]], size)
        elif i == 8:                                                          # dot leaders between the boxes
            a = np.array(_draw(contents, size))
            for y in range(160, 900, 50):
                a[y + 14:y + 18, 310:640:6] = 20
            im = Image.fromarray(a)
        elif i == 11:
            continue                                                          # p011 was not photographed
        else:
            im = _draw(_lines(i), size)
        im.save(photos / f"{i:02d}.png")
    _draw([[200, 300, 600, 420]], (W + 3, H + 3)).save(photos / "06b.png")    # a photo of no page here
    r = pictures.find_in_folder(b, photos)
    found = json.loads(pictures.found_path(b.work).read_text(encoding="utf-8"))
    assert found["p006"]["how"] == "by size" and found["p006"]["photo"].endswith("06.png")
    assert found["p008"]["photo"].endswith("08.png") and r["not_found"] == ["p011"] and r["found"] == 13
    # p011's lines fit p014's photo scaled a little, but a photo of the very size of another page is that page's
    assert found["p014"]["photo"].endswith("14.png") and found["p014"]["how"] == "as it is"
    with Image.open(b.work / "pages" / "p006.png") as im:
        assert im.size == (W + 42, H + 30)


def test_by_size_waits_for_a_folder_of_the_very_photos_and_a_size_of_its_own(tmp_path, monkeypatch):
    b, _ = _sized_book(tmp_path, 6)
    for i in range(1, 6):
        (b.work / "layout" / f"p{i:03d}.json").unlink()                       # the title page alone
    photos = tmp_path / "photos"
    photos.mkdir()
    _draw([[200, 300, 600, 420]], (W + 42, H + 30)).save(photos / "06.png")
    assert pictures.find_in_folder(b, photos)["found"] == 0                   # no page found as it is: size tells nothing
    monkeypatch.setattr(pictures, "SIZE_MIN", 0)
    assert pictures.find_in_folder(b, photos)["found"] == 1
    (b.work / "pages" / "p006.png").unlink()
    pictures.found_path(b.work).unlink()
    _draw([[100, 300, 600, 420]], (W + 42, H + 30)).save(photos / "07.png")   # two photos of that size: neither
    assert pictures.find_in_folder(b, photos)["found"] == 0


# --- round 15: from the chat, and offered when a backup without pictures comes in ------------------------------
def test_photos_beside_a_file_are_found(tmp_path):
    (tmp_path / "few").mkdir()
    for i in range(3):
        Image.new("L", (10, 10)).save(tmp_path / "few" / f"{i}.png")
    assert pictures.photos_near(tmp_path) is None
    (tmp_path / "book photos").mkdir()
    for i in range(6):
        Image.new("L", (10, 10)).save(tmp_path / "book photos" / f"{i}.jpg")
    (tmp_path / "book photos" / "notes.txt").write_text("x", encoding="utf-8")
    assert pictures.photos_near(tmp_path) == (tmp_path / "book photos", 6)
    assert pictures.photos_near(tmp_path, skip=tmp_path / "book photos") is None
    assert pictures.photos_near(tmp_path / "nowhere") is None


def test_chat_finds_the_page_pictures_a_few_pages_a_call(tmp_path):
    pytest.importorskip("mcp")
    from preserved_translations import mcp_server
    from .test_mcp_tools import caller
    b = _book(tmp_path, [1, 2])
    photos = tmp_path / "photos"
    photos.mkdir()
    _draw(_lines(1)).save(photos / "1.png")
    _draw(_lines(2)).save(photos / "2.png")
    call = caller(mcp_server.build(Library(b.root.parent)))
    assert call("find_page_pictures", book_id="b") == "Give the folder with the book's photos (folder)."
    got = call("find_page_pictures", book_id="b", folder=str(photos), at_once=1)
    assert got.startswith("Pictures found for 1 of the 1 pages") and got.endswith('call again with start="p002".')
    b.save_info(photos_folder=str(photos))                       # the folder found beside the backup
    assert call("find_page_pictures", book_id="b", start="p002").startswith("Pictures found for 1 of the 1 pages")
    assert pictures.missing(b) == []
    assert call("find_page_pictures", book_id="b") == "Every page of this book has its picture."
    remote = {t.name for t in asyncio_tools(mcp_server.build(Library(b.root.parent), remote=True))}
    assert "find_page_pictures" not in remote                   # it reads a folder on this computer


def asyncio_tools(server):
    import asyncio
    return asyncio.run(server.list_tools())


def _backup_without_pictures(tmp_path):
    from preserved_translations import backup
    b = _book(tmp_path, [1, 2])
    zp = backup.export_book(b, tmp_path / "out" / "b.daflingo.zip", pictures=False)
    photos = tmp_path / "out" / "photos"
    photos.mkdir()
    for i, seed in enumerate([1, 2, 30, 31, 32], 1):
        _draw(_lines(seed)).save(photos / f"{i}.png")
    return b, zp, photos


def test_a_backup_without_pictures_notes_the_photos_beside_it(tmp_path):
    from preserved_translations import backup
    b, zp, photos = _backup_without_pictures(tmp_path)
    res = backup.restore(Library(tmp_path / "lib2"), zp)
    assert res["photos_near"] == [str(photos), 5]
    assert any("5 photos sit beside the backup" in n for n in res["notes"])
    assert res["book"].info["photos_folder"] == str(photos)
    for f in photos.iterdir():
        f.unlink()
    res = backup.restore(Library(tmp_path / "lib3"), zp)
    assert res["photos_near"] is None and "photos_folder" not in res["book"].info


def test_window_offers_the_search_when_a_backup_comes_in(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from .test_heads import _window
    b, zp, photos = _backup_without_pictures(tmp_path)
    lib = Library(tmp_path / "lib2")
    lib.root.mkdir(parents=True, exist_ok=True)
    w, qapp = _window(tmp_path, monkeypatch, lib)
    asked = []
    monkeypatch.setattr(type(w), "ask_photos_near", lambda self, folder, n: asked.append((folder, n)) or True)
    try:
        while w.thread is not None:
            qapp.processEvents()
        w.restore_from(zp)
        import time
        end = time.monotonic() + 60
        while (w.thread is not None or not asked) and time.monotonic() < end:
            qapp.processEvents()
        while w.thread is not None and time.monotonic() < end:
            qapp.processEvents()
        assert asked == [(str(photos), 5)]
        assert "Pictures found for 2 of the 2 pages without one, among 5 photos." in w.log.toPlainText()
        assert pictures.missing(w.book()) == []
    finally:
        w.close()
        qapp.processEvents()
