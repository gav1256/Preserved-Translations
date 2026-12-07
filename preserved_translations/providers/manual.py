"""No API: translations are written by hand (or by Claude in a chat) into
work/translations/<page>.json, following prompt.SYSTEM. This provider only
reports which pages still need one."""
from pathlib import Path


class ManualProvider:
    def __init__(self, **_):
        pass

    def translate(self, image: Path, layout: dict) -> dict | None:
        return None
