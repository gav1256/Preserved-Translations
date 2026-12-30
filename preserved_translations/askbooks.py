"""Ask your books: questions about the books in the library, answered from
their own text, each answer pointing to the pages it comes from (like a
notebook of your sources).

How it works, all on this computer except the one request to the AI the
person connected:

1. Every paragraph of every page read by OCR is a passage: its text in the
   book's language and, once translated, its translation. A passage knows its
   book, its page (photo and printed page number) and the heading it stands
   under.
2. A search over those passages (BM25, the ranking search engines use) finds
   the ones that fit the question. Words are compared as Find compares them
   (no vowel points, final letters as plain letters, quote marks dropped), and
   a Hebrew word is also found without its one- or two-letter prefixes
   (ו ה ב ל מ ש כ). A question in English finds Hebrew pages through their
   translations; before searching, the AI can also turn the question into
   search words in the book's own language (terms()).
3. The AI gets the question, the earlier turns of the chat, what each book is
   (its profile and headings) and the passages found, as TEXT only (never a
   page image, as everywhere in this program), and answers from them alone,
   citing them as [1], [2]. The answer comes back with the places it cites, so
   the app can open each one.

Nothing is sent anywhere by searching. Only ask() sends text, to the back-end
the person set up (their own key, or a local model).
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from .learn import LearnBook, find_norm, is_rtl

HEB_PREFIX = "והבלמשכ"
STOP = set("""a an and are as at be by for from has have in is it its of on or that the this to was were with
what which who whom why how when where does do did not no""".split()) | {
    find_norm(w) for w in "של את על אל כי גם הוא היא הם זה זו זאת אשר עם לא אם או כל מה כמו יש אין".split()}

ANSWER_SYSTEM = """You answer questions about the person's own books, from the books' text only.
You receive JSON with:
- "books": the books searched: title, what the book is (its profile), and some of its headings.
- "passages": numbered passages found in the books for this question. Each has the book, the page,
  the heading it stands under, "text" (the book's own words, from OCR: it can have OCR errors) and
  "translation" (into {tgt}; "" if not translated yet).
- "chat": the earlier questions and answers of this conversation (for follow-up questions).
- "question": what the person asks now.

Rules:
- Answer in the language of the question, from the passages and the books' profiles only. Do not
  add facts the passages do not hold. If they do not answer the question, say so plainly and say what
  they do hold that comes nearest.
- Cite every statement with the numbers of the passages it comes from, in square brackets: [2] or
  [1][4]. Cite only numbers that are in "passages".
- When you quote the book, quote its own words (and give their meaning when the question is not in
  the book's language).
- Be concise: a short answer first, then the details.

Answer with ONLY a JSON object: {{"answer": "<your answer, with [n] citations>"}}"""

TERMS_SYSTEM = """You help search scanned books for passages that answer a question. The books are
written in {src}; their translations are in {tgt}. You receive JSON with the question, the earlier
questions of the chat, and the titles of the books.
Give the words most likely to be printed in passages that answer it: names, terms and short phrases,
in {src} as the books would print them (also their common spellings and abbreviations), and in {tgt}.
At most 16 search terms, most useful first.
Answer with ONLY a JSON object: {{"terms": ["...", "..."]}}"""


# ---------------------------------------------------------------- words

def tokens(text: str) -> list[str]:
    """Words of a text as the search compares them (find_norm), without stop words."""
    return [t for t in find_norm(text).split() if t not in STOP and (len(t) > 1 or t.isdigit())]


def forms(tok: str) -> list[str]:
    """A word and the forms it is also found by: a Hebrew word without one or
    two prefix letters (ובבית -> בבית, בית), keeping at least 2 letters."""
    out = [tok]
    if "\u05d0" <= tok[:1] <= "\u05ea":
        t = tok
        for _ in range(2):
            if len(t) > 3 and t[0] in HEB_PREFIX:
                t = t[1:]
                out.append(t)
            else:
                break
    return out


# ---------------------------------------------------------------- passages

@dataclass
class Passage:
    book_id: str
    book: str
    stem: str          # the page photo (work/layout/<stem>.json)
    page: str          # what the person calls the page: printed page number, or photo number
    pid: str
    text: str
    translation: str
    heading: str = ""
    n: int = 0         # number in an answer's list, from 1

    def ref(self) -> str:
        return f"{self.book}, page {self.page}"


@dataclass
class BookIndex:
    """The passages of one book and their word counts."""
    book_id: str
    title: str
    src: str
    tgt: str
    profile: dict
    headings: list[str]
    passages: list[Passage]
    tfs: list[Counter] = field(default_factory=list)
    lens: list[int] = field(default_factory=list)
    signature: tuple = ()


def _signature(work: Path) -> tuple:
    """Changes when a page is read again or translated."""
    out = []
    for sub in ("layout", "translations"):
        d = work / sub
        if d.is_dir():
            fs = list(d.glob("*.json"))
            out.append((len(fs), max((f.stat().st_mtime_ns for f in fs), default=0)))
    return tuple(out)


def _page_name(i: int, lay: dict) -> str:
    from .website import _printed
    pr = [p["label"] for p in _printed(lay)]
    return "–".join(pr) + f" (photo {i + 1})" if pr else str(i + 1)


def build_index(work: Path, book_id: str, title: str, src: str = "", tgt: str = "") -> BookIndex:
    lb = LearnBook(Path(work), src, tgt)
    prof = {k: v for k, v in lb.profile().items() if k in ("title", "author", "genre", "subject", "period",
                                                             "style", "notes") and v}
    passages, headings = [], []
    head = ""
    for i, stem in enumerate(lb.stems):
        try:
            lay = lb.layout(stem)
            paras = lb.paragraphs(stem)
        except (ValueError, OSError, KeyError):
            continue
        page = _page_name(i, lay)
        for p in paras:
            if p["heading"]:
                head = p["source"].strip()[:120]
                if len(headings) < 400:
                    headings.append(head)
            passages.append(Passage(book_id, title, stem, page, p["id"], p["source"],
                                    "" if p["keep"] else p["translation"], head))
    idx = BookIndex(book_id, title, lb.src, lb.tgt, prof, headings, passages, signature=_signature(Path(work)))
    for p in passages:
        head = "" if p.heading == p.text.strip()[:120] else p.heading   # a heading is counted once
        toks = [f for t in tokens(f"{head} {p.text} {p.translation}") for f in forms(t)]
        idx.tfs.append(Counter(toks))
        idx.lens.append(len(toks))
    return idx


_CACHE: dict[str, BookIndex] = {}


def book_index(book, src: str = "", tgt: str = "") -> BookIndex:
    """The index of a library Book (anything with .id, .title and .work), kept
    in memory until a page of it changes."""
    key = str(Path(book.work).resolve())
    sig = _signature(Path(book.work))
    got = _CACHE.get(key)
    if got is None or got.signature != sig or got.title != book.title:
        got = _CACHE[key] = build_index(book.work, book.id, book.title, src, tgt)
    return got


# ---------------------------------------------------------------- search

def search(indexes: list[BookIndex], query: str, extra: list[str] | None = None, limit: int = 12,
           k1: float = 1.4, b: float = 0.75) -> list[Passage]:
    """The passages that fit the query best, best first (BM25 over every book
    given). extra: more search terms (from terms()), counted at half weight. A
    phrase of the query found as it stands adds to a passage's score."""
    weights: Counter = Counter()
    for t in tokens(query):
        for k, f in enumerate(forms(t)):
            weights[f] = max(weights[f], 1.0 if k == 0 else 0.6)
    for term in extra or []:
        for t in tokens(term):
            for k, f in enumerate(forms(t)):
                weights[f] = max(weights[f], 0.5 if k == 0 else 0.3)
    if not weights:
        return []
    docs = [(ix, i) for ix in indexes for i in range(len(ix.passages))]
    if not docs:
        return []
    n = len(docs)
    avg = sum(ix.lens[i] for ix, i in docs) / n or 1
    df = Counter()
    for ix, i in docs:
        for t in weights:
            if t in ix.tfs[i]:
                df[t] += 1
    phrases = [find_norm(x) for x in [query, *(extra or [])] if len(find_norm(x).split()) > 1]
    scored = []
    for ix, i in docs:
        tf, ln, s = ix.tfs[i], ix.lens[i], 0.0
        for t, w in weights.items():
            f = tf.get(t)
            if f:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += w * idf * f * (k1 + 1) / (f + k1 * (1 - b + b * ln / avg))
        if s and phrases:
            p = ix.passages[i]
            body = find_norm(f"{p.text} {p.translation}")
            s *= 1 + 0.5 * sum(1 for ph in phrases if ph in body)
        if s > 0:
            scored.append((s, ix, i))
    scored.sort(key=lambda x: -x[0])
    return [ix.passages[i] for _, ix, i in scored[:limit]]


# ---------------------------------------------------------------- asking

@dataclass
class Answer:
    question: str
    answer: str
    sources: list[Passage]     # the passages the AI was given, numbered from 1
    terms: list[str] = field(default_factory=list)

    def cited(self) -> list[Passage]:
        """The passages the answer cites, in the order they are first cited."""
        out = []
        for m in re.finditer(r"\[(\d+)\]", self.answer):
            k = int(m.group(1))
            if 1 <= k <= len(self.sources) and self.sources[k - 1] not in out:
                out.append(self.sources[k - 1])
        return out

    def to_json(self) -> dict:
        return {"question": self.question, "answer": self.answer, "terms": self.terms,
                "sources": [asdict(p) for p in self.sources]}

    @classmethod
    def from_json(cls, d: dict) -> "Answer":
        return cls(d.get("question", ""), d.get("answer", ""),
                   [Passage(**p) for p in d.get("sources", [])], d.get("terms", []))


def _clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + " …"


def terms(provider, indexes: list[BookIndex], question: str, chat: list[Answer]) -> list[str]:
    """Search words for the question in the books' own language, from the AI.
    [] if it fails (the question's own words are searched anyway)."""
    from .providers import parse_json_object
    src = ", ".join(dict.fromkeys(ix.src for ix in indexes)) or "Hebrew"
    tgt = ", ".join(dict.fromkeys(ix.tgt for ix in indexes)) or "English"
    user = {"question": question, "earlier_questions": [a.question for a in chat[-3:]],
            "books": [ix.title for ix in indexes][:20]}
    try:
        ans = parse_json_object(provider.complete(TERMS_SYSTEM.format(src=src, tgt=tgt),
                                                  json.dumps(user, ensure_ascii=False)), salvage=False)
    except Exception:
        return []
    got = ans.get("terms") if isinstance(ans, dict) else None
    return [str(t).strip() for t in got if str(t).strip()][:16] if isinstance(got, list) else []


def request(indexes: list[BookIndex], question: str, found: list[Passage], chat: list[Answer],
            budget: int = 30000) -> tuple[str, str]:
    """(system, user) for the answer: text only."""
    tgt = ", ".join(dict.fromkeys(ix.tgt for ix in indexes)) or "English"
    books = [{"title": ix.title, **({"profile": ix.profile} if ix.profile else {}),
              **({"headings": ix.headings[:60]} if ix.headings else {})} for ix in indexes[:20]]
    used, passages = 0, []
    for k, p in enumerate(found, 1):
        p.n = k
        text, tr = _clip(p.text, 2500), _clip(p.translation, 2500)
        used += len(text) + len(tr)
        passages.append({"n": k, "book": p.book, "page": p.page, **({"heading": p.heading} if p.heading else {}),
                         "text": text, "translation": tr})
        if used > budget:
            break
    history = [{"question": a.question, "answer": _clip(a.answer, 1500)} for a in chat[-4:]]
    user = {"books": books, "passages": passages, "chat": history, "question": question}
    return ANSWER_SYSTEM.format(tgt=tgt), json.dumps(user, ensure_ascii=False, indent=1)


def ask(provider, books: list[BookIndex], question: str, chat: list[Answer] | None = None,
        limit: int = 12, find_terms: bool = True) -> Answer:
    """Answer a question from the books with a back-end (anything with
    complete(system, user) -> str). chat: the earlier answers of this
    conversation, for follow-up questions."""
    from .providers import parse_json_object
    chat = chat or []
    question = question.strip()
    if not question:
        raise ValueError("ask a question first")
    if not any(ix.passages for ix in books):
        raise ValueError("no pages have been read yet: run Read pages first")
    extra = terms(provider, books, question, chat) if find_terms else []
    query = question
    if chat and len(tokens(question)) < 4:   # a short follow-up ("and on which page?") searches with the last question
        query = f"{chat[-1].question} {question}"
    found = [replace(p, n=0) for p in search(books, query, extra, limit=limit)]   # copies: numbered for this answer
    if len(found) < 3 and len(books) == 1:   # a broad question about one book: its opening pages
        found += [replace(p, n=0) for p in books[0].passages[:8] if p not in found]
    system, user = request(books, question, found, chat)
    found = [p for p in found if p.n]
    reply = provider.complete(system, user)
    try:
        ans = parse_json_object(reply, salvage=False)
        text = str(ans.get("answer") or "").strip() if isinstance(ans, dict) else ""
    except ValueError:
        text = reply.strip()
    if not text:
        raise RuntimeError("the model sent an empty answer")
    return Answer(question, text, found, extra)


# ---------------------------------------------------------------- the chat, kept

def chat_path(library_root: Path) -> Path:
    return Path(library_root) / "_ask" / "chats.json"


def load_chats(library_root: Path) -> dict[str, list[Answer]]:
    """Kept conversations by scope ("" = all books, else a book id)."""
    p = chat_path(library_root)
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (ValueError, OSError):
        return {}
    return {k: [Answer.from_json(a) for a in v] for k, v in data.items() if isinstance(v, list)}


def save_chats(library_root: Path, chats: dict[str, list[Answer]], keep: int = 50) -> None:
    from .files import write_json
    p = chat_path(library_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    write_json(p, {k: [a.to_json() for a in v[-keep:]] for k, v in chats.items() if v})


# ---------------------------------------------------------------- shown

def answer_html(a: Answer, turn: int = 0) -> str:
    """The answer as HTML: each [n] a link (ask:<turn>:<n>) to the page it
    cites, and the cited places listed under it."""
    import html as H
    body = H.escape(a.answer).replace("\n", "<br>")
    body = re.sub(r"\[(\d+)\]", lambda m: f'<a href="ask:{turn}:{m.group(1)}"><sup>[{m.group(1)}]</sup></a>'
                  if 1 <= int(m.group(1)) <= len(a.sources) else m.group(0), body)
    d = "rtl" if is_rtl(a.answer) else "ltr"
    out = [f'<div dir="{d}">{body}</div>']
    cited = a.cited()
    if cited:
        out.append('<div style="color:#555; margin-top:6px">')
        for p in cited:
            snip = H.escape(_clip(p.text, 160))
            out.append(f'<div><a href="ask:{turn}:{p.n}">[{p.n}] {H.escape(p.ref())}</a> '
                       f'<span dir="{"rtl" if is_rtl(p.text) else "ltr"}">{snip}</span></div>')
        out.append("</div>")
    return "".join(out)
