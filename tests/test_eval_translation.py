"""The translation score (tools/eval_translation.py) with made-up text and
fake models: no network, no book text."""
import argparse
import importlib.util
import json
from pathlib import Path

import pytest

from preserved_translations import translate as T

_spec = importlib.util.spec_from_file_location(
    "eval_translation", Path(__file__).resolve().parent.parent / "tools" / "eval_translation.py")
E = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(E)

HE = ["אמר רבי עקיבא שלשה דברים הם שנאמר (שמות כ, ג) לא יהיה לך אלהים אחרים על פני ועוד נאמר (ברכות דף י\"ב) כל האומר",
      "ועוד אמר משה לישראל שמרו את השבת כי היא קדושה לכם ומי שאינו שומר אותה חייב מיתה בשנת 1840 נדפס הספר הזה"]
EN = ["Rabbi Akiva said: there are three things, as it is said (Exodus 20:3), You shall have no other gods before Me. "
      "It is also said (Berakhot 12a) that whoever says this is praised.",
      "Moshe also said to Israel: keep Shabbat, for it is holy to you. Whoever does not keep it is liable to death. "
      "This book was printed in 1840."]


def passage(ref="Test 1", genre="mishnah"):
    return {"ref": ref, "title": "Test", "categories": ["Mishnah"], "genre": genre, "he": list(HE), "en": list(EN),
            "he_version": "v", "he_licence": "CC0", "en_version": "w", "en_licence": "CC-BY"}


def test_chrf():
    assert E.chrf("the cat sat", "the cat sat") == pytest.approx(100)
    assert E.chrf("", "the cat sat") == 0
    near, far = E.chrf("the cat sat down", "the cat sat"), E.chrf("a dog ran off", "the cat sat")
    assert 50 < near < 100 and far < 30
    assert 50 < E.chrf("the cat sat down", "the cat sat", word_order=2) < 100 and E.chrf("x y", "x y", word_order=2) > 99


def test_hebrew_numerals_and_citations():
    assert [E.gematria(x) for x in ("א", "י״ב", "קכ\"ג", "ט\"ו", "שלום", "אב")] == [1, 12, 123, 15, None, None]
    assert E.citations("נאמר (שמות כ, ג) ועוד (ברכות דף י\"ב) וגם (עיין שם) וכן (פירוש אחר)") == [[20, 3], [12]]
    assert E.citations("(תהלים קי״ט, ק״ה)") == [[119, 105]]


def test_clean_and_licence():
    assert E.clean('a<sup class="x">1</sup><i class="footnote">note</i> <b>b</b>&nbsp;c') == "a b c"
    assert E.licence_ok("CC-BY-NC") and E.licence_ok("Public Domain")
    assert not E.licence_ok("Copyright: JPS") and not E.licence_ok(None)


def test_paragraph_scores():
    good = E.score_paragraph(HE[0], EN[0])
    assert good["returned"] and good["length_ok"] and good["no_hebrew_left"]
    assert (good["citations"], good["citations_kept"]) == (2, 2)
    assert (good["ref_numbers"], good["ref_numbers_kept"]) == (3, 3)
    bad = E.score_paragraph(HE[0], "Rabbi Akiva said three things, as it is said in Exodus. שנאמר לא יהיה")
    assert bad["citations_kept"] == 0 and bad["ref_numbers_kept"] == 0 and not bad["no_hebrew_left"]
    assert not E.score_paragraph(HE[0], "Short.")["length_ok"]
    n = E.score_paragraph(HE[1], "It was printed in 1841.")
    assert (n["numbers"], n["numbers_kept"]) == (1, 0)
    assert not E.score_paragraph(HE[0], "")["returned"]
    added = E.score_paragraph("ונאמר לא תרצח ועוד", "It is said, \"You shall not murder\" (Exodus 20:13), and so on.")
    assert (added["refs_src"], added["refs_out"]) == (0, 1) and good["refs_out"] == 2


def test_glossary_and_consistency():
    fixed = [{"source": "שבת", "target": "Shabbos"}, {"source": "משה", "target": "Moshe (Rabbeinu)"}]
    assert E.glossary_hits(fixed, HE[1], "Moshe told them to keep Shabbos") == (2, 2, [])
    en = EN[1].replace("Moshe", "Moses").replace("Shabbat", "the Sabbath")
    assert E.glossary_hits(fixed, HE[1], en) == (2, 0, ["משה", "שבת"])
    a = {"source": [HE[1]], "translation": [en], "terms": [{"source": "קדושה", "target": "holiness"}]}
    b = {"source": [HE[1]], "translation": ["Moshe told Yisrael to keep Shabbos."],
         "terms": [{"source": "קדושה", "target": "sanctity"}]}
    c = E.consistency([a, a, b])
    assert c["probe_words"] == 3 and c["probe_consistency"] == pytest.approx(6 / 9, abs=1e-3)
    assert set(c["mixed"]) == {"משה", "שבת", "ישראל"} and c["own_terms_two_renderings"] == ["קדושה"]
    assert E.consistency([a, a])["probe_consistency"] == 1


def test_ocr_noise_is_repeatable_and_light():
    a, b = E.ocr_noise("שָׁלוֹם " + HE[0], 0.05, "k"), E.ocr_noise("שָׁלוֹם " + HE[0], 0.05, "k")
    assert a == b != HE[0] and "ָ" not in a
    assert E.ocr_noise(HE[0], 0.0, "k") == HE[0]
    assert abs(len(a) - len(HE[0]) - 5) < 0.15 * len(HE[0])


def test_fetch_passage_takes_a_free_version_and_pairs_segments():
    calls = []

    def get(url):
        calls.append(url)
        if "all" not in url:  # the primary English version is not free to use
            return {"indexTitle": "Book", "categories": ["Mishnah"], "versions": [
                {"language": "he", "license": "Public Domain", "versionTitle": "H", "text": [HE[0], HE[1], ""]},
                {"language": "en", "license": "Copyright: X", "versionTitle": "C", "text": ["x", "y", "z"]}]}
        return {"versions": [
            {"language": "en", "license": "Copyright: X", "versionTitle": "C", "text": ["x", "y", "z"]},
            {"language": "en", "license": "CC-BY", "versionTitle": "Free", "text": [EN[0] + "<sup>1</sup>", EN[1], "z"]}]}
    p = E.fetch_passage("Book 1", get)
    assert len(calls) == 2 and p["en_version"] == "Free" and p["he_version"] == "H"
    assert p["he"] == HE and p["en"] == [EN[0], EN[1]] and p["title"] == "Book"
    only = {"versions": [{"language": "he", "license": "CC0", "text": HE}]}
    assert E.fetch_passage("Book 2", lambda url: only) is None


class FakeModel:
    """Answers translation requests from a table by source text."""

    def __init__(self, table):
        self.table, self.calls = table, []

    def complete(self, system, user):
        req = json.loads(user)
        self.calls.append(req)
        return json.dumps({"translations": {p["id"]: self.table[p["text"]] for p in req["paragraphs"]},
                           "terms": [{"source": "שבת", "target": "Shabbat"}]})


def args(tmp_path, **kw):
    base = dict(cache=str(tmp_path / "cache"), manifest=str(tmp_path / "manifest.json"), provider="fake", model="m1",
                style="general", glossary=None, chunk_chars=None, edit_pass=False, audit_pass=False, src="Hebrew",
                profile="given", noise=0.0, strip_points=False, per_genre=None, genres="", limit=None, judge=False,
                judge_provider="fakejudge", judge_model=None, judge_no_reference=False, fresh_judge=False,
                max_requests=None, max_judge_requests=None, fresh=False, jobs=1, out=str(tmp_path / "out"))
    base.update(kw)
    return argparse.Namespace(**base)


def put_passages(tmp_path, passages):
    rows = []
    for p in passages:
        E.write_json(tmp_path / "cache" / "passages" / (E.sha(p["ref"]) + ".json"), p)
        rows.append({"ref": p["ref"], "genre": p["genre"], "hash": E.passage_hash(p)})
    E.write_json(tmp_path / "manifest.json", {"passages": rows})


class FakeJudge:
    """Reports an omission when a paragraph is much shorter than the source
    and an accuracy error when 1840 is not in the second paragraph."""

    def __init__(self):
        self.calls = 0

    def complete(self, system, user):
        self.calls += 1
        assert "MQM" in system
        errs = []
        for p in json.loads(user)["paragraphs"]:
            if len(p["translation"]) < len(p["source"]):
                errs.append({"id": p["id"], "category": "omission", "severity": "major", "source": "", "translation": "",
                             "why": "a sentence is missing"})
            if "1840" in p["source"] and "1840" not in p["translation"]:
                errs.append({"id": p["id"], "category": "accuracy", "severity": "critical", "source": "1840",
                             "translation": "", "why": "wrong year"})
        return json.dumps({"errors": errs + [{"id": "p1", "category": "taste", "severity": "minor"}]})


def test_run_goes_through_the_real_translate_path_and_keeps_results(tmp_path, monkeypatch, capsys):
    put_passages(tmp_path, [passage("Test 1", "mishnah"), passage("Other 2", "gemara")])
    model, judge = FakeModel(dict(zip(HE, EN))), FakeJudge()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: model)
    monkeypatch.setattr(E, "judge_provider", lambda a: judge)
    a = args(tmp_path, judge=True)
    assert E.cmd_run(a) == 0
    assert T.get_provider("x") is model  # the wrapper is taken off again
    # the app's own request: its system prompt's payload, the given profile, both paragraphs in one chunk
    assert len(model.calls) == 2 and [p["id"] for p in model.calls[0]["paragraphs"]] == ["p1", "p2"]
    assert model.calls[0]["book"]["title"] == "Test"
    # a new book gets the type's conventions, sent as whole sentences in every request
    assert any("Hashem" in c for c in model.calls[0]["book"]["conventions"])
    s = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert set(s["summary"]) == {"mishnah", "gemara", "ALL"} and s["requests"] == {"translate": 2, "judge": 2}
    al = s["summary"]["ALL"]
    assert al["chrf"] == pytest.approx(100) and al["det_score"] == 100 and al["mqm"] == 100 and al["overall"] == 100
    assert "Rabbi Akiva" not in json.dumps(s)  # numbers and refs only
    assert "| ALL |" in capsys.readouterr().out
    # a second run costs nothing: translations and judge answers are kept
    assert E.cmd_run(a) == 0 and len(model.calls) == 2 and judge.calls == 2
    # another model is another configuration
    assert E.cmd_run(args(tmp_path, model="m2", max_requests=1)) == 0 and len(model.calls) == 3
    s2 = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert s2["stopped"] and len(s2["passages"]) == 1  # the request limit stopped it after one passage


def test_bad_translation_scores_lower_and_judge_is_scored(tmp_path, monkeypatch):
    put_passages(tmp_path, [passage()])
    bad = {HE[0]: "Rabbi Akiva said three things.", HE[1]: "Moses told Israel to keep the Sabbath; it was printed in 1841 "
           "and whoever does not keep it is liable to death, for it is holy to you all."}
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: FakeModel(bad))
    monkeypatch.setattr(E, "judge_provider", lambda a: FakeJudge())
    assert E.cmd_run(args(tmp_path, judge=True)) == 0
    s = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    row = s["passages"][0]
    assert row["citations_kept"] == 0 and row["numbers_kept"] == 0 and row["chrf"] < 60
    words = sum(len(x.split()) for x in HE)
    assert row["mqm"] == pytest.approx(100 * (1 - 15 / words), abs=0.01)  # major 5 + critical 10; "taste" is dropped
    assert s["summary"]["ALL"]["det_score"] < 80
    # "Moses" and "Sabbath" in a book that writes Moshe and Shabbat: counted, and listed by passage
    assert row["conventions_kept"] == 0.5 and any("Moses" in w for w in row["convention_slips"])
    assert s["config"]["conventions"]["divine_name"] == "hashem"
    # what the free check found on any answer of the passage (the reasons for a second request) is kept
    assert any("much shorter" in w for w in row["check_found"]) and any("Moses" in w for w in row["check_found"])
    assert T.chk.check.__module__ == "preserved_translations.check"   # the wrapper is taken off again
    out = tmp_path / "cmp"
    E.write_json(out / "summary.json", s)
    assert E.cmd_compare(argparse.Namespace(a=str(tmp_path / "out"), b=str(out))) == 0


def test_seeded_errors_and_calibration(tmp_path, monkeypatch, capsys):
    text = ["First he said one thing. Then the sages answered him that it is permitted on that day. And so it was.",
            "There were 12 of them."]
    om, info = E.seed_error(text, "omission", "s")
    assert info["kind"] == "omission" and "sages answered" in info["was"] and "sages" not in om[0] and om[1] == text[1]
    nu, info = E.seed_error(text, "number", "s")
    assert info["id"] == "p2" and info["was"] == "12" and nu[1] != text[1]
    fl, info = E.seed_error(text, "flip", "s")
    assert "forbidden" in fl[0] and info["was"] == "permitted"
    assert E.seed_error(["No place for it."], "number", "s") is None
    seed = {"id": "p1", "kind": "omission", "was": "x", "now": ""}
    err = {"id": "p1", "category": "omission", "severity": "major", "source": "", "translation": "", "why": ""}
    assert E.caught(seed, [], [err]) and not E.caught(seed, [err], [err]) and E.caught(seed, [err], [err, err])
    assert not E.caught(dict(seed, id="p2"), [], [err])
    num = {"id": "p1", "kind": "number", "was": "12", "now": "15"}
    assert E.caught(num, [], [dict(err, category="accuracy", translation="15 of them")])

    put_passages(tmp_path, [passage()])
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: FakeModel(dict(zip(HE, EN))))
    judge = FakeJudge()
    monkeypatch.setattr(E, "judge_provider", lambda a: judge)
    assert E.cmd_run(args(tmp_path, judge=True)) == 0
    a = args(tmp_path, from_run=str(tmp_path / "out"), n=3)
    assert E.cmd_calibrate(a) == 0
    cal = json.loads((tmp_path / "out" / "calibration.json").read_text(encoding="utf-8"))
    assert cal["cases"] == 1 and cal["recall"] == 1.0 and cal["detail"][0]["penalty_after"] > 0


def test_choose_spreads_over_books():
    ps = [dict(passage(f"A {i}"), title="A") for i in range(3)] + [dict(passage("B 1"), title="B")]
    assert [p["ref"] for p in E.choose(ps, 2)] == ["A 0", "B 1"]
    assert len(E.choose(ps, None)) == 4 and E.choose(ps, 2, {"gemara"}) == []


def test_conventions_of_a_run_and_compare_rescoring(tmp_path, monkeypatch, capsys):
    """--convention sets the book's choice (another configuration, sent in the
    request); compare works the free scores out again for both runs."""
    put_passages(tmp_path, [passage()])
    old = {HE[0]: EN[0], HE[1]: EN[1].replace("Moshe", "Moses").replace("Shabbat", "the Sabbath")}
    m1, m2 = FakeModel(old), FakeModel(dict(zip(HE, EN)))
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: m1)
    a = args(tmp_path, convention=["names=english", "terms=english"], out=str(tmp_path / "a"))
    assert E.cmd_run(a) == 0 and len(m1.calls) == 1  # no slip under these choices: nothing asked again
    conv = m1.calls[0]["book"]["conventions"]
    assert any("Moses" in c and "never Moshe" in c for c in conv) and any("Hashem" in c for c in conv)
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: m2)
    assert E.cmd_run(args(tmp_path, out=str(tmp_path / "b"))) == 0 and len(m2.calls) == 1
    capsys.readouterr()
    assert E.cmd_compare(argparse.Namespace(a=str(tmp_path / "a"), b=str(tmp_path / "b"))) == 0
    out = capsys.readouterr().out
    assert "worked out again over the 1 passages" in out and "conventions_kept" in out
    al = [c.strip() for c in [x for x in out.splitlines() if x.startswith("| ALL")][0].split("|")]
    assert "0.50" in al and "+0.50" in al  # run a judged by run b's conventions (Moshe, Shabbat)


def test_a_request_turned_away_as_busy_is_not_counted():
    class RateLimitError(Exception):
        pass

    class Busy:
        n = 0

        def complete(self, system, user):
            self.n += 1
            if self.n < 3:
                raise RateLimitError("slow down")
            return "{}"
    state = {"n": 0, "limit": 1}
    c = E.Counter_(Busy(), state)
    for _ in range(2):
        with pytest.raises(RateLimitError):
            c.complete("s", "u")
    assert state["n"] == 0 and c.complete("s", "u") == "{}" and state["n"] == 1
    with pytest.raises(E.Budget):
        c.complete("s", "u")


# ---------------------------------------------------------------- planted note markers, language hints, the judge's withdrawals

class MarkerModel:
    """Gives every [^x] back at the same share of the text; can lose one."""

    def __init__(self, lose_first=False):
        self.lose_first, self.calls = lose_first, []

    def complete(self, system, user):
        import re
        req = json.loads(user)
        self.calls.append(req)
        out, lose = {}, self.lose_first
        for p in req["paragraphs"]:
            words = []
            for w in p["text"].split():
                m = re.match(r"\[\^[^\]]+\]", w)
                if m:
                    if not lose:
                        words.append(m.group(0))
                    lose = False
                else:
                    words.append("word" + ("." if w.endswith((".", ":")) else ""))
            out[p["id"]] = " ".join(words)
        return json.dumps({"translations": out, "terms": []})


LONG = ["ויאמר משה אל העם זכור את היום הזה אשר יצאתם ממצרים מבית עבדים כי בחזק יד הוציא ה׳ אתכם מזה. " * 4,
        "ולא יאכל חמץ היום אתם יוצאים בחדש האביב והיה כי יביאך ה׳ אל ארץ הכנעני והחתי והאמרי. " * 3]


def test_planted_markers_are_real_markers_and_are_scored(tmp_path, monkeypatch):
    texts, marks = E.plant_markers(LONG, "seed")
    assert sum(len(m) for m in marks) >= 5 and E.plant_markers(LONG, "seed") == (texts, marks)   # repeatable
    for t, ms in zip(texts, marks):
        for w, lab in ms:
            assert t.split()[w] == lab
    p = dict(passage("Marked 1", "gemara"), he=list(LONG), en=["x", "y"])
    put_passages(tmp_path, [p])
    model = MarkerModel()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: model)
    assert E.cmd_run(args(tmp_path, markers=True, lang_hints=True)) == 0
    sent = model.calls[0]["paragraphs"]
    assert "[^" in sent[0]["text"] and sent[0]["lang"] == "Aramaic"      # the app's own tokens; the reader's language
    s = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    n = sum(len(m) for m in marks)
    assert s["markers"]["sent"] == n == s["markers"]["in_translation"] and s["markers"]["put_back_by_program"] == 0
    assert s["markers"]["passages_in_order"] == 1 and s["markers"]["mean_drift"] < 0.1
    assert s["markers"]["at_clause_end_in_source"] == s["markers"]["of_them_at_clause_end"] > 0
    r = json.loads((tmp_path / "out" / "results.json").read_text(encoding="utf-8"))["passages"][0]
    assert "[^" not in " ".join(r["translation"]) and "[^" in r["markers"]["raw"][0]   # scored without the tokens
    # a run without markers is another configuration, with no "lang"
    plain = MarkerModel()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: plain)
    assert E.cmd_run(args(tmp_path)) == 0
    assert "[^" not in plain.calls[0]["paragraphs"][0]["text"] and "lang" not in plain.calls[0]["paragraphs"][0]


def test_a_marker_the_model_lost_is_counted_as_put_back(tmp_path, monkeypatch):
    p = dict(passage("Marked 2", "halacha"), he=list(LONG), en=["x", "y"])
    put_passages(tmp_path, [p])
    model = MarkerModel(lose_first=True)
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: model)
    assert E.cmd_run(args(tmp_path, markers=True)) == 0
    s = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert s["markers"]["put_back_by_program"] == 1 and len(model.calls) == 2      # asked once more, then mended
    assert s["markers"]["in_translation"] == s["markers"]["sent"]                  # the program put it back


def test_judge_entries_that_say_no_error_are_not_counted():
    reply = json.dumps({"errors": [
        {"id": "p1", "category": "accuracy", "severity": "major", "source": "x", "translation": "y",
         "why": "The published text does give 'yield', so this is not an error; no error here."},
        {"id": "p1", "category": "omission", "severity": "minor", "source": "x", "translation": "y",
         "why": "The meaning is preserved; no real error."},
        {"id": "p2", "category": "accuracy", "severity": "minor", "source": "x", "translation": "y",
         "why": "The source says until, not unless."}]})
    assert [e["id"] for e in E.parse_errors(reply)] == ["p2"]


def test_garbled_words_are_counted_per_passage():
    res = {"source": list(HE), "translation": [EN[0].replace("there are", "there are andwith"), EN[1]]}
    row = E.score_passage(passage(), res, [])
    assert row["garbled_words"] == 1
    assert E.score_passage(passage(), {"source": list(HE), "translation": list(EN)}, [])["garbled_words"] == 0


def test_references_as_sefaria_writes_them_and_the_side_of_a_daf():
    assert E.citations("(דברים לב:יז) וכן (שמות ז,א) וכן (משלי ה׳:י״ט) וכן (ערובין נד:)") == [[32, 17], [7, 1], [5, 19], [54]]
    row = E.score_paragraph("כמו שאמרו (עירובין כב א) וכן נאמר (דברים לב:יז) זבחו",
                            "As they said (Eruvin 22a), and so it is said (Devarim 32:17): they sacrificed")
    assert (row["ref_numbers"], row["ref_numbers_kept"]) == (4, 4)
    lost = E.score_paragraph("וכן נאמר (דברים לב:יז) זבחו", "And so it is said (Devarim 32): they sacrificed")
    assert (lost["ref_numbers"], lost["ref_numbers_kept"]) == (2, 1)


def test_a_held_out_set_is_the_passages_after_the_first_ones():
    ps = [dict(passage(f"A {i}"), title="A") for i in range(4)] + [dict(passage(f"B {i}"), title="B") for i in range(2)]
    first = [p["ref"] for p in E.choose(ps, 3)]
    held = [p["ref"] for p in E.choose(ps, 2, skip=3)]
    assert first == ["A 0", "B 0", "A 1"] and held == ["B 1", "A 2"] and not set(first) & set(held)
    assert [p["ref"] for p in E.choose(ps, None, skip=5)] == ["B 1"]


def test_cost_of_requests_and_spend_file(tmp_path, capsys):
    c = E.cost_of({"claude-opus-5-5": {"requests": 2, "input": 1_000_000, "cache_write": 0, "cache_read": 0,
                                       "output": 100_000},
                   "some-other-model": {"requests": 1, "input": 5, "cache_write": 0, "cache_read": 0, "output": 5}})
    assert c["claude-opus-5-5"]["usd"] == pytest.approx(6.0) and "usd" not in c["some-other-model"]
    assert c["total_usd"] == pytest.approx(6.0)
    from preserved_translations.providers import anthropic_provider as AP
    old = dict(AP.USAGE)
    AP.USAGE.clear()
    try:
        assert E.report_spend(tmp_path, "nothing asked") is None and not (tmp_path / "spend.jsonl").exists()

        class U:
            input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens = 100, 50, 2000, None
        AP._count("claude-sonnet-5-5", U())
        AP._count("claude-sonnet-5-5", U())
        AP._count("claude-sonnet-5-5", None)
        assert AP.USAGE["claude-sonnet-5-5"] == {"requests": 2, "input": 200, "cache_write": 4000, "cache_read": 0,
                                                 "output": 100}
        got = E.report_spend(tmp_path, "run x")
        assert got["total_usd"] == pytest.approx((200 + 1.25 * 4000) * 2 / 1e6 + 100 * 10 / 1e6, abs=1e-4)
        line = json.loads((tmp_path / "spend.jsonl").read_text(encoding="utf-8").splitlines()[0])
        assert line["what"] == "run x" and line["claude-sonnet-5-5"]["requests"] == 2
        assert "claude-sonnet-5-5 2 requests" in capsys.readouterr().out
    finally:
        AP.USAGE.clear()
        AP.USAGE.update(old)


def test_judge_entries_that_call_the_rendering_correct_are_not_counted():
    reply = json.dumps({"errors": [
        {"id": "p1", "category": "accuracy", "severity": "minor", "why": "The rendering is correct."},
        {"id": "p1", "category": "accuracy", "severity": "minor", "why": "Rendering is acceptable, but X is clearer."},
        {"id": "p1", "category": "accuracy", "severity": "major", "why": "The rendering is incorrect: the son asks."}]})
    assert [e["severity"] for e in E.parse_errors(reply)] == ["major"]


# ---------------------------------------------------------------- tuning set / held-out set

REFS_FILE = Path(E.REFS)


def test_refs_split_names_a_tuning_set_and_holds_the_rest_out():
    refs = json.loads(REFS_FILE.read_text(encoding="utf-8"))
    every = [r for items in refs["genres"].values() for r in items]
    assert len(every) == len(set(every)) and set(refs["tune"]) < set(every)
    rows = json.loads(Path(E.MANIFEST).read_text(encoding="utf-8"))["passages"]
    assert {r["ref"] for r in rows if r["split"] == "tune"} == set(refs["tune"])
    held = [r for r in rows if r["split"] == "held"]
    assert len(held) >= len(refs["tune"])                       # more held out than tuned on
    assert {r["genre"] for r in held} == set(refs["genres"])    # every genre has held-out passages


def test_run_scores_the_held_out_passages_unless_told_otherwise(tmp_path, monkeypatch, capsys):
    ps = [passage("Tuned 1"), passage("Held 1"), passage("Held 2")]
    put_passages(tmp_path, ps)
    m = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    m["passages"][0]["split"] = "tune"            # a row without "split" is held out
    E.write_json(tmp_path / "manifest.json", m)
    loaded = E.load_passages(tmp_path / "cache", tmp_path / "manifest.json")
    assert [p["split"] for p in loaded] == ["tune", "held", "held"]
    assert [p["ref"] for p in E.choose(loaded, 1, split="held")] == ["Held 1"]      # in the file's order
    assert [p["ref"] for p in E.choose(loaded, 1, split="held", skip=1)] == ["Held 2"]
    assert [p["ref"] for p in E.choose(loaded, None, split="tune")] == ["Tuned 1"]
    model, judge = FakeModel(dict(zip(HE, EN))), FakeJudge()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: model)
    monkeypatch.setattr(E, "judge_provider", lambda a: judge)
    assert E.cmd_run(args(tmp_path, judge=True)) == 0            # no --split: held-out
    s = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert [p["ref"] for p in s["passages"]] == ["Held 1", "Held 2"] and s["config"]["split"] == "held"
    assert s["by_split"] == {"held": {"passages": 2, "chrf": pytest.approx(100), "err_per_1000w": 0, "errors": 0,
                                      "major": 0}}
    assert "held-out: 2 passages, 0 judge errors" in capsys.readouterr().out
    assert E.cmd_run(args(tmp_path, judge=True, split="all")) == 0
    s = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert s["by_split"]["tune"]["passages"] == 1 and s["by_split"]["held"]["passages"] == 2
    out = capsys.readouterr().out
    assert "tuning set: 1 passages" in out and "held-out: 2 passages" in out
    assert E.cmd_run(args(tmp_path, split="tune")) == 0
    assert "no held-out passage in this run" in capsys.readouterr().out


def test_an_example_taken_from_a_passage_is_found_and_a_made_up_one_is_not():
    text = "And the son asks his father why this night is different, and the father answers him from the verse."
    prints = {"P": E.fingerprint(text), "Q": E.fingerprint("Whoever finds a garment in the market must announce it.")}
    assert E.leaks(["the son asks his father"], prints) == [("the son asks his father", "P")]
    assert E.leaks(["**The son asks.** His father answers him from the verse"], prints)   # bold marks, case
    assert E.leaks(["the lender returns the borrower's pledge", "his father paid him"], prints) == []
    # a long example that only shares stock phrases with a passage was not taken from it
    assert E.leaks(["and the father of the bride gives the son a gift, which he may sell on that night"], prints) == []
    assert E.quoted('write "one two" and רמב"ם and "three four five"') == ["one two", "three four five"]


def test_the_prompts_example_sentences_are_not_from_the_eval_texts():
    """The rules are tuned on eval passages; an example sentence copied from
    one would be the answer written into the question. Checked against the
    fingerprints of the published translations (no text in the repository).
    KNOWN_LEAKS: what the check found when it was written and why it stands."""
    data = json.loads(Path(E.MANIFEST).with_name("fingerprints.json").read_text(encoding="utf-8"))["passages"]
    rows = json.loads(Path(E.MANIFEST).read_text(encoding="utf-8"))["passages"]
    assert set(data) == {r["hash"] for r in rows}, "run `python tools/eval_translation.py fetch` after changing refs.json"
    prints = {r["ref"]: {data[r["hash"]][i:i + 5] for i in range(0, len(data[r["hash"]]), 5)} for r in rows}
    examples = E.prompt_examples()
    assert "asmachta (a scriptural support)" in examples and len(examples) >= 5
    found = E.leaks(examples, prints)
    assert {ex for ex, _ in found} <= set(KNOWN_LEAKS), found
    assert {ref for ex, ref in found} <= {r for refs in KNOWN_LEAKS.values() for r in refs}, found
    # the check sees the one that is there, and would see the examples round 10 took out
    assert {ref for _, ref in E.leaks(["**In the beginning.** Rabbi Yitzchak said ..."], prints)} >= {"Rashi on Genesis 1:1"}
    tuned = {r["ref"] for r in rows if r["split"] == "tune"}
    assert all(set(refs) <= tuned for refs in KNOWN_LEAKS.values())     # no held-out passage is touched by one


# Rule 3's example of lead words is the opening of the first Rashi (in the prompt since round 7).
# Round 11 replaced it together with one more sentence in rule 10, and Claude Opus then made 10 judged
# errors on 12 held-out passages where the unchanged prompt made 2 (audit/round11/translation-results.md);
# which of the two sentences did it was not measured, so the prompt went back as it was. Both passages
# are in the tuning set: no held-out number is touched. Replace the example only with a measurement.
KNOWN_LEAKS = {"**In the beginning.** Rabbi Yitzchak said ...": ["Rashi on Genesis 1:1", "Ramban on Genesis 1:1:1"]}


def test_leaks_command_reads_the_kept_translations_too(tmp_path, monkeypatch, capsys):
    p = passage("Kept 1")
    put_passages(tmp_path, [p])
    E.write_json(tmp_path / "cache" / "translations" / "cfg" / (E.passage_hash(p) + ".json"),
                 {"ref": "Kept 1", "translation": ["The sap is called kafa (a harmful sap) and it is not eaten."]})
    a = argparse.Namespace(cache=str(tmp_path / "cache"), manifest=str(tmp_path / "manifest.json"))
    monkeypatch.setattr(E, "prompt_examples", lambda: ["kafa (a harmful sap)", "asmachta (a scriptural support)"])
    assert E.cmd_leaks(a) == 1
    out = capsys.readouterr().out
    assert '"kafa (a harmful sap)" is in Kept 1' in out and "asmachta" not in out.split("\n")[0]
    monkeypatch.setattr(E, "prompt_examples", lambda: ["asmachta (a scriptural support)"])
    assert E.cmd_leaks(a) == 0 and "none from an eval text" in capsys.readouterr().out


def test_the_judges_tokens_are_counted_apart_from_the_translators():
    c = E.cost_of({"claude-sonnet-5-5": {"requests": 1, "input": 1_000_000, "cache_write": 0, "cache_read": 0,
                                         "output": 0},
                   "claude-sonnet-5-5 (judge)": {"requests": 1, "input": 0, "cache_write": 0, "cache_read": 0,
                                                 "output": 100_000}})
    assert c["claude-sonnet-5-5"]["usd"] == 2.0 and c["claude-sonnet-5-5 (judge)"]["usd"] == 1.0
    assert c["total_usd"] == 3.0

    class P:
        usage_as = "m"
    import preserved_translations.providers as PR
    old = PR.get_provider
    PR.get_provider = lambda name, **kw: P()
    try:
        assert E.judge_provider(argparse.Namespace(judge_provider="x", judge_model="m")).usage_as == "m (judge)"
    finally:
        PR.get_provider = old
