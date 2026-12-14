"""The same page twice, pages saved in swapped order, new photos placed by
their page numbers, and the "Pages to rescan" table."""
import json

import numpy as np

from PIL import Image, ImageDraw

from preserved_translations import jobs
from preserved_translations.library import Library

from .conftest import _font, needs_tesseract


def _numbered(path, n, tilt=0.0, seed=None):
    """A page with its own text (seed: which words) and page number n at the
    foot (none for 0)."""
    rng = np.random.default_rng(n if seed is None else seed)
    im = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(im)
    f = _font(34)
    d.text((150, 120), f"Chapter {n or seed}", font=_font(52), fill="black")
    y = 260
    for _ in range(22):
        d.text((150, y), " ".join("".join(rng.choice(list("abcdefghiklmnoprstuw"), rng.integers(4, 8)))
                                  for _ in range(7)), font=f, fill="black")
        y += 56
    if n:
        d.text((590, 1640), str(n), font=_font(40), fill="black")
    if tilt:
        im = im.rotate(tilt, fillcolor="white")
    im.save(path)
    return path


def test_exact_copies_left_out(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    a = _numbered(src / "001.png", 11)
    b = _numbered(src / "002.png", 12)
    Image.open(a).save(src / "001 copy.png")          # the same picture saved again
    book = Library(tmp_path / "lib").import_files([a, src / "001 copy.png", b])
    assert len(book.info["page_files"]) == 2
    assert len(book.info["dropped_copies"]) == 1
    skipped = []
    assert book.add_pages("p001", [src / "001 copy.png"], skipped=skipped) == []
    assert skipped == ["001 copy.png"] and book.copy_of(src / "002.png") == "p002"
    other = _numbered(tmp_path / "retake.png", 12, tilt=1.5)  # another photo of p. 12: added
    assert book.copy_of(other) is None
    assert book.add_pages("p002", [other]) == ["p002a"]


def test_swap_pages_keeps_what_was_read(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    files = [_numbered(src / f"{i:03d}.png", n) for i, n in enumerate([12, 11], 1)]
    book = Library(tmp_path / "lib").import_files(files)
    (book.work / "layout").mkdir()
    for k in ("p001", "p002"):
        (book.work / "layout" / f"{k}.json").write_text(json.dumps({"image": f"{k}.png", "text": k}))
    book.swap_pages("p001", "p002")
    lay = json.loads((book.work / "layout" / "p001.json").read_text())
    assert lay == {"image": "p001.png", "text": "p002"}
    assert book.upload_names() == {"p001": "002.png", "p002": "001.png"}


def test_table_cells():
    e = {"action": "add", "text": "Missing p. 13: photograph and add it between …",
         "after": {"image": 2, "key": "p002", "file": "002.jpg", "printed": "p. 12"},
         "before": {"image": 3, "key": "p003", "file": "003.jpg", "printed": "p. 14"}}
    page, image, reason = jobs.row_cells(e)
    assert page == "p. 13" and image == "between 2 (002.jpg) and 3 (003.jpg)" and reason.startswith("Missing")
    r = {"action": "retake", "text": "Retake image 4 (004.jpg): p. 20: blurred (out of focus or moved).",
         "where": {"image": 4, "key": "p004", "file": "004.jpg", "printed": "p. 20"}}
    assert jobs.row_cells(r) == ("p. 20", "4 (004.jpg)", "Retake: blurred (out of focus or moved).")
    assert jobs.row_expects(e) == (12.5, 13.5) and jobs.row_expects(r) == (20, 20)
    # a page that is most likely the blank back of a section title page
    b = dict(e, blank={"image": 3, "key": "p003", "file": "003.jpg", "printed": ""})
    page, image, reason = jobs.row_cells(b)
    assert page == "p. 13" and reason.startswith("Probably blank") and "3 (003.jpg)" in reason


@needs_tesseract
def test_new_photos_placed_by_page_number_and_retakes_merged(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    files = [_numbered(src / f"{i:03d}.png", n) for i, n in enumerate([11, 12, 14, 15], 1)]
    book = Library(tmp_path / "lib").import_files(files)
    jobs.extract_book(book, english_ocr="tesseract")
    rows = jobs.table_rows(book)
    add = next(r for r in rows if r["action"] == "add")
    assert jobs.row_cells(add)[0] == "p. 13"
    new = _numbered(tmp_path / "IMG_13.png", 13)
    retake = _numbered(tmp_path / "IMG_12b.png", 12, tilt=1.0)   # p. 12 again: a second reading
    blank = _numbered(tmp_path / "IMG_x.png", 0, seed=99)
    r = jobs.place_photo_files(book, [new, retake, blank, src / "001.png"])
    assert sorted(p["number"] for p in r["placed"]) == [12, 13], r
    assert r["copies"] == ["001.png"] and [u["file"] for u in r["unmatched"]] == ["IMG_x.png"]
    assert [p.stem for p in book.inputs()] == ["p001", "p002", "p002a", "p002aa", "p003", "p004"]
    jobs.extract_book(book, english_ocr="tesseract")
    # the second photo of p. 12 became a second reading, not a page
    assert len(book.inputs()) == 5 and book.info["retakes"]
    rep = jobs.rescan_report(book)
    assert not [e for e in rep["rescan"] if e["action"] == "add"], rep["rescan"]
    assert any(r.get("done") for r in jobs.table_rows(book))
