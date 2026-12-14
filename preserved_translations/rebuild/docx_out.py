"""The rebuilt book as an editable Word file.

Text flows in real paragraphs with named styles (Body, Heading, Title,
Footnote, Running Head...), so a change to a style changes the whole
book. Hebrew paragraphs are right to left (w:bidi, w:rtl, complex-script
fonts); English ones left to right. Each printed page starts on a new
page, its columns are Word columns, its running head and page-number
footer are real headers and footers, and the book's ornaments are
pictures. The fonts are embedded in the file (Word's obfuscated font
parts), so the book looks the same on a computer without them."""
from __future__ import annotations

import io
import re
import uuid
import zipfile
from pathlib import Path

from . import design as D
from . import fonts as F

ROLE_STYLE = {"body": "PT Body", "small": "PT Small", "heading": "PT Heading", "title": "PT Title",
              "footnote": "PT Footnote", "head": "PT Running Head", "pageno": "PT Page Number",
              "caption": "PT Small", "commentary": "PT Commentary"}
LEAD = "PT Lead Word"


def style_key(it: dict, role: str) -> str:
    """The style of an item: its role, but running text printed in Rashi
    script (a commentary) has a style of its own, in the Rashi face."""
    if it.get("script") == "rashi" and role in ("body", "small", "footnote"):
        return "commentary"
    return role


def printed_number(text: str) -> tuple[int, str, bool] | None:
    """A printed page number as (value, Word number format, literal).
    Digits count in "decimal", a Hebrew numeral in "hebrew1" (א, ב ... יא).
    literal: a daf number (ב. or ב:), which no page field can count."""
    from .analyze import page_number
    t = page_number(text)
    if not t:
        return None
    if t.isdigit():
        return int(t), "decimal", False
    try:
        from sefer_ocr import marks
        v = marks.value(t)
    except Exception:  # pragma: no cover - engine missing
        v = None
    if not v:
        return None
    return v, "hebrew1", text.strip().endswith((".", ":"))


def word_font(family: str, weight: int) -> tuple[str, bool]:
    """Word's name for one face, and whether it is the bold of that name."""
    ws = F.FAMILIES.get(family, {400: ""})
    w = min(ws, key=lambda h: (abs(h - weight), -h))
    if w == 400:
        return family, False
    if w == 700:
        return family, True
    name = {500: "Medium", 900: "Black", 300: "Light"}.get(w, str(w))
    return f"{family} {name}", False


def _files_for(name: str) -> dict:
    """The font files Word embeds for a font name: {"Regular": path, "Bold": path}."""
    out = {}
    for fam, ws in F.FAMILIES.items():
        for w, f in ws.items():
            n, bold = word_font(fam, w)
            if n == name:
                out["Bold" if bold else "Regular"] = F.FONT_DIR / f
    return out


# ------------------------------------------------------------------ XML bits
# child order the schema requires (Word refuses a file with them out of order)
RPR_ORDER = ["rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike", "dstrike", "outline",
             "shadow", "emboss", "imprint", "noProof", "snapToGrid", "vanish", "webHidden", "color", "spacing",
             "w", "kern", "position", "sz", "szCs", "highlight", "u", "effect", "bdr", "shd", "fitText",
             "vertAlign", "rtl", "cs", "em", "lang", "eastAsianLayout", "specVanish", "oMath"]
PPR_ORDER = ["pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl", "numPr",
             "suppressLineNumbers", "pBdr", "shd", "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap",
             "overflowPunct", "topLinePunct", "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd",
             "snapToGrid", "spacing", "ind", "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc",
             "textDirection", "textAlignment", "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr",
             "sectPr", "pPrChange"]
SECT_ORDER = ["headerReference", "footerReference", "footnotePr", "endnotePr", "type", "pgSz", "pgMar",
              "paperSrc", "pgBorders", "lnNumType", "pgNumType", "cols", "formProt", "vAlign", "noEndnote",
              "titlePg", "textDirection", "bidi", "rtlGutter", "docGrid", "printerSettings", "sectPrChange"]


def _put(parent, child, order):
    """Insert child where the schema wants it, replacing one of its kind."""
    from docx.oxml.ns import qn
    tag = child.tag.split("}")[1]
    for el in parent.findall(qn("w:" + tag)):
        parent.remove(el)
    rank = order.index(tag) if tag in order else len(order)
    for i, el in enumerate(parent):
        t = el.tag.split("}")[1] if "}" in el.tag else el.tag
        if t in order and order.index(t) > rank:
            parent.insert(i, child)
            return child
    parent.append(child)
    return child


def _el(tag, **attrs):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    e = OxmlElement("w:" + tag)
    for k, v in attrs.items():
        e.set(qn("w:" + k), str(v))
    return e


def _set_run_fonts(rpr, name: str, size_pt: float | None, bold: bool, rtl: bool):
    from docx.oxml.ns import qn
    rf = _el("rFonts")
    for k in ("ascii", "hAnsi", "cs", "eastAsia"):
        rf.set(qn("w:" + k), name)
    _put(rpr, rf, RPR_ORDER)
    for tag in ("b", "bCs"):
        if bold:
            _put(rpr, _el(tag), RPR_ORDER)
        else:
            for el in rpr.findall(qn("w:" + tag)):
                rpr.remove(el)
    if size_pt:
        for tag in ("sz", "szCs"):
            _put(rpr, _el(tag, val=int(round(size_pt * 2))), RPR_ORDER)
    if rtl:
        _put(rpr, _el("rtl"), RPR_ORDER)


def _bidi(ppr, on: bool):
    from docx.oxml.ns import qn
    for el in ppr.findall(qn("w:bidi")):
        ppr.remove(el)
    if on:
        _put(ppr, _el("bidi"), PPR_ORDER)


def _anchor_behind(run, width_emu: int, height_emu: int, dy_emu: int):
    """Turn the run's inline picture into one set behind the text, centred
    on the column, dy below the paragraph's top (a frame round a title)."""
    from docx.oxml import parse_xml
    inline = run._r.find(".//{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}inline")
    if inline is None:
        return
    graphic = inline.find("{http://schemas.openxmlformats.org/drawingml/2006/main}graphic")
    docpr = inline.find("{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr")
    pid = docpr.get("id") if docpr is not None else "1"
    xml = (
        '<wp:anchor xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        f'distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="1" behindDoc="1" '
        'locked="0" layoutInCell="1" allowOverlap="1">'
        '<wp:simplePos x="0" y="0"/>'
        '<wp:positionH relativeFrom="column"><wp:align>center</wp:align></wp:positionH>'
        f'<wp:positionV relativeFrom="paragraph"><wp:posOffset>{dy_emu}</wp:posOffset></wp:positionV>'
        f'<wp:extent cx="{width_emu}" cy="{height_emu}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>'
        '<wp:wrapNone/>'
        f'<wp:docPr id="{pid}" name="Frame {pid}"/><wp:cNvGraphicFramePr/>'
        '</wp:anchor>')
    anchor = parse_xml(xml)
    anchor.append(graphic)
    parent = inline.getparent()
    parent.replace(inline, anchor)


def _page_field(par, size_pt, name, bold):
    """A PAGE field (the page number Word counts)."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    def run_with(child):
        r = OxmlElement("w:r")
        rpr = OxmlElement("w:rPr")
        r.append(rpr)
        _set_run_fonts(rpr, name, size_pt, bold, False)
        r.append(child)
        par._p.append(r)
    b = OxmlElement("w:fldChar")
    b.set(qn("w:fldCharType"), "begin")
    run_with(b)
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = " PAGE "
    run_with(it)
    e = OxmlElement("w:fldChar")
    e.set(qn("w:fldCharType"), "end")
    run_with(e)


# ------------------------------------------------------------------ layout
def _cx(it) -> float:
    c = it.get("column") or [it["bbox"][0], it["bbox"][2]]
    return (c[0] + c[-1]) / 2


def _blocks(items: list[dict], body: float, text_w: float, rtl: bool = True):
    """Items of one printed page in reading order, as blocks: ("full", item)
    or ("cols", [[items of column 1], [column 2], ...]) (right column first
    for a page printed right to left)."""
    flow = [it for it in items if not (it["type"] == "text" and it["role"] in ("head", "pageno"))]
    flow.sort(key=lambda it: it["bbox"][1])
    out: list = []
    zone: list = []

    def wide(it):
        x0, _, x1, _ = it["bbox"]
        if it["type"] == "text":
            cx0, cx1 = it.get("column", (x0, x1))
            return (cx1 - cx0) > 0.62 * text_w or it["role"] in ("title",)
        return (x1 - x0) > 0.62 * text_w

    def flush():
        if not zone:
            return
        xs = sorted({round(_cx(it) / (0.25 * text_w)) for it in zone})
        if len(xs) <= 1:
            out.extend(("full", it) for it in sorted(zone, key=lambda it: it["bbox"][1]))
        else:
            cols: dict = {}
            for it in zone:
                cols.setdefault(round(_cx(it) / (0.25 * text_w)), []).append(it)
            keys = sorted(cols, reverse=rtl)
            out.append(("cols", [sorted(cols[k], key=lambda it: it["bbox"][1]) for k in keys]))
        zone.clear()
    for it in flow:
        if wide(it):
            flush()
            out.append(("full", it))
        else:
            zone.append(it)
    flush()
    return out


def write_docx(models, book, lib, path: Path, translations: dict | None = None) -> Path:
    import docx
    from docx.enum.section import WD_SECTION
    from docx.enum.style import WD_STYLE_TYPE
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Emu, Pt

    doc = docx.Document()
    fonts_used: set[str] = set()
    hebrew = book.fonts["hebrew"]
    latin = book.fonts["latin"]
    target_rtl = None
    if translations:
        sample = " ".join(v for d in translations.values() for v in list(d.values())[:5])[:4000]
        target_rtl = F.is_rtl(sample) if sample.strip() else None
    # the file runs in the direction of the language it is in: the book's own
    # for its own text, the translation's for a translation (English: left to right)
    dirs = [m.get("direction", "rtl") for _, m in models]
    src_rtl = dirs.count("rtl") * 2 >= len(dirs)
    rtl_book = target_rtl if target_rtl is not None else src_rtl

    def body_pt(m, it):
        """An item's size as the PDF sets it (letter body, points)."""
        return D.snap(it["size_px"] * book.scale(m, it.get("half", 0)), book.sizes.get(it["role"], [])) * book.k

    # ---- styles: one per role (and one for commentary in Rashi script); each
    # at the size most of its text is set in, counted by letters
    seen: dict = {}
    for _, m in models:
        for it in m["items"]:
            if it["type"] == "text" and it.get("size_px"):
                seen.setdefault(style_key(it, it["role"]), []).append((body_pt(m, it), max(1, len(it.get("text") or ""))))

    def role_size(role, default):
        v = sorted(seen.get(role) or [])
        if not v:
            return default
        half, run = sum(n for _, n in v) / 2, 0
        for size, n in v:
            run += n
            if run >= half:
                return float(size)
        return float(v[-1][0])

    styles = doc.styles

    def make_style(name, role, weight, align, space_after=4.0, based="Normal"):
        try:
            st = styles[name]
        except KeyError:
            st = styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        st.base_style = styles[based]
        rtl = rtl_book
        fam = (book.fonts["rashi"] if role == "commentary" else hebrew) if rtl else latin
        letter = role_size(role, role_size("body", 6.5))
        size_pt = letter / F.LETTER_BODY.get(fam, 0.6) * (book.adj(fam) if hasattr(book, "adj") else 1.0)
        wname, bold = word_font(fam, weight)
        fonts_used.add(wname)
        rpr = st.element.get_or_add_rPr()
        _set_run_fonts(rpr, wname, size_pt, bold, rtl)
        ppr = st.element.get_or_add_pPr()
        _bidi(ppr, rtl)
        st.paragraph_format.alignment = align
        st.paragraph_format.space_after = Pt(space_after)
        st.paragraph_format.space_before = Pt(0)
        st.paragraph_format.line_spacing = 1.15
        return st, wname, size_pt, bold, rtl, fam, letter
    J = WD_ALIGN_PARAGRAPH.JUSTIFY
    C = WD_ALIGN_PARAGRAPH.CENTER
    S = {}
    S["body"] = make_style("PT Body", "body", 500, J, 6)
    S["small"] = make_style("PT Small", "small", 400, J, 4)
    S["heading"] = make_style("PT Heading", "heading", 700, C, 6)
    S["title"] = make_style("PT Title", "title", 900, C, 10)
    S["footnote"] = make_style("PT Footnote", "footnote", 400, J, 2)
    S["commentary"] = make_style("PT Commentary", "commentary", 400, J, 3)
    S["head"] = make_style("PT Running Head", "head", 700, WD_ALIGN_PARAGRAPH.RIGHT if rtl_book else WD_ALIGN_PARAGRAPH.LEFT, 0)
    S["pageno"] = make_style("PT Page Number", "pageno", 700, C, 0)
    S["caption"] = S["small"]
    # the heavy first word of a paragraph, as a character style
    lead = styles.add_style(LEAD, WD_STYLE_TYPE.CHARACTER)
    lname, lbold = word_font(hebrew, 900)
    fonts_used.add(lname)
    _set_run_fonts(lead.element.get_or_add_rPr(), lname, None, lbold, False)
    for role in ("heading", "title"):
        S[role][0].paragraph_format.keep_with_next = True

    # ---- page geometry: the book's text block
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Pt(book.W), Pt(book.H)
    tops, bots, lefts, rights, heads, foots = [], [], [], [], [], []
    for _, m in models:
        for h in range(len(D.page_halves(m))):
            s, ox, oy = book.transform(m, h)
            body = [it for it in m["items"] if it.get("half", 0) == h and it["type"] == "text"
                    and it["role"] not in ("head", "pageno")]
            if body:
                tops.append(oy + min(it["bbox"][1] for it in body) * s)
                bots.append(oy + max(it["bbox"][3] for it in body) * s)
                lefts.append(ox + min(it["bbox"][0] for it in body) * s)
                rights.append(ox + max(it["bbox"][2] for it in body) * s)
            hd = [it for it in m["items"] if it.get("half", 0) == h and it["type"] == "text" and it["role"] == "head"]
            if hd:
                heads.append(oy + min(it["bbox"][1] for it in hd) * s)

    def med(v, d):
        return float(sorted(v)[len(v) // 2]) if v else d
    top, bot = med(tops, 60), med(bots, book.H - 60)
    left, right = med(lefts, 50), med(rights, book.W - 50)
    sec.top_margin, sec.bottom_margin = Pt(max(36, top)), Pt(max(36, book.H - bot))
    sec.left_margin, sec.right_margin = Pt(max(30, left)), Pt(max(30, book.W - right))
    sec.header_distance = Pt(max(12, med(heads, 24)))
    sec.footer_distance = Pt(18)
    text_w_pt = book.W - max(30, left) - max(30, book.W - right)
    if rtl_book:
        _put(sec._sectPr, _el("bidi"), SECT_ORDER)

    def add_text(par_or_doc, text, it, role):
        st, wname, size, bold, srtl, sfam, sletter = S.get(style_key(it, role), S["body"])
        p = par_or_doc.add_paragraph(style=st)
        rtl = F.is_rtl(text)
        _bidi(p._p.get_or_add_pPr(), rtl)
        if it.get("align") == "center" or role in ("heading", "title"):
            p.alignment = C
        elif it.get("align") != "justify":
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if rtl else WD_ALIGN_PARAGRAPH.LEFT
        # the same face as the PDF (Rashi script where the page has it), and the
        # item's own size where it is not its style's (a Gemara over its commentary)
        fam = F.family_for(text, book.fonts, "rashi" if it.get("script") == "rashi" else "")
        own = None
        if it.get("size_px") and cur_model is not None:
            letter = body_pt(cur_model, it)
            if fam != sfam or abs(letter - sletter) > 0.08 * sletter:
                own = letter / F.LETTER_BODY.get(fam, 0.6) * (book.adj(fam) if hasattr(book, "adj") else 1.0)
        words = text.split()
        n_lead = it.get("lead_bold", 0) if role in ("body", "small", "footnote") else 0
        for i, chunk in enumerate([" ".join(words[:n_lead]), " ".join(words[n_lead:])]):
            if not chunk:
                continue
            r = p.add_run(chunk + (" " if i == 0 and n_lead and len(words) > n_lead else ""))
            rpr = r._r.get_or_add_rPr()
            if fam != sfam:
                wn, b = word_font(fam, 700 if bold else 400)
                fonts_used.add(wn)
                _set_run_fonts(rpr, wn, own, b, rtl)
            else:
                if own:
                    for tag in ("sz", "szCs"):
                        _put(rpr, _el(tag, val=int(round(own * 2))), RPR_ORDER)
                if rtl:
                    _put(rpr, _el("rtl"), RPR_ORDER)
            if i == 0 and n_lead:
                r.style = styles[LEAD]
        return p

    def add_art(container, it, max_w):
        if not it.get("asset"):
            return
        s, _, _ = book.transform(cur_model, it.get("half", 0))
        w = (it["bbox"][2] - it["bbox"][0]) * s
        h = (it["bbox"][3] - it["bbox"][1]) * s
        k = min(1.0, max_w / max(w, 1))
        p = container.add_paragraph()
        p.alignment = C
        p.paragraph_format.space_after = Pt(2)
        p.add_run().add_picture(str(lib.path(it["asset"])), width=Pt(w * k), height=Pt(h * k))

    # header / footer art: the band under the running head and above the page number
    def head_band(m, h):
        H = m["size"][1]
        bands = [it for it in m["items"] if it["type"] == "art" and it.get("half", 0) == h and it.get("asset")
                 and (it["bbox"][2] - it["bbox"][0]) > 0.5 * (D.page_halves(m)[h][1] - D.page_halves(m)[h][0])]
        top = [b for b in bands if b["bbox"][3] < 0.12 * H]
        bot = [b for b in bands if b["bbox"][1] > 0.88 * H]
        return (top[0] if top else None), (bot[0] if bot else None)

    # a first page without a printed number (a chapter opening) counts back
    # from the first page that has one, so the whole file agrees with the book
    printed = []
    for _, m in models:
        hs = list(range(len(D.page_halves(m))))
        for h in (hs[::-1] if len(hs) == 2 and m.get("direction", "rtl") == "rtl" else hs):
            ns = [it for it in m["items"] if it.get("half", 0) == h and it["type"] == "text" and it["role"] == "pageno"]
            printed.append(printed_number(ns[0]["lines"][0]["text"]) if ns else None)
    lead_in = None
    j = next((i for i, n in enumerate(printed) if n), None)
    if j and not printed[j][2] and printed[j][0] - j >= 1:
        lead_in = (printed[j][0] - j, printed[j][1], False)
    first = True
    last_head = None
    cur_model = None
    for stem, m in models:
        cur_model = m
        tr = (translations or {}).get(stem) if translations is not None else None
        halves = D.page_halves(m)
        order = list(range(len(halves)))
        if len(halves) == 2 and m.get("direction", "rtl") == "rtl":
            order.reverse()
        for h in order:
            items = [it for it in m["items"] if it.get("half", 0) == h]
            if not first:
                sec = doc.add_section(WD_SECTION.NEW_PAGE)
            first = False
            hb, fb = head_band(m, h)
            heads = [it for it in items if it["type"] == "text" and it["role"] == "head"]
            page_rtl = m.get("direction", "rtl") == "rtl"
            heads.sort(key=lambda it: -it["bbox"][2] if page_rtl else it["bbox"][0])
            head_txt = " ".join(" ".join(l["text"] for l in it["lines"]) for it in heads)
            if tr:
                head_txt = " ".join(tr.get(it.get("seg") or "", "") or " ".join(l["text"] for l in it["lines"])
                                    for it in heads) or head_txt
            # the printed page number: Word counts from it, in the book's numerals
            # (Hebrew letters where the book has them and the file is in Hebrew)
            nums = [it for it in items if it["type"] == "text" and it["role"] == "pageno"]
            num = printed_number(nums[0]["lines"][0]["text"]) if nums else None
            if lead_in and not num:
                num = lead_in      # (only the first page can be before the first number)
            lead_in = None
            literal = nums[0]["lines"][0]["text"].strip() if num and num[2] and rtl_book else None
            key = (head_txt, hb.get("asset") if hb else None, fb.get("asset") if fb else None, literal)
            if key != last_head or first:
                hdr = sec.header
                hdr.is_linked_to_previous = False
                for p in list(hdr.paragraphs):
                    p._p.getparent().remove(p._p)
                if head_txt:
                    add_text(hdr, head_txt, {"align": "start"}, "head")
                if hb:
                    add_art(hdr, hb, text_w_pt)
                ftr = sec.footer
                ftr.is_linked_to_previous = False
                for p in list(ftr.paragraphs):
                    p._p.getparent().remove(p._p)
                if fb:
                    add_art(ftr, fb, text_w_pt)
                st = S["pageno"]
                p = ftr.add_paragraph(style=st[0])
                if literal:
                    # a daf number (ב. / ב:) is no count Word can keep: set as it is printed
                    r = p.add_run(literal)
                    _put(r._r.get_or_add_rPr(), _el("rtl"), RPR_ORDER)
                else:
                    _page_field(p, st[2], st[1], st[3])
                last_head = key
            if num:
                _put(sec._sectPr, _el("pgNumType", fmt=num[1] if rtl_book else "decimal", start=num[0]), SECT_ORDER)
            else:
                # a new section copies the one before it: this page counts on from it
                for el in sec._sectPr.findall(qn("w:pgNumType")):
                    el.attrib.pop(qn("w:start"), None)
            s, ox, oy = book.transform(m, h)
            a, b = halves[h]
            body_items = [it for it in items if not (it is hb or it is fb)]
            frames = [it for it in body_items if it.get("kind") == "frame"
                      and any(t.get("in_frame") for t in body_items if t["type"] == "text")]
            for kind, blk in _blocks(body_items, m["body_px"], (b - a) * 0.8, page_rtl):
                if kind == "full":
                    _add_item(blk, doc, tr, add_text, add_art, text_w_pt, s, frames, lib)
                else:
                    # a run of columns: a continuous section with that many columns
                    cs = doc.add_section(WD_SECTION.CONTINUOUS)
                    _cols(cs, len(blk), 14)
                    for ci, col in enumerate(blk):
                        for it in col:
                            _add_item(it, doc, tr, add_text, add_art, text_w_pt / len(blk), s, frames, lib)
                        if ci < len(blk) - 1:
                            doc.add_paragraph().add_run().add_break(WD_BREAK.COLUMN)
                    back = doc.add_section(WD_SECTION.CONTINUOUS)
                    _cols(back, 1, 0)
    buf = io.BytesIO()
    doc.save(buf)
    data = _embed_fonts(buf.getvalue(), fonts_used)
    path.write_bytes(data)
    return path


def _cols(sec, n: int, gap_pt: float):
    _put(sec._sectPr, _el("cols", num=n, space=int(gap_pt * 20)), SECT_ORDER)
    if n > 1:
        # a new section copies the one before it: keep its book direction
        pass


def _add_item(it, doc, tr, add_text, add_art, max_w, s, frames=(), lib=None):
    if it["type"] == "art":
        if it.get("kind") == "frame" and any(f is it for f in frames):
            return  # set behind its title
        add_art(doc, it, max_w)
        return
    if it["type"] == "rule" or it["type"] == "box":
        return
    role = it["role"]
    text = None
    if tr:
        text = tr.get(it.get("seg") or "")
    if not text:
        text = " ".join(l["text"] for l in it["lines"])
        text = re.sub(r"-\s+", "", text) if not F.is_rtl(text) else text
    p = None
    for para in [t for t in text.split("\n") if t.strip()]:
        p = add_text(doc, para, it, role)
    if p is not None and it.get("in_frame"):
        from docx.shared import Pt
        fr = [f for f in frames if f.get("asset") and f["bbox"][0] <= it["bbox"][0] and f["bbox"][2] >= it["bbox"][2]
              and f["bbox"][1] <= it["bbox"][1] and f["bbox"][3] >= it["bbox"][3]]
        if fr:
            f = fr[0]
            w, h = (f["bbox"][2] - f["bbox"][0]) * s, (f["bbox"][3] - f["bbox"][1]) * s
            k = min(1.0, max_w / max(1.0, w))
            # room above and below the title for the frame
            p.paragraph_format.space_before = Pt(max(0.0, (it["bbox"][1] - f["bbox"][1]) * s * k))
            p.paragraph_format.space_after = Pt(max(0.0, (f["bbox"][3] - it["bbox"][3]) * s * k))
            r = p.add_run()
            r.add_picture(str(lib.path(f["asset"])), width=Pt(w * k), height=Pt(h * k))
            _anchor_behind(r, int(Pt(w * k)), int(Pt(h * k)), 0)


def _embed_fonts(data: bytes, names: set[str]) -> bytes:
    """Put the fonts into the .docx (ECMA-376 §17.8.1: obfuscated font
    parts named in fontTable.xml, and settings that tell Word to use them)."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    files = {n: zin.read(n) for n in zin.namelist()}
    font_table = files["word/fontTable.xml"].decode("utf-8")
    rels_name = "word/_rels/fontTable.xml.rels"
    rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    entries = []
    n = 0
    for name in sorted(names):
        faces = _files_for(name)
        if not faces:
            continue
        emb = []
        for style, fpath in faces.items():
            n += 1
            key = "{" + str(uuid.uuid4()).upper() + "}"
            raw = bytearray(Path(fpath).read_bytes())
            kb = bytes.fromhex(key.strip("{}").replace("-", ""))[::-1]
            for i in range(32):
                raw[i] ^= kb[i % 16]
            part = f"fonts/font{n}.odttf"
            files["word/" + part] = bytes(raw)
            rid = f"rIdF{n}"
            rels.append(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                        f'relationships/font" Target="{part}"/>')
            emb.append(f'<w:embed{style} r:id="{rid}" w:fontKey="{key}"/>')
        entries.append(f'<w:font w:name="{name}"><w:charset w:val="B1"/><w:family w:val="roman"/>'
                       f'<w:pitch w:val="variable"/>{"".join(emb)}</w:font>')
    rels.append("</Relationships>")
    if not entries:
        return data
    # drop any entry python-docx wrote for these names, add ours
    for name in names:
        font_table = re.sub(rf'<w:font w:name="{re.escape(name)}">.*?</w:font>', "", font_table, flags=re.S)
    if 'xmlns:r=' not in font_table.split(">", 2)[1]:
        font_table = font_table.replace("<w:fonts ", '<w:fonts xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" ', 1)
    font_table = font_table.replace("</w:fonts>", "".join(entries) + "</w:fonts>")
    files["word/fontTable.xml"] = font_table.encode("utf-8")
    files[rels_name] = "\n".join(rels).encode("utf-8")
    ct = files["[Content_Types].xml"].decode("utf-8")
    if 'Extension="odttf"' not in ct:
        ct = ct.replace("<Types ", "<Types ", 1).replace(
            "</Types>", '<Default Extension="odttf" ContentType="application/vnd.openxmlformats-officedocument.obfuscatedFont"/></Types>')
    files["[Content_Types].xml"] = ct.encode("utf-8")
    st = files["word/settings.xml"].decode("utf-8")
    if "embedTrueTypeFonts" not in st:
        st = re.sub(r"(<w:settings[^>]*>)", r"\1<w:embedTrueTypeFonts/><w:saveSubsetFonts/>", st, count=1)
        st = st.replace("<w:saveSubsetFonts/>", "")
    files["word/settings.xml"] = st.encode("utf-8")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, b in files.items():
            z.writestr(name, b)
    return out.getvalue()
