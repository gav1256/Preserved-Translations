"""AI guesses for poor scans (guesses.py): opt-in, after every reader; each
guessed word in {curly braces} in the book's text and its translation."""
import json

from preserved_translations import gold, guesses, jobs, spots
from preserved_translations import translate as T

from .test_rescan import _book_with_spot
from .test_translate_chunks import Fake, make_work


def test_bracket_marks_only_what_ocr_did_not_read():
    assert guesses.bracket("The priests entered from", "Tbe priests enlered frorn") == \
        "{The} priests {entered from}"
    assert guesses.bracket("The priests entered", "The priests entered") == "The priests entered"
    # punctuation stays outside; a geresh stays with its word; the model's own braces are dropped
    assert guesses.bracket("(שמחה), וכו'", "(שטחה), וכר") == "({שמחה}), {וכו'}"
    assert guesses.bracket("{a} b.", "x b.") == "{a} b."
    assert guesses.bracket("[one] two", "") == "[{one}] {two}"      # printed brackets stay outside


def test_translation_check_and_book_list(tmp_path):
    guesses.note(tmp_path, "p001", "{The} priests {entered from}")
    groups = guesses.all_groups(tmp_path)
    assert groups == {"{The}", "{entered from}"}
    src = "{The} priests {entered from} the east [printed]"
    assert guesses.found(groups, src) == ["{The}", "{entered from}"]      # printed brackets are not guesses
    assert guesses.check(src, "The priests came in", groups)
    assert guesses.check(src, "{The} priests {came in} from the east [printed]", groups) == []
    assert guesses.check("no guesses here {printed}", "none", groups) == []
    assert guesses.unbracket(tmp_path, "p001", "{The} priests {entered from} {x}") == "The priests entered from {x}"


def _spot_book(tmp_path, package, monkeypatch):
    b = _book_with_spot(tmp_path, package)
    jobs.check_pages(b, quiet=True)
    monkeypatch.setattr(spots, "read_engine", lambda crop, heb: ["Tbe pr1ests enlered frorn"])
    return b


def test_spot_no_reader_can_read_gets_the_ai_guess_in_brackets(tmp_path, package, monkeypatch):
    b = _spot_book(tmp_path, package, monkeypatch)
    asked = []
    monkeypatch.setattr(spots, "read_ai", lambda crop, heb, backend, **kw: asked.append("strict") or "")
    monkeypatch.setattr(guesses, "read_guess",
                        lambda crop, heb, backend, ocr="", **kw: asked.append(("guess", ocr)) or
                        "The pr1ests entered from")
    # off (the default): the spot stays for the person, and nothing is guessed
    r = spots.resolve_spots(b, ["engine", "ai"], ai="anthropic", model="m")
    assert r["left"] == 1 and "guessed" not in r and asked == ["strict"]
    # on: the AI model's guess goes in, with what OCR did not read in brackets
    asked.clear()
    r = spots.resolve(b, ["engine", "ai"], ai="anthropic", guess=True, model="m")
    assert r["guessed"] == 1 and r["left"] == 0 and r["settled"] == 0
    assert asked == ["strict", ("guess", "Tbe pr1ests enlered frorn")]
    seg = json.loads((b.work / "layout" / "p001.json").read_text())["segments"][-1]
    assert seg["text"] == "{The} pr1ests {entered from}" and seg["fixed_by"] == guesses.HOW
    assert guesses.load(b.work) == {"p001": ["{The}", "{entered from}"]}
    # listed with what was settled without asking; said right, it loses its brackets
    row = next(e for e in gold.settled_spots(b) if e["seg"] == seg["id"])
    assert row["rule"] == "guess" and row["by"] == "AI guess"
    assert gold.check_settled(b, row)
    seg = json.loads((b.work / "layout" / "p001.json").read_text())["segments"][-1]
    assert seg["text"] == "The pr1ests entered from" and seg["fixed_by"] == "checked"
    assert gold.scores(b.work)["rules"] == {"guess": {"n": 1, "right": 1}}


def test_guess_needs_an_ai_model_and_an_unreadable_guess_changes_nothing(tmp_path, package, monkeypatch):
    b = _spot_book(tmp_path, package, monkeypatch)
    monkeypatch.setattr(guesses, "read_guess", lambda *a, **k: (_ for _ in ()).throw(AssertionError("asked")))
    assert spots.resolve_spots(b, ["engine"], guess=True)["left"] == 1        # no AI model: no guesses
    monkeypatch.setattr(spots, "read_ai", lambda *a, **k: "")
    monkeypatch.setattr(guesses, "read_guess", lambda *a, **k: "")
    r = spots.resolve_spots(b, ["engine", "ai"], ai="anthropic", guess=True)
    assert r["left"] == 1 and r["guessed"] == 0


def test_word_no_reader_can_read_gets_the_ai_guess(tmp_path, package, monkeypatch):
    from .test_words import _book_with_words, _fake_readers, _seg
    b = _book_with_words(tmp_path, package, bad=((3, 2, "enlered", 9),))
    jobs.check_pages(b, quiet=True)
    _fake_readers(monkeypatch, {"heocr": {"enlered": ("enlerod", False)}})
    monkeypatch.setattr(spots._WordReaders, "guess", lambda self, e: "entered")
    r = spots.resolve_words(b, ["heocr", "ai"], ai="anthropic", guess=False)
    assert r["left"] == 1 and "guessed" not in r
    r = spots.resolve_words(b, ["heocr", "ai"], ai="anthropic", guess=True)
    assert r["guessed"] == 1 and r["left"] == 0
    assert _seg(b, "s3")["text"] == "The priests {entered} from the east in the morning"
    assert guesses.load(b.work) == {"p001": ["{entered}"]}


def test_translation_is_told_and_checked_to_keep_the_brackets(tmp_path, monkeypatch):
    text = "{The} priests {entered from} the east " + "word " * 40
    work = make_work(tmp_path, [[text, "no guess here " * 10]])
    guesses.note(work, "page_001", text)
    p = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: p)
    T.translate(work, "openai", src="Hebrew", tgt="English")
    reqs = [r for _, r in p.calls]
    assert reqs[0]["ai_guesses"]["words"] == ["{The}", "{entered from}"]
    assert "curly braces" in reqs[0]["ai_guesses"]["rule"]
    # the fake drops the braces: it is asked again, and what is still wrong is listed
    assert len(reqs) >= 2 and "AI-guessed" in reqs[1]["note"]
    flags = json.loads((work / "audit" / "flags.json").read_text(encoding="utf-8"))
    assert any("AI-guessed" in w for ws in flags.values() for v in ws.values() for w in v)
