"""Unclear spots settled by other readers before the person is asked."""
import json

from preserved_translations import jobs, spots

from .test_rescan import _book_with_spot


def test_judge():
    lex = {w: 1 for w in "שמחת חתן וכלה במשך השנה ראשונה".split()}
    ocr = "שמחת חתן וכלה במעוך ה'עונה ראשוונה"
    good = "שמחת חתן וכלה במשך השנה ראשונה"
    assert spots.judge(ocr, [("dicta", good)], lex, {}) == (good, "dicta")          # close to OCR, real words
    assert spots.judge(ocr, [("dicta", "שמחת חתן")], {}, {}) is None                # words not known
    junk = "אבגד הוזח טיכל מנסע פצקר שתאב"                                            # OCR read nothing like it
    assert spots.judge(junk, [("dicta", good)], lex, {}) is None                    # one reader, far from OCR
    assert spots.judge(junk, [("dicta", good), ("engine", good)], lex, {}) == (good, "dicta")   # two agree
    assert spots.judge(ocr, [("dicta", "חתן וכלה")], lex, {}) is None               # words lost
    assert spots.judge(ocr, [("dicta", ocr), ("engine", ocr)], lex, {}) == (ocr, "dicta")   # OCR was right


def test_chain_settles_spot_and_keeps_suggestions(tmp_path, package, monkeypatch):
    b = _book_with_spot(tmp_path, package)
    jobs.check_pages(b, quiet=True)
    calls = []
    monkeypatch.setattr(spots, "read_dicta", lambda crop, heb: calls.append("dicta") or "")
    monkeypatch.setattr(spots, "read_google", lambda crop, heb: calls.append("google") or "Tbe priests")
    monkeypatch.setattr(spots, "read_engine",
                        lambda crop, heb: calls.append("engine") or ["The priests entered from"])
    r = spots.resolve(b, ["dicta", "google", "engine", "ai"])      # AI not turned on: not tried
    assert r.pop("words")["left"] == 0                              # the single words, after the spots
    assert r == {"settled": 1, "left": 0, "by": {"engine": 1}} and calls == ["dicta", "google", "engine"]
    seg = json.loads((b.work / "layout" / "p001.json").read_text())["segments"][-1]
    assert seg["text"] == "The priests entered from" and seg["fixed_by"].startswith("auto")


def test_unsettled_spot_gets_suggestions(tmp_path, package, monkeypatch):
    b = _book_with_spot(tmp_path, package)
    jobs.check_pages(b, quiet=True)

    def offline(crop, heb):
        raise OSError("no network")
    monkeypatch.setattr(spots, "read_dicta", offline)
    monkeypatch.setattr(spots, "read_google", lambda crop, heb: "")
    monkeypatch.setattr(spots, "read_engine", lambda crop, heb: ["Tbe prlests entcred"])
    r = spots.resolve(b, ["dicta", "google", "engine"])
    assert r["settled"] == 0 and r["left"] == 1
    e = next(e for e in jobs.rescan_report(b)["rescan"] if e["action"] == "unclear")
    assert spots.suggestions_for(b, e) == [{"text": "Tbe prlests entcred", "by": "our OCR, close up"}]


# --- an AI reader that "corrects" the print -----------------------------------------
HEBREW_FONTS = ["/usr/share/fonts/truetype/culmus/FrankRuehlCLM-Medium.ttf",
                "/usr/share/fonts/truetype/noto/NotoSerifHebrew-Regular.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/david.ttf",
                "C:/Windows/Fonts/arial.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf"]
GOOD = "הכהנים נכנסו מן המזרח בבוקר"
# (what is printed, what the page's OCR read, our OCR close up, the AI model's "corrected" reading)
REWRITES = [
    # a misprint (two letters changed places): the AI writes the word that was meant
    ("שמחת חתן וכלה במשך השנה ראשנוה", "שמחת חתן וכלה במעוך חשנה ראשנוה",
     "שמחת חתן וכלה במשר השנה ראשנוה", "שמחת חתן וכלה במשך השנה ראשונה"),
    # an abbreviation: the AI writes a common word that looks like it
    ('אמר הקב"ה מאי טעמא דאמר רבא', 'אמר הקב"ה מאי טעטא דאטר רבא',
     'אמר הקב"ה מאי טעמא דאטר רבא', "אמר הקבלה מאי טעמא דאמר רבא"),
    # Aramaic: the AI writes the Hebrew word
    ("מאי טעמא דאמר רבא כדתניא איתמר", "מאי טעטא דאטר רבא כדתניא איתמר",
     "מאי טעמא דאטר רבא כדתניא איתמר", "מה טעם שאמר רבא כדתניא נאמר"),
    # Yiddish: the AI writes the Hebrew word that looks like it
    ("וואס שמחת חתן וכלה פון השנה", "וואס שמחת חתו וכלח פון חשנה",
     "וואס שמחת חתן וכלח פון השנה", "שמחת חתן וכלה מן השנה ראשונה"),
]


def _hebrew_font(size):
    from pathlib import Path
    from PIL import ImageFont
    for p in HEBREW_FONTS:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size)


def _hebrew_book(tmp_path, package, spots_on_pages, spot_height=40):
    """A book in Hebrew letters: on each page seven lines read well and one
    line read badly. spots_on_pages: (printed, ocr) for each page; the page
    image has the printed text drawn in a Hebrew typeface, so the spot's crop
    shows the print."""
    from PIL import Image, ImageDraw
    from preserved_translations.library import Library
    b = Library(tmp_path / "lib").import_path(package)
    b.save_info(language="he")
    (b.work / "layout").mkdir()
    (b.work / "translations").mkdir()
    for n, (printed, ocr) in enumerate(spots_on_pages, 1):
        key = f"p{n:03d}"
        lay = {"image": f"{key}.png", "size": [1240, 1754], "direction": "rtl", "gutter": None,
               "streams": [{"id": "0:0", "page": 0}], "source": f"{key}.png", "segments": []}
        im = Image.new("RGB", (1240, 1754), "white")
        d = ImageDraw.Draw(im)
        for i in range(1, 9):
            y = 100 + 70 * i
            h = 40 if i < 8 else spot_height
            conf, text, shown = (92, GOOD, GOOD) if i < 8 else (25, ocr, printed)
            lay["segments"].append({"id": f"s{i}", "kind": "text", "bbox": [150, y, 1000, y + h], "text": text,
                                    "stream": "0:0", "lines": [{"bbox": [150, y, 1000, y + h], "text": text,
                                                                "conf": conf, "height": h, "body": 18}]})
            d.text((150, y), shown[::-1], font=_hebrew_font(34), fill="black")    # drawn right to left
        im.save(b.work / "pages" / f"{key}.png")
        (b.work / "layout" / f"{key}.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
        (b.work / "translations" / f"{key}.json").write_text("{}", encoding="utf-8")
    return b


def _lexicon():
    import pytest
    from sefer_ocr import lexicon
    lex = lexicon.load()
    if lex is None:
        pytest.skip("no Hebrew word list")
    return lex


def test_ai_reading_that_corrects_the_print_is_not_used():
    """The word the AI model puts in is a real word, so by the word list alone
    its reading is the best one; it is used only if the other readers read
    each of its words."""
    lex = _lexicon()
    for printed, ocr, engine, ai in REWRITES:
        assert spots.known_share(ai, lex, {}) >= spots.known_share(printed, lex, {})    # the trap
        assert spots.judge(ocr, [("ai", ai)], lex, {}) is None                           # the AI model alone
        got = spots.judge(ocr, [("engine", engine), ("ai", ai)], lex, {})
        assert got is None or got[0] != ai, (printed, got)
        assert not spots.ai_borne_out(ai, ocr, [("engine", engine), ("ai", ai)])
        # even when another reader reads the print right, the AI's own word is not taken over it
        got = spots.judge(ocr, [("dicta", printed), ("ai", ai)], lex, {})
        assert got is None or got == (printed, "dicta"), (printed, got)
        # the same model copying the print letter for letter is a second reader like any other
        assert spots.judge(ocr, [("engine", printed), ("ai", printed)], lex, {})[0] == printed


def test_ai_reading_borne_out_word_for_word_is_used():
    lex = _lexicon()
    ocr = "שמחת חתז וכלה במעוך חשנה ראשוונה"
    dicta = "שמחת חתן וכלה במשך חשנה ראשונה"       # each reader has one word wrong,
    engine = "שמחת חתן וכלה במעוך השנה ראשונה"     # not the same one
    ai = "שמחת חתן וכלה במשך השנה ראשונה"          # the AI's words are all words they read
    assert spots.ai_borne_out(ai, ocr, [("dicta", dicta), ("engine", engine), ("ai", ai)])
    assert spots.judge(ocr, [("dicta", dicta), ("engine", engine), ("ai", ai)], lex, {}) == (ai, "ai")
    assert not spots.ai_borne_out(ai, ocr, [("ai", ai)])                 # no reader beside it
    assert not spots.ai_borne_out(ai, ocr, [("engine", "אבגד הוזח"), ("ai", ai)])   # the other read another line
    # the AI model agrees with another reader: that reader's text is used, as before
    assert spots.judge("אבגד הוזח טיכל מנסע פצקר שתאב", [("engine", ai), ("ai", ai)], lex, {}) == (ai, "engine")


def test_scrambled_print_goes_to_the_person_not_to_the_ai(tmp_path, package, monkeypatch):
    """The whole chain on crops of text drawn in a Hebrew typeface: the print
    has a word that is no word; the fake AI model returns the nearest common
    word. Nothing is settled with the AI's text; it is offered as a suggestion."""
    from PIL import Image
    _lexicon()
    b = _hebrew_book(tmp_path, package, [(p, o) for p, o, _, _ in REWRITES])
    rep = jobs.check_pages(b, quiet=True)
    found = [e for e in rep["rescan"] if e["action"] == "unclear"]
    assert len(found) == len(REWRITES), rep["rescan"]
    by_ocr = {o: (p, en, ai) for p, o, en, ai in REWRITES}
    asked = []

    def reading(crop, which):
        with Image.open(crop) as im:
            assert im.height < 200 and im.convert("L").getextrema()[0] < 128     # the spot's crop, with its ink
        e = next(e for e in found if (b.work / e["crop"]) == crop)
        return by_ocr[e["ocr"]][which]

    def fake_ai(crop, heb, backend, **kw):
        asked.append(crop)
        return reading(crop, 2)
    monkeypatch.setattr(spots, "read_dicta", lambda crop, heb: "")
    monkeypatch.setattr(spots, "read_engine", lambda crop, heb: [reading(crop, 1)])
    monkeypatch.setattr(spots, "read_ai", fake_ai)
    r = spots.resolve(b, ["dicta", "engine", "ai"], ai="anthropic")
    assert len(asked) == len(REWRITES)                       # the AI model was tried on every spot
    assert r["by"].get("ai", 0) == 0 and r["settled"] == 0 and r["left"] == len(REWRITES)
    for n in range(1, len(REWRITES) + 1):
        seg = json.loads((b.work / "layout" / f"p{n:03d}.json").read_text(encoding="utf-8"))["segments"][-1]
        assert not seg.get("fixed_by") and seg["text"] == REWRITES[n - 1][1]
    left = [e for e in jobs.rescan_report(b)["rescan"] if e["action"] == "unclear"]
    for e in left:
        printed, engine, ai = by_ocr[e["ocr"]]
        assert {"text": ai, "by": "AI model"} in spots.suggestions_for(b, e)      # offered, to pick or correct


def test_ai_prompt_says_copy_do_not_correct():
    p = jobs.spot_prompt("Hebrew")
    assert "exactly as printed" in p and "do not correct spelling" in p
    assert "abbreviations" in p and "\u05f3" in p and "\u05f4" in p


# --- one answer for every copy of the same misreading; fixes that last ----------------
TITLE = ("שמחת חתן וכלה במשך השנה ראשונה", "שמחת חתו וכלח במעוך חשנה ראשוונה")


def _last(b, n):
    return json.loads((b.work / "layout" / f"p{n:03d}.json").read_text(encoding="utf-8"))["segments"][-1]


def test_one_answer_settles_the_same_misreading_on_other_pages(tmp_path, package):
    other = ("מאי טעמא דאמר רבא כדתניא איתמר", "מאי טעטא דאטר רבא כדחניא איחמר")
    b = _hebrew_book(tmp_path, package, [TITLE, other, TITLE, TITLE])
    # page 4: the same letters read in type half as large: another line, not a copy of the title
    lay = json.loads((b.work / "layout" / "p004.json").read_text(encoding="utf-8"))
    sg = lay["segments"][-1]
    sg["bbox"][3] = sg["bbox"][1] + 20
    sg["lines"][0].update(bbox=list(sg["bbox"]), height=20)
    (b.work / "layout" / "p004.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    rep = jobs.check_pages(b, quiet=True)
    found = {e["where"]["key"]: e for e in rep["rescan"] if e["action"] == "unclear"}
    assert sorted(found) == ["p001", "p002", "p003", "p004"]
    same = jobs.same_misreads(b, found["p001"])
    assert [e["where"]["key"] for e in same] == ["p003"]            # not p002 (other text), not p004 (other size)
    done = jobs.fix_spot(b, found["p001"], TITLE[0], "typed", also=same)
    assert [e["where"]["key"] for e in done] == ["p003"]
    assert _last(b, 1)["text"] == TITLE[0] and _last(b, 1)["fixed_by"] == "typed"
    assert _last(b, 3)["text"] == TITLE[0] and _last(b, 3)["fixed_by"] == "typed, as on p001 s8"
    assert _last(b, 3)["ocr_text"] == TITLE[1]                       # what OCR read is kept
    assert not (b.work / "translations" / "p003.json").exists()     # translated again
    assert not _last(b, 4).get("fixed_by") and not _last(b, 2).get("fixed_by")
    left = [e["where"]["key"] for e in jobs.rescan_report(b)["rescan"] if e["action"] == "unclear"]
    assert left == ["p002", "p004"]
    notes = [json.loads(ln) for ln in jobs.history_path(b.work).read_text(encoding="utf-8").splitlines()]
    assert [(h["key"], h["old"], h["new"]) for h in notes] == [("p001", TITLE[1], TITLE[0]), ("p003", TITLE[1], TITLE[0])]
    # without `also`, only the one spot is changed
    b2 = _hebrew_book(tmp_path / "two", package, [TITLE, TITLE])
    e = next(e for e in jobs.check_pages(b2, quiet=True)["rescan"] if e["action"] == "unclear")
    assert jobs.fix_spot(b2, e, TITLE[0], "typed") == [] and not _last(b2, 2).get("fixed_by")


def test_settled_spot_outlives_a_second_reading_and_the_book_passes(tmp_path, package):
    b = _hebrew_book(tmp_path, package, [TITLE, TITLE])
    as_read = {n: (b.work / "layout" / f"p{n:03d}.json").read_text(encoding="utf-8") for n in (1, 2)}
    found = [e for e in jobs.check_pages(b, quiet=True)["rescan"] if e["action"] == "unclear"]
    jobs.fix_spot(b, found[0], TITLE[0], "typed", also=found[1:])
    # 1. the page is read again (the reader tuned to the book): the new layout knows nothing of the fix,
    #    reads the line a little differently and numbers its boxes anew
    lay = json.loads(as_read[1])
    lay["adapted"] = True
    lay["segments"][-1].update(id="s9", text="שמחת חתן וכלח במעוך השנה ראשוונה")
    lay["segments"][-1]["bbox"][0] += 6
    (b.work / "layout" / "p001.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    (b.work / "translations" / "p001.json").write_text("{}", encoding="utf-8")
    # 2. a pass over the book (fix_square and the like) builds the box's text from its lines again
    lay = json.loads((b.work / "layout" / "p002.json").read_text(encoding="utf-8"))
    lay["segments"][-1]["text"] = lay["segments"][-1]["lines"][0]["text"]
    (b.work / "layout" / "p002.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    rep = jobs.check_pages(b, quiet=True)
    assert not [e for e in rep["rescan"] if e["action"] == "unclear"]
    assert _last(b, 1)["text"] == TITLE[0] and _last(b, 1)["fixed_by"] == "typed" and _last(b, 1)["id"] == "s9"
    assert _last(b, 2)["text"] == TITLE[0] and _last(b, 2)["fixed_by"].startswith("typed, as on p001")
    assert not (b.work / "translations" / "p001.json").exists()     # translated again with the right text
    assert jobs.restore_fixes(b) == 0                                # nothing more to put back
    # 3. a new photo of the page: it is read afresh, and the old answer is not forced on it
    from PIL import Image
    Image.new("RGB", (1240, 1754), "white").save(b.work / "pages" / "p001.png")
    (b.work / "layout" / "p001.json").write_text(as_read[1], encoding="utf-8")
    assert jobs.restore_fixes(b) == 0 and not _last(b, 1).get("fixed_by")
