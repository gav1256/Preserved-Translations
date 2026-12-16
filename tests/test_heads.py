"""Head twins (heads.py): a running head read two ways, one letter apart,
on many pages is asked about once and mended on every page; translated
pages keep their translation and get the head's from the same head
elsewhere. Unclear words grouped by word (jobs.word_rows, fix_group)."""
import json

import pytest
from PIL import Image

from preserved_translations import gold, heads, jobs
from preserved_translations.library import Library

from .test_words import _book_with_words, _seg

GOOD, BAD = "שער יסודות השמחה", "שעד יסודות השמחה"


def _book(tmp_path, texts, translated=(), pictures=()):
    """One page per head text (None: a page without a head); the pages
    in TRANSLATED get a translation, those in PICTURES a page picture."""
    lib = Library(tmp_path / "lib")
    root = lib.root / "heads"
    for d in ("layout", "rescan", "translations", "pages", "out"):
        (root / "work" / d).mkdir(parents=True)
    (root / "book.json").write_text(json.dumps({"title": "Heads", "language": "he"}), encoding="utf-8")
    for n, text in enumerate(texts, 1):
        key = f"p{n:03d}"
        segs = [{"id": "s2", "kind": "text", "role": "", "bbox": [100, 100, 900, 140], "text": "גוף הדף",
                 "lines": [{"bbox": [100, 100, 900, 140], "text": "גוף הדף"}]}]
        if text is not None:
            segs.insert(0, {"id": "s1", "kind": "text", "role": "head", "bbox": [100, 20, 600, 50], "text": text,
                            "lines": [{"bbox": [100, 20, 600, 50], "text": text}]})
        lay = {"image": f"{key}.png", "size": [1000, 400], "segments": segs, "streams": [{"id": "0:0"}],
               "paragraphs": [{"id": f"q{i}", "stream": "0:0", "segs": [sg["id"]], "role": sg["role"]}
                              for i, sg in enumerate(segs, 1)]}
        (root / "work" / "layout" / f"{key}.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
        if n in translated:
            tr = {sg["id"]: f"EN[{sg['text']}]" for sg in segs}
            (root / "work" / "translations" / f"{key}.json").write_text(json.dumps(tr, ensure_ascii=False),
                                                                        encoding="utf-8")
            paras = {p["id"]: tr[p["segs"][0]] for p in lay["paragraphs"]}
            (root / "work" / "translations" / f"{key}.paras.json").write_text(json.dumps(paras, ensure_ascii=False),
                                                                              encoding="utf-8")
            (root / "work" / "out" / f"{key}.jpg").write_bytes(b"picture")
        if n in pictures:
            Image.new("RGB", (1000, 400), "white").save(root / "work" / "pages" / f"{key}.png")
    return lib.get("heads")


PN = "פניני שמחה"


def _boxes(b, key, boxes, translated=False):
    """The page's running head as these boxes instead: (text, x0, x1) each, on one line."""
    lp = b.work / "layout" / f"{key}.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    lay["segments"] = [sg for sg in lay["segments"] if sg["role"] != "head"]
    lay["paragraphs"] = [p for p in lay["paragraphs"] if p["role"] != "head"]
    lay["streams"] = [{"id": "0:0", "paragraphs": [p["id"] for p in lay["paragraphs"]]},
                      {"id": "0:h", "paragraphs": []}]
    lay["elements"] = [{"type": "band", "bbox": [0, 0, 1000, 60], "holds": []}]
    for n, (text, x0, x1) in enumerate(boxes, 1):
        bb = [x0, 20, x1, 50]
        lay["segments"].append({"id": f"h{n}", "kind": "text", "role": "head", "bbox": bb, "text": text,
                                "lines": [{"bbox": bb, "text": text, "conf": 80.0}]})
        lay["paragraphs"].append({"id": f"qh{n}", "stream": "0:h", "segs": [f"h{n}"], "role": "head"})
        lay["streams"][1]["paragraphs"].append(f"qh{n}")
        lay["elements"][0]["holds"].append(f"h{n}")
    lp.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    if translated:
        tr = {sg["id"]: f"EN[{sg['text']}]" for sg in lay["segments"]}
        (b.work / "translations" / f"{key}.json").write_text(json.dumps(tr, ensure_ascii=False), encoding="utf-8")
        paras = {p["id"]: tr[p["segs"][0]] for p in lay["paragraphs"]}
        (b.work / "translations" / f"{key}.paras.json").write_text(json.dumps(paras, ensure_ascii=False),
                                                                    encoding="utf-8")
        (b.work / "out" / f"{key}.jpg").write_bytes(b"picture")


def _heads_of(b, key):
    return [sg["text"] for sg in _lay(b, key)["segments"] if sg["role"] == "head"]


def _lay(b, key):
    return json.loads((b.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))


def _head(b, key):
    return _lay(b, key)["segments"][0]["text"]


def _tr(b, key, paras=False):
    return json.loads((b.work / "translations" / f"{key}{'.paras' if paras else ''}.json").read_text(encoding="utf-8"))


def _notes(b):
    return [json.loads(x) for x in (b.work / "rescan" / "history.jsonl").read_text(encoding="utf-8").splitlines()]


def test_twins_are_heads_one_letter_apart_mixed_through_the_book(tmp_path):
    b = _book(tmp_path, [GOOD, BAD, BAD, GOOD, BAD, GOOD, BAD, GOOD, GOOD, BAD])
    (t,) = heads.twins(b)
    assert t["words"] == ["שעד", "שער"] and t["pages"] == {"שעד": 5, "שער": 5} and t["id"] == "שעד|שער"
    assert t["keys"]["שער"][:2] == ["p001", "p004"] and t["show"]["שעד"][0][:2] == ["p002", "s1"]
    rows = [r for r in jobs.table_rows(b) if r["action"] == "twin"]
    assert len(rows) == 1 and "“שעד”\u200e on 5 pages" in rows[0]["text"] and "One answer" in rows[0]["text"]
    page, image, reason = jobs.row_cells(rows[0])
    assert (page, image) == ("10 pages", "running head") and "“שער”\u200e (5)" in reason
    assert jobs.item_id(rows[0]) == "twin:שעד|שער"
    assert jobs.book_overview(b)["head_twins"] == 1
    assert jobs.place_on_row(b, rows[0], [tmp_path / "x.png"])["ok"] is False      # the row takes no photo
    # counted once per state of the layouts: the second call reads no layout
    kept = json.loads(heads.cache_path(b.work).read_text(encoding="utf-8"))
    assert kept["twins"] == heads.twins(b)


def test_two_real_heads_are_not_twins(tmp_path):
    # one chapter after the other: the head changes once, not back and forth
    assert heads.twins(_book(tmp_path / "a", ["פרק שביעי"] * 6 + ["פרק שביתי"] * 6)) == []
    # words of two letters are numbers as often as words
    assert heads.twins(_book(tmp_path / "b", ["פרק יא", "פרק יב"] * 6)) == []
    # a misreading on a page or two is the second reader's matter, not a question
    assert heads.twins(_book(tmp_path / "c", [GOOD] * 9 + [BAD] + [GOOD] * 4 + [BAD])) == []
    # one letter apart but never beside the same word: different heads
    assert heads.twins(_book(tmp_path / "d", ["שער השמחה", "ספר שעד כאן"] * 6)) == []
    # a book not in Hebrew letters is not looked at
    en = _book(tmp_path / "e", [GOOD, BAD] * 6)
    en.save_info(language="en")
    assert heads.twins(Library(tmp_path / "e" / "lib").get("heads")) == []


def test_one_answer_mends_every_page(tmp_path):
    b = _book(tmp_path, [GOOD, BAD, BAD, GOOD, BAD, GOOD, BAD, GOOD, None, BAD + " פניני"])
    (t,) = heads.twins(b)
    with pytest.raises(ValueError):
        heads.answer(b, t, "שלום")
    r = heads.answer(b, t, "שער")
    assert (r["mended"], r["translated"], r["kept"]) == (5, 0, 0)
    assert r["pages"] == ["p002", "p003", "p005", "p007", "p010"]
    assert [_head(b, f"p{n:03d}") for n in (2, 3, 5, 7)] == [GOOD] * 4 and _head(b, "p010") == GOOD + " פניני"
    notes = _notes(b)
    assert len(notes) == 5 and {(n["how"], n["rule"], n["old"]) for n in notes[:4]} == {
        ("typed, as on p001", "head-twin", BAD)}
    # the copy of one answer is no entry of the readers' record, and nothing to check by sample
    assert gold.entries(b.work) == [] and gold.settled(b) == []
    b = Library(b.root.parent).get("heads")
    assert b.info["head_twins"] == {"שעד|שער": "שער"} and heads.twins(b) == []
    assert "5 pages" in heads.said(r, "שער")
    # read again, the page gets its head back (the fix is in the history)
    lay = _lay(b, "p002")
    lay["segments"][0].update(text=BAD)
    lay["segments"][0].pop("fixed_by")
    (b.work / "layout" / "p002.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    Image.new("RGB", (10, 10)).save(b.work / "pages" / "p002.png")          # restore wants the page's photo known
    assert heads.apply_answers(b)["pages"] == ["p002"] and _head(b, "p002") == GOOD
    assert heads.apply_answers(b)["pages"] == []


def test_both_are_printed_changes_nothing_and_is_not_asked_again(tmp_path):
    b = _book(tmp_path, [GOOD, BAD] * 5)
    (t,) = heads.twins(b)
    r = heads.answer(b, t, "")
    assert r["pages"] == [] and _head(b, "p002") == BAD and "Not asked again" in heads.said(r, "")
    b = Library(b.root.parent).get("heads")
    assert heads.twins(b) == [] and heads.apply_answers(b)["pages"] == []
    assert not (b.work / "rescan" / "history.jsonl").exists()


def test_a_family_of_readings_is_one_question(tmp_path):
    b = _book(tmp_path, ["פניני שמחה", "פניני שטחה", "פניני שמחה", "פניני שמהה", "פניני שטחה", "פניני שמחה",
                         "פניני שמהה", "פניני שמחה", "פניני שטחה", "פניני שמהה", "פניני שמחה", "פניני שכוחה"])
    (t,) = heads.twins(b)
    assert t["words"] == ["שמחה", "שטחה", "שמהה"] and t["suggest"] in t["words"]
    r = heads.answer(b, t, "שמחה")
    assert r["mended"] == 6 and [_head(b, f"p{n:03d}") for n in range(1, 12)] == ["פניני שמחה"] * 11
    # not one letter apart: not in the question; once no question is left, mended as a known head misread (round 13)
    assert _head(b, "p012") == "פניני שמחה" and r["rest"]["known"] == 1


def test_translated_pages_keep_their_translation(tmp_path):
    #            1     2    3    4     5    6     7    8     9    10
    b = _book(tmp_path, [GOOD, BAD, BAD, GOOD, BAD, GOOD, BAD, GOOD, BAD, BAD + " פניני"],
              translated=(1, 2, 4, 10))
    (t,) = heads.twins(b)
    r = heads.answer(b, t, "שער")
    assert (r["mended"], r["translated"], r["kept"]) == (4, 1, 1)
    # page 2: the head's translation comes from the same head translated on pages 1 and 4; the body's stays
    assert _tr(b, "p002") == {"s1": f"EN[{GOOD}]", "s2": "EN[גוף הדף]"}
    assert _tr(b, "p002", paras=True) == {"q1": f"EN[{GOOD}]", "q2": "EN[גוף הדף]"}
    assert not (b.work / "out" / "p002.jpg").exists()                  # its picture is made again
    assert _head(b, "p002") == GOOD and _lay(b, "p002")["segments"][0]["fixed_by"] == "typed, as on p001"
    # page 10: no page has this very head translated: the translation and the picture stay as they were
    assert _head(b, "p010") == GOOD + " פניני"
    assert _tr(b, "p010")["s1"] == f"EN[{BAD} פניני]" and (b.work / "out" / "p010.jpg").read_bytes() == b"picture"
    said = heads.said(r, "שער")
    assert "1 translated page got" in said and "1 translated page keep" in said
    # a head the person typed themselves is left as typed
    b2 = _book(tmp_path / "two", [GOOD, BAD] * 5)
    jobs.set_spot_text(b2, "p002", "s1", "שעד כאן", "typed")
    b2 = Library(b2.root.parent).get("heads")
    (t2,) = heads.twins(b2)
    assert heads.answer(b2, t2, "שער")["mended"] == 4 and _head(b2, "p002") == "שעד כאן"


def test_quote_marks_round_a_twin_stay(tmp_path):
    assert heads._swap('שעד "דבר בעתו"', {"שעד": "שער"}) == 'שער "דבר בעתו"'
    assert heads._swap('"שעד" (שעד)', {"שעד": "שער"}) == '"שער" (שער)'
    assert heads._swap("שער יסודות", {"שעד": "שער"}) is None


def test_picture_is_cut_from_a_page_that_has_its_photo(tmp_path):
    b = _book(tmp_path, [GOOD, BAD] * 5, pictures=(8, 9))
    (t,) = heads.twins(b)
    im = heads.picture(b, t, "שעד")                  # p002 is first in "show" but has no photo: p008 has
    assert im is not None and im.height == 30 + 2 * 18 and im.width == 500 + 2 * 18
    assert heads.picture(b, t, "שער") is not None    # p009
    b2 = _book(tmp_path / "two", [GOOD, BAD] * 5)
    assert heads.picture(b2, heads.twins(b2)[0], "שער") is None


def test_second_look_applies_the_answers_to_pages_read_since(tmp_path, monkeypatch):
    from preserved_translations import spots
    b = _book(tmp_path, [GOOD, BAD] * 5)
    heads.answer(b, heads.twins(b)[0], "שער")
    b = Library(b.root.parent).get("heads")
    lay = _lay(b, "p001")
    lay["segments"][0]["text"] = BAD
    (b.work / "layout" / "p011.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    for name in ("resolve_spots", "resolve_words"):
        monkeypatch.setattr(spots, name, lambda *a, **k: {})
    r = spots.resolve(b, chain=[])
    assert r["twins"]["pages"] == ["p011"] and _head(b, "p011") == GOOD


# --- the window ----------------------------------------------------------------------
def _window(tmp_path, monkeypatch, lib):
    pytest.importorskip("PySide6")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:  # no GL libraries on this machine
        pytest.skip(str(e))
    from preserved_translations.desktop import app as A, settings as S
    qapp = QApplication.instance() or QApplication([])
    conf = tmp_path / "conf"
    conf.mkdir()
    (conf / "settings.json").write_text(json.dumps({"library": str(lib.root), "backend": "openai"}), encoding="utf-8")
    monkeypatch.setattr(S, "config_dir", lambda: conf)
    monkeypatch.setattr(S.Settings, "api_key", staticmethod(lambda name: ""))
    w = A.Main()
    w.list.setCurrentRow(0)
    return w, qapp


def test_window_asks_once_and_mends(tmp_path, monkeypatch):
    b = _book(tmp_path, [GOOD, BAD] * 5, pictures=(1, 2))
    lib = Library(b.root.parent)
    monkeypatch.setattr(jobs, "rescan_report", lambda book: {"rescan": [], "unclear_words": []})
    w, qapp = _window(tmp_path, monkeypatch, lib)
    try:
        assert "Running head read two ways (1)" in w.rescan_lbl.text()
        row = next(i for i, r in enumerate(w._rows) if r["action"] == "twin")
        w.rescan_table.selectRow(row)
        assert not w.b_twin.isHidden() and w.b_skip.isHidden() and w.b_replace.isHidden() and w.b_type.isHidden()
        assert not w.crop.isHidden()                                # a head cut from the page
        from preserved_translations.desktop.ask_dialogs import HeadTwinDialog
        dlg = HeadTwinDialog(w.book(), w._rows[row]["twin"], w)
        assert dlg.pictures == 2 and set(dlg.buttons) == {"שעד", "שער"} and dlg.b_both.text() == "Both are printed"
        dlg.buttons["שער"].click()
        assert dlg.printed == "שער"
        w.twin_ask(ask=lambda t: None)                              # closed without an answer: nothing happens
        assert _head(b, "p002") == BAD
        w.twin_ask(ask=lambda t: "שער")
        assert [_head(b, f"p{n:03d}") for n in (2, 4, 6, 8, 10)] == [GOOD] * 5
        assert "5 pages" in w.log.toPlainText()
        assert not [r for r in w._rows if r["action"] == "twin"]
    finally:
        w.close()
        qapp.processEvents()


# --- unclear words grouped by word -----------------------------------------------------
BAD_WORDS = ((1, 0, "Tbe", 5), (2, 0, "(Tbe,", 9), (3, 2, "enlered", 10), (4, 0, "Tbe", 14), (6, 3, "frorn", 12))


def test_words_read_the_same_are_one_row(tmp_path, package):
    b = _book_with_words(tmp_path, package, bad=BAD_WORDS)
    jobs.check_pages(b, quiet=True)
    assert jobs.word_count(b) == 5
    rows = jobs.word_rows(b)
    assert [(r["ocr"], len(r.get("group") or [])) for r in rows] == [("Tbe", 3), ("enlered", 0), ("frorn", 0)]
    g = rows[0]
    assert g["core"] == "Tbe" and g["group"][1]["ocr"] == "(Tbe,"        # a bracket or comma does not part them
    assert jobs.word_edges("(Tbe,") == ("(", "Tbe", ",") and jobs.word_edges("--") == ("", "--", "")
    assert [e["seg"] for e in g["group"]] == ["s1", "s2", "s4"] and g["seg"] == "s1"       # the least sure first
    page, image, reason = jobs.row_cells(g)
    assert page == "3 places" and "in 3 places" in reason and "“Tbe”" in reason and "one answer" in reason
    assert jobs.table_rows(b)[-3:] == rows
    # the rows shown are the least sure; a group counts by its least sure place
    assert [r["ocr"] for r in jobs.word_rows(b, limit=2)] == ["Tbe", "enlered"]
    # one answer for the places the person ticked: each is their own answer
    assert jobs.fix_group(b, g["group"][:2], "The", "typed") == 2
    assert _seg(b, "s1")["text"].startswith("The ") and _seg(b, "s2")["text"].startswith("(The, ")
    assert _seg(b, "s4")["text"].startswith("Tbe ")
    assert sorted((e["truth"], e["ocr"]) for e in gold.entries(b.work)) == [("(The,", "(Tbe,"), ("The", "Tbe")]
    assert sorted((r["ocr"], len(r.get("group") or [])) for r in jobs.word_rows(b)) == [
        ("Tbe", 0), ("enlered", 0), ("frorn", 0)]
    assert jobs.fix_group(b, [], "x") == 0 and jobs.fix_group(b, g["group"][2:], " ") == 0


def test_group_right_as_read_keeps_the_translation(tmp_path, package):
    b = _book_with_words(tmp_path, package, bad=BAD_WORDS)
    jobs.check_pages(b, quiet=True)
    g = jobs.word_rows(b)[0]
    assert jobs.fix_group(b, g["group"], "", "right as read") == 3
    assert _seg(b, "s2")["text"].startswith("(Tbe, ")
    assert (b.work / "translations" / "p001.json").exists()
    assert [r["ocr"] for r in jobs.word_rows(b)] == ["enlered", "frorn"]


def test_window_answers_a_group_together(tmp_path, package, monkeypatch):
    b = _book_with_words(tmp_path, package, bad=BAD_WORDS)
    jobs.check_pages(b, quiet=True)
    lib = Library(b.root.parent)
    w, qapp = _window(tmp_path, monkeypatch, lib)
    try:
        assert "is one row (1 such)" in w.rescan_lbl.text() and "Unclear words (5)" in w.rescan_lbl.text()
        row = next(i for i, r in enumerate(w._rows) if r.get("group"))
        w.rescan_table.selectRow(row)
        assert not w.b_group.isHidden() and w.b_group.text() == "Look at the 3 places…"
        assert w.b_word_ok.isHidden() and w.b_type.isHidden() and not w.crop.isHidden()
        from preserved_translations.desktop.ask_dialogs import WordGroupDialog
        dlg = WordGroupDialog(w.book(), w._rows[row], w)
        assert len(dlg.ticks) == 3 and not dlg.b_fix.isEnabled()          # nothing typed yet: only "is right"
        assert dlg.b_right.text() == "“Tbe” is right in the 3 ticked"
        dlg.text.setText("The")
        dlg.ticks[2].setChecked(False)
        assert dlg.b_fix.isEnabled() and dlg.b_fix.text() == "Put “The” in the 2 ticked"
        dlg.b_fix.click()
        text, how, entries = dlg.answer
        assert (text, how, [e["seg"] for e in entries]) == ("The", "typed", ["s1", "s2"])
        w.group_ask(ask=lambda r: None)
        assert _seg(b, "s1")["text"].startswith("Tbe ")
        w.group_ask(ask=lambda r: dlg.answer)
        assert _seg(b, "s1")["text"].startswith("The ") and _seg(b, "s2")["text"].startswith("(The, ")
        assert _seg(b, "s4")["text"].startswith("Tbe ") and "in 2 places" in w.log.toPlainText()
        assert not [r for r in w._rows if r.get("group")]                 # the one left is a single word again
        # a single word's row works as before
        row = next(i for i, r in enumerate(w._rows) if r["action"] == "word")
        w.rescan_table.selectRow(row)
        assert w.b_group.isHidden() and not w.b_word_ok.isHidden()
    finally:
        w.close()
        qapp.processEvents()


def test_offered_quote_marks_are_grouped_too(tmp_path, package):
    """Words this book writes with a quote mark, standing without one in
    several places (spots.quote_marks offers them): one row, one answer."""
    from sefer_ocr import layout as L
    from preserved_translations import spots
    b = _book_with_words(tmp_path, package, bad=((1, 0, "pg", 93), (2, 0, "(pg,", 93), (4, 0, "pg", 93)))
    jobs.check_pages(b, quiet=True)
    assert jobs.unclear_words(b) == []
    rows = []
    for sid, ocr in (("s1", "pg"), ("s2", "(pg,"), ("s4", "pg")):
        ln = _seg(b, sid)["lines"][0]
        pre, _, post = jobs.word_edges(ocr)
        rows.append({"action": "word", "where": {"key": "p001", "image": "p001.png"}, "seg": sid, "line": 0, "word": 0,
                     "ocr": ocr, "bbox": L.word_box(ln, L.line_words(ln)[0]), "line_bbox": ln["bbox"],
                     "offer": f"{pre}pg'{post}"})
    spots.offers_path(b.work).parent.mkdir(parents=True, exist_ok=True)
    spots.offers_path(b.work).write_text(json.dumps({"p001": {"stamp": jobs._page_stamp(b, "p001"), "rows": rows}}),
                                         encoding="utf-8")
    (g,) = jobs.word_rows(b)
    assert len(g["group"]) == 3 and (g["core"], g["core_offer"]) == ("pg", "pg'")
    assert "this book writes “pg'”" in jobs.row_cells(g)[2]
    assert jobs.fix_group(b, g["group"], "pg'", "typed") == 3
    assert [_seg(b, s)["text"].split()[0] for s in ("s1", "s2", "s4")] == ["pg'", "(pg',", "pg'"]
    assert jobs.word_rows(b) == [] and spots.quote_offers(b) == []


# --- round 11: readings like a head word ------------------------------------------------
def _word_list(monkeypatch, words):
    from sefer_ocr import lexicon
    monkeypatch.setattr(lexicon, "load", lambda *a, **k: dict(words))


LIKE_BOOK = [PN] * 6 + ["פניני שכוחה", PN, PN, "פניני שממחה", PN, "פניני שכוחה", PN, PN, "פניני שמחים", PN, PN,
                        "פניני שמחות", "פניני שמחות", "פניני שמחות"]


def test_readings_like_a_head_word_are_one_question(tmp_path, monkeypatch):
    _word_list(monkeypatch, {"שמחה": 884, "שמחים": 93, "שכוחה": 7})
    b = _book(tmp_path, LIKE_BOOK)
    (t,) = heads.twins(b)
    # שמחים: a word the list knows well; שמחות: three pages in a row at the end, the next chapter's head
    assert t["words"] == ["שמחה"] and t["like"] == ["שכוחה", "שממחה"] and t["id"] == "שמחה"
    assert t["pages"] == {"שמחה": 13, "שכוחה": 2, "שממחה": 1} and t["keys"]["שכוחה"] == ["p007", "p012"]
    assert t["show"]["שממחה"][0][:2] == ["p010", "s1"]
    (row,) = [r for r in jobs.table_rows(b) if r["action"] == "twin"]
    assert "2 more readings like it on 3 pages (שכוחה, שממחה)" in row["text"] and "printed there too" in row["text"]
    page, image, reason = jobs.row_cells(row)
    assert page == "3 pages" and "Is “שמחה”\u200e printed here too: “שכוחה”\u200e (2), “שממחה”\u200e (1)?" in reason
    # one answer: the ticked reading is mended on every page, the other is a head of its own from now on
    r = heads.answer(b, t, "שמחה", like=["שכוחה"], apart=["שממחה"])
    assert r["mended"] == 2 and r["pages"] == ["p007", "p012"] and _head(b, "p007") == PN
    assert _head(b, "p010") == "פניני שממחה"
    assert b.info["head_likes"] == {"שכוחה": "שמחה"} and b.info["head_apart"] == ["שממחה"]
    assert "head_twins" not in b.info                            # no twin was answered
    assert heads.twins(b) == []                                  # שממחה is not offered again
    assert _notes(b)[0]["rule"] == "head-twin" and _notes(b)[0]["how"].startswith("typed, as on")
    # a page read later with the reading the person called a misreading is mended by the earlier answer
    lp = b.work / "layout" / "p003.json"
    lp.write_text(lp.read_text(encoding="utf-8").replace(PN, "פניני שכוחה"), encoding="utf-8")
    assert heads.has_answers(b) and heads.apply_answers(b)["pages"] == ["p003"] and _head(b, "p003") == PN


def test_like_needs_the_place_the_letters_and_few_pages(tmp_path, monkeypatch):
    _word_list(monkeypatch, {"שמחה": 884})
    assert heads._apart("שמחה", "שכוחה") == 2 and heads._apart("שמחה", "שמחה") == 0
    assert heads._apart("שמחה", "עומוחה") == 3 and heads._apart("שער", "שוער", 1) == 1
    # another place (the word before is not פניני), three letters off, a short word two letters off: not like
    texts = [PN] * 6 + ["שער שכוחה", PN, PN, "פניני עומוחה", PN, PN, "פניני שער", PN, PN, "פניני שוו", PN, PN]
    assert heads.twins(_book(tmp_path / "a", texts)) == []
    # on a third of the word's pages it is no rare misreading (and no twin: two letters apart)
    texts = [PN, "פניני שכוחה", PN, PN] * 4
    assert heads.twins(_book(tmp_path / "b", texts)) == []


def test_twins_take_readings_like_them_with_the_same_answer(tmp_path, monkeypatch):
    _word_list(monkeypatch, {"שער": 1358, "שעד": 243})
    texts = [GOOD, BAD] * 5 + ["שוער יסודות השמחה", GOOD, BAD, "ששער יסודות השמחה", GOOD, BAD]
    b = _book(tmp_path, texts)
    (t,) = heads.twins(b)
    assert t["words"] == ["שעד", "שער"] and t["like"] == ["שוער", "ששער"] and t["id"] == "שעד|שער"
    assert "(and 2 readings like them)" in jobs.row_cells(heads.rows(b)[0])[2]
    r = heads.answer(b, t, "שער", like=["שוער", "ששער"])
    assert len(r["pages"]) == 9 and {_head(b, f"p{n:03d}") for n in range(1, 17)} == {GOOD}
    assert b.info["head_twins"] == {"שעד|שער": "שער"} and b.info["head_likes"] == {"שוער": "שער", "ששער": "שער"}
    assert heads.gone_words(b) == {"שעד": "שער", "שוער": "שער", "ששער": "שער"} and heads.twins(b) == []


def test_both_printed_leaves_the_readings_like_each(tmp_path, monkeypatch):
    _word_list(monkeypatch, {"שער": 1358, "שעד": 243})
    texts = [GOOD, BAD] * 5 + ["שוער יסודות השמחה", GOOD, BAD, GOOD, BAD]
    b = _book(tmp_path, texts)
    (t,) = heads.twins(b)
    heads.answer(b, t, "")                                       # both are printed: no twins any more
    (t,) = heads.twins(b)                                        # but the reading like one of them is still asked
    assert len(t["words"]) == 1 and t["like"] == ["שוער"]
    heads.answer(b, t, "", apart=["שוער"])
    assert heads.twins(b) == [] and _head(b, "p011") == "שוער יסודות השמחה"


def test_both_printed_is_not_asked_again_as_a_reading_like_it(tmp_path, monkeypatch):
    _word_list(monkeypatch, {})
    texts = ([GOOD] * 4 + [BAD]) * 4 + [GOOD] * 4                # the rarer twin: few pages beside the other's
    b = _book(tmp_path, texts)
    (t,) = heads.twins(b)
    assert t["words"] == ["שער", "שעד"] and t["like"] == []
    heads.answer(b, t, "")
    assert heads.twins(b) == []


# --- round 11: a head in pieces ------------------------------------------------------------
def _pieces_book(tmp_path, translated=()):
    b = _book(tmp_path, [PN] * 14, translated=translated)
    for n in range(1, 15):                                       # the whole head stands at 300..500 of 1000
        _boxes(b, f"p{n:03d}", [(PN, 300, 500)], translated=n in translated)
    return b


def test_head_in_pieces_is_found_and_joined(tmp_path):
    b = _pieces_book(tmp_path, translated=(2, 4, 6))
    _boxes(b, "p003", [("פניני", 420, 500), ("שמחה", 300, 400)])                     # split, letter for letter
    _boxes(b, "p004", [("פניני", 420, 500), ("שמחה", 300, 400)], translated=True)
    _boxes(b, "p005", [("פניני", 420, 500), ("ו שמחה", 300, 400)])                   # split, a letter too many
    _boxes(b, "p007", [("שמחה", 300, 390)])                                          # a part, where the head stands
    _boxes(b, "p008", [("שמחה", 700, 790)])                                          # a part, but somewhere else
    _boxes(b, "p009", [("ש כוחה מחד", 300, 400), ("פניני", 420, 500)])               # the rest stands beside it, misread
    _boxes(b, "p010", [("שער יסודות", 600, 800), (PN, 300, 500)])                    # another head beside the whole one
    (w,) = heads.twins(b)
    assert w["kind"] == "whole" and w["head"] == PN and w["id"] == "whole:" + PN and w["pages"] == 4
    assert [(f["read"], f["how"], [pl[0] for pl in f["places"]]) for f in w["forms"]] == [
        ("פניני | שמחה", "split", ["p003", "p004"]), ("פניני | ו שמחה", "split", ["p005"]), ("שמחה", "part", ["p007"])]
    assert w["forms"][0]["places"][0][1:] == [["h1", "h2"], [300, 20, 500, 50]]
    (row,) = [r for r in jobs.table_rows(b) if r["action"] == "twin"]
    assert "in pieces or cut short on 4 pages" in row["text"] and jobs.item_id(row) == "twin:whole:" + PN
    assert jobs.row_cells(row)[0] == "4 pages" and "printed whole there" in jobs.row_cells(row)[2]
    assert jobs.book_overview(b)["head_twins"] == 1
    # the person: the split ones and the part are the whole head; "ו שמחה" is left (and not asked again)
    ids = [f["id"] for f in w["forms"]]
    r = heads.answer_whole(b, w, [ids[0], ids[2]], [ids[1]])
    assert (r["mended"], r["translated"], r["kept"], r["pages"]) == (2, 1, 0, ["p003", "p004", "p007"])
    assert _heads_of(b, "p003") == [PN] and _heads_of(b, "p007") == [PN] and len(_heads_of(b, "p005")) == 2
    lay = _lay(b, "p003")
    (sg,) = [x for x in lay["segments"] if x["role"] == "head"]
    assert sg["id"] == "h1" and sg["bbox"] == [300, 20, 500, 50] and sg["joined"] == ["h2"]
    assert sg["ocr_text"] == "פניני שמחה" and sg["lines"] == [{"conf": 80.0, "bbox": [300, 20, 500, 50], "text": PN,
                                                              "height": 30}]
    assert "qh2" not in [p["id"] for p in lay["paragraphs"]] and lay["streams"][1]["paragraphs"] == ["qh1"]
    assert lay["elements"][0]["holds"] == ["h1"]
    # the translated page keeps its translation; the head's comes from the same head elsewhere, the piece's is gone
    tr = _tr(b, "p004")
    assert tr["h1"] == f"EN[{PN}]" and "h2" not in tr and tr["s2"] == "EN[גוף הדף]"
    assert _tr(b, "p004", paras=True)["qh1"] == f"EN[{PN}]" and "qh2" not in _tr(b, "p004", paras=True)
    assert not (b.work / "out" / "p004.jpg").exists()             # a box is gone: the picture is made again
    note = next(x for x in _notes(b) if x["key"] == "p003")
    assert note["rule"] == "head-whole" and note["joined"] == ["h2"] and note["new"] == PN
    assert b.info["head_whole"] == {ids[0]: True, ids[2]: True, ids[1]: False}
    assert heads.twins(b) == []
    assert jobs.restore_fixes(b) == 0 and _heads_of(b, "p003") == [PN]
    # a page read later in the same pieces is joined by the earlier answer; the form left alone stays
    _boxes(b, "p012", [("פניני", 420, 500), ("שמחה", 300, 400)])
    _boxes(b, "p013", [("פניני", 420, 500), ("ו שמחה", 300, 400)])
    assert heads.apply_answers(b)["pages"] == ["p012"] and _heads_of(b, "p012") == [PN]
    assert len(_heads_of(b, "p013")) == 2 and heads.twins(b) == []


def test_pieces_without_a_donor_keep_their_translations(tmp_path):
    b = _pieces_book(tmp_path)
    _boxes(b, "p003", [("פניני", 420, 500), ("שמחה", 300, 400)], translated=True)
    (w,) = heads.twins(b)
    r = heads.answer_whole(b, w)
    assert (r["kept"], r["translated"]) == (1, 0) and _tr(b, "p003")["h1"] == "EN[פניני] EN[שמחה]"
    assert "keep the head's translation" in heads.said(r, w["head"])


def test_pieces_wait_for_the_twins_and_leave_what_the_person_typed(tmp_path, monkeypatch):
    _word_list(monkeypatch, {"שער": 1358, "שעד": 243})
    b = _book(tmp_path, [GOOD, BAD] * 6)
    for n in range(1, 13):
        _boxes(b, f"p{n:03d}", [(GOOD if n % 2 else BAD, 300, 600)])
    _boxes(b, "p005", [("שעד יסודות", 450, 600), ("השמחה", 300, 430)])
    kinds = [t.get("kind", "twin") for t in heads.twins(b)]
    assert kinds == ["twin"]                 # no whole head yet: which of שעד and שער is printed is still open
    heads.answer(b, heads.twins(b)[0], "שער")
    (w,) = heads.twins(b)
    assert w["kind"] == "whole" and w["head"] == GOOD and w["forms"][0]["read"] == "שער יסודות | השמחה"
    jobs.set_spot_text(b, "p005", "h2", "השמחה", "typed")       # the person typed a piece themselves
    assert heads.twins(b) == []


def test_a_fix_noted_for_a_piece_is_not_put_back_into_the_joined_box(tmp_path):
    b = _pieces_book(tmp_path)
    Image.new("RGB", (1000, 400), "white").save(b.work / "pages" / "p003.png")
    _boxes(b, "p003", [("פניני", 420, 500), ("שכוחה", 300, 410)])
    heads.mend(b, "p003", "h2", "שמחה", "typed, as on p001")     # a twin's answer mended the piece first
    (w,) = heads.twins(b)
    assert w["forms"][0]["read"] == "פניני | שמחה"
    heads.answer_whole(b, w)
    assert _heads_of(b, "p003") == [PN]
    assert jobs.restore_fixes(b) == 0 and _heads_of(b, "p003") == [PN]      # not "שמחה" over the whole head
    # read again, the page has its pieces back: the answers join them again (the piece's fix is not put back alone)
    _boxes(b, "p003", [("פניני", 420, 500), ("שמחה", 300, 410)])
    assert jobs.restore_fixes(b) == 0
    assert heads.apply_answers(b)["pages"] == ["p003"] and _heads_of(b, "p003") == [PN]


def test_removed_box_leaves_the_rescan_list(tmp_path):
    b = _pieces_book(tmp_path)
    _boxes(b, "p003", [("פניני", 420, 500), ("שמחה", 300, 400)])
    rep = {"rescan": [{"action": "unclear", "where": {"key": "p003"}, "seg": "h2", "text": "x"},
                      {"action": "unclear", "where": {"key": "p003"}, "seg": "s2", "text": "y"}],
           "unclear_words": [{"where": {"key": "p003"}, "seg": "h2", "line": 0, "word": 0, "text": "שמחה"}]}
    (b.work / "rescan.json").write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    heads.answer_whole(b, heads.twins(b)[0])
    rep = json.loads((b.work / "rescan.json").read_text(encoding="utf-8"))
    assert [e["seg"] for e in rep["rescan"]] == ["s2"] and rep["unclear_words"] == []


def test_window_asks_about_likes_and_pieces(tmp_path, monkeypatch):
    _word_list(monkeypatch, {"שמחה": 884, "שמחים": 93, "שכוחה": 7})
    b = _book(tmp_path, LIKE_BOOK[:17], pictures=(1, 7, 10, 3))
    for n in range(1, 18):
        _boxes(b, f"p{n:03d}", [(LIKE_BOOK[n - 1], 300, 500)])
    _boxes(b, "p003", [("פניני", 420, 500), ("שמחה", 300, 400)])
    lib = Library(b.root.parent)
    monkeypatch.setattr(jobs, "rescan_report", lambda book: {"rescan": [], "unclear_words": []})
    w, qapp = _window(tmp_path, monkeypatch, lib)
    try:
        assert "Running heads to look at (2)" in w.rescan_lbl.text()
        rows = [i for i, r in enumerate(w._rows) if r["action"] == "twin"]
        w.rescan_table.selectRow(rows[0])
        assert w.b_twin.text() == "Is it the same word?…" and not w.crop.isHidden()
        from preserved_translations.desktop.ask_dialogs import HeadTwinDialog, HeadWholeDialog
        dlg = HeadTwinDialog(w.book(), w._rows[rows[0]]["twin"], w)
        assert list(dlg.ticks) == ["שכוחה", "שממחה"] and dlg.pictures == 3
        assert dlg.buttons["שמחה"].text() == "“שמחה” is printed in the 2 ticked"
        assert dlg.b_both.text() == "They are other heads"
        dlg.ticks["שממחה"].setChecked(False)
        assert dlg.buttons["שמחה"].text() == "“שמחה” is printed in the ticked one"
        dlg.buttons["שמחה"].click()
        assert (dlg.printed, dlg.like, dlg.apart) == ("שמחה", ["שכוחה"], ["שממחה"])
        dlg = HeadTwinDialog(w.book(), w._rows[rows[0]]["twin"], w)
        dlg.b_both.click()
        assert (dlg.printed, dlg.like, dlg.apart) == ("", [], ["שכוחה", "שממחה"])
        w.twin_ask(ask=lambda t: ("שמחה", ["שכוחה"], ["שממחה"]))
        assert _heads_of(b, "p007") == [PN] and _heads_of(b, "p010") == ["פניני שממחה"]
        (row,) = [i for i, r in enumerate(w._rows) if r["action"] == "twin"]
        w.rescan_table.selectRow(row)
        assert w.b_twin.text() == "Is it printed whole?…" and not w.crop.isHidden()
        whole = w._rows[row]["twin"]
        dlg = HeadWholeDialog(w.book(), whole, w)
        assert len(dlg.ticks) == 1 and dlg.pictures == 1 and dlg.b_yes.text() == f"Put “{PN}” on the ticked page"
        dlg.b_yes.click()
        assert dlg.answer == ([whole["forms"][0]["id"]], [])
        dlg = HeadWholeDialog(w.book(), whole, w)
        next(iter(dlg.ticks.values())).setChecked(False)
        assert not dlg.b_yes.isEnabled()
        dlg.b_no.click()
        assert dlg.answer == ([], [whole["forms"][0]["id"]])
        w.twin_ask(ask=lambda t: None)
        assert len(_heads_of(b, "p003")) == 2
        w.twin_ask(ask=lambda t: ([t["forms"][0]["id"]], []))
        assert _heads_of(b, "p003") == [PN] and "1 page" in w.log.toPlainText()
        assert not [r for r in w._rows if r["action"] == "twin"]
    finally:
        w.close()
        qapp.processEvents()


# --- round 12: boxes of one sign, two heads in one box, known heads, quote offers taught ----------------
SH = "שער מקור שמחה"


def _signs_book(tmp_path, translated=(), pictures=()):
    """14 pages with the head whole at 300..500; p003 and p005 have a box of one sign beside it."""
    b = _book(tmp_path, [PN] * 14, translated=translated, pictures=pictures)
    for n in range(1, 15):
        extra = {3: [("-", 600, 610)], 5: [("₪", 620, 640), ("א", 700, 712)], 7: [("שמח תשמח", 600, 800)]}.get(n, [])
        _boxes(b, f"p{n:03d}", [(PN, 300, 500)] + extra, translated=n in translated)
    return b


def _add_pageno(b, key):
    lay = _lay(b, key)
    lay["segments"].append({"id": "n1", "kind": "text", "role": "pageno", "bbox": [480, 360, 520, 380], "text": "5",
                            "lines": [{"bbox": [480, 360, 520, 380], "text": "5"}]})
    (b.work / "layout" / f"{key}.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")


def test_boxes_of_one_sign_are_offered_once_and_dropped(tmp_path):
    b = _signs_book(tmp_path, translated=(5,))
    assert heads._sign("-") == "-" and heads._sign("₪ .") == "₪." and heads._sign("שׁ") and not heads._sign("בה")
    assert not heads._sign("88") and not heads._sign("") and heads._sign("4 -") == "4-"
    (q,) = heads.twins(b)
    # the letter א could be the page number of a page that has no box for its number: not offered
    assert q["kind"] == "signs" and [(f["read"], [p[0] for p in f["places"]]) for f in q["forms"]] == \
        [("-", ["p003"]), ("₪", ["p005"])]
    assert jobs.row_cells({"action": "twin", "twin": q})[2].startswith("2 boxes of one sign among the heads (-\u200e, ₪\u200e)")
    assert "Drop them?" in heads.row_text(q) and jobs.item_id({"action": "twin", "twin": q}) == "twin:signs"
    _add_pageno(b, "p005")                       # the page's number has its own box: א is no number here
    (q,) = heads.twins(b)
    assert [f["read"] for f in q["forms"]] == ["-", "א", "₪"]
    r = heads.answer_forms(b, q, ["-", "₪"], ["א"])
    assert (r["mended"], r["kept"], r["pages"]) == (1, 1, ["p003", "p005"])
    assert _heads_of(b, "p003") == [PN] and _heads_of(b, "p005") == [PN, "א"]
    lay = _lay(b, "p005")                        # the box left with its paragraph, and its translation
    assert "qh2" not in [p["id"] for p in lay["paragraphs"]] and lay["streams"][1]["paragraphs"] == ["qh1", "qh3"]
    assert lay["elements"][0]["holds"] == ["h1", "h3"]
    assert set(_tr(b, "p005")) == {"s2", "h1", "h3"} and "qh2" not in _tr(b, "p005", paras=True)
    assert not (b.work / "out" / "p005.jpg").exists()           # the picture is made again without the box
    kept = [json.loads(x) for x in heads.dropped_path(b.work).read_text(encoding="utf-8").splitlines()]
    assert [(k["key"], k["box"]["text"]) for k in kept] == [("p003", "-"), ("p005", "₪")]
    b = Library(b.root.parent).get("heads")
    assert heads.sign_answers(b) == {"-": True, "₪": True, "א": False} and heads.twins(b) == []
    assert "2 boxes of one sign dropped" in heads.said_forms(q, r, ["-", "₪"])
    # a page read later: the same signs go without asking, the one left stays, a new sign is asked about
    _boxes(b, "p009", [(PN, 300, 500), ("-", 600, 610), ("א", 700, 712), ("/", 800, 805)])
    _add_pageno(b, "p009")
    assert heads.apply_answers(b)["pages"] == ["p009"] and _heads_of(b, "p009") == [PN, "א", "/"]
    (q,) = heads.twins(b)
    assert [f["read"] for f in q["forms"]] == ["/"]
    heads.answer_forms(b, q, [], ["/"])
    assert heads.twins(Library(b.root.parent).get("heads")) == [] and _heads_of(b, "p009") == [PN, "א", "/"]


def test_a_sign_is_left_where_no_whole_head_stands_or_the_person_typed_it(tmp_path):
    b = _signs_book(tmp_path)
    _boxes(b, "p003", [("-", 600, 610)])                         # no whole head on the page
    lay = _lay(b, "p005")
    lay["segments"][-2]["fixed_by"] = "typed"                    # ₪ typed by the person
    (b.work / "layout" / "p005.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    assert heads.twins(b) == []
    assert heads.find_signs(b.work, heads._scan(b.work), None) is None      # no list of numbered pages: no letters


def test_dropped_box_leaves_the_rescan_list(tmp_path):
    b = _signs_book(tmp_path)
    rep = {"rescan": [{"action": "unclear", "where": {"key": "p003"}, "seg": "h2", "text": "x"},
                      {"action": "unclear", "where": {"key": "p003"}, "seg": "h1", "text": "y"}], "unclear_words": []}
    (b.work / "rescan.json").write_text(json.dumps(rep), encoding="utf-8")
    heads.answer_forms(b, heads.twins(b)[0])
    assert [e["seg"] for e in json.loads((b.work / "rescan.json").read_text(encoding="utf-8"))["rescan"]] == ["h1"]


def _double_book(tmp_path, translated=()):
    """Pages with the part's head at 520..800 and the book's name at 300..500 (as a page reads: the part's
    head first); on p004 and p008 one box reads both."""
    b = _book(tmp_path, [PN] * 12, translated=translated)
    for n in range(1, 13):
        boxes = [(f"{SH} {PN}", 300, 800)] if n in (4, 8) else [(SH, 520, 800), (PN, 300, 500)]
        _boxes(b, f"p{n:03d}", boxes, translated=n in translated)
    return b


def test_two_heads_in_one_box_are_split_where_the_space_stands(tmp_path):
    b = _double_book(tmp_path, translated=(2, 8))
    (q,) = heads.twins(b)
    (f,) = q["forms"]
    assert q["kind"] == "double" and q["pages"] == 2 and f["heads"] == [SH, PN]
    assert [p[0] for p in f["places"]] == ["p004", "p008"] and f["places"][0][3] == 510      # between 500 and 520
    assert "Two heads in one box" in jobs.row_cells({"action": "twin", "twin": q})[2]
    r = heads.answer_forms(b, q)
    assert (r["mended"], r["translated"], r["kept"]) == (1, 1, 0)
    lay = _lay(b, "p004")
    hs = [(sg["id"], sg["text"], sg["bbox"][0], sg["bbox"][2]) for sg in lay["segments"] if sg["role"] == "head"]
    assert [(h[0], h[1]) for h in hs] == [("h1", SH), ("h2", PN)]
    assert hs[0][2] > 510 > hs[1][3] and hs[0][3] == 800 and hs[1][2] == 300       # the first head on the right
    assert lay["streams"][1]["paragraphs"] == ["qh1", "q3"] and lay["elements"][0]["holds"] == ["h1", "h2"]
    assert [p["segs"] for p in lay["paragraphs"] if p["role"] == "head"] == [["h1"], ["h2"]]
    assert lay["segments"][-1]["lines"][0]["text"] == PN and lay["segments"][-1]["split_from"] == "h1"
    # a translated page: both heads get their translation from the same heads elsewhere
    assert (_tr(b, "p008")["h1"], _tr(b, "p008")["h2"]) == (f"EN[{SH}]", f"EN[{PN}]")
    assert _tr(b, "p008", paras=True)["q3"] == f"EN[{PN}]" and not (b.work / "out" / "p008.jpg").exists()
    b = Library(b.root.parent).get("heads")
    assert heads.twins(b) == [] and heads.double_answers(b) == {f"{SH} {PN}": True}
    assert jobs.restore_fixes(b) == 0 and _heads_of(b, "p004") == [SH, PN]      # the whole box is not put back
    # a page read later is split by the kept answer
    _boxes(b, "p010", [(f"{SH} {PN}", 300, 800)])
    assert heads.apply_answers(b)["pages"] == ["p010"] and _heads_of(b, "p010") == [SH, PN]


def test_double_on_a_translated_page_waits_for_translated_heads(tmp_path):
    b = _double_book(tmp_path, translated=(8,))                  # no other page is translated: no donors
    q = heads.twins(b)[0]
    r = heads.answer_forms(b, q)
    assert (r["mended"], r["kept"]) == (1, 1) and _heads_of(b, "p008") == [f"{SH} {PN}"]
    assert "left as it is" in heads.said_forms(q, r, [q["forms"][0]["id"]])
    assert "Left as they are" in heads.said_forms(q, {"mended": 0, "translated": 0, "kept": 0, "pages": []}, [])
    # without a page near by that has both heads apart, the box is cut by the letters
    b2 = _book(tmp_path / "two", [PN] * 3)
    _boxes(b2, "p001", [(f"{SH} {PN}", 300, 800)])
    assert heads.split(b2, "p001", "h1", [SH, PN], "typed") == "mended"
    a, c = [sg["bbox"] for sg in _lay(b2, "p001")["segments"] if sg["role"] == "head"]
    assert a[2] == 800 and c[0] == 300 and 500 < c[2] < a[0] < 540          # 11 letters of 20 on the right


def test_signs_and_double_wait_for_the_questions_before_them(tmp_path):
    b = _double_book(tmp_path)
    _boxes(b, "p002", [(SH, 520, 800), (PN, 300, 500), ("-", 950, 960)])
    _boxes(b, "p006", [(SH, 520, 800), ("פניני", 420, 500), ("שמחה", 300, 400)])
    assert [t["kind"] for t in heads.twins(b)] == ["whole"]
    heads.answer_forms(b, heads.twins(b)[0])
    b = Library(b.root.parent).get("heads")
    assert [t["kind"] for t in heads.twins(b)] == ["double"]
    heads.answer_forms(b, heads.twins(b)[0], [], [f"{SH} {PN}"])                # left: one head, the person says
    b = Library(b.root.parent).get("heads")
    assert [t["kind"] for t in heads.twins(b)] == ["signs"] and _heads_of(b, "p004") == [f"{SH} {PN}"]
    with pytest.raises(ValueError):
        heads.answer_forms(b, {"kind": "twin", "forms": []})


KNOWN_BOOK = [GOOD, BAD] * 5 + [GOOD] * 4


def _later(b, n, text, x=(100, 600)):
    lay = _lay(b, "p001")
    lay["segments"][0].update(text=text, bbox=[x[0], 20, x[1], 50], lines=[{"bbox": [x[0], 20, x[1], 50], "text": text}])
    lay["segments"][0].pop("fixed_by", None)
    lay["segments"][0].pop("ocr_text", None)
    (b.work / "layout" / f"p{n:03d}.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")


def test_known_heads_are_mended_on_pages_read_later_and_listed_to_check(tmp_path, monkeypatch):
    _word_list(monkeypatch, {"שער": 1358, "יסודות": 300, "השמחה": 500, "יסודי": 200, "שמחה": 884})
    b = _book(tmp_path, KNOWN_BOOK, translated=(1,))
    assert heads.later_pages(b) is None
    heads.answer(b, heads.twins(b)[0], "שער")
    b = Library(b.root.parent).get("heads")
    assert heads.later_pages(b) == set() and heads.apply_answers(b)["pages"] == []
    _later(b, 15, "שער יסורות השמחה")            # a letter off, unknown to the word list
    _later(b, 16, "שער יסודי השמחה")             # another word the list knows: a head of its own
    _later(b, 17, "שער יסודות השמחא", x=(400, 900))             # not where the head stands
    _later(b, 18, "שערי סודות השמחה")            # the same letters, the space elsewhere
    _later(b, 19, "שער יסודות השמחה יא")         # more words: another head
    (b.work / "translations" / "p015.json").write_text(json.dumps({"s1": "EN[old]", "s2": "EN[x]"}), encoding="utf-8")
    assert heads.later_pages(b) == {"p015", "p016", "p017", "p018", "p019"}
    found = heads.find_known(b.work, heads.later_pages(b))
    assert [(k, t) for k, _, t, _ in found] == [("p015", GOOD), ("p018", GOOD)]
    r = heads.apply_answers(b)
    assert r["known"] == 2 and r["pages"] == ["p015", "p018"] and r["translated"] == 1
    assert _head(b, "p015") == GOOD and _head(b, "p016") == "שער יסודי השמחה" and _head(b, "p017").endswith("השמחא")
    assert _tr(b, "p015")["s1"] == f"EN[{GOOD}]"                # the translation of the same head elsewhere
    note = _notes(b)[-1]
    assert (note["how"], note["rule"], note["new"]) == ("auto: known head", "head-known", GOOD)
    # listed with what was settled without asking; the person's check counts for the rule
    rows = [x for x in gold.settled(b) if x["rule"] == "head-known"]
    assert sorted(x["where"]["key"] for x in rows) == ["p015", "p018"] and rows[0]["by"] == "known head"
    assert gold.check_settled(b, rows[0], None) and len([x for x in gold.settled(b) if x["rule"] == "head-known"]) == 1
    assert "head-known" in gold.RULES
    # without the word list nothing is mended without asking
    _later(b, 20, "שער יסורות השמחה")
    assert heads.find_known(b.work, heads.later_pages(b), {}) == []
    # a misreading that comes back on the later pages does not become a known head, nor is it mended
    for n in (21, 22, 23):
        _later(b, n, "שער יסורות השמחה")
    assert [k for k, *_ in heads.find_known(b.work, heads.later_pages(b))] == []
    # the next answer takes the pages of today as seen
    heads.note_seen(b)
    assert heads.later_pages(b) == set()


def test_known_head_rule_is_turned_off_by_the_books_record(tmp_path, monkeypatch):
    _word_list(monkeypatch, {"שער": 1358, "יסודות": 300, "השמחה": 500})
    b = _book(tmp_path, KNOWN_BOOK)
    heads.answer(b, heads.twins(b)[0], "שער")
    b = Library(b.root.parent).get("heads")
    _later(b, 15, "שער יסורות השמחה")
    monkeypatch.setattr(gold, "book_policy", lambda book: {"off": ["head-known"], "on": [], "trust": []})
    assert heads.apply_answers(b)["pages"] == [] and _head(b, "p015") == "שער יסורות השמחה"


def test_readings_like_an_answered_word_are_mended_on_later_pages(tmp_path, monkeypatch):
    _word_list(monkeypatch, {"שמחה": 884, "שמחים": 93, "שכוחה": 7})
    b = _book(tmp_path, LIKE_BOOK[:17])
    (t,) = heads.twins(b)
    heads.answer(b, t, "שמחה", like=t["like"])
    b = Library(b.root.parent).get("heads")
    assert heads.twins(b) == []
    for n in range(18, 30):
        _later(b, n, PN)
    _later(b, 21, "פניני שמחים")                  # a word of the list: not taken
    _later(b, 24, "פניני שמוחה")                  # new readings of the word the person answered for
    _later(b, 27, "פניני שמחהה")
    later = heads.later_pages(b)
    assert heads.known_likes(b, later) == {"שמוחה": "שמחה", "שמחהה": "שמחה"}
    assert heads.known_likes(b, later - {"p024"}) == {"שמחהה": "שמחה"}        # also on a page seen: asked about
    r = heads.apply_answers(b)
    assert r["known"] == 2 and _head(b, "p024") == PN and _head(b, "p027") == PN and _head(b, "p021") == "פניני שמחים"
    assert {n["rule"] for n in _notes(b)[-2:]} == {"head-known"} and heads.twins(b) == []


def test_window_asks_about_signs_and_double(tmp_path, monkeypatch):
    b = _double_book(tmp_path)
    _boxes(b, "p002", [(SH, 520, 800), (PN, 300, 500), ("-", 950, 960)])
    for n in (2, 4):
        Image.new("RGB", (1000, 400), "white").save(b.work / "pages" / f"p{n:03d}.png")
    lib = Library(b.root.parent)
    monkeypatch.setattr(jobs, "rescan_report", lambda book: {"rescan": [], "unclear_words": []})
    w, qapp = _window(tmp_path, monkeypatch, lib)
    try:
        from preserved_translations.desktop.ask_dialogs import HeadWholeDialog
        (row,) = [i for i, r in enumerate(w._rows) if r["action"] == "twin"]
        w.rescan_table.selectRow(row)
        assert w.b_twin.text() == "Split it in two?…" and not w.crop.isHidden()
        q = w._rows[row]["twin"]
        dlg = HeadWholeDialog(w.book(), q, w)
        assert dlg.windowTitle() == "Two running heads in one box" or not dlg.windowTitle()
        assert dlg.pictures == 1 and dlg.b_yes.text() == "Split the 2 ticked boxes in two"
        assert next(iter(dlg.ticks.values())).text() == f"{SH} {PN}\n2 pages: {SH} + {PN}"
        dlg.b_yes.click()
        w.twin_ask(ask=lambda t: dlg.answer)
        assert _heads_of(b, "p004") == [SH, PN] and "split into its two heads on 2 pages" in w.log.toPlainText()
        (row,) = [i for i, r in enumerate(w._rows) if r["action"] == "twin"]
        w.rescan_table.selectRow(row)
        assert w.b_twin.text() == "Drop these boxes?…"
        q = w._rows[row]["twin"]
        dlg = HeadWholeDialog(w.book(), q, w)
        assert dlg.pictures == 1 and dlg.b_yes.text() == "Drop the ticked box"
        assert next(iter(dlg.ticks.values())).text() == "-\none sign, 1 place"
        dlg.b_no.click()
        assert dlg.answer == ([], ["-"])
        w.twin_ask(ask=lambda t: (["-"], []))
        assert _heads_of(b, "p002") == [SH, PN] and "1 box of one sign dropped" in w.log.toPlainText()
        assert not [r for r in w._rows if r["action"] == "twin"]
    finally:
        w.close()
        qapp.processEvents()


def _offers_book(tmp_path, package):
    """A page where "pg" stands without the quote mark the book writes it with, in four places."""
    from sefer_ocr import layout as L
    from preserved_translations import spots
    b = _book_with_words(tmp_path, package, bad=((1, 0, "pg", 93), (2, 0, "(pg,", 93), (4, 0, "pg", 93),
                                                   (3, 0, "pg", 93)))
    jobs.check_pages(b, quiet=True)
    rows = []
    for sid, ocr in (("s1", "pg"), ("s2", "(pg,"), ("s3", "pg"), ("s4", "pg")):
        ln = _seg(b, sid)["lines"][0]
        pre, _, post = jobs.word_edges(ocr)
        rows.append({"action": "word", "where": {"key": "p001", "image": "p001.png"}, "seg": sid, "line": 0, "word": 0,
                     "ocr": ocr, "bbox": L.word_box(ln, L.line_words(ln)[0]), "line_bbox": ln["bbox"],
                     "offer": f"{pre}pg'{post}"})
    spots.offers_path(b.work).parent.mkdir(parents=True, exist_ok=True)
    spots.offers_path(b.work).write_text(json.dumps({"p001": {"stamp": jobs._page_stamp(b, "p001"), "rows": rows}}),
                                         encoding="utf-8")
    return b


def test_right_as_read_twice_stops_the_quote_offer_for_the_book(tmp_path, package):
    from preserved_translations import spots
    b = _offers_book(tmp_path, package)
    words = jobs.unclear_words(b)
    assert len(words) == 4 and spots.plain_words(b) == set()
    assert jobs.fix_word(b, words[0], words[0]["ocr"], "right as read")
    assert spots.plain_words(b) == set() and len(jobs.unclear_words(b)) == 3     # once is no rule yet
    assert jobs.fix_word(b, words[1], words[1]["ocr"], "right as read")           # "(pg," is the same word
    assert spots.plain_words(b) == {"pg"} and spots.quote_said(b) == {"pg": [2, 0]}
    assert jobs.unclear_words(b) == [] and spots.quote_offers(b) == []           # the other two are not offered
    assert "“pg” is not offered with a quote mark again" in spots.stopped_text({"pg"}) and spots.stopped_text([]) == ""
    assert spots.offer_again(b) == ["pg"] and len(jobs.unclear_words(b)) == 2 and spots.offer_again(b) == []


def test_a_mark_given_once_keeps_the_offers(tmp_path, package):
    from preserved_translations import spots
    b = _offers_book(tmp_path, package)
    words = jobs.unclear_words(b)
    assert jobs.fix_word(b, words[0], "pg'", "typed")                             # here the mark is printed
    assert jobs.fix_group(b, words[1:3], "", "right as read") == 2
    assert spots.quote_said(b) == {"pg": [2, 1]} and spots.plain_words(b) == set()
    assert len(jobs.unclear_words(b)) == 1
    # a reader's fix teaches nothing; a group with a place set aside neither
    b2 = _offers_book(tmp_path / "two", package)
    words = jobs.unclear_words(b2)
    assert jobs.fix_word(b2, words[0], words[0]["ocr"], "auto: second reader", extra={"rule": "x"})
    assert jobs.fix_group(b2, words[1:3], "", "right as read", teach=False) == 2
    assert spots.quote_said(b2) == {} and len(jobs.unclear_words(b2)) == 1


def test_group_window_stops_the_offer_and_the_record_brings_it_back(tmp_path, package, monkeypatch):
    from preserved_translations import spots
    b = _offers_book(tmp_path, package)
    lib = Library(b.root.parent)
    w, qapp = _window(tmp_path, monkeypatch, lib)
    try:
        row = next(i for i, r in enumerate(w._rows) if r.get("group"))
        w.rescan_table.selectRow(row)
        g = w._rows[row]["group"]
        assert len(g) == 4
        w.group_ask(ask=lambda r: ("pg", "right as read", g[:1]))               # three set aside: nothing learned
        assert spots.plain_words(w.book()) == set() and "not offered" not in w.log.toPlainText()
        row = next(i for i, r in enumerate(w._rows) if r.get("group"))
        w.rescan_table.selectRow(row)
        g = w._rows[row]["group"]
        w.group_ask(ask=lambda r: ("pg", "right as read", g))
        assert spots.plain_words(w.book()) == {"pg"}
        assert "“pg” is not offered with a quote mark again in this book" in w.log.toPlainText()
        from preserved_translations.desktop.book_menu import ReadersDialog
        dlg = ReadersDialog(w.book(), w)
        assert not dlg.b_plain.isHidden() and "pg" in dlg.plain.text()
        dlg.b_plain.click()
        assert dlg.b_plain.isHidden() and spots.plain_words(w.book()) == set()
    finally:
        w.close()
        qapp.processEvents()


def test_learn_page_opens_the_group_window_for_a_boxed_word(tmp_path, package, monkeypatch):
    pytest.importorskip("PySide6")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:
        pytest.skip(str(e))
    from preserved_translations.desktop.learn_view import LearnWindow
    qapp = QApplication.instance() or QApplication([])
    b = _book_with_words(tmp_path, package, bad=BAD_WORDS)
    jobs.check_pages(b, quiet=True)
    w = LearnWindow(b.work, b.title, "English", "Hebrew", None, "manual", library_book=b)
    try:
        w.pages.setCurrentIndex(w.pages.findData("p001"))
        tbe = next(e for e in w.unclear if e["seg"] == "s2")
        row = w.word_group(tbe)
        assert row["core"] == "Tbe" and [e["seg"] for e in row["group"]] == ["s2", "s1", "s4"]     # this place first
        assert w.word_group(next(e for e in w.unclear if e["ocr"] == "enlered")) is None
        assert w.group_ask(tbe, ask=lambda r: None) == 0
        from preserved_translations.desktop.ask_dialogs import WordGroupDialog
        dlg = WordGroupDialog(b, row, w)
        assert len(dlg.ticks) == 3
        assert w.group_ask(tbe, ask=lambda r: ("The", "typed", r["group"])) == 3
        assert _seg(b, "s1")["text"].startswith("The ") and _seg(b, "s2")["text"].startswith("(The, ")
        assert "in 3 places" in w.said and len(w.page_view.marks) == 2         # the page's boxes follow
    finally:
        w.close()
        qapp.processEvents()


# --- round 13: dropped boxes brought back ------------------------------------------------------------------
def test_dropped_boxes_are_brought_back_as_they_were(tmp_path):
    b = _signs_book(tmp_path, translated=(5,))
    _add_pageno(b, "p005")
    _boxes(b, "p009", [(PN, 300, 500), ("-", 600, 610)])
    before = {k: _lay(b, k) for k in ("p003", "p005", "p009")}
    (q,) = heads.twins(b)
    heads.answer_forms(b, q)                             # all dropped: "-" on p003 and p009, "₪" and "א" on p005
    boxes = heads.dropped_boxes(b)
    assert sorted((e["key"], e["text"]) for e in boxes) == [("p003", "-"), ("p005", "א"), ("p005", "₪"), ("p009", "-")]
    # one "-" back: put back where it stood, marked as the person's; the other "-" stays dropped, so "-" is still dropped
    r = heads.bring_back(b, [("p003", "h2")])
    assert r == {"back": 1, "pages": ["p003"]}
    lay = _lay(b, "p003")
    assert lay["segments"][-1]["fixed_by"] == heads.BACK_HOW
    lay["segments"][-1].pop("fixed_by")
    assert lay == before["p003"]
    assert [e["key"] for e in heads.dropped_boxes(b)].count("p003") == 0
    b = Library(b.root.parent).get("heads")
    assert heads.sign_answers(b)["-"] is True
    assert heads.apply_answers(b)["pages"] == [] and heads.twins(b) == [] and _heads_of(b, "p003") == [PN, "-"]
    # both boxes of the translated page back: the page's order as before, each translated as it reads, picture made again
    (b.work / "out" / "p005.jpg").write_bytes(b"picture")
    r = heads.bring_back(b, [e["n"] for e in heads.dropped_boxes(b) if e["key"] == "p005"])
    lay = _lay(b, "p005")
    for sg in lay["segments"]:
        sg.pop("fixed_by", None)
    assert r["back"] == 2 and lay == before["p005"]
    assert _tr(b, "p005")["h2"] == "₪" and _tr(b, "p005", paras=True)["qh2"] == "₪"
    assert not (b.work / "out" / "p005.jpg").exists()
    b = Library(b.root.parent).get("heads")
    assert heads.sign_answers(b) == {"-": True, "₪": False, "א": False}      # none of them is dropped now
    assert [e["key"] for e in heads.dropped_boxes(b)] == ["p009"]


def test_a_box_dropped_before_round_13_comes_back_beside_its_neighbour(tmp_path):
    b = _signs_book(tmp_path)
    (q,) = heads.twins(b)
    heads.answer_forms(b, q, ["-"], ["₪"])
    p = heads.dropped_path(b.work)
    e = json.loads(p.read_text(encoding="utf-8").splitlines()[0])
    p.write_text(json.dumps({"when": e["when"], "key": e["key"], "box": e["box"]}, ensure_ascii=False) + "\n",
                 encoding="utf-8")                        # as round 12 kept it: the box alone
    lay = _lay(b, "p003")
    lay["segments"].append({"id": "h2", "kind": "text", "role": "head", "bbox": [0, 300, 10, 310], "text": "x"})
    (b.work / "layout" / "p003.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    assert heads.bring_back(b, [0])["back"] == 1
    lay = _lay(b, "p003")
    back = next(sg for sg in lay["segments"] if sg.get("fixed_by") == heads.BACK_HOW)
    assert back["id"] != "h2" and back["text"] == "-"                       # its id was taken since
    para = next(x for x in lay["paragraphs"] if x["segs"] == [back["id"]])
    assert para["stream"] == "0:h" and para["id"] in lay["streams"][1]["paragraphs"]
    assert [sg["id"] for sg in lay["segments"]].index(back["id"]) == [sg["id"] for sg in lay["segments"]].index("h1") + 1
    assert heads.dropped_boxes(b) == []


def test_readers_record_brings_dropped_boxes_back(tmp_path, monkeypatch):
    b = _signs_book(tmp_path, pictures=(3, 5))
    (q,) = heads.twins(b)
    heads.answer_forms(b, q)
    lib = Library(b.root.parent)
    monkeypatch.setattr(jobs, "rescan_report", lambda book: {"rescan": [], "unclear_words": []})
    w, qapp = _window(tmp_path, monkeypatch, lib)
    try:
        from preserved_translations.desktop import book_menu as M
        from preserved_translations.desktop.ask_dialogs import DroppedHeadsDialog
        dlg = M.ReadersDialog(w.book(), w)
        assert not dlg.b_dropped.isHidden()
        assert dlg.dropped.text() == "2 boxes of one sign dropped from the running heads of 2 pages: “-”\u200e, “₪”\u200e."
        pick = DroppedHeadsDialog(w.book(), heads.dropped_boxes(w.book()), dlg)
        assert pick.pictures == 2 and not pick.b_back.isEnabled()
        pick.ticks[1].setChecked(True)
        assert pick.b_back.text() == "Bring back the ticked box"
        pick.b_back.click()
        assert pick.picked == [1]
        monkeypatch.setattr(DroppedHeadsDialog, "exec", lambda self: (self.ticks[1].setChecked(True), self.back(),
                                                                      self.result())[-1])
        dlg.bring_back()
        assert _heads_of(b, "p005") == [PN, "₪", "א"] and "1 box put back in the running heads of 1 page" in w.log.toPlainText()
        assert dlg.dropped.text() == "1 box of one sign dropped from the running heads of 1 page: “-”\u200e."
    finally:
        w.close()
        qapp.processEvents()


def test_chat_tool_brings_dropped_boxes_back(tmp_path):
    pytest.importorskip("mcp")
    from preserved_translations import mcp_server
    from .test_mcp_tools import caller
    b = _signs_book(tmp_path)
    call = caller(mcp_server.build(Library(b.root.parent)))
    assert call("dropped_head_boxes", book_id="heads") == "No head box was dropped."
    heads.answer_forms(b, heads.twins(b)[0])
    got = json.loads(call("dropped_head_boxes", book_id="heads"))
    assert sorted(x["place"] for x in got) == ["p003:h2", "p005:h2"] and {x["read"] for x in got} == {"-", "₪"}
    assert call("dropped_head_boxes", book_id="heads", bring_back=["p004:h9"]).startswith("Not brought back")
    assert call("dropped_head_boxes", book_id="heads", bring_back=["p005:h2"]) == \
        "1 box put back in the running heads of 1 page."
    assert _heads_of(b, "p005") == [PN, "₪", "א"]
    assert [x["place"] for x in json.loads(call("dropped_head_boxes", book_id="heads"))] == ["p003:h2"]


# --- round 13: a dash inside a head or heading is joined; near-readings left after the last answer -------------
def test_a_dash_between_two_heads_is_joined_after_the_last_answer_not_dropped(tmp_path):
    b = _signs_book(tmp_path, translated=(3,))
    _boxes(b, "p003", [(PN, 300, 500), ("חודש השמחה", 620, 760), ("-", 600, 612), ("משנכנס אדר", 520, 590),
                       ("₪", 900, 910)], translated=True)
    assert heads.find_dashes(b.work) == [["p003", ["h2", "h3", "h4"], "חודש השמחה - משנכנס אדר", "head"]]
    (q,) = heads.twins(b)
    assert [f["read"] for f in q["forms"]] == ["₪"]          # the dash is not offered for dropping
    r = heads.answer_forms(b, q)
    assert r["rest"]["dashes"] == 1 and r["rest"]["pages"] == ["p003"]
    assert _heads_of(b, "p003") == [PN, "חודש השמחה - משנכנס אדר"]
    assert _tr(b, "p003")["h2"] == "EN[חודש השמחה] EN[-] EN[משנכנס אדר]"     # a translated page keeps its words
    assert "1 dash between two pieces of a head joined with them into one line" in heads.said_forms(q, r, ["₪"])
    (e,) = [x for x in gold.settled(b) if x["rule"] == "head-dash"]
    assert e["ocr"] == "חודש השמחה - משנכנס אדר" and e["by"] == "dash in a head"


def test_a_dash_inside_a_heading_joins_the_heading(tmp_path):
    b = _signs_book(tmp_path)
    lay = _lay(b, "p003")
    for i, (t, x0, x1) in enumerate((("כעת", 620, 700), ("פרשיות", 480, 590)), 1):
        lay["segments"].append({"id": f"g{i}", "kind": "text", "role": "heading", "bbox": [x0, 190, x1, 230],
                                "text": t, "lines": [{"bbox": [x0, 190, x1, 230], "text": t}]})
        lay["paragraphs"].append({"id": f"qg{i}", "stream": "0:0", "segs": [f"g{i}"], "role": "heading"})
        lay["streams"][0]["paragraphs"].append(f"qg{i}")
    h2 = next(sg for sg in lay["segments"] if sg["id"] == "h2")      # the "-" of the book, inside the heading
    h2.update(bbox=[600, 205, 612, 210], lines=[{"bbox": [600, 205, 612, 210], "text": "-"}])
    (b.work / "layout" / "p003.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    assert heads.find_dashes(b.work) == [["p003", ["g1", "h2", "g2"], "כעת - פרשיות", "heading"]]
    r = heads.answer_forms(b, heads.twins(b)[0])
    assert r["rest"]["dashes"] == 1
    lay = _lay(b, "p003")
    assert next(p for p in lay["paragraphs"] if p["id"] == "qg1")["segs"] == ["g1", "h2"]
    assert "qh2" not in [p["id"] for p in lay["paragraphs"]] and "qh2" not in lay["streams"][1]["paragraphs"]
    assert next(sg for sg in lay["segments"] if sg["id"] == "h2")["role"] == "heading"
    assert [x["seg"] for x in gold.settled(b) if x["rule"] == "head-dash"] == ["h2"]
    assert heads.find_dashes(b.work) == [] and heads.twins(b) == []


def test_near_readings_left_after_the_last_answer_are_mended_and_listed(tmp_path, monkeypatch):
    _word_list(monkeypatch, {"שער": 1358, "יסודות": 300, "השמחה": 500})
    b = _book(tmp_path, KNOWN_BOOK + [GOOD, "שעו יסורות השמחה", GOOD, GOOD, "שער יסורות"])
    (t,) = heads.twins(b)
    r = heads.answer(b, t, "שער")
    assert r["rest"] == {"mended": 1, "translated": 0, "kept": 0, "pages": ["p016"], "dashes": 0, "known": 1}
    assert _head(b, "p016") == GOOD and _head(b, "p019") == "שער יסורות"     # not the same number of words: left
    assert "1 head a letter or two from a head of the book mended" in heads.said(r, "שער")
    assert [x["where"]["key"] for x in gold.settled(b) if x["rule"] == "head-known"] == ["p016"]
    # the rule turned off by the book's record: nothing more is mended after an answer
    b2 = _book(tmp_path / "b2", KNOWN_BOOK + [GOOD, "שעו יסורות השמחה", GOOD])
    monkeypatch.setattr(gold, "book_policy", lambda book: {"off": ["head-known"], "on": [], "trust": []})
    r = heads.answer(b2, heads.twins(b2)[0], "שער")
    assert r["rest"]["known"] == 0 and _head(b2, "p016") == "שעו יסורות השמחה"


# --- round 14: a join the person says is wrong is split back ---------------------------------------------------
def _strip_marks(lay):
    for sg in lay["segments"]:
        sg.pop("fixed_by", None)
    return lay


def test_a_wrong_dash_join_is_split_back_and_not_joined_again(tmp_path):
    b = _signs_book(tmp_path, translated=(3,))
    _boxes(b, "p003", [(PN, 300, 500), ("חודש השמחה", 620, 760), ("-", 600, 612), ("משנכנס אדר", 520, 590)],
           translated=True)
    before, tr0, paras0 = _lay(b, "p003"), _tr(b, "p003"), _tr(b, "p003", paras=True)
    heads.answer_forms(b, heads.twins(b)[0])
    (e,) = [x for x in gold.settled(b) if x["rule"] == "head-dash"]
    assert heads.join_note(b, "p003", e["seg"]) is not None
    (b.work / "out" / "p003.jpg").write_bytes(b"picture")
    assert heads.unjoin(b, "p003", e["seg"]) == "split"
    lay = _lay(b, "p003")
    assert {sg.get("fixed_by") for sg in lay["segments"] if sg["id"] in ("h2", "h3", "h4")} == {heads.SPLIT_HOW}
    assert _strip_marks(lay) == _strip_marks(before)                     # the boxes and paragraphs as they were
    assert _tr(b, "p003") == tr0 and _tr(b, "p003", paras=True) == paras0
    assert not (b.work / "out" / "p003.jpg").exists()
    # listed no more; it counts as a wrong answer for the rule; a second "wrong" finds nothing to split
    assert [x for x in gold.settled(b) if x["rule"] == "head-dash"] == []
    assert gold.scores(b.work)["rules"]["head-dash"] == {"n": 1, "right": 0}
    assert heads.unjoin(b, "p003", e["seg"]) == "changed"
    # not joined again: by the answers, nor after the page is read again (the boxes then have no mark)
    assert heads.settle_rest(b)["dashes"] == 0 and heads.apply_answers(b)["pages"] == []
    (b.work / "layout" / "p003.json").write_text(json.dumps(before, ensure_ascii=False), encoding="utf-8")
    assert heads.find_dashes(b.work) == [] and heads.settle_rest(b)["dashes"] == 0
    assert jobs.restore_fixes(b) == 0 and _heads_of(b, "p003")[1:4] == ["חודש השמחה", "-", "משנכנס אדר"]


def test_a_dash_taken_into_a_heading_goes_back_to_its_own_box(tmp_path):
    b = _signs_book(tmp_path)
    lay = _lay(b, "p003")
    for i, (t, x0, x1) in enumerate((("כעת", 620, 700), ("פרשיות", 480, 590)), 1):
        lay["segments"].append({"id": f"g{i}", "kind": "text", "role": "heading", "bbox": [x0, 190, x1, 230],
                                "text": t, "lines": [{"bbox": [x0, 190, x1, 230], "text": t}]})
        lay["paragraphs"].append({"id": f"qg{i}", "stream": "0:0", "segs": [f"g{i}"], "role": "heading"})
        lay["streams"][0]["paragraphs"].append(f"qg{i}")
    h2 = next(sg for sg in lay["segments"] if sg["id"] == "h2")
    h2.update(bbox=[600, 205, 612, 210], lines=[{"bbox": [600, 205, 612, 210], "text": "-"}])
    (b.work / "layout" / "p003.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    heads.answer_forms(b, heads.twins(b)[0])
    assert next(p for p in _lay(b, "p003")["paragraphs"] if p["id"] == "qg1")["segs"] == ["g1", "h2"]
    assert heads.unjoin(b, "p003", "h2") == "split"
    assert _strip_marks(_lay(b, "p003")) == _strip_marks(lay)
    assert heads.find_dashes(b.work) == [] and heads.settle_rest(b)["dashes"] == 0


def test_a_whole_head_join_is_split_back_into_its_pieces(tmp_path):
    b = _book(tmp_path, [GOOD] * 12)
    _boxes(b, "p006", [("שער יסודות", 520, 700), ("השמחה", 300, 500)])
    before = _lay(b, "p006")
    (q,) = heads.twins(b)
    assert q["kind"] == "whole"
    heads.answer_forms(b, q)
    assert _heads_of(b, "p006") == [GOOD]
    seg = next(sg["id"] for sg in _lay(b, "p006")["segments"] if sg["role"] == "head")
    assert heads.unjoin(b, "p006", seg) == "split"
    assert _strip_marks(_lay(b, "p006")) == _strip_marks(before)
    assert heads.apply_answers(b)["pages"] == []
    (b.work / "layout" / "p006.json").write_text(json.dumps(before, ensure_ascii=False), encoding="utf-8")
    assert heads.apply_answers(b)["pages"] == [] and len(_heads_of(b, "p006")) == 2


def test_a_join_made_before_round_14_is_not_split(tmp_path):
    b = _signs_book(tmp_path)
    _boxes(b, "p003", [(PN, 300, 500), ("חודש השמחה", 620, 760), ("-", 600, 612), ("משנכנס אדר", 520, 590)])
    heads.answer_forms(b, heads.twins(b)[0])
    hp = b.work / "rescan" / "history.jsonl"
    notes = [json.loads(x) for x in hp.read_text(encoding="utf-8").splitlines()]
    for n in notes:
        n.pop("was", None)
    hp.write_text("".join(json.dumps(n, ensure_ascii=False) + "\n" for n in notes), encoding="utf-8")
    assert heads.join_note(b, "p003", "h2") is None and heads.unjoin(b, "p003", "h2") == "changed"


def _dash_joined(tmp_path):
    b = _signs_book(tmp_path, pictures=(3,))
    _boxes(b, "p003", [(PN, 300, 500), ("חודש השמחה", 620, 760), ("-", 600, 612), ("משנכנס אדר", 520, 590)])
    heads.answer_forms(b, heads.twins(b)[0])
    return b


def test_check_10_splits_a_wrong_join_back(tmp_path, monkeypatch):
    b = _dash_joined(tmp_path)
    lib = Library(b.root.parent)
    monkeypatch.setattr(jobs, "rescan_report", lambda book: {"rescan": [], "unclear_words": []})
    w, qapp = _window(tmp_path, monkeypatch, lib)
    try:
        from PySide6.QtWidgets import QMessageBox
        from preserved_translations.desktop import book_menu as M
        dlg = M.ReadersDialog(w.book(), w)
        (e,) = [x for x in gold.settled(w.book()) if x["rule"] == "head-dash"]
        seen = []

        def press(box):
            seen.append([x.text() for x in box.buttons()])
            box._pressed = next(x for x in box.buttons() if x.text() == "Wrong: split it back")
        monkeypatch.setattr(QMessageBox, "exec", lambda box: press(box))
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: box._pressed)
        assert dlg.ask(e) == M.SPLIT_BACK
        assert "Wrong: split it back" in seen[0]
        monkeypatch.setattr(dlg.gold, "sample", lambda book, n: [e])
        dlg.check()
        assert dlg.checked == (1, 0) and dlg.split_back == 1
        assert _heads_of(w.book(), "p003") == [PN, "חודש השמחה", "-", "משנכנס אדר"]
    finally:
        w.close()
        qapp.processEvents()


def test_chat_tool_splits_a_wrong_join_back(tmp_path):
    pytest.importorskip("mcp")
    from preserved_translations import mcp_server
    from .test_mcp_tools import caller
    b = _dash_joined(tmp_path)
    call = caller(mcp_server.build(Library(b.root.parent)))
    (row,) = [x for x in json.loads(call("readers_record", book_id="heads"))["sample"] if x.get("joined")]
    args = dict(book_id="heads", page_key=row["page_key"], spot=row["spot"], line=-1, word=-1)
    assert call("check_settled_word", split_back=True, **args).startswith("Split back")
    assert _heads_of(b, "p003") == [PN, "חודש השמחה", "-", "משנכנס אדר"]
    assert call("check_settled_word", split_back=True, **args).startswith("No such settled")


# --- round 14: undo "Drop these boxes?"; never drop a sign -----------------------------------------------------
def test_dropping_signs_can_be_undone_exactly(tmp_path):
    b = _signs_book(tmp_path, translated=(5,))
    keys = ("p003", "p005")
    before = {k: _lay(b, k) for k in keys}
    tr0, paras0 = _tr(b, "p005"), _tr(b, "p005", paras=True)
    (q,) = heads.twins(b)
    r = heads.answer_forms(b, q, ["₪"], ["-"])
    assert r["undo"]["places"] == [["p005", "h2"]] and r["undo"]["signs"] == ["₪", "-"]
    assert heads.sign_answers(Library(b.root.parent).get("heads")) == {"₪": True, "-": False}
    b = Library(b.root.parent).get("heads")
    got = heads.undo_drop(b, r["undo"])
    assert got == {"back": 1, "pages": ["p005"], "exact": True, "what": heads._said_forms(q, r, ["₪"])}
    assert not (b.work / "rescan" / "history.jsonl").exists() or "₪" not in \
        (b.work / "rescan" / "history.jsonl").read_text(encoding="utf-8")
    assert {k: _lay(b, k) for k in keys} == before                   # unmarked: as it was read
    assert _tr(b, "p005") == tr0 and _tr(b, "p005", paras=True) == paras0
    b = Library(b.root.parent).get("heads")
    assert heads.sign_answers(b) == {} and heads.dropped_boxes(b) == []
    assert [t["kind"] for t in heads.twins(b)] == ["signs"]            # the question is asked again
    assert heads.said_undo(got) == ("Undone: 1 box put back in the running heads as they were read; 1 page as "
                                    "before the answer. The question on them is asked again.")
    # a page changed since the answer: only the boxes come back (unmarked), the answers are forgotten
    r = heads.answer_forms(b, heads.twins(b)[0])
    lp = b.work / "layout" / "p005.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    lay["segments"][0]["text"] = "גוף הדף אחר"
    lp.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    b = Library(b.root.parent).get("heads")
    got = heads.undo_drop(b, r["undo"])
    assert got == {"back": 2, "pages": ["p003", "p005"]} and "exact" not in got
    assert _heads_of(b, "p005") == [PN, "₪", "א"] and _lay(b, "p005")["segments"][0]["text"] == "גוף הדף אחר"
    assert heads.sign_answers(Library(b.root.parent).get("heads")) == {}


def test_undo_also_takes_back_what_was_settled_after_the_last_question(tmp_path):
    b = _signs_book(tmp_path, translated=(3,))
    _boxes(b, "p003", [(PN, 300, 500), ("חודש השמחה", 620, 760), ("-", 600, 612), ("משנכנס אדר", 520, 590)],
           translated=True)
    before = {k: _lay(b, k) for k in ("p003", "p005")}
    tr0 = _tr(b, "p003")
    r = heads.answer_forms(b, heads.twins(b)[0])
    assert r["rest"]["dashes"] == 1 and _heads_of(b, "p003")[1] == "חודש השמחה - משנכנס אדר"
    got = heads.undo_drop(Library(b.root.parent).get("heads"), r["undo"])
    assert got["exact"] and {k: _lay(b, k) for k in before} == before and _tr(b, "p003") == tr0
    assert gold.settled(b) == [] and jobs.restore_fixes(b) == 0
    assert heads.undo_list(b) == []
    assert heads.undo_drop(b, r["undo"])["back"] == 0                    # a second undo finds nothing


def test_a_sign_can_be_kept_for_the_pages_read_later(tmp_path):
    b = _signs_book(tmp_path)
    heads.answer_forms(b, heads.twins(b)[0])
    b = Library(b.root.parent).get("heads")
    assert heads.never_drop(b, ["₪", "-"]) == ["₪", "-"]
    b = Library(b.root.parent).get("heads")
    assert heads.sign_answers(b) == {"₪": False, "-": False}
    assert len(heads.dropped_boxes(b)) == 2                            # the boxes dropped already stay dropped
    assert heads.never_drop(b, ["₪"]) == []


def test_window_offers_undo_after_dropping_boxes(tmp_path, monkeypatch):
    b = _signs_book(tmp_path, pictures=(3, 5))
    before = _lay(b, "p005")
    lib = Library(b.root.parent)
    w, qapp = _window(tmp_path, monkeypatch, lib)
    try:
        w.show_rescan(w.book())
        row = next(i for i, e in enumerate(w._rows) if e["action"] == "twin")
        w.rescan_table.selectRow(row)
        w.twin_ask(ask=lambda t: (None, []))
        assert not w.undo_row.isHidden()
        assert w.undo_lbl.text() == "2 boxes of one sign dropped from the running heads of 2 pages."
        assert _heads_of(b, "p005") == [PN, "א"]
        w.b_undo.click()
        now = _lay(b, "p005")
        assert w.undo_row.isHidden() and all(now[k] == before[k] for k in before)
        assert "Undone: 2 boxes put back" in w.log.toPlainText()
        # never drop a sign, from the dropped-box window
        w.rescan_table.selectRow(next(i for i, e in enumerate(w._rows) if e["action"] == "twin"))
        w.twin_ask(ask=lambda t: (None, []))
        from preserved_translations.desktop import book_menu as M
        from preserved_translations.desktop.ask_dialogs import DroppedHeadsDialog
        dlg = M.ReadersDialog(w.book(), w)
        pick = DroppedHeadsDialog(w.book(), heads.dropped_boxes(w.book()), dlg)
        assert sorted(pick.sign_ticks) == ["-", "₪"] and not pick.b_back.isEnabled()
        pick.sign_ticks["₪"].setChecked(True)
        assert pick.b_back.text() == "Never drop the ticked sign" and pick.b_back.isEnabled()
        monkeypatch.setattr(DroppedHeadsDialog, "exec", lambda self: (self.sign_ticks["₪"].setChecked(True),
                                                                      self.back(), self.result())[-1])
        dlg.bring_back()
        assert heads.sign_answers(w.book())["₪"] is False
        assert "Not dropped on the pages read from now on: “₪”" in w.log.toPlainText()
    finally:
        w.close()
        qapp.processEvents()


def test_chat_tool_keeps_a_sign(tmp_path):
    pytest.importorskip("mcp")
    from preserved_translations import mcp_server
    from .test_mcp_tools import caller
    b = _signs_book(tmp_path)
    call = caller(mcp_server.build(Library(b.root.parent)))
    heads.answer_forms(b, heads.twins(b)[0])
    assert call("dropped_head_boxes", book_id="heads", never_drop=["₪"]) == \
        "Not dropped on the pages read from now on: ₪."
    assert heads.sign_answers(Library(b.root.parent).get("heads"))["₪"] is False
    assert call("dropped_head_boxes", book_id="heads", never_drop=["₪"]) == "Those signs were not dropped already."


# --- round 15: a sign that spans a head's place is the head misread ---------------------------------------------
def _wide_book(tmp_path, translated=()):
    """14 pages with two heads: the book's name at 300..500 and the part's at 550..900."""
    b = _book(tmp_path, [PN] * 14, translated=translated)
    for n in range(1, 15):
        _boxes(b, f"p{n:03d}", [(PN, 300, 500), (SH, 550, 900)], translated=n in translated)
    return b


def test_a_sign_as_wide_as_the_head_is_asked_about_as_the_head(tmp_path):
    b = _wide_book(tmp_path, translated=(5, 9))
    _boxes(b, "p009", [("שׁ", 330, 420), (SH, 550, 900)], translated=True)   # "פניני שמחה" read as one letter (p569)
    _boxes(b, "p011", [("₪", 330, 345), (SH, 550, 900)])               # a narrow sign where the head stands: a sign
    (q,) = heads.twins(b)
    assert q["kind"] == "whole" and q["head"] == PN
    assert [(f["read"], f["how"], [p[0] for p in f["places"]]) for f in q["forms"]] == [("שׁ", "sign", ["p009"])]
    r = heads.answer_forms(b, q)
    assert r["translated"] == 1 and _heads_of(b, "p009") == [PN, SH]
    assert _tr(b, "p009")["h1"] == f"EN[{PN}]"                         # the head's translation from the pages around
    b = Library(b.root.parent).get("heads")
    (q,) = heads.twins(b)                                              # then the signs: p011's narrow one
    assert q["kind"] == "signs" and [p[0] for f in q["forms"] for p in f["places"]] == ["p011"]


def test_a_wide_sign_left_as_it_is_may_be_dropped_and_waits_on_later_pages(tmp_path):
    b = _wide_book(tmp_path)
    _boxes(b, "p009", [("₪", 330, 420), (SH, 550, 900)])
    (q,) = heads.twins(b)
    heads.answer_forms(b, q, [], [q["forms"][0]["id"]])               # "something else stands there"
    b = Library(b.root.parent).get("heads")
    (q,) = heads.twins(b)
    assert q["kind"] == "signs" and [p[0] for f in q["forms"] for p in f["places"]] == ["p009"]
    heads.answer_forms(b, q)
    assert _heads_of(b, "p009") == [SH]
    # a page read later with a wide sign not asked about yet: the sign's "drop" waits; it is asked about as the head
    b = Library(b.root.parent).get("heads")
    _boxes(b, "p012", [("-.", 320, 440), (SH, 550, 900)])
    b.save_info(head_signs={**heads.sign_answers(b), "-.": True})
    heads.apply_answers(Library(b.root.parent).get("heads"))
    assert _heads_of(b, "p012") == ["-.", SH]
    (q,) = heads.twins(Library(b.root.parent).get("heads"))
    assert q["kind"] == "whole" and q["forms"][0]["places"][0][0] == "p012"
    assert heads.find_signs(b.work, skip={("p012", "h1")}) is None
    _boxes(b, "p013", [("-.", 320, 330), (SH, 550, 900)])            # a narrow one is dropped without asking
    heads.apply_answers(Library(b.root.parent).get("heads"))
    assert _heads_of(b, "p013") == [SH] and _heads_of(b, "p012") == ["-.", SH]


def test_a_sign_below_the_head_line_or_on_a_page_with_the_head_stays_a_sign(tmp_path):
    b = _wide_book(tmp_path)
    _boxes(b, "p009", [(PN, 300, 500), ("₪", 330, 420), (SH, 550, 900)])     # the page has its head
    _boxes(b, "p011", [("₪", 330, 420), (SH, 550, 900)])
    lay = _lay(b, "p011")
    lay["segments"][-2]["bbox"] = [330, 90, 420, 110]                  # under the head's line
    (b.work / "layout" / "p011.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    assert [w for w in heads.find_whole(b.work) if any(f["how"] == "sign" for f in w["forms"])] == []
    (q,) = heads.twins(b)
    assert q["kind"] == "signs" and sorted(p[0] for f in q["forms"] for p in f["places"]) == ["p009", "p011"]


# --- round 15: undo for every head answer ------------------------------------------------------------------------
def _files(b):
    """Every layout, translation and picture of the book, and the notes, as bytes."""
    w = b.work
    return {str(f.relative_to(w)): f.read_bytes() for d in ("layout", "translations", "out") for f in (w / d).glob("*")
            if f.is_file()} | {n: (w / n).read_bytes() for n in heads.NOTES if (w / n).exists()}


def test_every_head_answer_can_be_taken_back_the_last_first(tmp_path):
    b = _book(tmp_path, [GOOD, BAD] * 7, translated=(2, 3))
    for n in (3, 5, 7):
        _boxes(b, f"p{n:03d}", [("פניני", 420, 500), ("שמחה", 300, 400)], translated=n == 3)
    for n in (1, 2, 4, 6, 8, 9, 10, 11, 12, 13, 14):
        _boxes(b, f"p{n:03d}", [(PN, 300, 500), (GOOD if n % 2 else BAD, 600, 900)], translated=n == 2)
    start, info0 = _files(b), {k: v for k, v in b.info.items()}
    (t,) = [x for x in heads.twins(b) if not x.get("kind")]
    r1 = heads.answer(b, t, "שער")
    assert r1["undo"]["token"] and _heads_of(b, "p002")[1] == GOOD
    after1 = _files(b)
    b = Library(b.root.parent).get("heads")
    (w,) = heads.twins(b)
    r2 = heads.answer_forms(b, w)
    assert _heads_of(b, "p003")[0] == PN
    kept = heads.undo_list(b)
    assert [k["token"] for k in kept] == [r2["undo"]["token"], r1["undo"]["token"]]
    assert kept[0]["what"].startswith(f"“{PN}” put into the running head of 3 pages") and kept[0]["pages"] == 3
    assert heads.undo_answer(b, r1["undo"]["token"])["error"].startswith("Only the last answer")
    got = heads.undo_answer(Library(b.root.parent).get("heads"))
    assert got["exact"] and got["pages"] == ["p003", "p005", "p007"] and _files(b) == after1
    assert heads.said_undo(got) == "Undone: the answer is taken back; 3 pages as before it. The question is asked again."
    b = Library(b.root.parent).get("heads")
    assert "head_whole" not in b.info and [x.get("kind") for x in heads.twins(b)] == ["whole"]
    got = heads.undo_answer(b)                                      # the answer before it: exact still
    assert got["exact"] and _files(b) == start and Library(b.root.parent).get("heads").info == info0
    assert heads.undo_list(b) == [] and heads.undo_answer(b) == {
        "error": "No answer on the running heads is kept to take back."}
    assert [x.get("kind") for x in heads.twins(b)][:1] == [None]   # asked again from the start


def test_an_answer_whose_pages_changed_since_is_not_taken_back(tmp_path):
    b = _book(tmp_path, [GOOD, BAD] * 5)
    r = heads.answer(b, heads.twins(b)[0], "שער")
    lp = b.work / "layout" / "p002.json"
    lp.write_text(lp.read_text(encoding="utf-8").replace("גוף הדף", "גוף אחר"), encoding="utf-8")
    got = heads.undo_answer(Library(b.root.parent).get("heads"), r["undo"]["token"])
    assert "can no longer be taken back" in got["error"] and heads.undo_list(b) == []
    assert _head(b, "p002") == GOOD and Library(b.root.parent).get("heads").info["head_twins"]


def test_only_the_last_answers_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(heads, "UNDO_KEEP", 2)
    b = _book(tmp_path, [GOOD, BAD] * 5)
    toks = []
    for _ in range(3):
        b = Library(b.root.parent).get("heads")
        toks.append(heads.answer(b, heads.twins(b)[0], "")["undo"]["token"])     # "both are printed"
        b.save_info(head_twins={})                                               # asked again
    assert [k["token"] for k in heads.undo_list(b)] == toks[:0:-1]
    assert sorted(x.name for x in heads._undo_dir(b.work).iterdir()) == sorted(toks[1:])


def test_window_and_chat_take_back_a_head_answer(tmp_path, monkeypatch):
    b = _book(tmp_path, [GOOD, BAD] * 7, pictures=(1, 2))
    for n in (3, 5, 7):
        _boxes(b, f"p{n:03d}", [("פניני", 420, 500), ("שמחה", 300, 400)])
    for n in (1, 2, 4, 6, 8, 9, 10, 11, 12, 13, 14):
        _boxes(b, f"p{n:03d}", [(PN, 300, 500), (GOOD if n % 2 else BAD, 600, 900)])
    start = _files(b)
    lib = Library(b.root.parent)
    monkeypatch.setattr(jobs, "rescan_report", lambda book: {"rescan": [], "unclear_words": []})
    w, qapp = _window(tmp_path, monkeypatch, lib)
    twin_row = lambda: next(i for i, r in enumerate(w._rows) if r["action"] == "twin")     # noqa: E731
    try:
        w.rescan_table.selectRow(twin_row())
        assert w.b_head_undo.isHidden()                              # nothing answered yet
        w.twin_ask(ask=lambda t: "שער")
        assert not w.undo_row.isHidden() and w.undo_lbl.text().startswith("Last answer: “שער” put into the running head of 7 pages")
        w.b_undo.click()                                             # the line above the messages
        assert _files(b) == start and "Undone: the answer is taken back" in w.log.toPlainText()
        assert w.undo_row.isHidden()
        w.rescan_table.selectRow(twin_row())
        w.twin_ask(ask=lambda t: "שער")
        w.offer_undo(None)                                           # "Keep it": the line goes, the answer stays kept
        w.rescan_table.selectRow(twin_row())                         # the question left: its row offers the undo
        assert w._rows[twin_row()]["twin"]["kind"] == "whole"
        assert not w.b_head_undo.isHidden() and "7 pages" in w.b_head_undo.toolTip()
        w.b_head_undo.click()
        assert _files(b) == start and not w._rows[twin_row()]["twin"].get("kind")
        w.rescan_table.selectRow(twin_row())
        assert w.b_head_undo.isHidden()
        w.twin_ask(ask=lambda t: "שער")
    finally:
        w.close()
        qapp.processEvents()
    pytest.importorskip("mcp")
    from preserved_translations import mcp_server
    from .test_mcp_tools import caller
    call = caller(mcp_server.build(Library(b.root.parent)))
    assert call("answer_head_twin", book_id="heads", undo=True).startswith("Undone: the answer is taken back; 7 pages")
    assert _files(b) == start
    assert call("answer_head_twin", book_id="heads", undo=True) == "No answer on the running heads is kept to take back."
