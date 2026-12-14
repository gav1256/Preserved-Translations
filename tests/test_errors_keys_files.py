"""Plain-language errors, keys handed to the clients (not the environment),
and work files written whole."""
import json
import os

import pytest

from preserved_translations import files
from preserved_translations import translate as T
from preserved_translations.errors import details, explain, scrub
from tests.test_translate_chunks import Fake, make_work, para


def err(name, status=None, text=""):
    cls = type(name, (Exception,), {})
    e = cls(text or name)
    if status:
        e.status_code = status
    return e


def test_explain_common_cases():
    cases = [
        (err("AuthenticationError", 401, "Error code: 401 - {'error': {'message': 'invalid x-api-key'}}"), "key"),
        (ValueError("Gemini (Google AI API key): no API key (set it in the app, or GEMINI_API_KEY)"), "key"),
        (err("RateLimitError", 429, "You exceeded your current quota: insufficient_quota"), "credit"),
        (err("RateLimitError", 429, "slow down"), "rate limit"),
        (err("NotFoundError", 404, "model: nope"), "Auto"),
        (err("APIConnectionError", None, "Connection error."), "internet"),
        (err("APIConnectionError", None, "http://localhost:11434 refused"), "Ollama"),
        (err("InternalServerError", 529, "Overloaded"), "overloaded"),
        (RuntimeError("the reply was cut off (too long)"), "smaller"),
        (RuntimeError("translation declined: policy"), "declined"),
        (json.JSONDecodeError("Expecting value", "x", 0), "could not be read"),
        (FileNotFoundError(2, "No such file", "tesseract is not installed or not found"), "Tesseract"),
        (OSError(28, "No space left on device"), "disk is full"),
        (PermissionError(13, "Permission denied", "book.pdf"), "another program has it open (book.pdf)"),
    ]
    for exc, word in cases:
        msg = explain(exc)
        assert word in msg, (type(exc).__name__, msg)
        assert type(exc).__name__ not in msg and "Error code" not in msg and "{" not in msg, msg


def test_unknown_error_keeps_its_text_and_never_a_key():
    msg = explain(RuntimeError("odd thing with key sk-ant-abc123456789xyz"))
    assert "odd thing" in msg and "sk-ant" not in msg and "[key hidden]" in msg
    assert "AIza" not in scrub("url?key=AIzaSyA1234567890abcdefg") and "sk-" not in details(ValueError("sk-proj-12345678"))


def test_provider_kwargs_leaves_the_environment_alone(tmp_path, monkeypatch):
    from preserved_translations.desktop import settings as S
    monkeypatch.setattr(S.Settings, "api_key", staticmethod(lambda backend: "test-key-" + backend))
    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    st = S.Settings.__new__(S.Settings)
    st.data = {}
    env = dict(os.environ)
    assert st.provider_kwargs("anthropic")["api_key"] == "test-key-anthropic"
    assert st.provider_kwargs("openai")["api_key"] == "test-key-openai"
    assert dict(os.environ) == env


def test_providers_take_the_key_as_an_argument(monkeypatch):
    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    from preserved_translations.providers import get_provider
    a = get_provider("anthropic", model="m", api_key="test-key-a")
    assert a.client.api_key == "test-key-a"
    pytest.importorskip("openai")
    o = get_provider("openai", model="m", api_key="test-key-o")
    assert o.client.api_key == "test-key-o"
    assert "ANTHROPIC_API_KEY" not in os.environ and "OPENAI_API_KEY" not in os.environ


def test_write_json_replaces_whole_and_leaves_no_temp_file(tmp_path, monkeypatch):
    p = tmp_path / "x.json"
    files.write_json(p, {"a": "א"})
    assert json.loads(p.read_text(encoding="utf-8")) == {"a": "א"} and "א" in p.read_text(encoding="utf-8")

    def boom(*a, **k):
        raise OSError("killed in mid-write")
    monkeypatch.setattr(files.os, "replace", boom)
    with pytest.raises(OSError):
        files.write_json(p, {"a": "new"})
    assert json.loads(p.read_text(encoding="utf-8")) == {"a": "א"}      # the old file is whole
    assert [f.name for f in tmp_path.iterdir()] == ["x.json"]
    assert files.read_json(tmp_path / "none.json", 5) == 5


def test_book_goes_on_after_files_cut_short(tmp_path, monkeypatch):
    work = make_work(tmp_path, [[para(1, 300)], [para(2, 300)]])
    fake = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **k: fake)
    assert T.translate(work, "openai", src="Hebrew", tgt="English") == []
    for name in ("translations/page_002.json", "translations/page_001.paras.json", "glossary.json",
                 "audit/flags.json"):
        (work / name).parent.mkdir(exist_ok=True)
        (work / name).write_text('{"s1": "cut sho', encoding="utf-8")
    assert not T.is_done(work, "page_002") and T.is_done(work, "page_001")
    fake.calls.clear()
    assert T.translate(work, "openai", src="Hebrew", tgt="English") == []
    assert len(fake.calls) == 1 and T.is_done(work, "page_002")


def test_openai_is_a_listed_requirement():
    from pathlib import Path
    req = (Path(__file__).parent.parent / "requirements.txt").read_text(encoding="utf-8")
    assert any(ln.startswith("openai") for ln in req.splitlines())
