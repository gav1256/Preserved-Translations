"""A score for translation quality: passages that have a published English
translation go through the app's own translate path (translate.translate():
the same prompts, translation type, glossary, chunking, retries, free check)
and what comes back is scored.

    python tools/eval_translation.py fetch                       # passages from Sefaria -> ~/.cache
    python tools/eval_translation.py run --provider gemini --model gemini-flash-latest \
        --per-genre 4 --judge --out /tmp/tr-eval/base             # translate, score, judge (held-out passages)
    python tools/eval_translation.py leaks                       # are the prompts' examples from an eval text?
    python tools/eval_translation.py calibrate --from /tmp/tr-eval/base --n 12   # does the judge see seeded errors?
    python tools/eval_translation.py compare /tmp/tr-eval/base /tmp/tr-eval/new
    python tools/eval_translation.py spread OUT1 OUT2 OUT3 --write   # runs of one wording (--take 2, 3): the spread
    python tools/eval_translation.py run ... --against OLD_OUT       # is the new wording better? (fresh runs of both)
    python tools/eval_translation.py run --from-run OUT --judge --judge-model M --out OUT2   # another judge, same translations
    python tools/eval_translation.py agree OUT OUT2 --with B B2      # the errors two judges find, two translators

No text of any book is kept in the repository: tools/translation_eval/refs.json
names the passages, manifest.json records the versions, licences and a hash of
each; the text itself, the translations and the judge's answers live in the
cache folder (default ~/.cache/preserved-translations/translation-eval).

Scores without a model (free, the same on every run):
  ids_returned       paragraphs that came back with a translation
  length_ok          paragraphs inside check.py's length band (English letters per Hebrew letter)
  numbers_kept       digits of the source found in the translation
  citations_kept     bracketed source references of the source that have a bracket in the translation
  ref_numbers_kept   chapter/verse/daf numbers inside those references (Hebrew numerals) found as digits
  no_hebrew_left     paragraphs with no stretch of Hebrew letters left in the English
  glossary_adherence fixed glossary terms (translation type + packs) present in the source and rendered as fixed
  consistency        recurring names/terms rendered one way across passages (probe list + the model's own "terms")
  refs_added         source references in the translation that the source does not give (supplied by the
                     model from memory; not part of the score, a count to watch)
  chrf / chrfpp      character n-gram F-score against the published translation: a trend line only,
                     a different house style lowers it without being wrong
With --judge: an MQM-style error list from a model with a fixed rubric
(accuracy, omission, addition, terminology, fluency; minor 1, major 5,
critical 10), as a 0-100 score and as weighted errors per 1000 source words.
`calibrate` plants known errors (a dropped sentence, a changed number, a
flipped ruling) into translations and reports how many the judge finds.
refs.json names the passages a prompt may be tuned on ("tune"); every other
passage is held out, and `run` scores the held-out ones unless told otherwise
(--split tune / all). `fetch` also writes fingerprints.json (hashes of word
triples of the published translations, no text), and `leaks` looks for the
example sentences of the prompts in the eval texts: an example taken from a
passage would be tuning on the test. Requests made through the Anthropic provider are counted in tokens and
USD at the end of `run` and `calibrate` (and in CACHE/spend.jsonl).
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import random
import re
import sys
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HERE = Path(__file__).resolve().parent / "translation_eval"
REFS = HERE / "refs.json"
MANIFEST = HERE / "manifest.json"
SEFARIA = "https://www.sefaria.org/api/v3/texts/"
OK_LICENCES = {"public domain", "cc0", "cc-by", "cc-by-sa", "cc-by-nc", "cc-by-nc-sa"}
MIN_HE, MAX_HE = 150, 1500    # Hebrew letters of one passage
SEVERITY = {"minor": 1, "major": 5, "critical": 10}
CATEGORIES = ("accuracy", "omission", "addition", "terminology", "fluency")


def default_cache() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "preserved-translations" / "translation-eval"


def sha(*parts) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update((p if isinstance(p, str) else json.dumps(p, ensure_ascii=False, sort_keys=True)).encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()[:16]


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- text helpers

_TAG = re.compile(r"<sup[^>]*>.*?</sup>|<i class=\"footnote\">.*?</i>|<[^>]+>", re.S)
_POINTS = re.compile(r"[֑-ׇֽֿׁׂׅׄ]")


def clean(s: str) -> str:
    """Sefaria text without markup, footnotes and entities."""
    s = _TAG.sub(" ", s or "")
    s = s.replace("&nbsp;", " ").replace("&thinsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"\s+", " ", s).strip()


def strip_points(s: str) -> str:
    return _POINTS.sub("", s).replace("־", " ")


def he_letters(s: str) -> int:
    return sum("א" <= c <= "ת" for c in s)


def latin_letters(s: str) -> int:
    return sum(c.isalpha() and not ("֐" <= c <= "׿") for c in s)


def flatten(x) -> list[str]:
    if isinstance(x, str):
        return [x]
    out = []
    for y in x or []:
        out += flatten(y)
    return out


# ---------------------------------------------------------------- the passages (Sefaria)

def http_json(url: str, timeout: float = 40):
    req = urllib.request.Request(url, headers={"User-Agent": "translation-eval/1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def licence_ok(lic: str | None) -> bool:
    return (lic or "").strip().lower() in OK_LICENCES


def pick_version(versions: list[dict], lang: str) -> dict | None:
    """The first version in this language whose licence allows this use and
    that has text."""
    for v in versions or []:
        if (v.get("language") or v.get("actualLanguage")) == lang and licence_ok(v.get("license")) \
                and any(t.strip() for t in flatten(v.get("text"))):
            return v
    return None


def fetch_passage(ref: str, get=http_json) -> dict | None:
    """{"he": [...], "en": [...], versions, licences} for a Sefaria ref, or
    None when it has no Hebrew + English pair with a usable licence. The
    paragraphs are Sefaria's segments, paired by position."""
    url = SEFARIA + urllib.parse.quote(ref.replace(" ", "_"))
    d = get(url + "?version=hebrew&version=english")
    vs = d.get("versions", []) if isinstance(d, dict) else []
    he, en = pick_version(vs, "he"), pick_version(vs, "en")
    if he is None or en is None:  # the primary version is not free to use: look at the others
        d2 = get(url + "?version=hebrew%7Call&version=english%7Call")
        vs = d2.get("versions", []) if isinstance(d2, dict) else []
        he, en = he or pick_version(vs, "he"), en or pick_version(vs, "en")
    if he is None or en is None:
        return None
    hs, es = [clean(t) for t in flatten(he["text"])], [clean(t) for t in flatten(en["text"])]
    pairs, n = [], 0
    for h, e in zip(hs, es):
        if not h or not e:
            continue
        k = he_letters(h)
        if pairs and n + k > MAX_HE:
            break
        pairs.append((h, e))
        n += k
    if not pairs or n < MIN_HE or n > MAX_HE * 2:
        return None
    return {"ref": ref, "title": d.get("indexTitle") or d.get("book") or ref,
            "categories": d.get("categories") or [],
            "he": [h for h, _ in pairs], "en": [e for _, e in pairs],
            "he_version": he.get("versionTitle", ""), "he_licence": he.get("license", ""),
            "en_version": en.get("versionTitle", ""), "en_licence": en.get("license", "")}


def passage_hash(p: dict) -> str:
    return sha(p["ref"], p["he"])


def cmd_fetch(a) -> int:
    refs = read_json(a.refs)
    cache = Path(a.cache) / "passages"
    cache.mkdir(parents=True, exist_ok=True)
    rows, skipped, prints = [], [], {}
    tune = set(refs.get("tune") or [])
    unknown = tune - {r for items in refs["genres"].values() for r in items}
    if unknown:
        print("in \"tune\" but in no genre: " + ", ".join(sorted(unknown)))
        return 2
    for genre, items in refs["genres"].items():
        for ref in items:
            path = cache / (sha(ref) + ".json")
            p = None if a.fresh else read_json(path)
            if p is None:
                try:
                    p = fetch_passage(ref)
                except Exception as e:  # noqa: BLE001 - one ref that fails does not stop the rest
                    print(f"  {ref}: {e}", flush=True)
                    p = None
                time.sleep(a.pause)
                if p is None:
                    skipped.append(ref)
                    print(f"  skipped {ref}: no Hebrew + English pair with a usable licence and size", flush=True)
                    continue
                p["genre"] = genre
                write_json(path, p)
            prints[passage_hash(p)] = "".join(sorted(fingerprint(" ".join(p["en"]))))
            rows.append({"ref": ref, "genre": genre, "split": "tune" if ref in tune else "held",
                         "hash": passage_hash(p), "paragraphs": len(p["he"]),
                         "he_letters": sum(he_letters(t) for t in p["he"]),
                         "en_chars": sum(len(t) for t in p["en"]),
                         "he_version": p["he_version"], "he_licence": p["he_licence"],
                         "en_version": p["en_version"], "en_licence": p["en_licence"]})
    write_json(a.manifest, {"source": "Sefaria API v3; texts are cached outside the repository",
                            "passages": rows, "skipped": skipped})
    write_json(Path(a.manifest).with_name("fingerprints.json"), {
        "note": "Per passage (its hash in manifest.json): the first 5 hex digits of a hash of every run of "
                f"{GRAM} words of the published translation, joined. No text. Written by `fetch`; "
                "tests/test_eval_translation.py checks the prompts' example sentences against it.",
        "passages": prints})
    by = Counter(r["genre"] for r in rows)
    held = sum(r["split"] == "held" for r in rows)
    print(f"{len(rows)} passages ({', '.join(f'{g} {n}' for g, n in by.items())}); "
          f"{len(rows) - held} to tune on, {held} held out; {len(skipped)} skipped")
    return 0


# ---------------------------------------------------------------- examples of the prompt against the eval texts

GRAM = 3        # words in a run
SHARED = 2      # an example shares at least this many runs with one passage, and at least
SHARE = 0.5     # this part of all its runs: it was taken from that passage


def _grams(text: str) -> set[str]:
    w = re.findall(r"[a-z]+", unicodedata.normalize("NFKD", text).lower().replace("'", "").replace("’", ""))
    return {" ".join(w[i:i + GRAM]) for i in range(len(w) - GRAM + 1)}


def fingerprint(text: str) -> set[str]:
    return {hashlib.sha256(g.encode()).hexdigest()[:5] for g in _grams(text)}


def quoted(text: str) -> list[str]:
    """What stands in double quotes in an instruction text (the mark inside
    a Hebrew abbreviation, רמב"ם, is not a quote)."""
    text = re.sub(r'(?<=[א-ת])"(?=[א-ת])', "״", text)
    return [re.sub(r"\s+", " ", m).strip() for m in text.split('"')[1::2]]


def prompt_examples() -> list[str]:
    """The example sentences of every instruction text the app sends: what
    stands in double quotes there, when it is long enough to be a sentence
    (the names of JSON fields and single words are not examples)."""
    from preserved_translations import prompt as P
    from preserved_translations import styles
    texts = [P.SYSTEM, *P.EXTRA.values(), P.EDIT_TASK, P.AUDIT, P.PROFILE_SYSTEM,
             *(c for group in P.CONVENTIONS.values() for c in group.values())]
    for sty in styles.STYLES.values():
        texts.append(sty.system("Hebrew", sty.target or "English"))
    out = []
    for t in texts:
        for m in quoted(t):
            if len(_grams(m)) >= SHARED and m not in out:
                out.append(m)
    return out


def leaks(examples: list[str], prints: dict[str, set[str]]) -> list[tuple[str, str]]:
    """(example, passage) for every example taken from a passage: SHARED or
    more of its word runs, and SHARE of them all, stand in that one passage.
    prints: {passage: set of fingerprints}."""
    out = []
    for ex in examples:
        f = fingerprint(ex)
        need = max(SHARED, -(-len(f) * SHARE // 1))
        out += [(ex, name) for name, have in prints.items() if len(f & have) >= need]
    return out


def cmd_leaks(a) -> int:
    """The prompts' examples against the eval texts themselves (the cache):
    the published translations and every kept translation of a model, which
    is where an example copied out of a judged run would show."""
    cache = Path(a.cache)
    prints, names = {}, {}
    for p in load_passages(cache, a.manifest):
        names[passage_hash(p)] = p["ref"]
        prints[p["ref"]] = fingerprint(" ".join(p["en"]))
    for path in sorted((cache / "translations").glob("*/*.json")):
        res = read_json(path) or {}
        ref = res.get("ref") or names.get(path.stem)
        if ref:
            prints.setdefault(ref, set()).update(fingerprint(" ".join(res.get("translation") or [])))
    ex = prompt_examples()
    found = leaks(ex, prints)
    for e, ref in found:
        print(f"  \"{e}\" is in {ref}")
    print(f"{len(ex)} example sentences against {len(prints)} passages: "
          + (f"{len(found)} taken from an eval text" if found else "none from an eval text"))
    return 1 if found else 0


def load_passages(cache: Path, manifest: Path = MANIFEST) -> list[dict]:
    out = []
    for row in (read_json(manifest) or {}).get("passages", []):
        p = read_json(Path(cache) / "passages" / (sha(row["ref"]) + ".json"))
        if p is not None:
            p["genre"] = row["genre"]
            p["split"] = row.get("split") or "held"   # only what refs.json names under "tune" is tuned on
            out.append(p)
    return out


def choose(passages: list[dict], per_genre: int | None, genres=None, limit: int | None = None,
           skip: int = 0, split: str | None = None) -> list[dict]:
    """The first `per_genre` of each genre, spread over that genre's books.
    split: "tune" (the passages refs.json lets a prompt be tuned on), "held"
    (all the others, in the order refs.json has them, so that a small run is
    the head of a larger one) or None / "all".
    skip: leave out the first `skip` of each genre in that same order."""
    by = defaultdict(list)
    for p in passages:
        if (not genres or p["genre"] in genres) and split in (None, "all", p.get("split") or "held"):
            by[p["genre"]].append(p)
    out = []
    for g, ps in by.items():
        if split == "held":
            ps = ps[skip:skip + per_genre] if per_genre else ps[skip:]
        elif per_genre:
            books = defaultdict(list)
            for p in ps:
                books[p["title"]].append(p)
            pick = []
            while len(pick) < skip + per_genre and any(books.values()):
                for b in list(books):
                    if books[b] and len(pick) < skip + per_genre:
                        pick.append(books[b].pop(0))
            ps = pick[skip:]
        elif skip:
            ps = ps[skip:]
        out += ps
    return out[:limit] if limit else out


# ---------------------------------------------------------------- "as OCR read it"

LOOKALIKE = {"ר": "ד", "ד": "ר", "ח": "ה", "ה": "ח", "ת": "ח", "ו": "ז", "ז": "ו", "ב": "כ", "כ": "ב",
             "ם": "ס", "ס": "ם", "י": "ו", "ן": "ו", "ג": "נ", "נ": "ג", "ע": "צ", "ט": "מ"}


def ocr_noise(text: str, rate: float, seed: str) -> str:
    """The text as a scan might be read: no vowel points, and about `rate` of
    its letters swapped for a look-alike, dropped, or a space lost or added."""
    rng = random.Random(seed)
    out = []
    for c in strip_points(text):
        r = rng.random()
        if "א" <= c <= "ת" and r < rate:
            k = rng.random()
            if k < 0.6 and c in LOOKALIKE:
                out.append(LOOKALIKE[c])
            elif k < 0.8:
                pass  # letter lost
            else:
                out.append(c + " ")  # a word broken in two
        elif c == " " and r < rate / 2:
            pass  # two words run together
        else:
            out.append(c)
    return re.sub(r"\s+", " ", "".join(out)).strip()


# ---------------------------------------------------------------- the real translate path

class Budget(BaseException):
    """The run's request limit is reached (BaseException: nothing in the
    translate path may swallow it or ask again)."""


_LOCK = threading.Lock()
_MINE = threading.local()  # requests of the passage this thread is translating


def take(state: dict, what: str) -> None:
    """Count one request against the limit, or stop."""
    with _LOCK:
        if state["limit"] is not None and state["n"] >= state["limit"]:
            raise Budget(f"{what} limit of {state['limit']} reached")
        state["n"] += 1


class Counter_:
    """Wraps a provider: counts requests and stops at the limit."""

    def __init__(self, inner, state: dict):
        self.inner, self.state = inner, state

    def complete(self, system, user, **kw):
        from preserved_translations.providers import retry
        take(self.state, "request")
        try:
            reply = self.inner.complete(system, user, **kw)
        except Exception as e:
            if retry.kind_of(e) == "busy":  # turned away (rate limit, overload): asked again, not a request made
                with _LOCK:
                    self.state["n"] -= 1
            else:
                _MINE.n = getattr(_MINE, "n", 0) + 1
            raise
        _MINE.n = getattr(_MINE, "n", 0) + 1
        return reply


@contextlib.contextmanager
def counted_provider(state: dict):
    """translate.translate() builds its provider itself; here that provider
    is wrapped so requests are counted and limited."""
    from preserved_translations import translate as T
    real = T.get_provider

    def get(name, **kw):
        return Counter_(real(name, **kw), state)
    real_check = T.chk.check

    def check(source, translation, *a, **kw):
        # what the free check found on any answer, the first one too (the one a
        # second request replaces): kept per passage as "asked_again_for"
        why = real_check(source, translation, *a, **kw)
        if why:
            seen = getattr(_MINE, "why", None)
            if seen is not None:
                seen.extend(w for w in why if w not in seen)
        return why
    T.get_provider = get
    T.chk.check = check
    try:
        yield
    finally:
        T.get_provider = real
        T.chk.check = real_check


def parse_conventions(pairs) -> dict:
    """--convention divine_name=g-d --convention names=english -> the book's
    "conventions" (over the type's defaults)."""
    out = {}
    for x in pairs or ():
        k, _, v = x.partition("=")
        if k.strip() and v.strip():
            out[k.strip()] = v.strip()
    return out


def conventions_of(a, style, tgt: str) -> dict:
    """The conventions the run's books have: the type's defaults for a new
    book (translate.default_conventions) and the --convention choices."""
    from preserved_translations import translate as T
    conv = T.default_conventions(style, a.src, tgt)
    conv.update(parse_conventions(getattr(a, "convention", None)))
    return conv


HEB_NUMERALS = ["א", "ב", "ג", "ד", "ה", "ו", "ז", "ח", "ט", "י", "יא", "יב", "יג", "יד", "טו", "טז", "יז", "יח",
                "יט", "כ", "כא", "כב", "כג", "כד", "כה", "כו", "כז", "כח", "כט", "ל"]
MARK_EVERY = 22     # words between planted note markers


def plant_markers(texts: list[str], seed: str) -> tuple[list[str], list[list[tuple[int, str]]]]:
    """Note markers put into a passage the way a page of a sefer has them: a
    raised numeral after a word, about every MARK_EVERY words, numbered on
    through the passage (Hebrew numerals or digits, by passage), half of
    them at the end of a sentence or clause when one is near. Returns the
    texts with the numerals as words of their own and, per text, [(index
    of the numeral among the words, numeral)]."""
    rng = random.Random(seed)
    digits = rng.random() < 0.4
    out, marks, n = [], [], 0
    for text in texts:
        words = text.split()
        new, here = [], []
        nxt = rng.randint(MARK_EVERY // 2, MARK_EVERY)
        for j, w in enumerate(words):
            new.append(w)
            at_end = bool(re.search(r"[.:,;׃]$", w))
            if j + 1 >= nxt and j + 1 < len(words) and n < len(HEB_NUMERALS) and (at_end or j + 1 >= nxt + 5):
                lab = str(n + 1) if digits else HEB_NUMERALS[n]
                here.append((len(new), lab))
                new.append(lab)
                n += 1
                nxt = j + 1 + rng.randint(MARK_EVERY - 6, MARK_EVERY + 6)
        out.append(" ".join(new))
        marks.append(here)
    return out, marks


def marker_scores(sent: list[str], raw: list[str], flags: dict) -> dict:
    """How the planted markers fared: sent, came back from the model (not
    put back by the program), in the source's order, and how far each
    stands from its place (share of the paragraph's text; a marker that
    closed a sentence or clause in the source should close one in the
    translation)."""
    from preserved_translations import notes as N
    n = back = at_end_src = at_end_ok = 0
    drift = []
    put_back = sum("did not come back" in w for ws in (flags or {}).values() for w in
                   (ws.values() if isinstance(ws, dict) else [ws]) for w in (w if isinstance(w, list) else [w]))
    order_ok = True
    for s, t in zip(sent, raw):
        want = [m for m in N.TOKEN.finditer(s)]
        got = {m.group(1): m for m in N.TOKEN.finditer(t or "")}
        if [m.group(1) for m in want] != [m.group(1) for m in N.TOKEN.finditer(t or "")]:
            order_ok = False
        for m in want:
            n += 1
            g = got.get(m.group(1))
            if g is None:
                continue
            back += 1
            drift.append(abs(m.start() / max(1, len(s)) - g.start() / max(1, len(t))))
            if re.search(r"[.:,;׃]\s*$", s[:m.start()]):
                at_end_src += 1
                near = t[max(0, g.start() - 3):g.start()] + t[g.end():g.end() + 2]
                at_end_ok += bool(re.search(r"[.:,;!?”\"—]", near))
    return {"sent": n, "in_translation": back, "put_back_by_program": put_back, "order_ok": order_ok,
            "mean_drift": round(sum(drift) / len(drift), 4) if drift else None,
            "worst_drift": round(max(drift), 4) if drift else None,
            "at_clause_end_in_source": at_end_src, "of_them_at_clause_end": at_end_ok}


def make_work(work: Path, passage: dict, texts: list[str], profile: str, src: str, tgt: str,
              conventions: dict | None = None, marks: list | None = None, lang: str = "") -> None:
    """A work folder with the passage as one page: each Sefaria segment a
    paragraph of the main text (the layout the extractor writes)."""
    lay_dir = work / "layout"
    lay_dir.mkdir(parents=True, exist_ok=True)
    segs, prs = [], []
    for i, text in enumerate(texts, 1):
        line = {"bbox": [0, i * 40, 1000, i * 40 + 30]}
        if marks and marks[i - 1]:      # note markers as the page reader gives them: raised tokens of the line
            line.update(text=text, marks=[{"kind": "sup", "text": lab, "word": w} for w, lab in marks[i - 1]])
        segs.append({"id": f"s{i}", "kind": "text", "text": text, "role": "body", "lines": [line]})
        prs.append({"id": f"p{i}", "stream": "0:0", "segs": [f"s{i}"], "heading": False, "role": ""})
        if lang:
            prs[-1]["lang"] = lang
    lay = {"segments": segs, "paragraphs": prs, "source": src,
           "streams": [{"id": "0:0", "label": "main text", "paragraphs": [p["id"] for p in prs]}]}
    (lay_dir / "page_001.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    if profile == "given":  # what the profile request would find out, without paying for it per passage
        cats = passage.get("categories") or []
        prof = {"title": passage.get("title", ""), "genre": ", ".join(cats) or passage.get("genre", ""),
                "source_language": src, "target_language": tgt}
        if conventions:
            prof["conventions"] = conventions
        (work / "book.json").write_text(json.dumps(prof, ensure_ascii=False), encoding="utf-8")


LANG_OF_GENRE = {"gemara": "Aramaic"}   # --lang-hints: what the page reader would find these passages written in


def run_key(a, system_prompt: str) -> str:
    return sha(a.provider, a.model or "", a.style, sorted(a.glossary or []), a.chunk_chars or 0,
               bool(a.edit_pass), str(a.audit_pass), a.profile, a.noise, a.strip_points, a.src, system_prompt,
               *sorted(parse_conventions(getattr(a, "convention", None)).items()),
               *(["markers"] if getattr(a, "markers", False) else []),
               *(["lang-hints"] if getattr(a, "lang_hints", False) else []),
               *([f"take {a.take}"] if (getattr(a, "take", None) or 1) > 1 else []))


def prompt_id(a) -> str:
    """A short name for the wording a run translates with (the system
    prompt of its translation type): two runs with one id used the same
    instructions."""
    from preserved_translations import styles
    sty = styles.get(a.style)
    return sha(sty.system(a.src, sty.target or "English"))


def translate_passage(passage: dict, a, cache: Path, state: dict) -> dict:
    """The passage through translate.translate(), or the kept result of the
    same configuration on the same text."""
    import shutil
    from preserved_translations import styles
    from preserved_translations import translate as T
    sty = styles.get(a.style)
    tgt = sty.target or "English"
    key = run_key(a, sty.system(a.src, tgt))
    ph = passage_hash(passage)
    path = Path(cache) / "translations" / key / f"{ph}.json"
    kept = None if a.fresh else read_json(path)
    if kept is not None:
        # an answer kept by an older tool does not say when it was made: its file does
        kept.setdefault("made", round(path.stat().st_mtime))
        return dict(kept, cached=True)
    made = time.time()
    texts = passage["he"]
    if a.noise:
        texts = [ocr_noise(t, a.noise, ph + str(i)) for i, t in enumerate(texts)]
    elif a.strip_points:
        texts = [re.sub(r"\s+", " ", strip_points(t)).strip() for t in texts]
    work = Path(cache) / "work" / key / ph
    if work.exists():
        shutil.rmtree(work)
    chosen = parse_conventions(getattr(a, "convention", None))  # none: the app gives a new book its defaults
    marks = None
    if getattr(a, "markers", False):
        texts, marks = plant_markers(texts, ph)
    lang = LANG_OF_GENRE.get(passage.get("genre"), "") if getattr(a, "lang_hints", False) else ""
    make_work(work, passage, texts, a.profile, a.src, tgt, conventions_of(a, sty, tgt) if chosen else None,
              marks, lang)
    kw = {"model": a.model} if a.model else {}
    _MINE.n, _MINE.why, t0 = 0, [], time.time()
    missing = T.translate(work, a.provider, src=a.src, tgt=tgt, style=a.style, glossaries=a.glossary or (),
                          chunk_chars=a.chunk_chars, edit_pass=a.edit_pass, audit_pass=a.audit_pass, **kw)
    paras = read_json(work / "translations" / "page_001.paras.json", {}) or {}
    marked = None
    if marks is not None:   # scored without the markers; how they fared is kept apart
        from preserved_translations import notes as N
        book = N.of_work(work)
        lay = read_json(work / "layout" / "page_001.json")
        sent = [book.para_text("page_001", lay, pr) for pr in lay["paragraphs"]]
        raw = [paras.get(f"p{i}", "") for i in range(1, len(texts) + 1)]
        marked = dict(marker_scores(sent, raw, read_json(work / "audit" / "flags.json", {}) or {}),
                      sent_text=sent, raw=raw)
        texts = [N.strip(t) for t in sent]
        paras = {k: N.strip(v) for k, v in paras.items()}
    found, _MINE.why = list(_MINE.why), None
    res = {"ref": passage["ref"], "hash": ph, "source": texts, **({"markers": marked} if marked else {}),
           "translation": [paras.get(f"p{i}", "") for i in range(1, len(texts) + 1)],
           "terms": T.load_glossary(work), "flags": (read_json(work / "audit" / "flags.json", {}) or {}),
           "missing": missing, "requests": getattr(_MINE, "n", 0), "seconds": round(time.time() - t0, 1),
           "check_found": found, "made": round(made)}
    write_json(path, res)
    return res


# ---------------------------------------------------------------- scores without a model

def ngrams(seq, n: int) -> Counter:
    return Counter(tuple(seq[i:i + n]) for i in range(len(seq) - n + 1))


def _f(hyp: Counter, ref: Counter, beta: float) -> tuple[float, float] | None:
    if not hyp and not ref:
        return None
    hit = sum((hyp & ref).values())
    return (hit / sum(hyp.values()) if hyp else 0.0), (hit / sum(ref.values()) if ref else 0.0)


def chrf(hyp: str, ref: str, char_order: int = 6, word_order: int = 0, beta: float = 2.0) -> float:
    """chrF (word_order=0) or chrF++ (word_order=2), 0-100: the F-beta of
    character n-grams (spaces left out) and word n-grams, averaged over the
    orders, as in Popović 2015/2017."""
    hc, rc = hyp.replace(" ", ""), ref.replace(" ", "")
    hw, rw = hyp.split(), ref.split()
    ps, rs = [], []
    for seqs, order in (((hc, rc), char_order), ((hw, rw), word_order)):
        for n in range(1, order + 1):
            pr = _f(ngrams(seqs[0], n), ngrams(seqs[1], n), beta)
            if pr is not None:
                ps.append(pr[0])
                rs.append(pr[1])
    if not ps:
        return 0.0
    p, r = sum(ps) / len(ps), sum(rs) / len(rs)
    if p + r == 0:
        return 0.0
    b2 = beta * beta
    return 100 * (1 + b2) * p * r / (b2 * p + r)


_ONES = {c: i + 1 for i, c in enumerate("אבגדהוזחט")}
_TENS = {c: (i + 1) * 10 for i, c in enumerate("יכלמנסעפצ")}
_HUND = {"ק": 100, "ר": 200, "ש": 300, "ת": 400}
_FINAL = str.maketrans("ךםןףץ", "כמנפצ")
NOT_NUMBERS = {"שם", "דף", "עי", "כו", "וכו", "כל", "על", "אל", "מן", "עד", "כי", "לא", "לו", "בו", "זה", "זו",
               "הל", "פי", "סי", "עמ", "פ", "ס", "ע", "ד", "ה", "מ", "ב"}
_PAREN = re.compile(r"\(([^()]{2,60})\)")


def gematria(tok: str) -> int | None:
    """The number a Hebrew numeral stands for (א, י״ב, קכ״ג, ט״ו), or None
    when the letters are not in a numeral's order."""
    t = re.sub(r"[\"'״׳.,:;]", "", tok).translate(_FINAL)
    if not t or len(t) > 3:
        return None
    vals = [_HUND.get(c) or _TENS.get(c) or _ONES.get(c) for c in t]
    if None in vals:
        return None
    if t in ("טו", "טז"):
        return sum(vals)
    if any(a <= b for a, b in zip(vals, vals[1:])):  # hundreds, then tens, then ones
        return None
    return sum(vals)


def citations(source: str) -> list[list[int]]:
    """The bracketed source references of a Hebrew text, each as the numbers
    written in it (chapter, verse, daf): "(שמות כ, ג)" -> [20, 3], and as
    Sefaria writes them, "(דברים לב:יז)" -> [32, 17], "(ערובין נד:)" -> [54].
    Brackets without a numeral are not references."""
    out = []
    for m in _PAREN.finditer(strip_points(source)):
        toks = m.group(1).split()
        if len(toks) < 2 or len(toks) > 7:
            continue
        nums = []
        # the first word is the book's name; "לב:יז" and "ז,א" are two numerals each
        for t in (x for t in toks[1:] for x in re.split(r"[:,]", t) if x):
            bare = re.sub(r"[\"'״׳.,:;]", "", t)
            marked = bool(re.search(r"[\"'״׳]", t))
            if bare in NOT_NUMBERS and not marked:
                continue
            v = gematria(t)
            if v is not None and v <= 180 and (marked or len(bare) <= 2):
                nums.append(v)
        if nums:
            out.append(nums)
    return out


_EN_REF = re.compile(r"[(\[][^()\[\]]*\b\d+(?::\d+|[ab]\b)[^()\[\]]*[)\]]")
_HEB_RUN = re.compile(r"[א-ת]{2,}")
_BRACKETS = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")


def score_paragraph(source: str, translation: str, tgt: str = "English", conventions: dict | None = None,
                    vocab=None) -> dict:
    """Counts for one paragraph; score_passage() adds them up. vocab: the
    words of the passage's other paragraphs (check.vocabulary)."""
    from preserved_translations import check as chk
    tr = (translation or "").strip()
    sn, tn = he_letters(source), latin_letters(tr)
    why = chk.check(source, tr, tgt, None, vocab)
    slips = chk.convention_slips(tr, conventions)
    src_nums = Counter(re.findall(r"\d+", source))
    out_nums = Counter(re.findall(r"\d+", tr))
    cites = citations(source)
    digits = set(re.findall(r"\d+", tr))
    ref_nums = [n for c in cites for n in c]
    side = bool(re.search(r"\d[ab]\b", tr))   # "(עירובין כב א)" is Eruvin 22a: the side is a letter in English
    heb = sum(len(m) for m in _HEB_RUN.findall(tr))
    return {"returned": bool(tr), "he_letters": sn, "en_letters": tn,
            "ratio": round(tn / sn, 3) if sn else None,
            "length_ok": not any(w.startswith("much ") or w.startswith("nothing") for w in why),
            "numbers": sum(src_nums.values()), "numbers_kept": sum((src_nums & out_nums).values()),
            "citations": len(cites), "citations_kept": min(len(cites), len(_BRACKETS.findall(tr))),
            "ref_numbers": len(ref_nums), "ref_numbers_kept": sum(str(n) in digits or (n in (1, 2) and side) for n in ref_nums),
            "refs_out": len(_EN_REF.findall(tr)), "refs_src": len(_PAREN.findall(strip_points(source))),
            "hebrew_left": heb, "no_hebrew_left": heb < 4, "check": why,
            "lead_hebrew": any("opens in Hebrew" in w for w in why), "slips": slips,
            "garbled": [w for w in why if w.startswith(("a word written", "a word with letters", "two words run"))]}


def glossary_hits(fixed: list[dict], source: str, translation: str) -> tuple[int, int, list[str]]:
    """(fixed terms in the source, of them rendered as fixed, the ones that are not)."""
    from preserved_translations import translate as T
    terms = T.relevant_terms(fixed, source)
    out = T._norm(translation)
    missed = [t["source"] for t in terms if T._norm(t["target"].split("(")[0]) not in out]
    return len(terms), len(terms) - len(missed), missed


# Recurring names and terms and the ways translators write them. A passage's
# rendering is the first group found in its translation; "consistency" is how
# often the commonest group is the one used, over the passages that have the word.
PROBES = {
    "משה": [["Moses"], ["Moshe"]],
    "שבת": [["Shabbat"], ["Shabbos"], ["Sabbath"]],
    "ישראל": [["Israel"], ["Yisrael", "Yisroel"]],
    "מצוה": [["mitzvah", "mitzva "], ["commandment"], ["precept"]],
    "מצות": [["mitzvot", "mitzvos", "mitzvah"], ["commandment"], ["precept"]],
    "הקדוש ברוך הוא": [["Holy One, Blessed"], ["Holy One, blessed"], ["Hashem"], ["God", "G-d"]],
    "תורה": [["Torah"], ["Law"], ["Teaching"]],
    "רבי": [["Rabbi"], ["Rebbi", "Rebbe"], ["R."], ["R'"]],
    "כהן": [["priest"], ["Kohen", "kohen", "Cohen"]],
    "תפלה": [["prayer"], ["tefillah", "tefilah", "Tefillah"], ["Amidah"]],
    "צדיק": [["righteous"], ["tzaddik", "tzadik", "Tzaddik"]],
    "תשובה": [["repentance"], ["teshuvah", "teshuva", "Teshuvah"]],
    "אברהם": [["Abraham"], ["Avraham"]],
    "יעקב": [["Jacob"], ["Yaakov", "Ya'akov"]],
    "יצחק": [["Isaac"], ["Yitzchak", "Yitzhak"]],
    "שלמה": [["Solomon"], ["Shlomo", "Shelomo"]],
    "דוד": [["David"], ["Dovid"]],
    "עולם הבא": [["World to Come", "world to come", "World-to-Come"], ["Olam Haba", "Olam HaBa", "olam haba"]],
    "בית המקדש": [["Temple"], ["Beit HaMikdash", "Beis HaMikdash", "Beit Hamikdash", "Beis Hamikdash"]],
    "יצר הרע": [["evil inclination"], ["yetzer hara", "yetzer ha-ra", "Yetzer Hara"], ["evil impulse"]],
}


def probe_renderings(source: str, translation: str) -> dict[str, str]:
    """probe word -> the group of spellings used for it in this translation."""
    from preserved_translations import translate as T
    found = {t["source"] for t in T.relevant_terms([{"source": k, "target": "x"} for k in PROBES], source)}
    out = {}
    for k in found:
        first = None
        for group in PROBES[k]:
            pos = min((translation.find(v) for v in group if v in translation), default=-1)
            if pos >= 0 and (first is None or pos < first[0]):
                first = (pos, group[0])
        if first:
            out[k] = first[1]
    return out


def consistency(results: list[dict]) -> dict:
    """Over the whole run: of the words that recur in two passages or more,
    how often the commonest rendering is used (probe list), and how many of
    the model's own reported terms got one rendering only."""
    from preserved_translations import translate as T
    seen = defaultdict(Counter)
    own = defaultdict(set)
    for r in results:
        for k, v in probe_renderings(" ".join(r["source"]), " ".join(r["translation"])).items():
            seen[k][v] += 1
        for t in r.get("terms") or []:
            if isinstance(t, dict) and t.get("source") and t.get("target"):
                own[T._norm(t["source"])].add(T._norm(t["target"]))
    rec = {k: c for k, c in seen.items() if sum(c.values()) >= 2}
    n = sum(sum(c.values()) for c in rec.values())
    top = sum(max(c.values()) for c in rec.values())
    mixed = {k: dict(c) for k, c in rec.items() if len(c) > 1}
    own_rec = dict(own)
    return {"probe_words": len(rec), "probe_uses": n, "probe_consistency": round(top / n, 4) if n else None,
            "mixed": mixed, "own_terms": len(own_rec),
            "own_terms_two_renderings": sorted(k for k, v in own_rec.items() if len(v) > 1)}


def score_passage(passage: dict, res: dict, fixed: list[dict], tgt: str = "English",
                  conventions: dict | None = None) -> dict:
    from preserved_translations import check as chk
    whole = chk.vocabulary(res["translation"])
    paras = [score_paragraph(s, t, tgt, conventions, whole - chk.vocabulary([t]))
             for s, t in zip(res["source"], res["translation"])]

    def share(kept: str, total: str):
        n = sum(p[total] for p in paras)
        return round(sum(p[kept] for p in paras) / n, 4) if n else None
    hyp, ref = " ".join(res["translation"]), " ".join(passage["en"])
    g_all, g_ok, g_missed = glossary_hits(fixed, " ".join(res["source"]), hyp) if fixed else (0, 0, [])
    sn = sum(p["he_letters"] for p in paras)
    out = {"ref": passage["ref"], "genre": passage["genre"], "paragraphs": len(paras),
           "source_words": sum(len(s.split()) for s in res["source"]),
           "ids_returned": round(sum(p["returned"] for p in paras) / len(paras), 4),
           "length_ok": round(sum(p["length_ok"] for p in paras) / len(paras), 4),
           "ratio": round(sum(p["en_letters"] for p in paras) / sn, 3) if sn else None,
           "ref_ratio": round(latin_letters(ref) / sn, 3) if sn else None,
           "numbers_kept": share("numbers_kept", "numbers"),
           "citations_kept": share("citations_kept", "citations"),
           "ref_numbers_kept": share("ref_numbers_kept", "ref_numbers"),
           "no_hebrew_left": round(sum(p["no_hebrew_left"] for p in paras) / len(paras), 4),
           "glossary_adherence": round(g_ok / g_all, 4) if g_all else None, "glossary_missed": g_missed,
           # source references the translation has that the source does not give: supplied by the model, unchecked
           "refs_added": sum(max(0, p["refs_out"] - p["refs_src"]) for p in paras),
           # paragraphs that keep the book's conventions (Divine name, names, terms: check.convention_slips)
           "conventions_kept": (round(sum(not p["slips"] for p in paras) / len(paras), 4) if conventions else None),
           "convention_slips": sorted({w for p in paras for w in p["slips"]}),
           "lead_words_translated": round(sum(not p["lead_hebrew"] for p in paras) / len(paras), 4),
           # words that are not words (half in Hebrew letters, two run together, one twice): count, not scored
           "garbled_words": sum(len(p["garbled"]) for p in paras),
           "chrf": round(chrf(hyp, ref), 2), "chrfpp": round(chrf(hyp, ref, word_order=2), 2),
           "flags": sorted({w.split(":")[0].split("(")[0].strip() for p in paras for w in p["check"]}),
           "requests": res.get("requests", 0), "seconds": res.get("seconds", 0),
           "check_found": res.get("check_found", [])}
    return out


DET = ("ids_returned", "length_ok", "numbers_kept", "citations_kept", "ref_numbers_kept", "no_hebrew_left",
       "glossary_adherence")
SHOW = DET + ("chrf", "chrfpp", "ratio", "mqm", "err_per_1000w", "refs_added", "conventions_kept",
              "lead_words_translated", "garbled_words", "requests")


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


def det_score(row: dict) -> float | None:
    """0-100: the mean of the free checks that apply to this passage."""
    m = mean([row.get(k) for k in DET])
    return None if m is None else round(100 * m, 2)


def summarise(rows: list[dict], cons: dict | None = None) -> dict:
    by = defaultdict(list)
    for r in rows:
        by[r["genre"]].append(r)
    out = {}
    for g, rs in [*by.items(), ("ALL", rows)]:
        s = {"passages": len(rs)}
        for k in SHOW:
            s[k] = mean([r.get(k) for r in rs])
        s["det_score"] = mean([det_score(r) for r in rs])
        out[g] = s
    if cons and cons.get("probe_consistency") is not None:
        out["ALL"]["consistency"] = cons["probe_consistency"]
    a = out["ALL"]
    # the overall score: the judge's when there is one, held down by what the free checks found
    parts = [a["det_score"]] + ([a["mqm"]] if a.get("mqm") is not None else [])
    if a.get("consistency") is not None:
        parts.append(100 * a["consistency"])
    a["overall"] = round(sum(parts) / len(parts), 2) if all(p is not None for p in parts) else None
    return out


SPLIT_NAMES = {"held": "held-out", "tune": "tuning set"}


def split_lines(rows: list[dict]) -> dict:
    """The run's numbers apart for held-out passages and for those a prompt
    may be tuned on: the held-out line is the one to report."""
    out = {}
    for name in ("held", "tune"):
        rs = [r for r in rows if (r.get("split") or "held") == name]
        if not rs:
            continue
        errs = [e for r in rs for e in (r.get("judge") or {}).get("errors", [])]
        judged = [r for r in rs if r.get("judge")]
        out[name] = {"passages": len(rs), "chrf": mean([r.get("chrf") for r in rs]),
                     "err_per_1000w": mean([r.get("err_per_1000w") for r in rs]),
                     "errors": len(errs) if judged else None,
                     "major": sum(e.get("severity") in ("major", "critical") for e in errs) if judged else None}
    return out


def table(summary: dict) -> str:
    cols = [("passages", "n"), ("det_score", "det"), ("mqm", "mqm"), ("err_per_1000w", "err/1000w"),
            ("chrf", "chrF"), ("chrfpp", "chrF++"), ("ratio", "len"), ("ids_returned", "ids"),
            ("length_ok", "len ok"), ("citations_kept", "cites"), ("ref_numbers_kept", "ref nums"),
            ("numbers_kept", "nums"), ("no_hebrew_left", "no heb"), ("glossary_adherence", "gloss"),
            ("refs_added", "refs added"), ("conventions_kept", "conv"),
            ("lead_words_translated", "lead"), ("garbled_words", "garbled"), ("requests", "req")]
    lines = ["| genre | " + " | ".join(c for _, c in cols) + " |", "|---|" + "---:|" * len(cols)]
    for g, s in summary.items():
        cells = []
        for k, _ in cols:
            v = s.get(k)
            cells.append("-" if v is None else (str(v) if isinstance(v, int) else f"{v:.2f}"))
        lines.append(f"| {g} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


# ---------------------------------------------------------------- the judge

JUDGE_SYSTEM = """You are an expert reviser of translations of rabbinic Hebrew and Aramaic texts into English.
You receive JSON: "book" (what the text is), "paragraphs": [{"id", "source", "translation"}], and sometimes
"published": an existing published translation of the same passage, given ONLY to help you understand the
source. It is free, may add explanation, and uses another house style: a difference from it is NOT an error.

List every error of the translation against the SOURCE, MQM style. One entry per error:
  category:
    "accuracy"     the meaning is wrong: mistranslation, wrong referent, a ruling or negation reversed,
                   a wrong number, name or citation
    "omission"     something the source says is missing from the translation (a clause, a sentence, a
                   name, a reference)
    "addition"     the translation says something the source does not (explanation not marked as such
                   by brackets, repetition, invented content)
    "terminology"  a term, name or title rendered wrongly or inconsistently inside this passage, or
                   source text left untranslated without reason
    "fluency"      English that is ungrammatical, garbled or unreadable (not a matter of taste)
  severity:
    "minor"     noticeable, but the reader still gets the right meaning
    "major"     the reader is misled or loses real content at that point
    "critical"  the halachic ruling, the main claim or the point of the passage is reversed or lost
Do NOT count: the choice of transliteration system (Shabbat / Shabbos), a kept Hebrew term that is glossed
or common in Torah English, bracketed clarifications, literal versus free style, punctuation, or words the
source's own OCR damage made unreadable. Do not report the same error twice. When the translation is
right, return an empty list: do not invent errors.

Answer with ONLY a JSON object:
{"errors": [{"id": "<paragraph id>", "category": "...", "severity": "...",
             "source": "<the source words concerned>", "translation": "<the English words concerned, or empty>",
             "why": "<one short sentence>"}]}"""


def judge_request(passage: dict, source: list[str], translation: list[str], with_reference: bool = True) -> str:
    pl = {"book": {"title": passage.get("title", ""), "genre": passage.get("genre", "")},
          "paragraphs": [{"id": f"p{i}", "source": s, "translation": t}
                         for i, (s, t) in enumerate(zip(source, translation), 1)]}
    if with_reference:
        pl["published"] = " ".join(passage["en"])[:6000]
    return json.dumps(pl, ensure_ascii=False, indent=1)


_WITHDRAWN = re.compile(r"\b(?:no (?:real |actual )?error|not (?:a real |really |an |a )error|not an? (?:real )?(?:error|mistake)"
                        r"|is acceptable(?: here)?[.;,]? (?:so )?(?:this is )?(?:no|not)|fine overall"
                        r"|^(?:the )?rendering is (?:correct|acceptable|fine|accurate))\b", re.I)


def parse_errors(reply: str) -> list[dict]:
    from preserved_translations.providers import parse_json_object
    try:
        ans = parse_json_object(reply)
    except ValueError:
        return []
    out = []
    for e in (ans.get("errors") if isinstance(ans, dict) else None) or []:
        if isinstance(e, dict) and e.get("category") in CATEGORIES and e.get("severity") in SEVERITY:
            if _WITHDRAWN.search(str(e.get("why", ""))):
                continue    # the judge lists a point and then says it is no error: not counted
            out.append({k: str(e.get(k, "")) for k in ("id", "category", "severity", "source", "translation", "why")})
    return out


def mqm(errors: list[dict], source_words: int) -> dict:
    pen = sum(SEVERITY[e["severity"]] for e in errors)
    w = max(1, source_words)
    return {"penalty": pen, "mqm": round(max(0.0, 100 * (1 - pen / w)), 2),
            "err_per_1000w": round(1000 * pen / w, 1), "errors": errors}


def judge(passage: dict, source: list[str], translation: list[str], provider, a, cache: Path,
          state: dict) -> dict:
    """The judge's error list for one passage (kept by request hash)."""
    user = judge_request(passage, source, translation, not a.judge_no_reference)
    path = Path(cache) / "judge" / (sha(a.judge_provider, a.judge_model or "", JUDGE_SYSTEM, user) + ".json")
    kept = None if getattr(a, "fresh_judge", False) else read_json(path)
    if kept is None:
        from preserved_translations.providers import retry
        take(state, "judge request")
        reply = retry.with_retries(lambda: provider.complete(JUDGE_SYSTEM, user), what="the judge")
        kept = {"reply": reply}
        write_json(path, kept)
    return mqm(parse_errors(kept["reply"]), sum(len(s.split()) for s in source))


def judge_provider(a):
    from preserved_translations.providers import get_provider
    kw = {"model": a.judge_model} if a.judge_model else {}
    prov = get_provider(a.judge_provider, **kw)
    if hasattr(prov, "usage_as"):       # the judge's tokens apart from the translator's, also when one model does both
        prov.usage_as = f"{prov.usage_as} (judge)"
    return prov


# ---------------------------------------------------------------- seeded errors (does the judge see them?)

_SENT = re.compile(r"(?<=[.?!])\s+(?=[A-Z\"“(\[*])")
_NUMWORDS = ["two", "three", "four", "five", "six", "seven", "eight", "ten", "twelve", "twenty", "thirty", "forty",
             "hundred"]
_FLIPS = [("permitted", "forbidden"), ("forbidden", "permitted"), ("liable", "exempt"), ("exempt", "liable"),
          ("pure", "impure"), ("impure", "pure"), ("valid", "invalid"), ("invalid", "valid"),
          ("obligated", "exempt"), ("before", "after"), ("after", "before"), ("first", "last"),
          ("is not", "is"), ("does not", "does indeed"), ("may not", "may"), ("cannot", "can"),
          ("must", "need not"), ("always", "never"), ("never", "always")]


def seed_error(paragraphs: list[str], kind: str, seed: str) -> tuple[list[str], dict] | None:
    """The translation with one known error planted: kind "omission" (a
    sentence dropped from the middle), "number" (a number changed) or "flip"
    (a ruling or negation reversed). None when this text has no place for it.
    Returns (paragraphs, {"id", "kind", "was", "now"})."""
    rng = random.Random(seed + kind)
    order = list(range(len(paragraphs)))
    rng.shuffle(order)
    for i in order:
        text = paragraphs[i]
        if kind == "omission":
            sents = _SENT.split(text)
            mid = [k for k in range(1, len(sents) - 1) if len(sents[k].split()) >= 7]
            if mid:
                k = rng.choice(mid)
                new = " ".join(sents[:k] + sents[k + 1:])
                return ([*paragraphs[:i], new, *paragraphs[i + 1:]],
                        {"id": f"p{i + 1}", "kind": kind, "was": sents[k], "now": ""})
            continue
        if kind == "number":
            ms = list(re.finditer(r"\b\d+\b", text))
            ms = [m for m in ms if not re.match(r"\s*[:)\]]", text[m.end():m.end() + 2])] or ms
            if ms:
                m = rng.choice(ms)
                now = str(int(m.group()) + rng.choice([1, 2, 3, 10]))
            else:
                ws = [m for w in _NUMWORDS for m in re.finditer(rf"\b{w}\b", text)]
                if not ws:
                    continue
                m = rng.choice(ws)
                now = rng.choice([w for w in _NUMWORDS if w != m.group()])
        else:
            ws = [(m, b) for a_, b in _FLIPS for m in re.finditer(rf"\b{a_}\b", text)]
            if not ws:
                continue
            m, now = rng.choice(ws)
        new = text[:m.start()] + now + text[m.end():]
        return ([*paragraphs[:i], new, *paragraphs[i + 1:]],
                {"id": f"p{i + 1}", "kind": kind, "was": m.group(), "now": now})
    return None


def caught(seed: dict, before: list[dict], after: list[dict]) -> bool:
    """Did the judge find the planted error: a new error in that paragraph of
    the right kind (omission for a dropped sentence; accuracy for a changed
    number or ruling), or one that quotes the changed words."""
    old = Counter((e["id"], e["category"]) for e in before)
    want = "omission" if seed["kind"] == "omission" else "accuracy"
    words = [w for w in (seed["now"], seed["was"][:40]) if w]
    for e in after:
        if e["id"] != seed["id"]:
            continue
        key = (e["id"], e["category"])
        quoted = any(w.lower() in (e["translation"] + " " + e["why"]).lower() for w in words) and seed["kind"] != "omission"
        if quoted and e["category"] in ("accuracy", "terminology", "addition"):
            return True
        if e["category"] == want:
            if old[key] > 0:
                old[key] -= 1
                continue
            return True
    return False


def cmd_calibrate(a) -> int:
    """Plant errors in a run's translations and ask the judge again."""
    cache = Path(a.cache)
    run = read_json(Path(a.from_run) / "results.json")
    if not run:
        print("no results.json in", a.from_run)
        return 2
    passages = {passage_hash(p): p for p in load_passages(cache, a.manifest)}
    prov = judge_provider(a)
    state = {"n": 0, "limit": a.max_requests}
    kinds = ["omission", "number", "flip"]
    cases, k = [], 0
    for row in run["passages"]:
        if len(cases) >= a.n:
            break
        p, res = passages.get(row["hash"]), row
        if p is None or not row.get("judge"):
            continue
        for kind in kinds[k % 3:] + kinds[:k % 3]:
            made = seed_error(res["translation"], kind, row["hash"])
            if made:
                break
        else:
            continue
        k += 1
        try:
            j = judge(p, res["source"], made[0], prov, a, cache, state)
        except Budget as e:
            print(e)
            break
        hit = caught(made[1], row["judge"]["errors"], j["errors"])
        cases.append({"ref": row["ref"], **made[1], "caught": hit, "penalty_before": row["judge"]["penalty"],
                      "penalty_after": j["penalty"]})
        print(f"  {row['ref']}: {made[1]['kind']} {'caught' if hit else 'MISSED'} "
              f"(penalty {row['judge']['penalty']} -> {j['penalty']})", flush=True)
    by = defaultdict(list)
    for c in cases:
        by[c["kind"]].append(c["caught"])
    out = {"judge": f"{a.judge_provider}/{a.judge_model or 'default'}", "cases": len(cases),
           "recall": round(sum(c["caught"] for c in cases) / len(cases), 3) if cases else None,
           "penalty_rose": round(sum(c["penalty_after"] > c["penalty_before"] for c in cases) / len(cases), 3)
           if cases else None,
           "by_kind": {kd: f"{sum(v)}/{len(v)}" for kd, v in by.items()}, "requests": state["n"]}
    print(json.dumps(out, indent=1))
    # the planted sentences are text of the translation: kept with the run, outside the repository
    write_json(Path(a.from_run) / "calibration.json", dict(out, detail=cases))
    # and under the judge's name, so several judges' answers to the same planted errors can be set side by side
    name = re.sub(r"[^A-Za-z0-9.-]+", "_", a.judge_model or a.judge_provider)
    write_json(Path(a.from_run) / f"calibration-{name}.json", dict(out, detail=cases))
    return 0


# ---------------------------------------------------------------- run / compare

def cmd_run(a) -> int:
    from preserved_translations import styles
    from preserved_translations.styles import packs
    cache = Path(a.cache)
    split = getattr(a, "split", None) or "held"
    passages = choose(load_passages(cache, a.manifest), a.per_genre,
                      set(a.genres.split(",")) if a.genres else None, a.limit, getattr(a, "skip", 0) or 0, split)
    if not passages:
        print("no passages in the cache: run `fetch` first")
        return 2
    sty = styles.get(a.style)
    fixed = list(packs.load(a.glossary or ())[0]) + list(sty.glossary)
    conv = conventions_of(a, sty, sty.target or "English")
    state = {"n": 0, "limit": a.max_requests}
    jstate = {"n": 0, "limit": a.max_judge_requests}
    jprov = judge_provider(a) if a.judge else None
    rows, results, stopped = [], [], ""
    kept_run = None
    if getattr(a, "from_run", None):
        # judging only: the translations another run kept (results.json), whatever wording made them
        kept_run = read_json(Path(a.from_run) / "results.json")
        if not kept_run:
            print("no results.json in", a.from_run)
            return 2
        have = {r["hash"]: r for r in kept_run["passages"]}
        left = [p["ref"] for p in passages if passage_hash(p) not in have]
        passages = [p for p in passages if passage_hash(p) in have]
        if left:
            print(f"{len(left)} of the chosen passages are not in {a.from_run} and are left out", flush=True)
        for k in ("provider", "model", "style", "glossary", "chunk_chars", "edit_pass", "audit_pass", "profile",
                  "noise", "strip_points", "src"):
            if k in (kept_run.get("config") or {}):
                setattr(a, k, kept_run["config"][k])        # the run is named after the translator that made them

    def one(p):
        if kept_run is not None:
            r = have[passage_hash(p)]
            res = {"ref": r["ref"], "hash": r["hash"], "source": r["source"], "translation": r["translation"],
                   "terms": r.get("terms"), "flags": {}, "missing": [], "requests": r.get("requests", 0),
                   "seconds": r.get("seconds", 0), "check_found": r.get("check_found", []), "made": r.get("made"),
                   "cached": True}
        else:
            res = translate_passage(p, a, cache, state)
        row = score_passage(p, res, fixed, sty.target or "English", conv)
        row["hash"], row["split"] = res["hash"], p.get("split") or "held"
        row["made"], row["kept"] = res.get("made"), bool(res.get("cached"))   # when it was translated (None: not known)
        if jprov is not None and any(res["translation"]):
            try:
                j = judge(p, res["source"], res["translation"], jprov, a, cache, jstate)
                row.update(mqm=j["mqm"], err_per_1000w=j["err_per_1000w"])
                row["judge"] = j
            except Budget as e:
                print(e, flush=True)
            except Exception as e:  # noqa: BLE001 - the free scores stand without the judge
                print(f"  judge failed on {p['ref']}: {e}", flush=True)
        return res, row

    from concurrent.futures import ThreadPoolExecutor
    with counted_provider(state), ThreadPoolExecutor(max(1, a.jobs)) as pool:
        for p, fut in [(p, pool.submit(one, p)) for p in passages]:
            try:
                res, row = fut.result()
            except Budget as e:  # the passages already under way finish; the rest are left
                stopped = str(e)
                continue
            except Exception as e:  # noqa: BLE001 - one passage that fails does not lose the run
                print(f"  {p['ref']}: failed ({type(e).__name__}: {e})", flush=True)
                continue
            rows.append(row)
            results.append(res)
            print(f"{p['genre']:10s} {p['ref']:40s} det {det_score(row)} chrF {row['chrf']}"
                  + (f" mqm {row['mqm']}" if "mqm" in row else ""), flush=True)
    if stopped:
        print(stopped, flush=True)
    if not rows:
        return 2
    cons = consistency(results)
    summary = summarise(rows, cons)
    out = Path(a.out)
    config = {k: getattr(a, k) for k in ("provider", "model", "style", "glossary", "chunk_chars", "edit_pass",
                                         "audit_pass", "profile", "noise", "strip_points", "src",
                                         "judge_provider", "judge_model")}
    config["judge"] = bool(a.judge)
    config["conventions"] = conv
    config["split"] = split
    config["take"] = getattr(a, "take", None) or 1
    config["prompt"] = prompt_id(a) if kept_run is None else (kept_run.get("config") or {}).get("prompt", "")
    config["from_run"] = str(getattr(a, "from_run", None) or "")
    config["code_of"] = os.environ.get(CODE_ENV, "")
    by_split = split_lines(rows)
    # summary.json has numbers and refs only; results.json also holds the texts (keep OUT outside the repository)
    write_json(out / "summary.json", {
        "config": config, "summary": summary, "by_split": by_split, "consistency": cons,
        "requests": {"translate": state["n"], "judge": jstate["n"]}, "stopped": stopped,
        "passages": [{k: v for k, v in r.items() if k != "judge"} for r in rows]})
    write_json(out / "results.json", {"config": config, "passages": [
        dict(r, source=res["source"], translation=res["translation"], terms=res.get("terms"),
             **({"markers": res["markers"]} if res.get("markers") else {}))
        for r, res in zip(rows, results)]})
    print()
    print(table(summary))
    print()
    for name, b in by_split.items():
        print(f"{SPLIT_NAMES[name]}: {b['passages']} passages"
              + (f", {b['errors']} judge errors ({b['major']} major or worse), "
                 f"{b['err_per_1000w']:.2f} weighted errors / 1000 words" if b.get("err_per_1000w") is not None else "")
              + (f", chrF {b['chrf']:.1f}" if b.get("chrf") is not None else ""))
    if "held" not in by_split:
        print("no held-out passage in this run: these numbers are of passages a prompt may have been tuned on")
    print(f"\noverall {summary['ALL']['overall']}  consistency {cons['probe_consistency']} "
          f"({cons['probe_words']} recurring words; mixed: {', '.join(cons['mixed']) or 'none'})")
    mk = [res["markers"] for res in results if res.get("markers")]
    if mk:
        tot = {k: sum(m[k] for m in mk) for k in ("sent", "in_translation", "put_back_by_program",
                                                  "at_clause_end_in_source", "of_them_at_clause_end")}
        tot["passages_in_order"] = sum(m["order_ok"] for m in mk)
        tot["passages"] = len(mk)
        tot["mean_drift"] = mean([m["mean_drift"] for m in mk])
        tot["worst_drift"] = max((m["worst_drift"] or 0) for m in mk)
        tot["by_genre"] = {}
        for res, row in zip(results, rows):
            if res.get("markers"):
                g = tot["by_genre"].setdefault(row["genre"], {"sent": 0, "in_translation": 0, "put_back_by_program": 0})
                for k in g:
                    g[k] += res["markers"][k]
        data = read_json(out / "summary.json")
        data["markers"] = tot
        write_json(out / "summary.json", data)
        print("note markers: " + json.dumps(tot, ensure_ascii=False))
    print(f"requests: {state['n']} translate, {jstate['n']} judge; wrote {out / 'summary.json'}")
    if getattr(a, "against", None):
        v = against(Path(a.against), out, read_json(Path(getattr(a, "spread", None) or SPREAD)),
                    getattr(a, "fresh_hours", None) or FRESH_HOURS)
        print()
        print(v["text"])
        data = read_json(out / "summary.json")
        data["against"] = {k: x for k, x in v.items() if k != "text"}
        write_json(out / "summary.json", data)
        return 0 if v["verdict"] == "better" else 3
    return 0


# ---------------------------------------------------------------- how much a score moves by itself

SPREAD = HERE / "spread.json"
FRESH_HOURS = 24.0


def held_line(run: dict) -> dict:
    """Judge errors of a run's held-out passages (results.json):
    {"refs", "errors", "major", "penalty", "words", "weighted"} with
    "per" = errors by passage; None when a passage was not judged."""
    rows = [r for r in (run or {}).get("passages") or [] if (r.get("split") or "held") == "held"]
    if not rows or any(not r.get("judge") for r in rows):
        return {}
    per = {r["ref"]: r["judge"]["errors"] for r in rows}
    errs = [e for es in per.values() for e in es]
    words = sum(len(x.split()) for r in rows for x in r.get("source") or [])
    return {"refs": list(per), "per": per, "errors": len(errs),
            "major": sum(e.get("severity") in ("major", "critical") for e in errs),
            "penalty": sum(SEVERITY[e["severity"]] for e in errs), "words": words,
            "weighted": round(mean([r.get("err_per_1000w") for r in rows]) or 0.0, 3)}


def only(line: dict, refs) -> dict:
    """The same line over some of its passages."""
    per = {r: line["per"][r] for r in line["refs"] if r in refs}
    errs = [e for es in per.values() for e in es]
    return dict(line, refs=list(per), per=per, errors=len(errs),
                major=sum(e.get("severity") in ("major", "critical") for e in errs),
                penalty=sum(SEVERITY[e["severity"]] for e in errs))


def spread_of(runs: list[dict]) -> dict:
    """What several runs of ONE wording on the same passages say about
    chance: the judge's error count, the major ones and the weighted errors
    per 1000 words of each run, and the largest difference between two of
    them. runs: results.json of each."""
    lines = [held_line(r) for r in runs]
    if len(lines) < 2 or not all(lines):
        return {}
    refs = set(lines[0]["refs"]).intersection(*(l["refs"] for l in lines[1:]))
    part = [only(l, refs) for l in lines]
    weighted = []
    for r in runs:
        rows = [x for x in r["passages"] if x["ref"] in refs]
        weighted.append(round(mean([x.get("err_per_1000w") for x in rows]) or 0.0, 3))
    errs = [l["errors"] for l in part]
    m = sum(errs) / len(errs)
    in_all = sum(all(l["per"][ref] for l in part) for ref in refs)
    in_some = sum(any(l["per"][ref] for l in part) for ref in refs)
    return {"passages": len(refs), "runs": len(runs), "errors": errs, "major": [l["major"] for l in part],
            "weighted": weighted, "errors_range": max(errs) - min(errs),
            "major_range": max(l["major"] for l in part) - min(l["major"] for l in part),
            "weighted_range": round(max(weighted) - min(weighted), 3),
            "errors_mean": round(m, 2),
            "errors_sd": round((sum((e - m) ** 2 for e in errs) / (len(errs) - 1)) ** 0.5, 2),
            "passages_with_an_error_in_every_run": in_all, "passages_with_an_error_in_some_run": in_some}


def cmd_spread(a) -> int:
    """Runs of one wording on the same passages, side by side: how far the
    judged errors move with nothing changed. --write keeps the numbers in
    tools/translation_eval/spread.json, where `run --against` reads them."""
    runs = [read_json(Path(x) / "results.json") for x in a.runs]
    if not all(runs):
        print("results.json is missing in one of the folders")
        return 2
    cfg = [r.get("config") or {} for r in runs]
    for k, what in (("model", "translators"), ("judge_model", "judges"), ("prompt", "wordings")):
        vals = {c.get(k) for c in cfg if c.get(k)}
        if len(vals) > 1:
            print(f"these runs have different {what} ({', '.join(sorted(map(str, vals)))}): "
                  "their difference is not run-to-run spread")
            return 2
    same = [x for i, x in enumerate(a.runs) for y in a.runs[:i]
            if [p["translation"] for p in read_json(Path(x) / "results.json")["passages"]]
            == [p["translation"] for p in read_json(Path(y) / "results.json")["passages"]]]
    if same:
        print(f"{same[0]} holds the same translations as an earlier folder: translate afresh (--take 2, --take 3)")
        return 2
    sp = spread_of(runs)
    if not sp:
        print("two runs at least, each judged on its held-out passages")
        return 2
    sp.update(model=cfg[0].get("model"), judge_model=cfg[0].get("judge_model"), prompt=cfg[0].get("prompt") or "",
              when=time.strftime("%Y-%m-%d"))
    print(f"{sp['runs']} runs of one wording, {sp['passages']} held-out passages each "
          f"({sp['model']}, judge {sp['judge_model']})")
    print("| run | judge errors | major or worse | weighted errors / 1000 words |")
    print("|---|---:|---:|---:|")
    for x, e, mj, w in zip(a.runs, sp["errors"], sp["major"], sp["weighted"]):
        print(f"| {Path(x).name} | {e} | {mj} | {w:.2f} |")
    print(f"largest difference between two runs: {sp['errors_range']} errors, {sp['major_range']} major, "
          f"{sp['weighted_range']:.2f} weighted / 1000 words (mean {sp['errors_mean']}, sd {sp['errors_sd']})")
    print(f"passages with an error in every run: {sp['passages_with_an_error_in_every_run']}; in at least one: "
          f"{sp['passages_with_an_error_in_some_run']} of {sp['passages']}")
    if a.write:
        write_json(Path(a.write), sp)
        print(f"wrote {a.write}")
    return 0


def allowed(spread: dict, n: int) -> dict:
    """The run-to-run spread carried over to a run of n passages: a count
    of errors grows with the root of the number of passages, a mean per
    1000 words shrinks with it."""
    f = (n / max(1, spread["passages"])) ** 0.5
    return {"errors": spread["errors_range"] * f, "major": spread.get("major_range", 0) * f,
            "weighted": spread["weighted_range"] / f}


def against(old_out: Path, new_out: Path, spread: dict | None, fresh_hours: float = FRESH_HOURS) -> dict:
    """Is the new run's wording better than the old run's? Said only when
    the comparison can carry it: both runs translated afresh, close together
    in time, by one translator, judged by one judge, on the same held-out
    passages, with two different wordings, and the difference larger than
    what two runs of one wording differ by (spread.json). Otherwise the
    answer is "no verdict" and the reasons. {"verdict": better | worse |
    same | none, "why": [...], "old": {...}, "new": {...}, "text"}."""
    A, B = read_json(Path(old_out) / "results.json"), read_json(Path(new_out) / "results.json")
    why: list[str] = []
    if not A or not B:
        return {"verdict": "none", "why": ["results.json is missing in one of the folders"],
                "text": "no verdict on the change:\n  - results.json is missing in one of the folders"}
    ca, cb = A.get("config") or {}, B.get("config") or {}
    la, lb = held_line(A), held_line(B)
    if not la or not lb:
        why.append("both runs need their held-out passages judged (--judge)")
    for k, what in (("model", "translator"), ("judge_model", "judge")):
        if ca.get(k) != cb.get(k):
            why.append(f"the {what} differs ({ca.get(k)} / {cb.get(k)})")
    if ca.get("prompt") and ca.get("prompt") == cb.get("prompt"):
        why.append("both runs used the same wording: what they differ by is run-to-run spread (see `spread`)")
    elif not ca.get("prompt") or not cb.get("prompt"):
        why.append("a run does not say which wording it used (made by an older tool): run it again")
    if la and lb and set(la["refs"]) != set(lb["refs"]):
        why.append(f"not the same passages ({len(la['refs'])} / {len(lb['refs'])}, "
                   f"{len(set(la['refs']) & set(lb['refs']))} in both)")
    times = [r.get("made") for R in (A, B) for r in R["passages"] if (r.get("split") or "held") == "held"]
    if any(t is None for t in times):
        why.append("a kept translation of unknown age is in one of the runs: translate both wordings afresh "
                   "(--take N keeps a new translation beside the old one)")
    elif times and max(times) - min(times) > fresh_hours * 3600:
        why.append(f"the two runs were translated {(max(times) - min(times)) / 3600:.0f} hours apart "
                   f"(more than {fresh_hours:g}): a kept run against a fresh one is not a comparison; "
                   "translate the old wording afresh (--code-of REV --take N)")
    if not spread or not spread.get("passages"):
        why.append("no measured run-to-run spread (tools/translation_eval/spread.json: see `spread --write`)")
    elif spread.get("model") and spread["model"] != cb.get("model"):
        why.append(f"the spread was measured for {spread['model']}, not for {cb.get('model')}")
    out = {"old": {k: la.get(k) for k in ("errors", "major", "weighted")},
           "new": {k: lb.get(k) for k in ("errors", "major", "weighted")}}
    line = (f"held-out, old wording: {la.get('errors')} judge errors ({la.get('major')} major or worse), "
            f"{la.get('weighted')} weighted / 1000 words; new wording: {lb.get('errors')} ({lb.get('major')}), "
            f"{lb.get('weighted')}") if la and lb else ""
    if why:
        return dict(out, verdict="none", why=why,
                    text="\n".join(x for x in [line, "no verdict on the change:"] + ["  - " + w for w in why] if x))
    lim = allowed(spread, len(lb["refs"]))
    d_err, d_w = lb["errors"] - la["errors"], lb["weighted"] - la["weighted"]
    d_major = lb["major"] - la["major"]
    said = (f"two runs of one wording differ by up to {lim['errors']:.1f} errors, {lim['major']:.1f} major and "
            f"{lim['weighted']:.2f} weighted / 1000 words on {len(lb['refs'])} passages "
            f"(measured on {spread['passages']}, {spread['runs']} runs)")
    if d_err < -lim["errors"] and d_w <= lim["weighted"] and d_major <= lim["major"]:
        verdict, head = "better", "the new wording is better"
    elif d_err > lim["errors"] or d_w > lim["weighted"] or d_major > lim["major"]:
        verdict, head = "worse", "the new wording is WORSE"
    else:
        verdict, head = "same", "no difference outside the run-to-run spread: not shown to be better"
    return dict(out, verdict=verdict, why=[said], allowed={k: round(v, 2) for k, v in lim.items()},
                text=f"{line}\n{head} ({d_err:+d} errors, {d_major:+d} major, {d_w:+.2f} weighted); {said}")


# ---------------------------------------------------------------- the old wording through today's tool

CODE_ENV = "PT_EVAL_CODE_OF"


def code_of(rev: str, cache: Path) -> Path:
    """The preserved_translations package as commit `rev` has it, unpacked
    under CACHE/code/<commit>: the folder to put first on PYTHONPATH so
    this tool translates with that commit's wording and code."""
    import subprocess
    import tarfile
    full = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--verify", rev + "^{commit}"],
                          capture_output=True, text=True, check=True).stdout.strip()
    dest = Path(cache) / "code" / full[:16]
    if not (dest / "preserved_translations" / "__init__.py").exists():
        dest.mkdir(parents=True, exist_ok=True)
        tar = subprocess.run(["git", "-C", str(ROOT), "archive", full, "preserved_translations"],
                             capture_output=True, check=True).stdout
        import io
        with tarfile.open(fileobj=io.BytesIO(tar)) as t:
            t.extractall(dest, filter="data")
    return dest


def rerun_with(rev: str, cache: Path, argv: list[str]) -> int:
    """Run this same command in a new process whose preserved_translations
    is commit `rev`'s."""
    import subprocess
    dest = code_of(rev, cache)
    rest, skip = [], False
    for x in argv:
        if skip:
            skip = False
        elif x == "--code-of":
            skip = True
        elif not x.startswith("--code-of="):
            rest.append(x)
    env = dict(os.environ, PYTHONPATH=str(dest), **{CODE_ENV: rev})
    print(f"translating with the code of {rev} ({dest})", flush=True)
    return subprocess.run([sys.executable, str(Path(__file__).resolve()), *rest], env=env).returncode


# ---------------------------------------------------------------- a judge that made neither translation

_W = re.compile(r"[^\W\d_]{2,}")


def _words_of(s: str) -> set[str]:
    return {w.lower() for w in _W.findall(strip_points(s or ""))}


def same_error(x: dict, y: dict) -> bool:
    """Do two judges mean the same place: the same paragraph, and the
    source words (or, failing those, the translation's words) they quote
    share half of the shorter quotation."""
    if x.get("id") != y.get("id"):
        return False
    for k in ("source", "translation"):
        a, b = _words_of(x.get(k, "")), _words_of(y.get(k, ""))
        if a and b and len(a & b) >= max(1, (min(len(a), len(b)) + 1) // 2):
            return True
    return False


def agreed(lists: list[list[dict]], need: int = 2) -> list[dict]:
    """The errors of one passage that `need` judges at least found, each
    once: [{**the first judge's entry, "found_by": [judge index, ...],
    "severity": the mildest any of them gave}]. lists: one error list per
    judge. An error only one judge reports may be that judge's taste, or
    its leaning towards its own model's work; one two judges report
    independently is less likely either."""
    groups: list[dict] = []
    for j, errs in enumerate(lists):
        for e in errs:
            g = next((g for g in groups if j not in g["found_by"] and any(same_error(e, m) for m in g["members"])),
                     None)
            if g is None:
                groups.append({"members": [e], "found_by": [j]})
            else:
                g["members"].append(e)
                g["found_by"].append(j)
    out = []
    for g in groups:
        if len(g["found_by"]) >= need:
            sev = min((m["severity"] for m in g["members"]), key=lambda s: SEVERITY[s])
            out.append(dict(g["members"][0], severity=sev, found_by=g["found_by"]))
    return out


def agree_runs(runs: list[dict], need: int = 2) -> dict:
    """Runs that hold the SAME translations, each judged by another judge:
    what each judge found and what `need` of them found, over the passages
    all were judged on. {"passages", "words", "judges": [{"judge",
    "errors", "major", "weighted"}], "agreed": {"errors", "major",
    "weighted"}, "per": {ref: [agreed errors]}}; {"error": why} when the
    folders do not hold one set of translations."""
    by = [{r["ref"]: r for r in run["passages"] if r.get("judge")} for run in runs]
    refs = [r for r in by[0] if all(r in b for b in by[1:])]
    if not refs:
        return {"error": "no passage is judged in every run"}
    for ref in refs:
        if any(b[ref]["translation"] != by[0][ref]["translation"] for b in by[1:]):
            return {"error": f"{ref}: the runs do not hold the same translation (judge the kept answers of one run)"}
    words = {ref: max(1, sum(len(s.split()) for s in by[0][ref]["source"])) for ref in refs}

    def line(per: dict) -> dict:
        errs = [e for es in per.values() for e in es]
        return {"errors": len(errs), "major": sum(e["severity"] in ("major", "critical") for e in errs),
                "weighted": round(mean([1000 * sum(SEVERITY[e["severity"]] for e in per[ref]) / words[ref]
                                        for ref in refs]) or 0.0, 2),
                "passages_with_none": sum(not per[ref] for ref in refs)}
    judges = [dict(line({ref: b[ref]["judge"]["errors"] for ref in refs}),
                   judge=(run.get("config") or {}).get("judge_model") or "?") for b, run in zip(by, runs)]
    per = {ref: agreed([b[ref]["judge"]["errors"] for b in by], need) for ref in refs}
    return {"passages": len(refs), "words": sum(words.values()), "need": need, "judges": judges,
            "agreed": line(per), "per": per,
            "translator": (runs[0].get("config") or {}).get("model") or "?"}


def cmd_agree(a) -> int:
    """`agree OUT1 OUT2 [OUT3]`: the same translations judged by several
    judges; counts the errors --need of them found. With --with B1 B2 ...
    (another translator's translations under the same judges, in the same
    order) the two translators stand side by side over the passages both
    have. With --calibration: the planted errors every judge caught."""
    def load(paths):
        runs = [read_json(Path(x) / "results.json") for x in paths]
        return runs if all(runs) else None
    if a.calibration:
        cals = [read_json(Path(x)) for x in a.runs]
        if not all(cals):
            print("a calibration file is missing")
            return 2
        seen = [{(c["ref"], c["kind"], c.get("id")): c["caught"] for c in cal["detail"]} for cal in cals]
        keys = [k for k in seen[0] if all(k in s for s in seen[1:])]
        for cal, s in zip(cals, seen):
            print(f"{cal['judge']}: {sum(s[k] for k in keys)} of {len(keys)} planted errors found")
        n = sum(sum(s[k] for s in seen) >= a.need for k in keys)
        print(f"found by {a.need} judges at least: {n} of {len(keys)}")
        return 0
    sets = [load(a.runs)] + ([load(a.other)] if a.other else [])
    if not all(sets):
        print("results.json is missing in one of the folders")
        return 2
    if len(sets) == 2:      # the passages both translators have under every judge
        both = set.intersection(*({r["ref"] for run in runs for r in run["passages"] if r.get("judge")
                                   if all(any(q["ref"] == r["ref"] and q.get("judge") for q in o["passages"])
                                          for o in runs)} for runs in sets))
        for runs in sets:
            for run in runs:
                run["passages"] = [r for r in run["passages"] if r["ref"] in both]
    res = [agree_runs(runs, a.need) for runs in sets]
    for r in res:
        if r.get("error"):
            print(r["error"])
            return 2
    print(f"{res[0]['passages']} passages, {res[0]['words']} source words; an error counts when "
          f"{a.need} of {len(a.runs)} judges report it at the same place")
    print("| translator | judge | errors | major or worse | weighted / 1000 words | passages with none |")
    print("|---|---|---:|---:|---:|---:|")
    for r in res:
        for j in r["judges"] + [dict(r["agreed"], judge=f"{a.need} judges agree")]:
            print(f"| {r['translator']} | {j['judge']} | {j['errors']} | {j['major']} | {j['weighted']:.2f} | "
                  f"{j['passages_with_none']} |")
    if a.out:
        write_json(Path(a.out), [{k: v for k, v in r.items()} for r in res])
        print(f"wrote {a.out}")
    return 0


def rescore(run: dict, conventions: dict | None) -> dict | None:
    """The free scores of a kept run (results.json) worked out again with
    today's rules, so an old run and a new one are measured alike."""
    if not run or not run.get("passages") or "translation" not in run["passages"][0]:
        return None
    rows = []
    for r in run["passages"]:
        row = score_passage({"ref": r["ref"], "genre": r["genre"], "en": []}, r, [], "English", conventions)
        for k in ("chrf", "chrfpp", "mqm", "err_per_1000w", "glossary_adherence", "requests", "judge"):
            if k in r:
                row[k] = r[k]
            else:
                row.pop(k, None)
        rows.append(row)
    cons = consistency(run["passages"])
    return {"summary": summarise(rows, cons), "consistency": cons, "passages": rows}


def cmd_compare(a) -> int:
    """Two runs side by side: the ALL row of each and the change by genre.
    With results.json in both folders the free scores are worked out again
    with today's rules and the second run's conventions, over the passages
    both runs have."""
    A, B = (read_json(Path(x) / "summary.json") for x in (a.a, a.b))
    if not A or not B:
        print("summary.json is missing in one of the folders")
        return 2
    RA, RB = (read_json(Path(x) / "results.json") for x in (a.a, a.b))
    conv = (B.get("config") or {}).get("conventions") or (A.get("config") or {}).get("conventions")
    if RA and RB and RA.get("passages") and RB.get("passages"):
        both = {r["ref"] for r in RA["passages"]} & {r["ref"] for r in RB["passages"]}
        for R in (RA, RB):
            R["passages"] = [r for r in R["passages"] if r["ref"] in both]
        ra, rb = rescore(RA, conv), rescore(RB, conv)
        if ra and rb:
            print(f"free scores worked out again over the {len(both)} passages both runs have"
                  + (f"; conventions: {json.dumps(conv, ensure_ascii=False)}" if conv else ""))
            A, B = dict(A, **ra), dict(B, **rb)
    keys = ("det_score", "mqm", "err_per_1000w", "chrf", "ratio", "refs_added", "conventions_kept",
            "lead_words_translated", "garbled_words", "requests", "overall")
    print("| genre | " + " | ".join(f"{k} A | B | Δ" for k in keys) + " |")
    print("|---|" + "---:|---:|---:|" * len(keys))
    for g in A["summary"]:
        if g not in B["summary"]:
            continue
        cells = []
        for k in keys:
            x, y = A["summary"][g].get(k), B["summary"][g].get(k)
            d = "-" if x is None or y is None else f"{y - x:+.2f}"
            cells.append(f"{'-' if x is None else f'{x:.2f}'} | {'-' if y is None else f'{y:.2f}'} | {d}")
        print(f"| {g} | " + " | ".join(cells) + " |")
    ca, cb = A.get("consistency") or {}, B.get("consistency") or {}
    if ca.get("probe_consistency") is not None and cb.get("probe_consistency") is not None:
        print(f"consistency of recurring names and terms: {ca['probe_consistency']:.4f} -> "
              f"{cb['probe_consistency']:.4f}; words written two ways: {len(ca.get('mixed') or {})} -> "
              f"{len(cb.get('mixed') or {})} ({', '.join(cb.get('mixed') or {}) or 'none'})")
    pa = {r["ref"]: r for r in A["passages"]}
    moved = [(r.get("mqm", det_score(r)) - pa[r["ref"]].get("mqm", det_score(pa[r["ref"]])), r["ref"])
             for r in B["passages"] if r["ref"] in pa and ("mqm" in r) == ("mqm" in pa[r["ref"]])]
    for d, ref in sorted(moved)[:5]:
        if d < 0:
            print(f"worse: {ref} {d:+.1f}")
    return 0


# ---------------------------------------------------------------- what the requests cost

# USD per million tokens (input, output), Anthropic's list prices; a cache write costs 1.25 of
# input, a cache read 0.1. A model not listed is counted in tokens only.
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.1, 0.5),
          "claude-fable-5-2": (8.0, 40.0)}


def cost_of(usage: dict) -> dict:
    """{model: {requests, input, cache_write, cache_read, output}} with "usd"
    on every model that has a price, and the sum under "total_usd". The
    judge's requests stand under "<model> (judge)", so what translating
    costs can be read apart from what scoring it costs."""
    out, total = {}, 0.0
    for model, u in sorted((usage or {}).items()):
        row = dict(u)
        if model.split(" (")[0] in PRICES:
            pin, pout = PRICES[model.split(" (")[0]]
            row["usd"] = round((u.get("input", 0) + 1.25 * u.get("cache_write", 0) + 0.1 * u.get("cache_read", 0))
                               * pin / 1e6 + u.get("output", 0) * pout / 1e6, 4)
            total += row["usd"]
        out[model] = row
    out["total_usd"] = round(total, 4)
    return out


def report_spend(cache: Path, what: str) -> dict | None:
    """Tokens and cost of this process's Anthropic requests: printed, and
    added to CACHE/spend.jsonl so the cost of a round can be summed."""
    try:
        from preserved_translations.providers import anthropic_provider as AP
    except Exception:  # noqa: BLE001 - no SDK: nothing was asked through it
        return None
    if not AP.USAGE:
        return None
    c = cost_of(AP.USAGE)
    print("tokens: " + "; ".join(f"{m} {u['requests']} requests, in {u['input'] + u['cache_write'] + u['cache_read']}"
                                 f" out {u['output']}" + (f", ${u['usd']:.2f}" if "usd" in u else "")
                                 for m, u in c.items() if isinstance(u, dict)) + f"; total ${c['total_usd']:.2f}")
    path = Path(cache) / "spend.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"when": time.strftime("%Y-%m-%d %H:%M:%S"), "what": what, **c}) + "\n")
    return c


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--cache", default=str(default_cache()), help="texts, translations and judge answers")
        p.add_argument("--manifest", default=str(MANIFEST))

    def judge_args(p):
        p.add_argument("--judge-provider", default="gemini")
        p.add_argument("--judge-model", default=None)
        p.add_argument("--judge-no-reference", action="store_true",
                       help="do not show the judge the published translation")
        p.add_argument("--fresh-judge", action="store_true")

    f = sub.add_parser("fetch", help="fetch the passages named in refs.json and write the manifest")
    common(f)
    f.add_argument("--refs", default=str(REFS))
    f.add_argument("--fresh", action="store_true")
    f.add_argument("--pause", type=float, default=0.3, help="seconds between requests to Sefaria")

    r = sub.add_parser("run", help="translate, score and (with --judge) judge")
    common(r)
    judge_args(r)
    r.add_argument("--provider", default="gemini")
    r.add_argument("--model", default=None)
    r.add_argument("--style", default="general")
    r.add_argument("--glossary", action="append", help="a glossary pack (repeatable)")
    r.add_argument("--convention", action="append", metavar="KEY=CHOICE",
                   help="a book convention over the type's defaults, e.g. divine_name=g-d, names=english (repeatable)")
    r.add_argument("--chunk-chars", type=int, default=None)
    r.add_argument("--edit-pass", action="store_true")
    r.add_argument("--audit-pass", nargs="?", const=True, default=False)
    r.add_argument("--src", default="Hebrew")
    r.add_argument("--profile", choices=("given", "model"), default="given",
                   help="given: title and genre from Sefaria (no request); model: the app's own profile request")
    r.add_argument("--noise", type=float, default=0.0, help="as OCR read it: share of letters damaged, e.g. 0.03")
    r.add_argument("--strip-points", action="store_true", help="send the Hebrew without vowel points")
    r.add_argument("--markers", action="store_true",
                   help="plant note markers in the passages (as the page reader marks them) and report how "
                        "they come back")
    r.add_argument("--lang-hints", action="store_true",
                   help="give the Gemara passages the paragraph language the page reader finds (lang: Aramaic)")
    r.add_argument("--per-genre", type=int, default=None)
    r.add_argument("--skip", type=int, default=0,
                   help="leave out the first N passages of each genre of the chosen set and take the next ones")
    r.add_argument("--split", choices=("held", "tune", "all"), default="held",
                   help="held (default): the passages no prompt was tuned on; tune: those refs.json names "
                        "for tuning; all: both, with a line for each")
    r.add_argument("--genres", default="")
    r.add_argument("--limit", type=int, default=None)
    r.add_argument("--judge", action="store_true")
    r.add_argument("--max-requests", type=int, default=None, help="stop after this many translation requests")
    r.add_argument("--max-judge-requests", type=int, default=None)
    r.add_argument("--jobs", type=int, default=1, help="passages translated at the same time")
    r.add_argument("--fresh", action="store_true", help="translate again even when a kept result exists")
    r.add_argument("--out", required=True, help="folder for summary.json and results.json (outside the repository)")
    r.add_argument("--from-run", metavar="OUT", default=None,
                   help="translate nothing: judge the translations this run kept (another judge over the same "
                        "translations, whatever wording made them)")
    r.add_argument("--take", type=int, default=1,
                   help="the N-th translation of the same passages with the same settings: 2, 3 ... are translated "
                        "and kept beside the first (run-to-run spread; a fresh run of an old wording)")
    r.add_argument("--against", metavar="OUT",
                   help="the run of the OLD wording: after this run, say whether the new wording is better. "
                        "Refused unless both were translated afresh, close in time, by one translator and judge, "
                        "on the same held-out passages, and differ by more than the measured spread")
    r.add_argument("--spread", default=None, help="the measured run-to-run spread (default translation_eval/spread.json)")
    r.add_argument("--fresh-hours", type=float, default=FRESH_HOURS,
                   help="--against: both runs' translations must have been made within this many hours")
    r.add_argument("--code-of", metavar="REV", default=None,
                   help="translate with the preserved_translations of this commit (the old wording through today's tool)")

    c = sub.add_parser("calibrate", help="plant errors in a run's translations; report what the judge finds")
    common(c)
    judge_args(c)
    c.add_argument("--from", dest="from_run", required=True, help="OUT of a run made with --judge")
    c.add_argument("--n", type=int, default=12)
    c.add_argument("--max-requests", type=int, default=None)

    k = sub.add_parser("leaks", help="are the prompts' example sentences taken from an eval text?")
    k.add_argument("--cache", default=str(default_cache()))
    k.add_argument("--manifest", default=str(MANIFEST))

    s_ = sub.add_parser("spread", help="runs of one wording on the same passages: how far the score moves by itself")
    s_.add_argument("runs", nargs="+")
    s_.add_argument("--write", nargs="?", const=str(SPREAD), default=None,
                    help="keep the numbers (default translation_eval/spread.json) for `run --against`")

    g = sub.add_parser("agree", help="the same translations under several judges: the errors two of them find")
    g.add_argument("runs", nargs="+", help="run folders that hold the same translations, one per judge")
    g.add_argument("--with", dest="other", nargs="+", default=None,
                   help="another translator's run folders under the same judges, to set beside the first")
    g.add_argument("--need", type=int, default=2, help="judges that must report an error for it to count")
    g.add_argument("--calibration", action="store_true",
                   help="the arguments are calibration-<judge>.json files: planted errors every judge caught")
    g.add_argument("--out", default=None, help="write the agreed errors here (outside the repository)")

    m = sub.add_parser("compare", help="two runs side by side")
    m.add_argument("a")
    m.add_argument("b")

    a = ap.parse_args(argv)
    if a.cmd == "run" and a.code_of:
        return rerun_with(a.code_of, Path(a.cache), list(sys.argv[1:] if argv is None else argv))
    try:
        return {"fetch": cmd_fetch, "run": cmd_run, "calibrate": cmd_calibrate, "compare": cmd_compare,
                "leaks": cmd_leaks, "spread": cmd_spread, "agree": cmd_agree}[a.cmd](a)
    finally:
        if a.cmd in ("run", "calibrate"):
            report_spend(Path(a.cache), f"{a.cmd} {getattr(a, 'out', None) or getattr(a, 'from_run', '')}")


if __name__ == "__main__":
    sys.exit(main())
