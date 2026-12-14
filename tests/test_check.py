"""The free check of each translated paragraph (check.py) and what the
translate step does with it. Fake models only."""
import json

from preserved_translations import translate as T
from preserved_translations.check import check, load_flags
from tests.test_translate_chunks import Fake, make_work, para

HE = "ויאמר אליהם משה איש אל יותר ממנו עד בקר ולא שמעו אל משה ויותרו אנשים ממנו עד בקר וירם תולעים ויבאש"
EN = ("Moshe said to them: let no man leave any of it until morning. But they did not listen to Moshe, "
      "and some left of it until morning, and it bred worms and stank.")


def test_a_fair_translation_passes():
    assert check(HE, EN) == []
    assert check("כותרת", "A Heading") == []           # short: lengths say nothing
    assert check("", "") == [] and check("ב", "") == []


def test_empty_and_much_too_short():
    assert "nothing came back" in check(HE, "  ")[0]
    assert "much shorter" in check(HE, "Moshe said to them.")[0]
    assert "much longer" in check(HE, EN * 4)[0]


def test_length_band_follows_the_scripts():
    # English into Hebrew is shorter in letters, and that is fine
    assert check(EN, HE, tgt="Hebrew") == []
    assert "much shorter" in check(EN, "ויאמר משה", tgt="Hebrew")[0]
    # Hebrew into Yiddish: same letters
    assert check(HE, HE, tgt="Yiddish") == []


def test_numbers_references_markers():
    assert check(HE + " 613 (שמות טז)", EN + " (Shemos 16) 613") == []
    assert any("613" in w for w in check(HE + " 613", EN))
    assert any("references in brackets" in w for w in check(HE + " (שמות טז) (שם)", EN + " [Shemos 16]"))
    assert any("note markers" in w for w in check(HE + " * [^3]", EN + " [^3]"))
    assert any("bold" in w for w in check(HE, "**" + EN))
    assert check(HE, "**Moshe** " + EN) == []


def test_hebrew_left_in_english_output():
    assert any("Hebrew letters" in w for w in check(HE, EN[:60] + " " + HE[:60]))
    assert check(HE, EN + " (ויבאש)") == []            # a quoted word is fine
    assert any("still in the source" in w for w in check(EN, EN, tgt="Hebrew"))


class Lazy(Fake):
    """Answers the paragraphs named in `short` with a few words: always, or
    (once=True) only the first time each is asked."""

    def __init__(self, short, once=False):
        super().__init__()
        self.short, self.once = set(short), once

    def complete(self, system, user):
        req = json.loads(user)
        text = super().complete(system, user)
        if "paragraphs" not in req or "draft" in req:
            return text
        ans = json.loads(text)
        for pid in list(ans["translations"]):
            if pid in self.short:
                ans["translations"][pid] = "A few words."
                if self.once:
                    self.short.discard(pid)
        return json.dumps(ans)


def run(tmp_path, monkeypatch, fake, **kw):
    work = make_work(tmp_path, [[para(i, 300) for i in range(1, 4)]])
    monkeypatch.setattr(T, "get_provider", lambda name, **k: fake)
    assert T.translate(work, "openai", src="Hebrew", tgt="English", **kw) == []
    return work


def test_short_answer_is_asked_again_once_and_taken(tmp_path, monkeypatch):
    fake = Lazy({"p2"}, once=True)
    work = run(tmp_path, monkeypatch, fake)
    asked = [[p["id"] for p in req["paragraphs"]] for _, req in fake.calls]
    assert asked == [["p1", "p2", "p3"], ["p2"]]
    assert "much shorter" in fake.calls[1][1]["note"] and "note" not in fake.calls[0][1]
    paras = json.loads((work / "translations" / "page_001.paras.json").read_text(encoding="utf-8"))
    assert paras["p2"].startswith("EN(")
    assert load_flags(work) == {}


def test_what_still_fails_is_flagged_and_the_book_goes_on(tmp_path, monkeypatch):
    fake = Lazy({"p2"})
    work = run(tmp_path, monkeypatch, fake)
    assert len(fake.calls) == 2                              # asked again once, not more
    flags = load_flags(work)
    assert list(flags) == ["page_001"] and list(flags["page_001"]) == ["p2"]
    assert "much shorter" in flags["page_001"]["p2"][0]
    tr = json.loads((work / "translations" / "page_001.json").read_text(encoding="utf-8"))
    assert tr["s2"] == "A few words." and "_partial" not in tr   # kept, not replaced by a guess
    # translated again and fine now: the flag goes
    (work / "translations" / "page_001.json").unlink()
    fake.short.clear()
    T.translate(work, "openai", src="Hebrew", tgt="English")
    assert load_flags(work) == {}


def test_checker_pass_on_flagged_paragraphs_only(tmp_path, monkeypatch):
    fake = Lazy({"p2"})
    run(tmp_path, monkeypatch, fake, audit_pass="flagged")
    reviews = [req["review"] for _, req in fake.calls if "review" in req]
    assert [[r["id"] for r in rv] for rv in reviews] == [["p2"]]
    fake = Lazy(set())
    run(tmp_path / "b", monkeypatch, fake, audit_pass="flagged")
    assert not any("review" in req for _, req in fake.calls)


def test_manual_answers_are_checked_too(tmp_path):
    work = make_work(tmp_path, [[para(1, 300)]])
    T.translate(work, "manual", src="Hebrew", tgt="English")
    (work / "answers" / "page_001.json").write_text(json.dumps({"translations": {"p1": "x"}}), encoding="utf-8")
    assert T.translate(work, "manual", src="Hebrew", tgt="English") == []
    assert "p1" in load_flags(work)["page_001"]
