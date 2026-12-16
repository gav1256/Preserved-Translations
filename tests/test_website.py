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
    """Reading never sends anything anywhere: the pages load only their own
    files. The one address in them is the base of the source links (a verse
    on Sefaria), which is opened only when the reader taps a link."""
    for name in ("reader.html", "reader.js", "reader.css", "library.html", "library.css"):
        text = website._asset(name)
        urls = re.findall(r"https?://[^\s\"\')]+", text)
        assert urls == (["https://www.sefaria.org/"] if name == "reader.js" else []), name
        if name == "reader.js":
            # the one fetch is the hosted mode's (window.PT_JSON, Daflingo Learning): the book's
            # own data files, by the same relative path the exported site loads as scripts
            assert text.count("fetch(") == 1
            hosted = text[text.index("if (window.PT_JSON)"):text.index("var s = document.createElement")]
            assert 'fetch(src.replace(/\\.js$/, ".json"), { credentials: "same-origin" })' in hosted
            text = text.replace(hosted, "")
        assert "fetch(" not in text and "XMLHttpRequest" not in text and "sendBeacon" not in text
    js = website._asset("reader.js")
    assert 'rel = "noopener noreferrer"' in js and js.count("sefaria.org") == 1


def _contents_work(work):
    """The one-page fixture made into a five-page book: a contents page, and
    pages with printed numbers, headings and a recognised verse."""
    lay = json.loads((work / "layout" / "b_001.json").read_text(encoding="utf-8"))
    tr = (work / "translations" / "b_001.json").read_text(encoding="utf-8")
    entries = [("Chapter one: the courtyard", "קנד"), ("Chapter two: the gates", "155"), ("Chapter three", "קנו"),
               ("A chapter on a page that is not here", "300")]
    for n in range(2, 6):
        stem = f"b_{n:03d}"
        Image.open(work / "pages" / "b_001.png").save(work / "pages" / f"{stem}.png")
        page = json.loads(json.dumps(lay))
        page["image"] = f"{stem}.png"
        page["page_numbers"] = [{"side": "", "number": 151 + n, "label": ["קנג", "קנד", "קנה", "קנו"][n - 2], "how": "read"}]
        page["paragraphs"][0]["heading"] = n in (3, 5)
        if n == 4:
            page["segments"][1]["lines"][0]["known"] = "Song of Songs 1:2"
            page["segments"][1]["lines"][-1]["known"] = "I Samuel 3:4"
        (work / "layout" / f"{stem}.json").write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
        (work / "translations" / f"{stem}.json").write_text(tr, encoding="utf-8")
    seg = lay["segments"][1]
    lay["segments"] += [{"id": f"x{k}", "kind": "text", "bbox": seg["bbox"], "lines": [], "text": t, "role": "index",
                         "page_ref": ref} for k, (t, ref) in enumerate(entries)]
    (work / "layout" / "b_001.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    return work


def test_contents_printed_pages_and_source_links(work, tmp_path):
    site = tmp_path / "site"
    said = []
    website.export_site([_book(_contents_work(work))], site, log=said.append)
    d = site / "books" / "test-book"
    book = _data(d / "book.js", "PT.book")
    assert "printed" not in book["pages"][0]
    assert [(p["printed"], p["nums"]) for p in book["pages"][1:]] == [(["קנג"], [153]), (["קנד"], [154]),
                                                                    (["קנה"], [155]), (["קנו"], [156])]
    # the book's own contents: each entry leads to the page with that printed number; the one that is not here is left out
    assert book["toc_kind"] == "index"
    assert [(e["t"], e["i"], e["p"]) for e in book["toc"]] == [
        ("Chapter one: the courtyard", 2, "קנד"), ("Chapter two: the gates", 3, "קנה"), ("Chapter three", 4, "קנו")]
    assert any("contents: 3 entries" in s for s in said)
    page = _data(d / "pages" / "b_004.js", "PT.page")
    assert page["paras"][0]["refs"] == ["Song of Songs 1:2", "I Samuel 3:4"]
    assert "refs" not in _data(d / "pages" / "b_002.js", "PT.page")["paras"][0]
    reader = (d / "index.html").read_text(encoding="utf-8")
    assert 'id="toc"' in reader


def test_contents_from_headings_when_the_book_has_none(work, tmp_path):
    w = _contents_work(work)
    lay = json.loads((w / "layout" / "b_001.json").read_text(encoding="utf-8"))
    lay["segments"] = [s for s in lay["segments"] if s.get("role") != "index"]
    (w / "layout" / "b_001.json").write_text(json.dumps(lay), encoding="utf-8")
    site = tmp_path / "site"
    website.export_site([_book(w)], site, log=lambda *_: None)
    book = _data(site / "books" / "test-book" / "book.js", "PT.book")
    assert book["toc_kind"] == "headings" and [(e["i"], e["p"]) for e in book["toc"]] == [(2, "קנד"), (4, "קנו")]
    assert book["toc"][0]["t"].startswith("The Temple") and book["toc"][0]["tr"].startswith("חצר המקדש")


def test_page_value_and_merged_refs():
    assert [website.page_value(x) for x in ("קנד", "154", 12, "ט״ו", "קנ'", "abc", "", None)] == \
        [154.0, 154.0, 12.0, 15.0, 150.0, None, None, None]
    assert website.merge_refs(["Genesis 12:3", "Genesis 12:4", "Genesis 12:4", "Genesis 12:6", "Exodus 1:1",
                               "Onkelos Genesis 1:1"]) == ["Genesis 12:3-4", "Genesis 12:6", "Exodus 1:1",
                                                          "Onkelos Genesis 1:1"]


def test_reader_script_parses_and_builds_source_links():
    import shutil
    import subprocess

    import pytest
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    from importlib import resources
    js = resources.files("preserved_translations").joinpath("web", "reader.js")
    assert subprocess.run([node, "--check", str(js)], capture_output=True, text=True).returncode == 0
    src = website._asset("reader.js")
    part = src[src.index("// --- source links (begin)"):src.index("// --- source links (end)")]
    code = part + ';console.log(JSON.stringify(["Genesis 12:3","Song of Songs 1:2-4","I Samuel 3:4","Onkelos Genesis 1:1"].map(sefariaUrl)))'
    r = subprocess.run([node, "-e", code], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == ["https://www.sefaria.org/Genesis.12.3", "https://www.sefaria.org/Song_of_Songs.1.2-4",
                                    "https://www.sefaria.org/I_Samuel.3.4", "https://www.sefaria.org/Onkelos_Genesis.1.1"]
