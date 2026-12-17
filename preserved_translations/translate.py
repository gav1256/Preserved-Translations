"""Step 2: translate the book's text, paragraph by paragraph, in reading order.

The model gets TEXT only (the OCR text the extractor found), never page
images; this module decides what it reads and puts the answer back:

* units: whole paragraphs, in the order a reader reads them (layout
  "paragraphs", from extractor 3). A paragraph that runs on over the page
  (work/flow.json) is sent once, whole, with the page it starts on.
* units: requests of a few paragraphs (chunk_budget: the translation type's
  size, smaller for local models), whole paragraphs only; a paragraph longer
  than that goes in parts cut at sentence ends, and the parts are joined
  again. A cut-off or malformed answer is asked again in halves, and
  paragraphs the model left out are asked again on their own. A busy service
  or a dropped connection is waited out (providers/retry.py); a paragraph
  that cannot be had at all is left out and listed (work/audit/flags.json)
  and the book goes on. Finished answers of a page are kept in work/answers
  until the page is written, so stopping in mid-page loses nothing.
* type: the translation type (styles: instructions, fixed glossary) and the
  book's optional glossaries (styles/packs.py).
* context: the book's profile (work/book.json: what the book is, so that a
  word with several meanings is read in this book's sense), the glossary
  (work/glossary.json: one rendering per term for the whole book, grown as
  the translation goes), the paragraphs just before (already translated; of
  the same stream of the page, so main text goes on from main text and a
  note from the note before it) and the text just after.
* output: each paragraph's translation is shared out over the boxes it is
  printed in (columns, pages) by their room, and written per segment to
  work/translations/<page>.json for the renderer; the whole paragraphs per
  page go to work/translations/<page>.paras.json.

Layouts from extractors 1 and 2 (no paragraphs) are translated segment by
segment the same way, each segment counting as a paragraph.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path

from sefer_ocr import flow
from . import check as chk
from . import glosses
from . import notes as nt
from .files import read_json, write_json, write_text
from .prompt import PROFILE_SYSTEM, conventions_text, request_text, with_instructions, with_places
from .providers import get_provider, parse_json_object, reply_parts
from .providers import retry

BEFORE_N = 4          # translated paragraphs given as context before: of the same stream of text
BEFORE_MAIN = 2       # and, for notes and commentaries, of the main text they belong to
BEFORE_CHARS = 700    # of each
AFTER_CHARS = 600
GLOSSARY_MAX = 200


# ---------------------------------------------------------------- book model

def load_pages(work: Path) -> list[tuple[str, dict]]:
    pages = []
    for lp in sorted((work / "layout").glob("*.json")):
        lay = json.loads(lp.read_text(encoding="utf-8"))
        if not lay.get("paragraphs"):
            # older extractors: every segment is its own paragraph
            paras = []
            for sg in lay["segments"]:
                if sg["kind"] == "skip":
                    continue
                pid = f"p{len(paras) + 1}"
                sg["para"], sg["stream"] = pid, "0:0"
                paras.append({"id": pid, "stream": "0:0", "segs": [sg["id"]], "heading": sg.get("role") == "heading",
                              "role": sg.get("role", ""), "starts_fresh": True, "open_end": False})
            lay["paragraphs"] = paras
            lay["streams"] = [{"id": "0:0", "page": 0, "level": 0, "lane": "", "label": "page text",
                               "paragraphs": [p["id"] for p in paras]}]
        pages.append((lp.stem, lay))
    return pages


def load_links(work: Path, pages) -> dict[str, str]:
    """'stem/pid' -> 'stem/pid' of the paragraph that continues it."""
    if any(lay.get("extractor") == 3 for _, lay in pages):
        from sefer_ocr.extract import write_links
        links = write_links(work)
    else:
        links = []
    return one_link_each(links, pages)


def links_of(work: Path, pages=None) -> dict[str, str]:
    """load_links from work/flow.json as it stands (nothing is written)."""
    fl = read_json(Path(work) / "flow.json", {})
    links = fl.get("links") if isinstance(fl, dict) else None
    if not isinstance(links, list) or not links:
        return {}
    return one_link_each(links, load_pages(Path(work)) if pages is None else pages)


def one_link_each(links, pages) -> dict[str, str]:
    """The links as {from: to}, each paragraph continued by one paragraph and
    continuing one. flow.json can name two paragraphs of a page that both
    run on into the same paragraph of the next (the last line of the main
    text and the last note, say). Only one of them does: taking both sent
    that paragraph to the model twice and wrote the second answer's share
    over the first's. Kept: the one in the same run of text as the
    continuation (main text into main text, notes into notes); then one
    whose end is open; then the later one on the page. The other is a
    paragraph of its own again."""
    lays = dict(pages)
    order: dict[str, int] = {}
    paras: dict[str, tuple] = {}
    for stem, lay in pages:
        for i, para in enumerate(lay.get("paragraphs") or []):
            order[f"{stem}/{para['id']}"] = i
            paras[f"{stem}/{para['id']}"] = (lay, para)
    into: dict[str, list[str]] = {}
    for pair in links or []:
        try:
            a, b = pair
        except (TypeError, ValueError):
            continue
        if isinstance(a, str) and isinstance(b, str) and a != b and a not in into.get(b, []):
            into.setdefault(b, []).append(a)

    def rank(a: str, b: str) -> tuple:
        if a not in paras or b not in paras:
            return (0, 0, order.get(a, -1))
        (la, pa), (lb, pb) = paras[a], paras[b]
        return (stream_key(la, pa) == stream_key(lb, pb), bool(pa.get("open_end")), order[a])

    out: dict[str, str] = {}
    for b, froms in into.items():
        a = froms[0] if len(froms) == 1 else max(froms, key=lambda a: rank(a, b))
        if len(froms) > 1:
            print(f"  {b} continues {a} (not {', '.join(x for x in froms if x != a)}: two paragraphs were "
                  "linked to it)", flush=True)
        if a in out:                # one paragraph into two: the first named stands
            continue
        out[a] = b
    return out


def _seg_index(lay):
    return {sg["id"]: sg for sg in lay["segments"]}


def para_text(lay, para) -> str:
    segs = _seg_index(lay)
    return " ".join(segs[s]["text"] for s in para["segs"] if segs[s]["text"]).strip()


def para_kind(lay, para) -> str:
    segs = _seg_index(lay)
    kinds = {segs[s]["kind"] for s in para["segs"]}
    return "keep" if kinds == {"keep"} else ("skip" if kinds == {"skip"} else "text")


def role_of(lay, para) -> str:
    st = {s["id"]: s for s in lay["streams"]}.get(para["stream"], {})
    label = st.get("label", "text")
    if para.get("role") in ("head", "foot"):
        return "running head / page number"
    if para.get("heading"):
        return f"heading ({label})"
    return label


LANGS = ("Hebrew", "Aramaic", "Yiddish", "English")


def also_note(src: str, tgt: str, also) -> str:
    """The lines added to the system prompt for a book in more than one
    language ("" for a book in one)."""
    names = [a for a in (also or ()) if a and a.lower() not in (src or "").lower()]
    if not names:
        return ""
    keep = [a for a in names if a.lower() == (tgt or "").lower()]
    other = [a for a in names if a not in keep]
    out = (f"\n\nTHE BOOK'S LANGUAGES: mostly {src}, with passages in {' and '.join(names)}. ")
    if other:
        out += (f"Translate the passages in {' and '.join(other)} into {tgt} as well, read as that language "
                "(not as look-alike words of the book's main language); a paragraph's \"lang\" says which "
                "language it is in, where it is known.")
    if keep:
        out += f" Passages already in {tgt} stay as they are."
    return out + "\n"


def para_lang(para: dict, src: str) -> str:
    """The paragraph's own language (the page reader's "lang", found from
    its words) when it is not the language the translator is told the book
    is in: "Aramaic" in a Hebrew book, "Hebrew" in a Yiddish one. "" when
    it is the book's (also for "Aramaic and Hebrew": both are), or not known."""
    lang = para.get("lang")
    # Hebrew, Aramaic, Yiddish, English, or a language the reading named (Latin, French ... in a Hebrew book)
    return lang if lang in _known_langs() and lang.lower() not in (src or "").lower() else ""


def _known_langs() -> tuple:
    try:
        from sefer_ocr.alphabets import LANGUAGES
        return LANGS + tuple(x.name for x in LANGUAGES)
    except ImportError:     # an engine without other alphabets
        return LANGS


MAIN = ""  # stream_key of the main text


def stream_key(lay, para) -> str:
    """Which run of text a paragraph belongs to, the same from page to page:
    MAIN for the main text, else the stream's label (footnotes, a
    commentary); running heads and page numbers are a run of their own."""
    if para.get("role") in ("head", "foot"):
        return "running head"
    st = {s["id"]: s for s in lay["streams"]}.get(para["stream"], {})
    return MAIN if st.get("level", 0) == 0 else str(st.get("label") or st.get("level"))


class Before:
    """The paragraphs translated just before, as context for a request, kept
    apart by stream: the main text goes on from the main text of the page
    before and not from that page's footnotes, a footnote from the footnote
    before it. Notes and commentaries also get the last main text, whose
    wording they quote."""

    def __init__(self):
        self.by: dict[str, list] = {}
        self.n = 0

    def add(self, key: str, role: str, source: str, translation: str) -> None:
        self.n += 1
        run = self.by.setdefault(key, [])
        run.append((self.n, {"role": role, "source": source[-BEFORE_CHARS:],
                             "translation": translation[-BEFORE_CHARS:]}))
        del run[:-BEFORE_N]

    def of(self, keys) -> list[dict]:
        """Context for a request with paragraphs of these streams, oldest first."""
        keys = set(keys)
        each = BEFORE_N if len(keys) <= 1 else BEFORE_N - 1
        picked = [e for k in keys for e in self.by.get(k, [])[-each:]]
        if keys - {MAIN} and MAIN not in keys:
            picked += self.by.get(MAIN, [])[-BEFORE_MAIN:]
        return [e for _, e in sorted(picked, key=lambda x: x[0])]


# ---------------------------------------------------------------- profile & glossary

def _norm(s: str) -> str:
    """Compare terms without Hebrew vowel points, cantillation, punctuation or case."""
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if not ("֑" <= c <= "ׇ") and unicodedata.category(c)[0] != "M")
    return re.sub(r"[\W_]+", " ", s).strip().lower()


def load_glossary(work: Path) -> list[dict]:
    p = work / "glossary.json"
    data = read_json(p)
    if data is None:
        if p.exists():
            print("work/glossary.json could not be read (cut short?); going on without it", flush=True)
        return []
    return data.get("terms", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])


def save_glossary(work: Path, terms: list[dict]) -> None:
    write_json(work / "glossary.json", {"terms": terms})


# Hebrew writes "and", "the", "in", "to", "from", "that", "as" as letters
# joined to the front of the word: ו ה ב ל מ ש כ, and several together in a
# fixed order (ובבית, שבספר, ומהתורה, וכשהמלך). A glossary term is looked for
# under such a front as well, so "רמב״ם" is found in "להרמב״ם".
_HEB = re.compile(r"[א-ת]")


def _prefixes() -> tuple[str, ...]:
    out = {a + b + c + d for a in ("", "ו") for b in ("", "ש", "כש", "לכש")
           for c in ("", "ב", "כ", "ל", "מ") for d in ("", "ה")}
    out.discard("")
    return tuple(sorted(out, key=lambda x: (len(x), x)))


PREFIXES = _prefixes()


def strip_prefix(word: str, least: int = 2) -> list[str]:
    """The word without each front it may carry (not the word itself): what
    is left must be Hebrew and at least `least` letters long."""
    if not word or not _HEB.match(word):
        return []
    out = []
    for pre in PREFIXES:
        rest = word[len(pre):]
        if word.startswith(pre) and len(rest) >= least and _HEB.fullmatch(rest[0]) and rest not in out:
            out.append(rest)
    return out


def _key_forms(key: str, least: int) -> list[str]:
    """A normalised term with the front of its first word taken off."""
    first, _, rest = key.partition(" ")
    return [(f + " " + rest).strip() for f in strip_prefix(first, least)]


def target_forms(target: str) -> list[str]:
    """The ways a glossary rendering may stand in a translation, normalised:
    "Rambam (Maimonides)" -> rambam; "tzaddik / righteous man" -> either;
    a leading "the" does not count."""
    out = []
    for alt in re.split(r"\s*(?:/|;|\bor\b)\s*", re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", target or "")):
        k = re.sub(r"^(?:the|a|an) ", "", _norm(alt))
        if k and k not in out:
            out.append(k)
    return out


def same_rendering(a: str, b: str) -> bool:
    fa, fb = target_forms(a), target_forms(b)
    return bool(fa and fb and (set(fa) & set(fb)))


def rendered(target: str, translation: str) -> bool:
    """Is the glossary's rendering in this translation? Words are matched
    from their start, so "tzaddik" is found in "tzaddikim" and "mitzvah"
    in "mitzvah's"; a rendering of two words in "kohen gadol's"."""
    text = " " + _norm(translation) + " "
    for form in target_forms(target):
        if " " + form in text:
            return True
        if form.endswith("ah") and " " + form[:-2] + "o" in text:      # mitzvah: mitzvot, mitzvos
            return True
        if form.endswith("y") and " " + form[:-1] + "ies" in text:
            return True
    return False


def merge_terms(terms: list[dict], new: list, page: str, fixed: list[dict] = (), other: list | None = None) -> int:
    """Add the model's new terms; returns how many were new. A term already
    in the glossary (or in the fixed glossary of the translation type and
    the book's chosen glossaries) keeps its rendering, so the book stays
    consistent. A term that is one already there with a prefix letter in
    front (הרמב״ם when רמב״ם is there) is not new either.

    When the model reports a term the book's glossary has with ANOTHER
    rendering, the glossary still stands, but the other rendering is noted
    on the entry ("variants": {rendering: {"n", "first", "last"}}) for a
    person to see (terms.conflicts); `other` gets the entries so marked."""
    have = {_norm(t["source"]) for t in [*fixed, *terms]}
    own = {_norm(t["source"]): t for t in terms if isinstance(t, dict) and t.get("source")}
    n = 0
    for t in new or []:
        if not isinstance(t, dict) or not t.get("source") or not t.get("target"):
            continue
        k = _norm(t["source"])
        # three letters must be left: "משה" is not "שה" with a prefix
        forms = [k, *_key_forms(k, 3)] if k else []
        if not k or any(f in have for f in forms):
            was = next((own[f] for f in forms if f in own), None)
            tgt = " ".join(str(t["target"]).split())
            if was is not None and was.get("by") == "gloss":
                # a word known only from a gloss in the text (glosses.py) is now a term the translator chose
                was.update(target=tgt, note=t.get("note") or was.get("note", ""))
                del was["by"]
                n += 1
                continue
            if was is not None and not same_rendering(was.get("target", ""), tgt):
                v = was.setdefault("variants", {}).setdefault(tgt, {"n": 0, "first": page})
                v["n"] += 1
                v["last"] = page
                if other is not None:
                    other.append(was)
            continue
        terms.append({"source": t["source"], "target": t["target"], "note": t.get("note", ""), "first": page})
        have.add(k)
        own[k] = terms[-1]
        n += 1
    return n


def terms_in(terms: list[dict], text: str) -> list[tuple[dict, bool]]:
    """(entry, found as written) for the glossary entries whose term occurs
    in the text: as whole words (True), or only with Hebrew prefix letters
    joined to its first word (False). Terms found as written come first."""
    toks = _norm(text).split()
    exact: dict[str, list[int]] = {}
    loose: dict[str, list[int]] = {}
    for i, w in enumerate(toks):
        exact.setdefault(w, []).append(i)
        for f in strip_prefix(w):
            loose.setdefault(f, []).append(i)

    def found(words, index):
        return any(toks[i + 1:i + len(words)] == words[1:] for i in index.get(words[0], ()))

    hits, late, seen = [], [], set()
    for x in terms:
        if not isinstance(x, dict) or not x.get("source"):
            continue
        k = _norm(x["source"])
        if not k or k in seen:  # the first entry for a term wins
            continue
        words = k.split()
        if found(words, exact):
            seen.add(k)
            hits.append((x, True))
        elif found(words, loose):
            seen.add(k)
            late.append((x, False))
    return hits + late


def relevant_terms(terms: list[dict], text: str) -> list[dict]:
    """Glossary entries whose term occurs in the text being translated: as
    whole words, or with Hebrew prefix letters joined to its first word.
    Terms found as written come first. A word that is in the list only
    because the text once glossed it (by "gloss": glosses.py) is not a
    rendering to follow and is not sent here."""
    hits = [x for x, _ in terms_in([t for t in terms if not (isinstance(t, dict) and t.get("by") == "gloss")], text)]
    return [{k: v for k, v in x.items() if k in ("source", "target", "note") and v} for x in hits[:GLOSSARY_MAX]]


def default_conventions(style, src: str, tgt: str) -> dict:
    """The conventions a new book starts with (prompt.CONVENTIONS): for a
    book in Hebrew letters going into English, under a translation type that
    does not fix them itself (shiurim does: its house style is the convention)."""
    conv = getattr(style, "conventions", None)
    if not conv or tgt != "English" or chk.script_of_language(src) != "hebrew":
        return {}
    return dict(conv)


def book_conventions(work: Path, style=None, src: str = "", tgt: str = "") -> dict:
    """The book's choices as they stand (book.json "conventions"), or the
    ones a new book of this type would start with."""
    prof = read_json(work / "book.json", {})
    conv = prof.get("conventions") if isinstance(prof, dict) else None
    if isinstance(conv, dict):
        return with_places(conv)
    started = any((work / "translations").glob("*.json")) if (work / "translations").is_dir() else False
    return {} if started or style is None else default_conventions(style, src, tgt)


def save_conventions(work: Path, conv: dict) -> dict:
    """Write the book's choices into book.json (the rest of it is kept; a
    book with no book.json yet gets its profile at the first translation).
    An empty choice takes the key out."""
    bp = work / "book.json"
    prof = read_json(bp, {})
    prof = prof if isinstance(prof, dict) else {}
    conv = {k: v for k, v in conv.items() if v not in (None, "")}
    if conv:
        prof["conventions"] = conv
    else:
        prof.pop("conventions", None)
    work.mkdir(parents=True, exist_ok=True)
    write_json(bp, prof)
    return conv


def book_profile(work: Path, p, pages, src: str, tgt: str, notes: str = "", complete=None, style=None) -> dict:
    """work/book.json, written once from the opening pages' text when missing.
    Edit it freely: it is sent with every request. "conventions" (how the
    Divine name and names are written, Torah terms, pronunciation, added
    references: prompt.CONVENTIONS) get their defaults when the book has no
    translated page yet, so a book under way does not change its ways."""
    bp = work / "book.json"
    started = any((work / "translations").glob("*.json")) if (work / "translations").is_dir() else False
    chosen = None
    if bp.exists():
        prof = json.loads(bp.read_text(encoding="utf-8"))
        if set(prof) == {"conventions"} and not started:
            chosen = prof["conventions"]  # chosen in the app before the first translation: the profile is still to make
    if bp.exists() and chosen is None:
        conv = default_conventions(style, src, tgt) if style is not None and not started else {}
        if conv and "conventions" not in prof:
            prof["conventions"] = conv
            write_json(bp, prof)
    else:
        sample, n = [], 0
        for _, lay in pages:
            for para in lay["paragraphs"]:
                t = para_text(lay, para)
                if t:
                    sample.append(t)
                    n += len(t)
            if n > 8000:
                break
        prof = {}
        if sample and hasattr(p, "complete") and type(p).__name__ != "ManualProvider":
            try:
                prof = parse_json_object((complete or p.complete)(PROFILE_SYSTEM.format(src=src, tgt=tgt),
                                                                 "\n\n".join(sample)[:12000]))
            except Exception as e:  # the translation can go on without it
                print("book profile not made:", e)
        prof.setdefault("source_language", src)
        prof.setdefault("target_language", tgt)
        if chosen is not None:
            prof["conventions"] = chosen
        conv = default_conventions(style, src, tgt) if style is not None else {}
        if conv and not started:
            prof.setdefault("conventions", conv)
        write_json(bp, prof)
    if notes and notes not in prof.get("notes_from_user", ""):
        prof["notes_from_user"] = (prof.get("notes_from_user", "") + "\n" + notes).strip()
        write_json(bp, prof)
    return prof


# ---------------------------------------------------------------- writing back

def _weight(seg) -> float:
    """Room in a segment: total length of its lines (what the text filled)."""
    return float(sum(max(1, l["bbox"][2] - l["bbox"][0]) for l in seg["lines"])) or 1.0


# A paragraph's translation is shared out over the boxes the paragraph is
# printed in (the columns and pages it runs over). The cut between two boxes
# is put at the end of a sentence when one is near the place the boxes' room
# asks for, else at the end of a clause, else between two words; never
# inside a short **bold** run or a bracket, nor between a word and its note
# marker, so that what a reader sees beside a box is whole sentences.
_CUT_SENTENCE = re.compile(r"[.?!:׃…][\"'”’)\]*_]*$")
_CUT_CLAUSE = re.compile(r"[,;—–][\"'”’)\]*_]*$")
_MARKER_WORD = re.compile(r"^\[\^[^\]\s\[]{1,6}\]")
_ABBREV = re.compile(r"(?:^|[\s(\[])(?:R|Rav|Dr|Mr|Mrs|St|vs|cf|e\.g|i\.e|ibid|ch|vol|no|p|pp|v|vv)\.$", re.I)
SHORT_RUN = 90        # a bold run or a bracket up to this long is never cut
MARKUP = ("**", "__")


def _no_cut(words: list[str]) -> set[int]:
    """Gaps (k: between words k-1 and k) where no cut may fall."""
    bad = set()
    for mark in MARKUP:              # inside a short bold / underlined run
        open_at = None
        for k, w in enumerate(words):
            for _ in range(w.count(mark)):
                if open_at is None:
                    open_at = k
                else:
                    if sum(len(x) + 1 for x in words[open_at:k + 1]) <= SHORT_RUN:
                        bad.update(range(open_at + 1, k + 1))
                    open_at = None
    depth, open_at = 0, None         # inside a short bracket (a reference)
    for k, w in enumerate(words):
        for c in w:
            if c in "([":
                if depth == 0:
                    open_at = k
                depth += 1
            elif c in ")]" and depth:
                depth -= 1
                if depth == 0 and open_at is not None:
                    if sum(len(x) + 1 for x in words[open_at:k + 1]) <= SHORT_RUN:
                        bad.update(range(open_at + 1, k + 1))
                    open_at = None
    for k in range(1, len(words)):   # a note marker stays with the word before it, [^x]: with its note
        if _MARKER_WORD.match(words[k]) and not words[k].endswith(":"):
            bad.add(k)
        if _MARKER_WORD.match(words[k - 1]) and words[k - 1].endswith(":"):
            bad.add(k)
    return bad


def _cut_kind(words: list[str], k: int) -> int:
    """What ends before gap k: 2 a sentence, 1 a clause, 0 neither."""
    j = k - 1
    while j > 0 and _MARKER_WORD.match(words[j]) and not words[j].endswith(":"):
        j -= 1                       # "word.[^3]" and "word. [^3]": the marker follows the full stop
    w = _MARKER_WORD.sub("", words[j]) if j != k - 1 else words[j]
    w = re.sub(r"(\[\^[^\]\s\[]{1,6}\])+$", "", w) or w
    if _CUT_SENTENCE.search(w):
        if w.endswith(":") and k < len(words) and _MARKER_WORD.match(words[k - 1]) is None and len(w) <= 1:
            return 0
        return 0 if _ABBREV.search(w) else 2
    return 1 if _CUT_CLAUSE.search(w) else 0


def split_boxes(text: str, weights: list[float]) -> list[str]:
    """Share one paragraph's translation among the boxes it is set in. Each
    box gets about its share of the text (weights: the boxes' room), but a
    cut is moved to the end of a sentence when one lies within reach (about
    a third of the smaller of the two boxes, and both stay within about a third
    of their share), else to the end of a clause (a fifth), else it falls
    between the two words nearest the share.
    **bold** and __underline__ that run over a cut are closed and opened
    again, so every box is right on its own."""
    if len(weights) <= 1:
        return [text]
    words = text.split(" ")
    if len(words) < 2:
        return [text] + [""] * (len(weights) - 1)
    total = sum(weights) or 1.0
    n = len(text)
    pos = [0]
    for w in words:
        pos.append(pos[-1] + len(w) + 1)
    bad = _no_cut(words)
    kinds = {k: _cut_kind(words, k) for k in range(1, len(words)) if k not in bad}
    cuts, start, acc = [], 0, 0.0
    for i, wt in enumerate(weights[:-1]):
        acc += wt
        target = n * acc / total
        small = n * min(wt, weights[i + 1]) / total
        reach = {2: 0.3 * small + 12, 1: 0.18 * small + 6, 0: float("inf")}
        room = n * wt / total                   # what this box would hold by its share
        left = len(weights) - 1 - (i + 1)       # cuts still to come: leave them a word each
        best, best_score = None, None
        for k in range(start + 1, len(words) - left):
            kind = kinds.get(k)
            if kind is None:
                continue
            d = abs(pos[k] - target)
            got = pos[k] - pos[start]
            nxt = n * (acc + weights[i + 1]) / total - pos[k]     # what is left for the next box
            nroom = n * weights[i + 1] / total
            if d > reach[kind] or not 0.65 * room - 8 <= got <= 1.35 * room + 8 \
                    or not 0.65 * nroom - 8 <= nxt <= 1.35 * nroom + 8:
                kind = 0                         # too far from the box's share: no better than any word gap
            score = (-kind, d)
            # a sentence end in reach wins over a clause end, a clause end over a word gap; then the nearest
            if best_score is None or score < best_score:
                best, best_score = k, score
        if best is None:                         # every gap is barred (one long bold run): cut by share after all
            best = min(len(words) - left - 1, max(start + 1, min(range(start + 1, len(words)),
                                                                  key=lambda k: abs(pos[k] - target), default=start + 1)))
            best = max(best, min(start + 1, len(words)))
        cuts.append(best)
        start = best
    pieces, a = [], 0
    for k in cuts:
        pieces.append(" ".join(words[a:k]))
        a = k
    pieces.append(" ".join(words[a:]))
    out, carry = [], []
    for piece in pieces:                         # markup balanced in every box
        piece = "".join(carry) + piece
        carry = []
        for m in MARKUP:
            if piece.count(m) % 2:
                piece = piece + m
                carry.append(m)
        out.append(piece.strip())
    return out


def _tr_path(work: Path, stem: str) -> Path:
    return work / "translations" / f"{stem}.json"


def _load_tr(work: Path, stem: str) -> dict:
    data = read_json(_tr_path(work, stem), {})
    return data if isinstance(data, dict) else {}


def is_done(work: Path, stem: str) -> bool:
    """A page file that cannot be read (cut short by a crash) counts as not
    translated yet: the page is simply translated again."""
    data = read_json(_tr_path(work, stem))
    return isinstance(data, dict) and not data.get("_partial")


# ---------------------------------------------------------------- requests in chunks

LOCAL_CHUNK = 2500    # local models: smaller requests translate better
SENTENCE_END = re.compile(r"(?<=[.:?!׃])\s+")


def chunk_budget(style, provider: str, chunk_chars: int | None = None) -> int:
    """Source characters per request. A request holds whole paragraphs up to
    this size (one paragraph longer than this goes in parts, cut at sentence
    ends), so the model translates a few paragraphs with full attention and
    a cut-off or dropped answer costs little to ask again."""
    if chunk_chars:
        return max(500, int(chunk_chars))
    from .providers.llm import BACKENDS
    b = BACKENDS.get(provider)
    return min(style.chunk_chars, LOCAL_CHUNK) if b is not None and b.local else style.chunk_chars


def split_parts(text: str, budget: int) -> list[str]:
    """A paragraph longer than the budget, cut at sentence ends (or, failing
    that, between words) into parts of about the budget."""
    if len(text) <= budget:
        return [text]
    pieces = [s for s in SENTENCE_END.split(text) if s]
    out, cur = [], ""
    for s in pieces:
        while len(s) > budget:  # one huge sentence: cut between words
            cut = s.rfind(" ", 0, budget)
            cut = cut if cut > budget // 3 else budget
            if cur:
                out.append(cur)
                cur = ""
            out.append(s[:cut].strip())
            s = s[cut:].strip()
        if cur and len(cur) + 1 + len(s) > budget:
            out.append(cur)
            cur = s
        else:
            cur = (cur + " " + s).strip()
    if cur:
        out.append(cur)
    return out


def make_chunks(items: list[dict], budget: int) -> list[list[dict]]:
    """Group a page's paragraphs into requests of at most `budget` source
    characters, never cutting a paragraph (long ones are already in parts).
    "keep" paragraphs ride along with the paragraphs next to them."""
    chunks, cur, n = [], [], 0
    for it in items:
        size = len(it["text"])
        if cur and n + size > budget and any(not c.get("keep") for c in cur):
            chunks.append(cur)
            cur, n = [], 0
        cur.append(it)
        n += size
    if cur:
        if chunks and all(c.get("keep") for c in cur):
            chunks[-1] += cur  # trailing kept text: context for the last request
        else:
            chunks.append(cur)
    return chunks


def _state(work: Path, style_id: str) -> dict:
    p = work / "style_state.json"
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    if st.get("style") != style_id:
        st = {"style": style_id, "glossed": []}
    return st


def _note_glosses(state: dict, style, texts) -> None:
    """Established terms that have now appeared in the translation: from here
    on they are written bare ("already_glossed")."""
    blob = " ".join(texts)
    for term in style.first_glosses:
        if term not in state["glossed"] and re.search(r"\b" + re.escape(term) + r"\b", blob, re.I):
            state["glossed"].append(term)


def _apply_changes(got: dict, changes) -> int:
    """Audit corrections: 'old' must occur exactly once in that paragraph."""
    n = 0
    for c in changes or []:
        if not isinstance(c, dict):
            continue
        pid, old, new = c.get("id"), c.get("old"), c.get("new")
        cur = got.get(pid)
        if not isinstance(cur, str) or not isinstance(old, str) or not isinstance(new, str) or not old:
            continue
        if cur.count(old) == 1:
            got[pid] = cur.replace(old, new)
            n += 1
    return n


# ---------------------------------------------------------------- answers on disk

def request_hash(system: str, items: list[dict]) -> str:
    """Names what a request asks for: the instructions and the paragraphs
    (ids and text) to translate. Context, glossary and profile are left out:
    they may grow without making an answer wrong."""
    blob = json.dumps([system, [[i["id"], i["text"]] for i in items]], ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _hash_file(work: Path, name: str) -> Path:
    return work / "requests" / f"{name}.hash"


def stored_answer(work: Path, name: str, want: str) -> str | None:
    """The text of work/answers/<name>.json when it answers the request with
    hash `want`. An answer says which request it is for in "request_hash",
    or, written by hand, is for the request that was waiting when it came
    (work/requests/<name>.hash). An answer for another request (the page was
    read again, or its paragraphs changed) is not used: it is moved to
    work/answers/stale/ and the request is asked again."""
    a = work / "answers" / f"{name}.json"
    hf = _hash_file(work, name)
    try:
        text = a.read_text(encoding="utf-8")
    except OSError:
        hf.parent.mkdir(parents=True, exist_ok=True)
        write_text(hf, want)  # the request now waiting for an answer
        return None
    known = None
    try:
        obj = json.loads(text)
        known = obj.get("request_hash") if isinstance(obj, dict) else None
    except ValueError:
        pass
    if not known and hf.exists():
        known = hf.read_text(encoding="utf-8").strip()
    if known and known != want:
        stale = a.parent / "stale"
        stale.mkdir(exist_ok=True)
        os.replace(a, stale / a.name)
        write_text(hf, want)
        print(f"  {name}: the stored answer was written for other text; not used (moved to work/answers/stale)",
              flush=True)
        return None
    if not known:  # an answer from before requests were named: taken, and tied to this request from now on
        hf.parent.mkdir(parents=True, exist_ok=True)
        write_text(hf, want)
    return text


def save_answer(work: Path, name: str, got: dict, h: str) -> None:
    """An API back-end's finished answer for one request, with its request's hash."""
    d = work / "answers"
    d.mkdir(parents=True, exist_ok=True)
    write_json(d / f"{name}.json", {"translations": got, "request_hash": h, "kept_by": "translate"})


def forget_answer(work: Path, name: str) -> None:
    """Drop an answer save_answer kept (never one a person or a chat app wrote)."""
    a = work / "answers" / f"{name}.json"
    try:
        if json.loads(a.read_text(encoding="utf-8")).get("kept_by") != "translate":
            return
    except (OSError, ValueError, AttributeError):
        return
    # Windows: a file just written can be held for a moment (a virus scanner
    # reading it); a kept answer left behind would be used again instead of
    # asking, so try a few times
    import time
    for attempt in range(6):
        try:
            a.unlink(missing_ok=True)
            _hash_file(work, name).unlink(missing_ok=True)
            return
        except PermissionError:
            time.sleep(0.1 * (attempt + 1))
        except OSError:
            return


def forget_page_answers(work: Path, stem: str) -> None:
    """Drop every answer save_answer kept for one page (its requests are
    named <stem> and <stem>~N), so translating the page again asks again."""
    d = work / "answers"
    if not d.is_dir():
        return
    for a in d.glob(f"{stem}*.json"):
        if a.stem == stem or a.stem.startswith(stem + "~"):
            forget_answer(work, a.stem)


_sleep = None  # tests put a fake here; None: time.sleep


# ---------------------------------------------------------------- main loop

def translate(work: Path, provider: str = "anthropic", src: str | None = None, tgt: str = "Hebrew",
              notes: str = "", style: str | None = None, glossaries=(), chunk_chars: int | None = None,
              edit_pass: bool = False, audit_pass: bool = False, progress=None, only=None,
              only_paras: dict | None = None, also=(), instructions: str = "", **kw) -> list[str]:
    """Translate every page that has no finished translation yet, in book
    order. Returns the pages still missing (e.g. with the manual provider,
    the page whose answer is awaited and everything after it).

    also: the book's other languages ("Yiddish", "English" ...): the model
    is told the book has passages in them, to translate them too.
    style: translation type (styles.STYLES); glossaries: optional per-book
    glossaries (styles.packs); chunk_chars: source characters per request
    (default: the type's size, smaller for local models); edit_pass /
    audit_pass: a second request per chunk that edits the draft against the
    source / checks it and applies minimal corrections (API back-ends);
    audit_pass="flagged": the checker reads only the paragraphs the free
    check (check.py) still doubts after asking for them again.
    instructions: what the reader wants of the translation's style and
    language, in their own words (the app's and the book's: jobs.py); sent
    with every request, to the translator, the editor and the checker
    (prompt.with_instructions).

    Every translated paragraph is checked for free (length against the
    source, numbers, references, note markers, text left untranslated). One
    that looks wrong is asked for once more; what still looks wrong is
    listed in work/audit/flags.json.

    progress(pages done, pages in the book, note): called before each page
    and each request, and every second while waiting for a busy service. If
    it raises (errors.Stopped: the person pressed Stop), translating stops
    there: finished pages are written, and the finished requests of the
    page under way are kept on disk and used when translating goes on.
    only: page names; other pages without a translation are left for later
    (a page translated again from the app's "Paragraphs to look at").
    only_paras: {page: paragraph ids}: of these translated pages only these
    paragraphs are translated again (after a term of the word list was
    changed: terms.retranslate); every other paragraph of the page keeps
    its translation and its flags. A paragraph that is the rest of one from
    the page before is asked for under that page and paragraph."""
    from . import styles
    from .styles import packs
    sty = styles.get(style)
    pages = load_pages(work)
    if not pages:
        return []
    src = src or kw.pop("source", None) or pages[0][1].get("source") or "English"
    tgt = sty.target or kw.pop("target", None) or tgt
    kw.pop("target", None)
    if provider == "manual":
        kw = {"work": work}
    else:
        kw.pop("tgt", None)
        kw.pop("src", None)
    p = get_provider(provider, **kw)
    manual = provider == "manual"
    (work / "translations").mkdir(parents=True, exist_ok=True)
    nxt_marker = work / "requests" / "next.json"
    if manual and nxt_marker.exists():
        nxt_marker.unlink()
    links = load_links(work, pages)
    # note markers and the notes they call, over the whole book (work/notes.json);
    # the model gets each marker as [^x] and has to give it back
    book_notes = nt.Book(pages, links)
    book_notes.write(work)
    byname = {stem: lay for stem, lay in pages}
    pmap = {(stem, para["id"]): para for stem, lay in pages for para in lay["paragraphs"]}
    continued = set(links.values())  # paragraphs that are the rest of one before

    def call(system, user) -> str:
        """One request to an API back-end; waits and asks again while the
        service is busy or the network is down (providers/retry.py)."""
        return retry.with_retries(lambda: p.complete(system, user), sleep=_sleep or (wait if progress else None))

    at = [0]  # pages done so far, for progress

    def tick(note: str = "") -> None:
        if progress:
            progress(at[0], len(pages), note)

    def wait(seconds: float) -> None:
        """A wait for a busy service that Stop can end."""
        import time
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            tick("waiting for the translation service")
            time.sleep(min(1.0, left))

    profile = book_profile(work, p, pages, src, tgt, notes, complete=call, style=sty)
    pack_terms, rules = packs.load(glossaries)
    book_ctx = dict(profile, house_rules=rules) if rules else dict(profile)
    conv = profile.get("conventions")  # the book's choices; sent as whole sentences
    if conv:
        book_ctx["conventions"] = conventions_text(conv)
    conv = conv if isinstance(conv, dict) else None
    fixed = list(pack_terms) + list(sty.glossary)  # a book's own glossary wins over the type's
    terms = load_glossary(work)
    budget = chunk_budget(sty, provider, chunk_chars)
    state = _state(work, sty.id)
    other = also_note(src, tgt, also)
    sys_prompt = with_instructions(sty.system(src, tgt) + other, instructions)
    editor_prompt = with_instructions(sty.editor_system(src, tgt) + other, instructions)
    audit_prompt = with_instructions(sty.audit_system(src, tgt), instructions, checker=True)
    # glosses the translation gives ("asmachta (a scriptural support)") are kept in the word list, so a
    # word is glossed once in the book (glosses.py); a type with its own fixed glosses does that itself
    collect_glosses = tgt == "English" and not sty.first_glosses
    page_now = [""]
    before = Before()
    vocab = chk.vocabulary(())    # the words of the book's translation so far: tells a garbled word from a rare one
    from . import guesses
    guessed = guesses.all_groups(work)   # AI guesses at spots too poor to read, in {braces} (guesses.py)

    def with_guesses(pl: dict, text: str) -> dict:
        """The AI guesses that stand in TEXT, with the rule for them: said in the request itself, so
        the instructions of books without guesses stay as they were measured."""
        g = guesses.found(guessed, text)
        if g:
            pl["ai_guesses"] = {"words": g, "rule": guesses.RULE}
        return pl
    if only_paras:
        only_paras = {st: set(ps) for st, ps in only_paras.items() if ps and is_done(work, st)}
        only = set(only or ()) | set(only_paras)
    missing = []
    failed: dict[str, str] = {}  # item id -> why no translation could be had (this page)

    def chain(stem, pid):
        """The paragraph and its continuations: [(stem, pid), ...]."""
        out = [(stem, pid)]
        while f"{out[-1][0]}/{out[-1][1]}" in links:
            s, q = links[f"{out[-1][0]}/{out[-1][1]}"].split("/")
            out.append((s, q))
        return out

    def payload(items, after, note=""):
        text = " ".join(i["text"] for i in items)
        pl = {"book": book_ctx, "glossary": relevant_terms(fixed + terms, text)}
        if sty.first_glosses:
            pl["already_glossed"] = list(state["glossed"])
        elif collect_glosses:
            glossed = glosses.already(terms, text, page_now[0])
            if glossed:     # said in the request itself: the instructions stay as they were measured
                pl["glossed_earlier"] = {"words": glossed, "rule": glosses.RULE}
        pl.update(before=before.of(i["_stream"] for i in items if not i.get("keep")),
                  paragraphs=[{k: v for k, v in i.items() if not k.startswith("_")} for i in items],
                  after=after)
        if note:
            pl["note"] = note
        return with_guesses(pl, " ".join(i["text"] for i in items if not i.get("keep")))

    def ask(items, after, stem, retry=True, note="") -> dict:
        """API back-ends: translations of these items by id. A reply that is
        cut off or not JSON is asked again in two halves; ids the model left
        out are asked again once on their own."""
        try:
            ans = parse_json_object(call(sys_prompt, request_text(payload(items, after, note))))
        except (ValueError, RuntimeError) as e:
            todo = [i for i in items if not i.get("keep")]
            if len(todo) <= 1:
                # one paragraph that cannot be had (declined, blocked, cut off
                # even alone) is left out and listed; the book goes on
                for i in todo:
                    failed[i["id"]] = str(e) or type(e).__name__
                    print(f"  {stem}: {i['id']} could not be translated ({e}); left out and listed in "
                          "work/audit/flags.json", flush=True)
                return {}
            print(f"  {stem}: {e}; asking again in smaller pieces", flush=True)
            h = len(items) // 2
            got = ask(items[:h], [{"role": i["role"], "text": i["text"][:AFTER_CHARS]} for i in items[h:h + 2]]
                      + after, stem, retry)
            got.update(ask(items[h:], after, stem, retry))
            return got
        got, new_terms = reply_parts(ans)
        got = {k: v for k, v in got.items() if k in {i["id"] for i in items}}
        other: list = []
        if merge_terms(terms, new_terms, stem.split("~")[0], fixed, other) or other:
            save_glossary(work, terms)
        lost = [i for i in items if not i.get("keep") and i["id"] not in got]
        if lost and retry:
            print(f"  {stem}: {len(lost)} paragraphs did not come back; asking for them again", flush=True)
            got.update(ask(lost, after, stem, retry=False))
        return got

    def why_of(i, text) -> list[str]:
        """What the free check finds wrong (check.py), and the terms a
        person set in the word list that this translation does not follow."""
        from . import terms as _terms
        return chk.check(i["text"], text, tgt, conv, vocab) + guesses.check(i["text"], text, guessed) + [
            _terms.reason(t) for t in _terms.not_followed(terms, nt.strip(i["text"]), text)]

    def looks_wrong(items, got) -> dict[str, list[str]]:
        """item id -> what the free check found; nothing: fine."""
        out = {}
        for i in items:
            if not i.get("keep") and i["id"] in got:
                why = why_of(i, got[i["id"]])
                if why:
                    out[i["id"]] = why
        return out

    def ask_again_flagged(items, after, got, name) -> None:
        """A paragraph whose translation looks incomplete is asked for once
        more, on its own, with what looked wrong; the new answer is taken
        when the check finds less wrong with it."""
        wrong = looks_wrong(items, got)
        for i in items:
            why = wrong.get(i["id"])
            if not why:
                continue
            print(f"  {name}: {i['id']} looks incomplete ({why[0]}); asking for it again", flush=True)
            note = ("A first translation of this paragraph was checked by a program and looked wrong: "
                    + "; ".join(why) + ". Translate the whole paragraph again, leaving nothing out.")
            try:
                new = ask([i], after, name, retry=False, note=note).get(i["id"])
            except (ValueError, RuntimeError) as e:
                print(f"  {name}: {i['id']}: {e}", flush=True)
                continue
            if isinstance(new, str) and len(why_of(i, new)) < len(why):
                got[i["id"]] = new

    def mend_markers(items, got) -> dict[str, list[str]]:
        """Note markers that are still wrong after asking again are put
        right by the program where it can (notes.repair); what it did is
        returned by item id, for flags.json."""
        out = {}
        for i in items:
            if i.get("keep") or not isinstance(got.get(i["id"]), str):
                continue
            if "[^" not in i["text"] and "[^" not in got[i["id"]]:
                continue
            got[i["id"]], done = nt.repair(i["text"], got[i["id"]])
            if done:
                out[i["id"]] = done
        return out

    def note_flags(items, got, mended=None) -> None:
        """What still looks wrong goes to work/audit/flags.json, by paragraph."""
        for i in items:
            if i.get("keep"):
                continue
            if mended and mended.get(i["id"]):
                where = f"part {i['part']}: " if "part" in i else ""
                page_flags.setdefault(i["_pid"], []).extend(where + w for w in mended[i["id"]])
            if i["id"] not in got:
                why = ["not translated: " + failed.get(i["id"], "the model left it out")]
            else:
                why = chk.check(i["text"], got[i["id"]], tgt, conv, vocab) + guesses.check(i["text"], got[i["id"]],
                                                                                            guessed)
            if why:
                where = f"part {i['part']}: " if "part" in i else ""
                page_flags.setdefault(i["_pid"], []).extend(where + w for w in why)

    def second_passes(items, after, got, name):
        todo = [i for i in items if not i.get("keep") and i["id"] in got]
        if not todo:
            return
        if edit_pass:
            pl = payload(items, after)
            pl["draft"] = {i["id"]: got[i["id"]] for i in todo}
            try:
                ans = parse_json_object(call(editor_prompt, request_text(pl)))
                ed = ans.get("translations", {}) if isinstance(ans, dict) else {}
                n = 0
                for i in todo:
                    v = ed.get(i["id"])
                    if isinstance(v, str) and v.strip() and v != got[i["id"]]:
                        got[i["id"]] = v
                        n += 1
                print(f"  {name}: editor changed {n} of {len(todo)} paragraphs", flush=True)
            except Exception as e:  # noqa: BLE001 - the draft stands
                print(f"  {name}: editor pass skipped ({e})", flush=True)
        if audit_pass == "flagged":  # the checker reads only what the free check doubts
            wrong = looks_wrong(todo, got)
            todo = [i for i in todo if i["id"] in wrong]
        if audit_pass and todo:
            pl = {"book": book_ctx, "glossary": relevant_terms(fixed + terms, " ".join(i["text"] for i in todo)),
                  "review": [{"id": i["id"], "source": i["text"], "english": got[i["id"]]} for i in todo],
                  "context_only": before.of(i["_stream"] for i in todo)[-2:]}
            with_guesses(pl, " ".join(i["text"] for i in todo))
            try:
                ans = parse_json_object(call(audit_prompt, request_text(pl)))
                n = _apply_changes(got, ans.get("changes"))
                adir = work / "audit"
                adir.mkdir(exist_ok=True)
                write_json(adir / f"{name}.json", ans)
                amb = len(ans.get("ambiguities") or [])
                print(f"  {name}: checker made {n} corrections" + (f", noted {amb} doubts (work/audit)" if amb else ""),
                      flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"  {name}: check skipped ({e})", flush=True)

    for k, (stem, lay) in enumerate(pages):
        sel = (only_paras or {}).get(stem)       # only these paragraphs of a translated page, or None
        if is_done(work, stem):
            # context for the next page: this page's last translated paragraphs
            pj = work / "translations" / f"{stem}.paras.json"
            done = read_json(pj)
            if isinstance(done, dict):
                vocab.update(chk.vocabulary(v for q, v in done.items() if isinstance(v, str)
                                            and not (sel and q in sel)))
                first = next((i for i, para in enumerate(lay["paragraphs"]) if sel and para["id"] in sel), None)
                for i, para in enumerate(lay["paragraphs"]):
                    if first is not None and i >= first:
                        break       # what comes after a paragraph asked for again is not "before" it
                    if para["id"] in done and done[para["id"]]:
                        before.add(stream_key(lay, para), role_of(lay, para), para_text(lay, para), done[para["id"]])
            if not sel:
                continue
        if missing and (only is None or stem not in only):
            # translate in order: a later page needs the earlier ones as context
            missing.append(stem)
            continue
        if only is not None and stem not in only:
            missing.append(stem)
            continue
        at[0] = k
        page_now[0] = stem
        tick(stem)
        units, items = [], []
        for para in lay["paragraphs"]:
            if f"{stem}/{para['id']}" in continued:
                continue  # its translation came with the page before
            if sel is not None and para["id"] not in sel:
                continue  # keeps the translation it has
            kind = para_kind(lay, para)
            if kind == "skip":
                continue
            ch = chain(stem, para["id"])
            text = " ".join(book_notes.para_text(s, byname[s], pmap[(s, q)]) for s, q in ch).strip()
            if not text:
                continue
            base = {"role": role_of(lay, para), "_stream": stream_key(lay, para)}
            if len(ch) > 1:
                base["runs_onto_next_page"] = True
            lang = para_lang(para, src)
            if lang and kind != "keep":
                base["lang"] = lang         # a stretch of Aramaic or Yiddish in a Hebrew book: the model is told
            if kind == "keep":
                items.append({"id": para["id"], **base, "text": text, "keep": True, "_pid": para["id"]})
                continue
            parts = split_parts(text, budget)
            for j, part in enumerate(parts):
                it = {"id": para["id"] if len(parts) == 1 else f"{para['id']}~{j + 1}", **base, "text": part,
                      "_pid": para["id"]}
                if len(parts) > 1:
                    it["part"] = f"{j + 1} of {len(parts)}"
                items.append(it)
            units.append((para["id"], ch))
        if not units and sel is not None:
            continue
        if not units:
            kept = {k2: v for k2, v in _load_tr(work, stem).items() if k2 != "_partial"}
            write_json(_tr_path(work, stem), kept)
            continue
        next_after = []
        if k + 1 < len(pages):
            nstem, nlay = pages[k + 1]
            n = 0
            for para in nlay["paragraphs"]:
                if f"{nstem}/{para['id']}" in continued:
                    continue
                t = para_text(nlay, para)
                if t:
                    next_after.append({"role": role_of(nlay, para), "text": t[:AFTER_CHARS]})
                    n += len(t)
                if n > AFTER_CHARS:
                    break
        chunks = make_chunks(items, budget)
        page_got: dict[str, str] = {}
        page_flags: dict[str, list[str]] = {}
        failed.clear()
        waiting = False
        api_answers = []
        for ci, chunk in enumerate(chunks):
            name = stem if ci == 0 else f"{stem}~{ci + 1}"
            if ci:
                tick(f"{stem}, request {ci + 1} of {len(chunks)}")
            rest = [it for c in chunks[ci + 1:] for it in c]
            after, n = [], 0
            for it in rest:
                if n > AFTER_CHARS:
                    break
                after.append({"role": it["role"], "text": it["text"][:AFTER_CHARS]})
                n += len(it["text"])
            after = after if n > AFTER_CHARS else after + next_after
            if manual:
                p.complete(sys_prompt, request_text(payload(chunk, after)), name=name)  # writes the request
                reply = stored_answer(work, name, request_hash(sys_prompt, chunk))
                if reply is None:
                    print(f"waiting for work/answers/{name}.json (request: work/requests/{name}.txt)")
                    write_json(nxt_marker, {"request": name, "page": stem}, indent=None)
                    waiting = True
                    break
                ans = parse_json_object(reply)
                got, new_terms = reply_parts(ans)
                if merge_terms(terms, new_terms, stem, fixed):
                    save_glossary(work, terms)
            else:
                # a finished request's answer is kept on disk until the page
                # is written, so a failure later in the page (or the app
                # closing) does not pay for it twice
                h = request_hash(sys_prompt, chunk)
                kept = stored_answer(work, name, h)
                if kept is not None:
                    try:
                        got = reply_parts(parse_json_object(kept, salvage=False))[0]
                    except ValueError:
                        kept = None
                if kept is not None:
                    print(f"  {name}: answer from the earlier run is used", flush=True)
                else:
                    got = ask(chunk, after, name)
                    ask_again_flagged(chunk, after, got, name)
                    second_passes(chunk, after, got, name)
                    save_answer(work, name, got, h)
                api_answers.append(name)
            if collect_glosses:
                # a word listed under "glossed_earlier" that came back with its gloss again: the bracket is
                # taken out here, so the gloss stands once in the book whether or not the model heeded the request
                earlier = glosses.earlier_terms(terms, " ".join(it["text"] for it in chunk), page_now[0])
                cut = []
                for it in chunk if earlier else ():
                    if not it.get("keep") and isinstance(got.get(it["id"]), str):
                        got[it["id"]], ws = glosses.strip_repeated(nt.strip(it["text"]), got[it["id"]], earlier)
                        cut += ws
                if cut:
                    print(f"  {stem}: gloss given earlier in the book taken out after {', '.join(sorted(set(cut)))}",
                          flush=True)
            note_flags(chunk, got, mend_markers(chunk, got))
            page_got.update(got)
            for it in chunk:
                if not it.get("keep") and it["id"] in got:
                    before.add(it["_stream"], it["role"], it["text"], got[it["id"]])
            vocab.update(chk.vocabulary(v for v in got.values() if isinstance(v, str)))
            if sty.first_glosses:
                _note_glosses(state, sty, got.values())
                write_json(work / "style_state.json", state, indent=None)
            elif collect_glosses and glosses.collect(
                    terms, [(nt.strip(it["text"]), got.get(it["id"])) for it in chunk if not it.get("keep")],
                    stem, fixed):
                save_glossary(work, terms)
            if len(chunks) > 1:
                print(f"  {stem}: request {ci + 1} of {len(chunks)} done", flush=True)
        if waiting:
            missing.append(stem)
            continue
        # a paragraph sent in parts: join its parts' translations
        for pid, _ in units:
            parts = [it["id"] for it in items if it["_pid"] == pid and "part" in it]
            if parts and all(x in page_got for x in parts):
                page_got[pid] = " ".join(page_got[x].strip() for x in parts)
        # share each paragraph out over the boxes it is printed in
        per_page: dict[str, dict] = {}
        per_page_paras: dict[str, dict] = {}
        for pid, ch in units:
            text = page_got.get(pid)
            if text is None:
                print(f"  {stem}: no translation came back for {pid}")
                continue
            pieces = [(s, sid) for s, q in ch for sid in pmap[(s, q)]["segs"]]
            segs = [_seg_index(byname[s])[sid] for s, sid in pieces]
            parts = split_boxes(text, [_weight(sg) for sg in segs])
            for (s, sid), part in zip(pieces, parts):
                per_page.setdefault(s, {})[sid] = part
            for s, q in ch:
                own = [part for (s2, sid), part in zip(pieces, parts) if s2 == s and sid in pmap[(s, q)]["segs"]]
                per_page_paras.setdefault(s, {})[q] = " ".join(own)
        for s, tr in per_page.items():
            cur = _load_tr(work, s)
            cur.update(tr)
            if s == stem:
                cur.pop("_partial", None)
            elif not is_done(work, s):
                cur["_partial"] = True
            write_json(_tr_path(work, s), cur)
        if stem not in per_page:
            cur = _load_tr(work, stem)
            cur.pop("_partial", None)
            write_json(_tr_path(work, stem), cur)
        for s, pp in per_page_paras.items():
            pj = work / "translations" / f"{s}.paras.json"
            cur = read_json(pj, {})
            cur = cur if isinstance(cur, dict) else {}
            cur.update(pp)
            write_json(pj, cur)
        for name in api_answers:  # the page is written: its answers are not needed again
            forget_answer(work, name)
        if sel is not None:      # the other paragraphs of the page keep their flags
            old_flags = chk.load_flags(work).get(stem, {})
            page_flags = {**{q: w for q, w in old_flags.items() if q not in sel}, **page_flags}
        chk.set_page_flags(work, stem, page_flags)
        try:
            from . import terms as _terms
            _terms.note_pages(work, {stem, *per_page_paras}, pages, links, terms,
                              fresh={stem: {pid for pid, _ in units}})
        except Exception as e:  # noqa: BLE001 - the count of a term's uses never stops a translation
            print(f"  {stem}: the word list's uses were not counted ({e})", flush=True)
        if page_flags:
            print(f"  {stem}: {len(page_flags)} paragraphs to look at (work/audit/flags.json)", flush=True)
        many = f" in {len(chunks)} requests" if len(chunks) > 1 else ""
        print(f"translated {stem}: {len(units)} paragraphs{many}", flush=True)
    if not missing:
        at[0] = len(pages)
        tick()
    return missing
