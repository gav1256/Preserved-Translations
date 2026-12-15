"""Single unclear words (the engine's "unclear_words"): listed after the
unclear spots, shown in their line, fixed one word at a time."""
import json

from PIL import Image, ImageDraw

from preserved_translations import jobs
from preserved_translations.library import Library

from .conftest import _font

LINE = "The priests entered from the east in the morning"


def _book_with_words(tmp_path, package, bad=((3, 2, "enlered", 9), (5, 6, "tbe", 12))):
    """One page of eight well-read lines; the words in BAD (line, word, as
    read, confidence) were read unsurely."""
    b = Library(tmp_path / "lib").import_path(package)
    lay = {"image": "p001.png", "size": [1240, 1754], "direction": "ltr", "gutter": None,
           "streams": [{"id": "0:0", "page": 0}], "source": "p001.png", "segments": []}
    im = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(im)
    f = _font(34)
    for i in range(1, 9):
        y = 100 + 70 * i
        toks = LINE.split()
        conf = [93] * len(toks)
        for li, wi, text, c in bad:
            if li == i:
                toks[wi], conf[wi] = text, c
        words, x = [], 150
        for t, c in zip(toks, conf):
            w = int(d.textlength(t, font=f))
            d.text((x, y), t, font=f, fill="black")
            words.append([t, x, x + w, c])
            x += w + 12
        text = " ".join(toks)
        lay["segments"].append({"id": f"s{i}", "kind": "text", "bbox": [150, y, x, y + 40], "text": text,
                                "stream": "0:0", "lines": [{"bbox": [150, y, x, y + 40], "text": text, "conf": 90,
                                                            "height": 40, "body": 18, "words": words}]})
    im.save(b.work / "pages" / "p001.png")
    (b.work / "layout").mkdir()
    (b.work / "layout" / "p001.json").write_text(json.dumps(lay), encoding="utf-8")
    (b.work / "translations").mkdir()
    (b.work / "translations" / "p001.json").write_text("{}", encoding="utf-8")
    return b


def _seg(b, sid):
    lay = json.loads((b.work / "layout" / "p001.json").read_text("utf-8"))
    return next(x for x in lay["segments"] if x["id"] == sid)


def test_words_are_rows_after_the_spots(tmp_path, package):
    b = _book_with_words(tmp_path, package)
    rep = jobs.check_pages(b, quiet=True)
    assert not [e for e in rep["rescan"] if e["action"] == "unclear"]        # no box is unclear as a whole
    rows = jobs.table_rows(b)
    words = [r for r in rows if r["action"] == "word"]
    assert [(w["seg"], w["word"], w["ocr"]) for w in words] == [("s3", 2, "enlered"), ("s5", 6, "tbe")]
    assert rows[-2:] == words                                                # after everything else
    page, image, reason = jobs.row_cells(words[0])
    assert "Unclear word" in reason and "enlered" in reason
    assert jobs.item_id(words[0]) != jobs.item_id(words[1])
    assert jobs.word_context(b, words[0]) == "The priests [[enlered]] from the east in"
    # the picture: the line around the word, the word boxed in red
    im = jobs.word_picture(b, words[0])
    assert im.width > 300 and 40 <= im.height <= 100
    assert any(r > 150 and g < 80 and bl < 80 for _, (r, g, bl) in im.getcolors(1 << 20))
    # a photo dropped on a word's row is not taken
    assert jobs.place_on_row(b, words[0], [tmp_path / "x.png"])["ok"] is False


def test_fix_one_word_and_right_as_read(tmp_path, package):
    b = _book_with_words(tmp_path, package)
    jobs.check_pages(b, quiet=True)
    w1, w2 = jobs.unclear_words(b)
    # "it is right": nothing changes, the page keeps its translation, the word is off the list
    assert jobs.fix_word(b, w2, w2["ocr"], "right as read")
    assert (b.work / "translations" / "p001.json").exists()
    assert [w["ocr"] for w in jobs.unclear_words(b)] == ["enlered"]
    # typed: only that word changes; the page is translated again
    assert jobs.fix_word(b, w1, "entered", "typed")
    sg = _seg(b, "s3")
    assert sg["text"] == LINE and sg["lines"][0]["word_fixes"][0]["was"] == "enlered"
    assert not (b.work / "translations" / "p001.json").exists()
    assert jobs.unclear_words(b) == []
    # a full check agrees: both stay settled
    rep = jobs.check_pages(b, quiet=True)
    assert rep["unclear_words"] == [] and jobs.unclear_words(b) == []
    # an entry from an old list (the word is no longer what it says) is refused
    assert jobs.fix_word(b, w1, "anything", "typed") is False
    assert _seg(b, "s3")["text"] == LINE


def test_word_fix_put_back_after_the_page_is_read_again(tmp_path, package):
    b = _book_with_words(tmp_path, package)
    first = (b.work / "layout" / "p001.json").read_text("utf-8")
    jobs.check_pages(b, quiet=True)
    w1 = jobs.unclear_words(b)[0]
    assert jobs.fix_word(b, w1, "entered", "typed")
    (b.work / "layout" / "p001.json").write_text(first, encoding="utf-8")      # the page read again: as OCR reads it
    rep = jobs.check_pages(b, quiet=True)                     # restore_fixes runs first
    assert _seg(b, "s3")["text"] == LINE
    assert [u["text"] for u in rep["unclear_words"]] == ["tbe"]
    # a new photo of the page: the fix is not put on it
    (b.work / "layout" / "p001.json").write_text(first, encoding="utf-8")
    Image.open(b.work / "pages" / "p001.png").rotate(0.3, fillcolor="white").save(b.work / "pages" / "p001.png")
    jobs.restore_fixes(b)
    assert "enlered" in _seg(b, "s3")["text"]


def test_many_words_show_the_least_sure(tmp_path, package, monkeypatch):
    b = _book_with_words(tmp_path, package, bad=((1, 0, "Tbe", 5), (2, 1, "prlests", 15), (3, 2, "enlered", 10)))
    jobs.check_pages(b, quiet=True)
    monkeypatch.setattr(jobs, "WORD_ROWS", 2)
    assert [w["ocr"] for w in jobs.unclear_words(b, limit=jobs.WORD_ROWS)] == ["Tbe", "enlered"]
    assert jobs.word_count(b) == 3


def test_window_shows_and_fixes_words(tmp_path, package, monkeypatch):
    import pytest
    pytest.importorskip("PySide6")
    try:
        from PySide6.QtWidgets import QApplication, QInputDialog
    except ImportError as e:  # no GL libraries on this machine
        pytest.skip(str(e))
    from preserved_translations.desktop import app as A, settings as S
    _ = QApplication.instance() or QApplication([])
    b = _book_with_words(tmp_path, package)
    jobs.check_pages(b, quiet=True)
    conf = tmp_path / "conf"
    conf.mkdir()
    (conf / "settings.json").write_text(json.dumps({"library": str(tmp_path / "lib"), "backend": "openai"}), encoding="utf-8")
    monkeypatch.setattr(S, "config_dir", lambda: conf)
    monkeypatch.setattr(S.Settings, "api_key", staticmethod(lambda name: ""))
    w = A.Main()
    try:
        w.list.setCurrentRow(0)
        rows = [r["action"] for r in w._rows]
        assert rows.count("word") == 2
        assert "Unclear words (2)" in w.rescan_lbl.text()
        w.rescan_table.selectRow(rows.index("word"))
        assert not w.b_word_ok.isHidden() and w.b_type.text() == "Type the word…" and w.b_replace.isHidden()
        assert not w.crop.isHidden() and w.crop.pixmap().width() > 200
        monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("entered", True))
        w.spot_type()
        assert _seg(b, "s3")["text"] == LINE
        assert [r["ocr"] for r in w._rows if r["action"] == "word"] == ["tbe"]
        w.word_ok()
        assert not [r for r in w._rows if r["action"] == "word"]
        assert _seg(b, "s5")["lines"][0]["word_fixes"][0]["by"] == "right as read"
    finally:
        w.vflat_timer.stop()
        w.close()


def test_chat_tools_list_and_fix_words(tmp_path, package):
    import pytest
    pytest.importorskip("mcp")
    from preserved_translations import mcp_server
    from .test_mcp_tools import caller
    b = _book_with_words(tmp_path, package)
    jobs.check_pages(b, quiet=True)
    call = caller(mcp_server.build(Library(tmp_path / "lib")))
    got = json.loads(call("unclear_spots", book_id=b.id))
    assert got["spots"] == [] and [w["ocr_read"] for w in got["words"]] == ["enlered", "tbe"]
    w = got["words"][0]
    assert w["in_line"] == "The priests [[enlered]] from the east in" and w["page_key"] == "p001"
    args = {k: w[k] for k in ("page_key", "spot", "line", "word")}
    assert call("fix_unclear_word", book_id=b.id, text="two words " * 9, **args).startswith("Not saved")
    assert call("fix_unclear_word", book_id=b.id, text="entered", **args).startswith("Saved")
    assert _seg(b, "s3")["text"] == LINE
    assert "No such unclear word" in call("fix_unclear_word", book_id=b.id, text="entered", **args)
    w = json.loads(call("unclear_spots", book_id=b.id))["words"][0]
    assert call("fix_unclear_word", book_id=b.id, text="tbe",
                **{k: w[k] for k in ("page_key", "spot", "line", "word")}) == "Kept as read."
    assert call("unclear_spots", book_id=b.id) == "No unclear spots."


def test_book_overview_in_one_call(tmp_path, package):
    import pytest
    pytest.importorskip("mcp")
    from preserved_translations import mcp_server
    from .test_mcp_tools import caller, tool_names
    lib = Library(tmp_path / "lib")
    b = _book_with_words(tmp_path, package)
    server = mcp_server.build(lib)
    assert "book_overview" in tool_names(server) and "book_overview" in tool_names(mcp_server.build(lib, remote=True))
    got = json.loads(caller(server)("book_overview", book_id=b.id))
    assert got["pages"] == 2 and got["read"] == 1 and got["translated"] == 1 and got["next"] == "read the pages"
    assert got["unclear_words"] == 2 and got["unclear_spots"] == 0 and got["from"] == "English"
    assert got["paragraphs_to_look_at"] == 0 and got["made"] == [] and isinstance(got["photos"], dict)
    (b.root / "test-book-translated.pdf").write_bytes(b"%PDF")
    assert jobs.book_overview(b)["made"] == ["test-book-translated.pdf"]
    # a book not read yet: no lists, the next step
    new = lib.import_path(package, title="Second") if "title" in lib.import_path.__code__.co_varnames else None
    if new is not None:
        o = jobs.book_overview(new)
        assert o["read"] == 0 and o["next"] == "read the pages" and "unclear_words" not in o


# --- words through the reader chain before the person is asked (spots.resolve_words) ----
def test_judge_word():
    from preserved_translations import spots
    lex = {"שהוא": 50, "שמחה": 80, "ברא": 40, "במחולות": 9}
    J = lambda ocr, rs: spots.judge_word(ocr, rs, lex, {})  # noqa: E731
    # a reader that is not Tesseract read the same letters: right as read (a known word; or it is sure)
    assert J("שמחה", [("heocr", "שמחה", False)]) == ("שמחה", "heocr")
    assert J("בחושבניה", [("heocr", "בחושבניה", True)]) == ("בחושבניה", "heocr")
    # not a known word and the reader is not sure: one more reader has to read it so
    assert J("בחושבניה", [("heocr", "בחושבניה", False)]) is None
    assert J("בחושבניה", [("heocr", "בחושבניה", False), ("engine", "בחושבניה", False)]) == ("בחושבניה", "heocr")
    # our own OCR again, or an AI model, is never the first reader
    assert J("שמחה", [("engine", "שמחה", False), ("ai", "שמחה", False)]) is None
    # changed only to a word the list knows, in place of one it does not know, by a sure reader or two
    assert J("שתוא", [("heocr", "שהוא", True)]) == ("שהוא", "heocr")
    assert J("שתוא", [("heocr", "שהוא", False)]) is None
    assert J("במתולות", [("heocr", "במחולות", False), ("engine", "במחולות", False)]) == ("במחולות", "heocr")
    assert J("בתושבניה,", [("heocr", "בחושבניה,", True)]) is None          # the list knows neither
    assert J("ברא", [("heocr", "שהוא", True)]) is None                      # both are words: the person
    # an AI model's own word is never written; it counts where a reader read the same letters
    assert J("שתוא", [("ai", "שהוא", False)]) is None
    assert J("שתוא", [("heocr", "שהוא", False), ("ai", "שהוא", False)]) == ("שהוא", "heocr")
    assert J("שתוא", [("heocr", "שתוא", False), ("ai", "שהוא", False)]) is None
    # the same letters: OCR's points stay; a sure reader's quote marks are taken
    assert J("וְהַהִכָּנְעוּת", [("heocr", "וְההִכָּנעוּת", True)]) == ("וְהַהִכָּנְעוּת", "heocr")
    assert J('"שמח', [("heocr", "'שמח", True)]) == ("'שמח", "heocr")
    assert J("וברש־י).", [("heocr", "וברש״י).", True)]) == ('וברש"י).', "heocr")
    assert J("לזיווג", [("heocr", "ל'זיווג", False), ("engine", "לזיווג", False)]) == ("לזיווג", "heocr")
    # two words for one: only ever a suggestion
    assert J("(דבריםז,", [("heocr", "(דברים ז,", True)]) is None


def test_word_at_lays_a_reading_beside_the_line():
    from preserved_translations import spots
    line = "אם השמחה\" הולכת בדרך".split()
    assert spots.word_in("אם ה״שמחה״ הולכת בדרך".split(), line, 1) == "ה״שמחה״"
    assert spots.word_in("אם השמהה הולכת בדרך".split(), line, 1) == "השמהה"          # held by both neighbours
    assert spots.word_in("אם הש מחה הולכת בדרך".split(), line, 1) is None             # split in two
    assert spots.split_at("אם הש מחה הולכת בדרך".split(), line, 1) == "הש מחה"
    assert spots.word_in("כל זה אחר לגמרי".split(), line, 1) is None                  # another line altogether
    assert spots.word_in("שמחה".split(), ["שמחה"], 0) == "שמחה"


def _fake_readers(monkeypatch, says):
    """says: {reader: {what OCR read: (its word, sure)}}"""
    from preserved_translations import spots
    asked = []

    def read(self, who, e):
        asked.append((who, e["ocr"]))
        got = says.get(who, {}).get(e["ocr"])
        return [(who, got[0], got[1])] if got else []
    monkeypatch.setattr(spots._WordReaders, "read", read)
    return asked


def test_readers_settle_words_before_the_person_is_asked(tmp_path, package, monkeypatch):
    from preserved_translations import spots
    b = _book_with_words(tmp_path, package, bad=((1, 0, "Tbe", 5), (3, 2, "enlered", 9), (5, 4, "tbe", 12),
                                                 (6, 1, "priests", 18)))
    jobs.check_pages(b, quiet=True)
    assert jobs.word_count(b) == 4
    asked = _fake_readers(monkeypatch, {
        "heocr": {"enlered": ("entered", True), "priests": ("priests", False), "tbe": ("the", False)},
        "engine": {"tbe": ("tke", False)},
        "ai": {"Tbe": ("The", False), "tbe": ("the", False)}})
    r = spots.resolve(b, ["heocr", "dicta", "engine"])          # no AI model turned on
    assert r["settled"] == 0 and r["words"] == {"settled": 2, "changed": 1, "left": 2, "by": {"heocr": 2}}
    assert _seg(b, "s3")["text"] == LINE and _seg(b, "s3")["lines"][0]["word_fixes"][0]["by"] == "auto: second reader"
    assert _seg(b, "s6")["lines"][0]["word_fixes"][0]["was"] == "priests"       # right as read
    assert not (b.work / "translations" / "p001.json").exists()
    assert ("ai", "Tbe") not in asked and ("heocr", "Tbe") in asked
    left = jobs.unclear_words(b)
    assert [w["ocr"] for w in left] == ["Tbe", "tbe"]
    assert spots.word_suggestions(b, left[0]) == []
    assert [(s["text"], s["by"]) for s in spots.word_suggestions(b, left[1])] == \
        [("the", "second reader"), ("tke", "our OCR, close up")]
    assert jobs.check_pages(b, quiet=True)["unclear_words"].__len__() == 2      # a full check agrees
    # with an AI model: its word counts where a reader read the same; alone it is a suggestion
    r = spots.resolve_words(b, ["heocr", "engine", "ai"], ai="anthropic")
    assert r["settled"] == 1 and r["left"] == 1 and "tbe" not in _seg(b, "s5")["text"]
    left = jobs.unclear_words(b)
    assert [w["ocr"] for w in left] == ["Tbe"] and _seg(b, "s1")["text"].startswith("Tbe ")
    assert [(s["text"], s["by"]) for s in spots.word_suggestions(b, left[0])] == [("The", "AI model")]


def test_real_word_readers_cut_the_word_with_its_neighbours(tmp_path, package, monkeypatch):
    """The crop a web reader or our OCR gets: the word and two words each
    side, nothing else of the page; its word is found among them."""
    from preserved_translations import spots
    b = _book_with_words(tmp_path, package)
    jobs.check_pages(b, quiet=True)
    w = jobs.unclear_words(b)[0]
    seen = {}

    def engine(crop, heb):
        with Image.open(crop) as im:
            seen["size"] = im.size
        return ["The priests entered from the", "priests enlered from"]
    monkeypatch.setattr(spots, "read_engine", engine)
    rd = spots._WordReaders(b, False, "", {})
    try:
        f, ctx, k = rd.crop(w)
        assert ctx == ["The", "priests", "enlered", "from", "the"] and k == 2
        assert rd.read("engine", w) == [("engine", "entered", False), ("engine", "enlered", False)]
        assert rd.read("heocr", w) == []                       # a book in Latin letters: not for the Hebrew reader
    finally:
        rd.close()
    assert seen["size"][0] < 600 and seen["size"][1] < 80


# --- "Fix 4 more like this" ------------------------------------------------------------
def test_same_words_get_the_same_answer(tmp_path, package):
    b = _book_with_words(tmp_path, package, bad=((1, 4, "tbe", 2), (3, 2, "enlered", 9), (4, 4, "tbe", 10),
                                                 (5, 4, "tbe", 15), (7, 4, "tbe", 19)))
    jobs.check_pages(b, quiet=True)
    ws = jobs.unclear_words(b)
    first = next(w for w in ws if w["ocr"] == "tbe")
    same = jobs.same_words(b, first)
    assert [(w["seg"], w["conf"]) for w in same] == [("s4", 10), ("s5", 15)]    # s7 was read far more surely
    assert jobs.same_words(b, next(w for w in ws if w["ocr"] == "enlered")) == []
    assert jobs.fix_words_like(b, first, "the", "typed", same) == (True, 2)
    for sid in ("s1", "s4", "s5"):
        assert _seg(b, sid)["text"] == LINE
    assert _seg(b, "s4")["lines"][0]["word_fixes"][0]["by"] == "typed, as on p001"
    assert [w["ocr"] for w in jobs.unclear_words(b)] == ["enlered", "tbe"]
    assert len(jobs.check_pages(b, quiet=True)["unclear_words"]) == 2


def test_window_offers_the_same_fix_for_words_read_alike(tmp_path, package, monkeypatch):
    import pytest
    pytest.importorskip("PySide6")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:  # no GL libraries on this machine
        pytest.skip(str(e))
    from preserved_translations import spots
    from preserved_translations.desktop import app as A, settings as S
    _ = QApplication.instance() or QApplication([])
    b = _book_with_words(tmp_path, package, bad=((1, 4, "tbe", 12), (4, 4, "tbe", 18), (5, 4, "tbe", 15)))
    jobs.check_pages(b, quiet=True)
    w0 = jobs.unclear_words(b)[0]
    sp = spots.load_suggestions(b.work)
    sp[jobs.item_id(w0)] = [{"text": "the", "by": "second reader", "ocr": "tbe"}]
    spots.suggestions_path(b.work).write_text(json.dumps(sp), encoding="utf-8")
    conf = tmp_path / "conf"
    conf.mkdir()
    (conf / "settings.json").write_text(json.dumps({"library": str(tmp_path / "lib"), "backend": "openai"}), encoding="utf-8")
    monkeypatch.setattr(S, "config_dir", lambda: conf)
    monkeypatch.setattr(S.Settings, "api_key", staticmethod(lambda name: ""))
    w = A.Main()
    try:
        w.list.setCurrentRow(0)
        row = [r["action"] for r in w._rows].index("word")
        assert "Other readers suggest: “the”" in w.rescan_table.item(row, 3).text()
        w.rescan_table.selectRow(row)
        # the three places are one row: looked at together, the reader's word already in the answer
        assert not w.b_ai.isHidden() and w.b_group.text() == "Look at the 3 places…" and w.b_word_use.isHidden()
        from preserved_translations.desktop.ask_dialogs import WordGroupDialog
        dlg = WordGroupDialog(w.book(), w._rows[row], w, suggestion="the")
        assert dlg.text.text() == "the" and dlg.b_fix.isEnabled() and dlg.b_fix.text() == "Put “the” in the 3 ticked"
        dlg.b_fix.click()
        w.group_ask(ask=lambda r: dlg.answer)
        assert not [r for r in w._rows if r["action"] == "word"]
        for sid in ("s1", "s4", "s5"):
            assert _seg(b, sid)["text"] == LINE
        assert w.b_word_use.isHidden()
    finally:
        w.vflat_timer.stop()
        w.close()


def test_chat_tools_fix_words_read_alike(tmp_path, package):
    import pytest
    pytest.importorskip("mcp")
    from preserved_translations import mcp_server
    from .test_mcp_tools import caller
    b = _book_with_words(tmp_path, package, bad=((1, 4, "tbe", 12), (4, 4, "tbe", 18)))
    jobs.check_pages(b, quiet=True)
    call = caller(mcp_server.build(Library(tmp_path / "lib")))
    got = json.loads(call("unclear_spots", book_id=b.id))
    (g,) = got["word_groups"]                    # read the same in two places: one entry, not two words
    assert got["words"] == [] and g["ocr_read"] == "tbe" and g["places"] == 2 and len(g["where"]) == 2
    args = {k: g["where"][0][k] for k in ("page_key", "spot", "line", "word")}
    said = call("fix_unclear_word", book_id=b.id, text="the", **args)      # one place only, as before
    assert said.startswith("Saved") and "1 more" in said and "also_same" in said
    w = json.loads(call("unclear_spots", book_id=b.id))["words"][0]
    assert w["same"] == 0


# --- unclear words boxed in the Learn page view -----------------------------------------
def test_learn_page_boxes_unclear_words_and_settles_them(tmp_path, package, monkeypatch):
    import pytest
    pytest.importorskip("PySide6")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:  # no GL libraries on this machine
        pytest.skip(str(e))
    from preserved_translations import spots
    from preserved_translations.desktop.learn_view import LearnWindow
    _ = QApplication.instance() or QApplication([])
    b = _book_with_words(tmp_path, package)
    jobs.check_pages(b, quiet=True)
    w1, w2 = jobs.unclear_words(b)
    sp = {jobs.item_id(w1): [{"text": "entered", "by": "second reader", "ocr": "enlered"}]}
    spots.suggestions_path(b.work).parent.mkdir(exist_ok=True)
    spots.suggestions_path(b.work).write_text(json.dumps(sp), encoding="utf-8")
    w = LearnWindow(b.work, b.title, "English", "Hebrew", None, "manual", library_book=b)
    try:
        w.pages.setCurrentIndex(w.pages.findData("p001"))
        assert len(w.page_view.marks) == 2 and "2 unclear words on this page" in w.unclear_lbl.text()
        r = w.page_view.marks[0].rect()                         # the box lies round the word on the page
        assert r.left() <= w1["bbox"][0] and r.right() >= w1["bbox"][2]
        assert w.word_choices(w1) == [("It is right: “enlered”", "enlered"), ("Use “entered” (second reader)", "entered")]
        assert w.word_choices(w2) == [("It is right: “tbe”", "tbe")]
        assert w.fix_mark(w1, "entered")                        # a suggestion picked from the menu
        assert _seg(b, "s3")["text"] == LINE and len(w.page_view.marks) == 1
        assert any(x.text == "entered" for x in w.page_view.words)      # the page's words follow
        assert w.fix_mark(w.unclear[0], "tbe")                  # right as read
        assert w.page_view.marks == [] and w.unclear_lbl.isHidden() and jobs.unclear_words(b) == []
        assert _seg(b, "s5")["lines"][0]["word_fixes"][0]["by"] == "right as read"
    finally:
        w.close()
    # without a library book (the website's reader, a work folder alone): no boxes, as before
    w = LearnWindow(b.work, b.title, "English", "Hebrew", None, "manual")
    try:
        assert w.page_view.marks == [] and w.unclear_lbl.isHidden()
    finally:
        w.close()
