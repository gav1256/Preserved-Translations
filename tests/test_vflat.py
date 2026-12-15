"""vFlat as a source: its save folder, folders as books, swapped facing
pages, and photos sent later placed by their printed page number."""
import json
import random

from PIL import Image, ImageDraw

from preserved_translations import vflat
from preserved_translations.library import Library

DEV = "iPhone 15 Pro"
NAME = "Book - part one"           # a ' - ' inside the name too


def _photo(path, size=(60, 80)):
    """A photo of its own (the app drops exact copies of a photo it has)."""
    im = Image.new("RGB", size, "white")
    r = random.Random(str(path))
    d = ImageDraw.Draw(im)
    w, h = size
    for _ in range(12):
        x, y = r.randrange(w // 5, w * 4 // 5), r.randrange(h // 5, h * 4 // 5)
        d.rectangle((x, y, x + w // 12, y + h // 16), fill=(0, 0, 0))
    return im


def _shelf(tmp_path, n=4, name=NAME):
    root = tmp_path / "VFlat_Scans"
    d = root / f"{DEV} - {name}"
    d.mkdir(parents=True)
    for i in range(1, n + 1):
        _photo(d / f"{name} - {i}.jpg").save(d / f"{name} - {i}.jpg")
    return root, d


def _layout(num, conf=90, text="the priests entered from the east"):
    """A one-page layout whose foot line holds the printed number."""
    segs = [{"id": "s1", "kind": "text", "bbox": [100, 300, 900, 340], "text": text,
             "lines": [{"bbox": [100, 300, 900, 340], "text": text, "conf": conf}]}]
    if num is not None:
        segs.append({"id": "s2", "kind": "text", "role": "foot", "bbox": [500, 1700, 540, 1740], "text": str(num),
                     "lines": [{"bbox": [500, 1700, 540, 1740], "text": str(num), "conf": 90}]})
    return {"image": "", "size": [1000, 1754], "direction": "ltr", "segments": segs}


def _write_layouts(book, nums):
    (book.work / "layout").mkdir(exist_ok=True)
    for n, num in zip(book.info["page_files"], nums):
        lay = _layout(num)
        lay["image"] = n
        (book.work / "layout" / (n[:-4] + ".json")).write_text(json.dumps(lay))


def test_save_dir_from_vflat_settings(tmp_path):
    root, _ = _shelf(tmp_path)
    s = tmp_path / "settings.json"
    s.write_text(json.dumps({"openAtLogin": False, "saveDirectory": str(root)}))
    assert vflat.find_save_dir(s) == root
    s.write_text("{not json")
    assert vflat.find_save_dir(s) != root


def test_folders_are_books_named_without_device(tmp_path):
    root, d = _shelf(tmp_path, n=12)
    (root / "empty").mkdir()
    books = vflat.list_books(root)
    assert [(b["name"], b["device"], b["photos"], b["book"]) for b in books] == [(NAME, DEV, 12, "")]
    # vFlat's numbers give the order: 2 before 10
    assert [vflat.photo_number(p) for p in vflat.photos(d)] == list(range(1, 13))


def test_import_then_new_photos(tmp_path):
    root, d = _shelf(tmp_path)
    lib = Library(tmp_path / "lib")
    b = vflat.import_book(lib, d)
    assert b.title == NAME and len(b.info["page_files"]) == 4
    assert b.info["vflat"]["folder"] == str(d)
    assert vflat.new_photos(b) == []
    _photo(d / f"{NAME} - 5.jpg").save(d / f"{NAME} - 5.jpg")
    assert [p.name for p in vflat.new_photos(b)] == [f"{NAME} - 5.jpg"]
    assert vflat.list_books(root, lib)[0]["book"] == b.id
    assert vflat.list_books(root, lib)[0]["new"] == 1


def test_old_book_is_linked_by_its_folder(tmp_path):
    root, d = _shelf(tmp_path)
    lib = Library(tmp_path / "lib")
    b = lib.import_any([d])[0]                   # imported with 'Import folder' before
    assert not b.info.get("vflat")
    assert vflat.list_books(root, lib)[0]["book"] == b.id
    assert b.info["vflat"]["order_checked"] and vflat.new_photos(b) == []


def test_swapped_pairs():
    L, R = "right", "left"        # a left-hand page has its binding on the right
    # vFlat's right-to-left book: each photo of an open book came left page first
    assert vflat.swapped_pairs([L, R, L, R, L, R], [1, 2, 3, 4, 5, 6]) == [0, 2, 4]
    # a cover and a wide photo shift the pairs; an edge that can't be told goes with the pairs around it;
    # a photo deleted in vFlat leaves a gap in its numbers
    assert vflat.swapped_pairs(["", L, R, "wide", L, "", L, R, R], [1, 2, 3, 4, 5, 6, 7, 8, 10]) == [1, 4, 6]
    # a right-hand page first and nothing else to go by: left alone
    assert vflat.swapped_pairs([R, L], [1, 2]) == []
    # printed numbers that clearly read in order veto the swap (a book photographed page by page)
    assert vflat.swapped_pairs([L, R, L, R, L, R], [1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 5, 6]) == []
    assert vflat.swapped_pairs([L, R, L, R, L, R], [1, 2, 3, 4, 5, 6], [2, 1, 4, 3, None, 6]) == [0, 2, 4]


def _page_photo(path, binding):
    """A white page whose binding edge is shaded."""
    im = _photo(path, (300, 420))
    if binding:
        x = 0 if binding == "left" else 290
        im.paste((150, 150, 150), (x, 0, x + 10, 420))
    im.save(path)


def test_fix_facing_order_swaps_pages_and_their_files(tmp_path):
    root, d = _shelf(tmp_path, n=6)
    for i, side in zip(range(1, 7), ["right", "left"] * 3):
        _page_photo(d / f"{NAME} - {i}.jpg", side)
    b = vflat.import_book(Library(tmp_path / "lib"), d)
    b.save_info(reading_direction="rtl")
    _write_layouts(b, [2, 1, 4, 3, 6, 5])
    (b.work / "translations").mkdir()
    (b.work / "translations" / "p001.json").write_text('{"tr": "of p. 2"}')
    srcs = b.info["page_sources"]
    done = vflat.fix_facing_order(b)
    assert done == [("p001", "p002"), ("p003", "p004"), ("p005", "p006")]
    assert vflat.printed_numbers(b) == {f"p00{i}": i for i in range(1, 7)}
    assert json.loads((b.work / "translations" / "p002.json").read_text()) == {"tr": "of p. 2"}
    assert json.loads((b.work / "layout" / "p001.json").read_text())["image"] == "p001.png"
    assert b.info["page_sources"][:2] == [srcs[1], srcs[0]]
    assert vflat.binding_side(b.work / "pages" / "p001.png") == "left"    # now the right-hand page first
    # a left-to-right book is left as it is
    b.save_info(reading_direction="ltr", language="en")
    assert vflat.fix_facing_order(b) == []


def test_sync_places_new_photos_by_page_number(tmp_path, monkeypatch):
    root, d = _shelf(tmp_path, n=4)
    b = vflat.import_book(Library(tmp_path / "lib"), d)
    _write_layouts(b, [1, 2, 4, 5])               # p. 3 is missing
    for i in (5, 6, 7):
        _photo(d / f"{NAME} - {i}.jpg").save(d / f"{NAME} - {i}.jpg")
    reads = {f"{NAME} - 5": _layout(3), f"{NAME} - 6": _layout(4, text="the priests entered from the east"),
             f"{NAME} - 7": _layout(None)}
    reads[f"{NAME} - 6"]["segments"][0]["lines"][0]["conf"] = 99
    monkeypatch.setattr(vflat, "read_photo", lambda book, ph, work: reads[ph.stem])
    # the page with p. 4 read badly on the first photo
    lp = b.work / "layout" / "p003.json"
    lay = json.loads(lp.read_text())
    lay["segments"][0]["lines"][0].update(text="the pr1ests entcred from the east", conf=40)
    lay["segments"][0]["text"] = "the pr1ests entcred from the east"
    lp.write_text(json.dumps(lay))
    res = vflat.sync(b)
    assert [(n, k) for _, n, k in res["added"]] == [(3, "p002a")]
    assert [(n, k, f) for _, n, k, f in res["second"]] == [(4, "p003", 1)]
    assert res["unplaced"] == [f"{NAME} - 7.jpg"]
    assert [p.stem for p in b.inputs()] == ["p001", "p002", "p002a", "p003", "p004"]
    assert json.loads(lp.read_text())["segments"][0]["text"] == "the priests entered from the east"
    assert (b.work / "second" / "p003" / f"{NAME} - 6.jpg").exists()
    assert vflat.new_photos(b) == []                # each photo is taken in once


def test_sync_replaces_a_page_to_retake(tmp_path, monkeypatch):
    root, d = _shelf(tmp_path, n=3)
    b = vflat.import_book(Library(tmp_path / "lib"), d)
    _write_layouts(b, [1, 2, 3])
    (b.work / "rescan.json").write_text(json.dumps({"rescan": [
        {"action": "retake", "where": {"key": "p002", "side": ""}, "text": "Retake image 2"}]}))
    _photo(d / f"{NAME} - 4.jpg").save(d / f"{NAME} - 4.jpg")
    monkeypatch.setattr(vflat, "read_photo", lambda book, ph, work: _layout(2))
    res = vflat.sync(b)
    assert [(n, k) for _, n, k in res["replaced"]] == [(2, "p002")]
    assert not (b.work / "layout" / "p002.json").exists()      # read again on the next 'Read pages'
    assert b.upload_names()["p002"] == f"{NAME} - 4.jpg"


# --- new photos looked at as they arrive (no OCR) -----------------------------------------
def _text_photo(path, n, blur=0.0):
    from PIL import ImageFilter
    from .conftest import make_page
    make_page(path.with_suffix(".png"), n)
    im = Image.open(path.with_suffix(".png")).convert("RGB")
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(blur))
    im.save(path, quality=90)
    path.with_suffix(".png").unlink()


def test_new_photos_are_looked_at_as_they_arrive(tmp_path):
    root = tmp_path / "VFlat_Scans"
    d = root / f"{DEV} - {NAME}"
    d.mkdir(parents=True)
    for i in range(1, 5):
        _text_photo(d / f"{NAME} - {i}.jpg", i)
    lib = Library(tmp_path / "lib")
    b = vflat.import_book(lib, d)
    assert vflat.quick_check(b) == []                          # nothing new
    sharp = vflat.sharpness(d / f"{NAME} - 1.jpg")
    assert sharp and sharp > 0.2
    _text_photo(d / f"{NAME} - 5.jpg", 5)
    _text_photo(d / f"{NAME} - 6.jpg", 6, blur=2.5)             # out of focus
    _text_photo(d / f"{NAME} - 7.jpg", 7)
    (d / f"{NAME} - 8.jpg").write_bytes((d / f"{NAME} - 7.jpg").read_bytes())   # saved twice
    assert vflat.sharpness(d / f"{NAME} - 6.jpg") < 0.4 * sharp
    found = vflat.quick_check(b)
    assert found == [{"photo": f"{NAME} - 6.jpg", "number": 6, "what": "blurred"},
                     {"photo": f"{NAME} - 8.jpg", "number": 8, "what": "same", "as": 7}]
    assert vflat.quick_text(found) == "Photo 6 looks blurred: take it again. Saved twice: 8 (as 7)."
    assert vflat.quick_text([]) == ""
    # a few at a time: what is not measured yet is not judged
    vflat._quick.clear()
    assert vflat.quick_check(b, budget=2) == []
    assert len(vflat._quick) == 2 and len(vflat.quick_check(b, budget=20)) == 2
    blank = d / f"{NAME} - 9.jpg"
    Image.new("RGB", (800, 1100), "white").save(blank)
    assert vflat.sharpness(blank) is None and len(vflat.quick_check(b)) == 2    # no print: not called blurred
