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
        {"image": "p_001.png", "size": [W, H], "segments": segs, "gutter": FOLD}, ensure_ascii=False))
    (work / "translations" / "p_001.json").write_text(json.dumps(tr, ensure_ascii=False))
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
