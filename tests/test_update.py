"""A book read by an older engine brought up to date from the app
(update.py over sefer_ocr.refresh): the dry run first, then the update;
translated pages follow the rules for a changed text; offered once; the
Book menu and the chat tool. No page is read (no OCR needed)."""
import json

import pytest

from preserved_translations import jobs, update
from preserved_translations.check import load_flags
from preserved_translations.library import Library

from .test_translate_chunks import make_work

OLD = "וכתב רש־י שם כמ־ש בגמרא שהשמחה היא עיקר גדול בעבודת השם יתברך"
NEW = 'וכתב רש"י שם כמ"ש בגמרא שהשמחה היא עיקר גדול בעבודת השם יתברך'
PAGES = [[OLD, "פסקה שניה של הדף הזה והיא ארוכה מספיק"], ["עוד פסקה אחת בלי שינוי כלל", "ועוד אחת אחריה"],
         ["דף שלישי שלא תורגם עדיין ויש בו ס־ק אחד"]]


def as_read_by_engine(work):
    """make_work's layouts with what the engine's own layouts carry."""
    for lp in sorted((work / "layout").glob("*.json")):
        lay = json.loads(lp.read_text(encoding="utf-8"))
        lay.update(extractor=3, direction="rtl", size=[1000, 1400])
        for st in lay["streams"]:
            st.update(page=0, level=0, lane="", band=0, size=20.0, pitch=40.0)
        for sg in lay["segments"]:
            sg["lines"][0].update(text=sg["text"], conf=90.0, height=30)
            sg["bbox"], sg["role"] = sg["lines"][0]["bbox"], ""
        lp.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")


def translated(work, stem):
    lay = json.loads((work / "layout" / f"{stem}.json").read_text(encoding="utf-8"))
    tr = work / "translations"
    tr.mkdir(exist_ok=True)
    (tr / f"{stem}.json").write_text(json.dumps({s["id"]: "English " + s["id"] for s in lay["segments"]}),
                                     encoding="utf-8")
    (tr / f"{stem}.paras.json").write_text(json.dumps({p["id"]: "English " + p["id"] for p in lay["paragraphs"]}),
                                           encoding="utf-8")
    (work / "out").mkdir(exist_ok=True)
    (work / "out" / f"{stem}.jpg").write_bytes(b"jpg")


@pytest.fixture
def old(tmp_path):
    lib = Library(tmp_path / "library")
    root = lib.root / "old-book"
    make_work(root / "work", PAGES)
    as_read_by_engine(root / "work")
    (root / "book.json").write_text(json.dumps({"title": "Old book", "language": "he"}), encoding="utf-8")
    for stem in ("page_001", "page_002"):
        translated(root / "work", stem)
    return lib.get("old-book"), lib


def text_of(b, stem, seg="s1"):
    lay = json.loads((b.work / "layout" / f"{stem}.json").read_text(encoding="utf-8"))
    return next(s["text"] for s in lay["segments"] if s["id"] == seg)


def test_preview_writes_nothing_and_says_it_plainly(old):
    b, _ = old
    before = {p.name: p.read_bytes() for p in (b.work / "layout").glob("*.json")}
    rep = update.preview(b)
    assert {p.name: p.read_bytes() for p in (b.work / "layout").glob("*.json")} == before
    assert not (b.work / "flow.json").exists() and not load_flags(b.work)
    assert rep["needed"] and rep["quotes"] == 3 and rep["text_pages"] == ["page_001"] and rep["again_pages"] == []
    assert rep["lines"][0].startswith("3 pages of 3 can be updated. No page is read again")
    assert any(ln.startswith("3 abbreviations with quote marks put right") for ln in rep["lines"])
    assert any(ln.startswith("1 translated page: some words change.") for ln in rep["lines"])


def test_update_flags_changed_paragraphs_and_keeps_their_translation(old):
    b, _ = old
    rep = update.apply(b)
    assert text_of(b, "page_001") == NEW and "ס\"ק" in text_of(b, "page_003")
    # the translated paragraph whose words changed: kept, and listed to look at; the others untouched
    assert rep["flagged"] == [{"page": "page_001", "para": "p1"}] and rep["again"] == []
    assert jobs.pages_to_translate(b) == ["page_003"] and (b.work / "out" / "page_001.jpg").exists()
    rows = jobs.flag_rows(b)
    assert [(r["page"], r["para"]) for r in rows] == [("page_001", "p1")]
    assert rows[0]["reasons"] == ["The text changed after this paragraph was translated (book update)"]
    assert rows[0]["source"] == NEW and rows[0]["translation"] == "English p1"
    assert any("listed under “Paragraphs to look at”" in ln for ln in rep["lines"])
    # a small copy was kept first; a second run finds nothing and flags nothing twice
    from preserved_translations import backup
    assert len(backup.auto_copies(b)) == 1
    again = update.apply(b)
    assert again["changed"] == [] and again["flagged"] == [] and again["lines"] == ["This book is up to date."]
    assert load_flags(b.work)["page_001"]["p1"] == [update.REASON]
    assert b.info["updated"]["pages"] == 3


def test_page_whose_paragraphs_changed_is_translated_again(old, monkeypatch):
    b, _ = old
    from sefer_ocr import refresh as R
    real = R.refresh

    def moving(work, steps=R.STEPS, write=True, source=None):
        rep = real(work, steps=steps, write=write, source=source)
        if write:                       # as when the engine moves a box to the footnotes: one paragraph fewer
            lp = work / "layout" / "page_002.json"
            lay = json.loads(lp.read_text(encoding="utf-8"))
            lay["paragraphs"] = lay["paragraphs"][:1]
            lp.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
        return rep
    monkeypatch.setattr(R, "refresh", moving)
    rep = update.apply(b)
    assert rep["again"] == ["page_002"] and rep["flagged"] == [{"page": "page_001", "para": "p1"}]
    assert jobs.pages_to_translate(b) == ["page_002", "page_003"]
    # its earlier translation is kept aside, and the page's picture is made again
    assert (b.work / "audit" / "earlier" / "page_002.json").exists()
    assert not (b.work / "out" / "page_002.jpg").exists()
    assert any("Translate makes them again" in ln for ln in rep["lines"])


def test_offered_once_and_again_only_for_other_changes(old, monkeypatch):
    b, _ = old
    assert update.stale(b)
    o = update.offer(b)
    assert o == {"pages": 3, "of": 3, "digest": o["digest"]} and not update.stale(b)
    calls = []
    monkeypatch.setattr(update, "preview", lambda book: calls.append(1))
    assert update.offer(b) == o and not calls            # the dry run is not made again
    update.decline(b, o["digest"])
    assert update.offer(b) is None
    monkeypatch.undo()
    # a newer engine that would change something else is offered again
    monkeypatch.setattr(update, "engine_stamp", lambda: "newer")
    real = update.preview
    monkeypatch.setattr(update, "preview", lambda book: {**real(book), "digest": "other"})
    assert update.offer(b)["digest"] == "other"
    monkeypatch.undo()
    update.apply(b)
    assert update.stale(b)                                # looked at again after an update, once
    assert update.offer(b) is None and not update.stale(b)
    (b.work / "layout" / "page_003.json").touch()         # a page changed later: no new look
    assert not update.stale(b)
    # a book with no pages read, and one made before the engine kept its layouts this way
    lib = Library(b.root.parent)
    empty = lib.root / "empty"
    (empty / "work").mkdir(parents=True)
    (empty / "book.json").write_text("{}", encoding="utf-8")
    assert update.offer(lib.get("empty")) is None
    plain = lib.root / "plain"
    make_work(plain / "work", [["טקסט"]])
    (plain / "book.json").write_text("{}", encoding="utf-8")
    assert update.offer(lib.get("plain")) is None and update.preview(lib.get("plain"))["skipped"] == ["page_001"]


def test_chat_tool_previews_then_updates(old):
    pytest.importorskip("mcp")
    from preserved_translations import mcp_server

    from .test_mcp_tools import caller
    b, lib = old
    call = caller(mcp_server.build(lib))
    got = json.loads(call("update_book", book_id=b.id))
    assert got["needed"] and got["pages"] == 3 and got["translated_pages_with_changed_words"] == ["page_001"]
    assert text_of(b, "page_001") == OLD
    got = json.loads(call("update_book", book_id=b.id, apply=True))
    assert got["flagged"] == [{"page": "page_001", "para": "p1"}] and text_of(b, "page_001") == NEW
    assert "page_001" in call("paragraphs_to_look_at", book_id=b.id)
    assert json.loads(call("update_book", book_id=b.id))["lines"] == ["This book is up to date."]

