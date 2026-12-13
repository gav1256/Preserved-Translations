"""Fonts for rebuilt pages. All are free (SIL Open Font License) and ship
in preserved_translations/fonts, so a PDF embeds them and a DOCX carries
them inside the file: the pages look the same on any computer.

A font set names one family per kind of text. "seforim" matches the square
Hebrew type of most seforim (Frank Ruehl), with EB Garamond for English."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

FONT_DIR = Path(__file__).resolve().parent.parent / "fonts"

# family -> {weight: file}
FAMILIES = {
    "Frank Ruhl Libre": {400: "FrankRuhlLibre-Regular.ttf", 500: "FrankRuhlLibre-Medium.ttf",
                         700: "FrankRuhlLibre-Bold.ttf", 900: "FrankRuhlLibre-Black.ttf"},
    "David Libre": {400: "DavidLibre-Regular.ttf", 500: "DavidLibre-Medium.ttf", 700: "DavidLibre-Bold.ttf"},
    "Noto Rashi Hebrew": {400: "NotoRashiHebrew-Regular.ttf", 700: "NotoRashiHebrew-Bold.ttf"},
    "Noto Serif Hebrew": {400: "NotoSerifHebrew-Regular.ttf", 700: "NotoSerifHebrew-Bold.ttf"},
    "Heebo": {400: "Heebo-Regular.ttf", 700: "Heebo-Bold.ttf"},
    "EB Garamond": {400: "EBGaramond-Regular.ttf", 700: "EBGaramond-Bold.ttf"},
    "Suez One": {400: "SuezOne-Regular.ttf"},
}
ITALIC = {"EB Garamond": "EBGaramond-Italic.ttf"}

# what each kind of text is set in: hebrew (square type), rashi (Rashi script),
# pointed (text with cantillation marks), latin (English and other Latin-script
# translations), display (large titles)
FONT_SETS = {
    "seforim": {"hebrew": "Frank Ruhl Libre", "rashi": "Noto Rashi Hebrew", "pointed": "Noto Serif Hebrew",
                "latin": "EB Garamond", "display": "Frank Ruhl Libre", "sans": "Heebo"},
    "david": {"hebrew": "David Libre", "rashi": "Noto Rashi Hebrew", "pointed": "Noto Serif Hebrew",
              "latin": "EB Garamond", "display": "Frank Ruhl Libre", "sans": "Heebo"},
    "modern": {"hebrew": "Heebo", "rashi": "Noto Rashi Hebrew", "pointed": "Noto Serif Hebrew",
               "latin": "EB Garamond", "display": "Suez One", "sans": "Heebo"},
}

# height of a Hebrew letter body (ה) per em: the OCR measures letter bodies in
# pixels, so this turns a measured size into a type size
LETTER_BODY = {"Frank Ruhl Libre": 0.59, "David Libre": 0.55, "Noto Rashi Hebrew": 0.66,
               "Noto Serif Hebrew": 0.60, "Heebo": 0.58, "Suez One": 0.62, "EB Garamond": 0.66}

HEB = re.compile(r"[֐-׿יִ-ﭏ]")
LAT = re.compile(r"[A-Za-zÀ-ɏ]")
TAAMIM = re.compile(r"[֑-֯]")


def is_rtl(text: str) -> bool:
    """Is a paragraph right to left (more Hebrew letters than Latin)?"""
    return len(HEB.findall(text)) >= max(1, len(LAT.findall(text)))


def weight_file(family: str, weight: int, italic: bool = False) -> Path:
    if italic and family in ITALIC:
        return FONT_DIR / ITALIC[family]
    ws = FAMILIES[family]
    best = min(ws, key=lambda w: (abs(w - weight), -w))
    return FONT_DIR / ws[best]


@lru_cache(maxsize=None)
def fitz_font(family: str, weight: int):
    import pymupdf
    return pymupdf.Font(fontfile=str(weight_file(family, weight)))


def face(family: str, weight: int) -> str:
    """CSS name of one face. MuPDF picks only normal or bold within a
    family, so every weight is a family of its own ("Frank Ruhl Libre 500")."""
    ws = FAMILIES.get(family, {400: ""})
    w = min(ws, key=lambda h: (abs(h - weight), -h))
    return f"{family} {w}"


def css_fonts() -> str:
    """@font-face rules for every bundled face (file names relative to FONT_DIR)."""
    out = []
    for fam, ws in FAMILIES.items():
        for w, f in ws.items():
            out.append(f"@font-face{{font-family:'{fam}';src:url({f});font-weight:{w};}}")
            out.append(f"@font-face{{font-family:'{fam} {w}';src:url({f});}}")
    for fam, f in ITALIC.items():
        out.append(f"@font-face{{font-family:'{fam}';src:url({f});font-style:italic;}}")
    return "\n".join(out)


def family_for(text: str, font_set: dict, kind: str = "") -> str:
    """The family for a run of text: Rashi script when the source was in
    Rashi script, a pointed face for text with cantillation, else square
    Hebrew or the Latin face by the text's own letters."""
    if not is_rtl(text):
        return font_set["latin"]
    if kind == "rashi":
        return font_set["rashi"]
    if TAAMIM.search(text):
        return font_set["pointed"]
    return font_set["hebrew"]
