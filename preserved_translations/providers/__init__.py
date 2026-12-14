"""Translation back-ends. Each has complete(system, user) -> str: text in,
text out (no page images; translate.py builds the request and reads the
JSON answer). A new back-end only needs that method and a name below."""
from __future__ import annotations

import json
import re


_DECODER = json.JSONDecoder(strict=False)  # a real line break inside a string is accepted
_PAIR = re.compile(r'\s*,?\s*"((?:[^"\\]|\\.)*)"\s*:\s*("(?:[^"\\]|\\.)*")', re.S)


def _salvage(text: str) -> dict:
    """The finished "id": "text" pairs of a reply that was cut off: only pairs
    whose closing quote arrived, read in order from the start of
    "translations" (or of the object) and stopped at the first thing that is
    not such a pair."""
    m = re.search(r'"translations"\s*:\s*\{', text) or re.search(r"\{", text)
    out, pos = {}, m.end() if m else len(text)
    while True:
        pm = _PAIR.match(text, pos)
        if not pm:
            break
        try:
            out[_DECODER.decode('"' + pm.group(1) + '"')] = _DECODER.decode(pm.group(2))
        except ValueError:
            break
        pos = pm.end()
    return out


def parse_json_object(text: str, salvage: bool = True) -> dict:
    """The JSON object in a model's reply. Text before and after it is
    ignored (also text with braces in it), and so are raw line breaks inside
    strings. Of a reply that was cut off, the paragraphs that were finished
    are returned as {"translations": {...}, "_cut_off": True} (salvage=False:
    an error instead), so that only the others are asked for again."""
    text = text or ""
    err = None
    for m in re.finditer(r"\{", text):
        try:
            obj, _ = _DECODER.raw_decode(text, m.start())
        except ValueError as e:
            err = err or e
            if re.match(r'\{\s*"', text[m.start():]):
                break  # the object itself is broken or cut off; what is inside it is not the reply
            continue
        if isinstance(obj, dict):
            return obj
    if err is None:
        raise ValueError("model reply had no JSON object")
    got = _salvage(text) if salvage else {}
    if not got:
        raise ValueError(f"model reply was not complete JSON ({err})")
    return {"translations": got, "_cut_off": True}


def reply_parts(ans) -> tuple[dict[str, str], list]:
    """(translations by id, new terms) of a parsed reply, types checked: a
    translation is a string (a bare number is taken as its text, anything
    else is left out and so asked for again), terms are a list."""
    if not isinstance(ans, dict):
        return {}, []
    got = ans.get("translations", ans)
    out = {}
    if isinstance(got, dict):
        for k, v in got.items():
            if isinstance(v, str):
                out[str(k)] = v
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                out[str(k)] = str(v)
    out.pop("_cut_off", None)
    terms = ans.get("terms")
    return out, terms if isinstance(terms, list) else []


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
