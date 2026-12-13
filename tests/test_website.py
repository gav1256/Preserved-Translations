"""The reading website: a static folder made from a book's work folder
(synthetic page from test_learn; no book content in the repository)."""
import json
import re
from types import SimpleNamespace

from PIL import Image

from preserved_translations import website
from tests.test_learn import work  # noqa: F401  (pytest fixture)


def _data(path, call):
    text = path.read_text(encoding="utf-8")
    assert text.startswith(call + "(") and text.rstrip().endswith(");")
    return json.loads(text[len(call) + 1:text.rstrip().rindex(")")])


def _book(work):
    return SimpleNamespace(id="test-book", title="Test <Book>", work=work)


def test_export_site(work, tmp_path):
    (work / "out").mkdir()
    Image.new("RGB", (1200, 400), "white").save(work / "out" / "b_001.jpg")
    site = tmp_path / "site"
    page = website.export_site([_book(work)], site, log=lambda *_: None)
    assert page == site / "index.html"
    lib = page.read_text(encoding="utf-8")
    assert "noindex" in lib and '"id": "test-book"' in lib
    d = site / "books" / "test-book"
    reader = (d / "index.html").read_text(encoding="utf-8")
    assert "Test &lt;Book&gt;" in reader and "<Book>" not in reader  # the title is escaped
    for f in ("book.js", "search.js", "cover.jpg", "img/b_001.o.jpg", "img/b_001.t.jpg", "pages/b_001.js"):
        assert (d / f).exists(), f
    for f in website.ASSETS:
        assert (site / "assets" / f).stat().st_size > 0, f
    assert "assets/favicon.ico" in lib and "daflingo-logo.svg" in lib
    book = _data(d / "book.js", "PT.book")
    assert book["src"] == "English" and book["tgt"] == "Hebrew" and book["rtl"] is False
    assert [p["stem"] for p in book["pages"]] == ["b_001"]
    assert book["pages"][0]["tr"] and book["pages"][0]["translated"]
    assert book["pages"][0]["cuts"] == [[0, 1200]]  # one page, not a spread
    assert {t["source"] for t in book["glossary"]} == {"Temple", "hewn stone"}
    pg = _data(d / "pages" / "b_001.js", "PT.page")
    assert [w[0] for w in pg["words"]][:3] == ["The", "Temple", "courtyard"]
    assert all(w[5] == 0 for w in pg["words"])  # every word is in the first paragraph
    assert "**חומה**" in pg["paras"][0]["tr"]
    search = _data(d / "search.js", "PT.search")
    assert search["b_001"][-1] == "stone."


def test_export_carries_saved_glosses(work, tmp_path):
    from preserved_translations import learn
    lb = learn.LearnBook(work)
    lb.save_gloss("Temple", "b_001", "p1", {"translation": "המקדש", "match": "המקדש", "base_form": "", "note": ""})
    website.export_site([_book(work)], tmp_path / "site", log=lambda *_: None)
    pg = _data(tmp_path / "site" / "books" / "test-book" / "pages" / "b_001.js", "PT.page")
    assert pg["glosses"] == {"p1|temple": {"translation": "המקדש", "match": "המקדש", "base_form": "", "note": ""}}


def test_untranslated_book_and_stale_files(work, tmp_path):
    site = tmp_path / "site"
    d = site / "books" / "test-book"
    (d / "img").mkdir(parents=True)
    (d / "img" / "gone_009.o.jpg").write_bytes(b"x")  # a page taken out of the book since last time
    (site / "books" / "old-book").mkdir(parents=True)
    (site / "books" / "old-book" / "book.js").write_text("PT.book({});", encoding="utf-8")
    website.export_site([_book(work)], site, log=lambda *_: None)
    assert not (d / "img" / "gone_009.o.jpg").exists()
    assert not (site / "books" / "old-book").exists()  # a book removed from the library
    book = _data(d / "book.js", "PT.book")
    assert book["pages"][0]["tr"] is False and not (d / "img" / "b_001.t.jpg").exists()


def test_nothing_read_yet(tmp_path):
    w = tmp_path / "work"
    (w / "layout").mkdir(parents=True)
    msgs = []
    page = website.export_site([SimpleNamespace(id="empty", title="Empty", work=w)], tmp_path / "site", log=msgs.append)
    assert any("no pages have been read" in m for m in msgs)
    assert "[]" in page.read_text(encoding="utf-8")


def test_site_makes_no_outside_requests():
    """Reading never sends anything anywhere: the pages load only their own files."""
    for name in ("reader.html", "reader.js", "reader.css", "library.html", "library.css"):
        text = website._asset(name)
        assert not re.search(r"https?://", text), name
        assert "fetch(" not in text and "XMLHttpRequest" not in text
