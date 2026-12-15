"""Model picker lists: filtering, "Auto", the day-long cache (no network)."""

from preserved_translations.providers import models as M


def test_chat_models_filters_and_sorts_newest_first():
    ids = ["models/gemini-4-neon", "gemini-embedding-2", "gemini-3.8-flash", "gemini-2.5-flash-image",
           "gemini-3.8-flash-tts", "gemini-4-live"]
    assert M.chat_models("gemini", ids) == ["gemini-4-neon", "gemini-3.8-flash"]
    created = {"grok-4.20": 1, "grok-4.7": 3, "grok-4.6": 2}
    assert M.chat_models("xai", list(created), created) == ["grok-4.7", "grok-4.6", "grok-4.20"]


def test_auto_picks_alias_or_newest_flagship():
    assert M.pick_auto("gemini", [], "x") == "gemini-pro-latest"
    assert M.pick_auto("openrouter", [], "x") == "openrouter/auto"
    assert M.pick_auto("anthropic", ["claude-sonnet-6-0", "claude-opus-6-0", "claude-opus-5-5"], "x") \
        == "claude-opus-6-0"
    assert M.pick_auto("openai", ["gpt-oss-120b", "gpt-6.3-astra"], "x") == "gpt-6.3-astra"
    assert M.pick_auto("anthropic", [], "claude-opus-5-5") == "claude-opus-5-5"


def test_resolve_and_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "cache_path", lambda: tmp_path / "models.json")
    assert M.models_for("anthropic")[:3] == ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]
    assert M.resolve("anthropic", "auto", "d") == "claude-opus-5-5"
    assert M.resolve("anthropic", "claude-haiku-5-5", "d") == "claude-haiku-5-5"
    M.store("anthropic", ["claude-opus-6-0", "claude-sonnet-6-0"])
    assert M.resolve("anthropic", "auto", "d") == "claude-opus-6-0"
    # a fresh list is not read again; an unreachable service keeps the old one
    assert M.refresh("anthropic") == ["claude-opus-6-0", "claude-sonnet-6-0"]
    monkeypatch.setattr(M, "MAX_AGE", -1)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    assert M.refresh("xai", api_key=None) is None  # no key: nothing read, nothing lost
    assert M.models_for("anthropic")[0] == "claude-opus-6-0"


def test_what_was_measured_for_a_model_is_one_line_for_the_picker():
    assert "Half the cost of Opus" in M.note("claude-sonnet-5-5") and "made neither translation" in M.note("claude-sonnet-5-5")
    assert M.note("anthropic/claude-haiku-5.5") == M.note("claude-haiku-5-5") and "three times" in M.note("claude-haiku-5-5")
    assert M.note("claude-haiku-5-5-20261001") == M.note("claude-haiku-5-5")
    assert M.note("gpt-6.3-astra") == "" and M.note(None) == "" and M.note("auto") == ""
    for m, row in M.MEASURED.items():
        assert m in M.FALLBACK["anthropic"] and row["note"] and row["usd_per_1000_words"] > 0
    # the cheaper the model, the less it costs here too
    cost = [M.MEASURED[m]["usd_per_1000_words"] for m in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")]
    assert cost == sorted(cost, reverse=True)
