"""No API: each request is written to work/requests/<page>.txt (the same
system prompt and text an API model would get), and the answer is read from
work/answers/<page>.json once a person, or Claude in a chat, has written it."""
from __future__ import annotations

from pathlib import Path


class ManualProvider:
    """complete() returns the answer file's text, or None when there is none yet."""

    def __init__(self, work: Path | None = None, **_):
        self.work = work

    def complete(self, system: str, user: str, name: str = "request") -> str | None:
        req = self.work / "requests"
        ans = self.work / "answers"
        req.mkdir(parents=True, exist_ok=True)
        ans.mkdir(parents=True, exist_ok=True)
        (req / f"{name}.txt").write_text("SYSTEM:\n" + system + "\n\nUSER:\n" + user, encoding="utf-8")
        a = ans / f"{name}.json"
        return a.read_text(encoding="utf-8") if a.exists() else None
