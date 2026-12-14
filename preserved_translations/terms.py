"""The book's word list (work/glossary.json): one way of writing each name
and term for the whole book. The translator adds to it as it goes; a person
(the app's "Word list" window, a chat app through the MCP server) may change
a line, add one or take one out, and later pages follow it."""
from __future__ import annotations

from .library import Book


def _norm(s: str) -> str:
    from .translate import _norm as norm
    return norm(s)


def _clean(s) -> str:
    return " ".join(str(s or "").split())


def list_terms(book: Book) -> list[dict]:
    from .translate import load_glossary
    return [t for t in load_glossary(book.work) if isinstance(t, dict) and t.get("source")]


def set_term(book: Book, source: str, target: str, note: str = "") -> str:
    """Add a term or change how it is written; "added" or "changed"."""
    from .translate import save_glossary
    source, target = _clean(source), _clean(target)
    if not source or not target:
        raise ValueError("a term needs the word as the book writes it and the way to write it in the translation")
    terms = list_terms(book)
    k = _norm(source)
    for t in terms:
        if _norm(t["source"]) == k:
            t.update(target=target, note=_clean(note) or t.get("note", ""), by="person")
            save_glossary(book.work, terms)
            return "changed"
    terms.append({"source": source, "target": target, "note": _clean(note), "first": "", "by": "person"})
    save_glossary(book.work, terms)
    return "added"


def remove_term(book: Book, source: str) -> bool:
    from .translate import save_glossary
    terms = list_terms(book)
    k = _norm(source)
    left = [t for t in terms if _norm(t["source"]) != k]
    if len(left) == len(terms):
        return False
    save_glossary(book.work, left)
    return True


def save_terms(book: Book, rows: list[dict]) -> dict:
    """The whole list as the "Word list" window leaves it: rows of
    {"source", "target", "note"}. A line that was there keeps what else it
    held (the page it was first met on); empty lines and a second line for
    the same word are dropped. Returns counts: added, changed, removed."""
    from .translate import save_glossary
    old = {_norm(t["source"]): t for t in list_terms(book)}
    out, seen, n = [], set(), {"added": 0, "changed": 0, "removed": 0}
    for r in rows:
        source, target, note = _clean(r.get("source")), _clean(r.get("target")), _clean(r.get("note"))
        k = _norm(source)
        if not k or not target or k in seen:
            continue
        seen.add(k)
        was = old.get(k)
        if was is None:
            out.append({"source": source, "target": target, "note": note, "first": "", "by": "person"})
            n["added"] += 1
        elif (_clean(was.get("target")), _clean(was.get("note"))) != (target, note) or was["source"] != source:
            out.append({**was, "source": source, "target": target, "note": note, "by": "person"})
            n["changed"] += 1
        else:
            out.append(was)
    n["removed"] = len([k for k in old if k not in seen])
    if any(n.values()) or len(out) != len(old):
        save_glossary(book.work, out)
    return n
