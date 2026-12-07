"""Claude (Anthropic API). Needs ANTHROPIC_API_KEY, or `ant auth login`."""
from __future__ import annotations

import json
from pathlib import Path

import anthropic

from ..prompt import SYSTEM, user_payload
from . import parse_json_object
from .images import page_jpeg_b64, scale_for


class AnthropicProvider:
    def __init__(self, model: str = "claude-opus-5-5", src: str = "English", tgt: str = "Hebrew",
                 effort: str = "high"):
        self.client = anthropic.Anthropic()
        self.model, self.src, self.tgt, self.effort = model, src, tgt, effort

    def translate(self, image: Path, layout: dict) -> dict:
        k = scale_for(image)
        segs = user_payload(layout)
        for s in segs:  # boxes in the coordinates of the image we send
            s["bbox"] = [int(v * k) for v in s["bbox"]]
        with self.client.beta.messages.stream(
            model=self.model,
            max_tokens=64000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if a request is declined, the API retries on a fallback model
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort},
            system=SYSTEM.format(src=self.src, tgt=self.tgt),
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": page_jpeg_b64(image)}},
                {"type": "text", "text": "Segments:\n" + json.dumps(segs, ensure_ascii=False)},
            ]}],
        ) as stream:
            msg = stream.get_final_message()
        if msg.stop_reason == "refusal":
            raise RuntimeError(f"translation declined for {image.name}: {msg.stop_details}")
        text = "".join(b.text for b in msg.content if b.type == "text")
        return parse_json_object(text)
