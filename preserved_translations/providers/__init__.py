"""Translation back-ends. Each takes (page image, layout) and returns
{segment_id: translation | {"he":..., "merge":[...]}}."""
from __future__ import annotations

import json
import re


def parse_json_object(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("model reply had no JSON object")
    return json.loads(m.group(0))


def get_provider(name: str, **kw):
    if name == "anthropic":
        from .anthropic_provider import AnthropicProvider
        return AnthropicProvider(**kw)
    if name == "openai":
        from .openai_provider import OpenAIProvider
        return OpenAIProvider(**kw)
    if name == "manual":
        from .manual import ManualProvider
        return ManualProvider(**kw)
    raise ValueError(f"unknown provider {name!r} (anthropic, openai, manual)")
