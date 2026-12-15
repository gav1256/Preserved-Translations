"""Model lists for the model picker: an "Auto" choice plus every chat model a
service offers. The list is read from the service itself with the person's
key (its models endpoint) and kept for a day, so new models appear without an
app update; until then, or without a key, a built-in list is shown.

"Auto" means the service's current top model: an alias that the service keeps
up to date where it has one (Gemini: gemini-pro-latest, OpenRouter:
openrouter/auto), otherwise the newest flagship in the fetched list (Claude:
the newest Opus, Grok: the newest Grok), else the built-in default.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

AUTO = "auto"
MAX_AGE = 24 * 3600

# built-in lists (December 2026), newest first; used until a live list is read
FALLBACK: dict[str, list[str]] = {
    "anthropic": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"],
    "openai": ["gpt-6.3-astra", "gpt-6.2-astra-pro", "gpt-6.2-astra", "gpt-6.2-sol-pro", "gpt-6.2-sol",
               "gpt-6.1-terra", "gpt-5.5", "gpt-chat-latest"],
    "xai": ["grok-4.7", "grok-4.6", "grok-4.5"],
    "gemini": ["gemini-pro-latest", "gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon",
               "gemini-3.8-flash", "gemini-flash-latest"],
    "openrouter": ["openrouter/auto", "anthropic/claude-opus-5.5", "anthropic/claude-sonnet-5.5",
                   "anthropic/claude-haiku-5.5", "openai/gpt-6.3-astra", "google/gemini-4-neon", "x-ai/grok-4.7"],
}

# What the translation eval measured for a model (tools/eval_translation.py; round 11, December 2026:
# 54 held-out passages of Chumash with Rashi, Mishnah, Gemara, Midrash, halacha, mussar and responsa,
# 14,600 Hebrew words, every error list made by a second model). "usd_per_1000_words": what translating
# cost at list prices, per 1000 words of the Hebrew; "errors": judged errors against the default model's
# (1.0). One line a person can read stands under "note": for the model picker, beside the model's name.
# Sonnet's line is round 12's: its translations and Opus's under two judges that made neither
# (claude-fable-5-2 on 28 passages: 17 errors, 9 of them major, against 7 and 3; Haiku on 54: 21 and 5
# against 18 and 3). One run of each translator, and one run moves by itself, so "more", not a ratio.
# Nothing here chooses a model.
MEASURED: dict[str, dict] = {
    "claude-opus-5-5": {
        "usd_per_1000_words": 0.24, "errors": 1.0,
        "note": "The most careful reader in our test. About $0.25 for 1000 Hebrew words."},
    "claude-sonnet-5-5": {
        "usd_per_1000_words": 0.12, "errors": (1.2, 2.4),
        "note": "Half the cost of Opus (about $0.12 for 1000 Hebrew words). In our test, checkers that made "
                "neither translation found more errors in its work than in Opus's (up to twice as many), "
                "and more of them changed the meaning."},
    "claude-haiku-5-5": {
        "usd_per_1000_words": 0.014, "errors": 3.0,
        "note": "A twentieth of the cost of Opus (about $0.015 for 1000 Hebrew words), with three times the "
                "errors in our test, one in four of them a changed meaning. For a first look at a book, "
                "not for a translation to print."},
}


def note(model: str | None) -> str:
    """What our own test found for this model, in one or two sentences; ""
    for a model that was not tested. An id with a service's prefix or a
    date at its end (anthropic/claude-haiku-5.5, claude-haiku-5-5-20261001)
    is the same model."""
    mid = (model or "").split("/")[-1].lower().replace(".", "-")
    mid = re.sub(r"-\d{6,}$", "", mid)
    return (MEASURED.get(mid) or {}).get("note", "")


# a service's own "always the latest" alias, when it has one
ALIAS = {"gemini": "gemini-pro-latest", "openrouter": "openrouter/auto"}

# ids that are not text chat models (pictures, speech, embeddings, ...)
_NOT_CHAT = re.compile(r"embed|tts|audio|image|transcri|realtime|live|robotics|moderation|whisper|dall-e|"
                       r"search|computer-use|banana|omni|veo|imagen|decision|codex|:batch|aqa|learnlm", re.I)
_PREFIX = {"anthropic": ("claude",), "openai": ("gpt", "o1", "o3", "o4", "o5", "chatgpt"), "xai": ("grok",),
           "gemini": ("gemini",)}


def _version(mid: str) -> tuple:
    """Sort key: the version numbers in the id (claude-opus-5-5 -> (5, 5))."""
    nums = re.findall(r"\d+", mid.split("/")[-1])
    return tuple(int(n) for n in nums if len(n) < 6)  # skip dates


def chat_models(backend: str, ids, created: dict | None = None) -> list[str]:
    """The text chat models among a service's model ids, newest first (by
    release date where the service gives one, else by version number)."""
    created = created or {}
    out = []
    for m in ids:
        m = m.removeprefix("models/")
        if _NOT_CHAT.search(m):
            continue
        pre = _PREFIX.get(backend)
        if pre and not m.lower().startswith(pre):
            continue
        out.append(m)
    if backend == "openrouter":
        return sorted(set(out))
    return sorted(set(out), key=lambda m: (created.get(m, 0), _version(m), m), reverse=True)


def pick_auto(backend: str, models: list[str], default: str) -> str:
    """The model "Auto" stands for."""
    if backend in ALIAS:
        return ALIAS[backend]
    flagship = {"anthropic": r"^claude-opus-[\d-]+$", "xai": r"^grok-\d[\d.]*$",
                "openai": r"^gpt-\d[\d.]*(-[a-z]+)?$"}.get(backend)
    if flagship:
        top = [m for m in models if re.match(flagship, m)]
        if top:
            return top[0]  # the list is newest first
    return default


# ---------------------------------------------------------------- cache

def cache_path() -> Path | None:
    try:
        from ..desktop.settings import config_dir
        return config_dir() / "models.json"
    except Exception:  # noqa: BLE001 - no settings folder
        return None


def _read() -> dict:
    p = cache_path()
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p else {}
    except (OSError, ValueError):
        return {}


def cached(backend: str) -> tuple[list[str], float]:
    e = _read().get(backend) or {}
    return list(e.get("models") or []), float(e.get("time") or 0)


def store(backend: str, models: list[str]) -> None:
    p = cache_path()
    if not p:
        return
    data = _read()
    data[backend] = {"models": models, "time": time.time()}
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(p)


def models_for(backend: str) -> list[str]:
    """Live list when one was read, else the built-in one."""
    live, _ = cached(backend)
    return live or list(FALLBACK.get(backend, []))


def resolve(backend: str, model: str | None, default: str) -> str:
    """A model id to send: "Auto" (or nothing) becomes the current top model."""
    if model and model != AUTO:
        return model
    return pick_auto(backend, models_for(backend), default)


def refresh(backend: str, api_key: str | None = None, base_url: str | None = None,
            force: bool = False) -> list[str] | None:
    """Reads the service's model list (with the key) when the kept one is over
    a day old; returns it, or None when it could not be read."""
    live, t = cached(backend)
    if live and not force and time.time() - t < MAX_AGE:
        return live
    from .llm import LLM
    try:
        listing = list(LLM(backend, model="x", api_key=api_key, base_url=base_url, timeout=20).client.models.list())
    except Exception:  # noqa: BLE001 - offline, no key, server down: keep what we have
        return None
    created = {}
    for m in listing:
        t = getattr(m, "created", None) or getattr(m, "created_at", None)
        if hasattr(t, "timestamp"):
            t = t.timestamp()
        created[m.id.removeprefix("models/")] = float(t or 0)
    got = chat_models(backend, [m.id for m in listing], created)
    if got:
        store(backend, got)
    return got or None
