"""The chat-app (MCP) tools for what the desktop app can do: names and terms,
the word list, paragraphs to look at, a page again, settings, editions and
backup. In-process (no OCR needed), then one walk from import to the facing
PDF through the tools only."""
import asyncio
import json

import pytest

from preserved_translations import jobs, terms
from preserved_translations.library import Library
from preserved_translations.prompt import DEFAULT_CONVENTIONS

from .conftest import needs_tesseract
from .test_translate_chunks import make_work, para

pytest.importorskip("mcp")
from preserved_translations import mcp_server  # noqa: E402


def caller(server):
    def call(name, **args):
        res = asyncio.run(server.call_tool(name, args))
        if isinstance(res, tuple):                 # mcp 1.x: (content, structured)
            res = res[0]
        content = getattr(res, "content", res)
        assert not getattr(res, "is_error", getattr(res, "isError", False)), content
        return content[0].text
    return call


@pytest.fixture
def chat(tmp_path):
    lib = Library(tmp_path / "library")
    root = lib.root / "test-book"
    make_work(root / "work", [[para(1, 300)], [para(i, 300) for i in range(1, 4)], [para(4, 300)]])
    (root / "work" / "book.json").write_text(json.dumps({"title": "t", "conventions": dict(DEFAULT_CONVENTIONS)}),
                                             encoding="utf-8")
    (root / "book.json").write_text(json.dumps({"title": "Sefer for the test", "language": "he"}), encoding="utf-8")
    return caller(mcp_server.build(lib)), lib.get("test-book"), lib


def tool_names(server):
    return {t.name for t in asyncio.run(server.list_tools())}


def test_tool_list_local_and_remote(tmp_path):
    lib = Library(tmp_path / "lib")
    local, remote = tool_names(mcp_server.build(lib)), tool_names(mcp_server.build(lib, remote=True))
    new = {"names_and_terms", "set_names_and_terms", "word_list", "set_word", "paragraphs_to_look_at",
           "paragraph_is_fine", "translate_page_again", "unclear_spots", "set_spot_text", "set_book",
           "make_outputs", "backup_book", "words_to_look_at", "change_word", "readers_record", "check_settled_word",
           "update_book", "head_twins", "answer_head_twin"}
    assert new <= local and new <= remote
    # a remote caller gets no tool that reads a path on this computer
    assert local - remote == {"import_book", "replace_page", "add_pages", "restore_backup", "find_page_pictures"}
    # descriptions stay short enough for chat apps (they cut long ones)
    for t in asyncio.run(mcp_server.build(lib).list_tools()):
        assert t.description and len(t.description) < 700, t.name
    prompts = asyncio.run(mcp_server.build(lib).list_prompts())
    assert [p.name for p in prompts] == ["translate_a_book"]
    assert "names_and_terms" in mcp_server.PROMPT and "make_outputs" in mcp_server.GUIDE


def test_names_and_terms(chat):
    call, b, _ = chat
    got = json.loads(call("names_and_terms", book_id=b.id))
    assert got["applies"] and got["choices"]["divine_name"]["now"] == "hashem"
    assert set(got["choices"]["pronunciation"]["can_be"]) == {"sephardi", "ashkenazi"}
    out = call("set_names_and_terms", book_id=b.id,
               choices={"divine_name": "G-d", "Pronunciation": "ashkenazi", "house": "Rebbe, not Rabbi", "references": ""})
    assert out.startswith("Saved.")
    conv = jobs.book_conventions(b)
    assert (conv["divine_name"], conv["pronunciation"], conv["house"]) == ("g-d", "ashkenazi", "Rebbe, not Rabbi")
    assert "references" not in conv and conv["names"] == "hebrew"
    assert call("set_names_and_terms", book_id=b.id, choices={"names": "x" * 500}).startswith("Not saved")
    assert jobs.book_conventions(b) == conv


def test_word_list(chat):
    call, b, _ = chat
    assert json.loads(call("word_list", book_id=b.id))["words"] == 0
    assert call("set_word", book_id=b.id, source="משה", target="Moshe").startswith("Added")
    assert call("set_word", book_id=b.id, source="בית המקדש", target="the Temple", note="not Beit HaMikdash")
    assert call("set_word", book_id=b.id, source="משה", target="Moshe Rabbeinu").startswith("Changed")
    got = json.loads(call("word_list", book_id=b.id, find="temple"))
    assert (got["words"], got["shown"]) == (2, 1) and got["list"][0]["source"] == "בית המקדש"
    assert call("set_word", book_id=b.id, source="משה") == "Removed."
    assert "not in the word list" in call("set_word", book_id=b.id, source="משה")
    assert [t["target"] for t in terms.list_terms(b)] == ["the Temple"]


def _translate(call, b, text="Translated."):
    n = 0
    while True:
        t = call("get_next_page", book_id=b.id)
        if t.startswith("All pages"):
            return n
        page = t.split("Page ", 1)[1].split(" ", 1)[0]
        req = json.loads(t.split("USER:\n", 1)[1])
        ans = {"translations": {pp["id"]: text for pp in req["paragraphs"] if not pp.get("keep")}, "terms": []}
        assert call("save_page", book_id=b.id, page=page, answer=json.dumps(ans)).startswith("Saved")
        n += 1


def test_look_at_dismiss_and_page_again(chat):
    call, b, _ = chat
    assert call("paragraphs_to_look_at", book_id=b.id) == "No paragraphs to look at."
    assert _translate(call, b, "Short.") >= 3           # far shorter than the original: the free check doubts it
    rows = json.loads(call("paragraphs_to_look_at", book_id=b.id))
    stems = sorted(p.stem for p in (b.work / "layout").glob("*.json"))
    assert rows and rows[0]["page"] == stems[0] and rows[0]["source"] and rows[0]["translation"] == "Short."
    assert rows[0]["why"] and len(rows) == len(jobs.flag_rows(b))
    # the page again: its translation is set aside and the page is handed out anew
    page = rows[0]["page"]
    assert "set aside" in call("translate_page_again", book_id=b.id, page=page)
    assert (b.work / "audit" / "earlier" / f"{page}.json").exists()
    assert f"Page {page}" in call("get_next_page", book_id=b.id)
    assert _translate(call, b, "Paragraph 1 2 3 4, translated again. " * 12) >= 1
    assert "translated again." in (b.work / "translations" / f"{page}.json").read_text("utf-8")
    assert call("translate_page_again", book_id=b.id, page="../x").startswith("No page")
    left = json.loads(call("paragraphs_to_look_at", book_id=b.id))
    assert left and all(r["page"] != page for r in left)
    row = left[-1]
    assert "Taken off" in call("paragraph_is_fine", book_id=b.id, page=row["page"], paragraph=row["paragraph"])
    assert "not on the list" in call("paragraph_is_fine", book_id=b.id, page=row["page"], paragraph=row["paragraph"])
    assert len(json.loads(call("paragraphs_to_look_at", book_id=b.id)) if len(left) > 1 else []) == len(left) - 1


def test_set_book_and_backup(chat, tmp_path):
    from preserved_translations import backup
    call, b, lib = chat
    got = json.loads(call("set_book", book_id=b.id))
    assert got["into"] == "English" and "general" in got["styles"] and "auto" in got["scripts"]
    assert "No such type" in call("set_book", book_id=b.id, style="nope")
    got = json.loads(call("set_book", book_id=b.id, notes="Chassidic talks on the parsha", script="rashi"))
    assert got["notes"].startswith("Chassidic") and b.info["script"] == "rashi" and "desktop app" in got["note"]
    call("set_word", book_id=b.id, source="משה", target="Moshe")
    out = call("backup_book", book_id=b.id, pictures=False)
    zp = out.split("Wrote ", 1)[1]
    assert backup.is_backup(zp) and str(lib.root / "_backups") in zp
    assert "already in the library" in call("restore_backup", path=zp)
    call("set_word", book_id=b.id, source="משה", target="Moses")
    res = json.loads(call("restore_backup", path=zp, if_exists="replace"))
    assert res["replaced"] and res["kept_copy"] and terms.list_terms(b)[0]["target"] == "Moshe"
    assert json.loads(call("restore_backup", path=zp, if_exists="copy"))["book"]["id"] != b.id
    assert call("restore_backup", path=str(tmp_path / "none.zip")).startswith("Not brought back")
    assert "Kinds:" in call("make_outputs", book_id=b.id, kinds=["poster"])


@needs_tesseract
def test_walk_from_import_to_facing_pdf(tmp_path, package):
    """Item 16's walk: a book from import to the facing edition through the tools only."""
    lib = Library(tmp_path / "lib")
    call = caller(mcp_server.build(lib))
    book = json.loads(call("import_book", path=str(package)))
    first = call("read_pages", book_id=book["id"], pages=1)
    assert first.startswith("Read 1 of 2 pages; 1 left")
    assert call("read_pages", book_id=book["id"], pages=1).startswith("No page is left")
    b = lib.get(book["id"])
    assert call("unclear_spots", book_id=b.id) == "No unclear spots." or "ocr_read" in call("unclear_spots", book_id=b.id)
    assert "No such unclear spot" in call("set_spot_text", book_id=b.id, page_key="p001", spot="zz", text="x")
    assert _translate(call, b, "שלום עולם") == 2
    made = json.loads(call("make_outputs", book_id=b.id, kinds=["pdf", "facing", "facing_flow", "rebuild", "flow", "website"]))
    assert not made.get("problems"), made
    from pathlib import Path
    for kind in ("pdf", "facing", "facing_flow", "rebuild", "flow", "website"):
        assert made["made"][kind] and all(Path(p).exists() for p in made["made"][kind]), kind
    assert made["made"]["facing"][0].endswith("-facing.pdf")
    assert made["made"]["facing_flow"][0].endswith("-facing-reading.pdf")
    assert any(p.endswith("-flowing.pdf") for p in made["made"]["flow"])


def test_words_to_look_at_and_change_word(chat):
    from .test_book_menu import _translated_with_a_word_written_two_ways
    call, b, _ = chat
    assert call("words_to_look_at", book_id=b.id) == "No words to look at."
    _translated_with_a_word_written_two_ways(b)
    row = json.loads(call("word_list", book_id=b.id, find="paragraph"))["list"][0]
    assert (row["uses"], row["kept"]) == (5, 1) and row["also_written"] == [{"target": "section", "times": 3}]
    look = json.loads(call("words_to_look_at", book_id=b.id))
    assert look[0]["source"] == "פסקה" and look[0]["suggest"] == "section"
    assert look[0]["cost"] == {"replaced_at_once": 1, "to_translate_again": 1, "requests_about": 1}
    assert "not in the word list" in call("change_word", book_id=b.id, source="אין", target="x")
    res = json.loads(call("change_word", book_id=b.id, source="פסקה", target="section"))
    assert res["was"] == "paragraph" and res["replaced"]["places"] == 1
    assert res["to_translate_again"] == [{"page": "page_002", "para": "p2"}]
    assert "section" in (b.work / "translations" / "page_001.paras.json").read_text("utf-8")


def test_readers_record_and_check_settled_word(tmp_path, package, monkeypatch):
    from preserved_translations import gold, spots
    from .test_words import _book_with_words, _fake_readers, _seg
    b = _book_with_words(tmp_path, package, bad=((3, 2, "enlered", 9), (6, 1, "priests", 18)))
    jobs.check_pages(b, quiet=True)
    call = caller(mcp_server.build(Library(tmp_path / "lib")))
    got = json.loads(call("readers_record", book_id=b.id))
    assert got["to_check"] == 0 and "No record yet" in got["lines"][0]
    _fake_readers(monkeypatch, {"heocr": {"enlered": ("entered", True), "priests": ("priests", False)}})
    spots.resolve_words(b, ["heocr"])
    got = json.loads(call("readers_record", book_id=b.id))
    assert got["to_check"] == 2 and {s["settled_as"] for s in got["sample"]} == {"entered", "priests"}
    s = next(x for x in got["sample"] if x["settled_as"] == "entered")
    assert s["ocr_read"] == "enlered" and "[[entered]]" in s["in_line"]
    args = {k: s[k] for k in ("page_key", "spot", "line", "word")}
    assert call("check_settled_word", book_id=b.id, **args) == "Noted as right."
    assert "No such settled word" in call("check_settled_word", book_id=b.id, **args)
    s = json.loads(call("readers_record", book_id=b.id))["sample"][0]
    assert call("check_settled_word", book_id=b.id, text="prlests",
                **{k: s[k] for k in ("page_key", "spot", "line", "word")}).startswith("Saved")
    assert "prlests" in _seg(b, "s6")["text"]
    assert gold.scores(b.work)["rules"] == {"changed": {"n": 1, "right": 1}, "same-known": {"n": 1, "right": 0}}
    assert json.loads(call("readers_record", book_id=b.id))["to_check"] == 0


def test_settled_spots_through_the_chat_tools(chat):
    from preserved_translations import gold
    call, b, _ = chat
    lp = b.work / "layout" / "page_001.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    lay["segments"][0].update(bbox=[100, 20, 600, 60], role="head", text="פניני שטחה")
    lp.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    jobs.set_spot_text(b, "page_001", "s1", "פניני שמחה", "auto: second reader", extra={"rule": "heads"})
    got = json.loads(call("readers_record", book_id=b.id))
    assert got["to_check"] == 1
    assert got["sample"] == [{"page_key": "page_001", "spot": "s1", "line": -1, "word": -1,
                              "settled_as": "פניני שמחה", "ocr_read": "פניני שטחה", "in_line": "פניני שמחה"}]
    assert call("check_settled_word", book_id=b.id, page_key="page_001", spot="s1", line=-1, word=-1) == "Noted as right."
    assert gold.scores(b.work)["rules"] == {"heads": {"n": 1, "right": 1}}
    assert json.loads(call("readers_record", book_id=b.id))["to_check"] == 0


def test_series_set_through_the_chat_tool(chat):
    call, b, _ = chat
    assert json.loads(call("set_book", book_id=b.id, series=" Mossad   Press "))["series"] == "Mossad Press"
    assert b.info["series"] == "Mossad Press"
    assert json.loads(call("set_book", book_id=b.id))["series"] == "Mossad Press"
    assert json.loads(call("set_book", book_id=b.id, series="-"))["series"] == ""


def test_head_twins_through_the_chat_tools(tmp_path):
    from .test_heads import BAD, GOOD, _book, _head
    b = _book(tmp_path, [GOOD, BAD] * 5, translated=(1, 2))
    lib = Library(b.root.parent)
    call = caller(mcp_server.build(lib))
    (t,) = json.loads(call("head_twins", book_id=b.id))
    assert t["twin"] == "שעד|שער" and [(w["word"], w["pages"]) for w in t["words"]] == [("שעד", 5), ("שער", 5)]
    assert "must be one of" in call("answer_head_twin", book_id=b.id, twin=t["twin"], printed="שלום")
    assert "No such entry" in call("answer_head_twin", book_id=b.id, twin="x|y", printed="x")
    said = call("answer_head_twin", book_id=b.id, twin=t["twin"], printed="שער")
    assert "5 pages" in said and "1 translated page got" in said
    assert _head(b, "p002") == GOOD and (b.work / "translations" / "p002.json").exists()
    assert call("head_twins", book_id=b.id) == "No running head is read two ways."


def test_head_likes_and_pieces_through_the_chat_tools(tmp_path):
    from .test_heads import _book, _boxes, _head, _heads_of, PN
    texts = [PN] * 12 + ["פניני שכוחה", PN, PN, "פניני שממחה", PN, PN, None, PN, PN]
    b = _book(tmp_path, texts)
    _boxes(b, "p019", [("פניני", 420, 500), ("שמחה", 300, 400)])
    call = caller(mcp_server.build(Library(b.root.parent)))
    t, w = json.loads(call("head_twins", book_id=b.id))             # a word with readings like it; a head in pieces
    assert w["whole_head"] == PN
    assert [w["word"] for w in t["words"]] == ["שמחה"] and "word_list_prefers" not in t
    assert [(w["word"], w["pages"]) for w in t["read_like_it"]] == [("שכוחה", 1), ("שממחה", 1)]
    assert "same_word" in call("answer_head_twin", book_id=b.id, twin=t["twin"], printed="שמחה")
    assert "not among" in call("answer_head_twin", book_id=b.id, twin=t["twin"], printed="שמחה", same_word=["שלום"])
    said = call("answer_head_twin", book_id=b.id, twin=t["twin"], printed="שמחה", same_word=["שכוחה"],
                other_heads=["שממחה"])
    assert "1 page" in said and _head(b, "p013") == PN and _head(b, "p016") == "פניני שממחה"
    (t,) = json.loads(call("head_twins", book_id=b.id))             # the head in pieces is left
    assert t["whole_head"] == PN and t["pages"] == 1
    assert t["read_as"] == [{"form": "פניני | שמחה", "how": "split", "pages": 1, "first_page": "p019"}]
    assert "take the forms" in call("answer_head_twin", book_id=b.id, twin=t["twin"], same_word=["x"])
    said = call("answer_head_twin", book_id=b.id, twin=t["twin"], same_word=["פניני | שמחה"])
    assert "1 page" in said and _heads_of(b, "p019") == [PN]
    assert call("head_twins", book_id=b.id) == "No running head is read two ways."


def test_word_groups_through_the_chat_tools(tmp_path, package):
    from .test_heads import BAD_WORDS
    from .test_words import _book_with_words, _seg
    b = _book_with_words(tmp_path, package, bad=BAD_WORDS)
    jobs.check_pages(b, quiet=True)
    call = caller(mcp_server.build(Library(tmp_path / "lib")))
    got = json.loads(call("unclear_spots", book_id=b.id))
    assert [w["ocr_read"] for w in got["words"]] == ["enlered", "frorn"]
    (g,) = got["word_groups"]
    assert g["ocr_read"] == "Tbe" and g["places"] == 3 and [x["reads"] for x in g["where"]] == ["Tbe", "(Tbe,", "Tbe"]
    assert all("[[" in x["in_line"] for x in g["where"])
    first, rest = g["where"][0], g["where"][1:]
    args = {k: first[k] for k in ("page_key", "spot", "line", "word")}
    places = [{k: x[k] for k in ("page_key", "spot", "line", "word")} for x in rest]
    assert "needs" in call("fix_unclear_word", book_id=b.id, text="The", places=[{"page_key": "x"}], **args)
    other = next(w for w in got["words"] if w["ocr_read"] == "frorn")       # a place of another word is refused
    assert "not “Tbe”" in call("fix_unclear_word", book_id=b.id, text="The", **args,
                               places=[{k: other[k] for k in ("page_key", "spot", "line", "word")}])
    said = call("fix_unclear_word", book_id=b.id, text="The", places=places + [{**places[0], "word": 99}], **args)
    assert said.startswith("Saved in 3 places") and "1 of the places are not on the list" in said
    assert _seg(b, "s2")["text"].startswith("(The, ")                       # each place keeps its signs
    got = json.loads(call("unclear_spots", book_id=b.id))
    assert "word_groups" not in got and len(got["words"]) == 2
    from preserved_translations import gold
    assert len(gold.entries(b.work)) == 3                                  # each place: the person's own answer


def test_signs_and_double_heads_through_the_chat_tools(tmp_path):
    from .test_heads import PN, SH, _boxes, _double_book, _heads_of
    b = _double_book(tmp_path)
    _boxes(b, "p002", [(SH, 520, 800), (PN, 300, 500), ("-", 950, 960)])
    call = caller(mcp_server.build(Library(tmp_path / "lib")))
    (t,) = json.loads(call("head_twins", book_id=b.id))
    (f,) = t["two_heads_in_one_box"]
    assert t["twin"] == "double" and f["form"] == f"{SH} {PN}" and f["heads"] == [SH, PN] and f["pages"] == 2
    assert "forms listed" in call("answer_head_twin", book_id=b.id, twin="double")
    assert "split into its two heads on 2 pages" in call("answer_head_twin", book_id=b.id, twin="double",
                                                         same_word=[f["form"]])
    assert _heads_of(b, "p004") == [SH, PN]
    (t,) = json.loads(call("head_twins", book_id=b.id))
    assert t["twin"] == "signs" and t["boxes_of_one_sign"] == [{"form": "-", "pages": 1, "first_page": "p002"}]
    assert "1 box of one sign dropped" in call("answer_head_twin", book_id=b.id, twin="signs", same_word=[" - "])
    assert _heads_of(b, "p002") == [SH, PN]
    assert call("head_twins", book_id=b.id) == "No running head is read two ways."


def test_right_as_read_for_every_place_stops_the_offer_through_chat(tmp_path, package):
    from preserved_translations import spots
    from .test_heads import _offers_book
    b = _offers_book(tmp_path, package)
    call = caller(mcp_server.build(Library(tmp_path / "lib")))
    (g,) = json.loads(call("unclear_spots", book_id=b.id))["word_groups"]
    first, rest = g["where"][0], g["where"][1:]
    args = {k: first[k] for k in ("page_key", "spot", "line", "word")}
    places = [{k: x[k] for k in ("page_key", "spot", "line", "word")} for x in rest]
    said = call("fix_unclear_word", book_id=b.id, text="pg", places=places[:1], **args)     # two of the four places
    assert said.startswith("Kept as read in 2 places") and "not offered" not in said
    assert spots.plain_words(Library(tmp_path / "lib").get(b.id)) == set()
    said = call("fix_unclear_word", book_id=b.id, text="pg", places=places[2:], **{**args, **places[1]})
    assert "“pg” is not offered with a quote mark again in this book" in said
