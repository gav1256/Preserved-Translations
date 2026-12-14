"""flow.json that links two paragraphs of a page to one paragraph of the
next: one link is kept, every paragraph is sent once and nothing is written
over."""
import json

from preserved_translations import translate as T
from preserved_translations.rebuild import flow as RF  # noqa: F401 - imports with the new links

from .test_translate_chunks import Fake


def _work(tmp_path, links):
    """Page 1: main text m1, m2 and notes n1, n2. Page 2: main text m1 (the
    rest of page 1's m2), m2 and a note n1."""
    lay_dir = tmp_path / "layout"
    lay_dir.mkdir(parents=True)
    texts = {1: {"m1": "ראשית דבר " + "מילה אחת. " * 30, "m2": "הפסקה השנייה נמשכת " + "מילה שתיים. " * 30,
                 "n1": "א. הערה ראשונה " + "מילה שלוש. " * 12, "n2": "ב. הערה שנייה " + "מילה ארבע. " * 12},
             2: {"m1": "המשך הפסקה מן העמוד הקודם " + "מילה חמש. " * 30, "m2": "פסקה חדשה " + "מילה שש. " * 30,
                 "n1": "ג. הערה שלישית " + "מילה שבע. " * 12}}
    for n, paras in texts.items():
        segs, prs = [], []
        for i, (pid, text) in enumerate(paras.items(), 1):
            st = "0:0" if pid.startswith("m") else "0:1"
            segs.append({"id": "s" + pid, "kind": "text", "text": text, "role": "body", "stream": st,
                         "lines": [{"bbox": [0, i * 40, 1000, i * 40 + 30], "text": text}]})
            prs.append({"id": pid, "stream": st, "segs": ["s" + pid], "heading": False, "role": "",
                        "open_end": pid in ("m2", "n2") and n == 1})
        lay = {"extractor": 3, "segments": segs, "paragraphs": prs, "source": "Hebrew",
               "streams": [{"id": "0:0", "page": 0, "level": 0, "label": "main text",
                            "paragraphs": [p["id"] for p in prs if p["stream"] == "0:0"]},
                           {"id": "0:1", "page": 0, "level": 1, "label": "footnotes",
                            "paragraphs": [p["id"] for p in prs if p["stream"] == "0:1"]}]}
        (lay_dir / f"page_{n:03d}.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "book.json").write_text(json.dumps({"title": "test"}), encoding="utf-8")
    (tmp_path / "flow.json").write_text(json.dumps({"links": links}), encoding="utf-8")
    return tmp_path, texts


def test_one_link_each():
    pages = [("a", {"streams": [{"id": "0:0", "level": 0}, {"id": "0:1", "level": 1, "label": "notes"}],
                    "paragraphs": [{"id": "p4", "stream": "0:0"}, {"id": "p9", "stream": "0:0", "open_end": True},
                                   {"id": "p25", "stream": "0:1", "open_end": True}]}),
             ("b", {"streams": [{"id": "0:0", "level": 0}, {"id": "0:1", "level": 1, "label": "notes"}],
                    "paragraphs": [{"id": "p1", "stream": "0:0"}, {"id": "p7", "stream": "0:1"}]})]
    one = T.one_link_each
    assert one([["a/p4", "b/p1"], ["a/p25", "b/p1"]], pages) == {"a/p4": "b/p1"}        # the same run of text
    assert one([["a/p25", "b/p1"], ["a/p4", "b/p1"]], pages) == {"a/p4": "b/p1"}        # whatever the order
    assert one([["a/p4", "b/p1"], ["a/p9", "b/p1"]], pages) == {"a/p9": "b/p1"}         # the open-ended one
    assert one([["a/p4", "b/p7"], ["a/p25", "b/p7"]], pages) == {"a/p25": "b/p7"}
    assert one([["a/p4", "b/p1"], ["a/p4", "b/p7"]], pages) == {"a/p4": "b/p1"}         # one into two
    assert one([["a/p4", "b/p1"], ["a/p25", "b/p7"]], pages) == {"a/p4": "b/p1", "a/p25": "b/p7"}
    assert one([["x/p1", "y/p1"], ["x/p2", "y/p1"], "junk", ["a"]], pages) == {"x/p1": "y/p1"}  # pages not known
    assert one([], pages) == {} and one(None, pages) == {}


def test_two_paragraphs_linked_to_one_lose_nothing(tmp_path, monkeypatch):
    links = [["page_001/m2", "page_002/m1"], ["page_001/n2", "page_002/m1"]]
    work, texts = _work(tmp_path, links)
    import sefer_ocr.extract as E
    monkeypatch.setattr(E, "write_links", lambda w: links)
    fake = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: fake)
    assert T.translate(work, provider="fake", src="Hebrew", tgt="English") == []
    sent = [p["text"] for _, req in fake.calls if "paragraphs" in req for p in req["paragraphs"]]
    # every paragraph of the book went to the model once: page 2's opening is not sent twice
    assert sum("המשך הפסקה" in t for t in sent) == 1
    joined = next(t for t in sent if "המשך הפסקה" in t)
    assert joined.startswith("הפסקה השנייה") and "הערה שנייה" not in joined
    alone = next(t for t in sent if "הערה שנייה" in t)
    assert "המשך" not in alone
    p1 = json.loads((work / "translations" / "page_001.paras.json").read_text(encoding="utf-8"))
    p2 = json.loads((work / "translations" / "page_002.paras.json").read_text(encoding="utf-8"))
    assert set(p1) == {"m1", "m2", "n1", "n2"} and set(p2) == {"m1", "m2", "n1"}
    assert all(v.strip() for v in list(p1.values()) + list(p2.values()))
    # the note's translation is whole on its own page; the main paragraph's is shared over the two pages
    answer = "EN(" + alone[:20] + ")" + " word" * (len(alone) // 5)
    assert p1["n2"] == answer
    whole = "EN(" + joined[:20] + ")" + " word" * (len(joined) // 5)
    assert (p1["m2"] + " " + p2["m1"]).split() == whole.split()
    # the other readers of flow.json make the same choice
    assert T.links_of(work) == {"page_001/m2": "page_002/m1"}
    from preserved_translations import notes
    assert notes.of_work(work)._links == {"page_001/m2": "page_002/m1"}
