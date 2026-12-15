"""Glosses the translation gives in brackets go into the book's word list,
so a word is explained once in the book (glosses.py). Fake model, no network."""
import json

import pytest

from preserved_translations import glosses as G
from preserved_translations import terms as W
from preserved_translations import translate as T
from tests.test_translate_chunks import make_work


def test_a_transliteration_is_matched_to_its_hebrew_word():
    for latin, heb in [("asmachta", "אסמכתא"), ("tzaddik", "צדיק"), ("mitzvah", "מצוה"), ("Shechinah", "שכינה"),
                       ("chametz", "חמץ"), ("hametz", "חמץ"), ("mu'ad", "מועד"), ("se'ifim", "סעיפים"),
                       ("zomemin", "זוממין"), ("zomemim", "זוממין"), ("hefker", "הפקר"), ("kal", "קל"),
                       ("vachomer", "וחמר"), ("mitzvos", "מצות"), ("kiddushin", "קִדּוּשִׁין")]:
        assert G.transliterates(latin, heb), (latin, heb)
    for latin, heb in [("hever", "בור"), ("moshe", "משחה"), ("wealth", "עשר"), ("tam", "התם"),
                       ("selaim", "שלום"), ("a", "א")]:
        assert not G.transliterates(latin, heb), (latin, heb)


def test_glosses_of_a_paragraph():
    src = "ואין זו אלא אסמכתא בעלמא וההפקר פטור מן המעשר וקל וחמר לבית המדרש ותלמידי חכמים שם"
    tr = ("This is only an *asmachta* (a scriptural support), and hefker (ownerless property) is exempt from the "
          "tithe; it is a kal vachomer (an a fortiori inference) for the beit midrash (study hall), and the "
          "talmidei chachamim (Torah scholars) are there.")
    assert G.find(src, tr) == [
        {"source": "אסמכתא", "target": "asmachta", "note": "a scriptural support"},
        {"source": "הפקר", "target": "hefker", "note": "ownerless property"},
        {"source": "קל וחמר", "target": "kal vachomer", "note": "an a fortiori inference"},
        {"source": "בית המדרש", "target": "beit midrash", "note": "study hall"},
        {"source": "תלמידי חכמים", "target": "talmidei chachamim", "note": "Torah scholars"}]


def test_what_is_not_a_gloss_is_left():
    src = "ואברכך בממון (בראשית רבה) והמועד משלם נזק שלם ואת האיש שלח וכבר אמר החבר שמע ישראל"
    for tr in ["I will bless you with wealth (Bereishit Rabbah).",            # a source, not in the Hebrew as a word before it
               "He pays in full (Bava Kamma 2a) and (ibid.) again.",          # references
               "since it is mu'ad (explanation: it was warned three times)",  # a remark
               "He sent him out (vayeshalach) and it (the man) left.",        # English words before a bracket
               "“Shema” (“Hear”), Israel.",                                   # the opening words of a quoted verse
               "the mu'ad (mu'ad) pays",                                      # a word glossed with itself
               "the mu'ad (one that gored and)",                              # a bracket that is cut off, not a gloss
               "the Chaver said (already)"]:                                  # "said" is English
        assert G.find(src, tr) == [], tr
    # two words of the source fit equally well: no guess
    assert G.find("לפני מלכים", "before melachim (kings)") == [{"source": "מלכים", "target": "melachim",
                                                                 "note": "kings"}]
    assert G.find("מלכים ומלאכים", "before melachim (kings)") == []
    assert G.find("כבר אמר החבר", "the chaver (a sage)") == []


def test_collect_adds_marks_and_leaves():
    terms = [{"source": "כרת", "target": "karet", "note": "", "first": "page_001"},
             {"source": "הפקר", "target": "ownerless property", "note": "", "first": "page_001"},
             {"source": "מועד", "target": "mu'ad", "note": "an ox that gored three times", "by": "person"}]
    pairs = [("חייב כרת וההפקר והמועד והתם", "liable to karet (excision), hefker (ownerless property), "
              "the mu'ad (forewarned) and the tam (not forewarned)"),
             ("בית הכנסת", "the shul (synagogue)"), ("x", None)]
    fixed = [{"source": "תם", "target": "tam"}]
    assert G.collect(terms, pairs, "page_004", fixed) == 2
    by = {t["source"]: t for t in terms}
    assert by["כרת"] == {"source": "כרת", "target": "karet", "note": "excision", "first": "page_001",
                         "gloss": "page_004"}                        # the translator's term: marked, note filled
    assert by["מועד"]["note"] == "an ox that gored three times" and by["מועד"]["gloss"] == "page_004"   # a person's words stay
    assert "gloss" not in by["הפקר"]                                # the list writes it another way: left alone
    assert "תם" not in by and len(terms) == 3                        # held by the type's fixed glossary
    assert G.collect(terms, pairs, "page_009", fixed) == 0           # a second gloss changes nothing
    assert G.collect(terms, [("ואין זו אלא אסמכתא", "only an asmachta (a scriptural support)")], "page_009") == 1
    assert terms[-1] == {"source": "אסמכתא", "target": "asmachta", "note": "a scriptural support",
                         "first": "page_009", "gloss": "page_009", "by": "gloss"}
    assert G.already(terms, "אם יש כרת ואסמכתא", "page_010") == ["karet", "asmachta"]
    assert G.already(terms, "אם יש כרת ואסמכתא", "page_009") == ["karet"]    # glossed on this very page: may stand again
    assert G.already(terms, "דבר אחר", "page_010") == []
    assert G.glossary(terms) == [
        {"term": "asmachta", "gloss": "a scriptural support", "source": "אסמכתא", "page": "page_009"},
        {"term": "karet", "gloss": "excision", "source": "כרת", "page": "page_004"},
        {"term": "mu'ad", "gloss": "an ox that gored three times", "source": "מועד", "page": "page_004"}]


class Glossing:
    """Glosses "asmachta" wherever the source has אסמכתא, unless told it was
    glossed already; reports no terms."""

    def __init__(self, terms=()):
        self.calls, self.terms = [], list(terms)

    def complete(self, system, user):
        req = json.loads(user)
        self.calls.append(req)
        out = {}
        for p in req["paragraphs"]:
            text = "EN" + " word" * (len(p["text"]) // 5)
            if "אסמכתא" in p["text"]:
                text += " an asmachta" + ("" if "asmachta" in req.get("glossed_earlier", {}).get("words", ())
                                          else " (a scriptural support)") + " indeed."
            out[p["id"]] = text
        return json.dumps({"translations": out, "terms": self.terms})


def filler(n):
    return " ".join(["דבר אחר נאמר כאן"] * (n // 4))


@pytest.fixture
def model(monkeypatch):
    holder = {}
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: holder["p"])
    return holder


def test_a_gloss_is_given_once_in_the_book(tmp_path, model):
    work = make_work(tmp_path, [[filler(40) + " אסמכתא בעלמא"], [filler(40)], ["והאסמכתא לא קניא " + filler(40)]])
    model["p"] = Glossing()
    assert T.translate(work, "openai", src="Hebrew", tgt="English") == []
    calls = model["p"].calls[-3:]
    assert [c.get("glossed_earlier") for c in calls] == [None, None, {"words": ["asmachta"], "rule": G.RULE}]
    assert "write it bare" in G.RULE
    assert all(c["glossary"] == [] for c in calls)        # a gloss alone is no rendering to follow
    paras = [json.loads((work / "translations" / f"page_00{n}.paras.json").read_text(encoding="utf-8"))["p1"]
             for n in (1, 2, 3)]
    assert "asmachta (a scriptural support)" in paras[0] and paras[2].endswith("an asmachta indeed.")
    terms = T.load_glossary(work)
    assert terms == [{"source": "אסמכתא", "target": "asmachta", "note": "a scriptural support", "first": "page_001",
                      "gloss": "page_001", "by": "gloss"}]
    assert W.glossary(work) == [{"term": "asmachta", "gloss": "a scriptural support", "source": "אסמכתא",
                                 "page": "page_001"}]
    # the word list counts no "uses" for it and has nothing to say about it
    assert W.usage(work) == {} and W.conflicts(work) == []
    # the first page translated again gives the book its gloss again
    (work / "translations" / "page_001.json").unlink()
    (work / "translations" / "page_001.paras.json").unlink()
    assert T.translate(work, "openai", src="Hebrew", tgt="English", only=["page_001"]) == []
    assert "glossed_earlier" not in model["p"].calls[-1]
    assert "(a scriptural support)" in json.loads(
        (work / "translations" / "page_001.paras.json").read_text(encoding="utf-8"))["p1"]


def test_a_glossed_word_the_translator_then_names_as_a_term_is_a_term(tmp_path, model):
    work = make_work(tmp_path, [[filler(40) + " אסמכתא בעלמא"], ["והאסמכתא לא קניא " + filler(40)]])
    model["p"] = Glossing()
    T.translate(work, "openai", src="Hebrew", tgt="English", only=["page_001"])
    assert T.load_glossary(work)[0]["by"] == "gloss"
    model["p"] = Glossing(terms=[{"source": "אסמכתא", "target": "asmachta", "note": ""}])
    assert T.translate(work, "openai", src="Hebrew", tgt="English") == []
    t = T.load_glossary(work)[0]
    assert "by" not in t and t["note"] == "a scriptural support" and t["gloss"] == "page_001"
    # from now on it is sent as a rendering, and counted
    work2 = model["p"].calls[-1]
    assert work2["glossed_earlier"]["words"] == ["asmachta"]
    (work / "translations" / "page_002.json").unlink()
    (work / "translations" / "page_002.paras.json").unlink()
    T.translate(work, "openai", src="Hebrew", tgt="English")
    assert model["p"].calls[-1]["glossary"] == [{"source": "אסמכתא", "target": "asmachta",
                                                 "note": "a scriptural support"}]


def test_no_glosses_are_collected_into_another_language_or_for_a_type_with_its_own(tmp_path, model):
    work = make_work(tmp_path / "a", [[filler(40) + " אסמכתא בעלמא"]])
    model["p"] = Glossing()
    T.translate(work, "openai", src="Hebrew", tgt="French")
    assert T.load_glossary(work) == []
    work = make_work(tmp_path / "b", [[filler(40) + " אסמכתא בעלמא"]])
    T.translate(work, "openai", src="Hebrew", style="shiurim")
    assert T.load_glossary(work) == [] and model["p"].calls[-1]["already_glossed"] == []


def test_the_instructions_are_not_changed_by_this():
    """The rule travels in the request that needs it; the system prompt is
    the one the translation eval measured."""
    from preserved_translations import prompt as P
    s = P.system("Hebrew", "English")
    assert "glossed_earlier" not in s and '"already_glossed"' not in s
