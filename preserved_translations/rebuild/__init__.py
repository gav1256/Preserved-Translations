"""Clean rebuild: the book set again on fresh pages from its OCR, in its own
language or in the translation, instead of painting over the scan.

    rebuild(work, text="original" | "translation")

reads every page's layout and image, works out the page's design
(analyze.py) and the book's (design.py), and writes
  work/clean/<text>/book.pdf    vector PDF, fonts embedded
  work/clean/<text>/book.docx   editable Word file with real styles
  work/clean/<text>/<page>.jpg  one picture per printed page (for the
                                app's viewers, the facing edition and
                                the website)
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image

from . import design as D
from . import fonts as F
from .analyze import analyse

ANALYSER_VERSION = 18
OUT_DPI = 150
COLOR = (0.08, 0.08, 0.08)
BODY_WEIGHT = 500   # seforim print their text dark: the medium face matches them
LEAD_WEIGHT = 900   # the bold first word of a paragraph is set heavy in seforim
READABLE_PT = 8.0   # a translation set smaller than this is too tight to read


def _translations(work: Path, stem: str, raw: bool = False) -> dict:
    """{segment id: translated text} for one page. Note markers are kept in
    the file as [^x] tokens (notes.py): they come as a page prints them
    (raised digits, "12." before a note) unless raw is asked for."""
    from ..notes import show, strip
    p = work / "translations" / f"{stem}.json"
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    out = {}
    for k, v in data.items():
        if k.startswith("_"):
            continue
        if isinstance(v, dict):
            v = v.get("he", "")
        if isinstance(v, str):
            out[k] = v if raw or "[^" not in v else show(v, raised=not F.is_rtl(strip(v)))
    return out


def add_found_text(lay: dict, m: dict) -> bool:
    """Put the lines the analyser read from the artwork into the layout as
    segments of their own (with a paragraph each), marked found_by
    "rebuild". True if any were added."""
    have = {sg["id"] for sg in lay.get("segments", [])}
    found = [it for it in m["items"] if it.get("reread") and it["id"] not in have]
    if not found:
        return False
    paras = lay.setdefault("paragraphs", [])
    streams = lay.setdefault("streams", [])
    for it in found:
        role = {"head": "head", "foot": "foot", "pageno": "foot", "title": "heading"}.get(it["role"], "heading")
        sid = f"0:h" if role in ("head", "foot") else (streams[0]["id"] if streams else "0:0")
        st = next((x for x in streams if x["id"] == sid), None)
        if st is None:
            st = {"id": sid, "page": 0, "level": -1 if sid.endswith(":h") else 0, "lane": "", "size": 0.0,
                  "pitch": 0.0, "label": "running head / page number" if sid.endswith(":h") else "main text",
                  "paragraphs": []}
            streams.append(st)
        pid = f"p{len(paras) + 1}"
        while any(p_["id"] == pid for p_ in paras):
            pid += "r"
        l = it["lines"][0]
        seg = {"id": it["id"], "kind": "text", "bbox": it["bbox"],
               "lines": [{"bbox": l["bbox"], "text": l["text"], "conf": 90.0, "height": l["height"],
                          "body": round(float(l["body"]), 1)}],
               "text": it["text"], "he": None, "role": role, "para": pid, "stream": sid, "part": 0,
               "found_by": "rebuild"}
        lay["segments"].append(seg)
        paras.append({"id": pid, "stream": sid, "segs": [it["id"]], "heading": role == "heading", "role": role,
                      "starts_fresh": True, "open_end": False})
        st["paragraphs"].append(pid)
    return True


def drop_found_text(lay: dict) -> bool:
    """Take out the lines an earlier analysis added (they are read again,
    maybe better). True if any were there."""
    found = {sg["id"] for sg in lay.get("segments", []) if sg.get("found_by") == "rebuild"}
    if not found:
        return False
    lay["segments"] = [sg for sg in lay["segments"] if sg["id"] not in found]
    gone = {p["id"] for p in lay.get("paragraphs", []) if set(p.get("segs", ())) <= found}
    lay["paragraphs"] = [p for p in lay.get("paragraphs", []) if p["id"] not in gone]
    for st in lay.get("streams", []):
        st["paragraphs"] = [p for p in st.get("paragraphs", []) if p not in gone]
    return True


def page_models(work: Path, progress=print) -> list[tuple[str, dict]]:
    """Every page's model, from work/rebuild/models (made again when the
    layout is newer or the analyser changed)."""
    mdir = work / "rebuild" / "models"
    mdir.mkdir(parents=True, exist_ok=True)
    out = []
    for lp in sorted((work / "layout").glob("*.json")):
        mp = mdir / lp.name
        if mp.exists() and mp.stat().st_mtime >= lp.stat().st_mtime:
            m = json.loads(mp.read_text(encoding="utf-8"))
            if m.get("version") == ANALYSER_VERSION:
                out.append((lp.stem, m))
                continue
        lay = json.loads(lp.read_text(encoding="utf-8"))
        img = work / "pages" / lay["image"]
        if not img.exists():
            continue
        rgb = np.array(Image.open(img).convert("RGB"))
        dropped = drop_found_text(lay)
        m = analyse(rgb, lay)
        if add_found_text(lay, m) or dropped:
            # text the OCR had missed (a running head, a framed title) is now in
            # the layout, so translating the book takes it in too
            lp.write_text(json.dumps(lay, ensure_ascii=False, indent=1), encoding="utf-8")
            m = analyse(rgb, lay)
        m["version"] = ANALYSER_VERSION
        mp.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
        progress(f"analysed {lp.stem}")
        out.append((lp.stem, m))
    mark_catchwords(out)
    mark_running_titles(out)
    return out


def mark_running_titles(models: list[tuple[str, dict]]) -> int:
    """The book's running title read as a heading of its page (the OCR
    took the head row of this page for text, where on most pages it knew
    it): a one-line heading at the top of the page, above all its text,
    that reads as the book's usual running head becomes the running head.
    Returns how many."""
    from difflib import SequenceMatcher
    heads = Counter()
    for _, m in models:
        for it in m["items"]:
            if it["type"] == "text" and it["role"] == "head":
                t = "".join(_bare(w) for w in (it.get("text") or "").split())
                if len(t) >= 4:
                    heads[t] += 1
    common = [t for t, c in heads.most_common(3) if c >= 2]
    if not common:
        return 0
    n = 0
    for _, m in models:
        ts = [it for it in m["items"] if it["type"] == "text"]
        for it in ts:
            if it["role"] not in ("heading", "title") or len(it["lines"]) != 1:
                continue
            others = [o for o in ts if o is not it and o.get("half") == it.get("half")
                      and o["role"] not in ("head", "pageno")]
            if any(o["bbox"][1] < it["bbox"][1] for o in others):
                continue
            t = "".join(_bare(w) for w in (it.get("text") or "").split())
            if any(SequenceMatcher(None, t, c).ratio() >= 0.8 for c in common):
                it.setdefault("was_role", it["role"])
                it["role"] = "head"
                n += 1
    return n


_NOT_LETTER = re.compile(r"[^\w\u05d0-\u05ea]|[\d_]")


def _bare(word: str) -> str:
    import unicodedata
    w = "".join(ch for ch in unicodedata.normalize("NFD", word) if not unicodedata.combining(ch))
    return _NOT_LETTER.sub("", w)


def mark_catchwords(models: list[tuple[str, dict]]) -> int:
    """The catchword under the last line of a page (the first word of the
    next page, printed at the foot so the binder kept the order) is page
    furniture, not text: read as text it turns up in the edition as a stray
    word ("Teomim (Gemini)") or a one-word heading. It becomes a "foot"
    with "catchword": a lone word or two under all the text of its page,
    in the end corner (not centred), that the next page's text opens with
    (among its first words, the OCR's reading of either may be off a
    letter). Returns how many were marked."""
    from difflib import SequenceMatcher
    pages = []          # (model, half) in reading order
    for _, m in models:
        hs = list(range(len(m.get("halves") or [0])))
        if len(hs) == 2 and m.get("direction", "rtl") == "rtl":
            hs.reverse()
        pages += [(m, h) for h in hs]

    def texts(m, h):
        return [it for it in m["items"] if it["type"] == "text" and it.get("half", 0) == h]

    def opening(m, h):
        main = sorted((it for it in texts(m, h) if it["role"] in ("body", "heading", "title", "small")
                       and (it.get("level") or 0) == 0), key=lambda it: it["bbox"][1])
        ws = []
        for it in main[:3]:
            ws += [_bare(w) for w in (it.get("text") or "").split()]
        return [w for w in ws if w][:8]
    n = 0
    for i, (m, h) in enumerate(pages[:-1]):
        ts = texts(m, h)
        body = float(m.get("body_px") or 20)
        cands = [it for it in ts if len(it["lines"]) == 1 and 1 <= len((it.get("text") or "").split()) <= 2
                 and it["role"] not in ("pageno", "head") and it.get("align") != "center"
                 and it["bbox"][2] - it["bbox"][0] < 0.35 * max(1, it["column"][1] - it["column"][0])]
        if not cands:
            continue
        c = max(cands, key=lambda it: it["bbox"][1])
        others = [it for it in ts if it is not c and it["role"] not in ("pageno", "foot")]
        if not others or c["bbox"][1] < max(it["bbox"][3] for it in others) - 0.5 * body:
            continue
        x0c, x1c = c["column"]
        mid = (c["bbox"][0] + c["bbox"][2]) / 2
        end_side = mid < (x0c + x1c) / 2 if m.get("direction", "rtl") == "rtl" else mid > (x0c + x1c) / 2
        if not end_side:
            continue
        word = "".join(_bare(w) for w in c["text"].split())
        nxt = opening(*pages[i + 1])
        if len(word) < 2 or not any(SequenceMatcher(None, word, "".join(nxt[j:j + k])).ratio() >= 0.75
                                    for j in range(len(nxt)) for k in (1, 2)):
            continue
        c.setdefault("was_role", c["role"])
        c["role"] = "foot"
        c["catchword"] = True
        n += 1
    return n


def _art(work: Path, models: list[tuple[str, dict]]) -> D.ArtLibrary:
    """Cut every piece of artwork once and give its item an asset id."""
    lib = D.ArtLibrary(work / "rebuild" / "art")
    for stem, m in models:
        arts = [it for it in m["items"] if it["type"] == "art"]
        if not arts:
            continue
        rgb = np.array(Image.open(work / "pages" / m["image"]).convert("RGB"))
        lines = [l["bbox"] for t in m["items"] if t["type"] == "text" for l in t["lines"]]
        for it in arts:
            # any text over the artwork (a page number in its cartouche) is set
            # as text, so it is painted out of the picture
            b = it["bbox"]
            over = [l for l in lines if min(b[2], l[2]) > max(b[0], l[0]) and min(b[3], l[3]) > max(b[1], l[1])]
            img = D.clean_art(rgb, b, m["paper"], list(it.get("holes", ())) + over)
            if img.size:
                it["asset"] = lib.add(img, it["kind"])
    return lib


class Book:
    """The book's settings for setting its pages."""

    def __init__(self, models, font_set: str = "seforim", trim: str = "auto"):
        self.fonts = F.FONT_SETS.get(font_set, F.FONT_SETS["seforim"])
        lb = F.LETTER_BODY[self.fonts["hebrew"]]
        self.trim_name, (self.W, self.H) = D.choose_trim([m for _, m in models], lb, trim)
        self.sizes = D.type_sizes([m for _, m in models], lambda m, it: self.scale(m, it.get("half", 0)))
        self.k = self._width_factor(models)

    def _width_factor(self, models) -> float:
        """How much to scale the measured sizes so the book's own lines fit
        their printed width in our typeface (the OCR's letter heights are
        only roughly the type size, and every face is wider or narrower)."""
        from .pdf import Line
        ratios = []
        by_fam: dict = {}
        self.kfam: dict = {}
        for _, m in models:
            for it in m["items"]:
                if it["type"] != "text" or it["role"] not in ("body", "footnote", "small") or it["align"] != "justify":
                    continue
                s = self.scale(m, it.get("half", 0))
                size_pt = D.snap(it["size_px"] * s, self.sizes.get(it["role"], []))
                for l in it["lines"][:-1]:
                    t = (l.get("text") or "").strip()
                    if len(t.split()) < 4:
                        continue
                    fam = _family(t, it, self.fonts)
                    line = Line(_words(t, BODY_WEIGHT, 0), fam, size_pt / F.LETTER_BODY.get(fam, 0.6), F.is_rtl(t))
                    w = (l["bbox"][2] - l["bbox"][0]) * s
                    if w > 0:
                        by_fam.setdefault(fam, []).append(line.natural() / w)
        # the lines are justified: our natural width should be a little short of theirs.
        # Each face has its own factor (a pointed face or Rashi script runs wider or
        # narrower than the square face); the book's is that of its square type
        for fam, v in by_fam.items():
            if len(v) >= 5:
                self.kfam[fam] = float(np.clip(0.97 / np.median(v[:400]), 0.6, 1.8))
        ratios = by_fam.get(self.fonts["hebrew"], [])
        if len(ratios) < 5:
            ratios = [r for v in by_fam.values() for r in v[:400]]
        if len(ratios) < 5:
            return 1.0
        return float(np.clip(0.97 / np.median(ratios[:400]), 0.6, 1.8))

    def adj(self, fam: str) -> float:
        """The size correction of one face against the book's factor."""
        return self.kfam.get(fam, self.k) / self.k if self.k else 1.0

    def scale(self, m, half: int = 0) -> float:
        a, b = D.page_halves(m)[half]
        return min(self.W / (b - a), self.H / m["size"][1])

    def transform(self, m, half: int):
        """px -> pt for one printed page (one half of a spread)."""
        a, b = D.page_halves(m)[half]
        s = self.scale(m, half)
        ox = (self.W - (b - a) * s) / 2 - a * s
        oy = (self.H - m["size"][1] * s) / 2
        return s, ox, oy


def _family(text: str, it: dict, fonts: dict) -> str:
    """The face of an item's text. Rashi script only where the analyser
    found the page printed in it (analyze._scripts): the OCR's reader tag
    alone (DictaRashi) says which reader won, not what the type is."""
    return F.family_for(text, fonts, "rashi" if it.get("script") == "rashi" else "")


def _weight(it: dict, items: list) -> int:
    """Body text in the medium weight of square type (seforim print it
    dark), headings bold, the largest part of a running head heavy."""
    w = it.get("weight", 400)
    role = it["role"]
    if role in ("heading", "title"):
        return max(w, 700)
    if role == "head":
        heads = [t["size_px"] for t in items if t["type"] == "text" and t["role"] == "head"]
        return 900 if heads and it["size_px"] >= max(heads) and len(heads) > 1 else max(w, 700)
    return max(w, BODY_WEIGHT)


def bold_words(text: str) -> list[tuple[str, bool]]:
    """[(word, bold)] of a translation that marks words **bold**. A marker
    may stand anywhere in a word ("**Taleh", "(Aries)**:", "(**a**)"): the
    word is bold when most of its letters are. Bold never runs on past
    the end of the text."""
    out, bold = [], False
    for raw in text.split():
        if "**" not in raw:
            out.append((raw, bold))
            continue
        word, strong = "", 0
        for k, part in enumerate(raw.split("**")):
            if k:
                bold = not bold
            word += part
            n = sum(ch.isalnum() for ch in part)
            strong += n if bold else -n
        if word:
            out.append((word, strong > 0 or (strong == 0 and bold)))
    return out


def _words(text: str, weight: int, lead: int) -> list:
    """[(word, weight)]: the paragraph's weight, its first `lead` words
    heavy, and words a translation marks **bold** bold."""
    return [(w, LEAD_WEIGHT if (i < lead and weight < 700) else (max(weight, 700) if b else weight))
            for i, (w, b) in enumerate(bold_words(text))]


RUNNING = ("body", "footnote", "small")   # text that runs in paragraphs


def _group(it: dict):
    """Which text is set at one size with this item: the running text of
    its stream on its page, in its script (the verses; the commentary under
    them). Anything else (a heading, a running head) stands alone."""
    if it["role"] in RUNNING and it.get("stream") and not it.get("reread"):
        return (it.get("half", 0), it["stream"], it["role"], it.get("script") or "")
    return ("item", id(it))


def _group_sizes(texts: list) -> dict:
    """{group: size in px}: the size most lines of the group have. One
    paragraph measured a pixel larger than the next is the same type."""
    by: dict = {}
    for it in texts:
        by.setdefault(_group(it), []).extend([it["size_px"]] * max(1, len(it["lines"])))
    return {g: float(np.median(v)) for g, v in by.items()}


def _original_lines(it, book: Book, s, ox, oy, size_pt) -> list:
    """The page's own text, line for line as printed:
    [(Line, left, right, baseline, align)] in points."""
    from .pdf import Line
    out = []
    n = len(it["lines"])
    cx0, cx1 = it.get("column") or (it["bbox"][0], it["bbox"][2])
    for i, l in enumerate(it["lines"]):
        text = (l.get("text") or "").strip()
        if not text:
            continue
        fam = _family(text, it, book.fonts)
        font_pt = size_pt / F.LETTER_BODY.get(fam, 0.6) * book.adj(fam)
        x0, y0, x1, y1 = l["bbox"]
        base_px = y0 + 0.5 * (l["height"] + l["body"])
        rtl = F.is_rtl(text)
        if it["align"] == "justify" and i < n - 1:
            align = "justify"
        elif it["align"] == "center":
            align = "center"
        else:
            align = "start"
            if it["role"] in RUNNING:
                # a short line may run on to the edge of its column: its own
                # width (as measured in the scan) is no limit
                if rtl:
                    x0 = min(x0, max(cx0, it["bbox"][0]) if n > 1 else cx0)
                else:
                    x1 = max(x1, min(cx1, it["bbox"][2]) if n > 1 else cx1)
        line = Line(_words(text, it["_w"], it.get("lead_bold", 0) if i == 0 else 0), fam, font_pt, rtl)
        out.append((line, ox + x0 * s, ox + x1 * s, oy + base_px * s, align))
    return out


def _set_originals(page, plan: list) -> None:
    """Set the lines of the items that keep their own text. plan:
    [(group, lines)]. Every group has one type size: if its lines are too
    wide for their room, all of them are set smaller together (and a line
    here and there closes its word spaces), never one line alone."""
    from .pdf import draw_line, fit_factor
    by: dict = {}
    for g, lines in plan:
        by.setdefault(g, []).extend((ln, x1 - x0) for ln, x0, x1, _, _ in lines)
    factor = {g: fit_factor(v) for g, v in by.items()}
    for g, lines in plan:
        for ln, x0, x1, base, align in lines:
            ln.size *= factor[g]
            draw_line(page, ln, x0, x1, base, align, COLOR)


SHRINKS = (1.0, 0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.6)


def _frames(it, s, ox, oy, limit_pt, page_cols, rtl_page, texts=(), m=None) -> list:
    """Where a translation may run: [(left, right, first baseline, bottom)]
    in points. Usually the item's own column; an item whose lines run
    across the gutter (the OCR joined two columns) flows down each column
    it touches in turn, in the page's reading order."""
    x0, y0, x1, y1 = it["bbox"]
    cx0, cx1 = it["column"]
    first = it["lines"][0]
    top = oy + (first["bbox"][1] + 0.5 * (first["height"] + first["body"])) * s
    if it["align"] == "center":
        a, b = ox + cx0 * s, ox + cx1 * s
    else:
        a, b = ox + min(x0, cx0) * s, ox + max(x1, cx1) * s
    # the columns beside it: narrower body text level with it
    band = 3 * (m["body_px"] if m else 20)
    near = [tuple(t["column"]) for t in texts if t is not it and t["role"] == "body"
            and t["bbox"][1] < y1 + band and t["bbox"][3] > y0 - band
            and (t["column"][1] - t["column"][0]) * 1.5 < (x1 - x0)]
    cols = [c for c in _page_columns([t for t in texts if tuple(t["column"]) in near], multi=False)
            if min(x1, c[1]) - max(x0, c[0]) > 0.5 * (c[1] - c[0])]
    if len(cols) < 2:
        return [(a, b, top, limit_pt)]
    # start in the column of the paragraph before it (the run-on line
    # continues that column), then the page's reading order
    i = next((k for k, t in enumerate(texts) if t is it), 0)
    prev = next((t for t in reversed(texts[:i]) if t["role"] == "body"), None)
    pc = (prev["column"][0] + prev["column"][1]) / 2 if prev else None
    cols.sort(key=lambda c: (not (pc is not None and c[0] <= pc <= c[1]), -c[0] if rtl_page else c[0]))
    out = []
    body = m["body_px"] if m else 0
    for c in cols:
        # below any other text of that column that sits beside the item
        lo = [t["bbox"][3] for t in texts if t is not it and t["role"] != "pageno"
              and min(c[1], t["bbox"][2]) - max(c[0], t["bbox"][0]) > 0.5 * (t["bbox"][2] - t["bbox"][0])
              and y0 - 2 <= t["bbox"][1] < y1]
        t0 = top if not lo else oy + (max(lo) + 1.6 * body) * s
        out.append((ox + c[0] * s, ox + c[1] * s, t0, limit_pt))
    return out


def _set_translation(page, it, text: str, book: Book, s, ox, oy, size_pt, frames: list,
                     shrinks=SHRINKS, draw: bool = True, fit: dict | None = None) -> float:
    """A translation set anew in the item's place: same column, size and
    leading as the original, smaller only if it must be to fit in its
    frames (each ends above the next text below it). With draw=False,
    returns the size factor it needs. fit: filled with how it came out
    (factor, pt, overflow: it runs past its room even at the smallest size)."""
    from .pdf import Line, break_lines, draw_line
    rtl = F.is_rtl(text)
    fam = _family(text, it, book.fonts)
    font_pt = size_pt / F.LETTER_BODY.get(fam, 0.6)
    cx0, cx1 = it["column"]
    lead_r = max(1.15, it["pitch_px"] * s / max(1.0, font_pt)) if len(it["lines"]) > 1 else 1.3
    # the first line's indent, and a hanging indent if the lines after it
    # all share one; none for a paragraph run across the gutter
    ind = it.get("indent", {}) if len(frames) == 1 else {}
    paras = [p for p in text.split("\n") if p.strip()]

    def offset(i):
        if it["align"] == "center":
            return 0
        off = ind.get("first", 0) if i == 0 else ind.get("rest", 0)
        return min(off, 0.3 * (cx1 - cx0)) * s

    shrink, laid = shrinks[0], []
    for shrink in shrinks:
        fpt = font_pt * shrink
        lead = lead_r * fpt
        laid, fi, fits = [], 0, True
        y = frames[0][2]
        for pi, p in enumerate(paras):
            words = _words(p, it["_w"], it.get("lead_bold", 0) if pi == 0 else 0)
            # break line by line, as the room may change at a column change
            li, rest = 0, words
            while rest:
                if y > frames[fi][3] and fi + 1 < len(frames):
                    fi += 1
                    y = frames[fi][2]
                a, b = frames[fi][0], frames[fi][1]
                off = offset(li)
                line = break_lines(rest, fam, fpt, lambda i, _r=(b - a) - off: _r)[0]
                rest = rest[len(line):]
                laid.append((line, fi, off, not rest, y))
                li += 1
                y += lead
            y += 0.25 * lead
        if laid and laid[-1][4] > frames[-1][3]:
            fits = False
        if fits or shrink == shrinks[-1]:
            break
    if fit is not None:
        fit.update({"factor": round(shrink, 3), "pt": round(font_pt * shrink, 2), "overflow": not fits,
                    "chars": len(text)})
    if not draw:
        return shrink
    fpt = font_pt * shrink
    for ws, fi, off, last, yb in laid:
        a, b = frames[fi][0], frames[fi][1]
        line = Line(ws, fam, fpt, rtl)
        just = "justify" if (it["align"] == "justify" and not last) else "start"
        if it["align"] == "center":
            draw_line(page, line, a, b, yb, "center", COLOR)
        elif rtl:
            draw_line(page, line, a, b - off, yb, just, COLOR)
        else:
            draw_line(page, line, a + off, b, yb, just, COLOR)
    return shrink


def _set_one_line(page, it, text: str, book: Book, s, ox, oy, size_pt, span: tuple, box=None) -> None:
    """A running head, page number or framed title: one line (two for a
    long title) that never leaves its room; smaller type rather than an
    overflow."""
    from .pdf import Line, break_lines, draw_line
    rtl = F.is_rtl(text)
    fam = _family(text, it, book.fonts)
    fpt = size_pt / F.LETTER_BODY.get(fam, 0.6)
    a, b = span
    words = _words(text.replace("\n", " "), it["_w"], 0)
    x0, y0, x1, y1 = it["bbox"]
    first = it["lines"][0]
    base = oy + (first["bbox"][1] + 0.5 * (first["height"] + first["body"])) * s
    def fits(n, k):
        size = fpt * k
        lines = break_lines(words, fam, size, lambda i: b - a)
        ok = len(lines) <= n and all(Line(l, fam, size, rtl).natural(size) <= (b - a) for l in lines)
        if ok and box is not None:   # inside the frame's opening
            ok = (len(lines) - 1) * 1.1 * size + 0.75 * size <= 0.7 * (box[3] - box[1]) * s
        return ok, size, lines
    # one line if it fits at a fair size, else two (titles only)
    tries = [(1, k) for k in SHRINKS + (0.55, 0.5, 0.45)]
    if box is not None:
        tries = [(1, k) for k in SHRINKS if k >= 0.7] + [(2, k) for k in SHRINKS + (0.55, 0.5, 0.45)]
    for n, k in tries:
        ok, size, lines = fits(n, k)
        if ok:
            break
    if box is not None:
        # centred in the frame, top to bottom
        mid = oy + (box[1] + box[3]) / 2 * s
        n = len(lines)
        lead = 1.1 * size
        cap = 0.35 * size
        base = mid - (n - 1) * lead / 2 + cap
    align = "center" if (it["align"] == "center" or box is not None) else "start"
    for i, l in enumerate(lines):
        line = Line(l, fam, size, rtl)
        if align == "start":
            # keep to the side the original sat on
            w = line.natural(size)
            cx = ox + (x0 + x1) / 2 * s
            lo = max(a, min(cx - w / 2, b - w))
            draw_line(page, line, lo, lo + w + 1, base + i * 1.15 * size, "center", COLOR)
        else:
            draw_line(page, line, a, b, base + i * (1.1 if box is not None else 1.15) * size, "center", COLOR)


def _page_columns(texts, multi: bool = True) -> list:
    """The page's text columns: the columns of its paragraphs, near
    copies merged."""
    cols: list = []
    for c in sorted(tuple(it["column"]) for it in texts if it["role"] == "body" and (len(it["lines"]) > 1 or not multi)):
        for i, d in enumerate(cols):
            if min(c[1], d[1]) - max(c[0], d[0]) > 0.8 * max(c[1] - c[0], d[1] - d[0]):
                cols[i] = (min(c[0], d[0]), max(c[1], d[1]))
                break
        else:
            cols.append(c)

    # a "column" that holds two others is a paragraph run across the gutter
    def holds(c, d):
        return c != d and min(c[1], d[1]) - max(c[0], d[0]) > 0.8 * (d[1] - d[0])
    return [c for c in cols if sum(holds(c, d) for d in cols) < 2]


def _head_span(it, texts, m, s, ox) -> tuple:
    """The room a running head's translation may take: out to the next
    head on its row, or the text block's edge."""
    x0, y0, x1, y1 = it["bbox"]
    gap = 0.6 * m["body_px"]
    row = [t for t in texts if t is not it and t["role"] in ("head", "pageno", "foot")
           and min(y1, t["bbox"][3]) - max(y0, t["bbox"][1]) > 0]
    # neighbours share the space between them
    left = max([(t["bbox"][2] + x0) / 2 + gap for t in row if t["bbox"][2] <= x0 + 2], default=None)
    right = min([(x1 + t["bbox"][0]) / 2 - gap for t in row if t["bbox"][0] >= x1 - 2], default=None)
    body = [t for t in texts if t["role"] in ("body", "heading")]
    bl = min((t["bbox"][0] for t in body), default=x0)
    br = max((t["bbox"][2] for t in body), default=x1)
    cx = (x0 + x1) / 2
    lo = left if left is not None else min(bl, x0)
    hi = right if right is not None else max(br, x1)
    if it["align"] == "center" or left is not None and right is not None:
        half = min(cx - lo, hi - cx)
        lo, hi = cx - half, cx + half
    return ox + lo * s, ox + hi * s


def _limit_below(it, texts, m, s, oy, book) -> float:
    """The top of the next text below this one in its column (points)."""
    x0, y0, x1, y1 = it["bbox"]
    below = [t["bbox"][1] for t in texts if t is not it and t["bbox"][1] >= y1 - 2
             and min(x1, t["bbox"][2]) - max(x0, t["bbox"][0]) > 0.3 * min(x1 - x0, t["bbox"][2] - t["bbox"][0])]
    arts = [a["bbox"][1] for a in m["items"] if a["type"] in ("art", "rule", "box") and a["bbox"][1] >= y1 - 2
            and min(x1, a["bbox"][2]) - max(x0, a["bbox"][0]) > 0.3 * (x1 - x0)]
    lim = min(below + arts, default=m["size"][1] * 0.95)
    return oy + (lim - 0.3 * m["body_px"]) * s


def _merge_heads(texts: list, tr: dict | None) -> list:
    """The pieces of a running head that stand side by side (the OCR gives
    "מסילת" and "ישרים" apart) as one item, set as one line with a real
    space, in one weight and size. Pieces far apart (the chapter at one
    edge, the tractate in the middle) and the page number stay apart."""
    heads = sorted((t for t in texts if t["role"] == "head" and len(t["lines"]) == 1 and not t.get("in_frame")),
                   key=lambda t: t["bbox"][0])
    rows: list[list] = []
    for t in heads:
        prev = rows[-1][-1] if rows else None
        if prev is not None and prev.get("half") == t.get("half"):
            a, b = prev["bbox"], t["bbox"]
            both = min(a[3], b[3]) - max(a[1], b[1])
            size = max(prev["size_px"], t["size_px"])
            if both > 0.5 * min(a[3] - a[1], b[3] - b[1]) and b[0] - a[2] < 2.5 * size \
                    and min(prev["size_px"], t["size_px"]) > 0.7 * size:
                rows[-1].append(t)
                continue
        rows.append([t])
    out, gone = [], set()
    for row in rows:
        if len(row) < 2:
            continue
        rtl = sum(t["dir"] == "rtl" for t in row) * 2 >= len(row)
        order = row[::-1] if rtl else row          # reading order
        big = max(row, key=lambda t: t["size_px"])
        box = [min(t["bbox"][0] for t in row), min(t["bbox"][1] for t in row),
               max(t["bbox"][2] for t in row), max(t["bbox"][3] for t in row)]
        l0 = big["lines"][0]
        text = " ".join(t["lines"][0]["text"].strip() for t in order)
        m = dict(big, bbox=box, text=text, column=[box[0], box[2]], weight=max(t.get("weight", 400) for t in row),
                 lines=[dict(l0, bbox=[box[0], l0["bbox"][1], box[2], l0["bbox"][3]], text=text)])
        if tr is not None:
            parts = [(tr.get(t.get("seg") or "") or "").strip() for t in order]
            # (a translation's own word order: the pieces in the order they are read)
            m["_tr"] = " ".join(x for x in parts if x) if all(parts) else ""
        gone |= {id(t) for t in row}
        out.append((row[0], m))
    if not out:
        return texts
    first = {id(a): m for a, m in out}
    return [first.get(id(t), t) for t in texts if id(t) in first or id(t) not in gone]


def set_page(page, m: dict, half: int, book: Book, lib: D.ArtLibrary, tr: dict | None) -> list:
    """Set one printed page. Returns the fit of each translated paragraph:
    [{seg, role, factor, pt, overflow, chars}] (empty for the book's own text)."""
    import pymupdf
    s, ox, oy = book.transform(m, half)
    items = [it for it in m["items"] if it.get("half", _half_of(m, it)) == half]

    def R(b):
        return pymupdf.Rect(ox + b[0] * s, oy + b[1] * s, ox + b[2] * s, oy + b[3] * s)
    for it in items:
        if it["type"] == "art" and it.get("asset"):
            page.insert_image(R(it["bbox"]), filename=str(lib.path(it["asset"])), keep_proportion=False)
        elif it["type"] == "rule":
            w = max(0.4, it["thick"] * s)
            c = tuple(v / 255 for v in it.get("color", (20, 20, 20)))
            x0, y0, x1, y1 = it["bbox"]
            if it.get("vertical"):
                x = (x0 + x1) / 2
                page.draw_line((ox + x * s, oy + y0 * s), (ox + x * s, oy + y1 * s), color=c, width=w)
            else:
                y = (y0 + y1) / 2
                page.draw_line((ox + x0 * s, oy + y * s), (ox + x1 * s, oy + y * s), color=c, width=w)
        elif it["type"] == "box":
            page.draw_rect(R(it["bbox"]), color=COLOR, width=max(0.4, it["thick"] * s))
    texts = _merge_heads([it for it in items if it["type"] == "text"], tr)
    cols = _page_columns(texts)
    rtl_page = m.get("direction", "rtl") == "rtl"
    plan, fits, own = [], [], []
    gsize = _group_sizes(texts)
    for it in texts:
        it["_w"] = _weight(it, texts)
        size_pt = D.snap(gsize[_group(it)] * s, book.sizes.get(it["role"], [])) * book.k
        t = it["_tr"] if "_tr" in it else (tr or {}).get(it.get("seg") or "")
        if tr is None or not t or it["role"] == "pageno":
            # (a page number is never the translator's to reword: "seventeen" for יז)
            own.append((_group(it), _original_lines(it, book, s, ox, oy, size_pt)))
        elif it["role"] in ("head", "pageno", "foot"):
            _set_one_line(page, it, t, book, s, ox, oy, size_pt, _head_span(it, texts, m, s, ox))
        elif it.get("in_frame") and it.get("frame_box") and it["role"] in ("title", "heading"):
            fb = it["frame_box"]
            inset = 0.12 * (fb[2] - fb[0])
            _set_one_line(page, it, t, book, s, ox, oy, size_pt,
                          (ox + (fb[0] + inset) * s, ox + (fb[2] - inset) * s), box=fb)
        else:
            lim = _limit_below(it, texts, m, s, oy, book)
            fr = _frames(it, s, ox, oy, lim, cols, rtl_page, texts, m)
            need = _set_translation(page, it, t, book, s, ox, oy, size_pt, fr, draw=False)
            plan.append((it, t, size_pt, fr, need))
    _set_originals(page, own)
    # one size per kind of text on the page: the paragraph that needs the
    # smallest type sets the size of its kind (a page whose paragraphs
    # each shrank on their own looks patched). A paragraph the OCR ran
    # across the gutter keeps its own size, so it can't shrink the page.
    least: dict = {}
    for it, t, size_pt, fr, need in plan:
        if len(fr) == 1:
            least[it["role"]] = min(least.get(it["role"], 1.0), need)
    for it, t, size_pt, fr, need in plan:
        k = least.get(it["role"], need) if it["role"] in ("body", "footnote", "small") else need
        k = min(k, need) if len(fr) > 1 else k
        rest = tuple(x for x in SHRINKS if x <= k + 1e-6) or (k,)
        row = {"seg": it.get("seg"), "role": it["role"]}
        _set_translation(page, it, t, book, s, ox, oy, size_pt, fr, shrinks=rest, fit=row)
        fits.append(row)
    return fits


def fit_report(pages: list[tuple[str, list]]) -> dict:
    """How the translation fitted, page by page: the size most of each
    page's running text came out at (by letters), paragraphs that still
    ran over, and which pages are too tight to read (under READABLE_PT,
    or text cut off). {"pages": {name: {...}}, "summary": {...}}."""
    out: dict = {}
    for name, rows in pages:
        body = sorted((r["pt"], r["chars"]) for r in rows if r["role"] in ("body", "small", "footnote")) or \
            sorted((r["pt"], r["chars"]) for r in rows)
        pt = None
        if body:
            half, run = sum(n for _, n in body) / 2, 0
            for v, n in body:
                run += n
                if run >= half:
                    pt = v
                    break
        over = sum(1 for r in rows if r["overflow"])
        out[name] = {"body_pt": pt, "min_pt": min((r["pt"] for r in rows), default=None),
                     "min_factor": min((r["factor"] for r in rows), default=None), "overflow": over,
                     "tight": bool(rows) and (over > 0 or (pt is not None and pt < READABLE_PT)),
                     "paragraphs": [{k: r[k] for k in ("seg", "role", "factor", "pt", "overflow")} for r in rows]}
    tight = [n for n, p in out.items() if p["tight"]]
    pts = [p["body_pt"] for p in out.values() if p["body_pt"] is not None]
    return {"pages": out,
            "summary": {"pages": len(out), "translated_pages": len(pts), "tight_pages": len(tight), "tight": tight,
                        "overflow_paragraphs": sum(p["overflow"] for p in out.values()),
                        "smallest_body_pt": min(pts) if pts else None,
                        "median_body_pt": float(np.median(pts)) if pts else None, "readable_pt": READABLE_PT}}


def _half_of(m, it) -> int:
    hs = D.page_halves(m)
    cx = (it["bbox"][0] + it["bbox"][2]) / 2
    for i, (a, b) in enumerate(hs):
        if a <= cx < b:
            return i
    return 0


def _pdf_text_string(text: str) -> str:
    """A PDF text string: plain ASCII as it is, anything else as UTF-16BE
    with its byte-order mark (what the PDF standard reads as Unicode)."""
    if text.isascii() and text.isprintable():
        return "(" + text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"
    return "<" + ("\ufeff" + text).encode("utf-16-be").hex().upper() + ">"


def _set_page_labels(doc, labels: list) -> None:
    """The catalog's /PageLabels written here rather than by PyMuPDF's
    set_page_labels, which before 2.0 stored a Hebrew prefix as UTF-8 bytes
    (a viewer shows them as junk). The Intel-Mac and Windows-ARM64 builds
    use PyMuPDF 1.28.2, the last with wheels for those machines."""
    nums = []
    for r in sorted(labels, key=lambda r: r["startpage"]):
        rule = ""
        if r.get("style"):
            rule += "/S/" + r["style"]
        if r.get("prefix"):
            rule += "/P" + _pdf_text_string(r["prefix"])
        if r.get("firstpagenum", 1) != 1:
            rule += "/St " + str(int(r["firstpagenum"]))
        nums.append(f"{int(r['startpage'])}<<{rule}>>")
    doc.xref_set_key(doc.pdf_catalog(), "PageLabels", "<</Nums[" + " ".join(nums) + "]>>")


def _pdf_housekeeping(doc, numbers: list, rtl: bool, title: str | None, hebrew: bool) -> None:
    """What a reader's viewer wants to know: the title, the printed page
    numbers as page labels (so "go to page 17" is the book's 17), and for
    a right-to-left book the two-page view and page turns from the right."""
    if title:
        doc.set_metadata({"title": title, "producer": "Preserved Translations"})
    labels, prev = [], None
    for i, text in enumerate(numbers):
        num = None
        if text:
            from .docx_out import printed_number
            num = printed_number(text)
        if num and num[1] == "decimal":
            if not (prev and prev[0] == "D" and prev[1] + (i - prev[2]) == num[0]):
                labels.append({"startpage": i, "prefix": "", "style": "D", "firstpagenum": num[0]})
                prev = ("D", num[0], i)
        elif text and text.strip():
            # a Hebrew numeral or a daf (ב.): no PDF numbering style counts so; the label is the number as printed
            labels.append({"startpage": i, "prefix": text.strip(), "style": "", "firstpagenum": 1})
            prev = None
        elif prev is None and labels:
            labels.append({"startpage": i, "prefix": "", "style": "D", "firstpagenum": i + 1})
            prev = ("D", i + 1, i)
    try:
        if labels:
            j = labels[0]["startpage"]
            if j and labels[0]["style"] == "D" and labels[0]["firstpagenum"] - j >= 1:
                # pages before the first printed number count back from it
                labels[0] = {"startpage": 0, "prefix": "", "style": "D", "firstpagenum": labels[0]["firstpagenum"] - j}
            elif j:
                labels.insert(0, {"startpage": 0, "prefix": "", "style": "D", "firstpagenum": 1})
            _set_page_labels(doc, labels)
        cat = doc.pdf_catalog()
        if rtl:
            doc.xref_set_key(cat, "ViewerPreferences", "<</Direction/R2L>>")
        if hebrew:
            doc.xref_set_key(cat, "Lang", "(he)")
    except Exception:  # pragma: no cover  (older PyMuPDF: the PDF is still whole)
        pass


def facing_flow(work: Path, path: Path | None = None, font_set: str = "seforim", title: str | None = None,
                progress=print) -> dict:
    """The facing edition from flow pages (flow.facing_edition): each
    printed page as photographed, facing its translation as running text;
    work/clean/translation/facing.pdf unless a path is given."""
    from .flow import facing_edition
    work = Path(work)
    models = page_models(work, progress)
    if not models:
        raise RuntimeError("nothing to set: read the pages first")
    out = work / "clean" / "translation"
    out.mkdir(parents=True, exist_ok=True)
    return facing_edition(work, models, _art(work, models), F.FONT_SETS.get(font_set, F.FONT_SETS["seforim"]),
                          Path(path) if path else out / "facing.pdf", title, progress=progress)


def rebuild(work: Path, text: str = "original", pdf: bool = True, docx: bool = True,
            images: bool = True, font_set: str = "seforim", trim: str = "auto", progress=print,
            title: str | None = None, flow: bool | str = "auto") -> dict:
    """Set the whole book on fresh pages. text: "original" (the OCR text in
    its own language) or "translation" (pages without a translation keep
    their own text). Returns {"pdf": path, "docx": path, "images": [...]};
    for a translation also "fit": the summary of clean/translation/fit.json
    (pages whose translation had to be set too small to read, or ran over).

    flow (translation only; see flow.py): False keeps the printed page's
    layout, page for page. True writes only the flowing edition
    (clean/translation/flow.pdf, flow.docx): the translation at a reading
    size with its own page breaks. "auto" (the default) sets the pages in
    their layout and, if that came out too tight to read (needs_flow), the
    flowing edition as well; "pdf" and "docx" are then the flowing files,
    "layout_pdf" and "layout_docx" the page-for-page ones, "flow" the
    flowing edition's report."""
    import pymupdf
    work = Path(work)
    models = page_models(work, progress)
    if not models:
        raise RuntimeError("nothing to rebuild: read the pages first")
    lib = _art(work, models)
    if text == "translation" and flow is True:
        from .flow import flow_edition
        out = work / "clean" / text
        out.mkdir(parents=True, exist_ok=True)
        fl = flow_edition(work, models, lib, F.FONT_SETS.get(font_set, F.FONT_SETS["seforim"]), out, pdf, docx,
                          trim, title, progress=progress)
        return {"trim": fl["report"]["trim"], "flow": fl["report"], **{k: fl[k] for k in ("pdf", "docx") if k in fl}}
    book = Book(models, font_set, trim)
    out = work / "clean" / text
    out.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    names, fitted, numbers, out_text = [], [], [], []
    for stem, m in models:
        tr = _translations(work, stem) if text == "translation" else None
        halves = D.page_halves(m)
        # a spread is two printed pages; a right-to-left book's right page comes first
        order = list(range(len(halves)))
        if len(halves) == 2 and m.get("direction", "rtl") == "rtl":
            order.reverse()
        for h in order:
            page = doc.new_page(width=book.W, height=book.H)
            rows = set_page(page, m, h, book, lib, tr)
            names.append(stem if len(halves) == 1 else f"{stem}_{'LR'[h] if len(halves) == 2 else h}")
            fitted.append((names[-1], rows))
            here = [it for it in m["items"] if it["type"] == "text" and it.get("half", _half_of(m, it)) == h]
            numbers.append(next((it["lines"][0]["text"] for it in here if it["role"] == "pageno"), None))
            out_text += [(tr or {}).get(it.get("seg") or "") or it.get("text") or "" for it in here[:6]]
        progress(f"set {stem}")
    res: dict = {"trim": book.trim_name}
    if pdf:
        sample = " ".join(out_text)[:6000]
        rtl = F.is_rtl(sample) if sample.strip() else models[0][1].get("direction", "rtl") == "rtl"
        _pdf_housekeeping(doc, numbers, rtl, title, hebrew=rtl and text == "original"
                          and bool(F.HEB.search(sample)) and not any("\u0600" <= c <= "\u06ff" for c in sample))
        p = out / "book.pdf"
        # every line's box embeds its fonts again: keep only the letters used
        # and merge the copies (63 MB -> 1.4 MB on four Pninei Simcha pages)
        try:
            doc.subset_fonts()
        except Exception:  # pragma: no cover  (older PyMuPDF)
            pass
        doc.save(p, garbage=4, deflate=True)
        res["pdf"] = p
    if images:
        res["images"] = []
        for page, name in zip(doc, names):
            ip = out / f"{name}.jpg"
            page.get_pixmap(dpi=OUT_DPI).save(ip, jpg_quality=90)
            res["images"].append(ip)
    if docx:
        from .docx_out import write_docx
        res["docx"] = write_docx(models, book, lib, out / "book.docx",
                                 {stem: _translations(work, stem) for stem, _ in models} if text == "translation" else None)
    (out / "pages.json").write_text(json.dumps(names), encoding="utf-8")
    if text == "translation":
        rep = fit_report(fitted)
        fp = out / "fit.json"
        fp.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
        sm = rep["summary"]
        res["fit"] = dict(sm, path=fp)
        if sm["tight_pages"]:
            progress(f"warning: {sm['tight_pages']} of {sm['translated_pages']} translated pages are too tight to read "
                     f"(text under {READABLE_PT:g} pt, smallest {sm['smallest_body_pt']:g} pt"
                     + (f"; {sm['overflow_paragraphs']} paragraphs run over their room" if sm["overflow_paragraphs"] else "")
                     + f"): {', '.join(sm['tight'][:8])}{' ...' if len(sm['tight']) > 8 else ''}. See {fp}")
        if flow == "auto" and needs_flow(sm) and (pdf or docx):
            from .flow import flow_edition
            progress("the translation does not fit the printed pages at a readable size: "
                     "writing the flowing edition as well (flow.pdf, flow.docx)")
            fl = flow_edition(work, models, lib, book.fonts, out, pdf, docx, "auto", title, progress=progress)
            for k in ("pdf", "docx"):
                if k in fl:
                    if k in res:
                        res["layout_" + k] = res[k]
                    res[k] = fl[k]
            res["flow"] = fl["report"]
    return res


def needs_flow(summary: dict) -> bool:
    """Is a translation set page for page too tight to be the edition a
    reader is given? Yes if the usual page's text is under READABLE_PT, or
    more than a tenth of the translated pages are tight (under READABLE_PT,
    or text that ran over its room)."""
    n = summary.get("translated_pages") or 0
    if not n:
        return False
    med = summary.get("median_body_pt")
    return (med is not None and med < READABLE_PT) or summary.get("tight_pages", 0) > 0.1 * n
