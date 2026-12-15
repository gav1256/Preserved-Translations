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


def test_no_false_alarm_on_brackets_and_markers_in_clean_text():
    """What asked again for nothing in the first eval run (clean Sefaria text)."""
    # an editor's insertions in square brackets are not note markers (Vayikra Rabbah 1)
    src = HE + " אומרת לו (שופטים יג, ו) : [הנה] אִישׁ [ה]אֱלֹהִים בָּא אֵלַי ומראהו"
    assert check(src, EN + " She says to him (Shoftim 13:6): A man of G-d came to me, and his appearance") == []
    assert check(HE + " כמו שכתוב [מאמר ו] שם", EN + " as is written there (essay 6)") == []
    # brackets with nothing written in them are punctuation, not references
    assert check(HE + " וגומר (...) ועוד ( ) וכן (?)", EN + " and so on ... and further, and likewise?") == []
    # a reference inside another bracket of the translation is still there
    assert check(HE + " (משלי ח) נאמר (שם)", EN + " [it is said (Mishlei 8; see there)]") == []
    # two bold spans and an italic span are not a lost asterisk
    assert check(HE, "**Moshe said.** " + EN + " *until morning*") == []
    # real note markers are still counted: a lone asterisk, [^3], a Hebrew numeral standing apart
    assert any("note markers" in w for w in check(HE + " [א] ועוד [יב]", EN))
    assert check(HE + " [א] ועוד [יב]", EN + " [1] and [12]") == []
    assert any("2 references in brackets" in w for w in check(HE + " (משלי ח) נאמר (שם)", EN + " (Mishlei 8)"))


def test_added_references_and_lead_words():
    # a verse the source quotes without a reference must not get one from memory
    why = check(HE, EN + " as it is said, You shall not murder (Shemot 20:13), in tractate (Berakhot 12a).")
    assert any("2 source references" in w for w in why)
    assert check(HE + " (שמות כ)", EN + " (Shemot 20:13)") == []          # the bracket is the source's own
    assert check(HE, EN + " [Shemot 20:13]", conventions={"references": "add_in_brackets"}) == []
    assert any("[square brackets]" in w for w in check(HE, EN + " (Shemot 20:13)",
                                                       conventions={"references": "add_in_brackets"}))
    assert check(EN, HE + " (Exodus 16:20)", tgt="Hebrew") == []        # only Hebrew into another script
    # a comment whose lead words stayed in Hebrew
    assert any("opens in Hebrew" in w for w in check(HE, "**אחד עשר יום מחרב.** " + EN))
    assert check(HE, "**Eleven days from Chorev.** " + EN) == []


def test_convention_slips():
    conv = {"divine_name": "hashem", "names": "hebrew", "terms": "hebrew", "pronunciation": "sephardi"}
    assert check(HE, EN, conventions=conv) == []
    why = check(HE, EN.replace("Moshe", "Moses") + " God gave the commandments on Shabbos.", conventions=conv)
    assert len(why) == 4 and all("against the book's conventions" in w for w in why)
    assert check(HE, EN + " Godfrey the landlord kept the Ten Commandments.", conventions=conv) == []
    eng = {"divine_name": "god", "names": "english", "terms": "english"}
    assert check(HE, EN.replace("Moshe", "Moses") + " God spoke.", conventions=eng) == []
    assert any("Moshe" in w for w in check(HE, EN, conventions=eng))
    assert check(HE, EN + " God spoke.", conventions={"divine_name": "always write the Name as HaShem"}) == []
    # places have a choice of their own: Moshe went down to Egypt
    split = {"names": "hebrew", "places": "english"}
    assert check(HE, EN + " He went down to Egypt.", conventions=split) == []
    assert any("places: english" in w and "Mitzrayim" in w
               for w in check(HE, EN + " He went down to Mitzrayim.", conventions=split))
    assert any("places: hebrew" in w for w in check(HE, EN + " He left Egypt.", conventions={"places": "hebrew"}))
    # a book.json from before the split: places go the way of the names
    assert any("places: hebrew" in w for w in check(HE, EN + " He left Egypt.", conventions={"names": "hebrew"}))
    assert check(HE, EN + " He left Egypt.", conventions={"names": "my own sentence"}) == []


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


# ---------------------------------------------------------------- a book's conventions (book.json)

def test_new_book_gets_conventions_and_every_request_carries_them(tmp_path, monkeypatch):
    fake = Fake(words={"פסקה 2": "and God spoke to Moses"})
    work = run(tmp_path, monkeypatch, fake)
    book = json.loads((work / "book.json").read_text(encoding="utf-8"))
    assert book["conventions"] == {"divine_name": "hashem", "names": "hebrew", "places": "english",
                                   "terms": "hebrew", "pronunciation": "sephardi", "references": "as_source",
                                   "supplied_words": "brackets"}
    sent = fake.calls[0][1]["book"]["conventions"]
    assert len(sent) == 6 and "'Hashem'" in sent[0] and "Moshe" in sent[1]
    assert "people" in sent[1] and "places" not in sent[1] and "Egypt" in sent[2]  # people and places apart
    assert '"book.conventions"' in fake.calls[0][0]
    # 'God' and 'Moses' against them: asked again once with the reason, then listed
    assert [[p["id"] for p in req["paragraphs"]] for _, req in fake.calls] == [["p1", "p2", "p3"], ["p2"]]
    assert "against the book's conventions" in fake.calls[1][1]["note"] and "'God'" in fake.calls[1][1]["note"]
    assert len(load_flags(work)["page_001"]["p2"]) == 2


def test_the_books_own_choices_win_and_a_book_under_way_is_left_alone(tmp_path, monkeypatch):
    work = make_work(tmp_path / "a", [[para(1, 300)]])
    (work / "book.json").write_text(json.dumps({"title": "t", "conventions": {
        "divine_name": "god", "names": "english", "house": "write Rebbe, never Rabbi"}}), encoding="utf-8")
    fake = Fake(words={"פסקה 1": "and God spoke to Moses"})
    monkeypatch.setattr(T, "get_provider", lambda name, **k: fake)
    assert T.translate(work, "openai", src="Hebrew", tgt="English") == []
    sent = fake.calls[0][1]["book"]["conventions"]
    assert len(fake.calls) == 1 and len(sent) == 4 and "'the Lord'" in sent[0] and "Moses" in sent[1]
    # a book.json from before places had their own choice: they go the way of the names, as then
    assert sent[2].startswith("Names of places are in their usual English form")
    assert sent[3] == "house: write Rebbe, never Rabbi"          # the user's own sentence, as written
    # a book with translated pages and no conventions keeps going as it was
    work = make_work(tmp_path / "b", [[para(1, 300)], [para(2, 300)]])
    (work / "translations").mkdir()
    (work / "translations" / "page_001.json").write_text("{}", encoding="utf-8")
    (work / "translations" / "page_001.paras.json").write_text(json.dumps({"p1": "x"}), encoding="utf-8")
    fake2 = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **k: fake2)
    T.translate(work, "openai", src="Hebrew", tgt="English")
    assert fake2.calls and "conventions" not in fake2.calls[0][1]["book"]
    assert "conventions" not in json.loads((work / "book.json").read_text(encoding="utf-8"))


def test_conventions_only_for_hebrew_into_english_of_a_type_without_its_own(tmp_path, monkeypatch):
    from preserved_translations.styles import STYLES
    assert T.default_conventions(STYLES["general"], "Yiddish", "English")["divine_name"] == "hashem"
    assert T.default_conventions(STYLES["general"], "French", "English") == {}
    assert T.default_conventions(STYLES["general"], "English", "Hebrew") == {}
    assert T.default_conventions(STYLES["shiurim"], "Hebrew", "English") == {}   # its house style fixes them


# ---------------------------------------------------------------- garbled words

def test_garbled_words_are_seen():
    from preserved_translations.check import garbled_words, vocabulary
    assert "half in Hebrew letters: 'bulמוס'" in garbled_words("One seized by bulמוס is fed")[0]
    assert "run together: 'andwith' (and with?)" in garbled_words("he speaks arrogantly andwith pride")[0]
    assert "'tobe' (to be?)" in garbled_words("the World to Come, tobe sated there")[0]
    assert "written twice: 'the the'" in garbled_words("He gave the the Torah")[0]
    # a rare word with a small word in front of one the book uses elsewhere
    book = vocabulary(["the kingdom of the priests and the kingdom of heaven"])
    assert garbled_words("thekingdom is his", book) and not garbled_words("thekingdom is his")
    assert check(HE, EN.replace("until morning.", "until morning andwith it.")) != []


def test_real_words_are_not_garbled():
    from preserved_translations.check import garbled_words, vocabulary
    book = vocabulary(["other able land give have other able land give have hold holds self ever"] * 3)
    ok = ("Another notable island: he withholds nothing and forgives. Into the house, onto the roof, therefore "
          "today he will behave. Whenever she herself said that that was so, he had had enough. It is in Inbar. "
          "The anashim and the nashim came; **Bereishit.** In the beginning [^3] of the Torah (to wit, to all).")
    assert garbled_words(ok, book) == [] and garbled_words(ok) == []
    assert check(HE, EN) == []
    # Hebrew quoted beside English is not a mixed word
    assert garbled_words('the word אמון (amon) and "bereishit" בראשית, R. יוחנן-like') == []
    # a word the book writes elsewhere is a word, whatever it looks like
    assert garbled_words("andwith", vocabulary(["andwith"])) == []


def test_an_asterisk_on_a_bracketed_reading_is_not_a_note_marker():
    # Avot DeRabbi Natan 1: "*(משום)" is an editor's sign; the model leaves the asterisk out, and that is fine
    he = HE + " דברי רבי יוסי הגלילי *(משום) רבי עקיבא אומר (שם) ויכסהו הענן"
    en = EN + " These are the words of Rabbi Yosei HaGelili. (In the name of) Rabbi Akiva says (ibid.): the cloud covered it."
    assert check(he, en) == []
    # an asterisk that stands by a word is still a marker
    assert any("note markers" in w for w in check(HE + " דבר* אחר", EN + " Another thing."))


def test_a_word_with_letters_of_another_alphabet_is_garbled():
    from preserved_translations.check import garbled_words
    # Ibn Ezra on Genesis 1:1 (round 10): the transliteration slid into Cyrillic
    why = garbled_words("as in the verse (*u-verета*), and you shall cut it down")
    assert len(why) == 1 and "another alphabet" in why[0] and "u-verета" in why[0]
    assert any("another alphabet" in w for w in check(HE, EN + " He said lοgos."))      # a Greek omicron
    # a whole word of Greek or Russian, accents, and Latin with a hyphen are left alone
    assert garbled_words("The Greek λόγος, the α-helix, a naïve café, "
                         "Русский word.") == []


def test_prompt_rules_of_round_10():
    """The sentences the round 10 score rests on are in the instructions of
    the general type (and so in every request), with no text of an eval
    passage as their example."""
    from preserved_translations import prompt
    s = " ".join(prompt.system("Hebrew", "English").split())
    assert '[plain sense: "..."]' in s and "usual sense" not in s
    assert "write the name or the role in place of the pronoun" in s
    assert "inside a quoted verse as little as anywhere else" in s
    assert "gloss in round brackets the first time" in s and "is translated, not transliterated" in s
    assert "with no gloss rather than a guess" in s
    for leaked in ("kafa", "wedding", "the son asks"):
        assert leaked not in s
    # into Hebrew the English rule 10 is not sent
    assert "gloss in round brackets" not in prompt.system("English", "Hebrew")
