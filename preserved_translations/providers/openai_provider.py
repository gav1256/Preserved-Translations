"""OpenAI alternative. Needs OPENAI_API_KEY and `pip install openai`. Text only."""
from __future__ import annotations

from openai import OpenAI


class OpenAIProvider:
    def __init__(self, model: str = "gpt-5", **_):
        self.client = OpenAI()
        self.model = model

    def complete(self, system: str, user: str) -> str:
        r = self.client.chat.completions.create(
            model=self.model,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}])
        return r.choices[0].message.content
