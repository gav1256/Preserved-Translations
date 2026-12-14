"""An answer written for one request is never applied to other text, and a
page that is read again leaves nothing of its old translation behind."""
import json
import re

from preserved_translations import translate as T
from preserved_translations.check import load_flags, save_flags
from preserved_translations.library import Library
from tests.test_translate_chunks import make_work, para


def manual(work):
    return T.translate(work, "manual", src="Hebrew", tgt="English", chunk_chars=2000)


def answer(work, name, tr, **more):
    (work / "answers" / f"{name}.json").write_text(json.dumps({"translations": tr, **more}), encoding="utf-8")


def test_answer_for_other_text_is_not_applied(tmp_path):
    work = make_work(tmp_path, [[para(i) for i in range(4)]])
    assert manual(work) == ["page_001"]
    answer(work, "page_001", {"p1": "one", "p2": "two"})
    assert manual(work) == ["page_001"]              # now waiting for the second request
    answer(work, "page_001~2", {"p3": "three", "p4": "four"})
    # the page's text changes before the answers are taken in (read again, pages swapped)
    make_work(tmp_path / "new", [[para(i + 10) for i in range(4)]])
    (work / "layout" / "page_001.json").write_text(
        (tmp_path / "new" / "layout" / "page_001.json").read_text(encoding="utf-8"), encoding="utf-8")
    assert manual(work) == ["page_001"]
    assert not (work / "translations" / "page_001.paras.json").exists()
    assert json.loads((work / "requests" / "next.json").read_text(encoding="utf-8"))["request"] == "page_001"
    assert (work / "answers" / "stale" / "page_001.json").exists()
    assert not (work / "answers" / "page_001.json").exists()
    # answers for the new text are taken; the old second answer is still refused
    answer(work, "page_001", {"p1": "uno", "p2": "dos"})
    assert manual(work) == ["page_001"]
    assert json.loads((work / "requests" / "next.json").read_text(encoding="utf-8"))["request"] == "page_001~2"
    assert (work / "answers" / "stale" / "page_001~2.json").exists()
    answer(work, "page_001~2", {"p3": "tres", "p4": "cuatro"})
    assert manual(work) == []
    paras = json.loads((work / "translations" / "page_001.paras.json").read_text(encoding="utf-8"))
    assert paras == {"p1": "uno", "p2": "dos", "p3": "tres", "p4": "cuatro"}


def test_answer_that_names_its_request(tmp_path):
    work = make_work(tmp_path, [[para(1, 300)]])
    manual(work)
    h = (work / "requests" / "page_001.hash").read_text(encoding="utf-8")
    assert re.fullmatch(r"[0-9a-f]{16}", h)
    answer(work, "page_001", {"p1": "x"}, request_hash="0" * 16)
    assert manual(work) == ["page_001"] and (work / "answers" / "stale" / "page_001.json").exists()
    answer(work, "page_001", {"p1": "x"}, request_hash=h)
    assert manual(work) == []


def test_answer_from_before_hashes_is_still_taken(tmp_path):
    work = make_work(tmp_path, [[para(1, 300)]])
    (work / "answers").mkdir()
    answer(work, "page_001", {"p1": "x"})            # no request was ever written for it
    assert manual(work) == []


def test_request_hash_is_of_instructions_and_paragraphs_only():
    items = [{"id": "p1", "text": "א", "role": "main text"}]
    h = T.request_hash("sys", items)
    assert h == T.request_hash("sys", [{"id": "p1", "text": "א", "role": "other", "_x": 1}])
    assert h != T.request_hash("sys", [{"id": "p1", "text": "ב"}])
    assert h != T.request_hash("sys", [{"id": "p2", "text": "א"}]) and h != T.request_hash("sys2", items)


def test_save_answer_stamps_the_request(tmp_path, package):
    from preserved_translations import jobs
    b = Library(tmp_path / "lib").import_path(package)
    make_work(b.work, [[para(1, 300)]])
    (b.work / "layout" / "page_001.json").rename(b.work / "layout" / "p001.json")
    assert jobs.next_request(b)["page"] == "p001"
    assert jobs.save_answer(b, "p001", json.dumps({"translations": {"p1": "x"}}))
    stored = json.loads((b.work / "answers" / "p001.json").read_text(encoding="utf-8"))
    assert stored["request_hash"] == (b.work / "requests" / "p001.hash").read_text(encoding="utf-8")


def test_forget_clears_everything_made_from_the_page(tmp_path, package):
    b = Library(tmp_path / "lib").import_path(package)
    w = b.work
    made = [("layout", "p002.json"), ("translations", "p002.json"), ("translations", "p002.paras.json"),
            ("requests", "p002.txt"), ("requests", "p002.hash"), ("requests", "p002~2.txt"),
            ("requests", "p002~2.hash"), ("answers", "p002.json"), ("answers", "p002~2.json"),
            ("answers", "p002~3.json"), ("answers/stale", "p002~2.json"), ("audit", "p002.json"),
            ("audit", "p002~2.json")]
    kept = [("translations", "p001.paras.json"), ("answers", "p001~2.json"), ("answers", "p002a.json"),
            ("requests", "p002a~2.txt"), ("audit", "p001.json")]
    for d, name in made + kept:
        (w / d).mkdir(parents=True, exist_ok=True)
        (w / d / name).write_text("{}", encoding="utf-8")
    save_flags(w, {"p001": {"p1": ["a"]}, "p002": {"p3": ["b"]}})
    b._forget("p002")
    assert [x for x in made if (w / x[0] / x[1]).exists()] == []
    assert [x for x in kept if not (w / x[0] / x[1]).exists()] == []
    assert load_flags(w) == {"p001": {"p1": ["a"]}}
