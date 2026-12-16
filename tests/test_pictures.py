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
