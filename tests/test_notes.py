"""Note markers carried through a translation as [^x] tokens, notes linked
to their markers across the book, and both in the outputs (made-up pages
and a fake model; no network)."""
import json
import re
import zipfile

import pytest

from preserved_translations import check as C
from preserved_translations import notes as N
from preserved_translations import translate as T

HE = "דברי תורה וחכמה שנאמרו בבית המדרש בפני החכמים והתלמידים כולם ביום ההוא"
EN = "Words of Torah and wisdom that were said in the house of study before all the sages that day"


# ---------------------------------------------------------------- tokens
def test_show_and_strip():
    t = "The joy of a wedding [^יב], is great [^3]. [^*]"
    assert N.tokens(t) == [("יב", False), ("3", False), ("*", False)]
    assert N.show(t) == "The joy of a wedding,¹² is great.³*"
    assert N.show("[^קנד]: A note. [^קנה]: Another.") == "154. A note. 155. Another."
    assert N.show(t, raised=False).startswith("The joy of a wedding,[12]")
    assert N.strip(t) == "The joy of a wedding , is great ."
    assert N.show("plain text") == "plain text" and N.value("טו") == 15 and N.value("יה") is None


def test_check_markers_says_what_is_wrong():
    src = "מילה [^יב] ועוד מילים [^יג] סוף"
    assert N.check_markers(src, "A word [^יב] and more words [^יג] end") == []
    # another spelling of the same number is the same marker
    assert N.check_markers(src, "A word [^12] and more [^ יג] end") == []
    assert "not in the translation: [^יג]" in N.check_markers(src, "A word [^יב] and more")[0]
    assert "more than once" in N.check_markers(src, "A [^יב] b [^יב] c [^יג]")[0]
    assert "does not have" in N.check_markers(src, "A [^יב] b [^יג] c [^7]")[0]
    assert "order" in N.check_markers(src, "A [^יג] b [^יב] c")[0]
    assert N.check_markers("no markers", "none here either") == []


def test_repair_puts_back_what_was_lost_and_drops_what_was_added():
    src = "[^יב]: " + "מילה " * 10 + "[^יג] " + "מילה " * 10
    good = "[^יב]: " + "word " * 12 + "[^יג] " + "word " * 12
    assert N.repair(src, good.strip()) == (good.strip(), [])
    lost = "word " * 24
    fixed, done = N.repair(src, lost.strip())
    assert N.tokens(fixed) == N.tokens(src) and fixed.startswith("[^יב]: word")
    assert len(done) == 2 and all("put it back" in d for d in done)
    # the lost marker lands between words, about half way, as in the source
    at = fixed.split().index("[^יג]") / len(fixed.split())
    assert 0.35 < at < 0.65 and "  " not in fixed
    fixed, done = N.repair(src, "[^12]: a [^יג] b [^יג] c [^9] d")
    assert fixed == "[^יב]: a [^יג] b c d" and "taken out" in done[0]
    assert N.repair("אין סימנים", "no markers") == ("no markers", [])
    # a piece of text that is only a note's number, answered with nothing
    assert N.repair("[^לח]:", "")[0] == "[^לח]:" and C.check("[^לח]:", "") != []


# ---------------------------------------------------------------- check.py
def test_check_reads_tokens_and_raises_no_false_alarm():
    src = HE + " [^יב] " + HE + " [^יג]."
    ok = EN + " [^יב] " + EN + " [^יג]."
    assert C.check(src, ok) == []
    # six markers' Hebrew letters are not "Hebrew left in the translation", their brackets not references
    many = " ".join(f"{HE} [^{l}]" for l in ("קנא", "קנב", "קנג", "קנד", "קנה", "קנו"))
    assert C.check(many, " ".join(f"{EN} [^{l}]" for l in ("קנא", "קנב", "קנג", "קנד", "קנה", "קנו"))) == []
    why = C.check(src, EN + " " + EN + " [^יג].")
    assert len(why) == 1 and "[^יב]" in why[0]
    # a note that opens with its number is not "lead words left in Hebrew"
    assert C.check("[^יב]: " + HE, "[^יב]: " + EN) == []


def test_check_bracketed_words_are_not_markers():
    # [לא], [מה], [של] read as numerals (31, 45, 330) but are an editor's words
    assert C.check(HE + " [לא] " + HE + " [מה] " + HE + " [של]", EN + " " + EN + " " + EN) == []
    # a run of numerals is a run of markers; a translation may write them (1), (2)
    assert any("note markers" in w for w in C.check(HE + " [יא] " + HE + " [יב]", EN + " " + EN))
    assert C.check(HE + " [א] " + HE + " [ב]", EN + " (1) " + EN + " (2)") == []
    assert C.check("[א] " + HE, "1. " + EN) == [] and C.check("[א] " + HE, "**a.** " + EN) == []


# ---------------------------------------------------------------- the book's notes
def _line(text, marks=()):
    toks = text.split()
    return {"text": text, "bbox": [0, 0, 1000, 30],
            "marks": [{"kind": "sup", "text": m, "word": toks.index(m if m in toks else m + "."), "bbox": [0, 0, 9, 9]}
                      for m in marks]}


def _page(main, notes, in_main=(), open_end=False):
    """main: [(text, [markers])], notes: [text] (a footnote stream), in_main: notes left in the main text."""
    segs, paras, st_main, st_note = [], [], [], []
    for text, marks in list(main) + [(t, []) for t in in_main]:
        i = len(segs) + 1
        segs.append({"id": f"s{i}", "kind": "text", "text": text, "role": "", "lines": [_line(text, marks)]})
        paras.append({"id": f"p{i}", "stream": "0:0", "segs": [f"s{i}"], "heading": False, "role": ""})
        st_main.append(f"p{i}")
    for text in notes:
        i = len(segs) + 1
        segs.append({"id": f"s{i}", "kind": "text", "text": text, "role": "footnote", "lines": [_line(text)]})
        paras.append({"id": f"p{i}", "stream": "0:n", "segs": [f"s{i}"], "heading": False, "role": "footnote"})
        st_note.append(f"p{i}")
    if open_end and st_note:
        paras[-1]["open_end"] = True
    streams = [{"id": "0:0", "level": 0, "label": "main text", "paragraphs": st_main}]
    if st_note:
        streams.append({"id": "0:n", "level": 9, "label": "footnotes", "paragraphs": st_note})
    return {"segments": segs, "paragraphs": paras, "streams": streams, "source": "Hebrew", "schema": 2}


def _book():
    p1 = _page([("ראשית דבר יב אמרו חכמים יג. ועוד אמרו", ["יב", "יג"]),
                ("המשך הדברים יד ולבסוף טי אמרו", ["יד", "טי"])],          # טי: טו misread
               ["יב. הערה ראשונה על הדבר.", "המשך ההערה הראשונה.", "יג. הערה שניה. יד. הערה שלישית והיא ארוכה"],
               open_end=True)
    p2 = _page([("עמוד שני טז של הספר", ["טז"])],
               ["ונמשכת בעמוד הבא.", "טו. הערה שהסימן שלה בעמוד הקודם.", "טז. הערה אחרונה."])
    p3 = _page([("עמוד שלישי יז ועוד", ["יז"])], [], in_main=["יז. הערה שנשארה בגוף הטקסט.", "ועוד שורה שלה."])
    return [("001", p1), ("002", p2), ("003", p3)]


def test_notes_are_linked_to_their_markers_across_pages():
    b = N.Book(_book())
    d = b.data()
    link = {(m["page"], m["label"]): (d["notes"][m["note"]]["page"], d["notes"][m["note"]]["label"])
            for m in d["marks"] if m["note"] is not None}
    assert link == {("001", "יב"): ("001", "יב"), ("001", "יג"): ("001", "יג"), ("001", "יד"): ("001", "יד"),
                    ("001", "טי"): ("002", "טו"),          # the misread marker, mended by the run; its note is over the page
                    ("002", "טז"): ("002", "טז"), ("003", "יז"): ("003", "יז")}
    assert d["counts"]["marks_linked"] == 6 and d["counts"]["guessed"] == 1
    assert d["continued"] == {"002": "001"}       # the top of page 2's notes goes on from page 1's last note
    assert d["notes_from"] == {"003": "s2"}       # notes the reader left in the main text
    mid = next(n for n in d["notes"] if n["label"] == "יד")
    assert mid["mid"] and mid["token"] == 3       # a second note inside one paragraph
    assert N.note_pages(d)[("001", "טו")] == "002"


def test_text_for_the_model_carries_the_tokens():
    pages = _book()
    b = N.Book(pages)
    lay = pages[0][1]
    assert b.para_text("001", lay, lay["paragraphs"][0]) == "ראשית דבר [^יב] אמרו חכמים [^יג]. ועוד אמרו"
    assert b.para_text("001", lay, lay["paragraphs"][1]) == "המשך הדברים [^יד] ולבסוף [^טו] אמרו"   # as its note has it
    assert b.para_text("001", lay, lay["paragraphs"][2]) == "[^יב]: הערה ראשונה על הדבר."
    assert b.para_text("001", lay, lay["paragraphs"][4]) == "[^יג]: הערה שניה. [^יד]: הערה שלישית והיא ארוכה"
    # a numeral that only looks like one ("יז." inside a reference, a list with no marker) is left alone
    lay2 = _page([("אמרו בגמרא (כתובות יז.) דבר", [])], ["א. דבר ראשון.", "ש. שאלה בלי סימן."])
    b2 = N.Book([("001", lay2)])
    assert b2.data()["notes"] == [] and "[^" not in b2.para_text("001", lay2, lay2["paragraphs"][0])


def test_marks_are_found_when_the_segment_text_differs_from_its_lines():
    lay = _page([("ראשית דבר יב אמרו", ["יב"])], ["יב. הערה."])
    lay["segments"][0]["text"] = "ראשית דבר חדש יב אמרו"       # a word typed in by hand
    b = N.Book([("001", lay)])
    assert b.para_text("001", lay, lay["paragraphs"][0]) == "ראשית דבר חדש [^יב] אמרו"


# ---------------------------------------------------------------- through the translation
class Fake:
    """Writes an English word for each Hebrew one; loses the markers listed
    in `lose` (every time when `always`, else only the first time)."""

    def __init__(self, lose=(), always=False):
        self.lose, self.always, self.calls = set(lose), always, []

    def complete(self, system, user):
        req = json.loads(user)
        self.calls.append((system, req))
        out = {}
        for p in req["paragraphs"]:
            res = []
            for t in p["text"].split():
                m = N.TOKEN.search(t)
                if m and m.group(1) in self.lose:
                    if not self.always:
                        self.lose.discard(m.group(1))
                    continue
                res.append(t if m else "word")
            out[p["id"]] = " ".join(res)
        return json.dumps({"translations": out, "terms": []})


def _work(tmp_path, pages):
    (tmp_path / "layout").mkdir(parents=True)
    for stem, lay in pages:
        (tmp_path / "layout" / f"{stem}.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "book.json").write_text(json.dumps({"title": "test"}), encoding="utf-8")
    return tmp_path


def _translate(tmp_path, monkeypatch, fake):
    work = _work(tmp_path, _book())
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: fake)
    assert T.translate(work, "openai", src="Hebrew", tgt="English") == []
    return work


def test_markers_survive_the_translation(tmp_path, monkeypatch):
    fake = Fake()
    work = _translate(tmp_path, monkeypatch, fake)
    assert "[^x]" in fake.calls[0][0]                      # the instructions say what the tokens are
    sent = " ".join(p["text"] for _, r in fake.calls for p in r["paragraphs"])
    assert "[^יב]" in sent and "[^יב]:" in sent and "[^טו]" in sent and "טי" not in sent
    paras = json.loads((work / "translations" / "001.paras.json").read_text(encoding="utf-8"))
    assert paras["p1"] == "word word [^יב] word word [^יג]. word word"
    assert paras["p3"] == "[^יב]: word word word word"
    assert json.loads((work / "notes.json").read_text(encoding="utf-8"))["counts"]["marks_linked"] == 6
    assert not (work / "audit" / "flags.json").exists()
    # on the page (overlay and page-for-page rebuild) a marker is a raised number
    from preserved_translations.rebuild import _translations
    assert _translations(work, "001")["s1"] == "word word¹² word word.¹³ word word"
    assert _translations(work, "001", raw=True)["s1"] == paras["p1"]
    from preserved_translations.render import apply_translations
    lay = json.loads((work / "layout" / "001.json").read_text(encoding="utf-8"))
    apply_translations(lay, json.loads((work / "translations" / "001.json").read_text(encoding="utf-8")))
    assert lay["segments"][0]["he"] == "word word¹² word word.¹³ word word"


def test_a_lost_marker_is_asked_for_again(tmp_path, monkeypatch, capsys):
    fake = Fake(lose={"יג"})
    work = _translate(tmp_path, monkeypatch, fake)
    again = [r for _, r in fake.calls if "note" in r]
    assert again and all("[^יג]" in r["note"] for r in again)
    paras = json.loads((work / "translations" / "001.paras.json").read_text(encoding="utf-8"))
    assert N.tokens(paras["p1"]) == [("יב", False), ("יג", False)]
    assert not (work / "audit" / "flags.json").exists()


def test_a_marker_that_never_comes_back_is_put_back_and_flagged(tmp_path, monkeypatch):
    work = _translate(tmp_path, monkeypatch, Fake(lose={"יג"}, always=True))
    paras = json.loads((work / "translations" / "001.paras.json").read_text(encoding="utf-8"))
    assert N.tokens(paras["p1"]) == [("יב", False), ("יג", False)]
    assert N.tokens(paras["p5"]) == [("יג", True), ("יד", True)] and paras["p5"].startswith("[^יג]: ")
    flags = json.loads((work / "audit" / "flags.json").read_text(encoding="utf-8"))["001"]
    assert set(flags) == {"p1", "p5"} and "put it back" in flags["p1"][0] and "[^יג]" in flags["p1"][0]


# ---------------------------------------------------------------- in the flowing edition
def _flow(tmp_path, monkeypatch):
    from preserved_translations.rebuild import fonts as F
    work = _translate(tmp_path, monkeypatch, Fake())
    models = []
    for stem, lay in _book():
        items = []
        for k, sg in enumerate(lay["segments"]):
            p = next(p for p in lay["paragraphs"] if sg["id"] in p["segs"])
            note = p["stream"].endswith(":n")
            items.append({"type": "text", "seg": sg["id"], "text": sg["text"], "role": "footnote" if note else "body",
                          "stream": p["stream"], "level": 9 if note else 0, "para": p["id"], "half": 0,
                          "bbox": [100, 100 + 60 * k, 1100, 140 + 60 * k], "size_px": 20.0 if note else 30.0,
                          "align": "justify", "lines": [{"text": sg["text"]}]})
        models.append((stem, {"size": [1200, 1600], "halves": [[0, 1200]], "direction": "rtl", "items": items}))
    return work, models, F


def test_flow_hangs_each_note_on_its_marker(tmp_path, monkeypatch):
    from preserved_translations.rebuild import flow as FL
    work, models, F = _flow(tmp_path, monkeypatch)
    blks, _ = FL.blocks(work, models)
    refs = [(r["label"], r["note"]["num"] if r["note"] else None, len((r["note"] or {}).get("more") or []))
            for b in blks for i in sorted(b.get("refs") or {}) for r in b["refs"][i]]
    # 12 has a second paragraph; 14 goes on at the top of the next page's notes; 15's note is over the page
    assert refs == [("יב", "12", 1), ("יג", "13", 0), ("יד", "14", 1), ("טו", "15", 0), ("טז", "16", 0),
                    ("יז", "17", 1)]
    assert not [b for b in blks if b["kind"] in ("note", "label")]      # every note is at its marker
    first = next(b for b in blks if b.get("refs"))
    assert [w for w, _ in first["words"]] == ["word", "word", "word", "word.", "word", "word"]
    assert [w for w, _ in FL.shown_words(first)][1] == "word¹²" and sorted(first["refs"]) == [1, 3]


def test_flow_pdf_and_docx_have_the_notes_as_footnotes(tmp_path, monkeypatch):
    import pymupdf
    from preserved_translations.rebuild import flow as FL
    work, models, F = _flow(tmp_path, monkeypatch)
    out = tmp_path / "out"
    out.mkdir()
    res = FL.flow_edition(work, models, None, F.FONT_SETS["seforim"], out, title="The Book", progress=lambda *a: None)
    rep = res["report"]
    assert rep["note_markers"] == rep["notes_at_their_markers"] == rep["footnotes"] == rep["footnotes_linked"] == 6
    doc = pymupdf.open(res["pdf"])
    page = doc[0]
    text = page.get_text()
    assert "word¹²" in text and re.search(r"\n12\. word", text) and "[^" not in text
    assert text.index("word¹²") < text.index("12. word")               # the note is under the text, on its marker's page
    links = page.get_links()
    assert len(links) == 12 and all(l["kind"] == pymupdf.LINK_GOTO and l["page"] == 0 for l in links)
    marks = [l for l in links if l["from"].y1 < 300]
    foot = [l for l in links if l["from"].y1 > 300]
    assert len(marks) == len(foot) == 6 and all(l["to"].y > 300 for l in marks) and all(l["to"].y < 300 for l in foot)
    with zipfile.ZipFile(res["docx"]) as z:
        body = z.read("word/document.xml").decode("utf-8")
        notes = z.read("word/footnotes.xml").decode("utf-8")
        assert "footnotes.xml" in z.read("word/_rels/document.xml.rels").decode("utf-8")
        assert "footnotes+xml" in z.read("[Content_Types].xml").decode("utf-8")
        assert "<w:footnotePr>" in z.read("word/settings.xml").decode("utf-8")
    ids = re.findall(r'<w:footnoteReference w:id="(\d+)"', body)
    assert ids == ["2", "3", "4", "5", "6", "7"] and "[^" not in body and "[^" not in notes
    assert re.findall(r'<w:footnote w:id="(\d+)"', notes) == ids and notes.count("<w:footnoteRef/>") == 6
    assert len(re.findall(r"<w:p>", notes.split('w:id="2"')[1].split("</w:footnote>")[0])) == 2   # note 12: two paragraphs
    import docx
    assert docx.Document(str(res["docx"])).paragraphs       # the file opens
    # the book's own numbers, when asked for
    blks, meta = FL.blocks(work, models, "The Book")
    p2 = FL.write_docx(blks, meta, F.FONT_SETS["seforim"], None, out / "own.docx", own_numbers=True)
    with zipfile.ZipFile(p2) as z:
        assert 'w:customMarkFollows="1"' in z.read("word/document.xml").decode("utf-8")


def test_flow_keeps_a_note_nobody_calls_under_its_label(tmp_path, monkeypatch):
    from preserved_translations.rebuild import flow as FL
    work, models, F = _flow(tmp_path, monkeypatch)
    tp = work / "translations" / "001.json"
    tr = json.loads(tp.read_text(encoding="utf-8"))
    tr["s1"] = tr["s1"].replace(" [^יב]", "")          # a page translated before markers were carried
    tp.write_text(json.dumps(tr, ensure_ascii=False), encoding="utf-8")
    blks, _ = FL.blocks(work, models)
    kept = [(b["kind"], " ".join(w for w, _ in b["words"])) for b in blks if b["kind"] in ("label", "note")]
    assert kept == [("label", "Footnotes, scan 1"), ("note", "12. word word word word"), ("note", "word word word")]


def test_a_long_footnote_goes_on_at_the_foot_of_the_next_page(tmp_path, monkeypatch):
    import pymupdf
    from preserved_translations.rebuild import flow as FL
    work, models, F = _flow(tmp_path, monkeypatch)
    tp = work / "translations" / "001.json"
    tr = json.loads(tp.read_text(encoding="utf-8"))
    tr["s3"] = "[^יב]: " + "a long note that runs on " * 400
    tp.write_text(json.dumps(tr, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    rep = FL.flow_edition(work, models, None, F.FONT_SETS["seforim"], out, docx=False, progress=lambda *a: None)["report"]
    doc = pymupdf.open(out / "flow.pdf")
    assert rep["pages"] >= 3 and rep["footnotes_carried_over"] >= 2
    assert all("a long note that runs on" in doc[i].get_text() for i in range(3))
    words = " ".join(p.get_text() for p in doc).split()
    assert words.count("runs") == 400                                   # nothing of it is lost
    x0, y0, x1, y1 = rep["text_block"]
    for page in doc:        # nothing runs off the page or over the page number
        for b in page.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                for sp in ln["spans"]:
                    if sp["color"] == 0x141414 and sp["text"].strip():
                        assert sp["bbox"][3] <= y1 + 8, sp


# ---------------------------------------------------------------- on the website
def test_website_pages_carry_numbered_markers_and_where_their_notes_are(tmp_path, monkeypatch):
    from PIL import Image
    from preserved_translations import website
    (tmp_path / "w").mkdir()
    work = _translate(tmp_path / "w", monkeypatch, Fake())
    (work / "pages").mkdir()
    for stem, _ in _book():
        Image.new("RGB", (600, 800), "white").save(work / "pages" / f"{stem}.png")
        lp = work / "layout" / f"{stem}.json"
        lay = json.loads(lp.read_text(encoding="utf-8"))
        lay.update(image=f"{stem}.png", size=[600, 800])
        for sg in lay["segments"]:
            sg["bbox"] = [10, 10, 500, 40]
        lp.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    dest = tmp_path / "site"
    website.export_book(work, dest, "Book", "b", "Hebrew", "English", log=lambda *_: None)

    def data(stem):
        text = (dest / "pages" / f"{stem}.js").read_text(encoding="utf-8")
        return json.loads(text[text.index("(") + 1:text.rstrip().rindex(")")])
    p1, p2 = data("001"), data("002")
    assert p1["paras"][0]["tr"] == "word word [^12] word word [^13]. word word"
    assert p1["paras"][2]["tr"].startswith("[^12]: word")
    assert p1["notes"] == {"15": "002"} and p2["notes"] == {"<15": "001"}
    from pathlib import Path
    js = (Path(website.__file__).parent / "web" / "reader.js").read_text(encoding="utf-8")
    assert "noteref" in js and "noteJump" in js
