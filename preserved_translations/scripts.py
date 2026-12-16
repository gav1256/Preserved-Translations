"""What a book is written in: its language and the letters it is printed in.

Each book has one (book.json "script"; "auto" until the person picks one),
found from a few sample pages when it is first read, and shown in the app,
where the person can change it. It decides:

* the OCR models: the Hebrew print model (Rivok Labs' heb_rivok, or the
  Yiddish model), when Dicta's Rashi-script model reads the text (DictaRashi:
  commentaries only, or every line), and whether the Rashi reader is tuned to
  the book's typeface;
* the language the translator is told the book is in.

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
]}
DEFAULT = "hebrew"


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
    return {"script": sid, "why": stats}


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
    return res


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
        if sc.ocr and sc.ocr == found.get("language"):
            return {"script": sc.id, "why": f"{found['language']} ({found.get('why', '')})"}
    return None
