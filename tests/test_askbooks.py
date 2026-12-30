"""Ask your books: the search over every book's paragraphs (Hebrew prefixes,
English through translations), the answer with its citations, the kept chat,
the chat-app tools and the app's window (offscreen Qt)."""
import json
import os

import pytest

from preserved_translations import askbooks as A
from preserved_translations import jobs
from preserved_translations.library import Library

from .test_translate_chunks import make_work

PAGES = [
    ["הלכות שבת", "ובשבת אסור להדליק נר בבית", "מצוה לאכול שלש סעודות"],
    ["הלכות פסח", "בפסח אוכלים מצה בלילה הראשון", "ואסור חמץ כל שבעת הימים"],
]
TRANS = [
    {"s2": "On Shabbos it is forbidden to light a candle in the house", "s3": "It is a mitzvah to eat three meals"},
    {"s2": "On Pesach we eat matzah on the first night", "s3": "Chametz is forbidden all seven days"},
]


def make_book(lib: Library, book_id: str, title: str, pages=PAGES, trans=TRANS):
    root = lib.root / book_id
    work = make_work(root / "work", pages)
    for n, p in enumerate(json.loads((work / "layout" / f"page_{k:03d}.json").read_text("utf-8"))
                          for k in range(1, len(pages) + 1)):
        p["paragraphs"][0]["heading"] = True
        p["page_numbers"] = [{"number": 10 + n, "label": "יא" if n else "י"}]
        (work / "layout" / f"page_{n + 1:03d}.json").write_text(json.dumps(p, ensure_ascii=False), "utf-8")
    (work / "translations").mkdir()
    for n, t in enumerate(trans, 1):
        (work / "translations" / f"page_{n:03d}.json").write_text(json.dumps(t, ensure_ascii=False), "utf-8")
    (root / "book.json").write_text(json.dumps({"title": title, "language": "he"}), encoding="utf-8")
    return lib.get(book_id)


@pytest.fixture
def lib(tmp_path):
    lib = Library(tmp_path / "library")
    make_book(lib, "halacha", "Kitzur Halachos")
    make_book(lib, "other", "Another sefer", pages=[["פרק א", "דברי תורה על הים"]], trans=[{"s2": "Words on the sea"}])
    return lib


def idx(lib):
    return [A.book_index(b, *jobs.languages(b)) for b in lib.books()]


def test_hebrew_word_is_found_without_its_prefixes(lib):
    found = [p for p in A.search(idx(lib), "שבת") if p.text.startswith("ובשבת")]
    assert found and found[0].page == "י (photo 1)"
    assert found[0].heading == "הלכות שבת" and found[0].book == "Kitzur Halachos"
    assert A.search(idx(lib), "בבית")[0].text == "ובשבת אסור להדליק נר בבית"
    assert A.forms("ובבית") == ["ובבית", "בבית", "בית"]


def test_english_question_finds_hebrew_pages_through_translation(lib):
    found = A.search(idx(lib), "What do we eat on the first night of Pesach?")
    assert found[0].stem == "page_002" and "מצה" in found[0].text


def test_index_follows_new_translation(lib, tmp_path):
    b = lib.get("other")
    assert not A.search([A.book_index(b)], "ocean")
    p = b.work / "translations" / "page_001.json"
    p.write_text(json.dumps({"s2": "Words on the ocean"}), "utf-8")
    os.utime(p, ns=(p.stat().st_mtime_ns + 10**9,) * 2)
    assert A.search([A.book_index(b)], "ocean")


class FakeAI:
    def __init__(self, answer="On Pesach matzah is eaten on the first night [1]. Nothing else [9]."):
        self.calls, self.answer = [], answer

    def complete(self, system, user):
        self.calls.append((system, json.loads(user)))
        if "search terms" in system:
            return json.dumps({"terms": ["מצה", "matzah"]})
        return json.dumps({"answer": self.answer})


def test_ask_sends_text_passages_and_returns_citations(lib, tmp_path):
    ai = FakeAI()
    ans = A.ask(ai, idx(lib), "What is eaten on the first night?")
    assert len(ai.calls) == 2 and ans.terms == ["מצה", "matzah"]
    req = ai.calls[1][1]
    assert req["question"] == "What is eaten on the first night?"
    first = req["passages"][0]
    assert first["n"] == 1 and "מצה" in first["text"] and "matzah" in first["translation"]
    assert {b["title"] for b in req["books"]} == {"Kitzur Halachos", "Another sefer"}
    cited = ans.cited()          # [9] is not one of the passages: left out
    assert [p.stem for p in cited] == ["page_002"]
    html = A.answer_html(ans, 3)
    assert 'href="ask:3:1"' in html and "[9]" in html and 'href="ask:3:9"' not in html
    # kept and read back
    A.save_chats(lib.root, {"": [ans]})
    back = A.load_chats(lib.root)[""][0]
    assert back.answer == ans.answer and back.sources[0].stem == "page_002"
    assert lib.books()  # the _ask folder is not taken for a book
    assert {b.id for b in lib.books()} == {"halacha", "other"}


def test_follow_up_searches_with_the_last_question(lib):
    ai = FakeAI("It is a mitzvah [1].")
    first = A.ask(ai, idx(lib), "three meals on Shabbos", find_terms=False)
    ai2 = FakeAI("Page י [1].")
    A.ask(ai2, idx(lib), "which page?", chat=[first], find_terms=False)
    req = ai2.calls[0][1]
    assert req["chat"][0]["question"] == "three meals on Shabbos"
    assert "סעודות" in req["passages"][0]["text"]
    # the numbering of one answer never changes the passages kept in the index
    assert all(p.n == 0 for ix in idx(lib) for p in ix.passages)


def test_ask_needs_read_pages(tmp_path):
    lib = Library(tmp_path / "lib")
    root = lib.root / "empty"
    (root / "work").mkdir(parents=True)
    (root / "book.json").write_text(json.dumps({"title": "Empty"}), "utf-8")
    with pytest.raises(ValueError, match="Read pages"):
        A.ask(FakeAI(), idx(lib), "anything")


def test_chat_app_tools(lib):
    pytest.importorskip("mcp")
    from preserved_translations import mcp_server
    from .test_mcp_tools import caller
    call = caller(mcp_server.build(lib))
    got = json.loads(call("search_books", query="חמץ"))
    assert got[0]["book_id"] == "halacha" and got[0]["stem"] == "page_002"
    one = json.loads(call("search_books", query="sea", book_id="other"))
    assert [p["book_id"] for p in one] == ["other"]
    assert "Nothing found" in call("search_books", query="zebra")
    page = json.loads(call("page_text", book_id="halacha", page="page_001"))
    assert page["paragraphs"][1]["translation"].startswith("On Shabbos")


def test_command_line_search_only(lib, capsys):
    from preserved_translations.cli import main
    main(["ask", "matzah", "--search-only", "--library", str(lib.root)])
    out = capsys.readouterr().out
    assert "Kitzur Halachos, page יא (photo 2)" in out


def test_app_window(lib, tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:
        pytest.skip(str(e))
    from PySide6.QtCore import QUrl
    from preserved_translations.desktop.ask_view import AskWindow
    from .test_app_window import wait_for
    qapp = QApplication.instance() or QApplication([])
    opened = []
    w = AskWindow(lib, lambda b: ("openai", lambda: FakeAI()), lambda bid, stem: opened.append((bid, stem)))
    w.show()
    w.q.setPlainText("What is eaten on the first night?")
    w.ask()
    assert wait_for(qapp, lambda: not w.busy)
    assert "matzah is eaten" in w.view.toPlainText() and "Kitzur Halachos, page יא" in w.view.toPlainText()
    w.link(QUrl("ask:0:1"))
    assert opened == [("halacha", "page_002")]
    if os.environ.get("DAFLINGO_UI_SHOTS"):
        from .test_app_window import shot
        shot(w, "ask-your-books", tmp_path)
    # kept for the next time the window opens
    w2 = AskWindow(lib, lambda b: ("manual", None), lambda *a: None)
    assert "matzah is eaten" in w2.view.toPlainText() and not w2.b_ask.isEnabled()
    assert "connect an AI" in w2.status.text()
    w.close()
    w2.close()
