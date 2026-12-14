"""Translation requests in chunks, translation types and book glossaries,
with a fake model (no network)."""
import json
import re

import pytest

from preserved_translations import translate as T
from preserved_translations.styles import STYLES, packs, shiurim


def make_work(tmp_path, pages):
    """pages: list of lists of paragraph texts -> a work folder with layouts."""
    lay_dir = tmp_path / "layout"
    lay_dir.mkdir(parents=True)
    for n, paras in enumerate(pages, 1):
        segs, prs = [], []
        for i, text in enumerate(paras, 1):
            segs.append({"id": f"s{i}", "kind": "text", "text": text, "role": "body",
                         "lines": [{"bbox": [0, i * 40, 1000, i * 40 + 30]}]})
            prs.append({"id": f"p{i}", "stream": "0:0", "segs": [f"s{i}"], "heading": False, "role": ""})
        lay = {"segments": segs, "paragraphs": prs, "source": "Hebrew",
               "streams": [{"id": "0:0", "label": "main text", "paragraphs": [p["id"] for p in prs]}]}
        (lay_dir / f"page_{n:03d}.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "book.json").write_text(json.dumps({"title": "test"}), encoding="utf-8")
    return tmp_path


class Fake:
    """Translates "text" to "EN(<text>)"; can drop ids or fail on big requests."""

    def __init__(self, drop_once=(), fail_over=None, words=None):
        self.calls, self.drop_once, self.fail_over, self.words = [], set(drop_once), fail_over, words or {}

    def complete(self, system, user):
        req = json.loads(user)
        self.calls.append((system, req))
        if "review" in req:
            return json.dumps({"changes": [{"id": r["id"], "old": "EN", "new": "English"} for r in req["review"]],
                               "ambiguities": []})
        paras = [p for p in req["paragraphs"] if not p.get("keep")]
        if self.fail_over and len(paras) > self.fail_over:
            raise RuntimeError("the reply was cut off (too long)")
        out = {}
        for p in paras:
            if p["id"] in self.drop_once:
                self.drop_once.discard(p["id"])
                continue
            # about as long as a real translation, so the free check (check.py) passes it
            text = "EN(" + p["text"][:20] + ")" + " word" * (len(p["text"]) // 5)
            for k, v in self.words.items():
                if k in p["text"]:
                    text += " " + v
            out[p["id"]] = ("ED:" + text) if "draft" in req else text
        return json.dumps({"translations": out, "terms": []})


@pytest.fixture
def fake(monkeypatch):
    holder = {}

    def get(name, **kw):
        holder.setdefault("p", Fake())
        return holder["p"]
    monkeypatch.setattr(T, "get_provider", get)
    return holder


def para(n, size=1000):
    return (f"פסקה {n} " + "מילה אחת. " * size)[:size]


def test_page_is_sent_in_chunks_of_whole_paragraphs(tmp_path, fake):
    work = make_work(tmp_path, [[para(i) for i in range(6)]])
    fake["p"] = Fake()
    assert T.translate(work, "openai", src="Hebrew", tgt="English", chunk_chars=2500) == []
    reqs = [r for _, r in fake["p"].calls]
    assert [len(r["paragraphs"]) for r in reqs] == [2, 2, 2]
    # the second request sees the first one's translations as context
    assert reqs[1]["before"][-1]["translation"].endswith(" word")
    assert reqs[0]["after"] and reqs[0]["after"][0]["text"].startswith("פסקה 2")
    tr = json.loads((work / "translations" / "page_001.json").read_text(encoding="utf-8"))
    assert set(tr) == {f"s{i}" for i in range(1, 7)}


def test_long_paragraph_goes_in_parts_and_is_joined(tmp_path, fake):
    work = make_work(tmp_path, [[para(0, 5000)]])
    fake["p"] = Fake()
    T.translate(work, "openai", src="Hebrew", tgt="English", chunk_chars=2000)
    reqs = [r for _, r in fake["p"].calls]
    assert len(reqs) == 3 and reqs[1]["paragraphs"][0]["part"] == "2 of 3"
    assert all(len(r["paragraphs"][0]["text"]) <= 2000 for r in reqs)
    paras = json.loads((work / "translations" / "page_001.paras.json").read_text(encoding="utf-8"))
    assert paras["p1"].count("EN(") == 3


def test_dropped_paragraph_and_cut_off_reply_are_asked_again(tmp_path, fake):
    work = make_work(tmp_path, [[para(i, 300) for i in range(4)]])
    fake["p"] = Fake(drop_once={"p3"}, fail_over=2)
    T.translate(work, "openai", src="Hebrew", tgt="English", chunk_chars=5000)
    tr = json.loads((work / "translations" / "page_001.json").read_text(encoding="utf-8"))
    assert set(tr) == {"s1", "s2", "s3", "s4"} and "_partial" not in tr


def test_split_parts_keeps_sentences_whole():
    text = " ".join(f"משפט מספר {i}." for i in range(200))
    parts = T.split_parts(text, 500)
    assert all(len(p) <= 500 for p in parts)
    assert " ".join(parts) == text
    assert all(p.endswith(".") for p in parts)


def test_shiurim_prompt_has_no_amshinov_or_named_ancestor():
    s = shiurim.system() + shiurim.editor_system() + shiurim.audit_system()
    for word in ("Shemayale", "Aleksander", "Amshinov", "Shimon Shalom", "Morgenstern", "Milikowsky",
                 "the system removes", "every week", "_CONTRACT", "leaves"):
        assert word not in s, word
    assert "FAITHFUL FIRST" in s and "HOUSE STYLE" in s and '"translations"' in s
    assert not any("Shimon" in t["target"] for t in shiurim.GLOSSARY)
    assert STYLES["shiurim"].target == "English"


def test_shiurim_type_glossary_glosses_and_amshinov_pack(tmp_path, fake):
    work = make_work(tmp_path, [["מזל טוב ר' שמעלה " + para(1, 300), para(2, 300)], [para(3, 300)]])
    fake["p"] = Fake(words={"פסקה 1": "kedushah (holiness)"})
    T.translate(work, "openai", src="Hebrew", style="shiurim", glossaries=["amshinov"], chunk_chars=300)
    sys0, req0 = fake["p"].calls[0]
    assert sys0.startswith("Translate the supplied Hebrew faithfully")
    got = {g["source"]: g["target"] for g in req0["glossary"]}
    assert got["מזל טוב"] == "Mazel tov" and "Reb Shemayale" in got.values()
    assert len([v for v in got.values() if v == "Reb Shemayale"]) == 1  # spelling variants sent once
    assert any("Amshinov" in r for r in req0["book"]["house_rules"])
    assert req0["already_glossed"] == []
    assert fake["p"].calls[-1][1]["already_glossed"] == ["kedushah"]
    # without the pack: no Amshinov names
    fake["p"] = Fake()
    work2 = make_work(tmp_path / "b", [["ר' שמעלה " + para(1, 300)]])
    T.translate(work2, "openai", src="Hebrew", style="shiurim")
    req = fake["p"].calls[0][1]
    assert "house_rules" not in req["book"] and not any("Shemayale" in g["target"] for g in req["glossary"])


def test_editor_and_checker_passes(tmp_path, fake):
    work = make_work(tmp_path, [[para(1, 300)]])
    fake["p"] = Fake()
    T.translate(work, "openai", src="Hebrew", tgt="English", edit_pass=True, audit_pass=True)
    systems = [s for s, _ in fake["p"].calls]
    assert len(systems) == 3 and "draft" in fake["p"].calls[1][1] and "review" in fake["p"].calls[2][1]
    paras = json.loads((work / "translations" / "page_001.paras.json").read_text(encoding="utf-8"))
    assert paras["p1"].startswith("ED:English(")
    assert (work / "audit" / "page_001.json").exists()


def test_manual_requests_per_chunk(tmp_path):
    work = make_work(tmp_path, [[para(i) for i in range(4)]])
    assert T.translate(work, "manual", src="Hebrew", tgt="English", chunk_chars=2000) == ["page_001"]
    assert json.loads((work / "requests" / "next.json").read_text())["request"] == "page_001"
    req = (work / "requests" / "page_001.txt").read_text(encoding="utf-8")
    ids = re.findall(r'"id": "(p\d)"', req)
    (work / "answers").mkdir(exist_ok=True)
    (work / "answers" / "page_001.json").write_text(json.dumps({"translations": {i: "x" for i in ids}}))
    assert T.translate(work, "manual", src="Hebrew", tgt="English", chunk_chars=2000) == ["page_001"]
    assert json.loads((work / "requests" / "next.json").read_text())["request"] == "page_001~2"
    (work / "answers" / "page_001~2.json").write_text(json.dumps({"translations": {"p3": "y", "p4": "z"}}))
    assert T.translate(work, "manual", src="Hebrew", tgt="English", chunk_chars=2000) == []
    assert not (work / "requests" / "next.json").exists()


def test_user_pack_files(tmp_path, monkeypatch):
    d = tmp_path / "glossaries"
    d.mkdir()
    (d / "mybook.json").write_text(json.dumps({"label": "Mine", "terms": [{"source": "א", "target": "b"}],
                                               "rules": ["r"]}), encoding="utf-8")
    monkeypatch.setattr(packs, "user_dir", lambda: d)
    assert "mybook" in packs.all_packs() and "amshinov" in packs.all_packs()
    assert packs.load(["mybook", "nope"]) == ([{"source": "א", "target": "b"}], ["r"])
