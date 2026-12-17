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
READERS = ("heocr", "dicta", "google", "engine", "ai")   # "heocr" runs on this computer and is tried first
NAMES = {"dicta": "Dicta OCR", "google": "Google Vision", "engine": "our OCR, close up", "ai": "AI model",
         "heocr": "second reader"}
WORD_READERS = ("heocr", "engine", "dicta", "google", "ai")   # single words: this computer's readers first
WORD_SURE = 0.90      # the second reader's least sure letter of a word it is "sure" of (0-1)
WEB_WORDS = 200       # at most this many words (the least sure) go to web readers and the AI model
LOOSE = ("changed-sure", "same-unsure")   # rules of judge_word not in use until a book's record turns them on (gold.py)
QUOTE_SURE = 0.90     # quote marks all through the book: the second reader's least sure letter of the word
FORM_MIN = 3          # a word "this book writes with a quote mark": read so at least this many times,
FORM_RATIO = 4        # and at least this many times as often as without one
GERESH_MAX = 4        # a word with a geresh at its end is an abbreviation only up to this many letters
HEAD_PAGES = 3        # running heads: a word counts as one of the book's head words from this many pages on,
HEAD_SHARE = 0.01     # and from this share of the pages that have a head (a misreading comes back too in a long book)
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


def read_heocr(book, entry: dict, reader=None) -> str:
    """The second line reader (HeOCR, on this computer; not Tesseract) on an
    unclear spot: each line of the box read from the page's picture, the
    lines joined. "" when the box has no lines or it read nothing."""
    from PIL import Image
    from sefer_ocr import second
    lay = json.loads((book.work / "layout" / f"{entry['where']['key']}.json").read_text(encoding="utf-8"))
    sg = next((x for x in lay.get("segments", []) if x.get("id") == entry.get("seg")), None)
    lines = [ln for ln in (sg or {}).get("lines", []) if ln.get("bbox")]
    if not lines:
        return ""
    reader = reader or second.Reader()
    out = []
    with Image.open(book.work / "pages" / lay.get("image", "")) as im:
        for ln in lines:
            t = " ".join(w["s"] for w in reader.read_line(im, ln["bbox"]))
            if t:
                out.append(t)
    return " ".join(out).translate(_QUOTE)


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
    counts only when a reader that is not an AI model (the second reader on
    this computer, Dicta, Google, our OCR close up) read the same line (0.9
    alike), and each of its words was read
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


def judge(ocr: str, readings: list[tuple[str, str]], lex: dict | None, seen: dict[str, int],
          trust=()) -> tuple[str, str] | None:
    """The reading to use, as (text, reader), or None to ask the person.
    Used: a reading of the same line (close to what OCR read) with clearly
    more real words than OCR's; or a reading two readers agree on that is
    mostly real words; or, when two readers read just what OCR read, OCR's
    own text (it was right, only unsure). An AI model's reading is used only
    when the other readers bear out each word of it (ai_borne_out), and it
    counts as the second reader for another reader's text only when it read
    just the same words. trust: readers whose record in this book (gold.py:
    the person's own answers) lets their reading of the same line stand
    alone, when it has no fewer real words than OCR's."""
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
        if who in trust and who not in ("ai", "engine") and k >= ko and _sim(t, ocr) >= 0.5:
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


def resolve(book, chain: list[str] | None = None, ai: str = "", progress=None, guess: bool = False,
            **ai_kw) -> dict:
    """The unclear spots (resolve_spots), then the single unclear words
    (resolve_words), through the readers of `chain`, then the quote marks
    of the pages not yet translated (quote_marks) and their running heads
    (running_heads). Returns what resolve_spots returns, with "words": what
    resolve_words returns, "quotes": what quote_marks returns, "heads":
    what running_heads returns and "twins": what heads.apply_answers returns (a book with such answers). progress(done, total, page) is
    called per page of the quote marks (the long part of a large book).
    guess: what no reader can settle gets the AI model's best guess, in
    [square brackets] (guesses.py; needs AI)."""
    r = resolve_spots(book, chain, ai, guess=guess, **ai_kw)
    r["words"] = resolve_words(book, chain, ai, guess=guess, **ai_kw)
    if chain is None or "heocr" in chain:
        r["quotes"] = quote_marks(book, progress=progress)
        r["heads"] = running_heads(book)
    from . import heads
    if heads.has_answers(book):                 # the person's answers on running heads, for pages read since
        r["twins"] = heads.apply_answers(book)
    return r


def resolve_spots(book, chain: list[str] | None = None, ai: str = "", guess: bool = False, **ai_kw) -> dict:
    """Try the readers in `chain` on every unclear spot of the book; settle
    the spots they agree on, keep suggestions for the rest. guess (with an
    AI model): a spot still not settled gets the model's best guess, its
    words that OCR did not read so in [square brackets] (guesses.py).
    Returns {"settled": n, "left": n, "by": {reader: n}}, with "guessed": n when guessing."""
    from sefer_ocr import lexicon
    from sefer_ocr.retakes import book_words
    from . import jobs
    from . import gold
    chain = [r for r in (chain or ["heocr", "dicta", "google", "engine", "ai"]) if r in READERS]
    chain.sort(key=lambda r: r != "heocr")      # what runs on this computer and is not our own OCR goes first
    if not ai:
        chain = [r for r in chain if r != "ai"]
    rep = jobs.rescan_report(book)
    spots = [e for e in rep.get("rescan", []) if e["action"] == "unclear" and e.get("crop")]
    if not spots:
        return {"settled": 0, "left": 0, "by": {}}
    from . import guesses
    guess = bool(guess and ai)
    guessed = 0
    src, _ = jobs.languages(book)
    hebrew = src == "Hebrew"
    lex = lexicon.load() if hebrew else None
    seen = book_words(book.work)
    if not hebrew:
        chain = [r for r in chain if r != "heocr"]
    sugg = load_suggestions(book.work)
    pol = gold.book_policy(book)
    trust = set(pol["trust"])
    ask = "spots" in pol["off"]                # settled spots the person checked were wrong here: only suggest
    store = gold.load_readings(book.work)
    heocr = None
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
                if who == "heocr":
                    if heocr is None:
                        from sefer_ocr import second
                        if not second.available():
                            raise RuntimeError("onnxruntime is not installed")
                        heocr = second.Reader()
                    got = [read_heocr(book, e, heocr)]
                elif who == "dicta":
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
            pick = None if ask else judge(e.get("ocr", ""), readings, lex, seen, trust)
            if pick:
                break
        where = e["where"]
        rid = f"spot:{where['key']}:{e['seg']}"
        if pick:
            text, who = pick
            store.pop(rid, None)
            jobs.set_spot_text(book, where["key"], e["seg"], text, f"auto: {NAMES[who]}",
                               extra={"rule": "spots", "readings": [list(r) for r in readings]})
            settled += 1
            by[who] = by.get(who, 0) + 1
            sugg.pop(jobs.item_id(e) + ":" + e["seg"], None)
            print(f"image {where['image']}: {NAMES[who]} read the unclear spot: {text[:70]}", flush=True)
        elif guess and (text := _guess_spot(e, crop, hebrew, readings, failed, ai, ai_kw)):
            store.pop(rid, None)
            jobs.set_spot_text(book, where["key"], e["seg"], text, guesses.HOW,
                               extra={"rule": "guess", "readings": [list(r) for r in readings]})
            guesses.note(book.work, where["key"], text)
            guessed += 1
            sugg.pop(jobs.item_id(e) + ":" + e["seg"], None)
            print(f"image {where['image']}: AI model's guess at the unclear spot: {text[:70]}", flush=True)
        else:
            seen_t, opts = set(), []
            for who, t in sorted(readings, key=lambda r: -known_share(r[1], lex, seen)):
                if t not in seen_t and t != e.get("ocr"):
                    seen_t.add(t)
                    opts.append({"text": t, "by": NAMES[who]})
            if opts:
                sugg[jobs.item_id(e) + ":" + e["seg"]] = opts[:4]
            if readings:
                store[rid] = {"r": [list(r) for r in readings]}
    gold.save_readings(book.work, store)
    p = suggestions_path(book.work)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(sugg, ensure_ascii=False, indent=1), encoding="utf-8")
    rep = jobs.check_pages(book, quiet=True)
    left = sum(1 for e in rep["rescan"] if e["action"] == "unclear")
    print(f"unclear spots: {settled} settled without asking you"
          + (f", {guessed} guessed by the AI model (in [brackets])" if guessed else "") + f", {left} left", flush=True)
    return {"settled": settled, "left": left, "by": by, **({"guessed": guessed} if guess else {})}


def _guess_spot(e: dict, crop: Path, hebrew: bool, readings: list, failed: set, ai: str, ai_kw: dict) -> str:
    """The AI model's guess at a spot no reader settled, bracketed (guesses.bracket);
    '' when it has none or its guess is just what OCR read."""
    from . import guesses
    t = next((t for who, t in readings if who == "ai" and t), "")
    if not t and "ai" not in failed:
        try:
            t = guesses.read_guess(crop, hebrew, ai, e.get("ocr", ""), **ai_kw)
        except Exception as err:  # noqa: BLE001 - offline, refused, no key: the spot is left for the person
            failed.add("ai")
            print(f"{NAMES['ai']} could not guess ({type(err).__name__}); going on without it", flush=True)
            return ""
    text = guesses.bracket(t, e.get("ocr", "")) if t else ""
    return text if "[" in text else ""


def suggestions_for(book, entry: dict) -> list[dict]:
    from . import jobs
    return load_suggestions(book.work).get(jobs.item_id(entry) + ":" + entry.get("seg", ""), [])


# --- single unclear words ------------------------------------------------------------
_QUOTE = str.maketrans({"״": '"', "“": '"', "”": '"', "„": '"', "׳": "'", "’": "'", "‘": "'"})
_MARKS = re.compile("[\"'־-]")
_QMARKS = re.compile("[\"']")
_HEB = re.compile("[א-ת]")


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
               seen: dict[str, int], policy: dict | None = None) -> tuple[str, str] | None:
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
    Everything else is left for the person, the readings as suggestions.

    policy (gold.policy: this book's record of the person's own answers):
    "off" names rules that settled words wrongly here, and are not used;
    "on" names the rules of LOOSE that proved right here: "changed-sure" (a
    sure reader's other word though the word list does not know it, where
    it does not know OCR's either) and "same-unsure" (the same letters by
    one reader that is not sure)."""
    got = judge_word_rule(ocr, readings, lex, seen, policy)
    return got[:2] if got else None


def judge_word_rule(ocr: str, readings: list[tuple[str, str, bool]], lex: dict | None, seen: dict[str, int],
                    policy: dict | None = None) -> tuple[str, str, str] | None:
    """judge_word, with the rule that settled the word as the third item:
    "same-known", "same-two", "same-sure", "marks", "changed", or one of
    LOOSE."""
    on, off = set((policy or {}).get("on") or ()), set((policy or {}).get("off") or ())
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
            rules = [r for ok, r in ((_known(ocr, lex, seen), "same-known"), (more, "same-two"), (sure, "same-sure"),
                                     ("same-unsure" in on, "same-unsure")) if ok and r not in off]
            if rules:
                t = t.translate(_QUOTE)
                if sure and "marks" not in off and t != ocr.translate(_QUOTE) and marks_kept(ocr, t) \
                        and not _NIQQUD.search((ocr + t).replace("־", "")) \
                        and _MARKS.sub("", t) == _MARKS.sub("", ocr.translate(_QUOTE)):
                    return t, who, "marks"
                return ocr, who, rules[0]
            continue
        if abs(len(letters) - len(mine)) > 2 or SequenceMatcher(None, letters, mine, autojunk=False).ratio() < 0.5:
            continue                             # not this word: something beside it, or a word run together
        rule = None
        if (sure or more) and _known(t, lex, seen) and not _known(ocr, lex, seen, book=False):
            rule = "changed"
        elif sure and "changed-sure" in on and not _known(ocr, lex, seen, book=False):
            rule = "changed-sure"
        if rule and rule not in off:
            t = t.translate(_QUOTE)
            return (t if _NIQQUD.search(ocr) else _NIQQUD.sub("", t)), who, rule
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
        return self._words_of(who, texts, ctx, k)

    def guess(self, e: dict) -> str:
        """The AI model's best guess at the word (guesses.read_guess), or ''."""
        from . import guesses
        f, ctx, k = self.crop(e)
        t = guesses.read_guess(f, self.hebrew, self.ai, " ".join(ctx), **self.ai_kw)
        return word_in(t.split(), ctx, k) or "" if t else ""

    @staticmethod
    def _words_of(who: str, texts: list[str], ctx: list[str], k: int) -> list[tuple[str, str, bool]]:
        out = []
        for t in texts:
            w = word_in(t.split(), ctx, k) if t else None
            if w:
                out.append((who, w, False))
        return out


def resolve_words(book, chain: list[str] | None = None, ai: str = "", guess: bool = False, **ai_kw) -> dict:
    """Try the readers on every single unclear word of the book before the
    person is asked. The readers on this computer come first (the second
    reader, our OCR close up); the web readers of CHAIN and the AI model see
    only what those left, and at most the WEB_WORDS least sure words. Of a
    word only its stretch of the line is sent (the word with two words each
    side). guess (with an AI model): a word still not settled gets the
    model's best guess, in [square brackets] (guesses.py). Returns
    {"settled": n, "changed": n, "left": n, "by": {reader: n}}, with "guessed": n when guessing."""
    from sefer_ocr import lexicon
    from sefer_ocr.retakes import book_words
    from . import jobs
    from . import gold
    chain = list(chain) if chain is not None else list(WORD_READERS)
    order = [r for r in WORD_READERS if r in chain and (r != "ai" or ai)]
    words = [e for e in jobs.unclear_words(book, limit=None) if not e.get("offer")]
    if not words:
        return {"settled": 0, "changed": 0, "left": 0, "by": {}}
    from . import guesses
    guess = bool(guess and ai and "ai" in chain)
    hebrew = jobs.is_hebrew_letters(book)
    lex = lexicon.load() if hebrew else None
    seen = book_words(book.work)
    sugg = load_suggestions(book.work)
    series = gold.series_scores(book, lex) if gold.series_name(book) else None
    pol = gold.policy(book.work, lex, seen, series=series) if gold.notes(book.work) or series else None
    store = {k: v for k, v in gold.load_readings(book.work).items() if not k.startswith("word:")}
    by_conf = sorted(words, key=lambda e: e["conf"] if e["conf"] is not None else 100)
    web_ok = {jobs.item_id(e) for e in by_conf[:WEB_WORDS]}
    rd = _WordReaders(book, hebrew, ai, ai_kw)
    failed: set[str] = set()
    picks: list[tuple[dict, str, str, dict]] = []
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
                pick = judge_word_rule(e["ocr"], readings, lex, seen, pol)
                if pick:
                    break
            sid = jobs.item_id(e)
            if pick:
                picks.append((e, pick[0], pick[1], {"rule": pick[2], "readings": [list(r) for r in readings]}))
                sugg.pop(sid, None)
                continue
            if guess and sid in web_ok:
                w = next((t for who, t, _ in readings if who == "ai" and t), "")
                if not w and "ai" not in failed:
                    try:
                        w = rd.guess(e)
                    except (KeyError, IndexError, StopIteration, ValueError):
                        w = ""
                    except Exception as err:  # noqa: BLE001 - offline, refused, no key
                        failed.add("ai")
                        print(f"{NAMES['ai']} could not guess ({type(err).__name__}); going on without it",
                              flush=True)
                        w = ""
                text = guesses.bracket(w.translate(_QUOTE), e["ocr"]) if w else ""
                if "[" in text:
                    picks.append((e, text, "guess", {"rule": "guess", "readings": [list(r) for r in readings]}))
                    sugg.pop(sid, None)
                    continue
            if readings:
                store[sid] = {"ocr": e["ocr"], "r": [list(r) for r in readings]}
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
    by, changed, settled, guessed = {}, 0, 0, 0
    gold.save_readings(book.work, store)
    for e, text, who, extra in sorted(picks, key=lambda p: (p[0]["where"]["key"], p[0]["seg"], p[0]["line"],
                                                            -p[0]["word"])):
        if who == "guess":
            if jobs.fix_word(book, e, text, guesses.HOW, recheck=False, extra=extra):
                guesses.note(book.work, e["where"]["key"], text)
                guessed += 1
                print(f"image {e['where']['image']}: AI model's guess for “{e['ocr']}”: “{text}”", flush=True)
            continue
        if not jobs.fix_word(book, e, text, f"auto: {NAMES[who]}", recheck=False, extra=extra):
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
    print(f"unclear words: {settled} settled without asking you ({changed} changed)"
          + (f", {guessed} guessed by the AI model (in [brackets])" if guessed else "") + f", {left} left", flush=True)
    return {"settled": settled, "changed": changed, "left": left, "by": by,
            **({"guessed": guessed} if guess else {})}


def word_suggestions(book, entry: dict) -> list[dict]:
    """What other readers read for an unclear word they could not settle."""
    from . import jobs
    if entry.get("offer"):          # a word this book writes with a quote mark, standing without one
        return [{"text": entry["offer"], "by": "this book's spelling", "ocr": entry.get("ocr")}]
    return [s for s in load_suggestions(book.work).get(jobs.item_id(entry), [])
            if isinstance(s, dict) and s.get("ocr") == entry.get("ocr")]


# --- quote marks all through the book ------------------------------------------------


def marks_kept(ocr: str, reading: str) -> bool:
    """May the reader's quote marks stand in place of OCR's? It may add a
    mark, read ' for " (or the other way), or read one mark where OCR has
    two in a row; it may not take a mark away: on the 7 real Pninei pages
    every one of 20 marks added or changed was as printed, and every one of
    4 taken away was printed after all (a faint mark the reader lost)."""
    one = re.sub("[\"']{2,}", lambda m: m.group(0)[-1], ocr.translate(_QUOTE))
    return len(_QMARKS.findall(reading.translate(_QUOTE))) >= len(_QMARKS.findall(one))


def quotes_path(work: Path) -> Path:
    return Path(work) / "rescan" / "quotes.json"


def quote_candidates(ws: list[dict], got: list[dict], sure: float = QUOTE_SURE) -> list[tuple[int, str]]:
    """(word of the line, its text with the second reader's quote marks) for
    the words of one line where the second reader read the same letters,
    is sure of them, and differs from OCR only in a quote mark (' or "): a
    mark OCR missed, put in, or read as the other. Words with vowel points
    are left alone (the reader's points are a matter of their own)."""
    a, b = [_letters(w["text"]) for w in ws], [_letters(w["s"]) for w in got]
    out = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            continue
        for i, j in zip(range(i1, i2), range(j1, j2)):
            o, t = ws[i]["text"].translate(_QUOTE), got[j]["s"].translate(_QUOTE)
            if t == o or got[j]["p"] < sure or not a[i] or ws[i].get("x0") is None:
                continue
            if _NIQQUD.search(o + t) or not _HEB.search(o) or _QMARKS.sub("", t) != _QMARKS.sub("", o) \
                    or not marks_kept(o, t):
                continue
            out.append((i, t))
    return out


# --- words this book writes with a quote mark ----------------------------------------
_EDGE = "()[],.;:!?-–—*"
_HEBW = re.compile("^[א-ת]+$")
ALWAYS = {"וכו": "וכו'", "וגו": "וגו'"}     # never words without their mark


def mark_shape(tok: str) -> tuple[str, str | None, str, str] | None:
    """A token as (letters, its form with a quote mark or None, what stands
    before, what stands after): "(רש"י," -> ("רשי", 'רש"י', "(", ","),
    "וכו." -> ("וכו", None, "", "."). None for anything else: vowel points,
    a mark in another place (an opening or closing quote), other signs."""
    t = tok.translate(_QUOTE)
    if _NIQQUD.search(t):
        return None
    c = t.strip(_EDGE)
    if not c:
        return None
    i = t.index(c)
    pre, post = t[:i], t[i + len(c):]
    if _HEBW.match(c):
        return c, None, pre, post
    if c.endswith("'") and _HEBW.match(c[:-1]) and len(c) - 1 <= GERESH_MAX:
        return c[:-1], c, pre, post
    if len(c) >= 3 and c[-2] == '"' and _HEBW.match(c[:-2] + c[-1]):
        return c[:-2] + c[-1], c, pre, post
    return None


def marked_forms(work: Path, least: int = FORM_MIN, ratio: int = FORM_RATIO) -> dict[str, str]:
    """{letters: the word with its quote mark} for the words this book
    writes with a geresh at the end (עמ', וכו') or gershayim before the last
    letter (רש"י): read so at least LEAST times and RATIO times as often as
    without a mark. This is the book's own word list of abbreviations (the
    Hebrew word list holds no quote marks). A ' at a word's end that
    closes a quoted phrase ('ששון ושמחה') is no geresh: where a ' opened
    the phrase earlier in the box it is not counted, and a word that
    mostly stands so is left out."""
    marked: dict[str, dict[str, int]] = {}
    bare: dict[str, int] = {}
    closing: dict[str, int] = {}
    d = Path(work) / "layout"
    for lp in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            lay = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for sg in lay.get("segments", []) if isinstance(lay, dict) else []:
            if sg.get("kind") == "keep":
                continue
            opened = False                  # a ' opened a quoted phrase (it may close on the box's next line)
            for ln in sg.get("lines", []):
                for tok in (ln.get("text") or "").split():
                    t = tok.translate(_QUOTE)
                    sh = mark_shape(tok)
                    if sh and sh[1] and opened and sh[1].endswith("'"):
                        closing[sh[0]] = closing.get(sh[0], 0) + 1
                    elif sh and sh[1]:
                        marked.setdefault(sh[0], {})
                        marked[sh[0]][sh[1]] = marked[sh[0]].get(sh[1], 0) + 1
                    elif sh:
                        bare[sh[0]] = bare.get(sh[0], 0) + 1
                    if t.lstrip(_EDGE).startswith("'"):
                        opened = True
                    elif t.rstrip(_EDGE).endswith("'"):
                        opened = False
    out = dict(ALWAYS)
    for letters, forms in marked.items():
        form, n = max(forms.items(), key=lambda kv: kv[1])
        if n >= least and n >= ratio * bare.get(letters, 0) and n >= ratio * closing.get(letters, 0):
            out[letters] = form
    return out


def list_candidates(ws: list[dict], got: list[dict], forms: dict[str, str]) -> tuple[list, list]:
    """The words of one line that stand without a quote mark though the
    book writes them with one (marked_forms): ([(word, new text)] where the
    second reader read that very mark, however unsure: fixed; [(word, new
    text)] for the rest: offered to the person as cheap unclear words).
    A one-letter word (ר') is only ever fixed, never offered: a single
    letter standing alone is too often something else."""
    cand = {}
    for i, w in enumerate(ws):
        sh = mark_shape(w["text"])
        if sh and not sh[1] and sh[0] in forms and w.get("x0") is not None:
            cand[i] = sh[2] + forms[sh[0]] + sh[3]
    if not cand:
        return [], []
    a, b = [_letters(w["text"]) for w in ws], [_letters(w["s"]) for w in got]
    read = {}
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            read.update({i: got[j]["s"].translate(_QUOTE) for i, j in zip(range(i1, i2), range(j1, j2))})
    fixes, offers = [], []
    for i, new in cand.items():
        sh, t = mark_shape(ws[i]["text"]), mark_shape(read.get(i, ""))
        if t and t[1] == forms[sh[0]]:
            fixes.append((i, new))
        elif len(sh[0]) >= 2:
            offers.append((i, new))
    return fixes, offers


def offers_path(work: Path) -> Path:
    return Path(work) / "rescan" / "quote_offers.json"


def heads_path(work: Path) -> Path:
    return Path(work) / "rescan" / "heads.json"


def _load(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


PLAIN_MIN = 2       # "right as read" for an offered word in this many places (and a mark in none): not offered again


def _edges(token: str) -> str:
    from . import jobs
    return jobs.word_edges(token or "")[1]


def quote_said(book) -> dict[str, list[int]]:
    """{a word offered with a quote mark: [places the person said it is
    right as read, places they gave it the mark]} (book.json "quote_said")."""
    got = book.info.get("quote_said")
    out = {}
    for w, v in (got.items() if isinstance(got, dict) else ()):
        try:
            out[str(w)] = [int(v[0]), int(v[1])]
        except (TypeError, ValueError, IndexError):
            continue
    return out


def plain_words(book) -> set[str]:
    """The words this book is no longer offered a quote mark for: the
    person said "right as read" in PLAIN_MIN places or more and never gave
    the word its mark (מאז, "since", beside the book's מא"ז)."""
    return {w for w, (right, marked) in quote_said(book).items() if right >= PLAIN_MIN and not marked}


def note_offer(book, entry: dict, right: bool) -> bool:
    """The person answered a word offered with a quote mark: it is RIGHT
    as read, or they gave it the mark. True when this answer stops the
    offers of that word for the whole book (plain_words)."""
    w = _edges(entry.get("ocr", ""))
    if not w:
        return False
    said = quote_said(book)
    was = w in plain_words(book)
    n = said.get(w, [0, 0])
    said[w] = [n[0] + bool(right), n[1] + (not right)]
    book.save_info(quote_said=said)
    return not was and w in plain_words(book)


def offer_again(book, words=None) -> list[str]:
    """Offer the quote mark again for WORDS (None: every word of
    plain_words): what the person said for them is forgotten. Returns the
    words offered again."""
    said = quote_said(book)
    back = sorted(w for w in plain_words(book) if words is None or w in words)
    if back:
        book.save_info(quote_said={w: v for w, v in said.items() if w not in back})
    return back


def stopped_text(words) -> str:
    """The sentence the window adds when an answer stopped the offers of WORDS."""
    words = sorted(words)
    if not words:
        return ""
    return (" " + ", ".join(f"“{w}”" for w in words) + f" {'is' if len(words) == 1 else 'are'} not offered with a "
            "quote mark again in this book (Book → Readers' record brings the offers back).")


def quote_offers(book) -> list[dict]:
    """The words offered by the quote-mark pass (list_candidates), as rows
    like the unclear words' with "offer": the word with its mark. Only for
    pages whose photo is the one the pass read, and not for a word the
    person said is right as it stands (plain_words)."""
    from . import jobs
    out = []
    plain = plain_words(book)
    for key, page in sorted(_load(offers_path(book.work)).items()):
        if not isinstance(page, dict) or page.get("stamp") != jobs._page_stamp(book, key):
            continue
        out += [r for r in page.get("rows") or [] if isinstance(r, dict) and r.get("offer")
                and not (plain and _edges(r.get("ocr", "")) in plain)]
    return out


def drop_offer(book, entry: dict) -> None:
    """A word the person (or a reader) settled is no longer offered."""
    p = offers_path(book.work)
    data = _load(p)
    key = entry["where"]["key"]
    page = data.get(key)
    if not isinstance(page, dict):
        return
    me = (entry["seg"], entry["line"], entry["word"])
    rows = [r for r in page.get("rows") or [] if (r.get("seg"), r.get("line"), r.get("word")) != me]
    if len(rows) != len(page.get("rows") or []):
        page["rows"] = rows
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def quote_marks(book, sure: float = QUOTE_SURE, write: bool = True, progress=None) -> dict:
    """Quote marks book-wide. OCR often drops or mistakes the ' of an
    abbreviation or the marks round a quoted word, on words it is otherwise
    sure of, so nothing lists them. The second line reader (HeOCR, on this
    computer) reads every line of the pages not yet translated:

    * where it read the same letters, is sure, and differs only in a quote
      mark, its marks are taken (rule "quotes");
    * a word that stands without a mark though this book writes it with one
      (marked_forms: עמ', רש"י) gets the mark where the second reader read
      that mark at all, sure or not (rule "quotes-list"); where it did not,
      the word is offered to the person with the other unclear words, the
      book's spelling as the suggestion (work/rescan/quote_offers.json).

    What is taken is noted in history.jsonl as "auto: second reader" with
    its rule, so it is put back after a re-read and can be checked with the
    other settled words. Unclear words still on the person's list, words
    already settled, running heads and page numbers are left alone; the
    running heads are read on the way for running_heads
    (work/rescan/heads.json), on translated pages too. A page is read once (work/rescan/quotes.json).
    A rule the book's record turned off is not used (gold.py).
    Returns {"changed": words, "listed": of them by the book's spelling,
    "offered": words offered, "pages": pages read, "lines": n} (and
    "found": the words, as rows like the unclear words' with "new", when
    write is False)."""
    from PIL import Image
    from sefer_ocr import layout as L
    from sefer_ocr import rescan, second
    from . import gold, jobs
    out = {"changed": 0, "listed": 0, "offered": 0, "pages": 0, "lines": 0}
    if not jobs.is_hebrew_letters(book) or not second.available() or not (book.work / "layout").is_dir():
        return out
    off = set(gold.book_policy(book)["off"]) if write else set()
    done = _load(quotes_path(book.work))
    heads = _load(heads_path(book.work))
    offers = _load(offers_path(book.work))
    listed = {(e["where"]["key"], e["seg"], e["line"], e["word"]) for e in jobs.unclear_words(book, limit=None)
              if not e.get("offer")}
    todo = []
    for lp in sorted((book.work / "layout").glob("*.json")):
        key = lp.stem
        stamp = jobs._page_stamp(book, key)
        # a page already translated: only its running heads are read (running_heads mends them in place)
        body = not (book.work / "translations" / f"{key}.json").exists() \
            and not (write and done.get(key) == stamp and stamp)
        head = not (isinstance(heads.get(key), dict) and heads[key].get("stamp") == stamp and stamp)
        if body or head:
            todo.append((lp, key, stamp, body))
    if not todo:
        return out
    forms = marked_forms(book.work) if "quotes-list" not in off else {}
    reader = second.Reader()
    found = []

    def save():
        if write:
            quotes_path(book.work).parent.mkdir(parents=True, exist_ok=True)
            quotes_path(book.work).write_text(json.dumps(done), encoding="utf-8")
            heads_path(book.work).write_text(json.dumps(heads, ensure_ascii=False), encoding="utf-8")
            offers_path(book.work).write_text(json.dumps(offers, ensure_ascii=False), encoding="utf-8")
    for n, (lp, key, stamp, body) in enumerate(todo):
        if progress:
            try:
                progress(n, len(todo), key)
            except BaseException:               # Stop was pressed: the pages done so far stay done
                save()
                raise
        try:
            lay = json.loads(lp.read_text(encoding="utf-8"))
            im = Image.open(book.work / "pages" / lay.get("image", ""))
        except (OSError, ValueError):
            continue
        picks, offered, read_heads = [], [], []
        with im:
            for sg in lay.get("segments", []):
                if not sg.get("id") or sg.get("fixed_by") or sg.get("kind") == "keep":
                    continue
                if sg.get("role") == "head":
                    lines = [ln for ln in sg.get("lines", []) if ln.get("bbox")]
                    if 1 <= len(lines) <= 2 and _HEB.search(sg.get("text") or ""):
                        t = " ".join(" ".join(w["s"] for w in reader.read_line(im, ln["bbox"])) for ln in lines)
                        read_heads.append([sg["id"], sg.get("text") or "", " ".join(t.translate(_QUOTE).split())])
                    continue
                if not body or sg.get("role") in ("foot", "pageno"):
                    continue
                for li, ln in enumerate(sg.get("lines", [])):
                    ws = L.line_words(ln)
                    if not ws or not ln.get("bbox") or not _HEB.search(ln.get("text") or ""):
                        continue
                    out["lines"] += 1
                    got = reader.read_line(im, ln["bbox"])
                    takes = [(wi, t, "quotes") for wi, t in (quote_candidates(ws, got, sure)
                                                              if "quotes" not in off else [])]
                    fixes, offs = list_candidates(ws, got, forms) if forms else ([], [])
                    takes += [(wi, t, "quotes-list") for wi, t in fixes if wi not in {x[0] for x in takes}]
                    for wi, t, rule in takes + [(wi, t, "") for wi, t in offs if wi not in {x[0] for x in takes}]:
                        if (key, sg["id"], li, wi) in listed or rescan._fixed_word(ln, ws[wi]):
                            continue
                        row = {"action": "word", "where": {"key": key, "image": lay.get("image", "")},
                               "seg": sg["id"], "line": li, "word": wi, "ocr": ws[wi]["text"],
                               "bbox": L.word_box(ln, ws[wi]), "line_bbox": list(ln["bbox"])}
                        if rule:
                            picks.append({**row, "new": t, "rule": rule})
                        else:
                            offered.append({**row, "offer": t})
        out["pages"] += 1
        # from the end of each line backwards, so the places of the words still to do hold
        for e in sorted(picks, key=lambda e: (e["seg"], e["line"], -e["word"])):
            if write:
                try:
                    rescan.set_word(book.work, key, e["seg"], e["line"], e["word"], e["new"], "auto: second reader")
                except KeyError:
                    continue
                jobs.note_word(book, e, e["new"], "auto: second reader", {"rule": e["rule"]})
            found.append(e)
            out["changed"] += 1
            out["listed"] += e["rule"] == "quotes-list"
        out["offered"] += len(offered)
        if not write:
            found += offered
        elif stamp:
            heads[key] = {"stamp": stamp, "r": read_heads}
            if body:
                done[key] = stamp
                offers[key] = {"stamp": stamp, "rows": offered}
                if not offered:
                    offers.pop(key, None)
    if progress:
        progress(len(todo), len(todo), "")
    if write:
        save()
        if out["changed"]:
            print(f"quote marks: {out['changed']} taken from the second reader on {out['pages']} pages"
                  + (f"; {out['offered']} more words to look at" if out["offered"] else ""), flush=True)
    else:
        out["found"] = found
    return out


# --- running heads ----------------------------------------------------------------------
def _head_words(text: str) -> list[str]:
    return [_letters(t) for t in str(text or "").translate(_QUOTE).split() if _letters(t)]


def _one_off(a: str, b: str) -> bool:
    """Do the two words differ in exactly one letter, at the same length
    (ח for ה, ר for ד)? A letter more or less is another word as often as
    a misreading (השמחה beside שמחה), so it does not count."""
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def _outvoted(w: str, vocab: list[str], pages) -> bool:
    """Is there a head word of the same length, one letter different, that more pages have?"""
    n = pages(w)
    return any(_one_off(w, c) and pages(c) > n for c in vocab)


def running_heads(book, write: bool = True) -> dict:
    """The second reader as another opinion on the running heads. A head
    is the same few words on many pages, so the pages vouch for each other:
    a word read in the heads of HEAD_PAGES pages or more (and of one page
    in a hundred), by either reader, is one of the book's head words. Where OCR's head and the second
    reader's differ (the second reader's readings are kept by quote_marks,
    work/rescan/heads.json), the second reader's is taken when all its
    words are head words, none of its new words is one letter off a head
    word that more pages have (שמהה beside שמחה), and

    * OCR's are not all head words (פניני שטחה for פניני שמחה), or
    * the two have the same number of words, and each word that differs is
      one OCR too read in a head somewhere, the second reader read on
      HEAD_PAGES pages, and the Hebrew word list knows better than OCR's
      word here (שער for שעד: a misreading OCR repeats page after page).

    Noted in history.jsonl as "auto: second reader", rule "heads": put back
    after a re-read, checked with the other settled spots, turned off by
    the book's record like any rule. A page already translated keeps its
    translation: only the head's box changes, and its translation is taken
    from the same head translated elsewhere in the book where there is one
    (heads.mend; no model is asked). Returns {"changed": heads, "heads":
    heads looked at, and "translated": of them on translated pages, if any} (and
    "found": [{"key", "seg", "ocr", "new"}] when write is False)."""
    from . import gold, jobs
    out = {"changed": 0, "heads": 0}
    store = _load(heads_path(book.work))
    if not store or not jobs.is_hebrew_letters(book):
        return out
    if write and "heads" in gold.book_policy(book)["off"]:
        return out
    ocr_pages: dict[str, set] = {}       # word -> pages where OCR read it in a head
    sec_pages: dict[str, set] = {}       # word -> pages where the second reader did
    rows = []
    for lp in sorted((book.work / "layout").glob("*.json")):
        key = lp.stem
        try:
            lay = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        page = store.get(key) if isinstance(store.get(key), dict) else {}
        fresh = page.get("stamp") == jobs._page_stamp(book, key)
        read = {r[0]: r for r in page.get("r") or [] if isinstance(r, list) and len(r) >= 3} if fresh else {}
        for sg in lay.get("segments", []) if isinstance(lay, dict) else []:
            if sg.get("role") != "head" or not sg.get("id"):
                continue
            text = sg.get("text") or ""
            for w in _head_words(text):
                ocr_pages.setdefault(w, set()).add(key)
            r = read.get(sg["id"])
            if r and r[1] == text and r[2]:
                for w in _head_words(r[2]):
                    sec_pages.setdefault(w, set()).add(key)
                if not sg.get("fixed_by"):
                    rows.append((key, sg["id"], text, r[2]))
    if not rows:
        return out
    try:
        from sefer_ocr import lexicon
        lex = lexicon.load() or {}
    except Exception:  # noqa: BLE001 - without the word list only heads with a word no page shares are mended
        lex = {}
    pages = lambda w: len(ocr_pages.get(w, set()) | sec_pages.get(w, set()))  # noqa: E731
    with_head = len(set().union(*ocr_pages.values())) if ocr_pages else 0
    least = max(HEAD_PAGES, -(-with_head * HEAD_SHARE // 1))
    good = lambda w: pages(w) >= least  # noqa: E731
    vocab = [w for w in set(ocr_pages) | set(sec_pages) if good(w)]
    found = []
    donors = None
    for key, seg, text, reading in rows:
        out["heads"] += 1
        o, t = _head_words(text), _head_words(reading)
        if not t or o == t or not all(good(w) for w in t) or abs(len(o) - len(t)) > 2 or _sim(text, reading) < 0.5:
            continue
        if any(_outvoted(w, vocab, pages) for w in set(t) - set(o)):
            continue                    # a look-alike of a head word more pages have: likelier a misreading
        if all(good(w) for w in o):
            if len(o) != len(t) or not all(
                    a == b or (b in ocr_pages and len(sec_pages.get(b, ())) >= HEAD_PAGES
                               and lex.get(b, 0) > lex.get(a, 0)) for a, b in zip(o, t)):
                continue
        found.append({"key": key, "seg": seg, "ocr": text, "new": reading})
        if write:
            from . import heads
            if donors is None:
                donors = heads.translated_heads(book.work)
            try:
                what = heads.mend(book, key, seg, reading, "auto: second reader", donors,
                                  extra={"rule": "heads", "readings": [["heocr", reading]]})
            except (KeyError, OSError, ValueError, StopIteration):
                found.pop()
                continue
            if what != "mended":
                out["translated"] = out.get("translated", 0) + 1
        out["changed"] += 1
    if write and out["changed"]:
        print(f"running heads: {out['changed']} of {out['heads']} mended from the second reader", flush=True)
    if not write:
        out["found"] = found
    return out
