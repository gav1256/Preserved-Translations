"""Facing-page bilingual edition, in the style of ArtScroll siddurim and
Gemaras: every page of the book appears twice, once as it was photographed and
once translated, on the two facing pages of an opening.

Each photographed two-page spread is cut at its fold into single book pages.
The translated twin of a page is the same page with its text replaced in place
(the in-place render of step 3, cut the same way), so it keeps the original's
format: the same margins, headings, pictures and handwriting, and every
paragraph on the same lines as its source. A paragraph that runs over to the
next page is translated in two pieces, one per page (that split is the
segmenter's job), so the two sides of an opening always hold the same text.

Order and sides follow the original book's binding:

* a right-to-left book (Hebrew source) reads right page first: the original
  goes on the right of each opening and the translation on the left;
* a left-to-right book (English source) has the original on the left and the
  translation on the right.

In both cases the output sequence is original, translation, original,
translation..., so a printer making a book bound on the source's side gets the
openings right, and the PDF asks viewers to show it as two-page openings in
that reading direction. `spreads=True` instead writes one image per opening,
with the two pages side by side, which every viewer shows correctly.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image

from . import preprocess
from .render import rtl_text


def source_is_rtl(layouts: list[dict]) -> bool:
    """Was the book written right to left? Judged from the source text of the
    segments that were translated (kept verses in the other script don't
    count), or from all text segments when nothing is translated yet."""
    done = [s.get("text", "") for lay in layouts for s in lay["segments"] if s.get("he")]
    if not done:
        done = [s.get("text", "") for lay in layouts for s in lay["segments"] if s.get("kind") == "text"]
    return rtl_text(done)


def fold_of(layout: dict, image: Image.Image) -> int | None:
    """x of the fold between the two pages of a photographed spread, or None
    for a photo of a single page. `"_options": {"fold": x}` in the page's
    translation file overrides the detected fold (`"fold": 0` = single page)."""
    opts = layout.get("options") or {}
    if "fold" in opts:
        return int(opts["fold"]) or None
    if "gutter" in layout:  # extractor 2 and later found it before OCR
        return layout["gutter"] or None
    return preprocess.find_gutter(image)


def book_pages(width: int, fold: int | None, rtl: bool) -> list[tuple[int, int]]:
    """x ranges of the book pages in a photo, in reading order."""
    if not fold or not 0 < fold < width:
        return [(0, width)]
    halves = [(0, fold), (fold, width)]
    return halves[::-1] if rtl else halves


def _fit_height(im: Image.Image, h: int) -> Image.Image:
    if im.height == h:
        return im
    return im.resize((max(1, round(im.width * h / im.height)), h), Image.LANCZOS)


def facing(work: Path, out_dir: Path | None = None, book_dir: str = "auto",
           spreads: bool = False, translated_dir: Path | None = None) -> tuple[list[Path], bool]:
    """Write the facing-page edition of a work folder whose pages have been
    rendered (work/out/). Returns (images in order, source_is_rtl).

    book_dir: "rtl" / "ltr" for the original's reading direction, or "auto".
    """
    from .render import apply_translations  # same options as the in-place render

    out_dir = out_dir or work / "facing"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.jpg"):  # this folder is ours: no pages left from a run in the other mode
        old.unlink()
    translated_dir = translated_dir or work / "out"
    layouts = []
    for lp in sorted((work / "layout").glob("*.json")):
        lay = json.loads(lp.read_text())
        tp = work / "translations" / lp.name
        if tp.exists():
            apply_translations(lay, json.loads(tp.read_text()))
        layouts.append((lp.stem, lay))
    rtl = source_is_rtl([l for _, l in layouts]) if book_dir == "auto" else book_dir == "rtl"

    pairs = []  # (stem, k, original page, translated page)
    for stem, lay in layouts:
        orig = Image.open(work / "pages" / lay["image"]).convert("RGB")
        tp = translated_dir / (stem + ".jpg")
        if not tp.exists():
            print(f"{stem}: not rendered yet, skipped (run render first)")
            continue
        tr = Image.open(tp).convert("RGB")
        if tr.size != orig.size:
            tr = tr.resize(orig.size, Image.LANCZOS)
        for k, (a, b) in enumerate(book_pages(orig.width, fold_of(lay, orig), rtl)):
            box = (a, 0, b, orig.height)
            pairs.append((stem, k, orig.crop(box), tr.crop(box)))
    if not pairs:
        return [], rtl

    # one page height for the whole book (photos differ in distance and zoom)
    H = int(np.median([o.height for _, _, o, _ in pairs]))
    out = []
    for stem, k, o, t in pairs:
        o, t = _fit_height(o, H), _fit_height(t, H)
        if spreads:
            left, right = (t, o) if rtl else (o, t)
            sp = Image.new("RGB", (left.width + right.width, H), (255, 255, 255))
            sp.paste(left, (0, 0))
            sp.paste(right, (left.width, 0))
            p = out_dir / f"{stem}_{k + 1}.jpg"
            sp.save(p, quality=92)
            out.append(p)
        else:
            for tag, im in (("a", o), ("b", t)):  # a = original, b = translation
                p = out_dir / f"{stem}_{k + 1}{tag}.jpg"
                im.save(p, quality=92)
                out.append(p)
    print(f"facing edition: {len(pairs)} book pages, original on the "
          f"{'right' if rtl else 'left'}, in {out_dir}", flush=True)
    return out, rtl


def to_facing_pdf(images: list[Path], pdf: Path, rtl: bool, spreads: bool = False, dpi: int = 150):
    """PDF of the facing edition. Single pages are shown by viewers as
    two-page openings (original + translation), read right to left for a
    right-to-left book."""
    import pymupdf

    doc = pymupdf.open()
    for p in images:
        with Image.open(p) as im:
            w, h = im.size
        page = doc.new_page(width=w * 72 / dpi, height=h * 72 / dpi)
        page.insert_image(page.rect, filename=str(p))
    cat = doc.pdf_catalog()
    if not spreads:
        # pages 1+2, 3+4, ... are the openings: odd pages on the reading side
        doc.xref_set_key(cat, "PageLayout", "/TwoPageLeft")
    if rtl:
        doc.xref_set_key(cat, "ViewerPreferences", "<</Direction/R2L>>")
    doc.save(pdf, garbage=3, deflate=True)
    doc.close()
