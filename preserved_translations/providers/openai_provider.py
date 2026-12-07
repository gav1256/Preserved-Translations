"""OpenAI alternative. Needs OPENAI_API_KEY and `pip install openai`."""
from __future__ import annotations

import json
from pathlib import Path

from openai import OpenAI

from ..prompt import SYSTEM, user_payload
from . import parse_json_object
from .images import page_jpeg_b64, scale_for


class OpenAIProvider:
    def __init__(self, model: str = "gpt-5", src: str = "English", tgt: str = "Hebrew"):
        self.client = OpenAI()
        self.model, self.src, self.tgt = model, src, tgt

    def translate(self, image: Path, layout: dict) -> dict:
        k = scale_for(image)
        segs = user_payload(layout)
        for s in segs:
            s["bbox"] = [int(v * k) for v in s["bbox"]]
        r = self.client.chat.completions.create(
            model=self.model,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SYSTEM.format(src=self.src, tgt=self.tgt)},
                {"role": "user", "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + page_jpeg_b64(image)}},
                    {"type": "text", "text": "Segments:\n" + json.dumps(segs, ensure_ascii=False)},
                ]},
            ])
        return parse_json_object(r.choices[0].message.content)
