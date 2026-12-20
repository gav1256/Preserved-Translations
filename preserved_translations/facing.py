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
import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from sefer_ocr import preprocess

from . import sizes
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


TEXT_KEY = "pt_text_lines"  # a page picture's text lines, kept in its .info until it is saved


def _fit_height(im: Image.Image, h: int) -> Image.Image:
    if im.height == h:
        return im
    lines = im.info.get(TEXT_KEY)
    f = h / im.height
    im = im.resize((max(1, round(im.width * f)), h), Image.LANCZOS)
    if lines is not None:
        im.info[TEXT_KEY] = _moved(lines, 0, f)
    return im


def _moved(lines: list[dict], dx: float, f: float = 1.0, x_range: tuple | None = None) -> list[dict]:
    """Text lines shifted by dx and scaled by f; x_range keeps only the lines
    whose middle lies in it (one book page of an opening)."""
    out = []
    for ln in lines or []:
        x0, y0, x1, y1 = ln["box"]
        if x_range and not x_range[0] <= (x0 + x1) / 2 < x_range[1]:
            continue
        out.append({"box": [round((x0 + dx) * f), round(y0 * f), round((x1 + dx) * f), round(y1 * f)],
                    "text": ln["text"]})
    return out


def _ocr_lines(lay: dict) -> list[dict]:
    """The original page's OCR lines in reading order."""
    from .learn import reading_segments
    return [{"box": list(l["bbox"]), "text": l["text"]} for sg in reading_segments(lay)
            for l in sg.get("lines", []) if l.get("text") and not sg.get("lines_merged_into")]


# ---------------------------------------------------------------- running pages

# A translation set back in place has only the room the source text had.
# English needs far more room than the terse Aramaic of a Gemara page, and the
# in-place render shrinks it until it fits, below what can be read. Such a
# page is given instead as running text over as many facing pages as it
# needs, with the original repeated opposite each one and a thin line in the
# margin beside the source lines that the facing page translates (as ArtScroll
# marks its Gemara pages). The line is drawn only on white paper beside the
# text, never over it.

TIGHT_XHEIGHT = 0.0042   # English x-height below this share of the page height ...
TIGHT_SHARE = 0.35       # ... for this share of a page's translated text: too tight
X_HEIGHT = 0.47          # x-height of the serif face, per unit of type size
MARK_COLOR = (60, 110, 190)


def page_is_tight(fit: dict, x_range: tuple[int, int], page_h: int) -> bool:
    """Did the in-place render (fit: its .fit.json) have to set this book
    page's translation too small to read?"""
    a, b = x_range
    tot = small = 0
    for f in fit.values():
        cx = (f["bbox"][0] + f["bbox"][2]) / 2
        if not a <= cx < b:
            continue
        tot += f["chars"]
        if X_HEIGHT * f["size"] < TIGHT_XHEIGHT * page_h:
            small += f["chars"]
    return tot > 0 and small > TIGHT_SHARE * tot


def _passages(lay: dict, x_range: tuple[int, int]) -> tuple[list[dict], list[str]]:
    """The translated text of one book page in reading order: per paragraph
    its stream's label, its text and its source lines. Running heads and
    page numbers come back apart."""
    a, b = x_range
    segs = [s for s in lay["segments"] if a <= (s["bbox"][0] + s["bbox"][2]) / 2 < b]
    def clean(t):
        t = " ".join((t or "").split())
        return t + " **" if t.count("**") % 2 else t  # bold closes at the segment's end

    # running head in reading order across the page (each word of it may be
    # a segment of its own), then the foot
    rtl_src = sizes.source_rtl(lay)
    hs = sorted((s for s in segs if s.get("role") == "head" and clean(s.get("he")).strip()),
                key=lambda s: (s["bbox"][1] // 40, -s["bbox"][2] if rtl_src else s["bbox"][0]))
    heads = [clean(s["he"]).replace("**", "").strip() for s in hs]
    if rtl_src:
        # as the in-place render sets it: the pieces of the head as one
        # phrase, then the page number, then a margin column's title
        heads = sizes.head_text(lay, hs)
    heads += [clean(s["he"]).replace("**", "").strip() for s in segs
              if s.get("role") == "foot" and clean(s.get("he")).strip()]
    by_para: dict[str, list[dict]] = {}
    for s in segs:
        if s.get("role") in ("head", "foot") or s.get("kind") == "skip":
            continue
        by_para.setdefault(s.get("para") or s["id"], []).append(s)
    labels = {}
    order = []
    for st in lay.get("streams", []):
        for pid in st["paragraphs"]:
            if pid in by_para and pid not in labels:
                labels[pid] = st.get("label", "")
                order.append(pid)
    order += [pid for pid in by_para if pid not in labels]  # older layouts: no streams
    out = []
    for pid in order:
        ss = by_para[pid]
        # an untranslated segment (OCR noise, a scrap) is left out: the
        # running text is a translation, and its lines are not marked
        ss = [s for s in ss if (s.get("he") or "").strip()]
        text = " ".join(clean(s["he"]) for s in ss)
        text = " ".join(text.split())
        if not text:
            continue
        lines = [l["bbox"] for s in ss for l in s["lines"]]
        out.append({"label": labels.get(pid, ""), "text": text, "lines": lines,
                    "role": ss[0].get("role", ""), "stream": ss[0].get("stream")})
    return out, heads


STREAM_TITLES = {
    "central text": "Gemara",
    "commentary column (right side)": "Commentary, right column",
    "commentary column (left side)": "Commentary, left column",
    "margin notes (right side)": "Margin notes, right",
    "margin notes (left side)": "Margin notes, left",
}
NAMED = re.compile(r"^\W*\[?(Rashi|Tosafot|Tosafos|Rabbeinu Chananel|Rashbam|Ran|Rosh|Mishnah)\b")


def _stream_title(label: str) -> str:
    if label in STREAM_TITLES:
        return STREAM_TITLES[label]
    return label[:1].upper() + label[1:] if label else ""


def running_pages(lay: dict, original: Image.Image, x_range: tuple[int, int],
                  src_rtl: bool | None = None) -> list[tuple[Image.Image, Image.Image]]:
    """(original with the margin line, page of running translation) for each
    of the facing pages one book page needs. src_rtl: the original reads
    right to left (its margin line goes on the right of its lines)."""
    from .render import (draw_line, draw_line_ltr, font, lfont, parse_runs, rtl_text, word_width,
                         word_width_ltr)

    a, b = x_range
    W, H = b - a, original.height
    passages, heads = _passages(lay, x_range)
    if not passages:
        return []
    ltr = not rtl_text(p["text"] for p in passages)
    wwidth = word_width_ltr if ltr else word_width
    size = max(12, int(0.0112 * H))
    lead = 1.32 * size
    mx, top, bottom = 0.09 * W, 0.075 * H, H - 0.07 * H
    width = W - 2 * mx
    sp = (lfont if ltr else font)("regular", size).getlength(" ")

    # lay the words out: (page, kind, words, y offsets later); each passage
    # remembers where its words went, to mark its source lines
    pages: list[list[tuple]] = [[]]
    y = top + size
    cover = []  # per passage: [(page, first word, last word)]
    prev_label = None

    def new_page():
        nonlocal y
        pages.append([])
        y = top + size

    if src_rtl is None:
        src_rtl = sizes.source_rtl(lay)
    # a stream is titled by the commentary it names in its first words
    # ("[Rashi] ..."), else by where it stands; one stream needs no title
    titles = {}
    for p in passages:
        if p["label"] not in titles:
            m = NAMED.match(p["text"])
            titles[p["label"]] = m.group(1) if m else _stream_title(p["label"])
    if len(set(titles.values())) < 2:
        titles = {k: "" for k in titles}

    for pi, p in enumerate(passages):
        title = titles[p["label"]]
        if title and title != prev_label:
            if y > top + size:
                y += 0.5 * lead
            if y + 2.5 * lead > bottom:
                new_page()
            pages[-1].append(("title", [(title, "bold", wwidth(title, "bold", int(size * 0.9)))], y, False))
            y += 1.25 * lead
        prev_label = title
        words = [(w, st, wwidth(w, st, size)) for w, st in parse_runs(p["text"])]
        cur, cur_w, n_done, spans = [], 0.0, 0, []
        start_page, start_word = len(pages) - 1, 0
        indent = 1.6 * size if pages[-1] and pages[-1][-1][0] != "title" else 0.0
        for i, (w, st, ww) in enumerate(words):
            room = width - (indent if n_done == 0 else 0)
            if cur and cur_w + sp + ww > room:
                if y > bottom:
                    spans.append((start_page, start_word, i - len(cur)))
                    new_page()
                    start_page, start_word = len(pages) - 1, i - len(cur)
                pages[-1].append(("line", cur, y, n_done == 0 and indent))
                y += lead
                n_done += len(cur)
                cur, cur_w = [], 0.0
            cur.append((w, st, ww))
            cur_w += (sp if len(cur) > 1 else 0) + ww
        if cur:
            if y > bottom:
                spans.append((start_page, start_word, len(words) - len(cur)))
                new_page()
                start_page, start_word = len(pages) - 1, len(words) - len(cur)
            pages[-1].append(("last", cur, y, n_done == 0 and indent))
            y += lead
        spans.append((start_page, start_word, len(words)))
        cover.append((len(words), spans))
        y += 0.35 * lead
    pages = [pg for pg in pages if pg]

    out = []
    n = len(pages)
    from .render import record_lines
    for j, items in enumerate(pages):
        im = Image.new("RGB", (W, H), (255, 255, 255))
        d = ImageDraw.Draw(im)
        record_lines()  # the page's lines, for the PDF's text layer
        color = (25, 25, 25)
        if heads:
            hs = int(size * 0.8)
            hwords = [(w, st, wwidth(w, st, hs)) for w, st in parse_runs((" \u00b7 " if ltr else " | ").join(heads))]
            hsp = sp * 0.8
            hw = sum(ww for _, _, ww in hwords) + hsp * (len(hwords) - 1)
            hx = max(mx, (W - hw) / 2)
            if ltr:
                draw_line_ltr(d, hwords, hx, hw, top - 0.9 * lead, hs, (110, 110, 110), False, hsp)
            else:
                draw_line(d, hwords, hx + hw, hw, top - 0.9 * lead, hs, (110, 110, 110), False, hsp)
        for kind, line, yy, ind in items:
            if kind == "title":
                ts = int(size * 0.9)
                tw = line[0][2]
                if ltr:
                    draw_line_ltr(d, line, mx, tw, yy, ts, (70, 70, 70), False, sp)
                else:
                    draw_line(d, line, W - mx, tw, yy, ts, (70, 70, 70), False, sp)
                continue
            ind = ind or 0.0
            if ltr:
                draw_line_ltr(d, line, mx + ind, width - ind, yy, size, color, kind == "line", sp)
            else:
                draw_line(d, line, W - mx - ind, width - ind, yy, size, color, kind == "line", sp)
        if n > 1:
            ft = f"({j + 1} / {n})"
            fs = int(size * 0.75)
            fw = wwidth(ft, "regular", fs)
            (draw_line_ltr if ltr else draw_line)(d, [(ft, "regular", fw)], (W - fw) / 2 if ltr else (W + fw) / 2,
                                                   fw, H - 0.035 * H, fs, (120, 120, 120), False, sp)
        im.info[TEXT_KEY] = [{"box": ln["box"], "text": ln["text"]} for ln in record_lines(False)]
        orig = original.crop((a, 0, b, H)).copy()
        if n > 1:
            marks = []
            # a mark goes beside the column, not beside a scrap of a line
            # in it: each marked line is widened to its stream's lines on
            # the same row
            by_stream: dict = {}
            for sg in lay["segments"]:
                if sg.get("stream") is not None:
                    by_stream.setdefault(sg["stream"], []).extend(l["bbox"] for l in sg["lines"])

            def widen(box, stream):
                x0, y0, x1, y1 = box
                row = [o for o in by_stream.get(stream, []) if a <= (o[0] + o[2]) / 2 < b and
                       min(o[3], y1) - max(o[1], y0) > 0.5 * min(o[3] - o[1], y1 - y0)
                       and abs(o[0] - x0) + abs(o[2] - x1) < 1.5 * (b - a)]
                if not row:
                    return box
                return [min([x0] + [o[0] for o in row]), y0, max([x1] + [o[2] for o in row]), y1]

            for p, (nw, spans) in zip(passages, cover):
                for pg, w0, w1 in spans:
                    if pg == j and w1 > w0:
                        k0 = int(len(p["lines"]) * w0 / max(1, nw))
                        k1 = max(k0 + 1, int(round(len(p["lines"]) * w1 / max(1, nw))))
                        marks += [widen(l, p.get("stream")) for l in p["lines"][k0:k1]]
            _mark(orig, [[x0 - a, y0, x1 - a, y1] for x0, y0, x1, y1 in marks], rtl=src_rtl)
        out.append((orig, im))
    return out


def _mark(im: Image.Image, lines: list[list[int]], rtl: bool) -> None:
    """A thin line in the margin beside the given source lines, on the side
    where they start (the right for Hebrew), or on the other side where
    that is not free paper. Each line gets its piece, in the nearest white
    beside it (a photographed column is not quite straight), and the pieces
    of lines one under the other meet, so they read as one line."""
    if not lines:
        return
    W, H = im.size
    ink = np.asarray(im.convert("L")) < 150
    bw = max(3, int(0.0035 * W))
    reach = max(12, int(0.03 * W))
    lines = sorted(lines, key=lambda l: (l[1], l[0]))
    d = ImageDraw.Draw(im)
    for i, (x0, y0, x1, y1) in enumerate(lines):
        h = max(4, y1 - y0)
        # reach down to the next marked line of the same column
        below = [l for l in lines[i + 1:] if min(l[2], x1) - max(l[0], x0) > 0.3 * min(l[2] - l[0], x1 - x0)
                 and 0 <= l[1] - y1 < 1.2 * h]
        yb = below[0][1] if below else y1
        free = ink[y0:yb].mean(0) < 0.004 if yb > y0 else np.ones(W, bool)

        def channel(start, step):
            x = start
            while 0 <= x and x + bw + 2 <= W and abs(x - start) <= reach:
                if free[max(0, x - 1):x + bw + 1].all():
                    return x
                x += step
            return None

        right, left = channel(x1 + 2, 1), channel(x0 - 2 - bw, -1)
        x = (right if right is not None else left) if rtl else (left if left is not None else right)
        if x is not None:
            d.rectangle([x, y0, x + bw - 1, yb], fill=MARK_COLOR)


def facing(work: Path, out_dir: Path | None = None, book_dir: str = "auto",
           spreads: bool = False, translated_dir: Path | None = None,
           overflow: str = "auto") -> tuple[list[Path], bool]:
    """Write the facing-page edition of a work folder whose pages have been
    rendered (work/out/). Returns (images in order, source_is_rtl).

    book_dir: "rtl" / "ltr" for the original's reading direction, or "auto".
    overflow: "auto" gives a book page whose translation had to be set too
    small in place as running text over several facing pages, the original
    repeated opposite each with a margin line beside what it covers;
    "always" does that for every page, "never" keeps every page in place.
    """
    from .render import apply_translations, read_page_text, write_page_text  # same options as the in-place render

    out_dir = out_dir or work / "facing"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in [*out_dir.glob("*.jpg"), *out_dir.glob("*.text.json")]:  # this folder is ours: no pages left from a run in the other mode
        old.unlink()
    translated_dir = translated_dir or work / "out"
    layouts = []
    for lp in sorted((work / "layout").glob("*.json")):
        lay = json.loads(lp.read_text(encoding="utf-8"))
        tp = work / "translations" / lp.name
        if tp.exists():
            apply_translations(lay, json.loads(tp.read_text(encoding="utf-8")))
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
        # text for the PDF's text layer: the OCR lines of the original, the
        # lines the render set (its .text.json) of the translation
        o_lines = _ocr_lines(json.loads((work / "layout" / f"{stem}.json").read_text(encoding="utf-8")))
        t_text = read_page_text(tp) or {}
        t_lines = _moved(t_text.get("lines"), 0, orig.width / (t_text.get("size") or tr.size)[0])
        if tr.size != orig.size:
            tr = tr.resize(orig.size, Image.LANCZOS)
        fp = tp.with_suffix(".fit.json")
        fit = json.loads(fp.read_text(encoding="utf-8")) if fp.exists() else {}
        for k, (a, b) in enumerate(book_pages(orig.width, fold_of(lay, orig), rtl)):
            box = (a, 0, b, orig.height)
            if overflow == "always" or (overflow == "auto" and page_is_tight(fit, (a, b), orig.height)):
                run = running_pages(lay, orig, (a, b), src_rtl=rtl)
                if run:
                    print(f"{stem}: page {k + 1} too tight in place: running text over "
                          f"{len(run)} facing page(s)", flush=True)
                    for j, (o, t) in enumerate(run):
                        # the original is repeated opposite each page: its text goes with the first
                        o.info[TEXT_KEY] = _moved(o_lines, -a, x_range=(a, b)) if j == 0 else []
                        pairs.append((stem, f"{k + 1}-{j + 1}" if len(run) > 1 else k + 1, o, t))
                    continue
            o, t = orig.crop(box), tr.crop(box)
            o.info[TEXT_KEY] = _moved(o_lines, -a, x_range=(a, b))
            t.info[TEXT_KEY] = _moved(t_lines, -a, x_range=(a, b))
            pairs.append((stem, k + 1, o, t))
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
            p = out_dir / f"{stem}_{k}.jpg"
            sp.save(p, quality=92)
            # original first, then its translation, wherever each lies
            write_page_text(p, sp.size, _moved(o.info.get(TEXT_KEY), 0 if o is left else left.width) +
                            _moved(t.info.get(TEXT_KEY), 0 if t is left else left.width))
            out.append(p)
        else:
            for tag, im in (("a", o), ("b", t)):  # a = original, b = translation
                p = out_dir / f"{stem}_{k}{tag}.jpg"
                im.save(p, quality=92)
                write_page_text(p, im.size, im.info.get(TEXT_KEY) or [])
                out.append(p)
    print(f"facing edition: {len(pairs)} book pages, original on the "
          f"{'right' if rtl else 'left'}, in {out_dir}", flush=True)
    return out, rtl


def to_facing_pdf(images: list[Path], pdf: Path, rtl: bool, spreads: bool = False, dpi: int = 150):
    """PDF of the facing edition. Single pages are shown by viewers as
    two-page openings (original + translation), read right to left for a
    right-to-left book."""
    import pymupdf

    from .pdfimg import insert_page_picture
    from .render import add_text_layer, read_page_text

    doc = pymupdf.open()
    font = None
    for p in images:
        with Image.open(p) as im:
            w, h = im.size
            page = doc.new_page(width=w * 72 / dpi, height=h * 72 / dpi)
            insert_page_picture(page, page.rect, im)     # small: see pdfimg
        text = read_page_text(p)  # the page's lines, as invisible text: the PDF can be searched and copied from
        if text and text.get("lines"):
            font = add_text_layer(doc, page, text["lines"], page.rect.width / (text.get("size") or (w, h))[0], font)
    cat = doc.pdf_catalog()
    if not spreads:
        # pages 1+2, 3+4, ... are the openings: odd pages on the reading side
        doc.xref_set_key(cat, "PageLayout", "/TwoPageLeft")
    if rtl:
        doc.xref_set_key(cat, "ViewerPreferences", "<</Direction/R2L>>")
    doc.save(pdf, garbage=3, deflate=True)
    doc.close()


def facing_clean(work: Path, out_dir: Path | None = None, book_dir: str = "auto",
                 spreads: bool = False) -> tuple[list[Path], bool]:
    """The facing edition from clean rebuilt pages (rebuild/): each page set
    anew in its own language faces the same page set anew in the
    translation. Both are made if they are not there yet."""
    from .rebuild import rebuild

    out_dir = out_dir or work / "facing"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in [*out_dir.glob("*.jpg"), *out_dir.glob("*.text.json")]:
        old.unlink()
    dirs = {}
    for text in ("original", "translation"):
        d = work / "clean" / text
        if not (d / "pages.json").exists():
            rebuild(work, text, pdf=False, docx=False)
        dirs[text] = d
    names = json.loads((dirs["original"] / "pages.json").read_text(encoding="utf-8"))
    layouts = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((work / "layout").glob("*.json"))]
    rtl = source_is_rtl(layouts) if book_dir == "auto" else book_dir == "rtl"
    out = []
    for name in names:
        o, t = dirs["original"] / f"{name}.jpg", dirs["translation"] / f"{name}.jpg"
        if not (o.exists() and t.exists()):
            continue
        oi, ti = Image.open(o).convert("RGB"), Image.open(t).convert("RGB")
        if spreads:
            left, right = (ti, oi) if rtl else (oi, ti)
            sp = Image.new("RGB", (left.width + right.width, max(left.height, right.height)), (255, 255, 255))
            sp.paste(left, (0, 0))
            sp.paste(right, (left.width, 0))
            p = out_dir / f"{name}.jpg"
            sp.save(p, quality=92)
            out.append(p)
        else:
            for tag, im in (("a", oi), ("b", ti)):
                p = out_dir / f"{name}{tag}.jpg"
                im.save(p, quality=92)
                out.append(p)
    print(f"facing edition (clean pages): {len(out) // (1 if spreads else 2)} book pages in {out_dir}", flush=True)
    return out, rtl
