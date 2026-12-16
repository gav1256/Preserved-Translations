"""Clean rebuild on a made-up page (no book text or images in the repo)."""
import json
import zipfile

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

pytest.importorskip("pymupdf")
pytest.importorskip("docx")

from preserved_translations import rebuild as RB  # noqa: E402
from preserved_translations.rebuild import analyze as A  # noqa: E402
from preserved_translations.rebuild import fonts as F  # noqa: E402

W, H, BODY = 1200, 1700, 20
LINES = [  # two columns of Hebrew text (right column first)
    "שלום עולם זה משפט ראשון בעמוד של הספר הזה",
    "וזה משפט אחר שבא אחריו בשורה השנייה כאן",
    "ועוד שורה שלישית עם כמה מילים נוספות לבדיקה",
    "והשורה הרביעית מסיימת את הפסקה הראשונה",
]


def _font(size):
    return ImageFont.truetype(str(F.FONT_DIR / "FrankRuhlLibre-Medium.ttf"), size)


def make_work(tmp_path):
    work = tmp_path / "book"
    for d in ("pages", "layout", "translations"):
        (work / d).mkdir(parents=True)
    im = Image.new("RGB", (W, H), (246, 242, 232))
    d = ImageDraw.Draw(im)
    f = _font(34)
    segs = []

    def line(x1, y, text, font=f):
        w = d.textlength(text, font=font, direction="rtl") if hasattr(d, "textlength") else 0
        box = d.textbbox((x1 - w, y), text, font=font, direction="rtl")
        d.text((x1 - w, y), text, font=font, fill=(20, 20, 20), direction="rtl")
        return [int(v) for v in box]

    try:
        line(100, 10, "א")
    except Exception:  # pragma: no cover  (Pillow without raqm/fribidi)
        pytest.skip("Pillow cannot draw right-to-left text here")
    im = Image.new("RGB", (W, H), (246, 242, 232))
    d = ImageDraw.Draw(im)
    # a framed title
    d.rectangle((300, 120, 900, 260), outline=(40, 40, 40), width=6)
    d.rectangle((316, 136, 884, 244), outline=(40, 40, 40), width=2)
    tb = line(780, 160, "כותרת הפרק", _font(52))
    segs.append({"id": "s0", "kind": "text", "bbox": tb, "role": "heading", "para": "p0", "stream": "0:0",
                 "text": "כותרת הפרק",
                 "lines": [{"bbox": tb, "text": "כותרת הפרק", "conf": 92, "height": tb[3] - tb[1], "body": 36}]})
    # two columns, a rule between text and footnote
    for c, (x1, x0) in enumerate(((1100, 640), (560, 100))):
        ls = []
        for i, t in enumerate(LINES):
            b = line(x1, 360 + i * 60, t)
            ls.append({"bbox": [x0, b[1], x1, b[3]], "text": t, "conf": 90, "height": b[3] - b[1], "body": BODY})
        bb = [x0, ls[0]["bbox"][1], x1, ls[-1]["bbox"][3]]
        segs.append({"id": f"s{c + 1}", "kind": "text", "bbox": bb, "role": "", "para": f"p{c + 1}",
                     "stream": "0:0", "text": " ".join(LINES), "lines": ls})
    d.line((100, 1400, 1100, 1400), fill=(30, 30, 30), width=3)
    pb = line(620, 1560, "יב", _font(34))
    segs.append({"id": "s9", "kind": "text", "bbox": pb, "role": "foot", "para": "p9", "stream": "0:h",
                 "text": "יב", "lines": [{"bbox": pb, "text": "יב", "conf": 90, "height": pb[3] - pb[1],
                                          "body": BODY}]})
    im.save(work / "pages" / "001.png")
    lay = {"image": "001.png", "body_size": BODY, "direction": "rtl", "segments": segs,
           "paragraphs": [{"id": s["para"], "stream": s["stream"], "segs": [s["id"]]} for s in segs],
           "streams": []}
    (work / "layout" / "001.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    tr = {"s0": "The Chapter Title", "s1": "**Hello** world, " * 12, "s2": "And another paragraph here. " * 6,
          "s9": "12"}
    (work / "translations" / "001.json").write_text(json.dumps(tr), encoding="utf-8")
    return work


def test_fonts_are_bundled_and_weights_map_to_real_faces():
    for fam, ws in F.FAMILIES.items():
        for f in ws.values():
            assert (F.FONT_DIR / f).exists(), f
    assert F.face("EB Garamond", 500) == "EB Garamond 400"
    assert F.face("Frank Ruhl Libre", 900) == "Frank Ruhl Libre 900"
    assert F.family_for("שלום", F.FONT_SETS["seforim"]) == "Frank Ruhl Libre"
    assert F.family_for("Hello", F.FONT_SETS["seforim"]) == "EB Garamond"
    assert (F.FONT_DIR / "OFL.txt").exists()


def test_words_bold_markup_and_lead():
    ws = RB._words("**Bold words** then plain", 400, 1)
    assert ws[0] == ("Bold", RB.LEAD_WEIGHT)
    assert ws[1][1] >= 700 and ws[2][1] == 400


def test_page_columns_drop_a_paragraph_run_across_the_gutter():
    def it(c, n=3):
        return {"role": "body", "column": list(c), "lines": [{}] * n}
    cols = RB._page_columns([it((100, 560)), it((102, 558)), it((640, 1100)), it((100, 1100))])
    assert sorted(cols) == [(100, 560), (640, 1100)]


def test_drop_found_text_takes_out_only_added_lines():
    lay = {"segments": [{"id": "s1"}, {"id": "r1", "found_by": "rebuild"}],
           "paragraphs": [{"id": "p1", "segs": ["s1"]}, {"id": "p2", "segs": ["r1"]}],
           "streams": [{"id": "0:0", "paragraphs": ["p1", "p2"]}]}
    assert RB.drop_found_text(lay)
    assert [s["id"] for s in lay["segments"]] == ["s1"]
    assert lay["streams"][0]["paragraphs"] == ["p1"]
    assert not RB.drop_found_text(lay)


def test_rebuild_original_and_translation(tmp_path):
    import pymupdf
    work = make_work(tmp_path)
    m = dict(RB.page_models(work, progress=lambda *a: None))["001"]
    kinds = {(i["type"], i.get("kind")) for i in m["items"]}
    assert ("rule", None) in kinds
    roles = {i.get("seg"): i["role"] for i in m["items"] if i["type"] == "text"}
    assert roles["s1"] == "body" and roles["s2"] == "body"

    out = RB.rebuild(work, "original", progress=lambda *a: None)
    doc = pymupdf.open(out["pdf"])
    text = doc[0].get_text()
    assert "שלום" in text or "םולש" in text
    fonts = {f[3] for f in doc[0].get_fonts()}
    assert any("Frank Ruhl" in f for f in fonts)
    assert out["docx"].exists()
    with zipfile.ZipFile(out["docx"]) as z:
        xml = z.read("word/document.xml").decode("utf-8")
        assert "<w:bidi" in xml and "<w:rtl" in xml
        assert any(n.endswith(".odttf") for n in z.namelist())  # fonts travel inside the file
        styles = z.read("word/styles.xml").decode("utf-8")
        assert "PT Body" in styles

    out = RB.rebuild(work, "translation", progress=lambda *a: None)
    doc = pymupdf.open(out["pdf"])
    text = doc[0].get_text()
    assert "Hello" in text and "**" not in text
    assert "Chapter Title" in text
    # the translation never runs over the page's foot
    for b in doc[0].get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            assert ln["bbox"][3] <= doc[0].rect.height


def test_text_like_rows_join_words_but_not_heads_of_two_sizes():
    art = np.zeros((200, 800), bool)
    for x in range(100, 300, 30):   # big letters
        art[50:90, x:x + 18] = True
    for x in range(320, 500, 20):   # small letters, close by
        art[60:84, x:x + 12] = True
    regions = [[100, 50, 300, 90], [320, 60, 500, 84]]
    out = A._join_text_rows(regions, art, 20)
    assert len(out) == 2


# ---- roles come from the OCR layout (schema 2)
def _item(role, text, size=20, n=1, level=None, bbox=(100, 100, 300, 130), **kw):
    return {"type": "text", "role": role, "ocr_role": role, "level": level, "half": 0, "size_px": size,
            "bbox": list(bbox), "align": "start", "lines": [{"text": text, "bbox": list(bbox)}] * n, **kw}


def test_page_number_is_a_real_numeral():
    pytest.importorskip("sefer_ocr")
    assert A.page_number("17") == "17" and A.page_number("יז") == "יז" and A.page_number("ב.") == "ב"
    assert A.page_number('רש"י') is None and A.page_number("ערוך") is None and A.page_number("שלום עולם") is None


def test_layout_roles_are_taken_as_given():
    pytest.importorskip("sefer_ocr")
    commentary = [_item("", "פירוש " * 8, size=14, n=6, level=1, bbox=(100, 900, 1100, 1200)) for _ in range(3)]
    verse = _item("", "פסוק גדול", size=20, n=1, level=0, bbox=(500, 300, 1100, 340), bold=True)
    num = _item("pageno", "17", bbox=(1000, 50, 1030, 75))
    piece = _item("head", "ב", bbox=(500, 50, 520, 75))          # the ב of "סימן ב" beside a named page number
    title = _item("head", 'רש"י', bbox=(800, 50, 860, 75))
    note = _item("footnote", "הערה", size=14, level=9, bbox=(100, 1300, 1100, 1330))
    texts = commentary + [verse, num, piece, title, note]
    roles = [A._role(t, texts, texts, 14, 1700, 2) for t in texts]
    # the main stream sets the main size: a verse in larger type is not a heading
    assert roles == ["small"] * 3 + ["body", "pageno", "head", "head", "footnote"]
    # a layout without roles of its own falls back to the guesses
    old = [dict(t, level=None) for t in texts]
    assert A._role(old[3], old, old, 14, 1700, 1) == "heading"
    assert A._role(old[5], old, old, 14, 1700, 1) == "pageno"


def test_schema2_page_number_in_the_head_is_text(tmp_path):
    pytest.importorskip("sefer_ocr")
    work = make_work(tmp_path)
    lp = work / "layout" / "001.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    lay["schema"] = 2
    lay["streams"] = [{"id": "0:0", "level": 0, "paragraphs": []}, {"id": "0:h", "level": -1, "paragraphs": []}]
    for sg in lay["segments"]:
        if sg["id"] == "s9":
            sg["role"] = "pageno"
            sg["lines"][0]["conf"] = 30      # read with little confidence: still the page number
    lp.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    m = dict(RB.page_models(work, progress=lambda *a: None))["001"]
    roles = {i.get("seg"): i["role"] for i in m["items"] if i["type"] == "text"}
    assert roles["s9"] == "pageno" and roles["s1"] == "body" and roles["s0"] == "title"
    assert m["version"] == RB.ANALYSER_VERSION and m["schema"] == 2


def test_reader_tag_alone_is_not_rashi_script():
    def it(role, level, size, tag="DictaRashi", n=4):
        return {"type": "text", "role": role, "level": level, "size_px": size, "half": 0,
                "lines": [{"text": "אבג דהו", "ocr": tag}] * n}
    # a Talmud page: every line was read by the Rashi reader
    gemara, rashi, head, num = it("body", 0, 14), it("body", 1, 12), it("head", -1, 18, n=1), it("pageno", -1, 18, n=1)
    A._scripts([gemara, rashi, head, num], 12)
    assert [t["script"] for t in (gemara, rashi, head, num)] == ["square", "rashi", "square", "square"]
    fs = F.FONT_SETS["seforim"]
    assert RB._family("אבג", gemara, fs) == fs["hebrew"] and RB._family("אבג", rashi, fs) == fs["rashi"]
    # a book printed wholly in Rashi script: no commentary beside the main text
    main, head = it("body", 0, 14), it("head", -1, 18, n=1)
    A._scripts([main, head], 14)
    assert main["script"] == "rashi" and head["script"] == "square"
    # the layout's own word wins when a stream carries one
    a, b = dict(it("body", 0, 14), stream_script="rashi"), dict(it("body", 1, 12), stream_script="square")
    A._scripts([a, b], 12)
    assert (a["script"], b["script"]) == ("rashi", "square")
    # square type read by the usual reader stays square
    c = it("body", 0, 14, tag="")
    A._scripts([c], 14)
    assert c["script"] == "square"


# ---- the Word file: faces, sizes, page numbers, direction
def test_printed_number_formats():
    pytest.importorskip("sefer_ocr")
    from preserved_translations.rebuild import docx_out as DX
    assert DX.printed_number("17") == (17, "decimal", False)
    assert DX.printed_number("יב") == (12, "hebrew1", False)
    assert DX.printed_number("ב.") == (2, "hebrew1", True)
    assert DX.printed_number("שלום") is None
    assert DX.style_key({"script": "rashi"}, "body") == "commentary"
    assert DX.style_key({"script": "rashi"}, "head") == "head" and DX.style_key({}, "body") == "body"


def _docx_parts(path):
    with zipfile.ZipFile(path) as z:
        return z.read("word/document.xml").decode("utf-8"), z.read("word/styles.xml").decode("utf-8"), z.namelist()


def test_docx_numbers_direction_and_rashi_face(tmp_path):
    import re
    pytest.importorskip("sefer_ocr")
    work = make_work(tmp_path)
    lp = work / "layout" / "001.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    lay["schema"] = 2
    lay["streams"] = [{"id": "0:0", "level": 0, "paragraphs": []}, {"id": "0:1", "level": 1, "paragraphs": []}]
    for sg in lay["segments"]:
        if sg["id"] == "s2":            # the left column is a commentary, read by the Rashi reader
            sg["stream"] = "0:1"
            for l in sg["lines"]:
                l["ocr"] = "DictaRashi"
    lp.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    out = RB.rebuild(work, "original", pdf=False, images=False, progress=lambda *a: None)
    xml, styles, names = _docx_parts(out["docx"])
    # the book's page יב is page 12, counted in Hebrew letters
    assert re.search(r'<w:pgNumType[^>]*w:start="12"', xml) and re.search(r'<w:pgNumType[^>]*w:fmt="hebrew1"', xml)
    assert "<w:bidi/>" in re.search(r"<w:sectPr.*?</w:sectPr>", xml, flags=re.S).group(0)
    assert "PT Commentary" in styles and "Noto Rashi Hebrew" in styles
    assert '<w:pStyle w:val="PTCommentary"/>' in xml
    # the heading is larger than the text (each style at its own size)
    size = {n: int(v) for n, v in re.findall(r'<w:style [^>]*w:styleId="(PT\w+)".*?<w:sz w:val="(\d+)"', styles, flags=re.S)}
    assert size["PTTitle"] > size["PTBody"]

    # an English translation runs left to right, and counts in digits
    out = RB.rebuild(work, "translation", pdf=False, images=False, progress=lambda *a: None)
    xml, styles, names = _docx_parts(out["docx"])
    for sect in re.findall(r"<w:sectPr.*?</w:sectPr>", xml, flags=re.S):
        assert "<w:bidi/>" not in sect
    assert re.search(r'<w:pgNumType[^>]*w:start="12"', xml) and 'w:fmt="hebrew1"' not in xml


# ---- fit report of a translated rebuild
def test_fit_report_marks_tight_pages():
    rows = [{"seg": "s1", "role": "body", "factor": 0.6, "pt": 5.0, "overflow": True, "chars": 900},
            {"seg": "s2", "role": "heading", "factor": 1.0, "pt": 14.0, "overflow": False, "chars": 20}]
    ok = [{"seg": "s1", "role": "body", "factor": 0.95, "pt": 10.5, "overflow": False, "chars": 500}]
    rep = RB.fit_report([("p1", rows), ("p2", ok), ("p3", [])])
    assert rep["pages"]["p1"]["tight"] and rep["pages"]["p1"]["body_pt"] == 5.0 and rep["pages"]["p1"]["overflow"] == 1
    assert not rep["pages"]["p2"]["tight"] and not rep["pages"]["p3"]["tight"]
    sm = rep["summary"]
    assert sm["tight_pages"] == 1 and sm["tight"] == ["p1"] and sm["translated_pages"] == 2
    assert sm["smallest_body_pt"] == 5.0 and sm["readable_pt"] == RB.READABLE_PT


def test_translation_writes_fit_json_and_warns(tmp_path):
    work = make_work(tmp_path)
    said = []
    out = RB.rebuild(work, "translation", docx=False, images=False, progress=said.append)
    fp = work / "clean" / "translation" / "fit.json"
    rep = json.loads(fp.read_text(encoding="utf-8"))
    assert out["fit"]["path"] == fp and rep["summary"]["pages"] == 1
    assert {p["seg"] for p in rep["pages"]["001"]["paragraphs"]} >= {"s1", "s2"}
    assert not any(m.startswith("warning") for m in said)
    # four times the text cannot be read in the same room: said aloud, and in the report
    tp = work / "translations" / "001.json"
    tr = json.loads(tp.read_text(encoding="utf-8"))
    tr["s1"] = "A much longer translation of the same paragraph. " * 40
    tp.write_text(json.dumps(tr), encoding="utf-8")
    said.clear()
    out = RB.rebuild(work, "translation", docx=False, images=False, progress=said.append)
    assert out["fit"]["tight_pages"] == 1 and out["fit"]["smallest_body_pt"] < RB.READABLE_PT
    assert any(m.startswith("warning") and "too tight" in m for m in said)
    # the book's own text has no fit to report
    assert "fit" not in RB.rebuild(work, "original", docx=False, images=False, progress=lambda *a: None)


def _label(page) -> str:
    """A page's label as a reader sees it. PyMuPDF before 2.0 hands back a
    Unicode prefix still in its PDF hex form (<FEFF...>); decode that."""
    s = page.get_label()
    if s.startswith("<FEFF") and s.endswith(">"):
        return bytes.fromhex(s[5:-1]).decode("utf-16-be")
    return s


def test_pdf_knows_its_title_direction_and_page_numbers(tmp_path):
    import pymupdf
    pytest.importorskip("sefer_ocr")
    work = make_work(tmp_path)
    out = RB.rebuild(work, "original", docx=False, images=False, progress=lambda *a: None, title="ספר לדוגמה")
    doc = pymupdf.open(out["pdf"])
    cat = doc.pdf_catalog()
    assert doc.metadata["title"] == "ספר לדוגמה"
    assert "R2L" in doc.xref_get_key(cat, "ViewerPreferences")[1] and "he" in doc.xref_get_key(cat, "Lang")[1]
    assert _label(doc[0]) == "יב"          # the printed number, as printed
    # an English translation turns its pages from the left, and keeps the printed page number
    out = RB.rebuild(work, "translation", docx=False, images=False, progress=lambda *a: None)
    doc = pymupdf.open(out["pdf"])
    assert "R2L" not in doc.xref_get_key(doc.pdf_catalog(), "ViewerPreferences")[1]
    assert "יב" in doc[0].get_text() or "בי" in doc[0].get_text()


def test_decimal_page_labels_run_on():
    import pymupdf
    doc = pymupdf.open()
    for _ in range(4):
        doc.new_page()
    RB._pdf_housekeeping(doc, [None, "17", "18", None], rtl=False, title=None, hebrew=False)
    assert [_label(doc[i]) for i in range(4)] == ["16", "17", "18", "19"]


def test_hebrew_page_label_is_stored_as_unicode():
    import pymupdf
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page()
    RB._pdf_housekeeping(doc, ["יב", "יג", None], rtl=True, title=None, hebrew=True)
    raw = doc.tobytes()
    assert b"<FEFF05D905D1>" in raw and b"<D799D791>" not in raw   # UTF-16 with its mark, never UTF-8 bytes
    assert [_label(doc[i]) for i in range(2)] == ["יב", "יג"]


def _one_line(words, x0, x1, align="justify", size=14.0, fam="Frank Ruhl Libre"):
    import pymupdf
    from preserved_translations.rebuild import pdf as P
    doc = pymupdf.open()
    page = doc.new_page()
    line = P.Line([(w, 500) for w in words], fam, size, True)
    how = P.draw_line(page, line, x0, x1, 100, align)
    spans = [sp for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) for sp in l["spans"]
             if sp["text"].strip()]
    return page, line, how, spans


def test_justified_line_fills_its_box_with_plain_spaces():
    words = "אבגד הוזח טיכל מנסע פצקר שתאב".split()
    page, line, how, spans = _one_line(words, 100, 400)
    assert how["justified"] and how["size"] == 14.0
    text = page.get_text("text")
    assert " " not in text and " " not in text
    assert " ".join(text.split()) == " ".join(words)          # logical order, one space between words
    assert page.search_for("הוזח טיכל") and page.search_for("פצקר שתאב")
    assert min(sp["bbox"][0] for sp in spans) < 102 and max(sp["bbox"][2] for sp in spans) > 398
    assert all(abs(sp["size"] - 14.0) < 0.01 for sp in spans)


def test_line_too_wide_closes_its_spaces_before_it_is_set_smaller():
    from preserved_translations.rebuild import pdf as P
    words = "אבגד הוזח טיכל מנסע פצקר שתאב".split()
    nat = P.Line([(w, 500) for w in words], "Frank Ruhl Libre", 14.0, True).natural()
    page, line, how, spans = _one_line(words, 100, 100 + nat * 0.98)
    assert how["size"] == 14.0 and P.MIN_SPACE <= how["space"] < 1.0
    assert max(sp["bbox"][2] for sp in spans) - min(sp["bbox"][0] for sp in spans) <= nat * 0.98 + 1
    assert page.search_for("הוזח טיכל")
    # far too wide: smaller type is the last resort
    page, line, how, spans = _one_line(words, 100, 100 + nat * 0.8)
    assert how["size"] < 14.0 and how["space"] == P.MIN_SPACE


def test_one_size_for_the_lines_of_a_paragraph():
    from preserved_translations.rebuild import pdf as P
    mk = lambda n: P.Line([("אבגדה", 500)] * n, "Frank Ruhl Libre", 12.0, True)
    lines = [mk(8) for _ in range(5)]
    room = lines[0].natural()
    assert P.fit_factor([(l, room * 1.01) for l in lines]) == 1.0
    # one line a little long: its spaces close, the size stays
    assert P.fit_factor([(l, room) for l in lines[:4]] + [(lines[4], room * 0.99)]) == 1.0
    # all of them long: one smaller size for all
    f = P.fit_factor([(l, room * 0.9) for l in lines])
    assert 0.88 < f < 0.95


def test_running_text_of_a_stream_has_one_size():
    its = [{"role": "body", "stream": "0:0", "script": "square", "half": 0, "size_px": v, "lines": [{}] * n}
           for v, n in ((19.0, 1), (20.0, 3), (22.0, 1), (20.0, 2))]
    note = {"role": "footnote", "stream": "0:n", "script": "rashi", "half": 0, "size_px": 14.0, "lines": [{}]}
    head = {"role": "heading", "stream": "0:0", "half": 0, "size_px": 30.0, "lines": [{}]}
    sizes = RB._group_sizes(its + [note, head])
    assert {sizes[RB._group(it)] for it in its} == {20.0}
    assert sizes[RB._group(note)] == 14.0 and sizes[RB._group(head)] == 30.0


def test_head_pieces_side_by_side_are_one_line():
    def head(x0, x1, text, seg, size=17.0, weight=400, role="head"):
        return {"type": "text", "role": role, "bbox": [x0, 50, x1, 70], "size_px": size, "weight": weight, "dir": "rtl",
                "half": 0, "seg": seg, "text": text, "align": "start",
                "lines": [{"bbox": [x0, 50, x1, 70], "text": text, "height": 20, "body": size}]}
    a, b = head(400, 460, "אבגד", "s1", weight=700), head(470, 520, "הוזח", "s2")
    far, num = head(60, 120, "טיכל", "s3"), head(900, 920, "17", "s4", role="pageno")
    out = RB._merge_heads([a, b, far, num], {"s1": "Second", "s2": "First", "s3": "Far"})
    assert len(out) == 3 and far in out and num in out
    m = out[0]
    assert m["text"] == "הוזח אבגד" and m["lines"][0]["text"] == "הוזח אבגד"      # read from the right
    assert m["bbox"] == [400, 50, 520, 70] and m["weight"] == 700 and m["_tr"] == "First Second"
    assert RB._merge_heads([a, far, num], None) == [a, far, num]


# ---- the flowing edition of a translation (rebuild/flow.py)
def _flow_item(seg, text, role="body", stream="0:0", level=0, para=None, y=100, **kw):
    return dict({"type": "text", "id": seg, "seg": seg, "role": role, "stream": stream, "level": level,
                 "para": para or "p" + seg, "text": text, "bbox": [100, y, 900, y + 30], "half": 0, "size_px": 20,
                 "align": "justify", "lines": [{"text": text, "bbox": [100, y, 900, y + 30]}]}, **kw)


def _flow_work(tmp_path):
    work = tmp_path / "w"
    (work / "translations").mkdir(parents=True)
    m1 = {"size": [1000, 1500], "direction": "rtl", "items": [
        _flow_item("h", "כותרת", role="head", stream="0:h", level=-1, y=20),
        _flow_item("n", "17", role="pageno", stream="0:h", level=-1, y=20),
        _flow_item("s0", "פרק", role="heading", y=100),
        _flow_item("s1", "א", y=200), _flow_item("s2", "ב", y=300, lead_bold=1),
        _flow_item("f1", "הערה", role="footnote", stream="0:n", level=9, y=1300)]}
    m2 = {"size": [1000, 1500], "direction": "rtl", "items": [
        _flow_item("n", "18", role="pageno", stream="0:h", level=-1, y=20),
        _flow_item("s1", "ג", y=100), _flow_item("s2", "ד", y=200),
        _flow_item("c1", "פירוש", stream="0:1r", level=1, y=100)]}
    tr1 = {"h": "The Book", "s0": "Chapter One", "s1": "First paragraph of the **first** page.",
           "s2": "Opening words that run over the page turn", "f1": "A note on the first page."}
    tr2 = {"s1": "and end on the next page.", "s2": "A new paragraph.", "c1": "The commentary speaks."}
    (work / "translations" / "001.json").write_text(json.dumps(tr1), encoding="utf-8")
    (work / "translations" / "002.json").write_text(json.dumps(tr2), encoding="utf-8")
    (work / "flow.json").write_text(json.dumps({"links": [["001/ps2", "002/ps1"]]}), encoding="utf-8")
    return work, [("001", m1), ("002", m2)]


def test_flow_blocks_keep_the_books_order_and_note_the_printed_pages(tmp_path):
    from preserved_translations.rebuild import flow as FL
    work, models = _flow_work(tmp_path)
    blks, meta = FL.blocks(work, models)
    said = [(b["kind"], " ".join(w for w, _ in b["words"])) for b in blks if b["words"]]
    assert said == [
        ("heading", "Chapter One"),
        ("para", "First paragraph of the first page."),
        # the paragraph cut by the page turn is one paragraph again ...
        ("para", "Opening words that run over the page turn and end on the next page."),
        # ... and each page's notes follow its own text, under a label
        ("label", "Notes, p. 17"), ("note", "A note on the first page."),
        ("para", "A new paragraph."),
        ("label", "Notes, p. 18"), ("note", "The commentary speaks.")]
    head, first, joined = [b for b in blks if b["words"]][:3]
    assert head["section"] == "Chapter One" and first["first"] and not joined["first"]
    # the printed page is noted on the first thing set from it; page 18 starts inside the paragraph
    assert head["marks"] == {0: "17"} and not first["marks"] and joined["marks"] == {8: "18"}
    assert joined["words"][0][1] == RB.LEAD_WEIGHT and ("first", 700) in first["words"]
    assert meta["title"] == "The Book" and not meta["rtl"]
    assert [s["label"] for s in meta["sources"]] == ["17", "18"]


def test_flow_page_label():
    from preserved_translations.rebuild import flow as FL
    assert FL.page_label([_flow_item("n", "17", role="pageno")], 3) == "17"
    assert FL.page_label([_flow_item("s", "text")], 3) == "scan 3"


def test_flow_pdf_and_docx_are_set_at_a_reading_size(tmp_path):
    import pymupdf
    from preserved_translations.rebuild import flow as FL
    work, models = _flow_work(tmp_path)
    tp = work / "translations" / "002.json"
    tr = json.loads(tp.read_text(encoding="utf-8"))
    tr["s2"] = "A first office paragraph that flows on and on. " * 90      # more than one page of it
    tp.write_text(json.dumps(tr), encoding="utf-8")
    res = FL.flow_edition(work, models, None, F.FONT_SETS["seforim"], tmp_path, title="The Book",
                          progress=lambda *a: None)
    rep = res["report"]
    assert rep["pages"] >= 2 and rep["body_pt"] == FL.BODY_PT and rep["lines_set_smaller"] == 0
    assert rep["starts"] == {"17": 1, "18": 1}
    assert json.loads((tmp_path / "flow-report.json").read_text(encoding="utf-8"))["pages"] == rep["pages"]
    doc = pymupdf.open(res["pdf"])
    x0, y0, x1, y1 = rep["text_block"]
    body = set()
    for page in doc:
        for b in page.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                for sp in ln["spans"]:
                    if sp["color"] == 0x141414 and sp["text"].strip():
                        body.add(round(sp["size"], 1))
                        assert sp["bbox"][0] >= x0 - 1.5 and sp["bbox"][2] <= x1 + 1.5 and sp["bbox"][3] <= y1 + 6
    assert min(body) >= FL.NOTE_PT and FL.BODY_PT in body          # nothing is shrunk to fit
    text = " ".join(p.get_text() for p in doc)
    assert "[p. 17]" in text and "[p. 18]" in text and "Notes, p. 17" in text
    assert "**" not in text and "first office" in text            # fi, ff are letters in the text layer
    assert doc[0].search_for("run over the page turn and end")
    assert "The Book" in doc[1].get_text() and "Chapter One" in doc[1].get_text()   # running head
    with zipfile.ZipFile(res["docx"]) as z:
        xml = z.read("word/document.xml").decode("utf-8")
        styles = z.read("word/styles.xml").decode("utf-8")
        assert any(n.endswith(".odttf") for n in z.namelist())
    assert 'w:pStyle w:val="Heading2"' in xml and 'w:pStyle w:val="Title"' in xml    # the outline
    for name in ("PT Flow Body", "PT Flow Note", "PT Flow Note Label", "PT Source Page"):
        assert name in styles
    assert xml.count('w:rStyle w:val="PTSourcePage"') == 2 and "[p. 18]" in xml
    assert "<w:bidi" not in xml                                    # an English book runs left to right


def test_the_flowing_edition_ends_with_the_glossary(tmp_path):
    """The words the translation explained in brackets (glosses.py) are
    printed once more together, as the last page of the PDF and of the
    Word file; a book without such words has no such page."""
    import pymupdf
    from preserved_translations.rebuild import flow as FL
    work, models = _flow_work(tmp_path)
    quiet = lambda *a: None  # noqa: E731
    res = FL.flow_edition(work, models, None, F.FONT_SETS["seforim"], tmp_path, title="The Book", progress=quiet)
    plain_pages = res["report"]["pages"]
    assert res["report"]["glossary_words"] == 0 and "Glossary" not in pymupdf.open(res["pdf"])[-1].get_text()
    (work / "glossary.json").write_text(json.dumps({"terms": [
        {"source": "הפקר", "target": "hefker", "note": "ownerless property", "first": "002", "gloss": "002", "by": "gloss"},
        {"source": "אסמכתא", "target": "asmachta", "note": "a scriptural support", "first": "001", "gloss": "001"},
        {"source": "שבת", "target": "Shabbat", "note": "", "first": "001"},                 # a term, never glossed
        {"source": "קל וחמר", "target": "kal vachomer", "note": "an a fortiori inference", "gloss": "009"}]}),
        encoding="utf-8")
    blks = FL.glossary_blocks(work, {"sources": [{"stem": "001", "label": "17"}, {"stem": "002", "label": "18"}]})
    assert blks[0]["kind"] == "heading" and blks[0]["new_page"] and blks[0]["section"] == "Glossary"
    said = [" ".join(w for w, _ in b["words"]) for b in blks[1:]]
    assert said == ["asmachta (אסמכתא) a scriptural support. p.\u00a017", "hefker (הפקר) ownerless property. p.\u00a018",
                    "kal vachomer (קל וחמר) an a fortiori inference"]         # a page that is not in the book: no number
    assert [wt for _, wt in blks[3]["words"]][:3] == [700, 700, 400]            # the word itself is bold
    res = FL.flow_edition(work, models, None, F.FONT_SETS["seforim"], tmp_path, title="The Book", progress=quiet)
    rep = res["report"]
    assert rep["glossary_words"] == 3 and rep["pages"] == plain_pages + 1 and rep["lines_set_smaller"] == 0
    assert rep["paragraphs"] == 3 and rep["headings"] == 2          # the book's own, as without the glossary
    doc = pymupdf.open(res["pdf"])
    last = doc[-1].get_text()
    assert "Glossary" in last and last.index("asmachta") < last.index("hefker") < last.index("kal vachomer")
    assert "a scriptural support" in last and "Shabbat" not in last and "First paragraph" not in last
    assert all("asmachta" not in doc[i].get_text() for i in range(len(doc) - 1))
    import docx
    d = docx.Document(res["docx"])
    pars = [p for p in d.paragraphs if p.text.strip()]
    k = next(i for i, p in enumerate(pars) if p.text == "Glossary")
    assert pars[k].style.name == "Heading 1" and pars[k].paragraph_format.page_break_before
    assert [p.text.split(" (")[0] for p in pars[k + 1:]] == ["asmachta", "hefker", "kal vachomer"]
    assert pars[k + 1].runs[0].style.name == "PT Flow Strong" and "ownerless property" in pars[k + 2].text
    # the page-for-page facing edition has no glossary page (its pages go original, translation in pairs)
    assert not any(b.get("glossary") for b in FL.blocks(work, models, None, per_page=True)[0])


def test_needs_flow():
    assert RB.needs_flow({"translated_pages": 10, "tight_pages": 0, "median_body_pt": 7.5})
    assert RB.needs_flow({"translated_pages": 10, "tight_pages": 2, "median_body_pt": 9.5})
    assert not RB.needs_flow({"translated_pages": 10, "tight_pages": 1, "median_body_pt": 9.5})
    assert not RB.needs_flow({"translated_pages": 0, "tight_pages": 0, "median_body_pt": None})


def test_tight_translation_gets_the_flowing_edition_by_default(tmp_path):
    import pymupdf
    work = make_work(tmp_path)
    quiet = lambda *a: None  # noqa: E731
    out = RB.rebuild(work, "translation", images=False, progress=quiet)
    assert "flow" not in out and out["pdf"].name == "book.pdf"       # it fits: the page's layout is the result
    tp = work / "translations" / "001.json"
    tr = json.loads(tp.read_text(encoding="utf-8"))
    tr["s1"] = "A much longer translation of the same paragraph. " * 40
    tp.write_text(json.dumps(tr), encoding="utf-8")
    out = RB.rebuild(work, "translation", images=False, progress=quiet)
    assert out["pdf"].name == "flow.pdf" and out["docx"].name == "flow.docx"
    assert out["layout_pdf"].name == "book.pdf" and out["layout_pdf"].exists() and out["layout_docx"].exists()
    assert out["flow"]["body_pt"] == 11.0 and out["fit"]["tight_pages"] == 1
    assert "longer translation" in pymupdf.open(out["pdf"])[0].get_text()
    # asked for by name: only the one or the other
    keep = RB.rebuild(work, "translation", images=False, progress=quiet, flow=False)
    assert keep["pdf"].name == "book.pdf" and "flow" not in keep and "layout_pdf" not in keep
    only = RB.rebuild(work, "translation", docx=False, progress=quiet, flow=True)
    assert only["pdf"].name == "flow.pdf" and "docx" not in only and "fit" not in only
    # the book's own text is never flowed
    assert RB.rebuild(work, "original", docx=False, images=False, progress=quiet)["pdf"].name == "book.pdf"


# ---- the facing edition from flow pages (flow.facing_edition)
def _facing_work(tmp_path, long=90):
    """Two printed pages with their pictures: page 17 has a long paragraph
    (its translation runs over one page), page 18 is short."""
    from PIL import Image, ImageDraw
    work = tmp_path / "w"
    (work / "translations").mkdir(parents=True)
    (work / "pages").mkdir()
    models = []
    for stem, no in (("001", "17"), ("002", "18")):
        im = Image.new("RGB", (1000, 1500), "white")
        d = ImageDraw.Draw(im)
        items = [_flow_item("n", no, role="pageno", stream="0:h", level=-1, y=20)]
        if stem == "001":
            items.append(_flow_item("s0", "פרק", role="heading", y=100))
            lines = [{"text": "שורה", "bbox": [100, 200 + 40 * i, 900, 230 + 40 * i]} for i in range(24)]
            items.append(dict(_flow_item("s1", "א", y=200), lines=lines, bbox=[100, 200, 900, 1190]))
            items.append(_flow_item("s2", "ב", y=1250))
        else:
            lines = [{"text": "שורה", "bbox": [100, 100, 900, 130]}]
            items.append(_flow_item("s1", "ג", y=100))
            items.append(_flow_item("s2", "ד", y=200))
        for it in items:
            for ln in it["lines"]:
                x0, y0, x1, y1 = ln["bbox"]
                d.rectangle([x0, y0 + 8, x1, y1 - 8], fill=(40, 40, 40))       # "print"
        im.save(work / "pages" / f"{stem}.png")
        models.append((stem, {"size": [1000, 1500], "direction": "rtl", "image": f"{stem}.png", "items": items}))
    tr1 = {"s0": "Chapter One", "s1": "A long paragraph that goes on and on. " * long,
           "s2": "The page ends with words that run over"}
    tr2 = {"s1": "and end on the next page.", "s2": "A new paragraph."}
    (work / "translations" / "001.json").write_text(json.dumps(tr1), encoding="utf-8")
    (work / "translations" / "002.json").write_text(json.dumps(tr2), encoding="utf-8")
    (work / "flow.json").write_text(json.dumps({"links": [["001/ps2", "002/ps1"]]}), encoding="utf-8")
    return work, models


def _blue_rows(page):
    """Rows of a PDF page's picture that hold the margin line's colour."""
    import numpy as np
    pix = page.get_pixmap(dpi=72)
    a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].astype(int)
    blue = (a[:, :, 2] > a[:, :, 0] + 50) & (a[:, :, 2] > 130)
    return np.flatnonzero(blue.sum(1) >= 1)


def test_facing_blocks_restart_at_each_printed_page(tmp_path):
    from preserved_translations.rebuild import flow as FL
    work, models = _facing_work(tmp_path, long=3)
    blks, meta = FL.blocks(work, models, per_page=True)
    kinds = [b["kind"] for b in blks]
    assert kinds == ["heading", "para", "para", "break", "para", "para"]
    # the paragraph cut by the page turn stays in two pieces, each on its own page
    assert " ".join(w for w, _ in blks[2]["words"]).endswith("run over")
    assert " ".join(w for w, _ in blks[4]["words"]).startswith("and end")
    assert [b.get("src") for b in blks if b["kind"] != "break"] == [0, 0, 0, 1, 1]
    assert len(blks[1]["lines"]) == 24 and not any(b["marks"] for b in blks)     # no printed-page marks
    assert meta["sources"][0]["image"] == "001.png" and meta["sources"][0]["x"] == [0, 1000]
    # the flowing edition is as it was
    assert "break" not in [b["kind"] for b in FL.blocks(work, models)[0]]


def test_facing_edition_from_flow_pages(tmp_path):
    import pymupdf
    from preserved_translations.rebuild import flow as FL
    work, models = _facing_work(tmp_path)
    rep = FL.facing_edition(work, models, None, F.FONT_SETS["seforim"], tmp_path / "facing.pdf", title="The Book",
                            progress=lambda *a: None)
    doc = pymupdf.open(tmp_path / "facing.pdf")
    n17 = rep["most_pages_for_one"]
    assert rep["printed_pages"] == 2 and rep["run_over"] == 1 and n17 >= 2 and rep["openings"] == n17 + 1
    assert doc.page_count == 2 * rep["openings"] and rep["lines_set_smaller"] == 0
    # original, translation, original, translation ...: a picture, then text at a reading size
    for i, page in enumerate(doc):
        if i % 2 == 0:
            assert any(im[2] > 500 for im in page.get_images()) and not page.get_text().strip()
        else:
            assert not any(im[2] > 500 for im in page.get_images()) and page.get_text().strip()
    assert doc[1].get_text().lstrip().startswith("Chapter One")
    assert f"p. 17  (1 / {n17})" in " ".join(doc[1].get_text().split("\n")) or f"(1 / {n17})" in doc[1].get_text()
    last17 = doc[2 * n17 - 1].get_text()
    assert "run over" in last17 and "and end on the next page" not in last17      # the run stops with the printed page
    p18 = doc[2 * n17 + 1].get_text()
    assert p18.lstrip().startswith("and end on the next page.") and "p. 18" in p18 and "/" not in p18
    sizes_ = {round(sp["size"], 1) for page in doc for b in page.get_text("dict")["blocks"]
              for ln in b.get("lines", []) for sp in ln["spans"] if sp["color"] == 0x141414}
    assert min(sizes_) >= FL.BODY_PT                                              # nothing shrunk to fit
    # the margin line: on each copy of page 17 beside the lines its facing page translates, going down the page
    rows = [_blue_rows(doc[2 * j]) for j in range(n17)]
    assert all(len(r) for r in rows)
    assert all(rows[j].mean() < rows[j + 1].mean() for j in range(n17 - 1))
    covered = sum(len(r) for r in rows)
    assert covered > 0.5 * (1280 - 200) * 648 / 1500                             # most of the page's lines are marked once
    assert len(_blue_rows(doc[2 * n17])) == 0                                     # one facing page: no line
    cat = doc.pdf_catalog()
    assert doc.xref_get_key(cat, "PageLayout")[1] == "/TwoPageLeft"
    assert "R2L" in doc.xref_get_key(cat, "ViewerPreferences")[1]
    assert json.loads((tmp_path / "facing.json").read_text(encoding="utf-8"))["openings"] == rep["openings"]


def test_facing_trim_follows_the_shape_of_the_photographed_pages():
    from preserved_translations.rebuild import flow as FL
    one = lambda w, h, x=None: FL.facing_trim([{"image": "a", "x": x or [0, w]}], {"a": (w, h)})  # noqa: E731
    assert one(1000, 1500) == "6x9 in"
    assert one(1401, 1979) == "A5"                       # of the sizes shaped like it, the one nearest 6x9
    assert one(2800, 1979, [0, 1400]) == "A5"            # a photo of two pages: each half is a page
    assert one(1200, 1700) in ("A5", "14x21 cm", "12x17 cm", "17x24 cm")
    assert one(1000, 1300) == "8.5x11 in" or one(1000, 1300) in FL.FACING_TRIMS
    assert FL.facing_trim([], {}) == "6x9 in" and FL.facing_trim([{"image": "b", "x": [0, 9]}], {}) == "6x9 in"


def test_facing_edition_marks_footnote_lines_and_carries_the_original_text(tmp_path):
    """A footnote set at the foot of a translated page marks its own lines
    on the original opposite; the original pages can be searched."""
    import pymupdf
    from PIL import Image, ImageDraw
    from preserved_translations.rebuild import flow as FL
    work, models = _facing_work(tmp_path)
    stem, m = models[0]
    notes = [dict(_flow_item("f1", "הערה א", role="footnote", stream="0:n", level=9, y=1300)),
             dict(_flow_item("f2", "הערה ב", role="footnote", stream="0:n", level=9, y=1380))]
    m["items"] += notes
    im = Image.open(work / "pages" / "001.png")
    d = ImageDraw.Draw(im)
    for it in notes:
        x0, y0, x1, y1 = it["lines"][0]["bbox"]
        d.rectangle([x0, y0 + 8, x1, y1 - 8], fill=(40, 40, 40))
    im.save(work / "pages" / "001.png")
    tr = json.loads((work / "translations" / "001.json").read_text(encoding="utf-8"))
    tr["s1"] = "A long[^1] paragraph that goes on and on. " + tr["s1"] + " Its last[^2] words."
    tr["f1"], tr["f2"] = "[^1]: The first note.", "[^2]: The second note."
    (work / "translations" / "001.json").write_text(json.dumps(tr), encoding="utf-8")
    (work / "layout").mkdir()
    (work / "layout" / "001.json").write_text(json.dumps({
        "image": "001.png", "size": [1000, 1500], "direction": "rtl", "streams": [{"id": "0:0", "page": 0}],
        "segments": [{"id": "s1", "kind": "text", "stream": "0:0", "bbox": [100, 200, 900, 270], "text": "שורה ראשונה",
                      "lines": [{"bbox": [100, 200, 900, 230], "text": "שורה ראשונה"},
                                {"bbox": [100, 240, 900, 270], "text": "שורה שנייה"}]}]}), encoding="utf-8")
    rep = FL.facing_edition(work, models, None, F.FONT_SETS["seforim"], tmp_path / "facing.pdf", progress=lambda *a: None)
    assert rep["trim"] == "6x9 in" and rep["footnotes"] == 2
    doc = pymupdf.open(tmp_path / "facing.pdf")
    n17 = rep["most_pages_for_one"]
    assert n17 >= 2 and "The first note." in doc[1].get_text() and "The second note." in doc[2 * n17 - 1].get_text()
    row = lambda y: 18 + y * 612 / 1500                                         # noqa: E731  (the picture on its page)
    first, last = _blue_rows(doc[0]), _blue_rows(doc[2 * (n17 - 1)])
    in_ = lambda rows, y0, y1: sum(1 for r in rows if row(y0) - 1 <= r <= row(y1) + 1)   # noqa: E731
    assert in_(first, 1300, 1330) >= 8 and in_(first, 1380, 1410) == 0          # note 1 beside the first page only
    assert in_(last, 1380, 1410) >= 8 and in_(last, 1300, 1330) == 0            # note 2 beside the last
    # the original's own text lies over its picture, each time the page is shown
    for j in range(n17):
        page = doc[2 * j]
        found = page.search_for("ראשונה")
        assert "שנייה" in page.get_text() and found
        assert all(row(190) < r.y0 < r.y1 < row(245) and 30 < r.x0 < r.x1 < 240 for r in found)   # at the line's left end
    assert not doc[2 * n17].get_text().strip()                                    # page 18 has no layout here
