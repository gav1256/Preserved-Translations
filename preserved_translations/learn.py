"""Learning mode: read the book in its own language and see the translation
of a word or phrase beside it.

The page is shown as the program keeps it for the book (work/pages/, the
scan the text was read from, so the original type and layout are kept). Each
word on it gets a box, so a tap picks a word and a drag picks a phrase. What
is shown for a selection:

* the translation of the paragraph it is in (work/translations/), with the
  words that render the selection marked when they are known;
* the book's glossary entries (work/glossary.json) that the selection holds;
* a gloss for the word or phrase in this place: looked up once with the
  translator back-end the app is set to, then kept in work/learn/glosses.json.
  As everywhere else in this program, the model gets TEXT only (the selection,
  its paragraph, the paragraph's translation and the book's profile), never
  the page image.

Word boxes: the OCR keeps line boxes, not word boxes, so the words of a line
are placed on the page by the white gaps between them (the widest gaps in the
line's ink are the word spaces). They are kept in work/learn/<page>.words.json.
"""
from __future__ import annotations

import html
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

HEB = re.compile(r"[֐-׿]")
LAT = re.compile(r"[A-Za-z]")
WORDS_VERSION = 2
MAX_PHRASE_WORDS = 40

GLOSS_SYSTEM = """You help someone who is learning to read {src}. They are reading a book in
{src} and have picked a word or phrase on the page; the book has been translated into {tgt}.
You receive JSON with:
- "book": what the book is (title, subject, style), so words are read in this book's sense.
- "selection": the word or phrase they picked, as printed (OCR text: it can have OCR errors).
- "paragraph": the {src} paragraph it is in.
- "paragraph_translation": the book's {tgt} translation of that paragraph ("" if not made yet).
- "glossary": how the book translates some of its terms.

Answer with ONLY a JSON object:
{{"translation": "<the selection in {tgt}, as it is meant in this paragraph>",
  "match": "<the words of paragraph_translation that translate the selection, copied exactly; \\"\\" if none>",
  "base_form": "<for a single word: its dictionary form (and root, for Hebrew); else \\"\\">",
  "note": "<at most one short sentence on grammar, idiom or sense; \\"\\" if nothing useful>"}}"""


# ---------------------------------------------------------------- word boxes

def is_rtl(text: str) -> bool:
    return len(HEB.findall(text)) > len(LAT.findall(text))


def ink_of(gray: np.ndarray) -> np.ndarray:
    """Dark ink on the page (True), by Otsu's threshold."""
    import cv2
    _, b = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    return b > 0


def _gaps(cols: np.ndarray) -> list[tuple[int, int]]:
    """White runs between ink in a column profile: (start, end) pairs, ends exclusive."""
    on = np.flatnonzero(cols)
    if on.size == 0:
        return []
    out = []
    for a, b in zip(on[:-1], on[1:]):
        if b - a > 1:
            out.append((int(a) + 1, int(b)))
    return out


def _choose_spaces(gaps: list[tuple[int, int]], lens: list[int], left: int, right: int) -> list[tuple[int, int]]:
    """The n-1 gaps (in order) that best split ink [left, right) into words of
    these lengths (visual order): wide gaps are preferred, and each word should
    be about as wide as its letters make it. Picking only the widest gaps goes
    wrong on a tight justified line, where one word space can be narrower than
    the white beside a superscript note number or inside a letter."""
    n = len(lens)
    k = n - 1
    if k <= 0 or len(gaps) < k:
        return []
    widths = sorted((b - a for a, b in gaps), reverse=True)
    space = float(np.median(widths[:k])) or 1.0
    cand = sorted(sorted(gaps, key=lambda g: g[1] - g[0], reverse=True)[:4 * n + 10])
    letter = max(1.0, (right - left - k * space) / max(1, sum(lens)))

    def word_cost(i, a, b):  # word i spanning ink [a, b)
        return ((b - a - lens[i] * letter) / (2.0 * letter + 0.1 * lens[i] * letter)) ** 2

    def gap_cost(g):
        r = (g[1] - g[0]) / space
        return 0.0 if r >= 0.8 else 6.0 * (0.8 - r) ** 2 / 0.64

    G = len(cand)
    INF = float("inf")
    # best[j][c]: cost of words 0..j with the space after word j at gap c
    best = [[INF] * G for _ in range(k)]
    back = [[-1] * G for _ in range(k)]
    for c, g in enumerate(cand):
        best[0][c] = word_cost(0, left, g[0]) + gap_cost(g)
    for j in range(1, k):
        for c in range(j, G):
            g = cand[c]
            gc = gap_cost(g)
            for p in range(j - 1, c):
                v = best[j - 1][p]
                if v == INF:
                    continue
                v += word_cost(j, cand[p][1], g[0]) + gc
                if v < best[j][c]:
                    best[j][c], back[j][c] = v, p
    last = min(range(G), key=lambda c: best[k - 1][c] + word_cost(k, cand[c][1], right)
               if best[k - 1][c] < INF else INF)
    if best[k - 1][last] == INF:
        return []
    out, c = [], last
    for j in range(k - 1, -1, -1):
        out.append(cand[c])
        c = back[j][c]
    return out[::-1]


def split_line(ink: np.ndarray, bbox, words: list[str], rtl: bool) -> list[list[int]]:
    """Boxes for the words of one line (in the order given, i.e. reading order).

    The word spaces are white gaps in the line's ink, chosen by _choose_spaces;
    when the ink shows fewer gaps than that (touching letters, noise), the line
    is shared out by the words' lengths instead."""
    x0, y0, x1, y1 = (int(v) for v in bbox)
    n = len(words)
    if n == 0:
        return []
    if n == 1:
        return [[x0, y0, x1, y1]]
    vis = words[::-1] if rtl else list(words)  # left to right on the page
    crop = ink[max(0, y0):max(y0 + 1, y1), max(0, x0):max(x0 + 1, x1)]
    cols = crop.sum(axis=0) > 0 if crop.size else np.zeros(0, bool)
    gaps = _gaps(cols)
    cuts: list[tuple[int, int]] = []
    if len(gaps) >= n - 1:
        on = np.flatnonzero(cols)
        lens = [max(1, len(re.sub(r"[\u0591-\u05C7]", "", w))) for w in vis]
        cuts = _choose_spaces(gaps, lens, int(on[0]), int(on[-1]) + 1)
    if cuts:
        edges = [x0] + [x0 + (a + b) // 2 for a, b in cuts] + [x1]
    else:  # proportional to the words' lengths (plus a space each)
        lens = np.array([len(w) + 1 for w in vis], float)
        pos = np.concatenate([[0], np.cumsum(lens)]) / lens.sum()
        edges = [int(round(x0 + p * (x1 - x0))) for p in pos]
    spans = [[edges[i], y0, edges[i + 1], y1] for i in range(n)]
    if cuts:
        # trim each box to its ink, so a highlight sits on the word itself
        for s in spans:
            a, b = s[0] - x0, s[2] - x0
            on = np.flatnonzero(cols[max(0, a):max(0, b)])
            if on.size:
                s[0], s[2] = x0 + a + int(on[0]), x0 + a + int(on[-1]) + 1
    return spans[::-1] if rtl else spans


@dataclass
class Word:
    i: int          # index in the page's reading order
    text: str
    box: list[int]  # x0, y0, x1, y1 in page pixels
    seg: str        # segment id
    para: str       # paragraph id ("" when the layout has none)
    line: int       # line number in the segment


def _layout_paragraphs(lay: dict) -> dict:
    """segment id -> paragraph id. Layouts without paragraphs (extractors 1
    and 2) get one per segment, numbered as translate.load_pages does."""
    if lay.get("paragraphs"):
        return {s: p["id"] for p in lay["paragraphs"] for s in p["segs"]}
    out, n = {}, 0
    for sg in lay["segments"]:
        if sg["kind"] == "skip":
            continue
        n += 1
        out[sg["id"]] = f"p{n}"
    return out


def reading_segments(lay: dict) -> list[dict]:
    """The page's segments in reading order (by paragraph order when known)."""
    segs = {s["id"]: s for s in lay["segments"]}
    order: list[str] = []
    for st in lay.get("streams") or []:
        for pid in st.get("paragraphs", []):
            para = next((p for p in lay.get("paragraphs", []) if p["id"] == pid), None)
            for sid in (para or {}).get("segs", []):
                if sid in segs and sid not in order:
                    order.append(sid)
    for p in lay.get("paragraphs") or []:
        for sid in p["segs"]:
            if sid in segs and sid not in order:
                order.append(sid)
    for s in lay["segments"]:
        if s["id"] not in order:
            order.append(s["id"])
    return [segs[s] for s in order if segs[s]["kind"] != "skip"]


def word_texts(lay: dict) -> list[str]:
    """The page's words in the same reading order as page_words(), without
    their boxes (no page image needed: for searching the whole book)."""
    return [w for sg in reading_segments(lay) for ln in sg.get("lines", []) for w in (ln.get("text") or "").split()]


# Find: quote marks inside a word are dropped, so an abbreviation is found
# however its marks are typed (רש"י, רש״י, רשי); web/reader.js has the same
# rules (findNorm, matchWords) and tests/find_vectors.json checks both.
_FIND_QUOTES = dict.fromkeys(map(ord, "\"'`\u00b4\u05f3\u05f4\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u2032\u2033"))
_FIND_FINALS = str.maketrans("\u05da\u05dd\u05df\u05e3\u05e5", "\u05db\u05de\u05e0\u05e4\u05e6")


def find_norm(s: str) -> str:
    """Text as Find compares it: no vowel points or cantillation, no quote
    marks (geresh, gershayim, " and '), other punctuation (the maqaf too) as
    a space, lower case, final letters as their plain forms."""
    s = unicodedata.normalize("NFD", s or "").replace("\u05be", " ")  # maqaf
    s = "".join(c for c in s if not ("\u0591" <= c <= "\u05c7") and unicodedata.category(c)[0] != "M")
    s = re.sub(r"[\W_]+", " ", s.translate(_FIND_QUOTES)).strip().lower()
    return s.translate(_FIND_FINALS)


def match_words(words: list[str], query: str) -> list[tuple[int, int]]:
    """(first, last) word indices where the query occurs. Vowel points,
    cantillation, punctuation, quote marks (so abbreviations: רש"י = רש״י =
    רשי), final-letter forms and case are ignored. One word matches inside a
    word (so a Hebrew word is found with its prefixes, ו ה ב ל ...); a phrase
    matches whole words in between, its first word may carry a prefix and its
    last word may go on (a suffix). Words joined by a maqaf or hyphen count
    as separate words of a phrase."""
    q = find_norm(query).split()
    if not q:
        return []
    whole, parts = [], []
    for i, w in enumerate(words):
        ps = find_norm(w).split()
        if ps:
            whole.append((i, "".join(ps)))
            parts += [(i, t) for t in ps]
    if len(q) == 1:
        return [(i, i) for i, t in whole if q[0] in t]
    out = []
    for k in range(len(parts) - len(q) + 1):
        win = [t for _, t in parts[k:k + len(q)]]
        if (win[0].endswith(q[0]) and win[-1].startswith(q[-1]) and
                all(a == b for a, b in zip(win[1:-1], q[1:-1]))):
            hit = (parts[k][0], parts[k + len(q) - 1][0])
            if hit not in out:
                out.append(hit)
    return out


def page_words(work: Path, stem: str, lay: dict | None = None) -> list[Word]:
    """Every word of a page with its box, in reading order (cached)."""
    lay = lay or json.loads((work / "layout" / f"{stem}.json").read_text(encoding="utf-8"))
    cache = work / "learn" / f"{stem}.words.json"
    lp = work / "layout" / f"{stem}.json"
    if cache.exists() and (not lp.exists() or cache.stat().st_mtime >= lp.stat().st_mtime):
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if data.get("version") == WORDS_VERSION:
                return [Word(**w) for w in data["words"]]
        except (ValueError, KeyError, TypeError):
            pass
    img = page_image(work, lay)
    ink = None
    if img and img.exists():
        from PIL import Image
        with Image.open(img) as im:
            ink = ink_of(np.asarray(im.convert("L")))
    paras = _layout_paragraphs(lay)
    words: list[Word] = []
    for sg in reading_segments(lay):
        for li, ln in enumerate(sg.get("lines", [])):
            ws = (ln.get("text") or "").split()
            if not ws:
                continue
            rtl = is_rtl(ln["text"])
            if ink is None:
                boxes = split_line(np.zeros((1, 1), bool), ln["bbox"], ws, rtl)
            else:
                boxes = split_line(ink, ln["bbox"], ws, rtl)
            for w, b in zip(ws, boxes):
                words.append(Word(len(words), w, [int(v) for v in b], sg["id"], paras.get(sg["id"], ""), li))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"version": WORDS_VERSION, "words": [asdict(w) for w in words]},
                                ensure_ascii=False), encoding="utf-8")
    return words


def page_image(work: Path, lay: dict) -> Path | None:
    name = lay.get("image") or lay.get("source")
    return work / "pages" / name if name else None


def word_at(words: list[Word], x: float, y: float, slack: int = 4) -> Word | None:
    """The word under a point of the page (nearest box within a few pixels)."""
    best, bd = None, None
    for w in words:
        x0, y0, x1, y1 = w.box
        dx = max(x0 - slack - x, 0, x - x1 - slack)
        dy = max(y0 - slack - y, 0, y - y1 - slack)
        if dx == 0 and dy == 0:
            d = (x - (x0 + x1) / 2) ** 2 + (y - (y0 + y1) / 2) ** 2
            if bd is None or d < bd:
                best, bd = w, d
    return best


def phrase(words: list[Word], a: int, b: int) -> list[Word]:
    """Words a..b of the page (either order), at most MAX_PHRASE_WORDS."""
    lo, hi = sorted((a, b))
    return words[lo:min(hi + 1, lo + MAX_PHRASE_WORDS)]


# ---------------------------------------------------------------- the book

def _tr_text(val) -> str:
    """A segment's translation: plain text, or {"he": text, "merge": [...]}."""
    if isinstance(val, dict):
        val = val.get("he") or val.get("text") or ""
    return val if isinstance(val, str) else ""


class LearnBook:
    """Read access to a translated book's work folder for learning mode."""

    def __init__(self, work: Path, src: str = "", tgt: str = ""):
        self.work = Path(work)
        self.layout_paths = sorted((self.work / "layout").glob("*.json"))
        self.stems = [p.stem for p in self.layout_paths]
        prof = self.profile()
        self.src = src or prof.get("source_language") or "Hebrew"
        self.tgt = tgt or prof.get("target_language") or "English"
        self._lay: dict[str, dict] = {}
        self._words: dict[str, list[Word]] = {}

    # --- files ----------------------------------------------------------------
    def _json(self, p: Path, default):
        try:
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default
        except (ValueError, OSError):
            return default

    def profile(self) -> dict:
        return self._json(self.work / "book.json", {})

    def glossary(self) -> list[dict]:
        g = self._json(self.work / "glossary.json", {})
        return g.get("terms", []) if isinstance(g, dict) else (g if isinstance(g, list) else [])

    def layout(self, stem: str) -> dict:
        if stem not in self._lay:
            self._lay[stem] = json.loads((self.work / "layout" / f"{stem}.json").read_text(encoding="utf-8"))
        return self._lay[stem]

    def image(self, stem: str) -> Path | None:
        return page_image(self.work, self.layout(stem))

    def words(self, stem: str) -> list[Word]:
        if stem not in self._words:
            self._words[stem] = page_words(self.work, stem, self.layout(stem))
        return self._words[stem]

    def translated(self, stem: str) -> bool:
        t = self._json(self.work / "translations" / f"{stem}.json", None)
        return bool(t) and not t.get("_partial")

    # --- paragraphs -------------------------------------------------------------
    def paragraphs(self, stem: str, raw: bool = False) -> list[dict]:
        """The page's paragraphs in reading order: id, kind, source text, translation.
        Note markers of the translation ([^x], notes.py) come as raised digits
        unless raw is asked for."""
        from .notes import show
        lay = self.layout(stem)
        segs = {s["id"]: s for s in lay["segments"]}
        tr = self._json(self.work / "translations" / f"{stem}.json", {})
        ptr = self._json(self.work / "translations" / f"{stem}.paras.json", {})
        sid2pid = _layout_paragraphs(lay)
        order: list[str] = []
        for sg in reading_segments(lay):
            pid = sid2pid.get(sg["id"], sg["id"])
            if pid not in order:
                order.append(pid)
        by_pid: dict[str, list[str]] = {}
        for sid, pid in sid2pid.items():
            by_pid.setdefault(pid, []).append(sid)
        if lay.get("paragraphs"):
            by_pid = {p["id"]: list(p["segs"]) for p in lay["paragraphs"]}
        heads = {p["id"]: bool(p.get("heading")) for p in lay.get("paragraphs") or []}
        merged_into = {m: sid for sid, v in tr.items() if isinstance(v, dict) for m in v.get("merge") or []}
        out = []
        for pid in order:
            sids = [s for s in by_pid.get(pid, []) if s in segs]
            source = " ".join(segs[s].get("text") or "" for s in sids).strip()
            if not source:
                continue
            kinds = {segs[s]["kind"] for s in sids}
            keep = kinds == {"keep"}
            t = ptr.get(pid) or " ".join(filter(None, (_tr_text(tr.get(s)) for s in sids))).strip()
            if not t and not keep:  # pieces the translation joined to another segment share its text
                holders = [merged_into[s] for s in sids if s in merged_into]
                t = " ".join(dict.fromkeys(filter(None, (_tr_text(tr.get(h)) for h in holders)))).strip()
            if not raw and "[^" in t:
                t = show(t)
            out.append({"id": pid, "segs": sids, "source": source, "keep": keep,
                        "heading": heads.get(pid, False), "translation": source if keep else t})
        return out

    def paragraph(self, stem: str, pid: str) -> dict | None:
        return next((p for p in self.paragraphs(stem) if p["id"] == pid), None)

    # --- search -----------------------------------------------------------------
    def search(self, query: str, limit: int = 500, context: int = 6) -> list[dict]:
        """Every place in the book's OCR text where the word or phrase occurs:
        page, first and last word index (as in words()), and a snippet."""
        hits = []
        for stem in self.stems:
            ws = word_texts(self.layout(stem))
            for a, b in match_words(ws, query):
                hits.append({"stem": stem, "first": a, "last": b, "text": " ".join(ws[a:b + 1]),
                             "before": " ".join(ws[max(0, a - context):a]),
                             "after": " ".join(ws[b + 1:b + 1 + context])})
                if len(hits) >= limit:
                    return hits
        return hits

    # --- look-ups ---------------------------------------------------------------
    def glossary_hits(self, text: str, limit: int = 6) -> list[dict]:
        """Glossary terms in the selection, or (for one word) terms that hold it."""
        from .translate import _norm
        t = _norm(text)
        if not t:
            return []
        padded = f" {t} "
        hits, seen = [], set()
        for term in self.glossary():
            k = _norm(term.get("source", ""))
            if not k or k in seen:
                continue
            if k == t or f" {k} " in padded or (" " not in t and len(t) > 1 and t in k.split()):
                hits.append(term)
                seen.add(k)
        hits.sort(key=lambda x: (_norm(x["source"]) != t, len(x["source"])))
        return hits[:limit]

    def _gloss_path(self) -> Path:
        return self.work / "learn" / "glosses.json"

    @staticmethod
    def gloss_key(text: str, stem: str, pid: str) -> str:
        from .translate import _norm
        return f"{stem}/{pid}|{_norm(text)}"

    def cached_gloss(self, text: str, stem: str, pid: str) -> dict | None:
        return self._json(self._gloss_path(), {}).get(self.gloss_key(text, stem, pid))

    def save_gloss(self, text: str, stem: str, pid: str, gloss: dict) -> None:
        p = self._gloss_path()
        data = self._json(p, {})
        data[self.gloss_key(text, stem, pid)] = gloss
        p.parent.mkdir(parents=True, exist_ok=True)
        from .files import write_json
        write_json(p, data)

    def gloss_request(self, text: str, stem: str, pid: str) -> tuple[str, str]:
        """(system, user) for the model: text only."""
        para = self.paragraph(stem, pid) or {"source": text, "translation": ""}
        prof = {k: v for k, v in self.profile().items() if k in ("title", "author", "genre", "subject",
                                                                  "period", "style", "notes") and v}
        user = {"book": prof, "selection": text, "paragraph": para["source"],
                "paragraph_translation": para["translation"],
                "glossary": [{k: v for k, v in t.items() if k in ("source", "target", "note") and v}
                             for t in self.glossary_hits(para["source"], limit=30)]}
        return GLOSS_SYSTEM.format(src=self.src, tgt=self.tgt), json.dumps(user, ensure_ascii=False, indent=1)

    def ask(self, provider, text: str, stem: str, pid: str) -> dict:
        """Gloss the selection with a back-end (anything with complete(system,
        user) -> str), keep it, and return it."""
        from .providers import parse_json_object
        system, user = self.gloss_request(text, stem, pid)
        ans = parse_json_object(provider.complete(system, user))
        gloss = {k: str(ans.get(k) or "").strip() for k in ("translation", "match", "base_form", "note")}
        if not gloss["translation"]:
            raise ValueError("the model gave no translation")
        self.save_gloss(text, stem, pid, gloss)
        return gloss


# ---------------------------------------------------------------- display

def markup_html(text: str) -> str:
    """The translation's light markup (**bold**, newlines) as HTML."""
    t = html.escape(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return t.replace("\t", " ").replace("\n", "<br>")


def highlight(translation: str, match: str) -> str:
    """The paragraph translation as HTML with the selection's rendering marked
    (as whole words when it occurs so, else anywhere)."""
    plain = translation.replace("**", "")
    m = (match or "").replace("**", "").strip()
    if not m:
        return markup_html(translation)
    hit = re.search(r"(?<!\w)" + re.escape(m) + r"(?!\w)", plain, re.I) or re.search(re.escape(m), plain, re.I)
    if not hit:
        return markup_html(translation)
    i, j = hit.span()
    return (markup_html(plain[:i]) + '<span style="background:#ffe58a">' + markup_html(plain[i:j]) +
            "</span>" + markup_html(plain[j:]))
