"""Translation back-ends. Each has complete(system, user) -> str: text in,
text out (no page images; translate.py builds the request and reads the
JSON answer). A new back-end only needs that method and a name below."""
from __future__ import annotations

import json
import re


def parse_json_object(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("model reply had no JSON object")
    return json.loads(m.group(0))


def get_provider(name: str, **kw):
    from .llm import BACKENDS
    if kw.get("model") in ("auto", "") and name in BACKENDS:  # "Auto": the service's current top model
        from .models import resolve
        kw["model"] = resolve(name, "auto", BACKENDS[name].default_model)
    if name == "anthropic":
        from .anthropic_provider import AnthropicProvider
        return AnthropicProvider(**kw)
    if name == "openai":
        from .openai_provider import OpenAIProvider
        return OpenAIProvider(**kw)
    if name == "manual":
        from .manual import ManualProvider
        return ManualProvider(**kw)
    from .llm import BACKENDS
    if name in BACKENDS:  # text-only back-ends: local models, xAI, Gemini, OpenRouter, ...
        from .chat_provider import ChatProvider
        return ChatProvider(name, **kw)
    raise ValueError(f"unknown provider {name!r} (anthropic, openai, manual, {', '.join(BACKENDS)})")
