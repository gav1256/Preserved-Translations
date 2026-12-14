"""The language the page reader found: each paragraph's goes to the
translator as a hint, and the book's is offered when it is not what the
book is set to."""
import json

import pytest

from preserved_translations import jobs, prompt, translate as T
from preserved_translations.library import Library
from preserved_translations.styles import STYLES

from .test_translate_chunks import Fake, make_work, para


def _tag(work, page, langs):
    lp = work / "layout" / f"page_{page:03d}.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    for pr, lang in zip(lay["paragraphs"], langs):
        if lang:
            pr["lang"] = lang
    lp.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")


def _sent(fake):
    return {p["id"]: p for _, req in fake.calls if "paragraphs" in req for p in req["paragraphs"]}


def test_paragraph_language_goes_to_the_translator(tmp_path, monkeypatch):
    work = make_work(tmp_path, [[para(1, 300), para(2, 300), para(3, 300), para(4, 300)]])
    _tag(work, 1, ["Hebrew", "Aramaic", "Yiddish", ""])
    fake = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: fake)
    assert T.translate(work, provider="fake", src="Hebrew", tgt="English") == []
    sent = _sent(fake)
    assert "lang" not in sent["p1"] and "lang" not in sent["p4"]          # the book's own language: no hint
    assert sent["p2"]["lang"] == "Aramaic" and sent["p3"]["lang"] == "Yiddish"
    system = fake.calls[-1][0]
    assert '"lang"' in system and "Aramaic" in system and "Yiddish" in system
    done = json.loads((work / "translations" / "page_001.paras.json").read_text(encoding="utf-8"))
    assert set(done) == {"p1", "p2", "p3", "p4"}


@pytest.mark.parametrize("src, hinted", [("Aramaic and Hebrew", {"p3": "Yiddish"}),
                                          ("Yiddish", {"p1": "Hebrew", "p2": "Aramaic"}),
                                          ("Biblical Hebrew", {"p2": "Aramaic", "p3": "Yiddish"})])
def test_hint_only_where_it_is_not_the_books_language(tmp_path, monkeypatch, src, hinted):
    work = make_work(tmp_path, [[para(1, 300), para(2, 300), para(3, 300)]])
    _tag(work, 1, ["Hebrew", "Aramaic", "Yiddish"])
    fake = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: fake)
    T.translate(work, provider="fake", src=src, tgt="English")
    assert {k: v["lang"] for k, v in _sent(fake).items() if "lang" in v} == hinted


def test_a_long_paragraph_in_parts_keeps_its_hint_and_both_types_explain_it(tmp_path, monkeypatch):
    work = make_work(tmp_path, [[para(1, 9000)]])
    _tag(work, 1, ["Aramaic"])
    fake = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: fake)
    T.translate(work, provider="fake", src="Hebrew", tgt="English", chunk_chars=3000)
    parts = _sent(fake)
    assert len(parts) >= 3 and all(p["lang"] == "Aramaic" for p in parts.values())
    assert T.para_lang({"lang": "Klingon"}, "Hebrew") == "" and T.para_lang({}, "Hebrew") == ""
    for sty in STYLES.values():
        assert '"lang"' in sty.system("Hebrew", "English"), sty.id
    assert "{" not in prompt.system("Hebrew", "English").split("Answer with ONLY")[0].replace('{"', "")


def _read_book(tmp_path, script="hebrew", found="aramaic", words=5000):
    from PIL import Image
    tmp_path.mkdir(parents=True, exist_ok=True)
    img = tmp_path / "p.png"
    Image.new("RGB", (100, 100), "white").save(img)
    lib = Library(tmp_path / "lib")
    b = lib.import_files([img], "Sefer")
    b.save_info(script_detected=script, script_why="sample pages")
    b.work.mkdir(parents=True, exist_ok=True)
    (b.work / "language.json").write_text(json.dumps(
        {"script": found, "why": "Aramaic words 9%", "words": {"Hebrew": words * 3 // 5, "Aramaic": words * 2 // 5},
         "pages": {"p001": found}, "differ": []}), encoding="utf-8")
    return lib, b


def test_book_language_from_all_pages_is_suggested(tmp_path):
    lib, b = _read_book(tmp_path)
    sg = jobs.script_suggestion(b)
    assert sg["script"] == "aramaic" and sg["now"].startswith("Hebrew") and sg["reread"] is False
    # left on Auto, and no other OCR models needed: the book follows its pages
    assert jobs.use_read_language(b)["script"] == "aramaic"
    assert jobs.languages(b)[0] == "Aramaic and Hebrew" and jobs.script_suggestion(b) is None
    assert jobs.use_read_language(b) is None


def test_persons_choice_and_other_models_are_only_suggested(tmp_path):
    # the person picked the script: never changed for them
    lib, b = _read_book(tmp_path)
    b.save_info(script="hebrew")
    assert jobs.use_read_language(b) is None and jobs.languages(b)[0] == "Hebrew"
    assert jobs.script_suggestion(b)["script"] == "aramaic"
    jobs.decline_script(b, "aramaic")
    assert jobs.script_suggestion(b) is None                 # said no: not asked again
    # Yiddish needs another OCR model: suggested, with the note that the pages are read again
    lib, b = _read_book(tmp_path / "2", found="yiddish")
    assert jobs.use_read_language(b) is None
    sg = jobs.script_suggestion(b)
    assert sg["script"] == "yiddish" and sg["reread"] is True
    # too little text, the same script, no file: nothing
    lib, b = _read_book(tmp_path / "3", words=100)
    assert jobs.script_suggestion(b) is None
    lib, b = _read_book(tmp_path / "4", found="hebrew")
    assert jobs.script_suggestion(b) is None
    (b.work / "language.json").write_text("not json")
    assert jobs.script_suggestion(b) is None


def test_window_offers_the_language(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError as e:  # no GL libraries on this machine
        pytest.skip(str(e))
    from preserved_translations.desktop import app as A, settings as S
    _ = QApplication.instance() or QApplication([])
    lib, b = _read_book(tmp_path, found="yiddish")
    conf = tmp_path / "conf"
    conf.mkdir()
    (conf / "settings.json").write_text(json.dumps({"library": str(lib.root), "backend": "openai"}))
    monkeypatch.setattr(S, "config_dir", lambda: conf)
    monkeypatch.setattr(S.Settings, "api_key", staticmethod(lambda name: ""))
    monkeypatch.setattr(jobs, "check_setup", lambda *a, **k: [])
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[1:]) or QMessageBox.No)
    w = A.Main()
    try:
        w.list.setCurrentRow(0)
        assert not w.lang_row.isHidden() and "Yiddish" in w.lang_lbl.text() and "Hebrew" in w.lang_lbl.text()
        assert w.b_lang_use.text() == "Use Yiddish" and w.b_lang_keep.text() == "Keep Hebrew"
        w.lang_keep()
        assert w.lang_row.isHidden() and jobs.languages(lib.get(b.id))[0] == "Hebrew"
        lib.get(b.id).save_info(script_declined="")
        w.show_book()
        assert not w.lang_row.isHidden()
        w.lang_use()
        assert jobs.languages(lib.get(b.id))[0] == "Yiddish" and w.lang_row.isHidden()
        assert w.script.currentData() == "yiddish"
    finally:
        w.vflat_timer.stop()
        w.close()
