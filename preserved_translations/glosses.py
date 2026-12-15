"""Glosses the translator gives in the text go into the book's word list.

Into English, a transliterated word that is not common Torah English is
followed, the first time, by what it means in round brackets (prompt.py,
rule 10): "an asmachta (a scriptural support)". The book is translated a few
paragraphs at a time, so without help "the first time" would be the first
time in every request. This module reads each translated paragraph (no
model), finds such glosses, and keeps them in work/glossary.json:

    {"source": "אסמכתא", "target": "asmachta", "note": "a scriptural support",
     "gloss": "page_012", "first": "page_012"}

"gloss" is the page the gloss stands on. A later request whose text has the
word carries it under "glossed_earlier", with one sentence that says what
that means (RULE), so it is written bare from then on: the gloss is given
once per book. The sentence travels in the request, not in the system
prompt: a request with no such word is exactly what it was before, and so
is every measured number of the translation eval (one request per passage).
glossary() is the list a reader's edition can print.

A bracket is taken for a gloss only when the word in front of it is the
transliteration of a word of the paragraph's own source (every consonant of
the Hebrew word written, in order), so a reference, an added explanation or
an English word that happens to stand before a bracket is not collected.
"""
from __future__ import annotations

import re
import unicodedata

RULE = ("These transliterated words were explained in round brackets earlier in this book. Where you write "
        "one of them, write it bare, with no gloss after it.")
LISTED = 30            # words named in one request at most
MAX_WORDS = 3          # words of a transliterated term
GLOSS_WORDS = 8        # a gloss is short; a longer bracket is a remark
_BRACKET = re.compile(r"\(([^()]{2,90})\)")
_WORD = re.compile(r"[A-Za-z][A-Za-z'’ʼ`\-]*")
_NOT_GLOSS = re.compile(r"\d|[:;=*]|^(?:ibid|see|cf|i\.e|e\.g|above|below|there|loc)\b|[א-ת]", re.I)
_CUT_OFF = re.compile(r"\b(?:and|or|of|the|a|an|to|with|in|on|that|which|is)$", re.I)   # not a whole gloss
_POINTS = re.compile(r"[֑-ׇ]")
_HEB_WORD = re.compile(r"[א-ת][א-ת\"'״׳]*")

# Hebrew letter -> how it is written in Latin letters (a regular expression).
_V = "[aeiou]*"
_HE = {"א": "", "ע": "", "ה": "h?", "י": "(?:y|i|e)?", "ו": "(?:vv?|w|o|u)", "ב": "(?:bb?|v)", "ג": "(?:gg?|j)",
       "ד": "dd?", "ז": "zz?", "ח": "(?:ch|kh)", "ט": "tt?", "כ": "(?:kk?|ch|kh|c)", "ך": "(?:kk?|ch|kh)",
       "ל": "ll?", "מ": "mm?", "ם": "[mn]", "נ": "nn?", "ן": "[nm]", "ס": "ss?", "פ": "(?:pp?|f|ph)",
       "ף": "(?:f|ph|p)", "צ": "(?:tzz?|ts|zz?)", "ץ": "(?:tz|ts|z)", "ק": "(?:kk?|q|c)", "ר": "rr?",
       "ש": "(?:sh|ss?)", "ת": "(?:tt?|th|s)"}


# English words that are, letter for letter, a possible spelling of some Hebrew word
# ("men" of מן, "more" of מורה): never taken for a transliteration on their own.
_ENGLISH = set("""men man son sin sat set said not nor him his her has had was the them then than that this these those
they there here were with will shall from for but and are all who whom when what which more most some such law laws
land name time says like made make come came take took give gave good bad poor rich holy did does done let lot now new
old our ours own she her hers its may can ran run saw say see seen sent ten two six been both each even ever every
into just less many much must near next none once only over same self soon still than thus told upon very well went
while yet your mine thee thou thy day days year years part parts word words sons kings king lord god gods house war
peace life dead die died live lived born sold bought paid pay debt loan lost lose find found bread wine meat milk
water fire stone gold silver field tree fruit seed corn barley wheat sheep goat ram bull calf lamb dove sea river
rain dew wind sun moon star night morn head hand foot feet eye eyes ear ears heart soul blood flesh bone skin""".split())


def _strong(word: str) -> bool:
    """Could stand alone as a transliterated term: two consonants at least,
    and not an everyday English word."""
    w = _latin(word)
    return len(re.sub(r"[aeiou]", "", w)) >= 2 and w not in _ENGLISH


def _latin(word: str) -> str:
    w = unicodedata.normalize("NFKD", word).lower()
    return "".join(c for c in w if c.isascii() and c.isalpha())


def transliterates(latin: str, hebrew: str) -> bool:
    """Is this Latin-letter word a transliteration of this Hebrew word:
    every Hebrew consonant written, in order, and no other consonant."""
    letters = [c for c in _POINTS.sub("", hebrew) if c in _HE]
    w = _latin(latin)
    if not letters or len(w) < 2:
        return False
    if letters[0] == "ה" and not w.startswith("h"):
        return False                    # "the": the word without it is tried next
    parts = [_HE[c] for c in letters]
    if letters[0] == "ח":
        parts[0] = "(?:ch|kh|h)"        # a bare h for ח only at the head of a word (hametz)
    return re.fullmatch(_V + _V.join(parts) + _V + "h?", w) is not None


def _source_words(source: str) -> list[str]:
    return [w.strip("\"'״׳") for w in _HEB_WORD.findall(_POINTS.sub("", source))]


def _match(latin: list[str], heb: list[str]) -> str | None:
    """The run of source words these transliterated words stand for, with
    the front letters (ו ה ב ל מ ש כ) of a word taken off when the
    transliteration does not have them. None when no run of the source
    fits, or when two different ones do (מלכים and מלאכים for "melachim":
    a guess would put a wrong line in the word list)."""
    from .translate import strip_prefix
    if not _strong(latin[0]):
        return None
    n, runs = len(latin), set()
    for i in range(len(heb) - n + 1):
        took = []
        for w, lat in zip(heb[i:i + n], latin):
            forms = [f for f in [w, *strip_prefix(w)] if transliterates(lat, f)]
            if not forms:
                break
            # the first word without its front letters (ההפקר for "hefker": the word is הפקר); a later
            # word as it stands, which is how the word list finds a term of several words in a text
            took.append(w if took else min(forms, key=len))
        else:
            runs.add(" ".join(took))
    return runs.pop() if len(runs) == 1 else None


def _found(source: str, translation: str):
    """Every gloss of one translated paragraph with the place of its
    bracket: ({"source", "target", "note"}, start, end), start being the
    space before the bracket."""
    heb = _source_words(source or "")
    if not heb or not translation:
        return
    for m in _BRACKET.finditer(translation):
        gloss = " ".join(m.group(1).split()).strip(" *_")
        if _NOT_GLOSS.search(gloss) or _CUT_OFF.search(gloss) or not 1 <= len(gloss.split()) <= GLOSS_WORDS:
            continue
        lead = re.sub(r"[*_]", "", translation[max(0, m.start() - 80):m.start()])
        if not lead.endswith(" ") or lead.rstrip()[-1:] in ".,;:!?)]\"“”’":
            continue        # the bracket does not follow a word directly (a quoted verse's opening words are no term)
        words = _WORD.findall(lead.split(".")[-1])[-MAX_WORDS:]
        for k in range(len(words), 0, -1):       # the longest term that is in the source
            src = _match(words[-k:], heb)
            if src:
                target = " ".join(w.strip("'’-") for w in words[-k:])
                if _latin(gloss) != _latin(target):
                    start = m.start() - 1 if translation[m.start() - 1:m.start()] == " " else m.start()
                    yield {"source": src, "target": target, "note": gloss}, start, m.end()
                break


def find(source: str, translation: str) -> list[dict]:
    """The glosses of one translated paragraph:
    [{"source": the word in the book, "target": its transliteration,
      "note": the gloss}], in the order they stand (a word glossed twice
    in the paragraph is listed once)."""
    out, seen = [], set()
    for g, _, _ in _found(source, translation):
        if g["target"].lower() not in seen:
            seen.add(g["target"].lower())
            out.append(g)
    return out


_SMALL = {"a", "an", "the", "of", "to", "or", "and", "in", "for", "is", "its", "one", "that", "which", "who"}


def _says(gloss: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", gloss.lower()) if w not in _SMALL}


def same_gloss(a: str, b: str) -> bool:
    """Do two glosses say the same thing: the same words, or all the words
    of one among the other's ("a scriptural support" / "a support from
    Scripture, not a proof"). A gloss in other words may be another sense
    of the word ("chama (the sun)" after "chama (butter)") and is not the
    same gloss."""
    x, y = _says(a), _says(b)
    return bool(x and y) and (x <= y or y <= x)


def strip_repeated(source: str, translation: str, earlier: list[dict]) -> tuple[str, list[str]]:
    """Take out of one translated paragraph the gloss of a word the book
    has already explained: "an asmachta (a scriptural support)" becomes
    "an asmachta". earlier: the word-list lines of the words this request
    listed under "glossed_earlier" (earlier_terms()). Only a bracket that
    is a gloss by find()'s own test, of that same source word, written the
    same way and saying the same thing as the first gloss, is taken out:
    the bracket is known from the list, so "once per book" does not hang
    on the model heeding the request. Returns (text, words stripped)."""
    from .translate import _key_forms, _norm, same_rendering
    if not earlier or not isinstance(translation, str) or "(" not in translation:
        return translation, []
    known = {}
    for t in earlier:
        k = _norm(t["source"])
        for f in [k, *_key_forms(k, 3)]:
            known.setdefault(f, t)
    cuts, words = [], []
    for g, start, end in _found(source, translation):
        k = _norm(g["source"])
        t = next((known[f] for f in [k, *_key_forms(k, 3)] if f in known), None)
        if t is not None and same_rendering(t.get("target", ""), g["target"]) and same_gloss(t.get("note", ""), g["note"]):
            cuts.append((start, end))
            words.append(g["target"])
    for start, end in reversed(cuts):
        translation = translation[:start] + translation[end:]
    return translation, words


def collect(terms: list[dict], pairs, page: str, fixed: list[dict] = ()) -> int:
    """Put the glosses of translated paragraphs into the word list. pairs:
    (source text, translation) of each paragraph; page: where they stand.
    A new word gets a line with the gloss as its note; a line that is there
    with the same rendering is marked as glossed (and gets the gloss as its
    note when it has none); a line with another rendering, or one a person
    wrote, keeps its words. A new line is marked by "gloss": the word was
    only explained once, it is not a rendering the translator chose for the
    book, so it is not sent as one and its uses are not counted (until the
    translator reports it as a term, or a person edits the line).
    Returns how many lines were added or marked."""
    from .translate import _key_forms, _norm, same_rendering
    own = {_norm(t["source"]): t for t in terms if isinstance(t, dict) and t.get("source")}
    held = {_norm(t["source"]) for t in fixed if isinstance(t, dict) and t.get("source")}
    n = 0
    for source, translation in pairs:
        if not isinstance(translation, str):
            continue
        for g in find(source, translation):
            k = _norm(g["source"])
            forms = [k, *_key_forms(k, 3)]
            was = next((own[f] for f in forms if f in own), None)
            if was is not None:
                if was.get("gloss") or not same_rendering(was.get("target", ""), g["target"]):
                    continue
                was["gloss"] = page
                if not was.get("note") and was.get("by") != "person":
                    was["note"] = g["note"]
                n += 1
            elif not any(f in held for f in forms):
                terms.append({"source": g["source"], "target": g["target"], "note": g["note"], "first": page,
                              "gloss": page, "by": "gloss"})
                own[k] = terms[-1]
                n += 1
    return n


def earlier_terms(terms: list[dict], text: str, page: str = "") -> list[dict]:
    """The word-list lines of the words of this text that were glossed on
    an earlier page of the book (LISTED at most). A word glossed on this
    same page is not among them, so a page translated again still gives
    the book its one gloss."""
    from .translate import terms_in
    out, seen = [], set()
    for t, _ in terms_in([t for t in terms if isinstance(t, dict) and t.get("gloss")], text):
        if t["gloss"] != page and t.get("target") and t["target"] not in seen:
            seen.add(t["target"])
            out.append(t)
    return out[:LISTED]


def already(terms: list[dict], text: str, page: str = "") -> list[str]:
    """The transliterated words of this text that were glossed on an earlier
    page of the book: sent as "glossed_earlier", to be written bare."""
    return [t["target"] for t in earlier_terms(terms, text, page)]


def glossary(terms: list[dict]) -> list[dict]:
    """The book's glossed words in alphabetical order, for a printed
    glossary: [{"term", "gloss", "source", "page"}]."""
    rows = [{"term": t["target"], "gloss": t.get("note", ""), "source": t["source"], "page": t["gloss"]}
            for t in terms if isinstance(t, dict) and t.get("gloss") and t.get("target") and t.get("note")]
    return sorted(rows, key=lambda r: r["term"].lower())
