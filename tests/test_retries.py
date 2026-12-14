"""A busy service is waited out, finished answers survive a failure, and a
paragraph that cannot be had does not stop the book. Fake models only: no
network, no real waiting."""
import json

import pytest

from preserved_translations import translate as T
from preserved_translations.check import load_flags
from preserved_translations.providers import retry
from tests.test_translate_chunks import Fake, make_work, para


class RateLimitError(Exception):       # the SDKs' own classes, by name and status
    status_code = 429


class AuthenticationError(Exception):
    status_code = 401


class _Resp:
    def __init__(self, status, headers=None):
        self.status_code, self.headers = status, headers or {}


class HTTPStatusError(Exception):
    def __init__(self, status, headers=None):
        super().__init__(f"Error code: {status}")
        self.response = _Resp(status, headers)


def test_kinds_of_error():
    assert retry.kind_of(RateLimitError("slow down")) == "busy"
    assert retry.kind_of(HTTPStatusError(529)) == "busy" and retry.kind_of(HTTPStatusError(503)) == "busy"
    assert retry.kind_of(ConnectionResetError()) == "busy" and retry.kind_of(TimeoutError()) == "busy"
    assert retry.kind_of(type("APIConnectionError", (Exception,), {})()) == "busy"
    assert retry.kind_of(AuthenticationError("bad key")) == "fatal"
    assert retry.kind_of(HTTPStatusError(404)) == "fatal"
    assert retry.kind_of(RateLimitError("You exceeded your current quota (insufficient_quota)")) == "fatal"
    assert retry.kind_of(RuntimeError("the reply was cut off")) == "other"
    assert retry.kind_of(ValueError("no JSON")) == "other"


def test_with_retries_waits_longer_each_time_and_honours_retry_after():
    waits, said = [], []
    errors = [RateLimitError("a"), HTTPStatusError(429, {"retry-after": "7"}), ConnectionError("b")]

    def fn():
        if errors:
            raise errors.pop(0)
        return "ok"
    assert retry.with_retries(fn, sleep=waits.append, say=lambda *a, **k: said.append(a[0])) == "ok"
    assert len(waits) == 3 and 4 <= waits[0] <= 6 and waits[1] == 7 and 16 <= waits[2] <= 24
    assert "waiting" in said[0] and "RateLimitError" in said[0]


def test_with_retries_gives_up_and_does_not_retry_fatal_errors():
    waits, n = [], []

    def busy():
        n.append(1)
        raise RateLimitError("still")
    with pytest.raises(RateLimitError):
        retry.with_retries(busy, tries=4, sleep=waits.append, say=lambda *a, **k: None)
    assert len(n) == 4 and len(waits) == 3

    def bad_key():
        n.append(1)
        raise AuthenticationError("no")
    n.clear()
    with pytest.raises(AuthenticationError):
        retry.with_retries(bad_key, sleep=waits.append, say=lambda *a, **k: None)
    assert len(n) == 1 and len(waits) == 3


class Flaky(Fake):
    """Raises the queued errors, one per request, before answering."""

    def __init__(self, errors=(), refuse=(), fail_from=None):
        super().__init__()
        self.errors, self.refuse, self.fail_from, self.tried = list(errors), set(refuse), fail_from, 0

    def complete(self, system, user):
        self.tried += 1
        if self.errors:
            raise self.errors.pop(0)
        if self.fail_from and self.tried >= self.fail_from:
            raise RateLimitError("for good")
        req = json.loads(user)
        ids = {p["id"] for p in req.get("paragraphs", []) if not p.get("keep")}
        if ids & self.refuse:
            raise RuntimeError("translation declined")
        return super().complete(system, user)


@pytest.fixture
def no_wait(monkeypatch):
    waits = []
    monkeypatch.setattr(T, "_sleep", waits.append)
    return waits


def run(work, monkeypatch, fake, **kw):
    monkeypatch.setattr(T, "get_provider", lambda name, **k: fake)
    return T.translate(work, "gemini", src="Hebrew", tgt="English", chunk_chars=700, **kw)


def test_busy_service_is_waited_out(tmp_path, monkeypatch, no_wait, capsys):
    work = make_work(tmp_path, [[para(1, 300), para(2, 300)]])
    fake = Flaky(errors=[RateLimitError("429"), ConnectionError("reset"), HTTPStatusError(529)])
    assert run(work, monkeypatch, fake) == []
    assert len(no_wait) == 3 and fake.tried == 4
    assert "waiting" in capsys.readouterr().out
    assert load_flags(work) == {}


def test_wrong_key_stops_at_once(tmp_path, monkeypatch, no_wait):
    work = make_work(tmp_path, [[para(1, 300)]])
    with pytest.raises(AuthenticationError):
        run(work, monkeypatch, Flaky(errors=[AuthenticationError("401")]))
    assert no_wait == []


def test_failure_in_mid_page_keeps_the_finished_requests(tmp_path, monkeypatch, no_wait):
    work = make_work(tmp_path, [[para(i, 300) for i in range(1, 7)]])     # three requests of two
    fake = Flaky(fail_from=3)
    with pytest.raises(RateLimitError):
        run(work, monkeypatch, fake)
    assert len(fake.calls) == 2
    kept = json.loads((work / "answers" / "page_001~2.json").read_text(encoding="utf-8"))
    assert set(kept["translations"]) == {"p3", "p4"} and kept["request_hash"]
    assert not (work / "translations" / "page_001.json").exists()
    # the next run asks only for what is missing, with the kept answers as context
    fake2 = Flaky()
    assert run(work, monkeypatch, fake2) == []
    assert [[p["id"] for p in req["paragraphs"]] for _, req in fake2.calls] == [["p5", "p6"]]
    assert fake2.calls[0][1]["before"][-1]["source"].startswith("פסקה 4")
    tr = json.loads((work / "translations" / "page_001.json").read_text(encoding="utf-8"))
    assert set(tr) == {f"s{i}" for i in range(1, 7)}
    # the page is written: its kept answers are gone
    assert list((work / "answers").glob("*.json")) == []


def test_kept_answer_for_other_text_is_not_used(tmp_path, monkeypatch, no_wait):
    work = make_work(tmp_path, [[para(i, 300) for i in range(1, 5)]])
    with pytest.raises(RateLimitError):
        run(work, monkeypatch, Flaky(fail_from=2))
    make_work(tmp_path / "new", [[para(i, 300) for i in range(11, 15)]])
    (work / "layout" / "page_001.json").write_text(
        (tmp_path / "new" / "layout" / "page_001.json").read_text(encoding="utf-8"), encoding="utf-8")
    fake = Flaky()
    assert run(work, monkeypatch, fake) == []
    assert len(fake.calls) == 2
    paras = json.loads((work / "translations" / "page_001.paras.json").read_text(encoding="utf-8"))
    assert "פסקה 11" in paras["p1"]


def test_paragraph_that_cannot_be_had_is_left_out_and_listed(tmp_path, monkeypatch, no_wait):
    work = make_work(tmp_path, [[para(1, 300), para(2, 300)], [para(3, 300)]])
    fake = Flaky(refuse={"p2"})
    monkeypatch.setattr(T, "get_provider", lambda name, **k: fake)
    assert T.translate(work, "gemini", src="Hebrew", tgt="English", chunk_chars=5000) == []
    tr = json.loads((work / "translations" / "page_001.json").read_text(encoding="utf-8"))
    assert set(tr) == {"s1"} and "_partial" not in tr
    flags = load_flags(work)
    assert list(flags) == ["page_001"] and flags["page_001"]["p2"] == ["not translated: translation declined"]
    assert (work / "translations" / "page_002.json").exists()           # the book went on


def test_manual_answers_are_never_deleted(tmp_path):
    work = make_work(tmp_path, [[para(1, 300)]])
    T.translate(work, "manual", src="Hebrew", tgt="English")
    (work / "answers" / "page_001.json").write_text(
        json.dumps({"translations": {"p1": "word " * 60}}), encoding="utf-8")
    assert T.translate(work, "manual", src="Hebrew", tgt="English") == []
    assert (work / "answers" / "page_001.json").exists()
