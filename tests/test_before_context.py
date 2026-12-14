"""The "before" context of a request follows the stream of the page: main
text from main text, a note from the note before it. Fake model only."""
import json

from preserved_translations import translate as T
from tests.test_translate_chunks import Fake


def make_work(tmp_path, pages):
    """pages: lists of (stream, text); stream "m" main text, "n" footnotes."""
    lay_dir = tmp_path / "layout"
    lay_dir.mkdir(parents=True)
    for n, paras in enumerate(pages, 1):
        segs, prs = [], []
        for i, (st, text) in enumerate(paras, 1):
            segs.append({"id": f"s{i}", "kind": "text", "text": text, "role": "body",
                         "lines": [{"bbox": [0, i * 40, 1000, i * 40 + 30]}]})
            prs.append({"id": f"p{i}", "stream": "0:0" if st == "m" else "0:1", "segs": [f"s{i}"],
                        "heading": False, "role": ""})
        lay = {"segments": segs, "paragraphs": prs, "source": "Hebrew",
               "streams": [{"id": "0:0", "level": 0, "label": "main text"},
                           {"id": "0:1", "level": 1, "label": "footnotes"}]}
        (lay_dir / f"page_{n:03d}.json").write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "book.json").write_text(json.dumps({"title": "test"}), encoding="utf-8")
    return tmp_path


def text(tag, n):
    return (f"{tag}{n} " + "מילה אחת. " * 40)[:300]


PAGES = [[("m", text("גוף", 1)), ("m", text("גוף", 2)),
          ("n", text("הערה", 1)), ("n", text("הערה", 2)), ("n", text("הערה", 3)), ("n", text("הערה", 4))],
         [("m", text("גוף", 3)), ("n", text("הערה", 5))]]


def sources(req):
    return [b["source"].split()[0] for b in req["before"]]


def by_first_id(fake):
    return {req["paragraphs"][0]["text"].split()[0]: req for _, req in fake.calls}


def test_main_text_goes_on_from_main_text_and_notes_from_notes(tmp_path, monkeypatch):
    work = make_work(tmp_path, PAGES)
    fake = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: fake)
    assert T.translate(work, "openai", src="Hebrew", tgt="English", chunk_chars=500) == []
    reqs = by_first_id(fake)
    # page 2's main text: the main text of page 1, not its four footnotes
    assert sources(reqs["גוף3"]) == ["גוף1", "גוף2"]
    assert all(b["role"] == "main text" for b in reqs["גוף3"]["before"])
    # a footnote: the footnotes before it, and the last main text it comments on
    got = sources(reqs["הערה5"])
    assert got[-1] == "גוף3" and "הערה4" in got and "הערה3" in got and "גוף2" in got
    assert len(got) == T.BEFORE_N + T.BEFORE_MAIN
    # the first footnote of the book has only main text before it
    assert sources(reqs["הערה1"]) == ["גוף1", "גוף2"]


def test_resume_rebuilds_the_context_by_stream(tmp_path, monkeypatch):
    work = make_work(tmp_path, PAGES)
    fake = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: fake)
    T.translate(work, "openai", src="Hebrew", tgt="English", chunk_chars=500)
    (work / "translations" / "page_002.json").unlink()
    fake.calls.clear()
    T.translate(work, "openai", src="Hebrew", tgt="English", chunk_chars=500)
    assert sources(by_first_id(fake)["גוף3"]) == ["גוף1", "גוף2"]


def test_single_stream_book_is_as_before(tmp_path, monkeypatch):
    work = make_work(tmp_path, [[("m", text("גוף", i)) for i in range(1, 8)]])
    fake = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: fake)
    T.translate(work, "openai", src="Hebrew", tgt="English", chunk_chars=300)
    assert sources(fake.calls[-1][1]) == ["גוף3", "גוף4", "גוף5", "גוף6"]
    assert "_stream" not in json.dumps([req for _, req in fake.calls])
