"""The book's word list (work/glossary.json): one way of writing each name
and term for the whole book. The translator adds to it as it goes; a person
(the app's "Word list" window, a chat app through the MCP server) may change
a line, add one or take one out, and later pages follow it.

The first rendering the translator chose is not the last word:

* uses. After each page is written its paragraphs are read again without a
  model: where the source has a term of the list, does the translation have
  the list's rendering? The counts are kept per page in
  work/audit/terms.json (usage(), refresh()).
* other renderings. When the translator reports a term the list already has
  with another rendering, the list stands, and the other rendering is noted
  on the entry ("variants").
* conflicts(): the terms a person should look at: another rendering was
  proposed, or paragraphs do not have the list's rendering. A term a person
  set that a paragraph does not follow is also listed with that paragraph
  in work/audit/flags.json ("paragraphs to look at"), and the paragraph is
  asked for once more while translating.
* a corrected term. change_term() writes the new rendering, puts it in
  place of the old one wherever the old one stands as written (no model),
  and says which paragraphs are left; retranslate() asks for those
  paragraphs only, and every other paragraph keeps its translation.
"""
from __future__ import annotations

import re
from pathlib import Path

from .files import read_json, write_json
from .library import Book


def _norm(s: str) -> str:
    from .translate import _norm as norm
    return norm(s)


def _clean(s) -> str:
    return " ".join(str(s or "").split())


def list_terms(book: Book) -> list[dict]:
    from .translate import load_glossary
    return [t for t in load_glossary(_work(book)) if isinstance(t, dict) and t.get("source")]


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
            save_glossary(_work(book), terms)
            return "changed"
    terms.append({"source": source, "target": target, "note": _clean(note), "first": "", "by": "person"})
    save_glossary(_work(book), terms)
    return "added"


def remove_term(book: Book, source: str) -> bool:
    from .translate import save_glossary
    terms = list_terms(book)
    k = _norm(source)
    left = [t for t in terms if _norm(t["source"]) != k]
    if len(left) == len(terms):
        return False
    save_glossary(_work(book), left)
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
        save_glossary(_work(book), out)
    return n


# ---------------------------------------------------------------- uses, conflicts, corrections

FLAG = "The word list writes "     # how a reason in flags.json that this module wrote begins


def _work(book) -> Path:
    return Path(getattr(book, "work", book))


def usage_path(work: Path) -> Path:
    return Path(work) / "audit" / "terms.json"


def _load_usage(work: Path) -> dict:
    data = read_json(usage_path(work), {})
    data = data if isinstance(data, dict) else {}
    if not isinstance(data.get("pages"), dict):
        data["pages"] = {}
    if not isinstance(data.get("flagged"), dict):
        data["flagged"] = {}
    return data


def _units(work: Path, pages, links, stems=None):
    """(page, paragraph id, source, translation) of every translated
    paragraph that opens on one of these pages; a paragraph that runs on
    over the page is one unit, under the page it starts on."""
    from . import translate as T
    byname = dict(pages)
    paras = {(stem, p["id"]): p for stem, lay in pages for p in lay.get("paragraphs", [])}
    continued = set(links.values())
    done: dict[str, dict] = {}

    def tr(stem):
        if stem not in done:
            d = read_json(Path(work) / "translations" / f"{stem}.paras.json", {})
            done[stem] = d if isinstance(d, dict) else {}
        return done[stem]
    for stem, lay in pages:
        if stems is not None and stem not in stems:
            continue
        for para in lay.get("paragraphs", []):
            if f"{stem}/{para['id']}" in continued:
                continue
            ch = [(stem, para["id"])]
            while f"{ch[-1][0]}/{ch[-1][1]}" in links:
                a, b = links[f"{ch[-1][0]}/{ch[-1][1]}"].split("/")
                if (a, b) not in paras or (a, b) in ch:
                    break
                ch.append((a, b))
            text = " ".join(str(tr(a).get(b) or "") for a, b in ch).strip()
            if not text:
                continue
            src = " ".join(T.para_text(byname[a], paras[(a, b)]) for a, b in ch).strip()
            if src:
                yield stem, para["id"], src, text


def paragraphs(book, rows: list[dict]) -> list[dict]:
    """The paragraphs named by ROWS ([{"page", "para"}], e.g. a word's
    "missed" in conflicts()), in book order, with their text:
    {"page", "para", "number": the page's place in the book, "of",
    "source", "translation"}."""
    from . import translate as T
    work = _work(book)
    want = {(r["page"], r["para"]) for r in rows}
    if not want:
        return []
    pages = T.load_pages(work)
    place = {stem: n for n, (stem, _) in enumerate(pages, 1)}
    return [{"page": stem, "para": pid, "number": place.get(stem, 0), "of": len(pages), "source": src,
             "translation": text}
            for stem, pid, src, text in _units(work, pages, T.links_of(work, pages), {st for st, _ in want})
            if (stem, pid) in want]


def _sure(term: dict, exact: bool) -> bool:
    """Is the term really in the source? As written: yes. Found under a
    prefix letter (הצדיק for צדיק): when the term's first word has three
    letters or more; a two-letter word under a prefix may be another word."""
    return exact or len(_norm(term["source"]).split(" ")[0]) >= 3


def not_followed(terms: list[dict], source: str, translation: str, person_only: bool = True) -> list[dict]:
    """The entries of the word list that this source has (as written, or
    under a prefix letter) and whose rendering this translation does not have. person_only: only the
    terms a person set (the translator's own choices are its to change)."""
    from . import translate as T
    out = []
    for t, exact in T.terms_in(terms, source):
        if not _sure(t, exact) or not t.get("target") or (person_only and t.get("by") != "person"):
            continue
        if not T.rendered(t["target"], translation):
            out.append(t)
    return out


def reason(term: dict) -> str:
    return f"{FLAG}{term['source']} as '{term['target']}'; this paragraph does not have it"


def note_pages(work: Path, stems, pages=None, links=None, terms=None, fresh: dict | None = None) -> dict:
    """Count again, for these pages, where the word list's terms stand in
    the source and whether the translation has their rendering
    (work/audit/terms.json). A term a person set that a paragraph does not
    follow goes into work/audit/flags.json once (taken off the list there,
    it does not come back unless the term changes or the paragraph is
    translated again: fresh = {page: ids of the paragraphs just translated})."""
    from . import check as chk
    from . import translate as T
    work = Path(work)
    pages = T.load_pages(work) if pages is None else pages
    links = T.links_of(work, pages) if links is None else links
    terms = T.load_glossary(work) if terms is None else terms
    stems = set(stems)
    data = _load_usage(work)
    tally: dict[str, dict] = {st: {} for st in stems}
    wanted: dict[str, dict[str, list[str]]] = {}
    for stem, pid, src, text in _units(work, pages, links, stems):
        for t, exact in T.terms_in(terms, src):
            if not t.get("target") or t.get("by") == "gloss":
                continue        # a word only glossed once in the text is not a rendering to follow
            ok = T.rendered(t["target"], text)
            if not ok and not _sure(t, exact):
                continue        # a short word found only under a prefix letter, not rendered: may be another word
            row = tally[stem].setdefault(T._norm(t["source"]), {"uses": 0, "kept": 0, "missed": []})
            row["uses"] += 1
            if ok:
                row["kept"] += 1
            else:
                row["missed"].append(pid)
                if t.get("by") == "person":
                    wanted.setdefault(stem, {}).setdefault(pid, []).append(reason(t))
    flags = chk.load_flags(work)
    for stem in stems:
        if tally[stem]:
            data["pages"][stem] = tally[stem]
        else:
            data["pages"].pop(stem, None)
        pf = {q: [w for w in ([ws] if isinstance(ws, str) else list(ws)) if not str(w).startswith(FLAG)]
              for q, ws in (flags.get(stem) or {}).items()}
        had = {q: [w for w in ([ws] if isinstance(ws, str) else list(ws)) if str(w).startswith(FLAG)]
               for q, ws in (flags.get(stem) or {}).items()}
        told = set(data["flagged"].get(stem) or [])
        now = set()
        for pid, whys in wanted.get(stem, {}).items():
            for w in whys:
                key = f"{pid}|{w}"
                now.add(key)
                if key not in told or w in had.get(pid, []) or pid in (fresh or {}).get(stem, ()):
                    # new, still on the list, or translated again and still so: shown
                    pf.setdefault(pid, []).append(w)
        if now:
            data["flagged"][stem] = sorted(now)
        else:
            data["flagged"].pop(stem, None)
        pf = {q: ws for q, ws in pf.items() if ws}
        if pf != (flags.get(stem) or {}):
            chk.set_page_flags(work, stem, pf)
    usage_path(work).parent.mkdir(parents=True, exist_ok=True)
    write_json(usage_path(work), data)
    return data


def refresh(book) -> dict:
    """Count the uses again over every translated page (after the list or
    a translation was changed by hand, or for a book translated before the
    uses were counted)."""
    from . import translate as T
    work = _work(book)
    pages = T.load_pages(work)
    data = _load_usage(work)
    for gone in set(data["pages"]) - {st for st, _ in pages}:
        data["pages"].pop(gone, None)
    write_json(usage_path(work), data) if usage_path(work).parent.is_dir() else None
    return note_pages(work, [st for st, _ in pages], pages)


def glossary(book) -> list[dict]:
    """The words the translation explained in brackets where they first
    stand, in alphabetical order: [{"term", "gloss", "source", "page"}],
    what a reader's edition prints as its glossary (glosses.py)."""
    from . import glosses
    return glosses.glossary(list_terms(book))


def usage(book) -> dict[str, dict]:
    """{term (normalised): {"uses", "kept", "missed": [{"page", "para"}]}}
    as last counted: paragraphs whose source has the term, how many of
    them have the list's rendering, and the ones that do not."""
    out: dict[str, dict] = {}
    for stem, rows in sorted(_load_usage(_work(book))["pages"].items()):
        for k, r in rows.items():
            o = out.setdefault(k, {"uses": 0, "kept": 0, "missed": []})
            o["uses"] += int(r.get("uses", 0))
            o["kept"] += int(r.get("kept", 0))
            o["missed"] += [{"page": stem, "para": q} for q in r.get("missed", [])]
    return out


def list_with_usage(book) -> list[dict]:
    """list_terms() with each line's "uses", "kept" and "variants" (other
    renderings the translator proposed: [{"target", "n", "first", "last"}])."""
    use = usage(book)
    out = []
    for t in list_terms(book):
        u = use.get(_norm(t["source"]), {})
        var = [{"target": k, **v} for k, v in (t.get("variants") or {}).items() if isinstance(v, dict)]
        out.append({**{k: v for k, v in t.items() if k != "variants"}, "uses": u.get("uses", 0),
                    "kept": u.get("kept", 0), "variants": sorted(var, key=lambda v: -int(v.get("n", 0)))})
    return out


def conflicts(book, recount: bool = False) -> list[dict]:
    """The terms of the word list a person should look at, the most
    pressing first. Each: {"source", "target", "by" ("person" or
    "translator"), "uses", "kept", "missed": [{"page", "para"}],
    "variants": [{"target", "n", "first", "last"}], "why": [sentences],
    "suggest": a rendering to consider or ""}.

    A term is listed when the translator proposed another rendering for it
    later in the book, or when paragraphs whose source has the term do not
    have the list's rendering (one stray paragraph of a term used ten
    times is not listed for the translator's own terms; it is for a
    person's)."""
    if recount:
        refresh(book)
    use = usage(book)
    out = []
    for t in list_with_usage(book):
        u = use.get(_norm(t["source"]), {"uses": 0, "kept": 0, "missed": []})
        person = t.get("by") == "person"
        misses = len(u["missed"])
        why = []
        if t["variants"]:
            n = sum(int(v.get("n", 0)) for v in t["variants"])
            why.append("the translator proposed another rendering later in the book: "
                       + ", ".join(f"'{v['target']}' ({v.get('n', 1)}x, from {v.get('first', '?')})"
                                   for v in t["variants"][:3]) + (f" ({n} times in all)" if len(t["variants"]) > 3 else ""))
        if misses and (person or misses >= 2 or misses * 3 >= u["uses"]):
            why.append(f"{misses} of the {u['uses']} paragraphs that have this term do not have '{t['target']}'")
        if not why:
            continue
        best = t["variants"][0] if t["variants"] else None
        suggest = best["target"] if best and (int(best.get("n", 0)) >= 2 or misses * 2 >= max(1, u["uses"])) else ""
        out.append({"source": t["source"], "target": t["target"], "note": t.get("note", ""),
                    "by": "person" if person else "translator", "first": t.get("first", ""),
                    "uses": u["uses"], "kept": u["kept"], "missed": u["missed"], "variants": t["variants"],
                    "why": why, "suggest": suggest})
    out.sort(key=lambda c: (c["by"] != "person", -(len(c["missed"]) + sum(int(v.get("n", 0)) for v in c["variants"]))))
    return out


SUGGEST_TIMES = 3      # another rendering proposed this often is offered as the word's rendering


def switch_cost(book, source: str, new: str) -> dict:
    """What changing a term's rendering to NEW would take, before anything
    is changed: {"paragraphs": translated paragraphs whose source has the
    term, "in_place": those where the old rendering stands as written and
    is simply replaced (no model), "again": those left to translate again,
    "pages": the pages those are on (about one request each)}."""
    from . import translate as T
    work = _work(book)
    k = _norm(source)
    term = next((t for t in list_terms(book) if _norm(t["source"]) == k), None)
    out = {"paragraphs": 0, "in_place": 0, "again": 0, "pages": 0}
    if term is None or not _clean(new):
        return out
    olds = [a.strip() for a in re.split(r"\s*(?:/|;)\s*", re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", term.get("target") or ""))
            if a.strip()]
    pages = T.load_pages(work)
    again = set()
    for stem, pid, src, text in _units(work, pages, T.links_of(work, pages)):
        hit = T.terms_in([term], src)
        if not hit or not _sure(term, hit[0][1]):
            continue
        out["paragraphs"] += 1
        if T.rendered(new, text):
            continue
        swapped, n = _swap(text, olds, _clean(new))
        if n and T.rendered(new, swapped):
            out["in_place"] += 1
        else:
            out["again"] += 1
            again.add(stem)
    out["pages"] = len(again)
    return out


def suggestions(book, recount: bool = False) -> list[dict]:
    """Word-list changes to offer the person, from the book's own record:
    a term for which the translator proposed the same other rendering
    SUGGEST_TIMES times or more, or whose rendering under half of the
    paragraphs that have it keep (four uses at least) while another
    rendering was proposed. Each is the term's conflicts() row with
    "suggest" (the rendering to change to) and "cost" (switch_cost: shown
    before the change is made)."""
    out = []
    for c in conflicts(book, recount):
        best = c["variants"][0] if c["variants"] else None
        if not best:
            continue
        often = int(best.get("n", 0)) >= SUGGEST_TIMES
        unkept = c["uses"] >= 4 and c["kept"] * 2 < c["uses"]
        if often or unkept:
            out.append({**c, "suggest": best["target"], "cost": switch_cost(book, c["source"], best["target"])})
    return out


def affected(book, source: str, loose: bool = False) -> list[dict]:
    """[{"page", "para"}]: the translated paragraphs whose source has this
    term and whose translation does not have its rendering in the word
    list: the ones to translate again after the term was corrected.
    loose: also where a two-letter term is found only under a Hebrew prefix letter."""
    from . import translate as T
    work = _work(book)
    k = _norm(source)
    term = next((t for t in list_terms(book) if _norm(t["source"]) == k), None)
    if term is None:
        return []
    pages = T.load_pages(work)
    out = []
    for stem, pid, src, text in _units(work, pages, T.links_of(work, pages)):
        hit = T.terms_in([term], src)
        if hit and (_sure(term, hit[0][1]) or loose) and not T.rendered(term["target"], text):
            out.append({"page": stem, "para": pid})
    return out


def _swap(text: str, old_forms: list[str], new: str) -> tuple[str, int]:
    """`new` in place of each old rendering standing as a whole word (its
    capital kept at the head of a sentence; "Rambam's" keeps its 's)."""
    n = 0
    for old in sorted(old_forms, key=len, reverse=True):
        pat = re.compile(r"(?<![\w])" + r"\s+".join(re.escape(w) for w in old.split()) + r"(?![\w-])", re.I)

        def one(m):
            got = m.group(0)
            return new[:1].upper() + new[1:] if got[:1].isupper() and not old[:1].isupper() else new
        text, k = pat.subn(one, text)
        n += k
    return text, n


def replace_rendering(book, source: str, old: str, new: str) -> dict:
    """Put the new rendering in place of the old one in every translated
    paragraph whose source has the term, where the old one stands as
    written (whole words; no model is asked). Returns {"paragraphs":
    changed, "places": replaced, "pages": [...]}."""
    from . import translate as T
    work = _work(book)
    olds = [a.strip() for a in re.split(r"\s*(?:/|;)\s*", re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", old or ""))
            if a.strip()]
    new_main = " ".join(re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", new or "").split("/")[0].split())
    res = {"paragraphs": 0, "places": 0, "pages": []}
    if not olds or not new_main or T.same_rendering(old, new):
        return res
    term = [{"source": source, "target": new}]
    for stem, lay in T.load_pages(work):
        pj = work / "translations" / f"{stem}.paras.json"
        done = read_json(pj)
        if not isinstance(done, dict):
            continue
        segs_tr = None
        changed = False
        segs = {sg["id"]: sg for sg in lay.get("segments", [])}
        for para in lay.get("paragraphs", []):
            cur = done.get(para["id"])
            if not isinstance(cur, str) or not cur or not T.terms_in(term, T.para_text(lay, para)):
                continue
            text, n = _swap(cur, olds, new_main)
            if not n:
                continue
            done[para["id"]] = text
            changed = True
            res["paragraphs"] += 1
            res["places"] += n
            if segs_tr is None:
                segs_tr = T._load_tr(work, stem)
            ids = [sid for sid in para["segs"] if sid in segs]
            parts = [_swap(str(segs_tr.get(sid) or ""), olds, new_main)[0] for sid in ids]
            if " ".join(" ".join(parts).replace("**", "").split()) != " ".join(text.replace("**", "").split()):
                # the old rendering ran over two boxes: the paragraph is shared out again
                parts = T.split_boxes(text, [T._weight(segs[sid]) for sid in ids])
            for sid, part in zip(ids, parts):
                segs_tr[sid] = part
        if changed:
            write_json(pj, done)
            write_json(T._tr_path(work, stem), segs_tr)
            res["pages"].append(stem)
    return res


def change_term(book, source: str, target: str, note: str = "") -> dict:
    """A person corrects a term: the word list gets the new rendering, the
    old rendering is replaced where it stands as written, and the uses are
    counted again. Returns {"status": "added" | "changed", "old": the
    rendering before, "replaced": {"paragraphs", "places", "pages"},
    "to_translate_again": [{"page", "para"}]}: the paragraphs that have the
    term and still not its rendering; retranslate() asks for those only."""
    k = _norm(source)
    was = next((t for t in list_terms(book) if _norm(t["source"]) == k), None)
    old = (was or {}).get("target", "")
    status = set_term(book, source, target, note)
    rep = {"paragraphs": 0, "places": 0, "pages": []}
    if was is not None:
        from .translate import save_glossary
        terms = list_terms(book)
        for t in terms:                 # the question is settled: the other renderings are history
            if _norm(t["source"]) == k and t.get("variants"):
                t["earlier"] = sorted({old, *t.pop("variants")} - {t["target"], ""})
        save_glossary(_work(book), terms)
        if old and old != " ".join(target.split()):
            rep = replace_rendering(book, source, old, target)
    refresh(book)
    return {"status": status, "old": old, "replaced": rep, "to_translate_again": affected(book, source)}


def retranslate(book, source: str | None = None, paragraphs: list[dict] | None = None, provider: str = "anthropic",
                **kw) -> dict:
    """Translate again only the paragraphs a corrected term touches
    (affected(book, source)), or the given [{"page", "para"}]; the other
    paragraphs of those pages keep their translations. kw goes to the
    translator (jobs.translate_book for a library book: progress, model...).
    Returns {"asked": [{"page", "para"}], "left": the ones that still do not
    have the rendering}."""
    todo = list(paragraphs) if paragraphs is not None else affected(book, source or "")
    only: dict[str, set] = {}
    for r in todo:
        only.setdefault(r["page"], set()).add(r["para"])
    if only:
        if isinstance(book, Book):
            from . import jobs
            jobs.translate_book(book, provider, only_paras=only, **kw)
        else:
            from .translate import translate
            translate(_work(book), provider, only_paras=only, **kw)
    return {"asked": todo, "left": affected(book, source) if source else []}
