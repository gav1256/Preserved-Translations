"""Set page models on fresh pages of a vector PDF: real text (searchable,
selectable) in embedded fonts, the book's ornaments as clean images,
rules and boxes as lines. Each text line is shaped by MuPDF's HarfBuzz
(right to left, vowel points, mixed Hebrew and English) and justified by
it, and placed here, so a page keeps its printed lines, indents and bold
lead words."""
from __future__ import annotations

import html
import re
from functools import lru_cache

import pymupdf

from . import fonts as F

# a line is justified by MuPDF itself (text-align: justify), which only
# stretches a line that is followed by another: an unseen picture as wide as
# the box is that next line. The text layer keeps one plain space between
# words, so a phrase can be searched and copied (hair spaces broke both).
_SPACER = ('<img src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" '
           'style="width:%.1fpt;height:0">')
# MuPDF writes the fi, fl and ff ligatures of the Latin face into the text layer
# as other letters ("first" reads "ϥrst": no search finds it, a copy is wrong),
# so they are not formed
_LIGATURE = re.compile(r"f(?=[fil])")
MIN_SPACE = 0.6     # a line too long for its box closes its word spaces up to this much ...
TIGHT_SPACE = 0.75  # ... and a paragraph's size is chosen so most lines need no more than this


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

    def natural(self, size: float | None = None, space: float = 1.0) -> float:
        """Width at `size`, with its word spaces at `space` of their own width."""
        size = size or self.size
        sp = width(" ", self.family, self.base_weight, size) * space
        return sum(width(w, self.family, wt, size) for w, wt in self.words) + sp * max(0, len(self.words) - 1)


def fit_factor(lines, tight: float = TIGHT_SPACE, q: float = 0.92) -> float:
    """One size factor (<= 1) for lines set together, [(Line, room)]: nearly
    all of them (the share q) fit their room with word spaces no tighter
    than `tight`. So a paragraph has one type size, not a size per line."""
    rs = sorted(l.natural(space=tight) / room for l, room in lines if room > 0 and l.words)
    if not rs:
        return 1.0
    r = rs[min(len(rs) - 1, int(q * len(rs)))] if len(rs) >= 6 else rs[-1]
    return min(1.0, 1.0 / r) if r > 0 else 1.0


def _body(line: Line, space: float) -> str:
    base = line.base_weight
    parts = []
    for w, wt in line.words:
        # (an empty element between the letters keeps fi, fl, ff apart)
        t = _LIGATURE.sub("f<i></i>", html.escape(w))
        if F.face(line.family, wt) != F.face(line.family, base):
            t = f"<span style=\"font-family:'{F.face(line.family, wt)}'\">{t}</span>"
        parts.append(t)
    # a tighter word space is a space in smaller type: still one plain space in the text
    sep = " " if space >= 0.995 else f"<span style=\"font-size:{space * 100:.1f}%\"> </span>"
    return sep.join(parts)


def draw_line(page, line: Line, x0: float, x1: float, baseline: float, align: str, color=(0, 0, 0)) -> dict:
    """Set one line between x0 and x1 (points). align: justify, start,
    end, center (start is the right edge for right-to-left text). A line
    wider than its room closes its word spaces (to MIN_SPACE at most);
    only if that is not enough is it set smaller. Returns how it was set:
    {"size", "space", "justified"}."""
    size = line.size
    avail = x1 - x0
    gaps = max(0, len(line.words) - 1)
    d = "rtl" if line.rtl else "ltr"
    col = "#%02x%02x%02x" % tuple(int(c * 255) for c in color)
    space = 1.0

    def fit(room):
        nonlocal size, space
        space = 1.0
        nat = line.natural(size)
        if nat > room and gaps:
            sp = nat - line.natural(size, 0.0)
            space = max(MIN_SPACE, 1.0 - (nat - room) / sp) if sp > 0 else 1.0
            nat = line.natural(size, space)
        if nat > room * 1.002 and nat > 0:
            size = max(size * 0.6, size * room / nat)
            nat = line.natural(size, space)
        return nat

    def put(rect, body, style):
        return page.insert_htmlbox(
            rect, f"<p dir=\"{d}\" style=\"font-family:'{F.face(line.family, line.base_weight)}';"
                  f"font-size:{size:.2f}pt;text-align:{style};color:{col}\">{body}</p>",
            css=_css(), archive=_archive(), scale_low=1)

    nat = fit(avail)
    top = baseline - baseline_ratio(line.family) * size
    if align == "justify" and gaps and (avail - nat) / gaps < 4 * size:
        # (a line with one word and huge gaps stays as it is)
        room = avail
        for _ in range(4):
            # MuPDF shapes the line itself (kerning, marks): if it finds it too long
            # for the box it would break it, so the box holds one line only and a
            # line that did not go in is tried again a little tighter
            nat = fit(room * 0.999)
            top = baseline - baseline_ratio(line.family) * size
            # (MuPDF keeps one point clear inside each side of the box)
            rect = pymupdf.Rect(x0 - 1, top, x1 + 1, top + size * 2.7)
            spare, _ = put(rect, _body(line, space) + _SPACER % (avail - 0.5), "justify")
            if spare >= 0:
                return {"size": size, "space": space, "justified": True}
            room *= 0.98
        nat = fit(avail * 0.97)
        top = baseline - baseline_ratio(line.family) * size
    # where the line's ink goes
    if align == "center":
        a = x0 + (avail - nat) / 2
    elif (align == "end") == line.rtl:   # left-aligned
        a = x0
    else:
        a = x1 - nat
    slack = 2 + 0.05 * nat
    if line.rtl:
        rect = pymupdf.Rect(a - slack, top, a + nat + 0.5, top + size * 1.6)
    else:
        rect = pymupdf.Rect(a - 0.5, top, a + nat + slack, top + size * 1.6)
    put(rect, _body(line, space), "right" if line.rtl else "left")
    return {"size": size, "space": space, "justified": False}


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
