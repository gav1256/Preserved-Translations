"""A book in up to three languages: its own and two others (scripts.also),
found from the pages or picked, which OCR models they bring and what the
translator is told."""
import json

import pytest

from preserved_translations import jobs, scripts
from preserved_translations.library import Library
from preserved_translations.translate import also_note, para_lang


def _book(tmp_path, **info):
    from PIL import Image
    tmp_path.mkdir(parents=True, exist_ok=True)
    img = tmp_path / "p.png"
    Image.new("RGB", (100, 100), "white").save(img)
    b = Library(tmp_path / "lib").import_files([img], "T")
    b.save_info(**info)
    return b


def ids(info):
    return [sc.id for sc in scripts.also(info)]


def test_auto_takes_what_was_found_while_the_main_language_is_auto():
    info = {"script": "auto", "script_detected": "hebrew", "also_detected": ["yiddish", "english", "latin"]}
    assert ids(info) == ["yiddish", "english"]          # at most two
    assert ids({**info, "also": ["latin", "auto"]}) == ["latin", "yiddish"]
    assert ids({**info, "also": ["none", "auto"]}) == ["yiddish"]
    assert ids({**info, "also": ["none", "none"]}) == []
    # the book's own language is never one of its others
    assert ids({**info, "also_detected": ["hebrew", "aramaic"]}) == ["aramaic"]


def test_picking_the_main_language_alone_reads_only_it():
    """The person picks the book's language and no other: only that language
    is read, whatever the pages showed."""
    info = {"script": "hebrew", "script_detected": "hebrew", "also_detected": ["yiddish", "english"]}
    assert ids(info) == []
    assert ids({**info, "also": ["latin", "auto"]}) == ["latin"]


def test_other_languages_bring_their_ocr_models(tmp_path):
    b = _book(tmp_path, script="auto", script_detected="hebrew")
    assert "also" not in jobs.ocr_options(b)        # Auto: the engine may still look (Hebrew in a Latin book)
    b.save_info(script="hebrew")
    assert jobs.ocr_options(b)["also"] == []         # picked alone: that language only
    b.save_info(also=["yiddish", "latin"])
    assert jobs.ocr_options(b)["also"] == ["Yiddish", "Latin"]
    # Aramaic in a Hebrew book is read with the models the book has: no change, no reading again
    b.save_info(also=["aramaic", "none"])
    assert jobs.ocr_options(b)["also"] == []
    # Rashi-script commentary in a modern Hebrew book turns the Rashi reader on
    b.save_info(script="modern", also=["rashi", "none"])
    assert jobs.ocr_options(b)["rashi_mode"] == "auto"
    # Hebrew quotations in an English book
    b.save_info(script="english", also=["hebrew", "none"])
    assert jobs.ocr_options(b) == {"hebrew_model": "rivok", "rashi_mode": "off", "adapt": "off",
                                   "source": "English", "also": ["Hebrew"]}
    assert not jobs.is_hebrew_letters(b)


def test_the_translator_is_told_the_other_languages(tmp_path):
    b = _book(tmp_path, script="hebrew", script_detected="hebrew", also=["latin", "english"], target="English")
    assert jobs.languages(b) == ("Hebrew", "English")
    assert jobs.also_languages(b) == ["Latin", "English"]
    note = also_note("Hebrew", "English", ["Latin", "English"])
    assert "Latin" in note and "Translate the passages in Latin into English" in note
    assert "already in English stay" in note
    assert also_note("Hebrew", "English", []) == "" and also_note("Hebrew", "English", ["Hebrew"]) == ""
    assert para_lang({"lang": "Latin"}, "Hebrew") == "Latin" and para_lang({"lang": "Hebrew"}, "Hebrew") == ""
    # an English book is translated into Hebrew by default, as before
    e = _book(tmp_path / "e", script="english", target="Hebrew")
    assert jobs.languages(e) == ("English", "Hebrew")


def _layout(work, name, texts, alphabet=None):
    (work / "layout").mkdir(parents=True, exist_ok=True)
    lay = {"segments": [{"id": f"s{i}", "kind": "text", "text": t} for i, t in enumerate(texts)], "paragraphs": []}
    if alphabet:
        lay["alphabet"] = alphabet
    (work / "layout" / f"{name}.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")


def test_other_languages_are_found_in_the_read_pages(tmp_path):
    pytest.importorskip("sefer_ocr.alphabets")
    work = tmp_path / "w"
    heb = "והנה כאשר נתבונן בדברי חכמינו זכרונם לברכה נראה כי כל הענין הזה תלוי " * 20
    lat = "Gallia est omnis divisa in partes tres quarum unam incolunt Belgae quod autem sunt etiam " * 6
    _layout(work, "p1", [heb, lat])
    _layout(work, "p2", [heb])
    (work / "language.json").write_text(json.dumps({"words": {"Hebrew": 300, "Yiddish": 40}}), encoding="utf-8")
    got = scripts.found_in_pages(work, {"script_detected": "hebrew"})
    assert got["also"] == ["latin"], got
    # enough Yiddish in a Hebrew book
    (work / "language.json").write_text(json.dumps({"words": {"Hebrew": 300, "Yiddish": 90}}), encoding="utf-8")
    assert scripts.found_in_pages(work, {"script_detected": "hebrew"})["also"] == ["yiddish", "latin"]
    # a page read as another language counts too; a book in one language finds nothing
    _layout(work, "p3", ["The approbation"], {"language": "English", "model": "eng", "book": "Hebrew"})
    one = tmp_path / "one"
    _layout(one, "p1", [heb])
    assert scripts.found_in_pages(one, {"script_detected": "hebrew"})["also"] == []


def test_found_languages_are_kept_for_the_auto_slots(tmp_path, monkeypatch):
    b = _book(tmp_path, script_detected="hebrew")
    monkeypatch.setattr(scripts, "found_in_pages", lambda work, info: {"also": ["yiddish"], "why": "t"})
    assert jobs.find_other_languages(b) == ["yiddish"]
    assert b.info["also_detected"] == ["yiddish"] and jobs.also_languages(b) == ["Yiddish"]


def test_sample_classifier_finds_yiddish_in_a_hebrew_book():
    lines = [("והנה כאשר נתבונן בדברי חכמינו זכרונם לברכה נראה כי כל הענין הזה תלוי בכוונת הלב " * 3, "")] * 8
    lines += [("און דער רבי האט געזאגט אז מען דארף זיך שטארקן", "")] * 2
    res = scripts.classify(lines)
    assert res["script"] == "hebrew" and "yiddish" in res["also"]
