"""Reading a model's reply: text around the object, line breaks in strings,
cut-off replies."""
import json

import pytest

from preserved_translations import translate as T
from preserved_translations.providers import parse_json_object, reply_parts
from tests.test_translate_chunks import Fake, make_work, para


def test_text_after_the_object_with_braces():
    assert parse_json_object('{"translations":{"p1":"a"}} note {x}') == {"translations": {"p1": "a"}}


def test_text_before_the_object_with_braces_and_code_fence():
    reply = 'Here {as asked}:\n```json\n{"translations": {"p1": "a {b}"}, "terms": []}\n```'
    assert parse_json_object(reply)["translations"] == {"p1": "a {b}"}


def test_raw_line_break_inside_a_string():
    assert parse_json_object('{"translations": {"p1": "one\ntwo\tthree"}}')["translations"]["p1"] == "one\ntwo\tthree"


def test_cut_off_reply_keeps_the_finished_paragraphs_only():
    reply = '{"translations": {"p1": "first \\"quoted\\" one", "p2": "second\nline", "p3": "cut off in the mid'
    ans = parse_json_object(reply)
    assert ans == {"translations": {"p1": 'first "quoted" one', "p2": "second\nline"}, "_cut_off": True}
    with pytest.raises(ValueError):
        parse_json_object(reply, salvage=False)


def test_cut_off_inside_terms_keeps_translations_not_term_fields():
    reply = '{"translations": {"p1": "a"}, "terms": [{"source": "x", "target": "y"}, {"source": "z'
    assert parse_json_object(reply)["translations"] == {"p1": "a"}


def test_nothing_usable_is_an_error():
    for bad in ("", "no json here", '{"translations": {"p1": "cut'):
        with pytest.raises(ValueError):
            parse_json_object(bad)


def test_reply_parts_checks_types():
    got, terms = reply_parts({"translations": {"p1": "a", "p2": 7, "p3": None, "p4": {"x": 1}, "p5": ["a"]},
                              "terms": "none"})
    assert got == {"p1": "a", "p2": "7"} and terms == []
    assert reply_parts({"p1": "a"}) == ({"p1": "a"}, [])
    assert reply_parts(["p1"]) == ({}, []) and reply_parts({"translations": []}) == ({}, [])


class CutOff(Fake):
    """The first reply stops in the middle of its last paragraph."""

    def complete(self, system, user):
        text = super().complete(system, user)
        if len(self.calls) == 1:
            return text[:text.rindex('"', 0, text.rindex('"terms"')) - 3]
        return text


def test_cut_off_reply_asks_again_only_for_what_is_missing(tmp_path, monkeypatch):
    work = make_work(tmp_path, [[para(i, 300) for i in range(4)]])
    fake = CutOff()
    monkeypatch.setattr(T, "get_provider", lambda name, **kw: fake)
    T.translate(work, "openai", src="Hebrew", tgt="English", chunk_chars=5000)
    asked = [[p["id"] for p in req["paragraphs"]] for _, req in fake.calls]
    assert asked == [["p1", "p2", "p3", "p4"], ["p4"]]
    tr = json.loads((work / "translations" / "page_001.json").read_text(encoding="utf-8"))
    assert set(tr) == {"s1", "s2", "s3", "s4"}
