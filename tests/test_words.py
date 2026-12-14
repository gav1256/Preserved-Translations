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
    (b.work / "layout" / "p001.json").write_text(json.dumps(lay))
    (b.work / "translations").mkdir()
    (b.work / "translations" / "p001.json").write_text("{}")
    return b


def _seg(b, sid):
    lay = json.loads((b.work / "layout" / "p001.json").read_text())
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
    first = (b.work / "layout" / "p001.json").read_text()
    jobs.check_pages(b, quiet=True)
    w1 = jobs.unclear_words(b)[0]
    assert jobs.fix_word(b, w1, "entered", "typed")
    (b.work / "layout" / "p001.json").write_text(first)      # the page read again: as OCR reads it
    rep = jobs.check_pages(b, quiet=True)                     # restore_fixes runs first
    assert _seg(b, "s3")["text"] == LINE
    assert [u["text"] for u in rep["unclear_words"]] == ["tbe"]
    # a new photo of the page: the fix is not put on it
    (b.work / "layout" / "p001.json").write_text(first)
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
    (conf / "settings.json").write_text(json.dumps({"library": str(tmp_path / "lib"), "backend": "openai"}))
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
