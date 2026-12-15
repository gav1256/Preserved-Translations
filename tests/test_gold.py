"""The person's own answers as the book's gold set (gold.py): readers scored
per book, rules loosened and tightened by the record, a sample of settled
words checked; the second reader on unclear spots; quote marks book-wide.
Made-up readers only."""
import json

import pytest

from preserved_translations import gold, jobs, spots
from preserved_translations.library import Library

from .test_words import LINE, _book_with_words, _fake_readers, _seg


def _hist(work, notes):
    p = work / "rescan" / "history.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(n, ensure_ascii=False) + "\n" for n in notes), encoding="utf-8")


def _word(i, old, new, how, **kw):
    return {"kind": "word", "key": "p001", "seg": "s1", "line_bbox": [0, 100 * i, 900, 100 * i + 40], "x0": 10, "x1": 90,
            "old": old, "new": new, "how": how, **kw}


def test_only_the_persons_own_answers_are_truth():
    assert gold.by_person("typed") and gold.by_person("right as read (chat)") and gold.by_person("checked")
    assert not gold.by_person("auto: second reader") and not gold.by_person("typed, as on p012")


def test_scores_and_policy_from_the_history(tmp_path):
    work = tmp_path
    notes = []
    # 21 words the readers left: the second reader was sure of another word the list does not know;
    # the person typed that word 20 times and another once
    for i in range(21):
        notes.append(_word(i, f"wosd{i}", f"word{i}" if i else "other", "typed",
                           readings=[["heocr", f"word{i}", True], ["engine", f"wosd{i}", False]]))
    # 3 words a rule settled, then looked at: one right ("checked"), two typed again
    for i in range(30, 33):
        notes.append(_word(i, f"ab{i}", f"ab{i}", "auto: second reader", rule="same-sure",
                           readings=[["heocr", f"ab{i}", True]]))
        notes.append(_word(i, f"ab{i}", f"ab{i}" if i == 30 else f"cd{i}", "checked" if i == 30 else "typed"))
    notes.append(_word(40, "zz", "yy", "typed, as on p001"))                    # a copy: not counted
    notes.append(_word(41, "qq", "qq", "auto: second reader", rule="same-two"))  # not looked at: no truth
    _hist(work, notes)
    g = gold.entries(work)
    assert len(g) == 24 and sum(1 for e in g if e["auto"]) == 3
    sc = gold.scores(work, None, {})
    assert sc["readers"]["heocr"] == {"n": 24, "right": 21} and sc["readers"]["engine"] == {"n": 21, "right": 0}
    assert sc["rules"] == {"same-sure": {"n": 3, "right": 1}}
    assert sc["would"] == {"changed-sure": {"n": 21, "right": 20}}
    pol = gold.policy(work, None, {})
    assert pol == {"off": ["same-sure"], "on": ["changed-sure"], "trust": []}
    # the judge follows it
    J = lambda ocr, rs, p=None: spots.judge_word_rule(ocr, rs, None, {}, p)  # noqa: E731
    assert J("xqzt", [("heocr", "xqat", True)]) is None                         # as shipped: left for the person
    assert J("xqzt", [("heocr", "xqat", True)], pol) == ("xqat", "heocr", "changed-sure")
    assert J("xqzt", [("heocr", "xqat", False)], pol) is None                   # only where it is sure
    assert J("abcd", [("heocr", "abcd", True)]) == ("abcd", "heocr", "same-sure")
    assert J("abcd", [("heocr", "abcd", True)], pol) is None                    # turned off in this book
    assert J("abcd", [("heocr", "abcd", True), ("engine", "abcd", False)], pol) == ("abcd", "heocr", "same-two")
    # too few answers change nothing: 19 of 19 is not yet enough, one wrong check is not enough
    _hist(work, notes[:19] + notes[21:23])
    assert gold.policy(work, None, {}) == {"off": [], "on": [], "trust": []}
    # two wrong in 21 is too many
    notes[1]["new"] = "other"
    _hist(work, notes[:21])
    assert gold.policy(work, None, {})["on"] == []


def test_a_reader_proved_on_spots_is_taken_alone(tmp_path):
    notes = [{"key": f"p{i:03d}", "seg": "s1", "bbox": [0, 0, 500, 60], "old": "Tbe prlests cntered", "how": "picked",
              "new": "The priests entered", "readings": [["dicta", "The priests entered"], ["engine", "Tbe priests"]]}
             for i in range(15)]
    _hist(tmp_path, notes)
    sc = gold.scores(tmp_path)
    assert sc["spots"] == 15 and sc["spot_readers"] == {"dicta": {"n": 15, "right": 15}, "engine": {"n": 15, "right": 0}}
    assert gold.policy(tmp_path)["trust"] == ["dicta"]
    seen = {"the": 3, "priests": 3}                         # one word of three is not known: not enough alone
    ocr, good = "Tbe priests cntered", "The priests entered"
    assert spots.judge(ocr, [("dicta", good)], None, seen) is None
    assert spots.judge(ocr, [("dicta", good)], None, seen, {"dicta"}) == (good, "dicta")
    assert spots.judge(ocr, [("ai", good)], None, seen, {"ai"}) is None          # never an AI model alone


def test_answers_keep_the_readings_and_the_record_is_shown(tmp_path, package, monkeypatch):
    b = _book_with_words(tmp_path, package, bad=((1, 0, "Tbe", 5), (3, 2, "enlered", 9), (5, 4, "tbe", 12),
                                                 (6, 1, "priests", 18)))
    jobs.check_pages(b, quiet=True)
    _fake_readers(monkeypatch, {
        "heocr": {"enlered": ("entered", True), "priests": ("priests", False), "tbe": ("the", False)},
        "engine": {"tbe": ("tke", False)}})
    assert spots.resolve_words(b, ["heocr", "engine"])["settled"] == 2
    notes = gold.notes(b.work)
    assert [(n["new"], n["rule"]) for n in notes] == [("entered", "changed"), ("priests", "same-known")]
    assert notes[0]["readings"] == [["heocr", "entered", True]]
    # the person answers a word the readers left: the note keeps what they read
    tbe = next(w for w in jobs.unclear_words(b) if w["ocr"] == "tbe")
    assert jobs.fix_word(b, tbe, "the", "typed")
    assert gold.notes(b.work)[-1]["readings"] == [["heocr", "the", False], ["engine", "tke", False]]
    # the settled words, a sample of them, and the person's check
    left = gold.settled_words(b)
    assert sorted((e["ocr"], e["was"], e["rule"]) for e in left) == [("entered", "enlered", "changed"),
                                                                    ("priests", "priests", "same-known")]
    smp = gold.sample(b, 10)
    assert len(smp) == 2 and gold.sample(b, 1)[0] == gold.sample(b, 1)[0]
    assert jobs.word_picture(b, smp[0]) is not None
    ent = next(e for e in smp if e["ocr"] == "entered")
    assert gold.check_settled(b, ent)                                             # right
    assert _seg(b, "s3")["text"] == LINE
    pr = next(e for e in gold.settled_words(b) if e["ocr"] == "priests")
    assert gold.check_settled(b, pr, "prlests")                                   # printed otherwise
    assert "prlests" in _seg(b, "s6")["text"] and gold.settled_words(b) == []
    sc = gold.scores(b.work)
    assert sc["rules"] == {"changed": {"n": 1, "right": 1}, "same-known": {"n": 1, "right": 0}}
    assert sc["readers"]["heocr"] == {"n": 3, "right": 2} and sc["readers"]["engine"] == {"n": 1, "right": 0}
    monkeypatch.setattr(gold, "SHOW_MIN", 1)
    lines = gold.report(b)["lines"]
    assert lines[0] == "Second reader right 67% in this book (2 of 3 words you answered)."
    assert "Settled without asking: 1 of the 2 you checked were right." in lines
    # one wrong check turns nothing off
    assert gold.book_policy(b) == {"off": [], "on": [], "trust": []}
    # put back after the page is read again: the person's word, not the reader's
    assert jobs.restore_fixes(b) == 0


def test_a_rule_turned_off_leaves_its_words_for_the_person(tmp_path, package, monkeypatch):
    b = _book_with_words(tmp_path, package, bad=((3, 2, "enlered", 9),))
    jobs.check_pages(b, quiet=True)
    _hist(b.work, [x for i in range(2) for x in (
        _word(50 + i, f"ab{i}", f"cd{i}", "auto: second reader", rule="changed"), _word(50 + i, f"cd{i}", f"ef{i}", "typed"))])
    assert gold.book_policy(b)["off"] == ["changed"]
    _fake_readers(monkeypatch, {"heocr": {"enlered": ("entered", True)}})
    r = spots.resolve_words(b, ["heocr"])
    assert r["settled"] == 0 and r["left"] == 1
    w = jobs.unclear_words(b)[0]
    assert [s["text"] for s in spots.word_suggestions(b, w)] == ["entered"]      # still offered


# --- the second reader on unclear spots ----------------------------------------------
def test_second_reader_bears_out_an_ai_reading():
    ocr = "שמחת חתן וכלה במעוך חשנה ראשונה"
    good = "שמחת חתן וכלה במשך השנה ראשונה"
    assert not spots.ai_borne_out(good, ocr, [("ai", good)])
    assert spots.ai_borne_out(good, ocr, [("heocr", good), ("ai", good)])
    # a word of its own that the second reader did not read: not borne out
    assert not spots.ai_borne_out(good, ocr, [("heocr", good.replace("במשך", "במשר")), ("ai", good)])
    lex = {w: 1 for w in good.split()}
    assert spots.judge(ocr, [("heocr", good), ("ai", good)], lex, {})[0] == good


def test_second_reader_is_tried_first_on_spots(tmp_path, package, monkeypatch):
    from sefer_ocr import second

    from .test_rescan import _book_with_spot
    b = _book_with_spot(tmp_path, package)
    jobs.check_pages(b, quiet=True)
    calls = []
    monkeypatch.setattr(jobs, "languages", lambda book: ("Hebrew", "English"))
    monkeypatch.setattr(second, "available", lambda: True)
    monkeypatch.setattr(second, "Reader", lambda *a, **k: object())
    monkeypatch.setattr(spots, "read_heocr", lambda book, e, rd=None: calls.append("heocr") or "The priests entered from")
    monkeypatch.setattr(spots, "read_dicta", lambda crop, heb: calls.append("dicta") or "")
    monkeypatch.setattr(spots, "read_engine", lambda crop, heb: calls.append("engine") or ["The priests entered from"])
    from sefer_ocr import lexicon
    monkeypatch.setattr(lexicon, "load", lambda: {w: 9 for w in "The priests entered from".split()})
    r = spots.resolve_spots(b, ["dicta", "engine", "heocr"])
    assert calls[0] == "heocr" and r["settled"] == 1 and r["by"] == {"heocr": 1}
    note = gold.notes(b.work)[-1]
    assert note["how"] == "auto: second reader" and note["readings"][0] == ["heocr", "The priests entered from"]
    # jobs.read_spots_with_ai has it in its chain by default
    assert jobs.read_spots_with_ai.__defaults__[0] == ("heocr", "engine")


def test_spot_answer_keeps_the_readings(tmp_path, package, monkeypatch):
    from .test_rescan import _book_with_spot
    b = _book_with_spot(tmp_path, package)
    jobs.check_pages(b, quiet=True)
    monkeypatch.setattr(spots, "read_engine", lambda crop, heb: ["Tbe prlests entcred"])
    assert spots.resolve_spots(b, ["engine"])["left"] == 1
    e = next(e for e in jobs.rescan_report(b)["rescan"] if e["action"] == "unclear")
    jobs.fix_spot(b, e, "The priests entered", "typed")
    assert gold.notes(b.work)[-1]["readings"] == [["engine", "Tbe prlests entcred"]]
    assert gold.scores(b.work)["spot_readers"] == {"engine": {"n": 1, "right": 0}}


# --- quote marks all through the book --------------------------------------------------
def test_marks_added_or_changed_never_taken_away():
    assert spots.marks_kept("השנה", "ה'שנה") and spots.marks_kept('"אשר', "'אשר") and spots.marks_kept("עמ'׳", "עמ'")
    assert not spots.marks_kept("ל'ימי", "לימי") and not spots.marks_kept('"ושמר', "ושמר")
    ws = [{"text": t, "x0": 10 * i, "x1": 10 * i + 8} for i, t in enumerate(["אמר", "השנה", "ל'ימי", "עי", "שלום", "וְאָמַר"])]
    got = [{"s": "אמר", "p": .99}, {"s": "ה׳שנה", "p": .97}, {"s": "לימי", "p": .99}, {"s": "עי'", "p": .5},
           {"s": "שלים'", "p": .99}, {"s": "ואמר'", "p": .99}]
    # sure, the same letters, a mark more: taken. A mark less, not sure, other letters, vowel points: not
    assert spots.quote_candidates(ws, got) == [(1, "ה'שנה")]
    # judge_word's marks rule keeps OCR's word where the reader lost a mark
    assert spots.judge_word("ל'ימי", [("heocr", "לימי", True)], None, {}) == ("ל'ימי", "heocr")


class _Reader:
    """A made-up line reader: the line's own words, with marks of its own on some."""
    says = {"השנה": "ה'שנה", '"אשר': "'אשר", "ל'ימי": "לימי", "עי": "עי'"}

    def read_line(self, im, bbox):
        return [{"s": self.says.get(t, t), "p": 0.99} for t in self.lines[tuple(bbox)]]


def _hebrew_book(tmp_path, package, monkeypatch):
    from sefer_ocr import second
    b = _book_with_words(tmp_path, package, bad=())
    lp = b.work / "layout" / "p001.json"
    lay = json.loads(lp.read_text("utf-8"))
    texts = ["זו השנה הראשונה", 'ברכת "אשר ברא', "לא רק ל'ימי המשתה", "עי באמרו שם"]
    _Reader.lines = {}
    for sg, text in zip(lay["segments"], texts):
        ln = sg["lines"][0]
        toks = text.split()
        ln["text"] = sg["text"] = text
        ln["words"] = [[t, 150 + 100 * i, 240 + 100 * i, 93] for i, t in enumerate(toks)]
        _Reader.lines[tuple(ln["bbox"])] = toks
    lay["segments"] = lay["segments"][:4]
    lp.write_text(json.dumps(lay, ensure_ascii=False), "utf-8")
    (b.work / "translations" / "p001.json").unlink()
    monkeypatch.setattr(jobs, "is_hebrew_letters", lambda book: True)
    monkeypatch.setattr(second, "available", lambda: True)
    monkeypatch.setattr(second, "Reader", lambda *a, **k: _Reader())
    return b


def test_quote_marks_taken_book_wide(tmp_path, package, monkeypatch):
    b = _hebrew_book(tmp_path, package, monkeypatch)
    dry = spots.quote_marks(b, write=False)
    assert [(e["ocr"], e["new"]) for e in dry["found"]] == [("השנה", "ה'שנה"), ('"אשר', "'אשר"), ("עי", "עי'")]
    assert _seg(b, "s1")["text"] == "זו השנה הראשונה"                              # nothing written yet
    r = spots.quote_marks(b)
    assert r == {"changed": 3, "pages": 1, "lines": 4}
    assert _seg(b, "s1")["text"] == "זו ה'שנה הראשונה" and _seg(b, "s2")["text"] == "ברכת 'אשר ברא"
    assert _seg(b, "s3")["text"] == "לא רק ל'ימי המשתה"                            # a mark is never taken away
    fx = _seg(b, "s4")["lines"][0]["word_fixes"][0]
    assert (fx["was"], fx["text"], fx["by"]) == ("עי", "עי'", "auto: second reader")
    assert {n["rule"] for n in gold.notes(b.work)} == {"quotes"}
    # a page is read once; the settled marks can be checked like any settled word
    assert spots.quote_marks(b) == {"changed": 0, "pages": 0, "lines": 0}
    assert len(gold.settled_words(b)) == 3
    # put back when the page is read again
    lay = json.loads((b.work / "layout" / "p001.json").read_text("utf-8"))
    for sg in lay["segments"]:
        ln = sg["lines"][0]
        ln["text"] = sg["text"] = ln.pop("ocr_text", ln["text"])
        ln.pop("word_fixes", None)
    (b.work / "layout" / "p001.json").write_text(json.dumps(lay, ensure_ascii=False), "utf-8")
    assert jobs.restore_fixes(b) == 3 and _seg(b, "s1")["text"] == "זו ה'שנה הראשונה"


def test_quote_marks_leave_translated_pages_and_follow_the_record(tmp_path, package, monkeypatch):
    b = _hebrew_book(tmp_path, package, monkeypatch)
    (b.work / "translations" / "p001.json").write_text("{}", encoding="utf-8")
    assert spots.quote_marks(b)["pages"] == 0                                    # translated: left as it is
    (b.work / "translations" / "p001.json").unlink()
    # the person found two of the marks wrong: the rule is off for this book
    _hist(b.work, [x for i in range(2) for x in (
        _word(50 + i, f"אב{i}", f"א'ב{i}", "auto: second reader", rule="quotes"), _word(50 + i, f"א'ב{i}", f"אב{i}", "typed"))])
    assert gold.book_policy(b)["off"] == ["quotes"]
    assert spots.quote_marks(b)["changed"] == 0 and _seg(b, "s1")["text"] == "זו השנה הראשונה"


def test_quote_marks_report_pages_and_keep_what_is_done_when_stopped(tmp_path, package, monkeypatch):
    from preserved_translations.errors import Stopped
    b = _hebrew_book(tmp_path, package, monkeypatch)
    seen = []
    r = spots.resolve(b, ["heocr"], progress=lambda d, t, note="": seen.append((d, t)))
    assert r["quotes"]["changed"] == 3 and seen == [(0, 1), (1, 1)]

    def stop(d, t, note=""):
        raise Stopped()
    (b.work / "rescan" / "quotes.json").unlink()
    with pytest.raises(Stopped):
        spots.quote_marks(b, progress=stop)
    assert json.loads((b.work / "rescan" / "quotes.json").read_text("utf-8")) == {}
