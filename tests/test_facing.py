"""Facing-page edition on a made-up spread (no book text or images in the repo)."""
import json

import numpy as np
import pytest
from PIL import Image, ImageDraw

from preserved_translations import facing as F
from preserved_translations import render as R

try:
    R.font("regular", 20), R.lfont("regular", 20)
except FileNotFoundError:  # pragma: no cover
    pytest.skip("Hebrew/Latin fonts not installed", allow_module_level=True)

W, H, FOLD = 1000, 700, 500
SRC = {  # one paragraph per page, in the source language
    "heb": ["שלום עולם זה משפט ראשון בעמוד הימני של הספר",
            "וזה משפט אחר בעמוד השמאלי שבא אחריו"],
    "eng": ["Hello world, this is the first sentence on the left page",
            "and this is another sentence on the right page after it"],
}
TR = {
    "heb": ["Hello world, this is the first sentence on the right page of the book",
            "And this is another sentence on the left page, after it"],
    "eng": ["שלום עולם, זה המשפט הראשון בעמוד השמאלי",
            "וזה משפט אחר בעמוד הימני שבא אחריו"],
}


def make_work(tmp_path, src):
    """A photographed spread with one paragraph on each page."""
    work = tmp_path / src
    for d in ("pages", "layout", "translations"):
        (work / d).mkdir(parents=True)
    im = Image.new("RGB", (W, H), (245, 240, 230))
    d = ImageDraw.Draw(im)
    rtl = src == "heb"
    # reading order: right page first in a Hebrew book
    xs = [(FOLD + 40, W - 40), (40, FOLD - 40)] if rtl else [(40, FOLD - 40), (FOLD + 40, W - 40)]
    segs, tr = [], {}
    for i, ((x0, x1), text) in enumerate(zip(xs, SRC[src])):
        f = R.font("regular", 22) if rtl else R.lfont("regular", 22)
        y = 100
        d.text((x1 if rtl else x0, y), text, font=f, fill=(20, 20, 20),
               anchor="rs" if rtl else "ls", direction="rtl" if rtl else "ltr")
        l, t, r, b = d.textbbox((x1 if rtl else x0, y), text, font=f,
                                anchor="rs" if rtl else "ls", direction="rtl" if rtl else "ltr")
        box = [int(l), int(t), int(r), int(b)]
        segs.append({"id": f"s{i + 1}", "kind": "text", "bbox": box, "text": text, "role": "",
                     "lines": [{"bbox": box, "text": text, "conf": 95, "height": int(b - t)}]})
        tr[f"s{i + 1}"] = TR[src][i]
    im.save(work / "pages" / "p_001.png")
    (work / "layout" / "p_001.json").write_text(json.dumps(
        {"image": "p_001.png", "size": [W, H], "segments": segs, "gutter": FOLD}, ensure_ascii=False), encoding="utf-8")
    (work / "translations" / "p_001.json").write_text(json.dumps(tr, ensure_ascii=False), encoding="utf-8")
    R.render(work)
    return work, np.array(im)


def test_hebrew_book_original_on_right(tmp_path):
    work, orig = make_work(tmp_path, "heb")
    pages, rtl = F.facing(work)
    assert rtl
    # right page first: original, its translation, then the left page and its translation
    assert [p.name for p in pages] == ["p_001_1a.jpg", "p_001_1b.jpg", "p_001_2a.jpg", "p_001_2b.jpg"]
    first = np.array(Image.open(pages[0])).astype(int)
    assert np.abs(first - orig[:, FOLD:]).mean() < 4  # the right half, as photographed
    assert Image.open(pages[1]).size == Image.open(pages[0]).size
    # the translation is English, set left to right: its ink starts at the left margin
    tr = np.array(Image.open(pages[1]).convert("L"))
    cols = np.where((tr < 120).any(0))[0]
    assert cols.min() < 80

    pdf = tmp_path / "he.pdf"
    F.to_facing_pdf(pages, pdf, rtl)
    import pymupdf
    with pymupdf.open(pdf) as doc:
        assert doc.page_count == 4
        cat = doc.pdf_catalog()
        assert "R2L" in doc.xref_get_key(cat, "ViewerPreferences")[1]
        assert doc.xref_get_key(cat, "PageLayout")[1] == "/TwoPageLeft"


    spreads, _ = F.facing(work, spreads=True)
    assert len(spreads) == 2 and not list((work / "facing").glob("*a.jpg"))
    sp = np.array(Image.open(spreads[0])).astype(int)
    half = sp.shape[1] // 2
    assert np.abs(sp[:, half:] - orig[:, FOLD:]).mean() < 4  # original on the right

def test_english_book_original_on_left(tmp_path):
    work, orig = make_work(tmp_path, "eng")
    pages, rtl = F.facing(work, spreads=True)
    assert not rtl and len(pages) == 2
    sp = np.array(Image.open(pages[0])).astype(int)
    assert np.abs(sp[:, :FOLD] - orig[:, :FOLD]).mean() < 4  # original on the left
    tr = np.array(Image.open(pages[0]).convert("L"))[:, FOLD:]
    cols = np.where((tr < 120).any(0))[0]
    assert cols.max() > FOLD - 80  # Hebrew set from the right margin


def test_fold_override_and_single_pages():
    assert F.book_pages(1000, None, True) == [(0, 1000)]
    assert F.book_pages(1000, 400, True) == [(400, 1000), (0, 400)]
    assert F.book_pages(1000, 400, False) == [(0, 400), (400, 1000)]
    assert F.fold_of({"options": {"fold": 0}, "gutter": 500}, None) is None
    assert F.fold_of({"options": {"fold": 420}}, None) == 420


def test_ltr_line_with_hebrew_quote():
    im = Image.new("RGB", (900, 80), "white")
    words = R.parse_runs('He said **"בראשית ברא"** (Gen. 1:1), and __went on__.')
    line = [(w, st, R.word_width_ltr(w, st, 28)) for w, st in words]
    R.draw_line_ltr(ImageDraw.Draw(im), line, 10, 880, 50, 28, (0, 0, 0), False,
                    R.lfont("regular", 28).getlength(" "))
    ink = np.where((np.array(im.convert("L")) < 128).any(0))[0]
    assert ink.min() < 20 and ink.max() < 890


def test_row_span_stops_at_text_beside():
    seg = {"bbox": [400, 100, 600, 130]}
    left = {"bbox": [50, 95, 350, 135]}
    below = {"bbox": [50, 300, 950, 330]}
    lo, hi = R.row_span(seg, [seg, left, below], 1000)
    assert 350 < lo <= 400 and hi == 970


def test_overlapping_boxes_are_not_drawn_over_each_other():
    """Two segments whose OCR boxes overlap (busy pages): the second
    translation steers round the first instead of being drawn over it."""
    im = Image.new("RGB", (800, 600), (250, 250, 250))
    lines_a = [{"bbox": [100, 100 + 40 * i, 700, 130 + 40 * i], "text": "", "height": 30} for i in range(3)]
    lines_b = [{"bbox": [100, 180 + 40 * i, 700, 210 + 40 * i], "text": "", "height": 30} for i in range(3)]
    a = {"id": "a", "kind": "text", "bbox": [100, 100, 700, 210], "lines": lines_a, "text": "",
         "he": "A long English translation that needs every row of its box and more " * 2}
    b = {"id": "b", "kind": "text", "bbox": [100, 180, 700, 290], "lines": lines_b, "text": "",
         "he": "Another translation that starts where the first box still is"}
    mask_b = np.zeros((600, 800), bool)
    drawn_a = R.typeset(im, a, (0, 0, 0), None, None, "left", None, ltr=True, x_left=100)
    for x0, y0, x1, y1 in drawn_a:
        mask_b[y0:y1, x0:x1] = True
    drawn_b = R.typeset(im, b, (0, 0, 0), None, None, "left", mask_b, ltr=True, x_left=100)
    for x0, y0, x1, y1 in drawn_b:
        assert not mask_b[y0 + 2:y1 - 2, x0:x1].any()


def test_tight_page_becomes_running_pages_with_margin_marks(tmp_path):
    """A page whose translation is far longer than its source: the facing
    edition gives it as running text over several pages, and each repeat
    of the original has a margin line beside the lines that page covers."""
    W2, H2 = 600, 800
    im = Image.new("RGB", (W2, H2), (255, 255, 255))
    d = ImageDraw.Draw(im)
    segs, paras = [], []
    for i in range(12):
        y = 60 + i * 55
        d.rectangle([150, y, 450, y + 20], fill=(20, 20, 20))  # a line of print
        sid = f"s{i + 1}"
        segs.append({"id": sid, "kind": "text", "bbox": [150, y, 450, y + 20], "text": "x", "role": "",
                     "para": f"p{i + 1}", "stream": "0:0",
                     "lines": [{"bbox": [150, y, 450, y + 20], "text": "x", "height": 20}],
                     "he": " ".join(["word"] * 120)})
        paras.append(f"p{i + 1}")
    # a running head whose translation spans two lines, and a scrap OCR
    # could not read (no translation): neither may break the running text
    segs.append({"id": "h", "kind": "text", "bbox": [200, 10, 400, 30], "text": "x", "role": "head",
                 "lines": [{"bbox": [200, 10, 400, 30], "text": "x", "height": 20}], "he": "**Sukkah**\n2b"})
    segs.append({"id": "junk", "kind": "text", "bbox": [470, 60, 490, 80], "text": "ש", "role": "",
                 "para": "p99", "stream": "0:0", "he": None,
                 "lines": [{"bbox": [470, 60, 490, 80], "text": "ש", "height": 20}]})
    lay = {"image": "p.png", "segments": segs, "direction": "rtl",
           "streams": [{"id": "0:0", "label": "central text", "paragraphs": paras + ["p99"]}]}
    fit = {s["id"]: {"size": 6, "nominal": 30, "chars": 600, "bbox": s["bbox"]} for s in segs}
    assert F.page_is_tight(fit, (0, W2), H2)
    assert not F.page_is_tight({k: dict(v, size=30) for k, v in fit.items()}, (0, W2), H2)
    run = F.running_pages(lay, im, (0, W2))
    assert len(run) > 1
    marked = []
    for orig, page in run:
        o = np.array(orig).astype(int)
        blue = (o[..., 2] > 150) & (o[..., 0] < 120)
        assert blue.any()
        # the line is drawn beside the print, never on it, on the side where
        # Hebrew lines start (the right)
        assert not blue[:, :451].any()
        marked.append(set(np.where(blue.any(1))[0]))
        assert (np.array(page.convert("L")) < 100).any()  # text on the facing page
    # the pages go down the original in order (a paragraph split between two
    # pages is marked on both)
    assert 65 in marked[0] and 65 not in marked[-1]
    assert 60 + 11 * 55 + 10 in marked[-1] and 60 + 11 * 55 + 10 not in marked[0]


def test_paragraphs_one_under_another_keep_their_size(tmp_path):
    """Segments stacked with ordinary paragraph spacing do not crowd each
    other: each comes out the size it has on its own."""
    def seg(i, y0):
        lines = [{"bbox": [200, y0 + 34 * k, 1300, y0 + 34 * k + 30], "text": "", "height": 30}
                 for k in range(5)]
        return {"id": f"s{i}", "kind": "text", "bbox": [200, y0, 1300, y0 + 34 * 4 + 30], "lines": lines,
                "text": "", "he": "English words to set in this box, a sentence long. " * 5}
    sizes = []
    for n in (1, 3):
        im = Image.new("RGB", (1500, 2200), (255, 255, 255))
        segs = [seg(i, 300 + 170 * i) for i in range(n)]
        d = ImageDraw.Draw(im)
        for sg in segs:
            for ln in sg["lines"]:
                d.rectangle(ln["bbox"], fill=(20, 20, 20))
        p = tmp_path / f"p{n}.png"
        im.save(p)
        out = tmp_path / f"o{n}.jpg"
        R.render_page(p, {"image": p.name, "segments": segs}, out, ltr=True)
        fit = json.loads(out.with_suffix(".fit.json").read_text())
        sizes.append([fit[f"s{i}"]["size"] for i in range(n)])
    alone = sizes[0][0]
    assert all(abs(s - alone) <= 1 for s in sizes[1])


# ---------------------------------------------------------------- text layer of the PDFs
def _norm_ws(t):
    return " ".join(t.split())


@pytest.mark.parametrize("src", ["heb", "eng"])
def test_overlay_pdf_can_be_searched(tmp_path, src):
    import pymupdf
    work, _ = make_work(tmp_path, src)
    pages = sorted((work / "out").glob("*.jpg"))
    side = json.loads(pages[0].with_suffix(".text.json").read_text(encoding="utf-8"))
    assert side["size"] == [W, H] and side["lines"]
    assert all(0 <= ln["box"][0] < ln["box"][2] <= W + 2 for ln in side["lines"])
    pdf = tmp_path / "overlay.pdf"
    R.to_pdf(pages, pdf)
    page = pymupdf.open(pdf)[0]
    text = _norm_ws(page.get_text())
    first, second = (" ".join(t.split()[:5]) for t in TR[src])
    # the translation, in reading order: the first page's paragraph, then the second's
    assert first in text and second in text and text.index(first) < text.index(second)
    hit = page.search_for(" ".join(TR[src][0].split()[1:4]))
    assert hit
    # the hit lies where the translation was set (the first page of the opening)
    on_right = src == "heb"
    assert (hit[0].x0 > page.rect.width / 2) == on_right
    assert page.get_images()  # the picture is still there


@pytest.mark.parametrize("src", ["heb", "eng"])
@pytest.mark.parametrize("spreads", [False, True])
def test_facing_pdf_has_both_texts(tmp_path, src, spreads):
    import pymupdf
    work, _ = make_work(tmp_path, src)
    pages, rtl = F.facing(work, spreads=spreads)
    pdf = tmp_path / "facing.pdf"
    F.to_facing_pdf(pages, pdf, rtl, spreads)
    doc = pymupdf.open(pdf)
    texts = [_norm_ws(p.get_text()) for p in doc]
    o_first, t_first = " ".join(SRC[src][0].split()[:4]), " ".join(TR[src][0].split()[:4])
    if spreads:
        assert o_first in texts[0] and t_first in texts[0]
        assert texts[0].index(o_first) < texts[0].index(t_first)  # the original, then its translation
    else:
        assert o_first in texts[0] and t_first not in texts[0]   # a = the original page: its OCR text
        assert t_first in texts[1] and o_first not in texts[1]   # b = the translation
    assert doc[0].search_for(" ".join(SRC[src][0].split()[1:3]))
    # one small font for the whole file, nothing embedded per page
    assert pdf.stat().st_size < sum(p.stat().st_size for p in pages) + 20_000


def test_text_layer_hebrew_abbreviations_and_points(tmp_path):
    """Hebrew comes out in reading order, abbreviations whole, and a pointed
    word is found by its letters."""
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    lines = [{"box": [20, 20, 380, 44], "text": 'אמר רש"י ז"ל כתב הרמב"ם בשם רבו'},
             {"box": [20, 60, 380, 84], "text": "בְּרֵאשִׁית בָּרָא אֱלֹהִים"},
             {"box": [20, 100, 380, 124], "text": 'The wall of hewn stone, as רש"י says there.'}]
    R.add_text_layer(doc, page, lines, 1.0)
    out = tmp_path / "t.pdf"
    doc.save(out)
    page = pymupdf.open(out)[0]
    got = [_norm_ws(t) for t in page.get_text().splitlines() if t.strip()]
    assert got[0] == lines[0]["text"]
    assert got[1] == "בראשית ברא אלהים"
    assert got[2].startswith("The wall of hewn stone, as") and 'רש"י' in got[2]
    for q in ('רש"י ז"ל', 'כתב הרמב"ם בשם', "ברא אלהים", "hewn stone"):
        assert page.search_for(q), q
    r = page.search_for("אמר")[0]
    assert r.x0 > 300  # the line's first word is at its right end
