"""Provider for the text-only back-ends in llm.py (local models, xAI, Gemini,
OpenRouter, any OpenAI-compatible server): complete(system, user) -> str."""
from __future__ import annotations

from .llm import LLM


class ChatProvider:
    def __init__(self, backend: str, model: str | None = None, api_key: str | None = None,
                 base_url: str | None = None, **kw):
        self.llm = LLM(backend, model=model, api_key=api_key, base_url=base_url,
                       **{k: v for k, v in kw.items() if k in ("effort", "timeout")})

    def complete(self, system: str, user: str) -> str:
        return self.llm.complete(system, user)
