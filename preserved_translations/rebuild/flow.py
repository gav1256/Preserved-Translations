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
* Notes are not tied to a place in the text (the OCR has no link from a
  note's mark to the note), so they cannot stand at the foot of the page
  their mark falls on. The notes and commentaries of one printed page
  follow that page's main text: under a short rule, in smaller type, each
  stream under its own label ("Footnotes", "Commentary column (right
  side)" ...). A Talmud page is therefore: the central text of the daf
  side, then each commentary of that side in turn.
* A main paragraph that runs over to the next printed page is finished
  first; that page's notes come after it.
* Running head: the book's title, and the section (the last heading)
  with the printed page the page goes on with ("Chapter 3 · p. 17");
  page number at the foot.
* Pictures travel with the text at their place; ornaments, bands and
  frames belong to the printed page's design and are left out.

* The Word file is the same book in Word's own terms: Title and Heading
  styles (the outline), "PT Flow ..." styles for text, notes and labels,
  the printed page inline in the character style "PT Source Page". The
  notes are paragraphs under their label, not Word footnotes: a Word
  footnote needs the place of its mark in the text, which is not known.

    blocks(work, models, title)        the book as a list of blocks
    write_pdf(...) / write_docx(...)   the two files, from the same blocks
"""
from __future__ import annotations

import io
import json
from collections import Counter
from pathlib import Path

from . import design as D
from . import fonts as F

TRIM = "6x9 in"        # the page of the flowing edition, unless one is asked for
BODY_PT = 11.0
NOTE_PT = 9.5
MARK_PT = 7.5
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
    from . import LEAD_WEIGHT
    out, bold = [], False
    for i, raw in enumerate(text.split()):
        w = raw
        if w.startswith("**"):
            bold, w = True, w[2:]
        ends = w.endswith("**")
        if ends:
            w = w[:-2]
        if w:
            out.append((w, LEAD_WEIGHT if i < lead and weight < 700 else (700 if bold else weight)))
        if ends:
            bold = False
    return out


def blocks(work: Path, models: list, title: str | None = None) -> tuple[list, dict]:
    """The translated book as blocks in reading order, and what is known
    about it. A block: {"kind": title | heading | para | rule | label |
    note | art, "words": [(word, weight)], "marks": {word index: printed
    page}, "rtl", "first" (no indent), "section" (heading text)}."""
    from . import _half_of, _translations
    work = Path(work)
    links = {}
    fp = work / "flow.json"
    if fp.exists():
        try:
            links = {b: a for a, b in json.loads(fp.read_text(encoding="utf-8")).get("links", [])}
        except (ValueError, TypeError):
            links = {}
    out: list = []
    by_para: dict = {}          # "stem/para" -> its block (to carry a paragraph over a page turn)
    heads: Counter = Counter()
    sources: list = []
    n = 0
    if title:
        out.append({"kind": "title", "words": _words(title, 700), "marks": {}, "rtl": F.is_rtl(title), "first": True})
    for stem, m in models:
        tr = _translations(work, stem)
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
            items = [it for it in m["items"] if it["type"] in ("text", "art") and it.get("half", _half_of(m, it)) == h]
            texts = [it for it in items if it["type"] == "text"]
            label = page_label(texts, n)
            said = lambda it: (tr.get(it.get("seg") or "") or it.get("text") or "").strip()  # noqa: E731
            run_head = [said(it) for it in sorted((t for t in texts if t["role"] == "head"),
                                                  key=lambda t: -t["size_px"]) if said(it)]
            for t in run_head[:1]:
                heads[t] += 1
            src = {"name": stem if len(halves) == 1 else f"{stem}_{'LR'[h]}", "label": label, "head": run_head}
            sources.append(src)
            pending = label        # the margin note goes on the first word set from this page
            main = [it for it in texts if _is_main(it) and it.get("stream")]
            loose = [it for it in items if (it["type"] == "art" and it.get("kind") == "picture" and it.get("asset"))
                     or (it["type"] == "text" and _is_main(it) and not it.get("stream"))]
            for it in sorted(loose, key=lambda t: t["bbox"][1]):   # a picture, a title read from artwork: by its height
                k = next((i for i, t in enumerate(main) if t["bbox"][1] >= it["bbox"][1]), len(main))
                main.insert(k, it)
            notes: dict = {}
            for it in texts:
                if not _is_main(it) and it["role"] not in ("head", "pageno", "foot"):
                    notes.setdefault(it.get("stream") or "", []).append(it)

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
                    head = kind == "para" and it["role"] in ("heading", "title")
                    key = f"{stem}/{it.get('para')}"
                    pieces = [p for p in text.split("\n") if p.strip()]
                    for pi, piece in enumerate(pieces):
                        ws = _words(piece, 700 if head else 400, it.get("lead_bold", 0) if pi == 0 and not head else 0)
                        if not ws:
                            continue
                        # one paragraph in several pieces (a column change), or run on from the page before
                        blk = None
                        if pi == 0 and not head:
                            if it.get("para") and it.get("para") == prev_para:
                                blk = by_para.get(key)
                            elif key in links and links[key] in by_para and prev_para is None:
                                blk = by_para[links[key]]
                        if blk is not None and blk["kind"] == kind:
                            if pending and kind == "para":
                                blk["marks"][len(blk["words"])] = pending
                                pending = None
                            blk["words"] += ws
                        else:
                            blk = {"kind": "heading" if head else kind, "words": ws, "marks": {}, "rtl": F.is_rtl(piece),
                                   "first": after_head, "center": head or it.get("align") == "center"}
                            if head:
                                blk["section"] = " ".join(w for w, _ in ws)
                                blk["level"] = 1 if it["role"] == "title" else 2
                            if pending and kind == "para":
                                blk["marks"][0] = pending
                                pending = None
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
                add(notes[sid], "note")
            if not first:
                out.append({"kind": "rule", "words": [], "marks": {}, "end": True})
    book_title = title or (heads.most_common(1)[0][0] if heads else "")
    sample = " ".join(w for b in out[:400] for w, _ in b["words"][:30])
    return out, {"title": book_title, "sources": sources, "rtl": F.is_rtl(sample) if sample.strip() else False}


# ------------------------------------------------------------------ PDF
def _cut(text: str, family: str, size: float, room: float, weight: int = 400) -> str:
    """As many whole words of a running head as fit its room."""
    from .pdf import width
    ws = text.split()
    while ws and width(" ".join(ws), family, weight, size) > room:
        ws.pop()
    return " ".join(ws) + (" …" if ws and len(ws) < len(text.split()) else "")


def write_pdf(blks: list, meta: dict, fonts: dict, lib, path: Path, trim: str = TRIM,
              body_pt: float = BODY_PT) -> dict:
    """Set the blocks on pages of their own. Returns the report: sizes,
    page count, where each printed page starts, lines that did not fit."""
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
    state = {"page": None, "y": top, "section": "", "n": 0, "fresh": True}
    starts: dict = {}
    tight = 0
    title = meta.get("title") or ""

    later: list = []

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
        state["page"] = doc.new_page(width=W, height=H)
        state["n"] += 1
        state["y"] = top + 0.75 * body_pt
        state["fresh"] = True
        pg, n = state["page"], state["n"]
        fam = lambda t: F.family_for(t, fonts)  # noqa: E731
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
        return int((bottom - state["y"]) // lead) + 1 if state["y"] <= bottom else 0

    new_page()
    for bi, b in enumerate(blks):
        kind = b["kind"]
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
        lines = break_lines(b["words"], fam, size, lambda i: measure - (indent if i == 0 else 0)) if b["words"] else []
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
            for i in range(done, done + take):
                ws = lines[i]
                line = Line(ws, fam, size, rtl)
                a, c = x0, x1
                if i == 0 and indent:
                    a, c = (a, c - indent) if rtl else (a + indent, c)
                last = i == len(lines) - 1
                align = "center" if b.get("center") else ("start" if last or kind == "label" else "justify")
                how = draw_line(state["page"], line, a, c, state["y"], align, GREY if kind == "label" else INK)
                if how["size"] < size * 0.98:
                    tight += 1
                here = [marks.pop(j) for j in sorted(marks) if wi <= j < wi + len(ws)] + state.pop("carry", [])
                for mi, lab in enumerate(here):
                    t = f"[p. {lab}]" if not lab.startswith("scan") else f"[{lab}]"
                    ml = Line([(t, 400)], fonts["latin"], MARK_PT * k, False)
                    yb = state["y"] + mi * MARK_PT * k * 1.15
                    later.append((ml, yb))
                    starts.setdefault(lab, state["n"])
                    state["src"] = lab
                wi += len(ws)
                state["y"] += lead
                state["fresh"] = False
            done += take
        if b.get("section"):
            state["section"] = b["section"]
            state["y"] += 0.25 * lead
        elif kind == "title":
            state["y"] += 0.8 * lead
    margin_notes()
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
            "lines_set_smaller": tight, "starts": starts}


# ------------------------------------------------------------------ DOCX
def write_docx(blks: list, meta: dict, fonts: dict, lib, path: Path, trim: str = TRIM,
               body_pt: float = BODY_PT) -> Path:
    """The same blocks as a Word file that flows: Word's own Title and
    Heading styles (so the headings are the document's outline), named
    styles for the text, the notes and their labels, the printed page in
    a character style of its own, a running head and a page number."""
    import docx
    from docx.enum.style import WD_STYLE_TYPE
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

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

    def runs(par, b):
        """The words as runs: a run per stretch of one weight, the printed
        page ("[p. 17]") in its own run where that page starts."""
        marks = b.get("marks") or {}
        cur, cur_bold = [], None

        def flush():
            if cur:
                r = par.add_run(" ".join(cur) + " ")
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
        flush()
        if par.runs and par.runs[-1].text.endswith(" "):
            par.runs[-1].text = par.runs[-1].text[:-1]
        text = " ".join(w for w, _ in b["words"])
        if text and F.is_rtl(text) != rtl_book:      # a paragraph left in the other language
            DX._bidi(par._p.get_or_add_pPr(), not rtl_book)
            for r in par.runs:
                if r.style is not mark:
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
    buf = io.BytesIO()
    doc.save(buf)
    Path(path).write_bytes(DX._embed_fonts(buf.getvalue(), used))
    return Path(path)


def flow_edition(work: Path, models: list, lib, fonts: dict, out: Path, pdf: bool = True, docx: bool = True,
                 trim: str = "auto", title: str | None = None, body_pt: float = BODY_PT, progress=print) -> dict:
    """Write out/flow.pdf, out/flow.docx and out/flow-report.json."""
    blks, meta = blocks(work, models, title)
    trim = trim if trim in D.TRIMS else TRIM
    res: dict = {}
    rep: dict = {"body_pt": body_pt, "trim": trim, "source_pages": len(meta["sources"])}
    if pdf:
        res["pdf"] = out / "flow.pdf"
        rep.update(write_pdf(blks, meta, fonts, lib, res["pdf"], trim, body_pt))
        progress(f"flowing edition: {rep['source_pages']} printed pages on {rep['pages']} pages at {rep['body_pt']:g} pt")
    if docx:
        res["docx"] = write_docx(blks, meta, fonts, lib, out / "flow.docx", trim, body_pt)
    rep["paragraphs"] = sum(1 for b in blks if b["kind"] == "para" and b["words"])
    rep["notes"] = sum(1 for b in blks if b["kind"] == "note")
    rep["headings"] = sum(1 for b in blks if b["kind"] in ("heading", "title"))
    (out / "flow-report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    res["report"] = rep
    return res
