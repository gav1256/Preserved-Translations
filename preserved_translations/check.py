"""A free check of each translated paragraph against its source, for what
goes wrong without a sound: text left out. No model is asked; these are
counts. check() returns the reasons a paragraph looks wrong (none: it looks
complete). translate.py asks once more for a paragraph with reasons, and
lists what still looks wrong in work/audit/flags.json for a person to see.

The bands are wide on purpose: a short heading, an expanded abbreviation or
a free rendering must pass. What is caught is a long paragraph answered in a
line, an empty answer, a dropped number, reference or note marker, and text
left in the source's language.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

MIN_LETTERS = 40  # shorter than this, lengths say nothing

# letters of the translation per letter of the source, by script of each.
# Hebrew is written without vowels and joins its small words to the next
# one, so English needs about 1.3 to 2.2 letters for each Hebrew letter.
BANDS = {("hebrew", "other"): (0.55, 4.5), ("other", "hebrew"): (0.22, 1.8),
         ("hebrew", "hebrew"): (0.4, 2.5), ("other", "other"): (0.4, 2.5)}
HEBREW_SCRIPT = {"hebrew", "yiddish", "aramaic", "ladino", "judeo-arabic"}

_NUM = re.compile(r"\d+")
_PAREN = re.compile(r"\([^()]*\)")
_PAREN_OUT = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
_MARK = re.compile(r"(?<!\*)\*(?!\*)|[⁰¹²³⁴-⁹]+|\[\^?[^\]\s]{1,4}\]")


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


def check(source: str, translation: str, tgt: str = "English") -> list[str]:
    """Reasons this translation of this source looks incomplete or wrong;
    an empty list when nothing stands out."""
    source, translation = source or "", (translation or "").strip()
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
    ps, pt = len(_PAREN.findall(source)), len(_PAREN_OUT.findall(translation))
    if ps > pt:
        why.append(f"the source has {ps} references in brackets, the translation {pt}")
    ms, mt = len(_MARK.findall(source)), len(_MARK.findall(translation))
    if ms > mt:
        why.append(f"the source has {ms} note markers, the translation {mt}")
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
    p.write_text(json.dumps(flags, ensure_ascii=False, indent=1), encoding="utf-8")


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
