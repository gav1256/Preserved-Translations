"""Unclear spots settled before the person is asked.

An unclear spot (sefer_ocr.rescan) is a text box our OCR read badly on a
page that is otherwise fine: often a heading in a display typeface. Before
the app asks the person, it tries other readers on the spot's crop only,
in the order chosen in Settings (default: Dicta's free OCR, Google Vision
when a key is set, our own engine read again close up, then the AI model the
person connected, only if they turned that on):

* a reading whose words are real words (the Hebrew word list, or words read
  three times elsewhere in the book), and that a second reader agrees with
  or that is close to what OCR read, is used, and the spot is settled;
* a reading by the AI model is used only where the other readers bear it
  out word for word: a vision model tends to put the likely word where the
  print has an abbreviation, a rare, Aramaic or Yiddish word or a misprint,
  and such a "corrected" word is a real word, so the word list cannot tell.
  Any word of its reading that no other reader read makes it a suggestion;
* otherwise the readings are kept as suggestions (work/rescan/suggestions.json),
  so the person picks one or types the text: they are asked only about what
  no reader could settle.

Single unclear words (the engine's "unclear_words") go the same way, word
by word (resolve_words): first the readers on this computer (the second
line reader HeOCR, which is not Tesseract, then our OCR close up), then
the web readers of the chain. A word is settled when a reader that is not
an AI model read the same letters as OCR and the word list knows the word
(or that reader is sure, or a second reader read it so too); it is changed
only to a word the word list knows, in place of one it does not know. An
AI model's word counts only where such a reader read the same.

Only the small crop of a spot leaves the computer, never a page.
"""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import tempfile
from difflib import SequenceMatcher
from pathlib import Path

DICTA_URL = "https://segmentserver.dicta.org.il/ocr/"
READERS = ("dicta", "google", "engine", "ai")
NAMES = {"dicta": "Dicta OCR", "google": "Google Vision", "engine": "our OCR, close up", "ai": "AI model",
         "heocr": "second reader"}
WORD_READERS = ("heocr", "engine", "dicta", "google", "ai")   # single words: this computer's readers first
WORD_SURE = 0.90      # the second reader's least sure letter of a word it is "sure" of (0-1)
WEB_WORDS = 200       # at most this many words (the least sure) go to web readers and the AI model
_NIQQUD = re.compile(r"[֑-ׇ]")
_STRIP = "()[],.;:\"'׳״!?-–—*"


# --- readers (each takes the crop's path and the book's language) ----------------
def read_dicta(crop: Path, hebrew: bool) -> str:
    """Dicta's free web OCR (Hebrew only; CC BY-NC-SA, non-commercial use)."""
    if not hebrew:
        return ""
    import urllib.request
    import uuid
    from PIL import Image
    buf = io.BytesIO()
    with Image.open(crop) as im:
        im = im.convert("RGB")
        if im.height < 120:                       # small crops read better enlarged
            k = 120 / im.height
            im = im.resize((int(im.width * k), 120))
        im.save(buf, "JPEG", quality=92)
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"spot.jpg\"\r\n"
            "Content-Type: image/jpeg\r\n\r\n").encode() + buf.getvalue() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(DICTA_URL, data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        ans = json.loads(r.read().decode("utf-8-sig"))
    return " ".join(str(ans.get("text", "") if isinstance(ans, dict) else "").split())


def read_google(crop: Path, hebrew: bool) -> str:
    from sefer_ocr import google_ocr
    key = google_ocr.api_key()
    if not key:
        return ""
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d) / "spot.png"
        tmp.write_bytes(Path(crop).read_bytes())
        ans = google_ocr.annotate(tmp, key)
    return " ".join(ans.get("fullTextAnnotation", {}).get("text", "").split())


def read_engine(crop: Path, hebrew: bool) -> list[str]:
    """Our OCR again, on the crop enlarged, with each Hebrew model we have."""
    from PIL import Image
    from sefer_ocr import models
    out = []
    with tempfile.TemporaryDirectory() as d:
        big = Path(d) / "spot.png"
        with Image.open(crop) as im:
            im = im.convert("L")
            k = max(1.0, 64 / max(1, im.height / 1.5))
            im.resize((int(im.width * min(k, 4)), int(im.height * min(k, 4))), Image.Resampling.LANCZOS).save(big)
        setups = [models.hebrew_setup("rivok", None), (None, "heb")] if hebrew else [(None, "eng")]
        for tessdata, lang in setups:
            cmd = ["tesseract", str(big), "-"] + (["--tessdata-dir", str(tessdata)] if tessdata else []) + \
                ["-l", lang, "--psm", "7" if Image.open(big).height < 160 else "6"]
            try:
                t = subprocess.run(cmd, capture_output=True, text=True, timeout=120, encoding="utf-8",
                                   errors="replace", env={**os.environ, "OMP_THREAD_LIMIT": "1"}).stdout
            except (OSError, subprocess.SubprocessError):
                continue
            t = " ".join(t.split())
            if t:
                out.append(t)
    return out


def read_ai(crop: Path, hebrew: bool, backend: str, **kw) -> str:
    from .jobs import UNREADABLE, spot_prompt
    from .providers.llm import LLM
    llm = LLM(backend, model=kw.get("model") or None, api_key=kw.get("api_key"), base_url=kw.get("base_url"))
    t = llm.read_image(Path(crop).read_bytes(), spot_prompt("Hebrew" if hebrew else "English"))
    return "" if not t or UNREADABLE in t else " ".join(t.split())


# --- judging readings ---------------------------------------------------------------
def _core(w: str) -> str:
    return _NIQQUD.sub("", w).strip(_STRIP)


def _words(text: str) -> list[str]:
    return [w for w in (_core(t) for t in text.split()) if len(w) >= 2 and not w.isdigit()]


def known_share(text: str, lex: dict | None, seen: dict[str, int]) -> float:
    ws = _words(text)
    if not ws:
        return 0.0
    ok = sum(1 for w in ws if (lex and w in lex) or seen.get(w.lower(), 0) >= 3)
    return ok / len(ws)


def _sim(a: str, b: str) -> float:
    a, b = " ".join(_core(w) for w in a.split()), " ".join(_core(w) for w in b.split())
    return SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0.0


def _tokens(text: str) -> list[str]:
    return [w for w in (_core(t) for t in text.split()) if w]


def ai_borne_out(text: str, ocr: str, readings: list[tuple[str, str]]) -> bool:
    """Is an AI model's reading borne out by readers that only read? A vision
    model often writes the likely word in place of the printed one (an
    abbreviation, a rare, Aramaic or Yiddish word, a misprint), and what it
    writes is a real word, so the word list cannot catch it. Its reading
    counts only when a reader that is not an AI model (Dicta, Google, our OCR
    close up) read the same line (0.9 alike), and each of its words was read
    the same, letter for letter, by such a reader or by the page's own OCR:
    the AI model then only chooses between what the others read, and never
    brings in a word of its own."""
    mine = _tokens(text)
    others = [t for who, t in readings if who != "ai" and t]
    if not mine or not any(_sim(text, o) >= 0.9 for o in others):
        return False
    backed = [False] * len(mine)
    for o in others + [ocr]:
        for a, _, n in SequenceMatcher(None, mine, _tokens(o), autojunk=False).get_matching_blocks():
            backed[a:a + n] = [True] * n
    return all(backed)


def judge(ocr: str, readings: list[tuple[str, str]], lex: dict | None, seen: dict[str, int]) -> tuple[str, str] | None:
    """The reading to use, as (text, reader), or None to ask the person.
    Used: a reading of the same line (close to what OCR read) with clearly
    more real words than OCR's; or a reading two readers agree on that is
    mostly real words; or, when two readers read just what OCR read, OCR's
    own text (it was right, only unsure). An AI model's reading is used only
    when the other readers bear out each word of it (ai_borne_out), and it
    counts as the second reader for another reader's text only when it read
    just the same words."""
    ko = known_share(ocr, lex, seen)
    scored = sorted(((known_share(t, lex, seen), i, who, t) for i, (who, t) in enumerate(readings) if t),
                    key=lambda s: (-s[0], s[1]))
    usable = {i for _, i, who, t in scored if who != "ai" or ai_borne_out(t, ocr, readings)}
    same_as_ocr = [(k, i, who, t) for k, i, who, t in scored if _sim(t, ocr) >= 0.95]
    if len(same_as_ocr) >= 2:
        # the best of them (OCR's own text, or a letter put right)
        best = next(((k, who, t) for k, i, who, t in same_as_ocr if i in usable), None)
        if best and best[0] >= ko:
            return best[2], best[1]
        return ocr, (best[1] if best else same_as_ocr[0][2])
    n_ocr = len(_words(ocr))
    for k, i, who, t in scored:
        if i not in usable or abs(len(_words(t)) - n_ocr) > 1:
            continue                              # words lost, or junk read beside the spot; an AI's own words
        if k >= max(0.75, ko + 0.2) and _sim(t, ocr) >= 0.5:
            return t, who
        # a second reader that read nearly the same; an AI model only when it read just the same
        # (where it differs it may have written the likely word, which bears nothing out)
        agree = [o for _, j, w, o in scored if j != i and
                 (_tokens(o) == _tokens(t) if "ai" in (w, who) else _sim(t, o) >= 0.9)]
        if agree and k >= 0.6 and k >= ko:
            return t, who
    return None


def suggestions_path(work: Path) -> Path:
    return Path(work) / "rescan" / "suggestions.json"


def load_suggestions(work: Path) -> dict:
    try:
        return json.loads(suggestions_path(work).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def resolve(book, chain: list[str] | None = None, ai: str = "", **ai_kw) -> dict:
    """The unclear spots (resolve_spots), then the single unclear words
    (resolve_words), through the readers of `chain`. Returns what
    resolve_spots returns, with "words": what resolve_words returns."""
    r = resolve_spots(book, chain, ai, **ai_kw)
    r["words"] = resolve_words(book, chain, ai, **ai_kw)
    return r


def resolve_spots(book, chain: list[str] | None = None, ai: str = "", **ai_kw) -> dict:
    """Try the readers in `chain` on every unclear spot of the book; settle
    the spots they agree on, keep suggestions for the rest.
    Returns {"settled": n, "left": n, "by": {reader: n}}."""
    from sefer_ocr import lexicon
    from sefer_ocr.retakes import book_words
    from . import jobs
    chain = [r for r in (chain or ["dicta", "google", "engine", "ai"]) if r in READERS]
    if not ai:
        chain = [r for r in chain if r != "ai"]
    rep = jobs.rescan_report(book)
    spots = [e for e in rep.get("rescan", []) if e["action"] == "unclear" and e.get("crop")]
    if not spots:
        return {"settled": 0, "left": 0, "by": {}}
    src, _ = jobs.languages(book)
    hebrew = src == "Hebrew"
    lex = lexicon.load() if hebrew else None
    seen = book_words(book.work)
    sugg = load_suggestions(book.work)
    failed: set[str] = set()                   # a reader that can't be reached is not tried again
    settled, by = 0, {}
    for e in spots:
        crop = book.work / e["crop"]
        if not crop.exists():
            continue
        readings: list[tuple[str, str]] = []
        pick = None
        for who in chain:
            if who in failed:
                continue
            try:
                if who == "dicta":
                    got = [read_dicta(crop, hebrew)]
                elif who == "google":
                    got = [read_google(crop, hebrew)]
                elif who == "engine":
                    got = read_engine(crop, hebrew)
                else:
                    got = [read_ai(crop, hebrew, ai, **ai_kw)]
            except Exception as err:  # noqa: BLE001 - offline, refused, no key: go on without it
                failed.add(who)
                print(f"{NAMES[who]} could not be used ({type(err).__name__}); going on without it", flush=True)
                continue
            readings += [(who, t) for t in got if t]
            pick = judge(e.get("ocr", ""), readings, lex, seen)
            if pick:
                break
        where = e["where"]
        if pick:
            text, who = pick
            jobs.set_spot_text(book, where["key"], e["seg"], text, f"auto: {NAMES[who]}")
            settled += 1
            by[who] = by.get(who, 0) + 1
            sugg.pop(jobs.item_id(e) + ":" + e["seg"], None)
            print(f"image {where['image']}: {NAMES[who]} read the unclear spot: {text[:70]}", flush=True)
        else:
            seen_t, opts = set(), []
            for who, t in sorted(readings, key=lambda r: -known_share(r[1], lex, seen)):
                if t not in seen_t and t != e.get("ocr"):
                    seen_t.add(t)
                    opts.append({"text": t, "by": NAMES[who]})
            if opts:
                sugg[jobs.item_id(e) + ":" + e["seg"]] = opts[:4]
    p = suggestions_path(book.work)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(sugg, ensure_ascii=False, indent=1), encoding="utf-8")
    rep = jobs.check_pages(book, quiet=True)
    left = sum(1 for e in rep["rescan"] if e["action"] == "unclear")
    print(f"unclear spots: {settled} settled without asking you, {left} left", flush=True)
    return {"settled": settled, "left": left, "by": by}


def suggestions_for(book, entry: dict) -> list[dict]:
    from . import jobs
    return load_suggestions(book.work).get(jobs.item_id(entry) + ":" + entry.get("seg", ""), [])


# --- single unclear words ------------------------------------------------------------
_QUOTE = str.maketrans({"״": '"', "“": '"', "”": '"', "„": '"', "׳": "'", "’": "'", "‘": "'"})
_MARKS = re.compile("[\"'־-]")


def _letters(t: str) -> str:
    """The letters and digits of a word: no points, quote marks or stops."""
    return "".join(ch for ch in _NIQQUD.sub("", t) if ch.isalnum())


def word_at(reading: list[str], ctx: list[str], k: int) -> int | None:
    """Which word of READING (a reader's words for a stretch of a line)
    stands where word K of CTX (the same stretch as OCR read it) stands;
    None when the two cannot be laid side by side there: the reader split or
    joined words, or the words beside it differ too."""
    a, b = [_letters(t) for t in ctx], [_letters(t) for t in reading]
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if not i1 <= k < i2:
            continue
        if op == "equal":
            return j1 + k - i1
        if op == "replace" and i2 - i1 == j2 - j1 <= 2 and len(a) > 1:
            left = (i1 == 0 and j1 == 0) or (i1 > 0 and j1 > 0)        # held by the same word on each side,
            right = (i2 == len(a) and j2 == len(b)) or (i2 < len(a) and j2 < len(b))   # or by the line's end
            got = reading[j1 + k - i1]
            x, y = a[k], _letters(got)
            if left and right and x and y and SequenceMatcher(None, x, y, autojunk=False).ratio() >= 0.5:
                return j1 + k - i1
        return None
    return None


def split_at(reading: list[str], ctx: list[str], k: int) -> str | None:
    """The two words of READING that stand, with the same letters, where
    OCR read the one word K of CTX (it ran two words together)."""
    a, b = [_letters(t) for t in ctx], [_letters(t) for t in reading]
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "replace" and i1 <= k < i2:
            for j in range(j1, j2 - 1):
                if a[k] and a[k] == b[j] + b[j + 1]:
                    return f"{reading[j]} {reading[j + 1]}"
    return None


def word_in(reading: list[str], ctx: list[str], k: int) -> str | None:
    i = word_at(reading, ctx, k)
    return None if i is None else reading[i]


def _window(ln: dict, ws: list[dict], wi: int, n: int = 2) -> tuple[int, int]:
    """Words a..b (inclusive) of the line: word WI with up to N whole words
    each side whose places are known."""
    a = b = wi
    while a > 0 and wi - a < n and ws[a - 1]["x0"] is not None:
        a -= 1
    while b < len(ws) - 1 and b - wi < n and ws[b + 1]["x0"] is not None:
        b += 1
    return a, b


def _known(text: str, lex: dict | None, seen: dict[str, int], book: bool = True) -> bool:
    """Does the word list know this word (book=True: or was it read three
    times in the book)? A word with a quote mark inside (an abbreviation) is
    not one the word list can vouch for."""
    c = _core(text)
    if len(c) < 2:
        return False
    if lex is not None and '"' not in c.translate(_QUOTE) and "'" not in c.translate(_QUOTE):
        from sefer_ocr import lexicon
        if lex.get(c, 0) >= lexicon.MIN_COUNT:
            return True
    return book and seen.get(c.lower(), 0) >= 3


def judge_word(ocr: str, readings: list[tuple[str, str, bool]], lex: dict | None,
               seen: dict[str, int]) -> tuple[str, str] | None:
    """One unclear word: the text to put there, as (text, reader), or None
    to ask the person. readings: (reader, its word, is it sure).

    * A reader that is not an AI model and not our own OCR again read the
      same letters as OCR, and the word list knows the word, or that reader
      is sure, or one more reader read the same: OCR's word stands as read,
      with its points. Where a sure reader differs from OCR only in a quote
      mark (', " or a hyphen for one), the reader's marks are taken.
    * Such a reader read another word that the word list knows where it does
      not know OCR's, and that reader is sure or one more reader read the
      same: its word is put there.
    * An AI model's word counts as the one more reader only where a reader
      that is not an AI model read the same letters: it never brings a word
      of its own. Our own OCR close up counts as the one more reader, never
      as the first (it errs where the page's OCR erred).
    Everything else is left for the person, the readings as suggestions."""
    mine = _letters(ocr)
    if not mine:
        return None
    by: dict[str, list[tuple[str, str, bool]]] = {}
    for who, t, sure in readings:
        if t and _letters(t) and " " not in t:
            by.setdefault(_letters(t), []).append((who, t, sure))
    for letters, rs in sorted(by.items(), key=lambda kv: kv[0] != mine):
        first = next((r for r in rs if r[0] not in ("ai", "engine")), None)
        if first is None:
            continue
        who, t, sure = first
        more = len({r[0] for r in rs}) >= 2
        if letters == mine:
            if _known(ocr, lex, seen) or sure or more:
                t = t.translate(_QUOTE)
                if sure and not _NIQQUD.search((ocr + t).replace("־", "")) and _MARKS.sub("", t) == _MARKS.sub("", ocr.translate(_QUOTE)):
                    return t, who
                return ocr, who
            continue
        if abs(len(letters) - len(mine)) > 2 or SequenceMatcher(None, letters, mine, autojunk=False).ratio() < 0.5:
            continue                             # not this word: something beside it, or a word run together
        if (sure or more) and _known(t, lex, seen) and not _known(ocr, lex, seen, book=False):
            t = t.translate(_QUOTE)
            return (t if _NIQQUD.search(ocr) else _NIQQUD.sub("", t)), who
    return None


class _WordReaders:
    """The readers of single words for one book; each reads a stretch of
    the line round the word and gives back its word for the place."""

    def __init__(self, book, hebrew: bool, ai: str, ai_kw: dict):
        self.book, self.hebrew, self.ai, self.ai_kw = book, hebrew, ai, ai_kw
        self.heocr = None
        self.lines: dict[tuple, list[dict]] = {}
        self.page: tuple | None = None            # (key, layout, image)
        self.tmp = tempfile.TemporaryDirectory()

    def close(self) -> None:
        if self.page:
            self.page[2].close()
        self.tmp.cleanup()

    def at(self, e: dict):
        """(line, its words, the page's picture) of an unclear word."""
        from PIL import Image
        from sefer_ocr import layout as L
        key = e["where"]["key"]
        if not self.page or self.page[0] != key:
            if self.page:
                self.page[2].close()
            lay = json.loads((self.book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))
            self.page = (key, lay, Image.open(self.book.work / "pages" / lay.get("image", "")))
        sg = next(x for x in self.page[1]["segments"] if x.get("id") == e["seg"])
        ln = sg["lines"][e["line"]]
        return ln, L.line_words(ln) or [], self.page[2]

    def crop(self, e: dict) -> tuple[Path, list[str], int]:
        """The word with two whole words each side, cut from the page: the
        file, what OCR read there, and the word's place among them."""
        ln, ws, im = self.at(e)
        a, b = _window(ln, ws, e["word"])
        x0, y0, x1, y1 = ln["bbox"]
        h = max(8, y1 - y0)
        xs = [ws[i][k] for i in range(a, b + 1) for k in ("x0", "x1")]
        box = (max(0, min(xs) - h // 4), max(0, y0 - h // 3), min(im.width, max(xs) + h // 4),
               min(im.height, y1 + h // 3))
        f = Path(self.tmp.name) / "word.png"
        im.crop(box).convert("L").save(f)
        return f, [ws[i]["text"] for i in range(a, b + 1)], e["word"] - a

    def read(self, who: str, e: dict) -> list[tuple[str, str, bool]]:
        if who == "heocr":
            if not self.hebrew:
                return []
            from sefer_ocr import second
            if self.heocr is None:
                if not second.available():
                    raise RuntimeError("onnxruntime is not installed")
                self.heocr = second.Reader()
            ln, ws, im = self.at(e)
            k = (e["where"]["key"], e["seg"], e["line"])
            if k not in self.lines:
                self.lines[k] = self.heocr.read_line(im, ln["bbox"])
            got = self.lines[k]
            mine, theirs = [w["text"] for w in ws], [w["s"] for w in got]
            i = word_at(theirs, mine, e["word"])
            if i is None:
                two = split_at(theirs, mine, e["word"])
                return [(who, two, False)] if two else []     # two words: only ever a suggestion
            return [(who, got[i]["s"], got[i]["p"] >= WORD_SURE)]
        f, ctx, k = self.crop(e)
        if who == "dicta":
            texts = [read_dicta(f, self.hebrew)]
        elif who == "google":
            texts = [read_google(f, self.hebrew)]
        elif who == "engine":
            texts = read_engine(f, self.hebrew)
        else:
            texts = [read_ai(f, self.hebrew, self.ai, **self.ai_kw)]
        out = []
        for t in texts:
            w = word_in(t.split(), ctx, k) if t else None
            if w:
                out.append((who, w, False))
        return out


def resolve_words(book, chain: list[str] | None = None, ai: str = "", **ai_kw) -> dict:
    """Try the readers on every single unclear word of the book before the
    person is asked. The readers on this computer come first (the second
    reader, our OCR close up); the web readers of CHAIN and the AI model see
    only what those left, and at most the WEB_WORDS least sure words. Of a
    word only its stretch of the line is sent (the word with two words each
    side). Returns {"settled": n, "changed": n, "left": n, "by": {reader: n}}."""
    from sefer_ocr import lexicon
    from sefer_ocr.retakes import book_words
    from . import jobs
    chain = list(chain) if chain is not None else list(WORD_READERS)
    order = [r for r in WORD_READERS if r in chain and (r != "ai" or ai)]
    words = jobs.unclear_words(book, limit=None)
    if not words:
        return {"settled": 0, "changed": 0, "left": 0, "by": {}}
    hebrew = jobs.is_hebrew_letters(book)
    lex = lexicon.load() if hebrew else None
    seen = book_words(book.work)
    sugg = load_suggestions(book.work)
    by_conf = sorted(words, key=lambda e: e["conf"] if e["conf"] is not None else 100)
    web_ok = {jobs.item_id(e) for e in by_conf[:WEB_WORDS]}
    rd = _WordReaders(book, hebrew, ai, ai_kw)
    failed: set[str] = set()
    picks: list[tuple[dict, str, str]] = []
    try:
        for e in words:
            readings: list[tuple[str, str, bool]] = []
            pick = None
            for who in order:
                if who in failed or (who in ("dicta", "google", "ai") and jobs.item_id(e) not in web_ok):
                    continue
                try:
                    readings += rd.read(who, e)
                except (KeyError, IndexError, StopIteration, ValueError):
                    break                        # the page was read again since: the word is not there
                except Exception as err:  # noqa: BLE001 - offline, refused, no key, not installed
                    failed.add(who)
                    print(f"{NAMES[who]} could not be used ({type(err).__name__}); going on without it", flush=True)
                    continue
                pick = judge_word(e["ocr"], readings, lex, seen)
                if pick:
                    break
            sid = jobs.item_id(e)
            if pick:
                picks.append((e, pick[0], pick[1]))
                sugg.pop(sid, None)
                continue
            opts, had = [], {e["ocr"]}
            for who, t, sure in sorted(readings, key=lambda r: (r[0] in ("ai", "engine"), not r[2])):
                t = t.translate(_QUOTE)
                if t not in had:
                    had.add(t)
                    opts.append({"text": t, "by": NAMES[who], "ocr": e["ocr"]})
            if opts:
                sugg[sid] = opts[:3]
            else:
                sugg.pop(sid, None)
    finally:
        rd.close()
    # settled last and from the end of each line backwards, so the places of the words still to do hold
    by, changed, settled = {}, 0, 0
    for e, text, who in sorted(picks, key=lambda p: (p[0]["where"]["key"], p[0]["seg"], p[0]["line"], -p[0]["word"])):
        if not jobs.fix_word(book, e, text, f"auto: {NAMES[who]}", recheck=False):
            continue
        settled += 1
        changed += text != e["ocr"]
        by[who] = by.get(who, 0) + 1
        if text != e["ocr"]:
            print(f"image {e['where']['image']}: {NAMES[who]} read “{e['ocr']}” as “{text}”", flush=True)
    p = suggestions_path(book.work)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(sugg, ensure_ascii=False, indent=1), encoding="utf-8")
    left = jobs.word_count(book)
    print(f"unclear words: {settled} settled without asking you ({changed} changed), {left} left", flush=True)
    return {"settled": settled, "changed": changed, "left": left, "by": by}


def word_suggestions(book, entry: dict) -> list[dict]:
    """What other readers read for an unclear word they could not settle."""
    from . import jobs
    return [s for s in load_suggestions(book.work).get(jobs.item_id(entry), [])
            if isinstance(s, dict) and s.get("ocr") == entry.get("ocr")]
