"""Head twins: one question for the whole book.

A running head is the same few words on many pages. Where OCR misreads a
word of it the same way page after page (שעד for שער: ד for ר in a display
face), the book has two heads that differ in one letter and both stand on
many pages, mixed through the same stretch of the book. No reader can
settle that (the second reader read שעד on those pages too), but the person
can, once: twins() finds such pairs, the window shows one head of each
cut from its page and asks which is printed, and answer() mends every page.

* Two head words are twins when they have the same length (3 letters or
  more) and differ in one letter, each stands in the heads of HEAD_PAGES
  pages (and of one page in a hundred), both stand beside the same word
  (or alone), and their pages are mixed: going through the book the head
  changes from one to the other many times. Two real heads (פרק יא, then
  פרק יב) change once.
* Twins that share a word are one family and one question (שמחה, שטחה,
  שמהה): every other reading becomes the one the person says is printed.
* The answer is kept in book.json ("head_twins"), so pages read later are
  mended too (apply_answers, run with the second look), and "both are
  printed" is not asked again.
* A page already translated keeps its translation. Only the head's box
  changes; where the same head, read right, is translated elsewhere in the
  book, that translation is put in (no request to any model); otherwise the
  head's translation stays as it was.

Each mended head is noted in work/rescan/history.jsonl as "typed, as on
<page shown>" with the rule "head-twin": put back after a re-read, and no
entry of the readers' record (it is the copy of one answer).
"""
from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

from .spots import HEAD_PAGES, HEAD_SHARE, _QUOTE, _letters, _one_off

MIN_LETTERS = 3       # shorter words are numbers as often as words (יא beside יב)
MIXED = 0.2           # the head changes from one twin to the other at least this often (of the rarer one's pages) ...
MIXED_MIN = 3         # ... and at least this many times
SHOW = 6              # heads kept per word to cut a picture from (the first whose page picture is at hand)
RULE = "head-twin"


def cache_path(work: Path) -> Path:
    return Path(work) / "rescan" / "head_twins.json"


def twin_id(words) -> str:
    return "|".join(sorted(words))


def answers(book) -> dict:
    """{twin id: the word that is printed, or "" for "both are printed"}."""
    got = book.info.get("head_twins")
    return dict(got) if isinstance(got, dict) else {}


def _stamp(work: Path) -> list:
    """Number, sizes and times of the layouts: what twins() was counted from."""
    n = size = when = 0
    try:
        with os.scandir(Path(work) / "layout") as it:
            for f in it:
                if f.name.endswith(".json"):
                    st = f.stat()
                    n, size, when = n + 1, size + st.st_size, max(when, st.st_mtime_ns)
    except OSError:
        pass
    return [n, size, when]


def _heads(work: Path):
    """(page key, layout, head box) for every running head of the book, in page order."""
    d = Path(work) / "layout"
    for lp in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            lay = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for sg in lay.get("segments", []) if isinstance(lay, dict) else []:
            if sg.get("role") == "head" and sg.get("id") and sg.get("text"):
                yield lp.stem, lay, sg


def _words(text: str) -> list[str]:
    return [w for w in (_letters(t) for t in str(text or "").translate(_QUOTE).split()) if w]


def find(work: Path, gone: set | None = None) -> list[dict]:
    """The twins of a book, by its layouts alone: [{"id", "words" (the one
    on most pages first), "pages": {word: n}, "keys": {word: [page keys]},
    "show": {word: [[page key, box id, bbox], ...]}, "suggest"}], the
    family on most pages first. Twins that share a word are one family
    (שמחה, שטחה, שמהה: one question). GONE: words the person already said
    are not printed (they are mended, not asked about). "show": heads to
    cut from their pages for each word, of the usual height, reading like
    the most common head with that word."""
    pages: dict[str, list[str]] = {}            # word -> page keys, in order
    beside: dict[str, Counter] = {}             # word -> (side, neighbour) -> pages
    texts: dict[str, Counter] = {}              # word -> head text -> times
    boxes: dict[tuple, list] = {}               # (word, head text) -> heads to show
    with_head = set()
    for key, lay, sg in _heads(work):
        ws = _words(sg["text"])
        with_head.add(key)
        for i, w in enumerate(ws):
            if len(w) < MIN_LETTERS or w in (gone or ()):
                continue
            if not pages.get(w) or pages[w][-1] != key:
                pages.setdefault(w, []).append(key)
            near = beside.setdefault(w, Counter())
            near[("before", ws[i - 1] if i else "")] += 1
            near[("after", ws[i + 1] if i + 1 < len(ws) else "")] += 1
            texts.setdefault(w, Counter())[" ".join(ws)] += 1
            if sg.get("bbox") and not sg.get("fixed_by"):
                boxes.setdefault((w, " ".join(ws)), []).append([key, sg["id"], list(sg["bbox"])])
    least = max(HEAD_PAGES, -(-len(with_head) * HEAD_SHARE // 1))
    many = sorted((w for w in pages if len(pages[w]) >= least), key=lambda w: (-len(pages[w]), w))
    group = {w: w for w in many}                # each word's family, named by its first word

    def top(w):
        while group[w] != w:
            w = group[w]
        return w
    for i, a in enumerate(many):
        for b in many[i + 1:]:
            if not _one_off(a, b):
                continue
            if not any(n >= HEAD_PAGES and beside[b][k] >= HEAD_PAGES for k, n in beside[a].items()):
                continue
            pa, pb = set(pages[a]), set(pages[b])
            run = [k in pa for k in sorted(pa ^ pb)]          # pages that have one of the two
            turns = sum(x != y for x, y in zip(run, run[1:]))
            if turns >= max(MIXED_MIN, MIXED * min(len(pa), len(pb))) and top(a) != top(b):
                group[top(b)] = top(a)
    try:
        from sefer_ocr import lexicon
        lex = lexicon.load() or {}
    except Exception:  # noqa: BLE001 - without the word list the head on most pages is suggested
        lex = {}
    out = []
    for first in many:
        words = [w for w in many if top(w) == first]
        if first != top(first) or len(words) < 2:
            continue
        show = {}
        for w in words:
            cand = next((boxes[(w, t)] for t, _ in texts[w].most_common() if (w, t) in boxes), [])
            mid = sorted(c[2][3] - c[2][1] for c in cand)[len(cand) // 2] if cand else 0
            show[w] = sorted(cand, key=lambda c: abs((c[2][3] - c[2][1]) - mid))[:SHOW]
        # the word the word list knows best is the likelier print; else the one on most pages (the first)
        out.append({"id": twin_id(words), "words": words, "pages": {w: len(pages[w]) for w in words},
                    "keys": {w: pages[w] for w in words}, "show": show,
                    "suggest": max(words, key=lambda w: lex.get(w) or 0)})
    return out


def gone_words(book) -> dict[str, str]:
    """{a word the person said is not printed: the word that is}."""
    out = {}
    for tid, printed in answers(book).items():
        words = tid.split("|")
        if printed and printed in words:
            out.update({w: printed for w in words if w != printed})
    return out


def twins(book) -> list[dict]:
    """The twins still to ask the person about (find(), without those
    answered). Counted once per state of the layouts and answers
    (work/rescan/head_twins.json): the window asks after every answer."""
    from . import jobs
    if not jobs.is_hebrew_letters(book):
        return []
    done = answers(book)
    stamp = _stamp(book.work) + [sorted(done.items())]
    p = cache_path(book.work)
    try:
        kept = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = None
    if isinstance(kept, dict) and kept.get("stamp") == json.loads(json.dumps(stamp)) \
            and isinstance(kept.get("twins"), list):
        return kept["twins"]
    found = find(book.work, set(gone_words(book)))
    both = [set(tid.split("|")) for tid, printed in done.items() if not printed]
    found = [t for t in found if not any(set(t["words"]) <= b for b in both)]
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"stamp": stamp, "twins": found}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return found


LRM = "\u200e"        # after a Hebrew word in an English sentence, so the number that follows stays behind it


def row_text(t: dict) -> str:
    n = t["pages"]
    reads = ", ".join(f"“{w}”{LRM} on {n[w]} page{'' if n[w] == 1 else 's'}" for w in t["words"])
    return f"The running head reads {reads}: one letter apart. Which is printed? One answer mends every page."


def rows(book) -> list[dict]:
    """twins() as rows of the "Pages to rescan" table."""
    return [{"action": "twin", "twin": t, "where": {}, "text": row_text(t)} for t in twins(book)]


def picture(book, twin: dict, word: str, pad: float = 0.6):
    """A head with WORD cut from its page (a PIL image), or None when no
    page with it has its picture at hand. The heads kept in "show" first,
    then any page whose head has the word."""
    from PIL import Image

    def cut(key, bbox, lay=None):
        try:
            lay = lay or json.loads((book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))
            with Image.open(book.work / "pages" / lay.get("image", "")) as im:
                x0, y0, x1, y1 = bbox
                m = int(pad * max(8, y1 - y0))
                return im.convert("RGB").crop((max(0, x0 - m), max(0, y0 - m), min(im.width, x1 + m),
                                               min(im.height, y1 + m)))
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            return None
    for show in (twin.get("show") or {}).get(word) or []:
        im = cut(show[0], show[2])
        if im is not None:
            return im
    for key in (twin.get("keys") or {}).get(word) or []:
        try:
            lay = json.loads((book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not (book.work / "pages" / str(lay.get("image", ""))).is_file():
            continue
        for sg in lay.get("segments", []):
            if sg.get("role") == "head" and sg.get("bbox") and word in _words(sg.get("text")):
                im = cut(key, sg["bbox"], lay)
                if im is not None:
                    return im
    return None


def _swap(text: str, to: dict[str, str]) -> str | None:
    """TEXT with each word that TO names made the word it gives (quote
    marks and other signs round it stay), or None when it has none."""
    toks, hit = str(text or "").split(), False
    for i, tok in enumerate(toks):
        w = _letters(tok.translate(_QUOTE))
        if w in to:
            toks[i] = tok.replace(w, to[w]) if w in tok else to[w]
            hit = True
    return " ".join(toks) if hit else None


def _norm(text: str) -> str:
    return " ".join(str(text or "").translate(_QUOTE).split())


def translated_heads(work: Path) -> dict[str, str]:
    """{head text: its translation} from the pages already translated (the
    translation most pages with that head have)."""
    got: dict[str, Counter] = {}
    for key, lay, sg in _heads(work):
        try:
            tr = json.loads((Path(work) / "translations" / f"{key}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        t = tr.get(sg["id"]) if isinstance(tr, dict) and not tr.get("_partial") else None
        if isinstance(t, str) and t.strip():
            got.setdefault(_norm(sg["text"]), Counter())[t.strip()] += 1
    return {k: c.most_common(1)[0][0] for k, c in got.items()}


def mend(book, key: str, seg: str, text: str, how: str, donors: dict[str, str] | None = None,
         extra: dict | None = None) -> str:
    """Put TEXT into a running head. A page not yet translated: "mended".
    A translated page keeps its translation; the head's own is taken from
    DONORS (translated_heads) where the same head is translated elsewhere:
    "translated", else it stays as it was: "kept". KeyError: no such box."""
    from . import jobs
    work = book.work
    tp, pp, jp = work / "translations" / f"{key}.json", work / "translations" / f"{key}.paras.json", \
        work / "out" / f"{key}.jpg"
    was = {f: f.read_bytes() for f in (tp, jp) if f.exists()}
    jobs.set_spot_text(book, key, seg, text, how, extra=extra or {"rule": RULE})
    if tp not in was:
        return "mended"
    tp.write_bytes(was[tp])
    new = (donors or {}).get(_norm(text))
    try:
        tr = json.loads(was[tp].decode("utf-8"))
    except ValueError:
        tr = None
    if not new or not isinstance(tr, dict) or tr.get(seg) == new:
        if jp in was:
            jp.write_bytes(was[jp])            # nothing the picture shows has changed
        return "kept"
    from .files import read_json, write_json
    tr[seg] = new
    write_json(tp, tr)
    paras = read_json(pp, None)
    if isinstance(paras, dict):
        lay = read_json(work / "layout" / f"{key}.json", {})
        for para in lay.get("paragraphs", []) if isinstance(lay, dict) else []:
            if para.get("segs") == [seg] and para.get("id") in paras:
                paras[para["id"]] = new
                write_json(pp, paras)
    return "translated"


def _apply(book, to: dict[str, str], shown: str) -> dict:
    """Mend every head that has a word TO names. Heads the person typed
    themselves are left as typed."""
    out = {"mended": 0, "translated": 0, "kept": 0, "pages": []}
    donors = None
    todo = [(key, sg["id"], _swap(sg["text"], to)) for key, _, sg in _heads(book.work)
            if str(sg.get("fixed_by") or "auto").startswith(("auto", "typed, as on"))]
    for key, seg, text in todo:
        if text is None:
            continue
        if donors is None:
            donors = translated_heads(book.work)
        try:
            what = mend(book, key, seg, text, f"typed, as on {shown or key}", donors)
        except (KeyError, OSError, ValueError, StopIteration):
            continue
        out[what] += 1
        if key not in out["pages"]:
            out["pages"].append(key)
    return out


def answer(book, twin: dict, printed: str | None) -> dict:
    """The person's answer for a twin: PRINTED is one of its words (every
    head with one of the others is mended), or None/"" for "more than one
    is printed" (nothing changes; not asked again). Returns {"mended":
    heads on pages not yet translated, "translated": heads on translated
    pages that got a translation from the same head elsewhere, "kept":
    heads on translated pages whose translation stays, "pages": [...]}."""
    printed = printed or ""
    if printed and printed not in twin["words"]:
        raise ValueError(f"{printed!r} is not one of {twin['words']!r}")
    book.save_info(head_twins={**answers(book), twin["id"]: printed})
    if not printed:
        return {"mended": 0, "translated": 0, "kept": 0, "pages": []}
    shown = next((s[0] for s in (twin.get("show") or {}).get(printed) or []), "")
    return _apply(book, {w: printed for w in twin["words"] if w != printed}, shown)


def apply_answers(book) -> dict:
    """The answers given before, on the pages read since: every head that
    still has a word the person said is not printed. Returns as answer()."""
    gone = gone_words(book)
    out = _apply(book, gone, "") if gone else {"mended": 0, "translated": 0, "kept": 0, "pages": []}
    if out["pages"]:
        print(f"running heads: {len(out['pages'])} more mended by your earlier answer", flush=True)
    return out


def said(r: dict, printed: str) -> str:
    """What answer() did, as a sentence for the window."""
    n = r["mended"] + r["translated"] + r["kept"]
    if not n:
        return "Noted: more than one is printed. Not asked again." if not printed else "No head needed mending."
    s = f"“{printed}” put into the running head of {len(r['pages'])} page{'' if len(r['pages']) == 1 else 's'}."
    if r["translated"]:
        s += (f" {r['translated']} translated page{'' if r['translated'] == 1 else 's'} got the head's translation "
              "from the same head elsewhere in the book.")
    if r["kept"]:
        s += (f" {r['kept']} translated page{'' if r['kept'] == 1 else 's'} keep the head's translation as it was.")
    return s
