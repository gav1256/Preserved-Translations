"""Provider for the text-only back-ends in llm.py (local models, xAI, Gemini,
OpenRouter, any OpenAI-compatible server).

complete(system, user) is the provider interface the translate step uses.
translate(image, layout) is kept for the older translate step: it sends the
OCR segments as text, never the image."""
from __future__ import annotations

import json
from pathlib import Path

from ..prompt import SYSTEM, user_payload
from . import parse_json_object
from .llm import LLM

TEXT_ONLY = ("\nYou do not see the page image: work from the OCR text of each segment, "
             "fixing obvious OCR errors from context. Use the boxes (x0, y0, x1, y1) to see "
             "which segments are next to each other.")


class ChatProvider:
    def __init__(self, backend: str, model: str | None = None, api_key: str | None = None,
                 base_url: str | None = None, src: str = "English", tgt: str = "Hebrew", **kw):
        self.llm = LLM(backend, model=model, api_key=api_key, base_url=base_url,
                       **{k: v for k, v in kw.items() if k in ("effort", "timeout")})
        self.src, self.tgt = src, tgt

    def complete(self, system: str, user: str) -> str:
        return self.llm.complete(system, user)

    def translate(self, image: Path, layout: dict) -> dict:
        segs = user_payload(layout)
        if not segs:
            return {}
        system = SYSTEM.format(src=self.src, tgt=self.tgt) + TEXT_ONLY
        return parse_json_object(self.complete(system, "Segments:\n" + json.dumps(segs, ensure_ascii=False)))
