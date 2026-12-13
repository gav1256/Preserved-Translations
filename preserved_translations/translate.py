"""Step 2: translate the book's text, paragraph by paragraph, in reading order.

The model gets TEXT only (the OCR text the extractor found), never page
images; this module decides what it reads and puts the answer back:

* units: whole paragraphs, in the order a reader reads them (layout
  "paragraphs", from extractor 3). A paragraph that runs on over the page
  (work/flow.json) is sent once, whole, with the page it starts on.
* context: the book's profile (work/book.json: what the book is, so that a
  word with several meanings is read in this book's sense), the glossary
  (work/glossary.json: one rendering per term for the whole book, grown as
  the translation goes), the paragraphs just before (already translated) and
  the text just after.
* output: each paragraph's translation is shared out over the boxes it is
  printed in (columns, pages) by their room, and written per segment to
  work/translations/<page>.json for the renderer; the whole paragraphs per
  page go to work/translations/<page>.paras.json.

Layouts from extractors 1 and 2 (no paragraphs) are translated segment by
segment the same way, each segment counting as a paragraph.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from sefer_ocr import flow
from .prompt import PROFILE_SYSTEM, request_text, system
from .providers import get_provider, parse_json_object

BEFORE_N = 4          # translated paragraphs given as context before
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
    return {a: b for a, b in links}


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


# ---------------------------------------------------------------- profile & glossary

def _norm(s: str) -> str:
    """Compare terms without Hebrew vowel points, cantillation, punctuation or case."""
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if not ("֑" <= c <= "ׇ") and unicodedata.category(c)[0] != "M")
    return re.sub(r"[\W_]+", " ", s).strip().lower()


def load_glossary(work: Path) -> list[dict]:
    p = work / "glossary.json"
    if not p.exists():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    return data.get("terms", data if isinstance(data, list) else [])


def save_glossary(work: Path, terms: list[dict]) -> None:
    (work / "glossary.json").write_text(json.dumps({"terms": terms}, ensure_ascii=False, indent=1), encoding="utf-8")


def merge_terms(terms: list[dict], new: list, page: str) -> int:
    """Add the model's new terms; a term already in the glossary keeps its
    rendering (so the book stays consistent; edit glossary.json to change one)."""
    have = {_norm(t["source"]) for t in terms}
    n = 0
    for t in new or []:
        if not isinstance(t, dict) or not t.get("source") or not t.get("target"):
            continue
        k = _norm(t["source"])
        if not k or k in have:
            continue
        terms.append({"source": t["source"], "target": t["target"], "note": t.get("note", ""), "first": page})
        have.add(k)
        n += 1
    return n


def relevant_terms(terms: list[dict], text: str) -> list[dict]:
    """Glossary entries whose term occurs in the text being translated."""
    t = " " + _norm(text) + " "
    hits = [x for x in terms if (" " + _norm(x["source"]) + " ") in t]
    return [{k: v for k, v in x.items() if k in ("source", "target", "note") and v} for x in hits[:GLOSSARY_MAX]]


def book_profile(work: Path, p, pages, src: str, tgt: str, notes: str = "") -> dict:
    """work/book.json, written once from the opening pages' text when missing.
    Edit it freely: it is sent with every request."""
    bp = work / "book.json"
    if bp.exists():
        prof = json.loads(bp.read_text(encoding="utf-8"))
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
                prof = parse_json_object(p.complete(PROFILE_SYSTEM.format(src=src, tgt=tgt),
                                                    "\n\n".join(sample)[:12000]))
            except Exception as e:  # the translation can go on without it
                print("book profile not made:", e)
        prof.setdefault("source_language", src)
        prof.setdefault("target_language", tgt)
        bp.write_text(json.dumps(prof, ensure_ascii=False, indent=1), encoding="utf-8")
    if notes and notes not in prof.get("notes_from_user", ""):
        prof["notes_from_user"] = (prof.get("notes_from_user", "") + "\n" + notes).strip()
        bp.write_text(json.dumps(prof, ensure_ascii=False, indent=1), encoding="utf-8")
    return prof


# ---------------------------------------------------------------- writing back

def _weight(seg) -> float:
    """Room in a segment: total length of its lines (what the text filled)."""
    return float(sum(max(1, l["bbox"][2] - l["bbox"][0]) for l in seg["lines"])) or 1.0


def _tr_path(work: Path, stem: str) -> Path:
    return work / "translations" / f"{stem}.json"


def _load_tr(work: Path, stem: str) -> dict:
    p = _tr_path(work, stem)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def is_done(work: Path, stem: str) -> bool:
    p = _tr_path(work, stem)
    return p.exists() and not json.loads(p.read_text(encoding="utf-8")).get("_partial")


# ---------------------------------------------------------------- main loop

def translate(work: Path, provider: str = "anthropic", src: str | None = None, tgt: str = "Hebrew",
              notes: str = "", **kw) -> list[str]:
    """Translate every page that has no finished translation yet, in book
    order. Returns the pages still missing (e.g. with the manual provider,
    the page whose answer is awaited and everything after it)."""
    pages = load_pages(work)
    if not pages:
        return []
    src = src or kw.pop("source", None) or pages[0][1].get("source") or "English"
    tgt = kw.pop("target", None) or tgt
    if provider == "manual":
        kw = {"work": work}
    else:
        kw.pop("tgt", None)
        kw.pop("src", None)
    p = get_provider(provider, **kw)
    (work / "translations").mkdir(parents=True, exist_ok=True)
    links = load_links(work, pages)
    byname = {stem: lay for stem, lay in pages}
    pmap = {(stem, para["id"]): para for stem, lay in pages for para in lay["paragraphs"]}
    continued = set(links.values())  # paragraphs that are the rest of one before
    profile = book_profile(work, p, pages, src, tgt, notes)
    terms = load_glossary(work)
    sys_prompt = system(src, tgt)
    before: list[dict] = []
    missing = []

    def chain(stem, pid):
        """The paragraph and its continuations: [(stem, pid), ...]."""
        out = [(stem, pid)]
        while f"{out[-1][0]}/{out[-1][1]}" in links:
            s, q = links[f"{out[-1][0]}/{out[-1][1]}"].split("/")
            out.append((s, q))
        return out

    for k, (stem, lay) in enumerate(pages):
        if is_done(work, stem):
            # context for the next page: this page's last translated paragraphs
            pj = work / "translations" / f"{stem}.paras.json"
            if pj.exists():
                done = json.loads(pj.read_text(encoding="utf-8"))
                for para in lay["paragraphs"]:
                    if para["id"] in done and done[para["id"]]:
                        before.append({"role": role_of(lay, para), "source": para_text(lay, para)[-BEFORE_CHARS:],
                                       "translation": done[para["id"]][-BEFORE_CHARS:]})
                before = before[-BEFORE_N:]
            continue
        if missing:  # translate in order: a later page needs the earlier ones as context
            missing.append(stem)
            continue
        units, req_paras, src_text = [], [], []
        for para in lay["paragraphs"]:
            if f"{stem}/{para['id']}" in continued:
                continue  # its translation came with the page before
            kind = para_kind(lay, para)
            if kind == "skip":
                continue
            ch = chain(stem, para["id"])
            text = " ".join(para_text(byname[s], pmap[(s, q)]) for s, q in ch).strip()
            if not text:
                continue
            item = {"id": para["id"], "role": role_of(lay, para), "text": text}
            if len(ch) > 1:
                item["runs_onto_next_page"] = True
            if kind == "keep":
                item["keep"] = True
            req_paras.append(item)
            src_text.append(text)
            if kind != "keep":
                units.append((para["id"], ch))
        if not units:
            kept = {k2: v for k2, v in _load_tr(work, stem).items() if k2 != "_partial"}
            _tr_path(work, stem).write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")
            continue
        after = []
        if k + 1 < len(pages):
            nstem, nlay = pages[k + 1]
            n = 0
            for para in nlay["paragraphs"]:
                if f"{nstem}/{para['id']}" in continued:
                    continue
                t = para_text(nlay, para)
                if t:
                    after.append({"role": role_of(nlay, para), "text": t[:AFTER_CHARS]})
                    n += len(t)
                if n > AFTER_CHARS:
                    break
        payload = {"book": profile, "glossary": relevant_terms(terms, " ".join(src_text)),
                   "before": before, "paragraphs": req_paras, "after": after}
        user = request_text(payload)
        if provider == "manual":
            reply = p.complete(sys_prompt, user, name=stem)
            if reply is None:
                print(f"waiting for work/answers/{stem}.json (request: work/requests/{stem}.txt)")
                missing.append(stem)
                continue
        else:
            reply = p.complete(sys_prompt, user)
        ans = parse_json_object(reply)
        got = ans.get("translations", ans) if isinstance(ans, dict) else {}
        added = merge_terms(terms, ans.get("terms", []) if isinstance(ans, dict) else [], stem)
        if added:
            save_glossary(work, terms)
        # share each paragraph out over the boxes it is printed in
        per_page: dict[str, dict] = {}
        per_page_paras: dict[str, dict] = {}
        for pid, ch in units:
            text = got.get(pid)
            if text is None:
                print(f"  {stem}: no translation came back for {pid}")
                continue
            text = text if isinstance(text, str) else str(text)
            pieces = [(s, sid) for s, q in ch for sid in pmap[(s, q)]["segs"]]
            segs = [_seg_index(byname[s])[sid] for s, sid in pieces]
            parts = flow.split_text(text, [_weight(sg) for sg in segs])
            for (s, sid), part in zip(pieces, parts):
                per_page.setdefault(s, {})[sid] = part
            for s, q in ch:
                own = [part for (s2, sid), part in zip(pieces, parts) if s2 == s and sid in pmap[(s, q)]["segs"]]
                per_page_paras.setdefault(s, {})[q] = " ".join(own)
            before.append({"role": role_of(lay, pmap[(stem, pid)]),
                           "source": " ".join(para_text(byname[s], pmap[(s, q)]) for s, q in ch)[-BEFORE_CHARS:],
                           "translation": text[-BEFORE_CHARS:]})
        before = before[-BEFORE_N:]
        for s, tr in per_page.items():
            cur = _load_tr(work, s)
            cur.update(tr)
            if s == stem:
                cur.pop("_partial", None)
            elif not is_done(work, s):
                cur["_partial"] = True
            _tr_path(work, s).write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")
        if stem not in per_page:
            cur = _load_tr(work, stem)
            cur.pop("_partial", None)
            _tr_path(work, stem).write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")
        for s, pp in per_page_paras.items():
            pj = work / "translations" / f"{s}.paras.json"
            cur = json.loads(pj.read_text(encoding="utf-8")) if pj.exists() else {}
            cur.update(pp)
            pj.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"translated {stem}: {len(units)} paragraphs" + (f", {added} new glossary terms" if added else ""),
              flush=True)
    return missing
