"""Output formatting: sentence pieces the OCR called headings, catchwords,
running titles, bold markers, printer's flowers, and small page pictures."""
import io

import numpy as np
import pymupdf
from PIL import Image

from preserved_translations import pdfimg
from preserved_translations.rebuild import bold_words, mark_catchwords, mark_running_titles
from preserved_translations.rebuild.analyze import _prose_lines, ends_sentence
from preserved_translations.rebuild.flow import _ornament

COL = [300, 1460]


def item(seg, role, bbox, text, lines=1, size=30.0, align="justify", para=None, level=0, ocr_role=""):
    x0, y0, x1, y1 = bbox
    h = (y1 - y0) / lines
    ls = [{"bbox": [x0, int(y0 + i * h), x1, int(y0 + (i + 1) * h)], "text": "", "body": size} for i in range(lines)]
    return {"type": "text", "seg": seg, "id": seg, "role": role, "bbox": list(bbox), "lines": ls, "text": text,
            "size_px": size, "align": align, "para": para or seg, "stream": "0:0", "level": level, "half": 0,
            "column": list(COL), "dir": "rtl", "ocr_role": ocr_role}


def test_sentence_end():
    assert ends_sentence("גדולות ובעל סרבנות:") and ends_sentence("end.}") and ends_sentence("שנים׃")
    assert not ends_sentence("ועיניו") and not ends_sentence("{ועיניו}")


def test_closing_and_opening_lines_go_back_into_their_paragraphs():
    above = item("s1", "body", [300, 580, 1450, 1407], "מי שמזלו בטלה ככבו מאיר ... {ועיניו}", lines=10)
    above["lines"][-1]["bbox"] = [390, 1330, 1377, 1407]           # a tapered last line, short at both ends
    closing = item("s2", "heading", [647, 1410, 1126, 1481], "גדולות ובעל סרבנות:", align="center")
    opening = item("s3", "heading", [324, 1614, 1460, 1711], "ואם נקבה היא מי שמזלה טלה תהיה יפת", align="start")
    after = item("s4", "body", [312, 1713, 1471, 2114], "תאר ומצחה רחב וגבותיה עבים", lines=5, para="p4")
    real = item("s5", "heading", [700, 300, 1060, 380], "פרק א", align="center", size=40)   # stands apart
    texts = [above, closing, opening, after, real]
    _prose_lines(texts, 30.0)
    assert closing["role"] == "body" and closing["para"] == "s1" and closing["was_role"] == "heading"
    assert opening["role"] == "body" and opening["para"] == "p4"
    assert real["role"] == "heading"


def test_a_heading_that_ends_its_sentence_and_stands_apart_stays():
    above = item("s1", "body", [300, 580, 1450, 1400], "... and so it ends.", lines=10)
    head = item("s2", "heading", [650, 1460, 1120, 1530], "פרק ב", align="center")
    _prose_lines([above, head], 30.0)
    assert head["role"] == "heading"


def page(items, halves=1):
    return {"items": items, "halves": [[0, 1800]] * halves, "direction": "rtl", "body_px": 30}


def test_catchword_under_the_page_is_page_furniture():
    body = item("s1", "body", [300, 300, 1460, 2100], "... ויבא", lines=20)
    catch = item("s2", "body", [450, 2120, 600, 2180], "עליה", align="start")
    nxt = item("t1", "body", [300, 300, 1460, 900], "עליה כאב בגופה ומפרקי", lines=6)
    models = [("p01", page([body, catch])), ("p02", page([nxt]))]
    assert mark_catchwords(models) == 1
    assert catch["role"] == "foot" and catch.get("catchword")
    # a short last line that the next page does not open with stays text
    other = item("s2", "body", [450, 2120, 600, 2180], "סוף", align="start")
    models = [("p01", page([dict(body), other])), ("p02", page([nxt]))]
    assert mark_catchwords(models) == 0 and other["role"] == "body"


def test_running_title_read_as_a_heading():
    def head():
        return item("h", "head", [700, 200, 1100, 280], "מזלות של אדם", align="center", level=-1)
    title = item("t", "heading", [840, 237, 1290, 316], "מזלות של אדם", align="center", size=41)
    models = [("p01", page([head(), item("a", "body", [300, 330, 1460, 2000], "x", lines=9)])),
              ("p02", page([head(), item("b", "body", [300, 330, 1460, 2000], "x", lines=9)])),
              ("p03", page([title, item("c", "body", [300, 358, 1460, 2000], "x", lines=9)]))]
    assert mark_running_titles(models) == 1 and title["role"] == "head"


def test_bold_markers_anywhere_in_a_word():
    assert bold_words("One whose sign is **Taleh (Aries)**: his star") == [
        ("One", False), ("whose", False), ("sign", False), ("is", False), ("Taleh", True),
        ("(Aries):", True), ("his", False), ("star", False)]
    assert bold_words("**bold:** rest (**a**) x") == [("bold:", True), ("rest", False), ("(a)", True), ("x", False)]


def test_printers_flowers_left_out_of_a_translation():
    it = {"seg": "s3", "text": "ששש"}
    assert _ornament(it, "ששש", {"s3": "ששש"})
    assert not _ornament(it, "***", {"s3": "***"})            # the translator made something of it
    assert not _ornament({"seg": "s3", "text": "פרק א"}, "Chapter 1", {"s3": "Chapter 1"})
    assert not _ornament(it, "ששש", {})                         # the original edition


def _print_page(w=1700, h=2200, color=None):
    a = np.full((h, w), 255, np.uint8)
    for y in range(200, h - 200, 60):
        for x in range(150, w - 150, 36):
            a[y:y + 30, x:x + 22] = 0                           # rows of "letters"
    im = Image.fromarray(a).convert("RGB")
    if color:
        arr = np.array(im)
        arr[300:900, 40:46] = color                             # a thin coloured mark
        im = Image.fromarray(arr)
    return im


def test_page_pictures_are_small_and_keep_colour_marks():
    big = _print_page().resize((2860, 3420))
    data, kind = pdfimg.page_picture(big)
    assert kind == "png" and Image.open(io.BytesIO(data)).mode == "L"
    assert max(Image.open(io.BytesIO(data)).size) == pdfimg.MAX_PX
    j = io.BytesIO()
    big.save(j, "JPEG", quality=92)
    assert len(data) < len(j.getvalue()) / 3
    data, kind = pdfimg.page_picture(_print_page(color=(40, 90, 230)))
    assert Image.open(io.BytesIO(data)).mode == "RGB"
    doc = pymupdf.open()
    pg = doc.new_page(width=600, height=800)
    assert pdfimg.insert_page_picture(pg, pg.rect, big) > 0 and pg.get_images()


def test_erasing_a_text_block_leaves_no_streak_from_print_beside_it():
    from preserved_translations.render import erase
    a = np.full((1700, 1600, 3), 245, np.uint8)
    lines = []
    for y in range(300, 1500, 50):
        for x in range(200, 1400, 30):
            a[y:y + 28, x:x + 20] = 10
        lines.append({"bbox": [200, y, 1400, y + 28], "height": 28})
    a[262:290, 690:720] = 10          # the page number just over the block
    a[1520:1550, 700:725] = 10        # a signature letter under it
    out = erase(a, [{"lines": lines, "bbox": [200, 300, 1400, 1478]}], np.zeros(a.shape[:2], bool))
    assert out[310:1470, 200:1400].min() >= 235          # clean paper where the text was
    assert out[262:290, 690:720].mean() < 30             # the page number is still there
