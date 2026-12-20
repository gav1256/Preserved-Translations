"""The flowing edition of a translated rebuild: the translation set as a
book of its own, at a size made for reading, with its own page breaks,
instead of squeezed into the boxes the source text had (English runs about
1.8 times as long as Hebrew, so a page set box for box lands at 4-8 pt).

What is kept of the book: the order of its paragraphs in each stream,
its headings, a paragraph that runs over a page turn as one paragraph, and
where each printed page began: a note in the margin ("[p. 17]") on the
line that page starts on.

The rules (simple on purpose):

* The main text flows on from page to page.
* A note whose marker is known (notes.py: the marker came through the
  translation as [^x], the note opens with [^x]: and work/notes.json
  links the two, also over a page turn) is a footnote: its number is
  raised in the text and the note stands at the foot of the page its
  marker falls on (a long one goes on at the foot of the next page). In
  the PDF marker and note are linked to each other; in Word it is a real
  footnote that keeps the book's own number.
* Other notes and commentaries are not tied to a place in the text. Those
  of one printed page follow that page's main text: under a short rule,
  in smaller type, each stream under its own label ("Footnotes",
  "Commentary column (right side)" ...). A Talmud page is therefore: the
  central text of the daf side, then each commentary of that side in turn.
* A main paragraph that runs over to the next printed page is finished
  first; that page's notes come after it.
* Running head: the book's title, and the section (the last heading)
  with the printed page the page goes on with ("Chapter 3 · p. 17");
  page number at the foot.
* Pictures travel with the text at their place; ornaments, bands and
  frames belong to the printed page's design and are left out.

* The Word file is the same book in Word's own terms: Title and Heading
  styles (the outline), "PT Flow ..." styles for text, notes and labels,
  the printed page inline in the character style "PT Source Page".
  Linked notes are Word footnotes (style "PT Flow Footnote"); the others
  are paragraphs under their label.

    blocks(work, models, title)        the book as a list of blocks
    write_pdf(...) / write_docx(...)   the two files, from the same blocks
"""
from __future__ import annotations

import io
import json
import re
from collections import Counter
from pathlib import Path

from . import design as D
from . import fonts as F

TRIM = "6x9 in"        # the page of the flowing edition, unless one is asked for
BODY_PT = 11.0
NOTE_PT = 9.5
MARK_PT = 7.5
FOOT_PT = 8.5          # a footnote at the foot of the page
FOOT_LEAD = 1.22
HEAD_PT = 8.5
MARGIN = 60.0          # each side; the outer one holds the printed-page notes
MEASURE_EM = 31        # the text block is at most this many ems wide (about 70 letters)
GREY = (0.38, 0.38, 0.38)
INK = (0.08, 0.08, 0.08)
SIZES = {"title": (17.0, 1.25), "heading": (13.0, 1.3), "para": (BODY_PT, 1.28), "note": (NOTE_PT, 1.25),
         "label": (NOTE_PT, 1.25)}
MAIN_ROLES = ("body", "small", "heading", "title")


def _is_main(it: dict) -> bool:
    if it["role"] in ("head", "pageno", "foot"):
        return False
    return it["role"] != "footnote" and it.get("level") in (0, None)


def page_label(items: list, n: int) -> str:
    """What the printed page is called: its printed number ("17"; a daf
    side "2a" / "2b"), else the number of the scan."""
    from .docx_out import printed_number
    for it in items:
        if it["role"] == "pageno" and it.get("lines"):
            raw = it["lines"][0]["text"]
            num = printed_number(raw)
            if num:
                v, _, literal = num
                return f"{v}{'a' if raw.strip().endswith('.') else 'b'}" if literal else str(v)
    return f"scan {n}"


def _words(text: str, weight: int = 400, lead: int = 0) -> list:
    from . import LEAD_WEIGHT, bold_words
    return [(w, LEAD_WEIGHT if i < lead and weight < 700 else (700 if b else weight))
            for i, (w, b) in enumerate(bold_words(text))]


def _ornament(it: dict, said: str, tr: dict) -> bool:
    """A row of printer's flowers read as a few Hebrew letters ("ששש",
    "ייר") between two sections: the translator gave it back as it was.
    In a translated book it is left out, not set as a heading in Hebrew."""
    src = " ".join((it.get("text") or "").split())
    if not tr or (it.get("seg") or "") not in tr or " ".join(said.split()) != src:
        return False
    letters = re.sub(r"[^\u05d0-\u05ea]", "", src)
    return 0 < len(letters) <= 4 and len(letters) == len(re.sub(r"[\s{}\[\]()\"'.:,]", "", src))


def _take_refs(ws: list) -> tuple[list, dict]:
    """Note markers ([^x], notes.py) taken out of a paragraph's words:
    (the words without them, {index of the word a marker follows: [label]})."""
    from ..notes import TOKEN
    out, refs = [], {}
    for w, wt in ws:
        if "[^" not in w:
            out.append((w, wt))
            continue
        labels = [m.group(1) for m in TOKEN.finditer(w)]
        rest = TOKEN.sub("", w)
        if rest and (not out or re.search(r"\w", rest)):
            out.append((rest, wt))
        elif rest:                      # the comma or full stop after the marker goes back to its word
            out[-1] = (out[-1][0] + rest, out[-1][1])
        if labels:
            refs.setdefault(max(0, len(out) - 1), []).extend(labels)
    return out, refs


def _sup(label: str) -> str:
    from ..notes import SUP, shown
    s = shown(label)
    return s.translate(SUP) if s.isdigit() else (s if s in "*†‡" else f"[{s}]")


def shown_words(b: dict) -> list:
    """A block's words with its note markers raised after their words."""
    refs = b.get("refs")
    if not refs:
        return b["words"]
    out = list(b["words"])
    for i, rs in refs.items():
        if i < len(out):
            out[i] = (out[i][0] + "".join(_sup(r["label"]) for r in rs), out[i][1])
    return out


def blocks(work: Path, models: list, title: str | None = None, per_page: bool = False) -> tuple[list, dict]:
    """The translated book as blocks in reading order, and what is known
    about it. A block: {"kind": title | heading | para | rule | label |
    note | art, "words": [(word, weight)], "marks": {word index: printed
    page}, "rtl", "first" (no indent), "section" (heading text)}.
    A paragraph with note markers has "refs": {word index: [{"label",
    "note": the note's block, or None when no note answers it}]}; a note
    that is called is not in the list: it hangs on its markers ("num":
    its number, "more": its further paragraphs).

    per_page (the facing edition): each printed page is a run of its own.
    A {"kind": "break"} stands between two printed pages, a paragraph is
    not joined to its start on the page before, a note hangs only on a
    marker of its own page, and there are no printed-page marks. Each
    block has "src" (its printed page, an index into the sources) and
    "lines" (the boxes of the source lines it translates)."""
    from . import _half_of, _translations
    from .. import notes as NT
    work = Path(work)
    nd = NT.load(work)
    note_page = NT.note_pages(nd)
    notes_from = nd.get("notes_from") or {}
    continued = nd.get("continued") or {}
    foot: dict = {}             # (page, label) -> the note's block
    last_note: dict = {}        # page -> its last numbered note
    stems = [stem for stem, _ in models]
    try:        # the same choice translate made where two paragraphs were linked to one
        from ..translate import links_of
        links = {b: a for a, b in links_of(work).items()}
    except (OSError, ValueError, TypeError, KeyError):
        links = {}
    out: list = []
    by_para: dict = {}          # "stem/para" -> its block (to carry a paragraph over a page turn)
    heads: Counter = Counter()
    sources: list = []
    n = 0
    if title:
        out.append({"kind": "title", "words": _words(title, 700), "marks": {}, "rtl": F.is_rtl(title), "first": True})
    for stem, m in models:
        tr = _translations(work, stem, raw=True)
        labels = {}
        lp = work / "layout" / f"{stem}.json"
        if lp.exists():
            try:
                labels = {s["id"]: s.get("label") or "" for s in json.loads(lp.read_text(encoding="utf-8")).get("streams", [])}
            except (ValueError, TypeError, KeyError):
                labels = {}
        halves = D.page_halves(m)
        order = list(range(len(halves)))
        if len(halves) == 2 and m.get("direction", "rtl") == "rtl":
            order.reverse()
        for h in order:
            n += 1
            if per_page and sources:
                out.append({"kind": "break", "words": [], "marks": {}})
            page_start = len(out)
            items = [it for it in m["items"] if it["type"] in ("text", "art") and it.get("half", _half_of(m, it)) == h]
            texts = [it for it in items if it["type"] == "text"]
            label = page_label(texts, n)
            said = lambda it: (tr.get(it.get("seg") or "") or it.get("text") or "").strip()  # noqa: E731
            run_head = [said(it) for it in sorted((t for t in texts if t["role"] == "head"),
                                                  key=lambda t: -t["size_px"]) if said(it)]
            for t in run_head[:1]:
                heads[t] += 1
            src = {"name": stem if len(halves) == 1 else f"{stem}_{'LR'[h]}", "label": label, "head": run_head,
                   "stem": stem, "image": m.get("image"), "x": list(halves[h]),
                   "rtl": m.get("direction", "rtl") == "rtl"}
            sources.append(src)
            pending = None if per_page else label   # the margin note goes on the first word set from this page
            # running text the OCR filed with the page's furniture (a stream of the
            # running head and page number): it goes with the main text, by its place
            strayed = [it for it in texts if it["role"] in ("body", "small") and (it.get("level") or 0) < 0
                       and len(said(it).split()) >= 4]
            main = [it for it in texts if _is_main(it) and it.get("stream")]
            loose = [it for it in items if (it["type"] == "art" and it.get("kind") == "picture" and it.get("asset"))
                     or (it["type"] == "text" and _is_main(it) and not it.get("stream"))] + strayed
            for it in sorted(loose, key=lambda t: t["bbox"][1]):   # a picture, a title read from artwork: by its height
                k = next((i for i, t in enumerate(main) if t["bbox"][1] >= it["bbox"][1]), len(main))
                main.insert(k, it)
            notes: dict = {}
            if stem in notes_from:      # notes the page reader left in the main text (notes.py found where they begin)
                k0 = next((i for i, it in enumerate(main) if it.get("seg") == notes_from[stem]), None)
                if k0 is not None:
                    notes["~main"] = [it for it in main[k0:] if it["type"] == "text"]
                    main = main[:k0]
            for it in texts:
                if not _is_main(it) and it["role"] not in ("head", "pageno", "foot") and \
                        (it.get("level") or 0) >= 0 and it not in strayed:
                    notes.setdefault(it.get("stream") or "", []).append(it)
            cur_note = [None]

            def add(group: list, kind: str) -> None:
                nonlocal pending
                prev_para, after_head = None, True
                for it in group:
                    if it["type"] == "art":
                        hw = halves[h][1] - halves[h][0]
                        out.append({"kind": "art", "asset": it["asset"], "words": [], "marks": {},
                                    "px": (it["bbox"][2] - it["bbox"][0], it["bbox"][3] - it["bbox"][1]),
                                    "share": min(1.0, 1.15 * (it["bbox"][2] - it["bbox"][0]) / max(1, hw))})
                        continue
                    text = said(it)
                    if not text:
                        continue
                    gave = [False]

                    def give(blk, it=it, gave=gave):      # the source lines go with the first block set from them
                        if not gave[0]:
                            gave[0] = True
                            blk.setdefault("lines", []).extend(list(l["bbox"]) for l in it.get("lines") or []
                                                               if l.get("bbox"))
                    head = kind == "para" and it["role"] in ("heading", "title")
                    if head and _ornament(it, text, tr):
                        continue
                    key = f"{stem}/{it.get('para')}"
                    pieces = []         # (text, the label of the note that opens here)
                    for p in text.split("\n"):
                        if kind != "note" or "[^" not in p:
                            pieces.append((NT.TOKEN.sub(lambda m: NT.shown(m.group(1)) + "." if m.group(2)
                                                        else m.group(0), p), None))
                            continue
                        at, lab = 0, None
                        for m in NT.TOKEN.finditer(p):
                            if m.group(2):
                                pieces.append((p[at:m.start()], lab))
                                at, lab = m.end(), m.group(1)
                        pieces.append((p[at:], lab))
                    pieces = [(p, lab) for p, lab in pieces if p.strip() or lab]
                    for pi, (piece, opens) in enumerate(pieces):
                        ws, refs = _take_refs(_words(piece, 700 if head else 400,
                                                     it.get("lead_bold", 0) if pi == 0 and not head and not opens else 0))
                        refs = {i: [{"label": l, "page": stem, "note": None} for l in ls] for i, ls in refs.items()}
                        if opens:
                            blk = {"kind": "note", "words": ws, "marks": {}, "rtl": F.is_rtl(NT.strip(piece)), "first": True,
                                   "num": NT.shown(opens), "key": (stem, opens), "refs": refs}
                            foot.setdefault((stem, opens), blk)
                            last_note[stem] = cur_note[0] = blk
                            give(blk)
                            out.append(blk)
                            by_para[key] = blk
                            after_head = False
                            continue
                        if not ws:
                            continue
                        # one paragraph in several pieces (a column change), or run on from the page before
                        blk = None
                        if pi == 0 and not head:
                            if it.get("para") and it.get("para") == prev_para:
                                blk = by_para.get(key)
                            elif not per_page and key in links and links[key] in by_para and prev_para is None:
                                blk = by_para[links[key]]
                        if blk is not None and blk["kind"] == kind:
                            if pending and kind == "para":
                                blk["marks"][len(blk["words"])] = pending
                                pending = None
                            for i, rs in refs.items():
                                blk.setdefault("refs", {}).setdefault(i + len(blk["words"]), []).extend(rs)
                            blk["words"] += ws
                            give(blk)
                        else:
                            blk = {"kind": "heading" if head else kind, "words": ws, "marks": {}, "rtl": F.is_rtl(NT.strip(piece)),
                                   "first": after_head, "center": head or it.get("align") == "center"}
                            if refs:
                                blk["refs"] = refs
                            if kind == "note":
                                # it goes on the note before it; at the top of a page, the last note of the page before
                                owner = cur_note[0]
                                if owner is None and stem in continued:
                                    owner = last_note.get(continued[stem])
                                if owner is not None:
                                    blk["of"] = owner
                            if head:
                                blk["section"] = " ".join(w for w, _ in ws)
                                blk["level"] = 1 if it["role"] == "title" else 2
                            if pending and kind == "para":
                                blk["marks"][0] = pending
                                pending = None
                            give(blk)
                            out.append(blk)
                        by_para[key] = blk
                        after_head = head
                    prev_para = it.get("para") or object()

            add(main, "para")
            if pending:     # a page with no main text: its note stands on the first note
                out.append({"kind": "para", "words": [], "marks": {0: pending}, "rtl": False, "first": True})
            first = True
            for sid in sorted(notes, key=lambda s: (min(t.get("level") or 9 for t in notes[s]),
                                                    next(i for i, t in enumerate(texts) if t in notes[s]))):
                if not any(said(t) for t in notes[sid]):
                    continue
                if first:
                    out.append({"kind": "rule", "words": [], "marks": {}})
                    first = False
                name = (labels.get(sid) or "notes").strip()
                name = name[:1].upper() + name[1:] + (f", p. {label}" if not label.startswith("scan") else f", {label}")
                out.append({"kind": "label", "words": _words(name, 700), "marks": {}, "rtl": False, "first": True})
                cur_note[0] = None
                add(notes[sid], "note")
            if not first:
                out.append({"kind": "rule", "words": [], "marks": {}, "end": True})
            for blk in out[page_start:]:
                blk.setdefault("src", len(sources) - 1)
    out = _hang_notes(out, foot, note_page, stems, same_page=per_page)
    book_title = title or (heads.most_common(1)[0][0] if heads else "")
    sample = " ".join(w for b in out[:400] for w, _ in b["words"][:30])
    return out, {"title": book_title, "sources": sources, "rtl": F.is_rtl(sample) if sample.strip() else False}


GLOSSARY = "Glossary"


def glossary_blocks(work: Path, meta: dict) -> list:
    """The book's glossary as its last page: the transliterated words the
    translation explained in brackets the first time (glosses.py keeps
    them in the word list; terms.glossary()), in alphabetical order, each
    with its word in the book, what it means and the printed page where
    it is explained. A heading that opens a new page ("new_page"), then a
    paragraph per word. [] when the book has no such word."""
    from .. import terms as W
    try:
        rows = W.glossary(Path(work))
    except (OSError, ValueError, TypeError, KeyError):
        rows = []
    if not rows:
        return []
    page_of = {}
    for src in meta.get("sources") or []:       # the first printed page of a scan (a spread has two)
        page_of.setdefault(src.get("stem"), src.get("label") or "")
    out = [{"kind": "heading", "words": _words(GLOSSARY, 700), "marks": {}, "rtl": False, "first": True,
            "center": True, "section": GLOSSARY, "level": 1, "new_page": True, "glossary": True}]
    for r in rows:
        ws = [(w, 700) for w in r["term"].split()]
        if r.get("source"):
            ws.append((f"({r['source']})", 400))
        gloss = r["gloss"].rstrip(".")
        lab = page_of.get(r.get("page")) or ""
        ws += [(w, 400) for w in (gloss + ("." if lab else "")).split()]
        if lab:
            ws.append(("p.\u00a0" + lab if not lab.startswith("scan") else lab, 400))
        out.append({"kind": "para", "words": ws, "marks": {}, "rtl": False, "first": True, "glossary": True})
    return out


def _hang_notes(out: list, foot: dict, note_page: dict, stems: list, same_page: bool = False) -> list:
    """Give each marker its note (work/notes.json says which page the note
    is on; without it, the same page or the next), and take the notes that
    are called out of the run of blocks. A note nobody calls stays where
    it was, under its page's label, with its number before it."""
    called = set()
    for b in out:
        for rs in (b.get("refs") or {}).values():
            for r in rs:
                pg = r.pop("page")
                nxt = stems[stems.index(pg) + 1] if pg in stems and stems.index(pg) + 1 < len(stems) else None
                prev = stems[stems.index(pg) - 1] if pg in stems and stems.index(pg) > 0 else None
                # (a note that runs over a page turn is shared out over both pages: its number may be on either)
                for cand in ((pg,) if same_page else (note_page.get((pg, r["label"])), pg, nxt, prev)):
                    n = foot.get((cand, r["label"])) if cand else None
                    if n is not None and n is not b and id(n) not in called:
                        r["note"] = n
                        called.add(id(n))
                        break
    kept = []
    for b in out:
        owner = b.get("of")
        if id(b) in called:
            continue
        if owner is not None and id(owner) in called:
            owner.setdefault("more", []).append(b)
            continue
        if b.get("num"):                # a note no marker calls: its number stands before it
            b["words"] = [(b["num"] + ".", 400)] + b["words"]
            b["refs"] = {i + 1: rs for i, rs in (b.get("refs") or {}).items()}
        kept.append(b)
    # labels and rules left with nothing under them
    res: list = []
    for i, b in enumerate(kept):
        nxt = kept[i + 1] if i + 1 < len(kept) else None
        if b["kind"] == "label" and (nxt is None or nxt["kind"] in ("label", "rule", "break")):
            continue
        res.append(b)
    out = []
    for i, b in enumerate(res):
        nxt = res[i + 1] if i + 1 < len(res) else None
        if b["kind"] == "rule" and not b.get("end") and (nxt is None or nxt["kind"] in ("rule", "break")):
            continue
        if b["kind"] == "rule" and b.get("end") and (not out or out[-1]["kind"] not in ("note", "label")):
            continue
        out.append(b)
    return out


# ------------------------------------------------------------------ PDF
def _cut(text: str, family: str, size: float, room: float, weight: int = 400) -> str:
    """As many whole words of a running head as fit its room."""
    from .pdf import width
    ws = text.split()
    while ws and width(" ".join(ws), family, weight, size) > room:
        ws.pop()
    return " ".join(ws) + (" …" if ws and len(ws) < len(text.split()) else "")


def write_pdf(blks: list, meta: dict, fonts: dict, lib, path: Path, trim: str = TRIM,
              body_pt: float = BODY_PT, plain: bool = False, track: list | None = None, finish=None) -> dict:
    """Set the blocks on pages of their own. Returns the report: sizes,
    page count, where each printed page starts, lines that did not fit.

    For the facing edition: a {"kind": "break"} block ends the page (its
    footnotes with it) and starts the next run on a new one; plain: no
    running head and no page number; track: gets (page, block index,
    first word, end word, words of the block) for every line set, and
    the same for every footnote line set at the foot of a page, with the
    note's own block in place of the index;
    finish(doc, runs): called before the file is written, runs[i] being
    the run (0, 1, ... one more after each break) page i belongs to."""
    import pymupdf

    from .pdf import Line, break_lines, draw_line, width
    W, H = D.TRIMS.get(trim, D.TRIMS[TRIM])
    k = body_pt / BODY_PT
    measure = min(W - 2 * MARGIN, MEASURE_EM * body_pt)
    rtl_book = bool(meta.get("rtl"))
    x0 = (W - measure) / 2 + (-8 if rtl_book else 8)     # a little off centre: the notes' margin is wider
    x1 = x0 + measure
    top, bottom = 62.0, H - 58.0
    doc = pymupdf.open()
    state = {"page": None, "y": top, "section": "", "n": 0, "fresh": True, "run": 0}
    runs: list = []
    starts: dict = {}
    tight = 0
    title = meta.get("title") or ""

    later: list = []
    f_size, f_lead = FOOT_PT * k, FOOT_PT * k * FOOT_LEAD
    foot_gap = 0.9 * body_pt            # between the last line of text and the first footnote (a short rule in it)
    foot = {"lines": [], "carry": [], "refs": [], "n": 0, "linked": 0, "carried": 0}
    note_src: dict = {}                 # id of a footnote line's words -> (its block, first word, end word, words)

    def foot_h(n: int | None = None) -> float:
        n = len(foot["lines"]) if n is None else n
        return foot_gap + n * f_lead if n else 0.0

    def note_lines(note: dict) -> list:
        """A footnote as lines: [(words, family, rtl, last line of its paragraph, opens the note)]."""
        res = []
        for pi, nb in enumerate([note] + list(note.get("more") or [])):
            ws = shown_words(nb)
            if pi == 0:
                ws = [(note["num"] + ".", 400)] + list(ws)
            if not ws:
                continue
            text = " ".join(w for w, _ in ws)
            fam = F.family_for(text, fonts)
            ls = break_lines(ws, fam, f_size, lambda i: measure)
            if track is not None:
                own, at = len(ws) - (pi == 0), -(pi == 0)      # the note's number is not one of its words
                for l in ls:
                    note_src[id(l)] = (nb, max(0, at), at + len(l), own)
                    at += len(l)
            res += [(l, fam, F.is_rtl(text), j == len(ls) - 1, pi == 0 and j == 0) for j, l in enumerate(ls)]
        return res

    def footnotes():
        """Set the page's footnotes at its foot, and link each marker in
        the text with its note."""
        pg, n = state["page"], len(foot["lines"])
        if not n:
            foot["refs"].clear()
            return
        y0 = bottom + 2 - (n - 1) * f_lead
        a = (x1 - 72, x1) if rtl_book else (x0, x0 + 72)
        pg.draw_line((a[0], y0 - f_lead * 0.95), (a[1], y0 - f_lead * 0.95), color=GREY, width=0.5)
        where = {}
        for j, (ws, fam, rtl, last, opens) in enumerate(foot["lines"]):
            y = y0 + j * f_lead
            draw_line(pg, Line(ws, fam, f_size, rtl), x0, x1, y, "start" if last else "justify", INK)
            if track is not None and id(ws) in note_src:
                track.append((state["n"], *note_src[id(ws)]))
            if opens is not False:
                where[opens] = y
        # the marker in the text and the number of its note lead to each other
        try:
            words = pg.get_text("words")
        except Exception:  # noqa: BLE001
            words = []
        at = 0
        for key, sup, y_line in foot["refs"]:
            if key not in where:
                continue
            y = where[key]
            num = pymupdf.Rect(x1 - 16, y - f_size, x1, y + 2) if rtl_book else pymupdf.Rect(x0, y - f_size, x0 + 16, y + 2)
            hit = next((i for i in range(at, len(words)) if words[i][4].endswith(sup)
                        and abs(words[i][3] - y_line) < 0.7 * body_pt), None)
            if hit is None:
                continue
            at = hit + 1
            wx0, wy0, wx1, wy1 = words[hit][:4]
            share = min(1.0, 0.75 * len(sup) / max(1, len(words[hit][4])) + 0.1)
            mark = pymupdf.Rect(wx1 - (wx1 - wx0) * share - 1, wy0, wx1 + 1, wy1)
            pno = pg.number
            pg.insert_link({"kind": pymupdf.LINK_GOTO, "from": mark, "page": pno, "to": pymupdf.Point(x0, y - f_lead)})
            pg.insert_link({"kind": pymupdf.LINK_GOTO, "from": num, "page": pno,
                            "to": pymupdf.Point(x0, max(0, y_line - 3 * body_pt))})
            foot["linked"] += 1
        foot["lines"].clear()
        foot["refs"].clear()

    def margin_notes():
        # set after the page's text, so that in the text layer they do not
        # stand between two lines (a phrase across them would not be found)
        for ml, yb in later:
            if rtl_book:
                draw_line(state["page"], ml, x1 + 7, W - 4, yb, "start", GREY)
            else:
                draw_line(state["page"], ml, 4, x0 - 7, yb, "end", GREY)
        later.clear()

    def new_page():
        if state["page"] is not None:
            margin_notes()
            footnotes()
        state["page"] = doc.new_page(width=W, height=H)
        runs.append(state["run"])
        if foot["carry"]:               # a footnote that did not end on the page before goes on here
            most = max(3, int(0.6 * (bottom - top) / f_lead))
            foot["lines"] = [(ws, fam, rtl, last, False) for ws, fam, rtl, last, _ in foot["carry"][:most]]
            del foot["carry"][:most]
            foot["carried"] += 1
        state["n"] += 1
        state["y"] = top + 0.75 * body_pt
        state["fresh"] = True
        pg, n = state["page"], state["n"]
        fam = lambda t: F.family_for(t, fonts)  # noqa: E731
        if plain:
            return
        if n > 1:
            sec = state["section"]
            if state.get("src"):     # the printed page this page goes on with
                here = f"p. {state['src']}" if not state["src"].startswith("scan") else state["src"]
                sec = f"{sec} · {here}" if sec else here
            if title:
                t = _cut(title, fam(title), HEAD_PT * k, measure * 0.48)
                if t:
                    draw_line(pg, Line(_words(t), fam(t), HEAD_PT * k, F.is_rtl(t)), x0, x1, top - 22,
                              "end" if rtl_book else "start", GREY)
            if sec and sec != title:
                t = _cut(sec, fam(sec), HEAD_PT * k, measure * 0.48)
                if t:
                    draw_line(pg, Line(_words(t), fam(t), HEAD_PT * k, F.is_rtl(t)), x0, x1, top - 22,
                              "start" if rtl_book else "end", GREY)
            pg.draw_line((x0, top - 16), (x1, top - 16), color=GREY, width=0.4)
        num = str(n)
        draw_line(pg, Line([(num, 400)], fonts["latin"], HEAD_PT * k + 0.5, False), x0, x1, H - 34, "center", GREY)

    def room(lead: float) -> int:
        end = bottom - foot_h()
        return int((end - state["y"]) // lead) + 1 if state["y"] <= end else 0

    new_page()
    for bi, b in enumerate(blks):
        kind = b["kind"]
        if kind == "break":
            margin_notes()
            footnotes()
            while foot["carry"]:    # the end of a long footnote of this run
                new_page()
                footnotes()
            state["run"] += 1
            new_page()
            continue
        if kind == "rule":
            if b.get("end"):
                state["y"] += 0.7 * body_pt
                continue
            if room(NOTE_PT * k * 1.25) < 4:
                new_page()
            else:
                state["y"] += 0.3 * body_pt
                a = (x1 - 72, x1) if rtl_book else (x0, x0 + 72)
                state["page"].draw_line((a[0], state["y"] - body_pt * 0.7), (a[1], state["y"] - body_pt * 0.7),
                                        color=GREY, width=0.5)
                state["y"] += 0.35 * body_pt
            continue
        if kind == "art":
            p = lib.path(b["asset"]) if lib is not None else None
            if p is None or not Path(p).exists():
                continue
            w = measure * b["share"]
            h = w * b["px"][1] / max(1, b["px"][0])
            if h > (bottom - top) * 0.8:
                h, w = (bottom - top) * 0.8, w * (bottom - top) * 0.8 / h
            if state["y"] - 0.75 * body_pt + h > bottom:
                new_page()
            y = state["y"] - 0.75 * body_pt
            state["page"].insert_image(pymupdf.Rect((x0 + x1 - w) / 2, y, (x0 + x1 + w) / 2, y + h), filename=str(p))
            state["y"] = y + h + 1.6 * body_pt
            state["fresh"] = False
            continue
        size, lr = SIZES[kind]
        size *= k
        lead = size * lr
        text = " ".join(w for w, _ in b["words"])
        rtl = b.get("rtl", False)
        fam = F.family_for(text, fonts) if text else fonts["latin"]
        indent = 0.0 if (b.get("first") or b.get("center")) else 1.3 * size
        words = shown_words(b)
        lines = break_lines(words, fam, size, lambda i: measure - (indent if i == 0 else 0)) if words else []
        refs = b.get("refs") or {}
        if b.get("new_page"):       # the glossary: a page of its own, under its own name in the running head
            state["section"], state["src"] = b.get("section") or "", None
            if not state["fresh"]:
                new_page()
        if kind in ("heading", "title", "label"):
            if not state["fresh"]:
                state["y"] += (0.45 if kind == "label" else 0.9) * lead
            # never alone at the foot of a page: room for itself and two lines of what follows
            if room(lead) < len(lines) + 2:
                new_page()
        marks = dict(b.get("marks") or {})
        if not lines and marks:      # a printed page with no main text: its note waits for the next line set
            state.setdefault("carry", []).extend(marks.values())
            continue
        done, wi = 0, 0
        while done < len(lines):
            left = len(lines) - done
            r = room(lead)
            take = min(r, left)
            if left > 1:
                if take == left - 1 and left >= 3:      # no last line alone on the next page
                    take -= 1
                if take == 1 and done == 0 and len(lines) > 1:   # no first line alone at the foot
                    take = 0
            if take <= 0:
                new_page()
                continue
            placed = 0
            for i in range(done, done + take):
                ws = lines[i]
                # the footnotes this line calls stand at the foot of its page: the line
                # goes over the page when not even their first two lines have room under it
                called = [r for j in sorted(refs) if wi <= j < wi + len(ws) for r in refs[j] if r.get("note") is not None]
                new = [note_lines(r["note"]) for r in called]
                if new and not state["fresh"]:
                    first = min(2, len(new[0]))
                    if state["y"] > bottom - foot_h(len(foot["lines"]) + first):
                        break
                elif placed and state["y"] > bottom - foot_h():
                    break               # the footnotes of the lines above took this line's room
                placed += 1
                line = Line(ws, fam, size, rtl)
                a, c = x0, x1
                if i == 0 and indent:
                    a, c = (a, c - indent) if rtl else (a + indent, c)
                last = i == len(lines) - 1
                align = "center" if b.get("center") else ("start" if last or kind == "label" else "justify")
                how = draw_line(state["page"], line, a, c, state["y"], align, GREY if kind == "label" else INK)
                if how["size"] < size * 0.98:
                    tight += 1
                if track is not None:
                    track.append((state["n"], bi, wi, wi + len(ws), len(words)))
                here = [marks.pop(j) for j in sorted(marks) if wi <= j < wi + len(ws)] + state.pop("carry", [])
                for mi, lab in enumerate(here):
                    t = f"[p. {lab}]" if not lab.startswith("scan") else f"[{lab}]"
                    ml = Line([(t, 400)], fonts["latin"], MARK_PT * k, False)
                    yb = state["y"] + mi * MARK_PT * k * 1.15
                    later.append((ml, yb))
                    starts.setdefault(lab, state["n"])
                    state["src"] = lab
                for r, nl in zip(called, new):
                    can = int((bottom - state["y"] - foot_gap) // f_lead) - len(foot["lines"])
                    key = id(r["note"])
                    nl = [(l, fm, rt, last, key if opens else False) for l, fm, rt, last, opens in nl]
                    fits = max(1, can) if not foot["carry"] else max(0, can)
                    foot["lines"] += nl[:fits]
                    foot["carry"] += nl[fits:]
                    foot["refs"].append((key, _sup(r["label"]), state["y"]))
                    foot["n"] += 1
                wi += len(ws)
                state["y"] += lead
                state["fresh"] = False
            if placed < take:
                done += placed
                new_page()
                continue
            done += take
        if b.get("section"):
            state["section"] = b["section"]
            state["y"] += 0.25 * lead
        elif kind == "title":
            state["y"] += 0.8 * lead
    margin_notes()
    footnotes()
    while foot["carry"]:        # the end of a long last footnote
        new_page()
        footnotes()
    if finish is not None:
        finish(doc, runs)
    try:
        doc.subset_fonts()
    except Exception:  # pragma: no cover  (older PyMuPDF)
        pass
    doc.set_metadata({"title": title, "producer": "Preserved Translations", "creator": "Preserved Translations"})
    n_pages = doc.page_count
    doc.save(path, garbage=4, deflate=True)
    doc.close()
    return {"pages": n_pages, "source_pages": len(meta.get("sources", [])), "body_pt": round(BODY_PT * k, 2),
            "note_pt": round(NOTE_PT * k, 2), "trim": trim if trim in D.TRIMS else TRIM,
            "text_block": [round(x0, 1), round(top, 1), round(x1, 1), round(bottom + 4, 1)],
            "lines_set_smaller": tight, "starts": starts, "footnotes": foot["n"],
            "footnotes_linked": foot["linked"], "footnotes_carried_over": foot["carried"]}


# ------------------------------------------------------------------ DOCX
def write_docx(blks: list, meta: dict, fonts: dict, lib, path: Path, trim: str = TRIM,
               body_pt: float = BODY_PT, own_numbers: bool = False) -> Path:
    """The same blocks as a Word file that flows: Word's own Title and
    Heading styles (so the headings are the document's outline), named
    styles for the text, the notes and their labels, the printed page in
    a character style of its own, a running head and a page number.
    A note that is linked to its marker is a Word footnote. Word numbers
    them itself (1, 2, 3 ...), which every program that opens the file
    shows right; own_numbers=True keeps the book's numbers instead (Word's
    "custom mark": LibreOffice 24 shows a mark of several digits twice)."""
    import docx
    from docx.enum.style import WD_STYLE_TYPE
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    from docx.oxml.ns import qn as DX_qn

    from . import docx_out as DX
    W, H = D.TRIMS.get(trim, D.TRIMS[TRIM])
    k = body_pt / BODY_PT
    rtl_book = bool(meta.get("rtl"))
    latin, hebrew = fonts["latin"], fonts["hebrew"]
    base = hebrew if rtl_book else latin
    doc = docx.Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Pt(W), Pt(H)
    measure = min(W - 2 * MARGIN, MEASURE_EM * body_pt)
    sec.left_margin = sec.right_margin = Pt((W - measure) / 2)
    sec.top_margin, sec.bottom_margin = Pt(62), Pt(58)
    sec.header_distance, sec.footer_distance = Pt(30), Pt(26)
    if rtl_book:
        DX._put(sec._sectPr, DX._el("bidi"), DX.SECT_ORDER)
    styles = doc.styles
    used = {latin, hebrew}
    J, C = WD_ALIGN_PARAGRAPH.JUSTIFY, WD_ALIGN_PARAGRAPH.CENTER
    START = WD_ALIGN_PARAGRAPH.RIGHT if rtl_book else WD_ALIGN_PARAGRAPH.LEFT

    def style(name, size, bold=False, align=None, before=0.0, after=0.0, indent=0.0, lead=1.28, keep=False,
              builtin=False, grey=False):
        st = styles[name] if builtin else styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        if not builtin:
            st.base_style = styles["Normal"]
        rpr = st.element.get_or_add_rPr()
        for el in list(rpr):
            rpr.remove(el)
        DX._set_run_fonts(rpr, base, size, bold, rtl_book)
        st.font.color.rgb = RGBColor(0x60, 0x60, 0x60) if grey else RGBColor(0x14, 0x14, 0x14)
        pf = st.paragraph_format
        pf.alignment = align
        pf.space_before, pf.space_after = Pt(before), Pt(after)
        pf.first_line_indent = Pt(indent)
        pf.line_spacing = Pt(round(size * lead, 1))
        pf.keep_with_next = keep
        pf.widow_control = True
        DX._bidi(st.element.get_or_add_pPr(), rtl_book)
        return st

    b_pt, n_pt = BODY_PT * k, NOTE_PT * k
    S = {"title": style("Title", SIZES["title"][0] * k, True, C, 0, 14, builtin=True, keep=True),
         "h1": style("Heading 1", SIZES["heading"][0] * k + 1, True, C, 16, 6, builtin=True, keep=True),
         "h2": style("Heading 2", SIZES["heading"][0] * k, True, C, 14, 5, builtin=True, keep=True),
         "para": style("PT Flow Body", b_pt, False, J, 0, 0, 1.3 * b_pt),
         "first": style("PT Flow Body First", b_pt, False, J, 0, 0),
         "note": style("PT Flow Note", n_pt, False, J, 0, 0, 1.3 * n_pt, 1.25),
         "label": style("PT Flow Note Label", n_pt, True, START, 8, 2, 0, 1.25, keep=True, grey=True),
         "head": style("PT Flow Running Head", HEAD_PT * k, False, START, 0, 0, grey=True),
         "foot": style("PT Flow Page Number", HEAD_PT * k + 0.5, False, C, 0, 0, grey=True)}
    S["first"].base_style = S["para"]
    mark = styles.add_style("PT Source Page", WD_STYLE_TYPE.CHARACTER)
    DX._set_run_fonts(mark.element.get_or_add_rPr(), latin, MARK_PT * k + 0.5, False, False)
    mark.font.color.rgb = RGBColor(0x70, 0x70, 0x70)
    strong = styles.add_style("PT Flow Strong", WD_STYLE_TYPE.CHARACTER)
    DX._set_run_fonts(strong.element.get_or_add_rPr(), DX.word_font(base, 700)[0], None, True, False)
    S["footnote"] = style("PT Flow Footnote", FOOT_PT * k, False, J, 0, 0, 0, FOOT_LEAD)
    noteref = styles.add_style("PT Flow Note Reference", WD_STYLE_TYPE.CHARACTER)
    noteref.font.superscript = True
    foots: list = []        # the Word footnotes: (id, note block)

    def note_ref(par, r):
        """A marker: a Word footnote reference, or a raised number alone
        when no note answers it."""
        from ..notes import shown
        run = par.add_run()
        run.style = noteref
        note = r.get("note")
        if note is not None:
            fid = len(foots) + 2            # 0 and 1 are the separator lines
            foots.append((fid, note))
            ref = DX._el("footnoteReference", id=str(fid))
            if own_numbers:
                ref.set(DX_qn("w:customMarkFollows"), "1")
            run._r.append(ref)
            if not own_numbers:
                return
        t = DX._el("t")
        t.text = note["num"] if note is not None else shown(r["label"])
        run._r.append(t)

    def runs(par, b):
        """The words as runs: a run per stretch of one weight, the printed
        page ("[p. 17]") in its own run where that page starts."""
        marks = b.get("marks") or {}
        refs = b.get("refs") or {}
        cur, cur_bold = [], None

        def flush(space=" "):
            if cur:
                r = par.add_run(" ".join(cur) + space)
                if cur_bold and b["kind"] in ("para", "note"):
                    r.style = strong
                cur.clear()
        for i, (w, wt) in enumerate(b["words"]):
            if i in marks:
                flush()
                lab = marks[i]
                r = par.add_run(f"[p. {lab}] " if not lab.startswith("scan") else f"[{lab}] ")
                r.style = mark
            bold = wt >= 700
            if bold != cur_bold:
                flush()
                cur_bold = bold
            cur.append(w)
            if i in refs:
                flush("")
                for r in refs[i]:
                    note_ref(par, r)
                if i + 1 < len(b["words"]):
                    par.add_run(" ")
        flush()
        if par.runs and par.runs[-1].text.endswith(" "):
            par.runs[-1].text = par.runs[-1].text[:-1]
        text = " ".join(w for w, _ in b["words"])
        if text and F.is_rtl(text) != rtl_book:      # a paragraph left in the other language
            DX._bidi(par._p.get_or_add_pPr(), not rtl_book)
            for r in par.runs:
                if r.style is not mark and r.style is not noteref:
                    DX._set_run_fonts(r._r.get_or_add_rPr(), hebrew if not rtl_book else latin, None, False, not rtl_book)

    carry: list = []
    for b in blks:
        kind = b["kind"]
        if kind == "rule":
            continue      # the label's space above parts the notes from the text
        if kind == "art":
            p = lib.path(b["asset"]) if lib is not None else None
            if p is not None and Path(p).exists():
                w = measure * b["share"]
                par = doc.add_paragraph(style=S["first"])
                par.alignment = C
                par.add_run().add_picture(str(p), width=Pt(w))
            continue
        if not b["words"]:
            carry += list((b.get("marks") or {}).values())
            continue
        if carry:
            b = dict(b, marks=dict(b.get("marks") or {}))
            b["marks"].setdefault(0, carry.pop(0))
            carry.clear()
        key = kind
        if kind == "heading":
            key = "h1" if b.get("level") == 1 else "h2"
        elif kind == "para" and (b.get("first") or b.get("center")):
            key = "first"
        par = doc.add_paragraph(style=S[key])
        if b.get("new_page"):
            par.paragraph_format.page_break_before = True
        if b.get("glossary") and kind == "para":
            par.alignment = START
        if kind == "para" and b.get("center"):
            par.alignment = C
        if kind == "note" and b.get("first"):
            par.paragraph_format.first_line_indent = Pt(0)
        runs(par, b)
    hdr = sec.header.paragraphs[0] if sec.header.paragraphs else sec.header.add_paragraph()
    hdr.style = S["head"]
    if meta.get("title"):
        hdr.add_run(meta["title"])
    ftr = sec.footer.paragraphs[0] if sec.footer.paragraphs else sec.footer.add_paragraph()
    ftr.style = S["foot"]
    DX._page_field(ftr, HEAD_PT * k + 0.5, latin, False)
    doc.core_properties.title = meta.get("title") or ""
    if foots:
        _docx_footnotes(doc, foots, S["footnote"].style_id, noteref.style_id, strong.style_id, rtl_book,
                        own_numbers)
    buf = io.BytesIO()
    doc.save(buf)
    Path(path).write_bytes(DX._embed_fonts(buf.getvalue(), used))
    return Path(path)


def _docx_footnotes(doc, foots: list, par_style: str, ref_style: str, strong_style: str, rtl_book: bool,
                    own_numbers: bool = False) -> None:
    """The footnotes part of the Word file (python-docx has none): each
    note a real footnote under the book's own number, with the two
    separator notes Word expects."""
    from xml.sax.saxutils import escape

    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part

    from . import docx_out as DX
    W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

    def run(text, bold=False, rtl=False, ref=False):
        rpr = (f'<w:rStyle w:val="{ref_style if ref else strong_style}"/>' if ref or bold else "") \
            + ("<w:rtl/>" if rtl else "")
        return (f"<w:r>{'<w:rPr>' + rpr + '</w:rPr>' if rpr else ''}"
                f'<w:t xml:space="preserve">{escape(text)}</w:t></w:r>')

    def para(nb, num=None):
        text = " ".join(w for w, _ in shown_words(nb))
        rtl = F.is_rtl(text) if text.strip() else rtl_book
        out = [f'<w:p><w:pPr><w:pStyle w:val="{par_style}"/>{"<w:bidi/>" if rtl else ""}</w:pPr>']
        if num is not None and own_numbers:
            out.append(run(num, ref=True) + run(" "))
        elif num is not None:
            out.append(f'<w:r><w:rPr><w:rStyle w:val="{ref_style}"/></w:rPr><w:footnoteRef/></w:r>' + run(" "))
        cur, cur_bold = [], False
        for w, wt in shown_words(nb):
            if (wt >= 700) != cur_bold and cur:
                out.append(run(" ".join(cur) + " ", cur_bold, rtl))
                cur = []
            cur_bold = wt >= 700
            cur.append(w)
        if cur:
            out.append(run(" ".join(cur), cur_bold, rtl))
        return "".join(out) + "</w:p>"

    xml = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', f'<w:footnotes xmlns:w="{W}">',
           '<w:footnote w:type="separator" w:id="0"><w:p><w:pPr><w:spacing w:after="0" w:line="240" '
           'w:lineRule="auto"/></w:pPr><w:r><w:separator/></w:r></w:p></w:footnote>',
           '<w:footnote w:type="continuationSeparator" w:id="1"><w:p><w:pPr><w:spacing w:after="0" w:line="240" '
           'w:lineRule="auto"/></w:pPr><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>']
    for fid, note in foots:
        xml.append(f'<w:footnote w:id="{fid}">' + para(note, note["num"])
                   + "".join(para(nb) for nb in note.get("more") or [] if nb["words"]) + "</w:footnote>")
    xml.append("</w:footnotes>")
    part = Part(PackURI("/word/footnotes.xml"),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml",
                "\n".join(xml).encode("utf-8"), doc.part.package)
    doc.part.relate_to(part, RT.FOOTNOTES)
    settings = doc.settings.element
    pr = DX._el("footnotePr")
    pr.append(DX._el("footnote", id="0"))
    pr.append(DX._el("footnote", id="1"))
    from docx.oxml.ns import qn
    compat = settings.find(qn("w:compat"))
    if compat is not None:
        compat.addprevious(pr)
    else:
        settings.append(pr)


def flow_edition(work: Path, models: list, lib, fonts: dict, out: Path, pdf: bool = True, docx: bool = True,
                 trim: str = "auto", title: str | None = None, body_pt: float = BODY_PT, progress=print) -> dict:
    """Write out/flow.pdf, out/flow.docx and out/flow-report.json."""
    blks, meta = blocks(work, models, title)
    gl = glossary_blocks(work, meta)        # the words explained in the text, once more together as the last page
    blks += gl
    trim = trim if trim in D.TRIMS else TRIM
    res: dict = {}
    rep: dict = {"body_pt": body_pt, "trim": trim, "source_pages": len(meta["sources"]),
                 "glossary_words": max(0, len(gl) - 1)}
    if pdf:
        res["pdf"] = out / "flow.pdf"
        rep.update(write_pdf(blks, meta, fonts, lib, res["pdf"], trim, body_pt))
        progress(f"flowing edition: {rep['source_pages']} printed pages on {rep['pages']} pages at {rep['body_pt']:g} pt")
    if docx:
        res["docx"] = write_docx(blks, meta, fonts, lib, out / "flow.docx", trim, body_pt)
    rep["paragraphs"] = sum(1 for b in blks if b["kind"] == "para" and b["words"] and not b.get("glossary"))
    rep["notes"] = sum(1 for b in blks if b["kind"] == "note")
    called = [r for b in blks for rs in (b.get("refs") or {}).values() for r in rs]
    rep["note_markers"] = len(called)
    rep["notes_at_their_markers"] = sum(1 for r in called if r.get("note") is not None)
    rep["headings"] = sum(1 for b in blks if b["kind"] in ("heading", "title") and not b.get("glossary"))
    (out / "flow-report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    res["report"] = rep
    return res


# ------------------------------------------------------------------ facing edition
FACING_PX = 1500        # height of the original's picture on its page


FACING_TRIMS = ("6x9 in", "5.5x8.5 in", "A5", "14x21 cm", "15x22 cm", "16x23 cm", "17x24 cm", "7x10 in", "12x17 cm")


def facing_trim(sources: list, sizes: dict) -> str:
    """The trim for the facing edition: the book size whose shape is that
    of the photographed pages (each as cut at the fold), so the original
    fills its page and the two pages of an opening match; of sizes shaped
    nearly alike, the one nearest 6x9 in. sizes: image name -> (w, h)."""
    rs = sorted((s["x"][1] - s["x"][0]) / sizes[s["image"]][1] for s in sources
                if s.get("image") in sizes and sizes[s["image"]][1] and s["x"][1] > s["x"][0])
    if not rs:
        return TRIM
    r = rs[len(rs) // 2]
    off = {t: abs(D.TRIMS[t][0] / D.TRIMS[t][1] - r) / r for t in FACING_TRIMS}
    best = min(off.values())
    w0 = D.TRIMS[TRIM][0]
    return min((t for t in FACING_TRIMS if off[t] <= best + 0.015), key=lambda t: (abs(D.TRIMS[t][0] - w0), off[t]))


def facing_edition(work: Path, models: list, lib, fonts: dict, path: Path, title: str | None = None,
                   trim: str = "auto", body_pt: float = BODY_PT, progress=print) -> dict:
    """The facing edition from flow pages: each printed page of the book,
    as photographed, faces its translation set as running text at a reading
    size. The run starts anew at each printed page. Where the translation
    needs more than one page, the original is repeated opposite each of
    them with a thin line in the margin beside the lines that page
    translates (as ArtScroll marks its Gemara pages), the lines of the
    footnotes set at its foot among them. Pages go original, translation,
    original, translation; the PDF asks for two-page openings. trim "auto":
    the book size shaped like the photographed pages (facing_trim). The
    original pages carry their OCR text as an invisible layer, so the PDF
    can be searched and copied from in both languages.
    Returns the report (also in <path>.json beside the PDF)."""
    import pymupdf
    from PIL import Image

    from ..facing import _mark, _ocr_lines
    from ..pdfimg import insert_page_picture
    from ..render import add_text_layer
    from .pdf import Line, draw_line
    work, path = Path(work), Path(path)
    blks, meta = blocks(work, models, None, per_page=True)
    meta["title"] = title or meta.get("title") or ""
    sources = meta["sources"]
    if trim not in D.TRIMS:
        trim = facing_trim(sources, {m.get("image"): m["size"] for _, m in models if m.get("size")})
    W, H = D.TRIMS[trim]
    placed: list = []
    rep: dict = {}

    def finish(doc, runs):
        # the source lines each translated page covers: by the share of its block's words set on it
        cover: dict = {}
        for n, bi, w0, w1, nw in placed:
            lines = (blks[bi] if isinstance(bi, int) else bi).get("lines") or []      # (a footnote: its own block)
            if not lines or w1 <= w0:
                continue
            k0 = min(len(lines) - 1, int(len(lines) * w0 / max(1, nw)))
            k1 = max(k0 + 1, int(round(len(lines) * w1 / max(1, nw))))
            for ln in lines[k0:k1]:
                if ln not in cover.setdefault(n, []):
                    cover[n].append(ln)
        count = Counter(runs)
        at: Counter = Counter()
        nth = []
        for r in runs:
            at[r] += 1
            nth.append(at[r])
        opened: dict = {}
        texts: dict = {}
        layer = [None]
        for i in range(len(runs) - 1, -1, -1):      # from the end: earlier page numbers stay as they are
            r = runs[i]
            src = sources[r] if r < len(sources) else None
            page = doc[i]
            if src is not None:
                lab = src["label"]
                ft = (f"p. {lab}" if not lab.startswith("scan") else lab) + \
                    (f"  ({nth[i]} / {count[r]})" if count[r] > 1 else "")
                draw_line(page, Line([(w, 400) for w in ft.split()], fonts["latin"], HEAD_PT + 0.5, False),
                          MARGIN, W - MARGIN, H - 34, "center", GREY)
            orig = doc.new_page(pno=i, width=W, height=H)
            img = work / "pages" / str(src.get("image") or "") if src else None
            if img is None or not img.is_file():
                continue
            if opened.get("path") != img:
                opened.clear()
                with Image.open(img) as im0:
                    opened.update(path=img, im=im0.convert("RGB"))
            im = opened["im"]
            a, b = src["x"]
            a, b = max(0, int(a)), min(im.width, int(b))
            cut = im.crop((a, 0, b, im.height))
            if count[r] > 1:
                _mark(cut, [[x0 - a, y0, x1 - a, y1] for x0, y0, x1, y1 in cover.get(i + 1, [])], rtl=src["rtl"])
            if cut.height > FACING_PX:
                cut = cut.resize((max(1, round(cut.width * FACING_PX / cut.height)), FACING_PX), Image.LANCZOS)
            k = min((W - 24) / cut.width, (H - 24) / cut.height)
            w, h = cut.width * k, cut.height * k
            insert_page_picture(orig, pymupdf.Rect((W - w) / 2, (H - h) / 2, (W + w) / 2, (H + h) / 2), cut,
                                max_px=FACING_PX)
            # the page's OCR lines as invisible text over the picture
            stem = src.get("stem")
            if stem not in texts:
                try:
                    texts[stem] = _ocr_lines(json.loads((work / "layout" / f"{stem}.json").read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    texts[stem] = []
            sc = h / im.height                      # points per pixel of the photo
            dx, dy = (W - w) / 2 / sc - a, (H - h) / 2 / sc
            lines = [{"text": ln["text"], "box": [ln["box"][0] + dx, ln["box"][1] + dy, ln["box"][2] + dx, ln["box"][3] + dy]}
                     for ln in texts[stem] if a <= (ln["box"][0] + ln["box"][2]) / 2 < b]
            try:
                layer[0] = add_text_layer(doc, orig, lines, sc, layer[0])
            except Exception:  # noqa: BLE001 - the page is whole without its text layer
                pass
        cat = doc.pdf_catalog()
        doc.xref_set_key(cat, "PageLayout", "/TwoPageLeft")
        if sources and sources[0]["rtl"]:
            doc.xref_set_key(cat, "ViewerPreferences", "<</Direction/R2L>>")
        rep.update(printed_pages=len(count), openings=len(runs), run_over=sum(1 for c in count.values() if c > 1),
                   most_pages_for_one=max(count.values()) if count else 0)

    wr = write_pdf(blks, meta, fonts, lib, path, trim, body_pt, plain=True, track=placed, finish=finish)
    rep.update(pdf=str(path), trim=wr["trim"], body_pt=wr["body_pt"], footnotes=wr["footnotes"],
               lines_set_smaller=wr["lines_set_smaller"])
    path.with_suffix(".json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    progress(f"facing edition: {rep['printed_pages']} printed pages on {rep['openings']} openings at "
             f"{rep['body_pt']:g} pt; {rep['run_over']} run over more than one")
    return rep
