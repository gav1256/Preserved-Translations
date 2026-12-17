"""What a book is written in: its language and the letters it is printed in.

Each book has one (book.json "script"; "auto" until the person picks one),
found from a few sample pages when it is first read, and shown in the app,
where the person can change it. It decides:

* the OCR models: the Hebrew print model (Rivok Labs' heb_rivok, or the
  Yiddish model), when Dicta's Rashi-script model reads the text (DictaRashi:
  commentaries only, or every line), and whether the Rashi reader is tuned to
  the book's typeface;
* the language the translator is told the book is in.

A book can have up to two other languages besides its own ("also": Yiddish
stories in a Hebrew sefer, Latin passages, a Hebrew page in an English
book), found from the sample pages and again from all the read pages, or
picked. Their OCR models are read too (sefer_ocr.mixed) and the translator
is told about them, so they are translated into the same language as the
rest. While the book's own language is on Auto, the others follow what was
found; once the person picks it by hand, only the languages they pick are read.

Hebrew-letter books are all read as right-to-left Hebrew script, with the
models above. Books in other alphabets (French, German, Spanish, Italian,
Latin, Russian, Ukrainian, Greek, Arabic) are read with that language's
tesseract model (sefer_ocr.alphabets: Google's free tessdata models,
downloaded once); an engine older than that reads them as before.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Script:
    id: str
    label: str
    language: str        # what the translator is told
    hebrew_model: str    # sefer_ocr --hebrew-model
    rashi: str           # sefer_ocr --rashi
    adapt: str = "auto"  # sefer_ocr --adapt (tune the Rashi reader to the typeface)
    ocr: str = ""        # other alphabets: sefer_ocr --source (the language's own model); "" = Hebrew letters

    @property
    def hebrew_letters(self) -> bool:
        return not self.ocr


def _other(sid: str, label: str, language: str, ocr: str = "") -> Script:
    """A book in another alphabet: no Hebrew models, the language's own reader."""
    return Script(sid, label, language, "rivok", "off", "off", ocr or language)


SCRIPTS: dict[str, Script] = {s.id: s for s in [
    Script("hebrew", "Hebrew (Torah / rabbinic, square letters)", "Hebrew", "rivok", "auto"),
    Script("rashi", "Rashi script (the whole book)", "Hebrew", "rivok", "all"),
    Script("aramaic", "Aramaic and Hebrew (Gemara, Zohar, Targum)", "Aramaic and Hebrew", "rivok", "auto"),
    Script("biblical", "Biblical Hebrew (with vowels and te'amim)", "Biblical Hebrew", "rivok", "auto", "off"),
    Script("modern", "Modern Hebrew", "Modern Hebrew", "rivok", "off", "off"),
    Script("yiddish", "Yiddish", "Yiddish", "yiddish", "off", "off"),
    # other alphabets (sefer_ocr.alphabets); measured on real scans: French,
    # German, Spanish, Italian, Latin, Ancient Greek, Arabic, Russian before 1918
    _other("french", "French", "French"),
    _other("german", "German", "German"),
    _other("spanish", "Spanish", "Spanish"),
    _other("italian", "Italian", "Italian"),
    _other("latin", "Latin", "Latin"),
    _other("russian", "Russian", "Russian"),
    _other("russian_old", "Russian, before 1918 (old spelling: ѣ, і, ъ)", "Russian", "Russian (pre-1918)"),
    _other("ukrainian", "Ukrainian", "Ukrainian"),
    _other("greek", "Greek (modern)", "Greek"),
    _other("ancient_greek", "Ancient Greek (with breathings and accents)", "Ancient Greek"),
    _other("arabic", "Arabic", "Arabic"),
    # an English book (picked by hand: an English book is otherwise left as it is)
    _other("english", "English", "English"),
]}
DEFAULT = "hebrew"


MAX_ALSO = 2   # a book in up to three languages: its own and two others


def also(info: dict) -> list[Script]:
    """The book's other languages (book.json "also": two slots, each "auto",
    "none" or a script id; "also_detected": what was found). An "auto" slot
    takes the next language found, but only while the book's own language
    is on Auto too: a person who picks the book's language by hand and no
    other gets that language alone."""
    prim = chosen(info)
    slots = list(info.get("also") or [])[:MAX_ALSO]
    slots += ["auto"] * (MAX_ALSO - len(slots))
    picked_by_hand = (info.get("script") or "auto") != "auto"
    found = [x for x in (info.get("also_detected") or []) if x in SCRIPTS]
    out: list[Script] = []

    def fits(sc: Script | None) -> bool:
        return sc is not None and (prim is None or sc.id != prim.id) and sc not in out

    for v in slots:
        if v in SCRIPTS and fits(SCRIPTS[v]):
            out.append(SCRIPTS[v])
    for v in slots:
        if v == "auto" and not picked_by_hand:
            nxt = next((SCRIPTS[x] for x in found if fits(SCRIPTS[x]) and x not in slots), None)
            if nxt:
                out.append(nxt)
    return out[:MAX_ALSO]


def also_languages(info: dict) -> list[str]:
    """The other languages as the translator is told them, without one the
    book's own already names ("Rashi script" in a Hebrew book)."""
    prim = chosen(info)
    own = (prim.language if prim else "").lower()
    out: list[str] = []
    for sc in also(info):
        if sc.language.lower() not in own and sc.language not in out:
            out.append(sc.language)
    return out


def engine_also(info: dict) -> list[str]:
    """The other languages as the OCR engine names them (sefer_ocr.mixed):
    "Yiddish" or "Hebrew" for Hebrew letters, the language for others."""
    out: list[str] = []
    for sc in also(info):
        name = ("Yiddish" if sc.id == "yiddish" else "Hebrew") if sc.hebrew_letters else sc.ocr
        if name not in out:
            out.append(name)
    return out


def chosen(info: dict) -> Script | None:
    """The book's script: the person's choice, else what was detected; None
    for a book in English, or not looked at yet. A book in another alphabet
    (French, Russian ...) has one whose hebrew_letters is False."""
    sid = info.get("script") or "auto"
    if sid == "auto":
        sid = info.get("script_detected") or ""
    return SCRIPTS.get(sid)


# ---------------------------------------------------------------- detection

_HEB = re.compile(r"[א-ת]")
_LAT = re.compile(r"[A-Za-z]")
_POINT = re.compile(r"[ְ-ׇּׁׂ]")   # vowel points
_TAAM = re.compile(r"[֑-֯]")                       # cantillation
_YID_LETTERS = re.compile(r"[װ-ײ]|אַ|אָ|פֿ")
_WORD = re.compile(r"[א-תװ-ײ]+(?:[\"'׳״][א-ת]+)?")

YIDDISH = set("""און איז דער דאס די פון זיך נישט ניט מיט האט אויף וואס ער זיי מען געווען
געזאגט זאגט זאל וועט קען אויך ווי ווען גאר אזוי דארף זייער אונז מיר איך דו""".split())
ARAMAIC = set("""ליה להו לן קא הכי נמי היכי מאי תנן תניא איתמר אמאי הכא התם איכא ליכא בעי בעית
אית לית דילמא מיהו אלמא תא שמע דהא אמר מתקיף אמרי לימא תיובתא מנא הני מילי קתני אימא אימת
סיפא רישא מתניתין קמיה דידיה בהדי עלמא קודשא בריך איהו אינון הוה הוו מהו טעמא אמינא""".split())
MODERN = set("""מאוד יותר כדי אני אנחנו אתם כך גם אבל זאת היום שלנו שלו שלה כבר עכשיו רק
באמצעות למשל לגבי בנוסף ביותר""".split())
RABBINIC = set("""וכו עיין עיי ע"ש ז"ל זצ"ל הקב"ה ית' ב"ה שנאמר דכתיב כמ"ש פירוש פי' רש"י
תוס' הרמב"ם וז"ל משא"כ כנ"ל וכיון דהנה והנה הנ"ל""".split())


def classify(lines: list[tuple[str, str]]) -> dict:
    """lines: (text, reader) for the OCR lines of sample pages, reader being
    the model that gave the text ("DictaRashi" for Rashi script). Returns
    {"script": id or "", "why": "..."}."""
    text = " ".join(t for t, _ in lines)
    heb, lat = len(_HEB.findall(text)), len(_LAT.findall(text))
    if heb < 200 or heb < 2 * lat:
        return {"script": "", "why": "not mostly Hebrew letters"}
    words = _WORD.findall(text)
    n = max(1, len(words))
    # a word counts with its one-letter prefix (ו and, ד of, ה the ...) taken off, too
    share = lambda vocab: sum(1 for w in words if w in vocab or (w[:1] in "ודהבלמשכ" and w[1:] in vocab)) / n  # noqa: E731
    pointed = len(_POINT.findall(text)) / heb
    taam = len(_TAAM.findall(text)) / heb
    rashi = sum(1 for _, r in lines if r == "DictaRashi") / max(1, len(lines))
    yid = share(YIDDISH) + 0.5 * len(_YID_LETTERS.findall(text)) / n
    ara, mod, rab = share(ARAMAIC), share(MODERN), share(RABBINIC) + text.count('"') / n
    stats = (f"vowels {pointed:.0%}, te'amim {taam:.1%}, Rashi-script lines {rashi:.0%}, Yiddish words {yid:.0%}, "
             f"Aramaic words {ara:.0%}, modern words {mod:.0%}")
    if yid > 0.08:
        sid = "yiddish"
    elif pointed > 0.35 or taam > 0.03:
        sid = "biblical"
    elif rashi > 0.6:
        sid = "rashi"
    elif ara > 0.05:
        sid = "aramaic"
    elif mod > 0.08 and mod > rab:
        sid = "modern"
    else:
        sid = DEFAULT
    found = []
    if sid != "yiddish" and yid > 0.02:
        found.append("yiddish")       # Yiddish stories or letters in a Hebrew book
    if sid == "yiddish" and rab > 0.03:
        found.append("hebrew")
    if sid not in ("aramaic", "yiddish") and ara > 0.025:
        found.append("aramaic")
    return {"script": sid, "why": stats, "also": found}


def sample_images(inputs: list[Path], tmp: Path, n: int = 3) -> list[Path]:
    """A few pages from inside the book (not the cover): images as they
    are, PDF pages rendered."""
    imgs = [p for p in inputs if p.suffix.lower() != ".pdf"]
    pdfs = [p for p in inputs if p.suffix.lower() == ".pdf"]
    if imgs:
        k = len(imgs)
        picks = sorted({min(k - 1, max(0, k // 2 + d)) for d in (-1, 0, 1)}) if k > 3 else range(k)
        return [imgs[i] for i in picks][:n]
    out = []
    import fitz
    for pdf in pdfs[:1]:
        doc = fitz.open(pdf)
        k = len(doc)
        picks = sorted({min(k - 1, max(0, k // 2 + d)) for d in (-1, 0, 1)}) if k > 3 else range(k)
        for i in list(picks)[:n]:
            p = tmp / f"sample_{i}.png"
            doc[i].get_pixmap(dpi=200).save(p)
            out.append(p)
    return out


def detect(inputs: list[Path], tessdata: str | None = None) -> dict:
    """Reads a few sample pages (Hebrew print model, Rashi reader on auto)
    and classifies the book. {"script": id or "", "why": "..."}."""
    import tempfile
    from sefer_ocr import extract as ex
    from sefer_ocr import models
    with tempfile.TemporaryDirectory() as d:
        pages = sample_images(inputs, Path(d))
        if not pages:
            return {"script": "", "why": "no pages"}
        ex.TESSDATA, heb = models.hebrew_setup("rivok", tessdata)
        lines = []
        for img in pages:
            data = ex.analyse_v3(img, "eng+heb", source="Hebrew", target="English", keep_lang="",
                                 rashi_mode="auto", heb_model=heb)
            for sg in data["segments"]:
                if sg.get("kind") == "skip":
                    continue
                for ln in sg.get("lines") or []:
                    if ln.get("text"):
                        lines.append((ln["text"], ln.get("ocr", "")))
        res = classify(lines)
        if not res["script"]:
            res = other_alphabet(pages, tessdata) or res
        res["also"] = list(res.get("also") or []) + [x for x in other_pages(pages, res.get("script") or "")
                                                     if x not in (res.get("also") or [])]
    return res


# the language a page in another alphabet is taken for, before its words are read
_ALPHABET_LANGUAGE = {"Hebrew": "hebrew", "Latin": "english", "Cyrillic": "russian", "Greek": "greek",
                      "Arabic": "arabic"}


def _alphabet_of(sid: str) -> str:
    sc = SCRIPTS.get(sid)
    if sc is None or sc.hebrew_letters:
        return "Hebrew" if sc is not None else ""
    try:
        from sefer_ocr import alphabets
        lang = alphabets.find(sc.ocr)
        return lang.script if lang else "Latin"
    except ImportError:
        return "Latin"


def other_pages(pages: list[Path], sid: str) -> list[str]:
    """Sample pages printed in another alphabet than the book's, by
    tesseract's own script detection (OSD, sure of it): the languages they
    point to ("english" for Latin letters until the words are read)."""
    try:
        from sefer_ocr import alphabets
    except ImportError:
        return []
    mine = _alphabet_of(sid) if sid else ""
    out: list[str] = []
    for img in pages:
        try:
            script, conf = alphabets.osd_script(img)
        except Exception:  # noqa: BLE001 - no OSD here: nothing found
            continue
        script = {"Fraktur": "Latin"}.get(script, script)
        lid = _ALPHABET_LANGUAGE.get(script)
        if mine and lid and script != mine and conf >= 2 * alphabets.OSD_SURE and lid not in out:
            out.append(lid)
    return out


# ---------------------------------------------------------------- after reading

_ALPHABET_WORD = {
    "Hebrew": re.compile(r"[א-תװ-ײ]{2,}"),
    "Latin": re.compile(r"[A-Za-zÀ-ɏ]{3,}"),
    "Cyrillic": re.compile(r"[Ѐ-ӿ]{3,}"),
    "Greek": re.compile(r"[Ͱ-Ͽἀ-῾]{3,}"),
    "Arabic": re.compile(r"[؀-ۿ]{3,}"),
}
ALSO_WORDS = 60       # words of a language, at least, before it is taken as one of the book's
ALSO_SHARE = 0.03     # ... and this share of the book's words


def found_in_pages(work: Path, info: dict) -> dict:
    """The book's other languages from all its read pages: words in another
    alphabet than the book's (and, for those, their language by their
    commonest words), pages read as another language, and within Hebrew
    letters the Yiddish or Aramaic the page reader found
    (work/language.json). {"also": up to two script ids, most words
    first, "why"}."""
    import json
    prim = chosen(info)
    mine = _alphabet_of(prim.id) if prim else ("Latin" if info.get("language") == "en" else "Hebrew")
    counts = {k: 0 for k in _ALPHABET_WORD}
    texts: dict[str, list[str]] = {k: [] for k in _ALPHABET_WORD}
    page_langs: dict[str, int] = {}
    for lp in sorted((work / "layout").glob("*.json")):
        try:
            lay = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        al = lay.get("alphabet") or {}
        if al.get("book") and al.get("language"):
            page_langs[al["language"]] = page_langs.get(al["language"], 0) + 1
        for sg in lay.get("segments") or []:
            t = sg.get("text") or " ".join(ln.get("text") or "" for ln in sg.get("lines") or [])
            for k, rx in _ALPHABET_WORD.items():
                ws = rx.findall(t)
                counts[k] += len(ws)
                if ws and sum(len(x) for x in texts[k]) < 20000:
                    texts[k].append(" ".join(ws))
    total = max(1, sum(counts.values()))
    cands: dict[str, int] = {}
    try:
        lj = json.loads((work / "language.json").read_text(encoding="utf-8"))
        hw = {k: int(v) for k, v in (lj.get("words") or {}).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        hw = {}
    for k, n in counts.items():
        if k == mine or n < max(ALSO_WORDS, ALSO_SHARE * total):
            continue
        if k == "Hebrew":
            sid = "yiddish" if hw.get("Yiddish", 0) > hw.get("Hebrew", 0) + hw.get("Aramaic", 0) else "hebrew"
        else:
            sid = _ALPHABET_LANGUAGE[k]
            try:
                from sefer_ocr import alphabets
                name = alphabets.language_of(" ".join(texts[k]), k)
                sid = next((sc.id for sc in SCRIPTS.values() if sc.ocr and sc.ocr == name), sid)
            except ImportError:
                pass
        cands[sid] = cands.get(sid, 0) + n
    for name, n in page_langs.items():
        sid = next((sc.id for sc in SCRIPTS.values() if sc.ocr and sc.ocr == name),
                   "yiddish" if name == "Yiddish" else "hebrew" if name == "Hebrew" else "")
        if sid:
            cands[sid] = max(cands.get(sid, 0), ALSO_WORDS * n)
    if mine == "Hebrew" and hw:
        heb_total = max(1, sum(hw.values()))
        least = max(ALSO_WORDS, 0.04 * heb_total)
        pid = prim.id if prim else DEFAULT
        if pid != "yiddish" and hw.get("Yiddish", 0) >= least:
            cands["yiddish"] = cands.get("yiddish", 0) + hw["Yiddish"]
        if pid not in ("aramaic", "yiddish") and hw.get("Aramaic", 0) >= least:
            cands["aramaic"] = cands.get("aramaic", 0) + hw["Aramaic"]
        if pid == "yiddish" and hw.get("Hebrew", 0) + hw.get("Aramaic", 0) >= max(ALSO_WORDS, 0.1 * heb_total):
            cands["hebrew"] = cands.get("hebrew", 0) + hw.get("Hebrew", 0) + hw.get("Aramaic", 0)
    cands.pop(prim.id if prim else "", None)
    best = sorted(cands, key=lambda x: -cands[x])[:MAX_ALSO]
    why = ", ".join(f"{SCRIPTS[x].language}: {cands[x]} words" for x in best)
    return {"also": best, "why": why or "only the book's own language"}


def other_alphabet(pages: list[Path], tessdata: str | None = None) -> dict | None:
    """A book not in Hebrew letters: its alphabet and language from the same
    sample pages (sefer_ocr.alphabets.detect_book), as one of SCRIPTS; None
    for English, or an engine without it."""
    try:
        from sefer_ocr import alphabets
    except ImportError:
        return None
    found = alphabets.detect_book(pages, tessdata)
    for sc in SCRIPTS.values():
        if sc.ocr and sc.id != "english" and sc.ocr == found.get("language"):
            return {"script": sc.id, "why": f"{found['language']} ({found.get('why', '')})"}
    return None
