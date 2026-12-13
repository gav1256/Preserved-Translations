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
