"""What a book is written in (scripts.py): classifying sample text, the
models and language each choice gives (no OCR)."""
import json
from pathlib import Path

import pytest

from preserved_translations import jobs, scripts
from preserved_translations.library import Library

SAMPLES = json.loads((Path(__file__).with_name("script_samples.json")).read_text(encoding="utf-8"))


def lines(text, reader=""):
    words = text.split()
    return [(" ".join(words[i:i + 8]), reader) for i in range(0, len(words), 8)]


@pytest.mark.parametrize("sid", ["hebrew", "aramaic", "biblical", "modern", "yiddish"])
def test_classify_sample_texts(sid):
    assert scripts.classify(lines(SAMPLES[sid]))["script"] == sid


def test_classify_rashi_script_and_english():
    assert scripts.classify(lines(SAMPLES["hebrew"], "DictaRashi"))["script"] == "rashi"
    assert scripts.classify(lines("The Temple courtyard was surrounded by a wall. " * 20))["script"] == ""


def test_script_choice_sets_ocr_models_and_language(tmp_path, monkeypatch):
    from PIL import Image
    img = tmp_path / "p.png"
    Image.new("RGB", (100, 100), "white").save(img)
    lib = Library(tmp_path / "lib")
    b = lib.import_files([img], "Pninei Simcha")
    monkeypatch.setattr(scripts, "detect", lambda inputs: {"script": "aramaic", "why": "test"})
    assert jobs.detect_script(b)["script"] == "aramaic"
    b = lib.get(b.id)
    assert jobs.languages(b) == ("Aramaic and Hebrew", "English")
    assert jobs.ocr_options(b) == {"hebrew_model": "rivok", "rashi_mode": "auto", "adapt": "auto"}
    b.save_info(script="yiddish")  # the person's choice wins over what was found
    assert jobs.languages(b)[0] == "Yiddish" and jobs.ocr_options(b)["hebrew_model"] == "yiddish"
    b.save_info(script="rashi")
    assert jobs.ocr_options(b)["rashi_mode"] == "all" and jobs.is_hebrew_letters(b)
    # detection runs once
    monkeypatch.setattr(scripts, "detect", lambda inputs: pytest.fail("detected twice"))
    jobs.detect_script(b)


def test_set_aside_reading_moves_not_deletes(tmp_path):
    from PIL import Image
    img = tmp_path / "p.png"
    Image.new("RGB", (100, 100), "white").save(img)
    b = Library(tmp_path / "lib").import_files([img], "T")
    assert jobs.set_aside_reading(b) is None
    (b.work / "layout").mkdir(parents=True)
    (b.work / "layout" / "p.json").write_text("{}")
    (b.work / "translations").mkdir()
    (b.work / "translations" / "p.json").write_text("{}")
    dest = jobs.set_aside_reading(b)
    assert (dest / "layout" / "p.json").exists() and (dest / "translations" / "p.json").exists()
    assert not (b.work / "layout").exists()
