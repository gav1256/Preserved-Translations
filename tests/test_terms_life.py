"""The word list's life after the first guess (terms.py): uses counted,
other renderings noted, conflicts listed, a corrected term put in place and
only the paragraphs it touches translated again. Fake models only."""
import json

import pytest

from preserved_translations import terms as G
from preserved_translations import translate as T
from preserved_translations.check import load_flags
from tests.test_translate_chunks import make_work

FILL = "ועוד דברים רבים נאמרו בענין הזה בספרים הקדמונים ואין כאן מקומם. "
P = [f"אמר הצדיק כי הקדושה באה לאדם מן התורה. {FILL}",
     f"ועוד אמר הצדיק שאין קדושה בלא יגיעה. {FILL}",
     f"וכן כתב הרמב\"ם בספרו על הצדיק. {FILL}",
     f"ואין בפסקה הזאת דבר מן הענין ההוא כלל. {FILL}"]


class Model:
    """Renders צדיק by `tz` (per call number), reports terms as told."""

    def __init__(self, tz="tzaddik", report=()):
        self.tz, self.report, self.calls = tz, list(report), []

    def complete(self, system, user):
        req = json.loads(user)
        self.calls.append(req)
        out = {}
        for p in req["paragraphs"]:
            tz = self.tz(p, req) if callable(self.tz) else self.tz
            gl = {g["source"]: g["target"] for g in req.get("glossary", [])}
            words = []
            if "צדיק" in p["text"]:
                words.append(f"the {tz} said")
            if "קדושה" in p["text"]:
                words.append("that " + gl.get("קדושה", "holiness") + " comes")
            if "רמב" in p["text"]:
                words.append("as " + gl.get('רמב"ם', "Rambam") + " wrote")
            out[p["id"]] = " ".join(words or ["nothing of that matter here"]) + " and more" * 12 + "."
        return json.dumps({"translations": out, "terms": self.report})


@pytest.fixture
def book(tmp_path, monkeypatch):
    work = make_work(tmp_path, [P[:2], P[2:]])
    holder = {"p": Model()}
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: holder["p"])
    return work, holder


def run(work, **kw):
    return T.translate(work, "fake", src="Hebrew", tgt="English", **kw)


def test_rendered_knows_plurals_and_alternatives():
    assert T.rendered("tzaddik", "The tzaddikim said") and T.rendered("mitzvah", "all the mitzvot")
    assert T.rendered("Rambam (Maimonides)", "as the Rambam's words") and T.rendered("the Rambam", "Rambam wrote")
    assert T.rendered("tzaddik / righteous man", "a righteous man")
    assert not T.rendered("tzaddik", "a righteous man") and not T.rendered("kohen", "the unspoken word")
    assert T.same_rendering("the Rambam", "Rambam") and not T.same_rendering("Rambam", "Maimonides")


def test_uses_are_counted_per_page_and_a_miss_is_seen(book):
    work, h = book
    T.save_glossary(work, [{"source": "צדיק", "target": "tzaddik", "first": "page_001"},
                           {"source": "קדושה", "target": "kedushah", "first": "page_001"}])
    # the model writes "righteous man" in the second paragraph against the list
    h["p"] = Model(tz=lambda p, req: "righteous man" if "יגיעה" in p["text"] else "tzaddik")
    assert run(work) == []
    use = G.usage(work)
    assert use["צדיק"]["uses"] == 3 and use["צדיק"]["kept"] == 2
    assert use["צדיק"]["missed"] == [{"page": "page_001", "para": "p2"}]
    assert use["קדושה"] == {"uses": 2, "kept": 2, "missed": []}
    rows = {r["source"]: r for r in G.list_with_usage(work)}
    assert rows["צדיק"]["uses"] == 3 and rows["צדיק"]["kept"] == 2
    # one stray paragraph in three of the translator's own term is a conflict (a third of the uses)
    c = G.conflicts(work)
    assert [x["source"] for x in c] == ["צדיק"] and c[0]["by"] == "translator"
    assert "1 of the 3 paragraphs" in c[0]["why"][0]
    # the translator's own term is not put on the list of paragraphs to look at
    assert load_flags(work) == {}


def test_another_rendering_reported_later_is_noted_not_taken(book):
    work, h = book
    T.save_glossary(work, [{"source": "צדיק", "target": "tzaddik", "first": "page_001"}])
    h["p"] = Model(report=[{"source": "הצדיק", "target": "righteous one"},
                           {"source": "צדיק", "target": "the Tzaddik"}])     # the same rendering: not noted
    run(work)
    t = T.load_glossary(work)[0]
    assert t["target"] == "tzaddik"                                  # the list stands
    assert set(t["variants"]) == {"righteous one"} and t["variants"]["righteous one"]["n"] == 2
    assert t["variants"]["righteous one"]["first"] == "page_001"
    c = G.conflicts(work)[0]
    assert c["variants"][0]["target"] == "righteous one" and c["suggest"] == "righteous one"
    assert "proposed another rendering" in c["why"][0]


def test_a_persons_term_not_followed_is_asked_again_and_flagged(book):
    work, h = book
    T.save_glossary(work, [{"source": "צדיק", "target": "tzaddik", "by": "person"}])
    seen = []

    def tz(p, req):
        seen.append(req.get("note", ""))
        return "righteous man" if "יגיעה" in p["text"] else "tzaddik"
    h["p"] = Model(tz=tz)
    run(work)
    assert any("The word list writes צדיק as 'tzaddik'" in n for n in seen)      # asked once more, told why
    flags = load_flags(work)
    assert list(flags) == ["page_001"] and list(flags["page_001"]) == ["p2"]
    assert flags["page_001"]["p2"] == ["The word list writes צדיק as 'tzaddik'; this paragraph does not have it"]
    # taken off the list by the person: a recount does not bring it back
    from preserved_translations.check import set_page_flags
    set_page_flags(work, "page_001", {})
    G.refresh(work)
    assert load_flags(work) == {}
    assert G.conflicts(work)[0]["by"] == "person"


def test_corrected_term_is_replaced_in_place_and_only_the_rest_is_asked_again(book):
    work, h = book
    T.save_glossary(work, [{"source": "צדיק", "target": "tzaddik", "first": "page_001"}])
    h["p"] = Model(tz=lambda p, req: "pious fellow" if "יגיעה" in p["text"] else "tzaddik")
    run(work)
    before = {st: json.loads((work / "translations" / f"{st}.paras.json").read_text(encoding="utf-8"))
              for st in ("page_001", "page_002")}
    res = G.change_term(work, "צדיק", "righteous man")
    assert res["status"] == "changed" and res["old"] == "tzaddik"
    assert res["replaced"]["paragraphs"] == 2 and res["replaced"]["pages"] == ["page_001", "page_002"]
    assert res["to_translate_again"] == [{"page": "page_001", "para": "p2"}]      # "pious fellow" is not "tzaddik"
    now = json.loads((work / "translations" / "page_001.paras.json").read_text(encoding="utf-8"))
    assert now["p1"].startswith("the righteous man said") and "tzaddik" not in now["p1"]
    segs = json.loads((work / "translations" / "page_001.json").read_text(encoding="utf-8"))
    assert segs["s1"] == now["p1"]                                   # the boxes say the same
    assert T.load_glossary(work)[0]["by"] == "person"
    # only that paragraph goes to the model; the others are untouched
    h["p"] = Model(tz="righteous man")
    out = G.retranslate(work, "צדיק", provider="fake", src="Hebrew", tgt="English")
    assert out["asked"] == [{"page": "page_001", "para": "p2"}] and out["left"] == []
    asked = [[p["id"] for p in c["paragraphs"]] for c in h["p"].calls]
    assert asked == [["p2"]]
    assert [b["translation"][:20] for b in h["p"].calls[0]["before"]] == [now["p1"][-700:][:20]]  # p1 is its context
    after = {st: json.loads((work / "translations" / f"{st}.paras.json").read_text(encoding="utf-8"))
             for st in ("page_001", "page_002")}
    assert "righteous man" in after["page_001"]["p2"]
    assert after["page_001"]["p1"] == now["p1"] and after["page_002"]["p2"] == before["page_002"]["p2"]
    assert G.usage(work)["צדיק"] == {"uses": 3, "kept": 3, "missed": []}
    assert G.conflicts(work) == []
    assert T.is_done(work, "page_001") and T.is_done(work, "page_002")


def test_swap_keeps_capitals_and_whole_words():
    assert G._swap("Tzaddik and the tzaddik's way, tzaddikim.", ["tzaddik"], "righteous man") == \
        ("Righteous man and the righteous man's way, tzaddikim.", 2)
    assert G._swap("the Beit   HaMikdash stood", ["Beit HaMikdash"], "Temple") == ("the Temple stood", 1)


def test_replacement_over_two_boxes_shares_the_paragraph_out_again(tmp_path, monkeypatch):
    work = make_work(tmp_path, [[P[0]]])
    lay_p = work / "layout" / "page_001.json"
    lay = json.loads(lay_p.read_text(encoding="utf-8"))
    lay["segments"].append({"id": "s2", "kind": "text", "text": "", "role": "body",
                            "lines": [{"bbox": [0, 80, 1000, 110]}]})
    lay["paragraphs"][0]["segs"] = ["s1", "s2"]
    lay_p.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    (work / "translations").mkdir()
    text = "He said that the holy man of God came. And more was said there."
    (work / "translations" / "page_001.paras.json").write_text(json.dumps({"p1": text}), encoding="utf-8")
    (work / "translations" / "page_001.json").write_text(
        json.dumps({"s1": "He said that the holy", "s2": "man of God came. And more was said there."}), encoding="utf-8")
    T.save_glossary(work, [{"source": "צדיק", "target": "holy man"}])
    res = G.replace_rendering(work, "צדיק", "holy man", "tzaddik")
    assert res["paragraphs"] == 1
    segs = json.loads((work / "translations" / "page_001.json").read_text(encoding="utf-8"))
    assert " ".join([segs["s1"], segs["s2"]]) == "He said that the tzaddik of God came. And more was said there."


def test_a_change_is_offered_with_what_it_takes(book):
    work, h = book
    T.save_glossary(work, [{"source": "צדיק", "target": "tzaddik", "first": "page_001"},
                           {"source": "קדושה", "target": "kedushah", "first": "page_001"}])
    # the translator keeps the list in one paragraph, writes "righteous one" in one and "pious fellow" in one,
    # and proposes "righteous one" on both pages
    h["p"] = Model(tz=lambda p, req: "tzaddik" if "קדושה באה" in p["text"] else
                   "pious fellow" if "יגיעה" in p["text"] else "righteous one",
                   report=[{"source": "צדיק", "target": "righteous one"}])
    run(work)
    assert G.suggestions(work) == []                              # proposed twice: listed, not yet offered
    assert [c["source"] for c in G.conflicts(work)] == ["צדיק"]
    terms = T.load_glossary(work)
    terms[0]["variants"]["righteous one"]["n"] = 3                # a third time, on a later page
    T.save_glossary(work, terms)
    s = G.suggestions(work)
    assert [(x["source"], x["suggest"]) for x in s] == [("צדיק", "righteous one")]
    # before anything is changed: one paragraph has it already, one is replaced in place, one goes to the model
    assert s[0]["cost"] == {"paragraphs": 3, "in_place": 1, "again": 1, "pages": 1}
    assert G.switch_cost(work, "אין כזה", "x") == {"paragraphs": 0, "in_place": 0, "again": 0, "pages": 0}
    res = G.change_term(work, "צדיק", "righteous one")
    assert res["replaced"]["paragraphs"] == 1 and res["to_translate_again"] == [{"page": "page_001", "para": "p2"}]
    assert G.suggestions(work) == []


def test_supplied_words_in_brackets_or_plain():
    from preserved_translations.prompt import CONVENTION_LABELS, DEFAULT_CONVENTIONS, conventions_text, system
    assert DEFAULT_CONVENTIONS["supplied_words"] == "brackets" and set(CONVENTION_LABELS["supplied_words"][1]) == {"brackets", "plain"}
    plain = conventions_text(dict(DEFAULT_CONVENTIONS, supplied_words="plain"))
    assert any("NO square brackets" in s and "add no explanation" in s for s in plain)
    # brackets is what rule 9 says: nothing more is sent, as for a book begun before the choice
    old = {k: v for k, v in DEFAULT_CONVENTIONS.items() if k != "supplied_words"}
    assert conventions_text(DEFAULT_CONVENTIONS) == conventions_text(old) and len(plain) == len(conventions_text(old)) + 1
    assert 'when\n   "book.conventions" says so' in system("Hebrew", "English")
