"""Page pictures for the PDFs, made small.

A page photo or a page set over its photo went into the PDF as it came:
a full-size colour JPEG of 1-1.3 MB, so a book of 450 pages was a PDF of
almost 500 MB. Most book pages are black print on white paper, and saved
for what they are they take a tenth of that with no loss a reader can see:

* the picture is at most MAX_PX high (about 200 dpi on a page of 11 in;
  more than a screen or a home printer shows of it);
* a page with no colour in it (and no coloured mark) is grey, not RGB;
* a grey page that is nearly all paper and ink (print, not a photograph)
  is kept as 4 grey levels in a PNG: the letters keep their smooth edges
  and the paper has no JPEG noise round them. That is ~100 KB a page;
* anything else (a coloured picture, a photograph, a shaded page) is a
  JPEG at QUALITY.

The page in the PDF keeps its size: only the picture drawn on it is made
smaller.
"""
from __future__ import annotations

import io

import numpy as np
from PIL import Image

MAX_PX = 2200       # the longest side of a page picture
QUALITY = 78        # JPEG quality for pictures that are not plain print
GREY_CHROMA = 14    # a page whose colour differs less than this (99th percentile) is grey
PRINT_SHARE = 0.06  # at most this share of a grey page in mid-tones: plain print
LEVELS = 4          # grey levels of plain print


def _sample(a: np.ndarray, n: int = 400_000) -> np.ndarray:
    step = max(1, int(np.sqrt(a.shape[0] * a.shape[1] / n)))
    return a[::step, ::step]


def page_picture(im: Image.Image, max_px: int = MAX_PX, quality: int = QUALITY) -> tuple[bytes, str]:
    """(file bytes, "png" | "jpeg") of a page picture, small for a PDF."""
    im = im.convert("RGB") if im.mode not in ("RGB", "L") else im
    if max(im.size) > max_px:
        k = max_px / max(im.size)
        im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    a = np.asarray(im)
    grey = im.mode == "L"
    if not grey:
        s = _sample(a).astype(np.int16)
        chroma = np.abs(s[..., 0] - s[..., 1]) + np.abs(s[..., 1] - s[..., 2])
        # (a few strongly coloured pixels are a mark worth keeping: the margin line of the facing edition)
        grey = float(np.percentile(chroma, 99)) < GREY_CHROMA and float((chroma > 60).mean()) < 0.0003
        if grey:
            im = im.convert("L")
            a = np.asarray(im)
    buf = io.BytesIO()
    if grey:
        s = _sample(a)
        if float(((s > 40) & (s < 215)).mean()) <= PRINT_SHARE:
            step = 255 / (LEVELS - 1)
            q = (np.round(a / step) * step).astype(np.uint8)
            Image.fromarray(q, "L").save(buf, "PNG")
            return buf.getvalue(), "png"
    im.save(buf, "JPEG", quality=quality, optimize=True)
    return buf.getvalue(), "jpeg"


def insert_page_picture(page, rect, im: Image.Image, max_px: int = MAX_PX, quality: int = QUALITY) -> int:
    """Draw the picture into rect of a PyMuPDF page, small. Returns its bytes."""
    data, _ = page_picture(im, max_px, quality)
    page.insert_image(rect, stream=data)
    return len(data)
