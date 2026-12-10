"""One type size per role on a page, and running heads set as one phrase.

A translation set in place is shrunk until it fits the box its source had.
Done box by box, neighbouring paragraphs of the same body text come out in
different sizes (English runs longer than Hebrew by a different amount in
every paragraph, and OCR line heights are noisy), a few words in a roomy box
become display type, and a word in a scrap of a box becomes a speck.

Here the page is planned as a whole instead. Every segment is first fitted
on its own, as before. The fitted sizes of a stream's body text then give
that stream one size: a low percentile, so most paragraphs fit at it as they
are. Headings, the running head and the foot take their size from it. A
paragraph that cannot fit at its role's size closes up its lines, then
shrinks by a bounded amount (see render.typeset for how).

The running head of a page is often several segments, one per word or group
of words, each with its own translation. Set each in its source's place and
a left-to-right reader meets the words of a right-to-left head backwards.
The pieces of a head row are joined here, in the source's reading order, into
one line centred over the row. The page number stays at its corner, and the
title of a margin column (the name of a commentary over the outer column of
a Gemara page) stays over its column.

Everything here works on layout dicts only (no images), so it can be tested
on made-up pages. It is used for left-to-right translations; the
right-to-left render is as it was.
"""
from __future__ import annotations

import re

import numpy as np

LEAD = 1.05         # line pitch per unit of type size, when a role's size is set
TIGHT_LEAD = 0.96   # ... closed up to this before the type is made smaller
ROLE_PCT = 25       # share (%) of a stream's body text that may have to shrink
SHRINK = 0.8        # a segment shrinks to this share of its role's size, no further
HEADING_MAX = 1.3   # headings and running heads: at most this times the body size
BOOK_SLACK = 1.1    # a page's body size may be this much over the book's usual one

# a page number: "164", "2b", "[12]", "xiv", "XIV": a roman numeral as such,
# so words made of the same letters ("civil", "ill") are not taken for one
_ROMAN = r"(?:x{0,3}(?:ix|iv|v?i{0,3})|c{0,3}(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3}))"
# lower case roman numerals, or upper case of two letters and more (a lone
# "I" or "C" is a word or an initial more often than a page number)
PAGE_NO = re.compile(r"[\[(]?(\d{1,4}[a-z]?|(?=[ivxlc])" + _ROMAN + r"|(?=[IVXLC]{2})" + _ROMAN.upper() + r")[\]).:]?")
HEBREW = re.compile(r"[\u0590-\u05ff]")
# a Hebrew page or daf number: letters in the order of their values
# (hundreds, tens, ones: "קכג", "יז", "טו", "ב"), maybe with a geresh or
# gershayim, or the amud's dot or colon ("ב.", "ב:"); a word ("פרק", "כל")
# has its letters out of that order
HEB_NO = re.compile(r"[\[(]?(?:ת{0,2}[קרש]?[יכלמנסעפצ]?[א-ט]?|ת{0,2}[קרש]?ט[וז])[\]).:]?")


def _plain(text: str) -> str:
    return " ".join((text or "").replace("**", "").replace("__", "").split())


def is_page_number(text: str) -> bool:
    t = _plain(text)
    if PAGE_NO.fullmatch(t):
        return True
    letters = re.sub(r"[^\u05d0-\u05ea]", "", t)
    # (a gematria of 4 letters at most; "יה" and "יו" are written "טו", "טז")
    bare = re.sub("['\"\u05f3\u05f4]", "", t)  # geresh and gershayim
    return bool(letters) and len(letters) <= 4 and letters not in ("יה", "יו") and bool(HEB_NO.fullmatch(bare))


def _height(seg: dict) -> float:
    return float(np.median([l["height"] for l in seg["lines"]]))


def source_rtl(layout: dict) -> bool:
    """Was the page written right to left? The extractor's word for it, or
    else the script of its source text (older layouts have no "direction")."""
    if layout.get("direction") in ("rtl", "ltr"):
        return layout["direction"] == "rtl"
    text = "".join(s.get("text") or "" for s in layout["segments"] if s.get("kind") != "skip")
    letters = sum(c.isalpha() for c in text)
    return bool(letters) and len(HEBREW.findall(text)) > 0.5 * letters


def fold(layout: dict, every: list[dict]) -> int:
    """x of the fold of a photographed spread, or 0 for a single page: the
    extractor's gutter, the page option, or, for a wide photo of a layout
    that has neither, its middle (older extractors did not record one)."""
    opts = layout.get("options") or {}
    if "fold" in opts:
        return int(opts["fold"] or 0)
    if "gutter" in layout:
        return int(layout["gutter"] or 0)
    if any(isinstance(s.get("stream"), str) and ":" in s["stream"] for s in every):
        return 0  # the streams say which page a segment is on
    size = layout.get("size")
    if size and size[0] > 1.15 * size[1]:
        return size[0] // 2
    return 0


def _page_of(seg: dict, gutter: int) -> object:
    """Which book page of a photographed spread a segment is on: the page
    part of its stream id ("1:0" -> "1"), or its side of the fold."""
    st = seg.get("stream")
    if isinstance(st, str) and ":" in st:
        return st.split(":")[0]
    if gutter:
        return "L" if (seg["bbox"][0] + seg["bbox"][2]) / 2 < gutter else "R"
    return ""


# ---------------------------------------------------------------- running heads
def head_rows(layout: dict, segs: list[dict] | None = None) -> list[dict]:
    """The running heads of a page, row by row. Each row is
    {"pieces": the segments of the head phrase in the source's reading order,
     "numbers": page numbers (a short token at an end of the row),
     "titles": titles of a narrow column below (not part of the phrase)}.
    segs: the segments to take heads from (default: every translated one)."""
    every = [s for s in layout["segments"] if s.get("kind") != "skip"]
    if segs is None:
        segs = [s for s in every if s.get("he")]
    heads = [s for s in segs if s.get("role") == "head" and _plain(s.get("he")) and s.get("rotate") is None]
    rtl = source_rtl(layout)
    gutter = fold(layout, every)
    page_w = (layout.get("size") or [max(s["bbox"][2] for s in every)])[0]
    by_page: dict = {}
    for s in heads:
        by_page.setdefault(_page_of(s, gutter), []).append(s)
    rows = []
    for group in by_page.values():
        # rows: a head on a slanted photo steps down from piece to piece, so
        # pieces are chained by the distance between their middles
        group.sort(key=lambda s: (s["bbox"][1] + s["bbox"][3]) / 2)
        chains = [[group[0]]]
        for s in group[1:]:
            prev = chains[-1][-1]
            gap = (s["bbox"][1] + s["bbox"][3]) / 2 - (prev["bbox"][1] + prev["bbox"][3]) / 2
            if gap > 1.0 * max(_height(s), _height(prev)):
                chains.append([])
            chains[-1].append(s)
        for row in chains:
            # reading order: from the right for a right-to-left source
            row.sort(key=lambda s: -(s["bbox"][0] + s["bbox"][2]) if rtl else (s["bbox"][0] + s["bbox"][2]))
            # peel page numbers and column titles off the outer ends of the
            # row (a column's title may stand outside the page number)
            rest, numbers, titles = list(row), [], []
            peeled = True
            while peeled and len(rest) > 1:
                peeled = False
                for end in (0, -1):
                    if len(rest) < 2:
                        break
                    s = rest[end]
                    if is_page_number(s["he"]):
                        numbers.append(s)
                    elif _column_title(s, row, every, page_w) is not None:
                        titles.append(s)
                    else:
                        continue
                    rest.pop(end)
                    peeled = True
            rows.append({"pieces": rest, "numbers": numbers, "titles": titles})
    return rows


def _column_title(seg: dict, row: list[dict], every: list[dict], page_w: int):
    """Is this piece of a head row the title of a narrow column under it (a
    commentary's name over a margin column), not a part of the running head?
    It is in smaller type than the head, and the text below it is a narrow
    column that it stands within. Returns that column's stream id, or None."""
    big = max(_height(o) for o in row if o is not seg)
    if _height(seg) > 0.75 * big:
        return None
    x0, _, x1, y1 = seg["bbox"]
    under: dict = {}
    for o in every:
        if o.get("role") in ("head", "foot") or o.get("stream") is None or o["bbox"][1] < y1 - 5:
            continue
        if min(x1, o["bbox"][2]) - max(x0, o["bbox"][0]) > 0.5 * (x1 - x0):
            under.setdefault(o["stream"], []).append(o["bbox"])
    if not under:
        return None
    stream = min(under, key=lambda st: min(b[1] for b in under[st]))  # the column nearest below
    a, b = min(bx[0] for bx in under[stream]), max(bx[2] for bx in under[stream])
    tol = 0.02 * page_w
    if b - a < 0.2 * page_w and a - tol <= x0 and x1 <= b + tol:
        return stream
    return None


def heading_rows(layout: dict, segs: list[dict]) -> list[list[dict]]:
    """Headings that OCR gave word by word: one-line heading segments of a
    stream that stand on one row with no more than a word gap between them,
    in the source's reading order. Only rows of two pieces and more."""
    rtl = source_rtl(layout)
    hs = [s for s in segs if s.get("role") == "heading" and len(s["lines"]) == 1 and _plain(s.get("he"))
          and s.get("rotate") is None]
    hs.sort(key=lambda s: s["bbox"][0])
    rows: list[list[dict]] = []
    for s in hs:
        for row in rows:
            last = row[-1]
            h = max(_height(s), _height(last))
            if (s.get("stream") == last.get("stream") and 0 <= s["bbox"][0] - last["bbox"][2] < h
                    and abs((s["bbox"][1] + s["bbox"][3]) - (last["bbox"][1] + last["bbox"][3])) < h):
                row.append(s)
                break
        else:
            rows.append([s])
    return [row[::-1] if rtl else row for row in rows if len(row) > 1]


def merge_heads(layout: dict, segs: list[dict]) -> list[dict]:
    """Join the pieces of every head row into one segment: the first piece in
    reading order takes the whole phrase and a one-line box over the row's
    span, centred; the other pieces keep nothing to set (their source words
    are still erased). A heading given word by word is joined the same way
    (it keeps its own alignment). Returns head_rows(), for the sizes. Call
    it after the source text has been erased: the joined box covers the
    paper between the pieces too."""
    rows = head_rows(layout, segs)
    every = [s for s in layout["segments"] if s.get("kind") != "skip"]
    page_w = (layout.get("size") or [max(s["bbox"][2] for s in every)])[0]
    for row in rows + [{"pieces": r, "heading": True} for r in heading_rows(layout, segs)]:
        pieces = row["pieces"]
        for s in row.get("titles", []):
            # (it may take two lines over its column, as it did, and is sized with that column)
            s["column_title"] = _column_title(s, pieces + row["numbers"] + row["titles"], every, page_w)
        if not pieces:
            continue
        first = pieces[0]
        if not row.get("heading"):
            first["align"] = "center"  # (a head in one piece too: centred over its span)
        if len(pieces) < 2:
            continue
        x0 = min(s["bbox"][0] for s in pieces)
        x1 = max(s["bbox"][2] for s in pieces)
        y0 = int(np.median([s["bbox"][1] for s in pieces]))
        y1 = int(np.median([s["bbox"][3] for s in pieces]))
        text = " ".join(s["he"].strip() for s in pieces)
        if text.count("**") % 2:
            text += "**"
        line = {"bbox": [x0, y0, x1, y1], "text": "", "conf": 100,
                "height": int(np.median([_height(s) for s in pieces]))}
        for s in pieces[1:]:
            s["he"] = ""
            s["lines_merged_into"] = first["id"]
        first.update(he=text, bbox=[x0, y0, x1, y1], lines=[line])
        first.pop("x1", None)
    return rows


def head_text(layout: dict, segs: list[dict]) -> list[str]:
    """The running head of a page as the facing edition's running pages give
    it: each row's phrase in reading order, then its page number, then the
    titles of margin columns."""
    out = []
    for row in head_rows(layout, segs):
        phrase = " ".join(_plain(s["he"]) for s in row["pieces"])
        out += [t for t in [phrase] + [_plain(s["he"]) for s in row["numbers"] + row["titles"]] if t]
    return out


# ---------------------------------------------------------------- role sizes
def _percentile(sizes: list[float], weights: list[float], pct: float) -> float:
    """The size below which pct% of the weight lies."""
    order = np.argsort(sizes)
    cum = np.cumsum(np.array(weights, float)[order])
    i = int(np.searchsorted(cum, pct / 100.0 * cum[-1]))
    return float(np.array(sizes, float)[order][min(i, len(order) - 1)])


def body_sizes(layout: dict, segs: list[dict], natural: dict) -> dict:
    """{stream id: (body size, source size)} from the sizes the segments
    fitted at on their own (natural: segment id -> size). The body size is
    a low percentile of the paragraphs' sizes, by amount of text, so most of
    the text fits at it. Paragraphs of two lines and more decide; one-line
    segments (a paragraph's short last line, a scrap) only where there is
    nothing else. Source size: the height of the stream's letters, so the
    pages of a book can be compared whatever their photo's scale."""
    groups: dict = {}
    for s in segs:
        if s.get("stream") is None or s.get("role") in ("head", "foot", "heading") or s["id"] not in natural:
            continue
        groups.setdefault(s["stream"], []).append(s)
    out = {}
    for st, group in groups.items():
        body = [s for s in group if len(s["lines"]) > 1] or group
        size = _percentile([natural[s["id"]] for s in body], [max(1, len(s["he"])) for s in body], ROLE_PCT)
        src = float(np.median([l.get("body") or 0.6 * l["height"] for s in body for l in s["lines"]]))
        out[st] = (size, src)
    # notes and commentary are not set larger than the text they belong to
    levels = {st["id"]: st.get("level", 0) for st in layout.get("streams", [])}
    for st, (size, src) in list(out.items()):
        main = [out[o][0] for o in out if o != st and str(o).split(":")[0] == str(st).split(":")[0]
                and levels.get(o, 0) == 0 and levels.get(st, 0) > 0]
        if main:
            out[st] = (min(size, max(main)), src)
    return out


def book_ratios(pages: list[tuple[dict, dict]]) -> dict:
    """{stream level: body size per unit of source letter height}, the median
    over the pages of a book. pages: (layout, body_sizes of it) of each."""
    ratios: dict = {}
    for layout, sizes in pages:
        levels = {st["id"]: st.get("level", 0) for st in layout.get("streams", [])}
        for st, (size, src) in sizes.items():
            if src > 0:
                ratios.setdefault(levels.get(st, 0), []).append(size / src)
    return {lv: float(np.median(r)) for lv, r in ratios.items()}


def chars_of(page: str, chars: dict) -> int:
    return sum(n for st, n in chars.items() if str(st).split(":")[0] == page)


def role_targets(layout: dict, segs: list[dict], natural: dict, heads: list[dict] | None = None,
                 manual=(), book: dict | None = None) -> dict:
    """{segment id: (size to set it at, size it may shrink to)} for the
    segments that take their role's size. natural: the size each fitted at on
    its own. manual: ids sized by hand in the translation file (left alone,
    like segments outside any stream). book: book_ratios(), to hold a page
    whose text happens to fit larger to the size of the book's other pages.
    heads: what merge_heads() returned (call it first: a joined head is
    sized as one line, and its page number no larger than it)."""
    sizes = body_sizes(layout, segs, natural)
    levels = {st["id"]: st.get("level", 0) for st in layout.get("streams", [])}
    if book:
        for st, (size, src) in sizes.items():
            r = book.get(levels.get(st, 0))
            if r and src > 0:
                # (letter heights are whole pixels: within the slack, pages are left alone)
                sizes[st] = (min(size, max(8.0, round(BOOK_SLACK * r * src))), src)
    gutter = fold(layout, [s for s in layout["segments"] if s.get("kind") != "skip"])
    # the main text of each book page: its level-0 stream, or the one with most text
    main: dict = {}
    chars: dict = {}
    for s in segs:
        if s.get("stream") in sizes and s.get("role") not in ("head", "foot"):
            chars[s["stream"]] = chars.get(s["stream"], 0) + len(s["he"])
    for st in sorted(sizes, key=lambda st: (levels.get(st, 0) != 0, -chars.get(st, 0))):
        main.setdefault(str(st).split(":")[0], sizes[st][0])
    # a head or foot with no stream is known only by its side of the fold
    # ("L"/"R"), or not at all on a single page: give those keys the size of
    # the main text on that side, or of the page's only main text
    side: dict = {}
    for s in segs:
        if s.get("stream") in sizes and s.get("role") not in ("head", "foot"):
            side.setdefault(str(s["stream"]).split(":")[0], []).append((s["bbox"][0] + s["bbox"][2]) / 2)
    for page, xs in side.items():
        if gutter and page in main:
            main.setdefault("L" if np.median(xs) < gutter else "R", main[page])
    if len(set(main.values())) == 1 or (main and not gutter):
        main.setdefault("", max(main.values()) if gutter else main[max(main, key=lambda p: chars_of(p, chars))])
    headings: dict = {}
    for s in segs:
        if s.get("role") == "heading" and s.get("stream") in sizes and s["id"] in natural and s["id"] not in manual:
            headings.setdefault(s["stream"], []).append(natural[s["id"]])
    out = {}
    for s in segs:
        sid = s["id"]
        if sid in manual or sid not in natural or s.get("rotate") is not None:
            continue
        role = s.get("role") or ""
        page_size = main.get(str(_page_of(s, gutter)))
        if role == "head":
            # about the source's size (what it fitted at, on one line), but
            # not out of scale with the text of the page
            if page_size:
                out[sid] = (max(8, int(min(natural[sid], HEADING_MAX * page_size))), 8)
        elif role == "foot":
            if page_size:
                out[sid] = (max(8, int(min(natural[sid], page_size))), 8)
        elif s.get("stream") in sizes:
            size = sizes[s["stream"]][0]
            floor = max(8, int(np.ceil(SHRINK * size)))
            if role == "heading":
                # one size for the stream's headings: what they fitted at,
                # between the body size and a little over it
                size = min(HEADING_MAX * size, max(size, float(np.median(headings[s["stream"]]))))
            out[sid] = (max(8, int(size)), floor)
    # the page number and a column's title are not set larger than the head beside them
    for row in heads or []:
        phrase = [out[s["id"]][0] for s in row["pieces"][:1] if s["id"] in out]
        for s in row["numbers"] + row["titles"]:
            if phrase and s["id"] in out:
                out[s["id"]] = (min(out[s["id"]][0], phrase[0]), 8)
            col = sizes.get(s.get("column_title"))
            if col and s["id"] in out:  # a column's title: in scale with its column
                out[s["id"]] = (max(8, min(out[s["id"]][0], int(HEADING_MAX * col[0]))), 8)
    return out
