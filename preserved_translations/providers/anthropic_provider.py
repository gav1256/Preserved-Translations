"""Claude (Anthropic API). Needs `ant auth login`, or ANTHROPIC_API_KEY.

Text only: the program sends the OCR text it extracted, never page images."""
from __future__ import annotations

import threading

import anthropic

# Tokens of every request of this process, per model (for the eval tool's cost
# line; nothing reads it while translating a book).
USAGE: dict[str, dict[str, int]] = {}
_USAGE_LOCK = threading.Lock()


def _count(model: str, usage) -> None:
    if usage is None:
        return
    with _USAGE_LOCK:
        u = USAGE.setdefault(model, {"requests": 0, "input": 0, "cache_write": 0, "cache_read": 0, "output": 0})
        u["requests"] += 1
        u["input"] += getattr(usage, "input_tokens", 0) or 0
        u["cache_write"] += getattr(usage, "cache_creation_input_tokens", 0) or 0
        u["cache_read"] += getattr(usage, "cache_read_input_tokens", 0) or 0
        u["output"] += getattr(usage, "output_tokens", 0) or 0


class AnthropicProvider:
    def __init__(self, model: str = "claude-opus-5-5", effort: str = "high", api_key: str | None = None, **_):
        # the key is handed to the client; without one the SDK looks in the
        # environment (ANTHROPIC_API_KEY) and at `ant auth login`
        self.client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
        self.model, self.effort = model, effort
        self.usage_as = model     # the line of USAGE this instance counts under (the eval tool: "model (judge)")

    def complete(self, system: str, user: str) -> str:
        with self.client.beta.messages.stream(
            model=self.model,
            max_tokens=64000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if a request is declined, the API retries on a fallback model
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort},
            # the instructions are the same for every page: cache them
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
        ) as stream:
            msg = stream.get_final_message()
        _count(self.usage_as, getattr(msg, "usage", None))
        if msg.stop_reason == "refusal":
            raise RuntimeError(f"translation declined: {msg.stop_details}")
        if msg.stop_reason == "max_tokens":
            raise RuntimeError("reply was cut off at max_tokens: translate fewer paragraphs per request")
        return "".join(b.text for b in msg.content if b.type == "text")
