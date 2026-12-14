"""Translation types: what kind of text a book is and how its translation
should read. Each type brings its own instructions (system prompt), fixed
glossary and default request size; a book picks one (book.json "style", in the
app next to "Translate into") plus any optional per-book glossaries (packs.py).

  general    any language pair: the app's own scholarly-translation prompt
  shiurim    shiurim / Chassidic seforim in Hebrew (with Yiddish) -> fluent,
             publishable Torah English (fidelity rules and house style from
             the user's ShuirimTranslator)

Every type gets TEXT only: our OCR text of whole paragraphs, never images.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .. import prompt as general
from . import shiurim


@dataclass(frozen=True)
class Style:
    id: str
    label: str
    description: str
    system: Callable[[str, str], str]
    editor_system: Callable[[str, str], str]
    audit_system: Callable[[str, str], str]
    source: str | None = None        # None: any language
    target: str | None = None        # None: the book's chosen target
    glossary: list = field(default_factory=list)          # fixed terms for every book of this type
    first_glosses: dict = field(default_factory=dict)     # term -> gloss, given once per book
    chunk_chars: int = 6000          # source characters per request (paragraphs are never cut below this)
    # a new book's conventions (book.json "conventions": Divine name, names, Torah terms, pronunciation,
    # added references; prompt.CONVENTIONS). None: the type's own house style fixes them.
    conventions: dict | None = None


STYLES: dict[str, Style] = {s.id: s for s in [
    Style("general", "General (any language)",
          "Natural, scholarly translation in the book's own register.",
          general.system, general.editor_system, general.audit_system,
          conventions=general.DEFAULT_CONVENTIONS),
    Style("shiurim", "Shiurim → fluent Torah English",
          "Shiurim, sichos and Chassidic seforim in Hebrew with Yiddish, into publishable frum English "
          "(Ashkenazi transliteration, Hashem, Torah terms kept), faithful to every nuance.",
          shiurim.system, shiurim.editor_system, shiurim.audit_system,
          source="Hebrew", target="English", glossary=shiurim.GLOSSARY,
          first_glosses=shiurim.FIRST_GLOSSES, chunk_chars=3500),
]}


def get(style_id: str | None) -> Style:
    return STYLES.get(style_id or "general", STYLES["general"])
