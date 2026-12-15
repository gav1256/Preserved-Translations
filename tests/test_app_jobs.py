"""What the desktop window's "Names and terms", progress bar with Stop, and
"Paragraphs to look at" stand on (jobs.py, translate.py), without a window.
Fake models only."""
import json

import pytest

from preserved_translations import jobs
from preserved_translations import translate as T
from preserved_translations.check import load_flags, save_flags
from preserved_translations.errors import Stopped
from preserved_translations.library import Book
from preserved_translations.prompt import CONVENTION_LABELS, CONVENTIONS, DEFAULT_CONVENTIONS, conventions_text
from tests.test_translate_chunks import Fake, make_work, para


def make_book(tmp_path, pages, profile=True, **info) -> Book:
    root = tmp_path / "bk"
    make_work(root / "work", pages)
    if not profile:
        (root / "work" / "book.json").unlink()
    (root / "book.json").write_text(json.dumps({"title": "Test", "language": "he", **info}), encoding="utf-8")
    return Book(root)


def use(monkeypatch, fake):
    monkeypatch.setattr(T, "get_provider", lambda name, **k: fake)
    monkeypatch.setattr(jobs, "translate_options", lambda book: {"style": book.info.get("style") or "general"})
    return fake


# ---------------------------------------------------------------- names and terms

def test_every_choice_has_a_label_and_people_and_places_are_apart():
    assert list(CONVENTION_LABELS) == list(CONVENTIONS)
    for key, (label, choices) in CONVENTION_LABELS.items():
        assert label and set(choices) == set(CONVENTIONS[key]) and DEFAULT_CONVENTIONS[key] in choices
    assert DEFAULT_CONVENTIONS["names"] == "hebrew" and DEFAULT_CONVENTIONS["places"] == "english"
    sent = conventions_text(DEFAULT_CONVENTIONS)
    people, places = sent[1], sent[2]
    assert "Moshe" in people and "never Moses" in people and "Yerushalayim" not in people
    assert "Egypt" in places and "never Mitzrayim" in places and "Moshe" not in places
    assert "Mitzrayim" in conventions_text({"places": "hebrew"})[0]


def test_choices_made_before_the_first_translation_are_kept_and_sent(tmp_path, monkeypatch):
    b = make_book(tmp_path, [[para(1, 300)]], profile=False)
    assert jobs.conventions_apply(b)
    assert jobs.book_conventions(b) == DEFAULT_CONVENTIONS       # what a new book would start with
    jobs.set_conventions(b, dict(DEFAULT_CONVENTIONS, divine_name="g-d", places="hebrew", references=""))
    assert json.loads((b.work / "book.json").read_text(encoding="utf-8")) == {"conventions": {
        "divine_name": "g-d", "names": "hebrew", "places": "hebrew", "terms": "hebrew", "pronunciation": "sephardi",
        "supplied_words": "brackets"}}
    fake = use(monkeypatch, Fake())
    assert jobs.translate_book(b, "openai") == []
    sent = fake.calls[-1][1]["book"]["conventions"]
    assert len(sent) == 5 and "'G-d'" in sent[0] and "Mitzrayim" in sent[2]
    prof = json.loads((b.work / "book.json").read_text(encoding="utf-8"))
    assert prof["source_language"] == "Hebrew" and prof["conventions"]["divine_name"] == "g-d"  # profile made too


def test_changing_a_book_under_way_keeps_its_profile_and_own_sentences(tmp_path):
    b = make_book(tmp_path, [[para(1, 300)]])
    (b.work / "book.json").write_text(json.dumps({"title": "t", "genre": "mussar", "conventions": {
        "names": "english", "house": "write Rebbe, never Rabbi"}}), encoding="utf-8")
    conv = jobs.book_conventions(b)
    assert conv == {"names": "english", "places": "english", "house": "write Rebbe, never Rabbi"}
    jobs.set_conventions(b, dict(conv, names="hebrew"))
    prof = json.loads((b.work / "book.json").read_text(encoding="utf-8"))
    assert prof["genre"] == "mussar" and prof["conventions"] == {
        "names": "hebrew", "places": "english", "house": "write Rebbe, never Rabbi"}
    # a book with translated pages and no choices has none to show (it goes on as it was)
    (b.work / "book.json").write_text(json.dumps({"title": "t"}), encoding="utf-8")
    (b.work / "translations").mkdir()
    (b.work / "translations" / "page_001.json").write_text("{}", encoding="utf-8")
    assert jobs.book_conventions(b) == {}
    # not a Hebrew-letter book into English: the listed choices do not fit
    b.save_info(language="en", target="Hebrew")
    assert not jobs.conventions_apply(b)
    b.save_info(language="he", target="English", style="shiurim")   # its own house style
    assert not jobs.conventions_apply(b)


# ---------------------------------------------------------------- progress and Stop

def test_translate_reports_pages_and_stop_keeps_finished_work(tmp_path, monkeypatch):
    b = make_book(tmp_path, [[para(1, 300)], [para(2, 300)], [para(3, 300)]])
    fake = use(monkeypatch, Fake())
    seen = []

    def progress(done, total, note):
        seen.append((done, total))
        if done == 2:
            raise Stopped()
    with pytest.raises(Stopped):
        jobs.translate_book(b, "openai", progress=progress)
    assert seen == [(0, 3), (1, 3), (2, 3)]
    done = sorted(p.name for p in (b.work / "translations").glob("page_*.json") if ".paras" not in p.name)
    assert done == ["page_001.json", "page_002.json"]
    asked = len(fake.calls)
    seen.clear()
    assert jobs.translate_book(b, "openai", progress=lambda d, t, n: seen.append((d, t))) == []
    assert len(fake.calls) == asked + 1 and seen == [(2, 3), (3, 3)]     # only the page left, then "all done"


def test_stop_between_requests_of_a_page_does_not_pay_twice(tmp_path, monkeypatch):
    b = make_book(tmp_path, [[para(i) for i in range(6)]])
    fake = use(monkeypatch, Fake())
    notes = []

    def progress(done, total, note):
        notes.append(note)
        if "request 3" in note:
            raise Stopped()
    with pytest.raises(Stopped):
        jobs.translate_book(b, "openai", chunk_chars=2500, progress=progress)
    assert len(fake.calls) == 2 and not (b.work / "translations" / "page_001.json").exists()
    assert jobs.translate_book(b, "openai", chunk_chars=2500) == []
    assert len(fake.calls) == 3                                           # the two finished requests were kept


def test_stop_ends_a_wait_for_a_busy_service(tmp_path, monkeypatch):
    b = make_book(tmp_path, [[para(1, 300)]])

    class Busy:
        calls = 0

        def complete(self, system, user):
            Busy.calls += 1
            raise ConnectionError("network is down")
    use(monkeypatch, Busy())

    def progress(done, total, note):
        if "waiting" in note:
            raise Stopped()
    with pytest.raises(Stopped):
        jobs.translate_book(b, "openai", progress=progress)
    assert Busy.calls == 1


def test_stop_is_not_an_error_that_work_carries_on_after():
    assert not issubclass(Stopped, Exception)


def test_reading_passes_progress_on_and_stop_comes_through(tmp_path, monkeypatch):
    from sefer_ocr import extract as ex
    b = make_book(tmp_path, [[para(1, 300)]])
    got = {}

    def read_book(inputs, work, dpi, langs, progress=None, **kw):
        got["progress"] = progress
        progress(1, 4, "a.png")
        progress(2, 4, "b.png")
        return []
    monkeypatch.setattr(ex, "read_book", read_book)
    monkeypatch.setattr(Book, "inputs", lambda self: [])
    seen = []

    def progress(done, total, name):
        seen.append((done, total, name))
        if done == 2:
            raise Stopped()
    with pytest.raises(Stopped):
        jobs.extract_book(b, progress=progress, workers=2)
    assert seen == [(1, 4, "a.png"), (2, 4, "b.png")] and got["progress"] is progress


def test_progress_text():
    t = jobs.progress_text
    assert t("Reading", 0, 300) == "Reading: page 1 of 300"
    assert t("Reading", 11, 300, 110.0) == "Reading: page 12 of 300, about 48 min left"
    assert t("Translating", 50, 60, 1000.0, done_at_start=40) == "Translating: page 51 of 60, about 17 min left"
    assert t("Translating", 41, 60, 500.0, done_at_start=40) == "Translating: page 42 of 60"   # one page: no guess yet
    assert t("Reading", 10, 600, 600.0).endswith("about 10 h left")
    assert t("Reading", 298, 300, 298.0).endswith("about a minute left")
    assert t("Reading", 300, 300, 50.0) == "Reading: all 300 pages done"
    assert t("Reading", 0, 0) == "Reading"


# ---------------------------------------------------------------- paragraphs to look at

def flagged_book(tmp_path, monkeypatch):
    b = make_book(tmp_path, [[para(1, 300)], [para(i, 300) for i in range(1, 4)]])
    (b.work / "book.json").write_text(json.dumps({"title": "t", "conventions": dict(DEFAULT_CONVENTIONS)}),
                                      encoding="utf-8")
    fake = use(monkeypatch, Fake(words={"פסקה 2": "and God spoke in Mitzrayim"}))
    assert jobs.translate_book(b, "openai") == []
    return b, fake


def test_flag_rows_in_plain_words(tmp_path, monkeypatch):
    b, _ = flagged_book(tmp_path, monkeypatch)
    rows = jobs.flag_rows(b)
    assert [(r["page"], r["para"], r["number"], r["of"]) for r in rows] == [("page_002", "p2", 2, 2)]
    r = rows[0]
    assert r["source"].startswith("פסקה 2") and "God spoke" in r["translation"]
    assert r["reasons"] == [
        "Writes 'God', but this book's Names and terms say: The Divine name: Hashem (and G-d)",
        "Writes 'Mitzrayim', but this book's Names and terms say: Names of places: English: Israel, Egypt, "
        "Jerusalem"]
    page, paragraph, why = jobs.flag_cells(r)
    assert page == "2 of 2 (page_002)" and paragraph.startswith("2: פסקה 2") and len(paragraph) < 70
    assert why == "; ".join(r["reasons"])
    p = jobs.plain_reason
    assert p("not translated: the model left it out") == "Not translated: the translator skipped this paragraph"
    assert "would not or could not" in p("not translated: Error code: 400 {...}") and "400" not in p(
        "not translated: Error code: 400 {...}")
    assert p("part 2 of 3: much shorter than the source (10 letters for 300): part of it may be left out") \
        .startswith("Part 2 of 3: Much shorter than the source")
    assert p("bold (**) is opened and not closed").startswith("Bold lettering")
    # nothing flagged, a broken file, a page that is gone: no rows, no error
    save_flags(b.work, {"page_009": {"p1": ["x"]}, "page_002": "?"})
    assert jobs.flag_rows(b) == []
    (b.work / "audit" / "flags.json").write_text("{", encoding="utf-8")
    assert jobs.flag_rows(b) == []


def test_dismiss_a_flag(tmp_path, monkeypatch):
    b, _ = flagged_book(tmp_path, monkeypatch)
    save_flags(b.work, dict(load_flags(b.work), page_001={"p1": ["much shorter than the source"]}))
    rows = jobs.flag_rows(b)
    assert len(rows) == 2
    jobs.dismiss_flag(b, rows[0])
    assert list(load_flags(b.work)) == ["page_002"]
    jobs.dismiss_flag(b, rows[1])
    jobs.dismiss_flag(b, rows[1])  # twice does no harm
    assert load_flags(b.work) == {} and jobs.flag_rows(b) == []


def test_translate_one_page_again(tmp_path, monkeypatch):
    b, fake = flagged_book(tmp_path, monkeypatch)
    fake.words.clear()                       # this time the model keeps the book's choices
    before = len(fake.calls)
    one = (b.work / "translations" / "page_001.paras.json").read_text(encoding="utf-8")
    assert jobs.retranslate_page(b, "page_002", "openai") == []
    assert len(fake.calls) == before + 1
    assert [p["id"] for p in fake.calls[-1][1]["paragraphs"]] == ["p1", "p2", "p3"]
    assert load_flags(b.work) == {} and jobs.flag_rows(b) == []
    assert "God" not in (b.work / "translations" / "page_002.paras.json").read_text(encoding="utf-8")
    assert (b.work / "translations" / "page_001.paras.json").read_text(encoding="utf-8") == one
    assert "God spoke" in (b.work / "audit" / "earlier" / "page_002.paras.json").read_text(encoding="utf-8")


def test_a_page_that_cannot_be_translated_again_keeps_its_translation(tmp_path, monkeypatch):
    b, fake = flagged_book(tmp_path, monkeypatch)
    old = (b.work / "translations" / "page_002.paras.json").read_text(encoding="utf-8")

    def progress(done, total, note):
        raise Stopped()
    with pytest.raises(Stopped):
        jobs.retranslate_page(b, "page_002", "openai", progress=progress)
    assert (b.work / "translations" / "page_002.paras.json").read_text(encoding="utf-8") == old
    assert (b.work / "translations" / "page_002.json").exists() and len(jobs.flag_rows(b)) == 1


def test_only_one_page_leaves_other_untranslated_pages_alone(tmp_path, monkeypatch):
    b = make_book(tmp_path, [[para(1, 300)], [para(2, 300)], [para(3, 300)]])
    fake = use(monkeypatch, Fake())
    assert jobs.translate_book(b, "openai", only={"page_001"}) == ["page_002", "page_003"]
    assert len(fake.calls) == 1
    assert jobs.retranslate_page(b, "page_001", "openai") == ["page_002", "page_003"]
    assert len(fake.calls) == 2 and not (b.work / "translations" / "page_002.json").exists()


def test_translating_a_page_again_drops_its_kept_answers(tmp_path):
    """A kept answer of the page (left by a failed delete on Windows, or a
    stopped run) must not be used again when the person asks for a new
    translation of that page; other pages' answers stay."""
    import json
    from preserved_translations import translate as T
    work = tmp_path
    (work / "answers").mkdir()
    for name in ("page_002", "page_002~2", "page_0021", "page_003"):
        T.save_answer(work, name, {"p1": "x"}, "h")
    (work / "answers" / "page_002~3.json").write_text(json.dumps({"translations": {}}), encoding="utf-8")
    T.forget_page_answers(work, "page_002")
    left = sorted(p.stem for p in (work / "answers").glob("*.json"))
    assert left == ["page_0021", "page_002~3", "page_003"]
