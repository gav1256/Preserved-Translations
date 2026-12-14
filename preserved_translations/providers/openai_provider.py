"""OpenAI alternative. Needs OPENAI_API_KEY and `pip install openai`. Text only."""
from __future__ import annotations

from openai import OpenAI


class OpenAIProvider:
    def __init__(self, model: str = "gpt-5", api_key: str | None = None, **_):
        # the key is handed to the client; without one the SDK reads OPENAI_API_KEY
        self.client = OpenAI(api_key=api_key) if api_key else OpenAI()
        self.model = model

    def complete(self, system: str, user: str) -> str:
        r = self.client.chat.completions.create(
            model=self.model,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}])
        if r.choices[0].finish_reason == "length":
            raise RuntimeError("the reply was cut off (too long)")
        if r.choices[0].finish_reason == "content_filter":
            raise RuntimeError("the service's content filter blocked this reply")
        text = r.choices[0].message.content or ""
        if not text.strip():
            raise RuntimeError("the model sent an empty reply")
        return text
