"""Set page models on fresh pages of a vector PDF: real text (searchable,
selectable) in embedded fonts, the book's ornaments as clean images,
rules and boxes as lines. Each text line is shaped by MuPDF's HarfBuzz
(right to left, vowel points, mixed Hebrew and English), and placed and
justified here, so a page keeps its printed lines, indents and bold
lead words."""
from __future__ import annotations

import html
from functools import lru_cache

import pymupdf

from . import fonts as F

HAIR = " "


@lru_cache(maxsize=None)
def _archive():
    return pymupdf.Archive(str(F.FONT_DIR))


@lru_cache(maxsize=None)
def _css() -> str:
    return F.css_fonts() + "\np{margin:0;padding:0;line-height:1.0;white-space:normal}"


@lru_cache(maxsize=None)
def baseline_ratio(family: str) -> float:
    """Where the baseline of a one-line HTML box falls, per point of type."""
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_htmlbox(pymupdf.Rect(10, 10, 300, 100),
                      f"<p style=\"font-family:'{family}';font-size:20pt\">Hbה</p>",
                      css=_css(), archive=_archive())
    try:
        sp = pg.get_text("dict")["blocks"][0]["lines"][0]["spans"][0]
        return (sp["origin"][1] - 10) / 20.0
    except (IndexError, KeyError):
        return 0.9


def width(word: str, family: str, weight: int, size: float) -> float:
    return F.fitz_font(family, weight).text_length(word, fontsize=size)


class Line:
    """Words of one printed line: [(text, weight)], and how to set it."""

    def __init__(self, words, family: str, size: float, rtl: bool):
        self.words, self.family, self.size, self.rtl = words, family, size, rtl
        # the weight most of its words have (the paragraph's own)
        ws = [wt for _, wt in words] or [400]
        self.base_weight = max(set(ws), key=ws.count)

    def natural(self, size: float | None = None) -> float:
        size = size or self.size
        sp = width(" ", self.family, self.base_weight, size)
        return sum(width(w, self.family, wt, size) for w, wt in self.words) + sp * max(0, len(self.words) - 1)


def draw_line(page, line: Line, x0: float, x1: float, baseline: float, align: str, color=(0, 0, 0)) -> None:
    """Set one line between x0 and x1 (points). align: justify, start,
    end, center (start is the right edge for right-to-left text)."""
    size = line.size
    nat = line.natural(size)
    avail = x1 - x0
    if nat > avail * 1.002 and nat > 0:
        size = max(size * 0.6, size * avail / nat)
        nat = line.natural(size)
    gaps = max(0, len(line.words) - 1)
    n_pad = n_extra = 0
    if align == "justify" and gaps and nat < avail:
        hair = width(HAIR, line.family, line.base_weight, size) or 0.5
        extra = avail - nat
        if extra / gaps < 4 * size:  # (a line with one word and huge gaps stays as it is)
            total = int(extra / hair)
            n_pad, n_extra = divmod(total, gaps)
            nat += total * hair
    parts = []
    base = line.base_weight
    for i, (w, wt) in enumerate(line.words):
        t = html.escape(w)
        if F.face(line.family, wt) != F.face(line.family, base):
            t = f"<span style=\"font-family:'{F.face(line.family, wt)}'\">{t}</span>"
        parts.append(t)
    # spaces: the hair spaces that justify the line spread evenly
    seps = []
    for g in range(gaps):
        seps.append(" " + HAIR * (n_pad + (1 if g < n_extra else 0)))
    body = parts[0] if parts else ""
    for sep, t in zip(seps, parts[1:]):
        body += sep + t
    # where the line's ink goes
    if align == "center":
        a = x0 + (avail - nat) / 2
    elif (align == "end") == line.rtl:   # left-aligned
        a = x0
    else:
        a = x1 - nat
    slack = 2 + 0.05 * nat
    d = "rtl" if line.rtl else "ltr"
    top = baseline - baseline_ratio(line.family) * size
    if line.rtl:
        rect = pymupdf.Rect(a - slack, top, a + nat + 0.5, top + size * 1.6)
    else:
        rect = pymupdf.Rect(a - 0.5, top, a + nat + slack, top + size * 1.6)
    col = "#%02x%02x%02x" % tuple(int(c * 255) for c in color)
    page.insert_htmlbox(rect, f"<p dir=\"{d}\" style=\"font-family:'{F.face(line.family, line.base_weight)}';font-size:{size:.2f}pt;"
                              f"text-align:{'right' if line.rtl else 'left'};color:{col}\">{body}</p>",
                        css=_css(), archive=_archive(), scale_low=1)


def break_lines(words, family: str, size: float, widths) -> list[list]:
    """Greedy line breaking. widths(i): the room on line i."""
    lines, cur, cur_w = [], [], 0.0
    sp = width(" ", family, 400, size)
    for w, wt in words:
        ww = width(w, family, wt, size)
        room = widths(len(lines))
        if cur and cur_w + sp + ww > room:
            lines.append(cur)
            cur, cur_w = [], 0.0
        cur.append((w, wt))
        cur_w += (sp if len(cur) > 1 else 0) + ww
    if cur:
        lines.append(cur)
    return lines
