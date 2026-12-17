"""AI guesses for poor scans (opt-in, off by default).

Where a scan is too poor for every reader (our OCR, the second reader,
Dicta, Google, the AI model reading strictly), the person may let the
connected AI model put in its best guess instead of leaving the spot for
them. Each word of such a guess that our OCR did not read so itself is put
in [square brackets], in the book's own text, and the translation keeps the
translation of those words in [square brackets] too, so a reader can always
tell a guess from what is printed.

Only the small crop of the spot (or of the word with two words each side)
is sent, with what our OCR read there: the one exception to the text-only
rule, as for the AI reading of unclear spots. The guesses of a book are
listed in work/rescan/guesses.json ({page: [bracketed text, ...]}), so the
translation can tell them from brackets the book prints itself.
"""
from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from pathlib import Path

HOW = "auto: AI guess"          # fixed_by / history "how" of a guess
_LEAD = "([{«"                  # what may stand before a word
_TRAIL = ".,;:!?)]}»"           # and after it (not ' or ״: a geresh ends an abbreviation)
_NIQQUD = re.compile(r"[\u0591-\u05c7]")

RULE = ("Words in [square brackets] listed here are not printed clearly in the scan: they are an AI "
        "model's guess at a spot too poor to read. Translate them, and put the translation of each such "
        "bracketed group in [square brackets] too, in its place, so the reader sees it is a guess. Do "
        "not add brackets around anything else on this account, and do not leave these brackets out.")


def guess_prompt(src: str, ocr: str = "") -> str:
    from .jobs import UNREADABLE
    said = (f" Our OCR read it, unsure, as: {ocr}" if ocr.strip() else "")
    return (f"This is a small piece of a poor scan of a page of a {src} book: the print is blurred, faded, "
            "broken or cut off, and no reader could read it with confidence." + said + " Give your best "
            "reading of the printed text, line by line joined with spaces, filling in letters and words "
            "that are hard to make out with the most likely ones for a book of this kind. Keep "
            "abbreviations as printed, with their geresh (\u05f3) and gershayim (\u05f4). Do not translate "
            "or explain, and add nothing that is not printed there. Reply with the text only. Only if "
            f"nothing at all can be made out, reply {UNREADABLE}.")


def read_guess(crop: Path, hebrew: bool, backend: str, ocr: str = "", **kw) -> str:
    """The AI model's best guess at a crop no reader could read ('' if none)."""
    from .jobs import UNREADABLE
    from .providers.llm import LLM
    llm = LLM(backend, model=kw.get("model") or None, api_key=kw.get("api_key"), base_url=kw.get("base_url"))
    t = llm.read_image(Path(crop).read_bytes(), guess_prompt("Hebrew" if hebrew else "English", ocr))
    return "" if not t or UNREADABLE in t else " ".join(t.split())


def _core(tok: str) -> str:
    return _NIQQUD.sub("", tok).strip(_LEAD + _TRAIL + "\"'\u05f3\u05f4-\u2013\u2014*").replace("\u05f4", '"')


def _split(tok: str) -> tuple[str, str, str]:
    """(what stands before, the word, what stands after) of one token."""
    a = len(tok) - len(tok.lstrip(_LEAD))
    b = len(tok.rstrip(_TRAIL))
    if b <= a:
        return "", tok, ""
    return tok[:a], tok[a:b], tok[b:]


def bracket(guess: str, ocr: str) -> str:
    """The guess with each run of words that our OCR did not read so itself
    (letter for letter, vowel points aside) in [square brackets]: "a b [c d]
    e". Punctuation around a run stays outside its brackets, and a stop
    ends a run. Brackets the
    model wrote itself are taken out first."""
    toks = [t for t in guess.replace("[", "").replace("]", "").split() if t]
    mine = [_core(t) for t in toks]
    theirs = [_core(t) for t in ocr.split()]
    same = [False] * len(toks)
    for a, _, n in SequenceMatcher(None, mine, theirs, autojunk=False).get_matching_blocks():
        same[a:a + n] = [True] * n
    for i, c in enumerate(mine):
        if not c:
            same[i] = True          # a lone mark: no word to guess
    out, i = [], 0
    while i < len(toks):
        if same[i]:
            out.append(toks[i])
            i += 1
            continue
        j = i
        # a run goes on over words only, not over a stop or a bracket between them
        while j + 1 < len(toks) and not same[j + 1] and not _split(toks[j])[2] and not _split(toks[j + 1])[0]:
            j += 1
        lead, first, _ = _split(toks[i])
        _, last, trail = _split(toks[j])
        if i == j:
            out.append(f"{lead}[{first}]{trail}")
        else:
            mid = toks[i + 1:j]
            out.append(" ".join([f"{lead}[{first}", *mid, f"{last}]{trail}"]))
        i = j + 1
    return " ".join(out)


def groups_of(text: str) -> list[str]:
    """The bracketed groups of a text, as written ("[a b]")."""
    return re.findall(r"\[[^\[\]]+\]", text)


# --- the book's list of guesses -----------------------------------------------------
def path(work: Path) -> Path:
    return Path(work) / "rescan" / "guesses.json"


def load(work: Path) -> dict[str, list[str]]:
    try:
        d = json.loads(path(work).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def note(work: Path, key: str, text: str) -> None:
    """Keep the bracketed groups of a guess put into page KEY."""
    d = load(work)
    have = d.setdefault(key, [])
    for g in groups_of(text):
        if g not in have:
            have.append(g)
    p = path(work)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def unbracket(work: Path, key: str, text: str) -> str:
    """TEXT without the brackets of the guesses noted for page KEY (the
    person said the guess is right)."""
    for g in load(work).get(key, []):
        text = text.replace(g, g[1:-1])
    return text


def all_groups(work: Path) -> set[str]:
    return {g for gs in load(work).values() for g in gs}


def found(groups: set[str], text: str) -> list[str]:
    """The guesses of the book that stand in TEXT (a paragraph to translate)."""
    if not groups or "[" not in text:
        return []
    return [g for g in groups_of(text) if g in groups]


def check(source: str, translation: str, groups: set[str]) -> list[str]:
    """What is wrong with the brackets of the guesses in a translation."""
    n = len(found(groups, source))
    if not n or not translation:
        return []
    have = len(groups_of(translation))
    if have < n:
        return [f"the source has {n} AI-guessed word group{'s' if n > 1 else ''} in [square brackets] "
                f"(a spot too poor to read); the translation has {have} in brackets: keep the translation "
                "of each guess in [square brackets]"]
    return []
