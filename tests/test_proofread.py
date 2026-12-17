import json

from preserved_translations import proofread as pr


def test_lookalike_letters_stay_plain_other_changes_are_braced():
    assert pr.mark("מי סמזלו בסור מדבר דבריה", "מי שמזלו בשור מדבר דברים") == "מי שמזלו בשור מדבר דברים"
    assert pr.mark("ויקומו עלי אויבים", "ויקומו עליו אויבים") == "ויקומו עליו אויבים"   # a dropped ו
    assert pr.mark("אחריתו בטו וענעימה:", "אחריתו בטוב ובשמחה:") == "אחריתו {בטוב ובשמחה}:"
    assert pr.mark("ושדים מבערין אות'", "ושדים מבעתין אות'") == "ושדים {מבעתין} אות'"


def test_proofread_sends_text_and_keeps_what_was_read(tmp_path, monkeypatch):
    lay = {"extractor": 3, "segments": [
        {"kind": "text", "text": "", "lines": [{"text": "סנה אחת"}, {"text": "ובז ארבעה"}]},
        {"kind": "text", "text": "x", "fixed_by": "person", "lines": [{"text": "סנה"}]}]}
    (tmp_path / "layout").mkdir()
    (tmp_path / "layout" / "p1.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    seen = {}

    class Fake:
        model = "fake"

        def __init__(self, *a, **k):
            pass

        def complete(self, system, user):
            seen["user"] = json.loads(user)
            return json.dumps({"lines": ["שנה אחת", "ובן ארבעה"]}, ensure_ascii=False)
    monkeypatch.setattr("preserved_translations.providers.llm.LLM", Fake)
    assert pr.proofread(tmp_path, log=lambda *_: None) == {"p1": 2}
    assert seen["user"]["lines"] == ["סנה אחת", "ובז ארבעה"]        # the settled box is not sent
    out = json.loads((tmp_path / "layout" / "p1.json").read_text(encoding="utf-8"))
    s = out["segments"][0]
    assert [ln["text"] for ln in s["lines"]] == ["שנה אחת", "ובן ארבעה"]
    assert s["lines"][0]["ocr_text"] == "סנה אחת" and s["text"]
    assert out["segments"][1]["lines"][0]["text"] == "סנה"
    assert json.loads((tmp_path / "proofread.json").read_text(encoding="utf-8"))["p1"][1]["before"] == "ובז ארבעה"


def test_needs_proofread_only_for_a_poor_hebrew_book(tmp_path, monkeypatch):
    from preserved_translations import jobs

    class B:
        work = tmp_path
        info = {"language": "he"}
    (tmp_path / "layout").mkdir()
    monkeypatch.setattr(jobs, "is_hebrew_letters", lambda b: True)
    lp = tmp_path / "layout" / "p1.json"
    lp.write_text(json.dumps({"segments": [{"text": "שנה"}], "strong_pairs": {"ס": ["ש"]}}), encoding="utf-8")
    assert jobs.needs_proofread(B())
    lp.write_text(json.dumps({"segments": [{"text": "שנה"}], "strong_pairs": {"ס": ["ש"]}, "proofread": "m"}),
                  encoding="utf-8")
    assert not jobs.needs_proofread(B())
    monkeypatch.setattr(jobs, "is_hebrew_letters", lambda b: False)
    lp.write_text(json.dumps({"segments": [], "strong_pairs": {"ס": ["ש"]}}), encoding="utf-8")
    assert not jobs.needs_proofread(B())
