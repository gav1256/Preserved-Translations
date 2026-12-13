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
