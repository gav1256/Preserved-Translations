"""Text-only chat back-ends behind one call: complete(system, user) -> reply text.

The model never sees the page image. (One opt-in exception, off by
default: read_image() shows a model a small crop of a spot OCR could not
read, when the person turns on "AI reads unclear spots".) Our own OCR and layout step finds the
text; the model only translates that text, and render.py puts the result back
into the page. That keeps every back-end interchangeable, including local
models without vision.

Back-ends:
  anthropic          Claude API (ANTHROPIC_API_KEY)
  openai             OpenAI API (OPENAI_API_KEY)
  xai                xAI Grok API (XAI_API_KEY), OpenAI-compatible
  gemini             Google Gemini API (GEMINI_API_KEY), OpenAI-compatible endpoint
  openrouter         OpenRouter (OPENROUTER_API_KEY), many models behind one key
  ollama             local Ollama server (http://localhost:11434), no key
  lmstudio           local LM Studio server (http://localhost:1234), no key
  openai-compatible  any other OpenAI-compatible server: give base_url (and api_key if needed)
"""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Backend:
    name: str
    label: str
    base_url: str | None  # None = the vendor SDK's own endpoint
    key_env: str | None   # environment variable holding the key; None = no key needed
    default_model: str
    local: bool = False


BACKENDS: dict[str, Backend] = {b.name: b for b in [
    Backend("anthropic", "Claude (Anthropic API key)", None, "ANTHROPIC_API_KEY", "claude-opus-5-5"),
    Backend("openai", "ChatGPT models (OpenAI API key)", None, "OPENAI_API_KEY", "gpt-6.3-astra"),
    Backend("xai", "Grok (xAI API key)", "https://api.x.ai/v1", "XAI_API_KEY", "grok-4.7"),
    Backend("gemini", "Gemini (Google AI API key)", "https://generativelanguage.googleapis.com/v1beta/openai/",
            "GEMINI_API_KEY", "gemini-pro-latest"),
    Backend("openrouter", "OpenRouter (one key, many models)", "https://openrouter.ai/api/v1",
            "OPENROUTER_API_KEY", "openrouter/auto"),
    Backend("ollama", "Local model: Ollama", "http://localhost:11434/v1", None, "qwen3:14b", local=True),
    Backend("lmstudio", "Local model: LM Studio", "http://localhost:1234/v1", None, "", local=True),
    Backend("openai-compatible", "Other OpenAI-compatible server", "", None, "", local=True),
]}


class LLM:
    """complete(system, user) -> str, whichever back-end is configured."""

    def __init__(self, backend: str = "anthropic", model: str | None = None, api_key: str | None = None,
                 base_url: str | None = None, effort: str = "high", timeout: float = 600):
        if backend not in BACKENDS:
            raise ValueError(f"unknown back-end {backend!r}; choose from {', '.join(BACKENDS)}")
        self.b = BACKENDS[backend]
        if not self.b.local and model in (None, "", "auto"):
            from .models import resolve
            model = resolve(backend, "auto", self.b.default_model)
        self.model = model or self.b.default_model
        self.effort = effort
        key = api_key or (os.environ.get(self.b.key_env) if self.b.key_env else None)
        url = base_url or self.b.base_url
        if backend == "openai-compatible" and not url:
            raise ValueError("openai-compatible needs a base URL, e.g. http://localhost:8080/v1")
        if not self.model:
            raise ValueError(f"{self.b.label}: choose a model (the name your server lists)")
        if backend == "anthropic":
            import anthropic
            self.client = anthropic.Anthropic(api_key=key, timeout=timeout) if key else \
                anthropic.Anthropic(timeout=timeout)
        else:
            from openai import OpenAI
            if self.b.key_env and not key and backend != "openai":
                raise ValueError(f"{self.b.label}: no API key (set it in the app, or {self.b.key_env})")
            # local servers ignore the key, but the SDK needs a non-empty one
            self.client = OpenAI(api_key=key or "not-needed", base_url=url or None, timeout=timeout)

    def complete(self, system: str, user: str, json_reply: bool = True) -> str:
        if self.b.name == "anthropic":
            with self.client.messages.stream(
                model=self.model,
                max_tokens=32000,
                thinking={"type": "adaptive"},
                output_config={"effort": self.effort},
                system=system,
                messages=[{"role": "user", "content": user}],
            ) as stream:
                msg = stream.get_final_message()
            if msg.stop_reason == "refusal":
                raise RuntimeError("the model declined this page")
            if msg.stop_reason == "max_tokens":
                raise RuntimeError("the reply was cut off (too long)")
            return "".join(b.text for b in msg.content if b.type == "text")
        kw = {}
        if json_reply and not self.b.local:
            kw["response_format"] = {"type": "json_object"}
        r = self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            **kw)
        if r.choices[0].finish_reason == "length":
            raise RuntimeError("the reply was cut off (too long)")
        if r.choices[0].finish_reason == "content_filter":
            raise RuntimeError("the service's content filter blocked this reply")
        text = r.choices[0].message.content or ""
        if not text.strip():
            raise RuntimeError("the model sent an empty reply")
        return text

    def read_image(self, png: bytes, prompt: str) -> str:
        """Only for the opt-in "AI reads unclear spots" mode: the model gets a
        small cropped picture of one spot OCR could not read, never a page.
        Returns its plain-text answer."""
        import base64
        data = base64.b64encode(png).decode()
        if self.b.name == "anthropic":
            msg = self.client.messages.create(
                model=self.model, max_tokens=2000,
                messages=[{"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}},
                    {"type": "text", "text": prompt}]}])
            return "".join(b.text for b in msg.content if b.type == "text").strip()
        r = self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}},
                {"type": "text", "text": prompt}]}])
        return (r.choices[0].message.content or "").strip()

    def list_models(self) -> list[str]:
        """Models the server offers (local servers and OpenAI-compatible APIs)."""
        if self.b.name == "anthropic":
            return [m.id for m in self.client.models.list()]
        return sorted(m.id for m in self.client.models.list())
