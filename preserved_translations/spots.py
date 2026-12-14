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
NAMES = {"dicta": "Dicta OCR", "google": "Google Vision", "engine": "our OCR, close up", "ai": "AI model"}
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
