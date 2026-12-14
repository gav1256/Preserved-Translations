"""A free check of each translated paragraph against its source, for what
goes wrong without a sound: text left out. No model is asked; these are
counts. check() returns the reasons a paragraph looks wrong (none: it looks
complete). translate.py asks once more for a paragraph with reasons, and
lists what still looks wrong in work/audit/flags.json for a person to see.

The bands are wide on purpose: a short heading, an expanded abbreviation or
a free rendering must pass. What is caught is a long paragraph answered in a
line, an empty answer, a dropped number, reference or note marker, text left
in the source's language, lead words left in Hebrew, a reference the source
does not have, and a word the book's conventions rule out (God / Hashem,
Moses / Moshe).
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from .files import write_json

MIN_LETTERS = 40  # shorter than this, lengths say nothing

# letters of the translation per letter of the source, by script of each.
# Hebrew is written without vowels and joins its small words to the next
# one, so English needs about 1.3 to 2.2 letters for each Hebrew letter.
BANDS = {("hebrew", "other"): (0.55, 4.5), ("other", "hebrew"): (0.22, 1.8),
         ("hebrew", "hebrew"): (0.4, 2.5), ("other", "other"): (0.4, 2.5)}
HEBREW_SCRIPT = {"hebrew", "yiddish", "aramaic", "ladino", "judeo-arabic"}

_NUM = re.compile(r"\d+")
# a bracket in the source counts as a reference only when something is written
# in it: "( )", "(...)" and "(?)" are punctuation
_PAREN = re.compile(r"\((?=[^()]*[^\W_])[^()]*\)")
_OPEN = re.compile(r"[(\[]")  # brackets of the translation, nested ones too
# note markers: a lone asterisk, superscript digits, [^3], [3], [*], [a]
_MARK = re.compile(r"(?<!\*)\*(?!\*)|[⁰¹²³⁴-⁹]+|\[\^?[^\]\s]{1,4}\]")
_SQUARE = re.compile(r"\[[^\[\]]*\]")
_T_MARK = re.compile(r"\((?:\d{1,3}|[a-z])\)")   # a marker as a translation may write it: (3), (a)
_HEB_BRACKET = re.compile(r"(?<![א-ת])\[([א-ת]{1,3})\](?![א-ת֑-ׇ])")
_HEB_NUMERAL = re.compile(r"^(?:ת{0,2}[ק-ש]?(?:טו|טז|[י-צ]?[א-ט]?))$")
# a source reference as English writes one, in brackets: (Genesis 1:1), [Sukkah 2b]
_EN_REF = re.compile(r"\([^()\[\]]*\b\d+(?::\d+|[ab]\b)[^()\[\]]*\)")
_SRC_BRACKET = re.compile(r"[(\[{][^()\[\]{}]*[^\W_][^()\[\]{}]*[)\]}]")
_LEAD_HEBREW = re.compile(r"^[\s*_\"'“‘(\[]*[א-ת][א-ת֑-ׇ]+")


def _source_marks(source: str) -> int:
    """Note markers of the source. Square brackets around Hebrew letters are
    a marker only when they stand apart and read as a numeral ([א], [יב]):
    "[הנה]" and the "[ה]" of "[ה]אלהים" are an editor's insertions."""
    n = 0
    many = []      # numerals of two letters or more: [לא], [מה], [של] are words too
    for m in _MARK.finditer(source):
        t = m.group(0)
        if t[0] == "[" and re.search(r"[א-ת]", t):
            h = _HEB_BRACKET.match(source, m.start())
            if not (h and h.end() == m.end() and _HEB_NUMERAL.match(h.group(1).translate(_FINALS))):
                continue
            if len(h.group(1)) > 1:
                from .notes import value
                many.append(value(h.group(1)))
                continue
        n += 1
    # ... so they count only as part of a run ([יא] ... [יב]), as markers come
    vals = [v for v in many if v is not None]
    n += sum(1 for i, v in enumerate(vals) if any(j != i and 0 < abs(v - w) <= 3 for j, w in enumerate(vals)))
    return n


_FINALS = str.maketrans("ךםןףץ", "כמנפצ")


def _letters(s: str) -> tuple[int, int]:
    """(letters, Hebrew letters among them), vowel points not counted."""
    n = h = 0
    for c in s:
        if unicodedata.category(c)[0] == "L":
            n += 1
            h += "א" <= c <= "ת"
    return n, h


def script_of_language(name: str | None) -> str:
    return "hebrew" if (name or "").strip().lower() in HEBREW_SCRIPT else "other"


# words a book's conventions rule out (prompt.CONVENTIONS), for the choices a
# program can check: whole words only, so "Godfrey" and "landlord" pass
_SLIPS = {
    ("divine_name", "hashem"): r"\bGod(?:'s)?\b|\b[Tt]he L(?:ord|ORD)\b",
    ("divine_name", "g-d"): r"\bGod(?:'s)?\b|\bHashem\b|\b[Tt]he L(?:ord|ORD)\b",
    ("divine_name", "god"): r"\bG-d\b|\bHashem\b",
    ("names", "hebrew"): r"\b(?:Moses|Isaac|Jacob|Solomon|Rebecca|Rebekah|Joshua|Isaiah|Jeremiah|Ezekiel)\b",
    ("names", "english"): r"\b(?:Moshe|Yitzchak|Yitzhak|Yaakov|Ya'akov|Shlomo|Rivkah|Yehoshua|Yeshayahu)\b",
    ("places", "english"): r"\b(?:Mitzrayim|Yerushalayim|Bavel)\b",
    ("places", "hebrew"): r"\b(?:Egypt|Jerusalem|Babylon)\b",
    ("terms", "hebrew"): r"(?<!Ten )\b[Cc]ommandments?\b|\bSabbath\b",
    ("terms", "english"): r"\b[Mm]itzv(?:ah|ot|os)\b|\bShabb[ao][ts]\b",
    ("pronunciation", "sephardi"): r"\b(?:Shabbos|mitzvos|Bereishis|Shemos|Dovid|Beis HaMikdash)\b",
    ("pronunciation", "ashkenazi"): r"\b(?:Shabbat|mitzvot|Bereishit|Shemot|Beit HaMikdash)\b",
}


def convention_slips(translation: str, conventions) -> list[str]:
    """Where a translation writes a word the book's conventions (book.json
    "conventions") rule out: 'God' in a book that writes Hashem, 'Moses' in a
    book that writes Moshe. Only the listed choices are checked; a sentence of
    the user's own is not."""
    if not isinstance(conventions, dict) or not translation:
        return []
    from .prompt import with_places
    conventions = with_places(conventions)
    out = []
    for (key, choice), pat in _SLIPS.items():
        if str(conventions.get(key) or "").strip().lower() != choice:
            continue
        found = sorted(set(re.findall(pat, translation)))
        if found:
            out.append(f"against the book's conventions ({key.replace('_', ' ')}: {choice}): "
                       + ", ".join(f"'{w}'" for w in found[:4]))
    return out


def check(source: str, translation: str, tgt: str = "English", conventions=None) -> list[str]:
    """Reasons this translation of this source looks incomplete or wrong;
    an empty list when nothing stands out. conventions: the book's choices
    (book.json "conventions"), checked where a program can."""
    source, translation = source or "", (translation or "").strip()
    # markers the page reader found come as [^x] tokens: those are checked one
    # by one (notes.check_markers), and taken out before anything is counted,
    # so that their brackets and Hebrew letters are not taken for text
    marker_why = []
    if "[^" in source or "[^" in translation:
        from . import notes
        marker_why = notes.check_markers(source, translation) if translation else []
        source, translation = notes.strip(source), notes.strip(translation)
    sn, sh = _letters(source)
    tn, th = _letters(translation)
    if not translation:
        return ["nothing came back for this paragraph"] if sn > MIN_LETTERS else []
    why = []
    s_script = "hebrew" if sh * 2 > sn else "other"
    t_script = script_of_language(tgt)
    if sn >= MIN_LETTERS:
        lo, hi = BANDS[(s_script, t_script)]
        r = tn / sn
        if r < lo:
            why.append(f"much shorter than the source ({tn} letters for {sn}): part of it may be left out")
        elif r > hi:
            why.append(f"much longer than the source ({tn} letters for {sn}): something may be added or repeated")
    lost = Counter(_NUM.findall(source)) - Counter(_NUM.findall(translation))
    if lost:
        why.append("numbers in the source that are not in the translation: " + ", ".join(sorted(lost, key=int)))
    ps, pt = len(_PAREN.findall(source)), len(_OPEN.findall(translation))
    if ps > pt:
        why.append(f"the source has {ps} references in brackets, the translation {pt}")
    # a marker of the source may come back as any marker or short [..] of the translation
    ms, mt = _source_marks(source), len(_MARK.findall(translation)) + len(_T_MARK.findall(translation))
    # "[א] ..." at the head of a paragraph may come back as "1. ..." or "a) ..."
    mt += bool(re.match(r"^[\s*_\"'“(\[]*(?:\d{1,3}|[A-Za-z])[.):]\**\s", translation))
    if ms > mt:
        why.append(f"the source has {ms} note markers, the translation {mt}")
    why += marker_why
    if t_script == "other" and s_script == "hebrew":
        added = len(_EN_REF.findall(translation)) - len(_SRC_BRACKET.findall(source))
        if added > 0 and (conventions or {}).get("references") != "add_in_brackets":
            why.append(f"the translation gives {added} source references in brackets that the source does not "
                       "have: give only the references the book prints")
        elif added > 0:
            why.append(f"{added} source references were added in (round) brackets: added references go in "
                       "[square brackets]")
        if _LEAD_HEBREW.match(translation):
            why.append("the paragraph opens in Hebrew letters: lead words are translated")
    why += convention_slips(translation, conventions)
    if translation.count("**") % 2:
        why.append("bold (**) is opened and not closed")
    if t_script == "other" and th >= 12 and th > 0.15 * tn:
        why.append("Hebrew letters are left in the translation")
    elif t_script == "hebrew" and s_script == "other" and tn >= 12 and (tn - th) > 0.5 * tn:
        why.append("much of the translation is still in the source's letters")
    return why


# ---------------------------------------------------------------- work/audit/flags.json

def flags_path(work: Path) -> Path:
    return work / "audit" / "flags.json"


def load_flags(work: Path) -> dict:
    """{page: {paragraph id: [reasons]}}: paragraphs for a person to look at."""
    try:
        data = json.loads(flags_path(work).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_flags(work: Path, flags: dict) -> None:
    p = flags_path(work)
    p.parent.mkdir(parents=True, exist_ok=True)
    write_json(p, flags)


def set_page_flags(work: Path, stem: str, page_flags: dict) -> None:
    """Replace one page's flags (an empty dict: the page has none now)."""
    flags = load_flags(work)
    if not page_flags and stem not in flags:
        return
    if page_flags:
        flags[stem] = page_flags
    else:
        flags.pop(stem, None)
    save_flags(work, flags)
