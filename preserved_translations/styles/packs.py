"""Optional per-book glossaries ("packs"): fixed renderings and house rules for
one circle of books, chosen per book in the app (book.json "glossaries").

Built in: "amshinov", the Amshinov names and spellings that used to be part of
the shiurim house style. Your own packs: JSON files in the app's settings
folder, glossaries/<id>.json:

    {"label": "...", "description": "...",
     "rules": ["one house rule per line", ...],
     "terms": [{"source": "Hebrew", "target": "English", "note": ""}, ...]}
"""
from __future__ import annotations

import json
from pathlib import Path

_Q = ('"', "״", "”")


def _variants(term: str, target: str) -> list[dict]:
    out, seen = [], set()
    for q in _Q:
        for a in ("'", "׳"):
            s = term.replace('"', q).replace("'", a)
            if s not in seen:
                seen.add(s)
                out.append({"source": s, "target": target})
    return out


AMSHINOV = {
    "label": "Amshinov (names and spellings)",
    "description": "Amshinov and Vorka names, places and institutions, for seforim and shiurim of the "
                   "Amshinov Chassidus (e.g. Pninei Simcha).",
    "rules": [
        "Town names in their Chassidic form: Amshinov (never Amshinow), Aleksander (never Alexander), "
        "Vorka (never Warka); the diminutive Shemayale (never Shmaleh).",
        'ברית לשמעון שלום = "the bris for Shimon Shalom" (never "Bris L\'Shimon Shalom").',
        'האלטן אמשינובער = "the Alter Amshinover".',
        'הרי"מ מורגנשטרן = "Harav Yitzchak Meir Morgenstern" (never Yisrael Meir).',
    ],
    "terms": [
        *[t for spelling in ("שמעלה", "שמעל'ה", "שמע'לה")
          for pre in ("רבי ", "ר' ") for t in _variants(pre + spelling, "Reb Shemayale")],
        {"source": "מאלכסנדר", "target": "of Aleksander",
         "note": "where מ means 'from', write 'from Aleksander'"},
        {"source": "האלטער ווארקער רבי", "target": "The Alter Vorker Rebbe"},
        {"source": "האלטן אמשינובער", "target": "the Alter Amshinover"},
        {"source": "ברית לשמעון שלום", "target": "the bris for Shimon Shalom"},
        *_variants('הרי"מ מורגנשטרן', "Harav Yitzchak Meir Morgenstern"),
        {"source": "מכון אמשינוב", "target": "The Amshinov Institute"},
        {"source": "נדרים פלוס", "target": "Nedarim Plus"},
        *_variants('ביהח"ס', "the Beis HaChassidim"),
        {"source": "מיליקובסקי", "target": "Milikowsky"},
        *_variants("חי' לאה", "Chaya Leah"),
        {"source": "חיה לאה", "target": "Chaya Leah"},
    ],
}

BUILT_IN = {"amshinov": AMSHINOV}


def user_dir() -> Path | None:
    try:
        from ..desktop.settings import config_dir
        return config_dir() / "glossaries"
    except Exception:  # noqa: BLE001 - no settings folder (tests, servers)
        return None


def all_packs() -> dict[str, dict]:
    packs = dict(BUILT_IN)
    d = user_dir()
    if d and d.is_dir():
        for p in sorted(d.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            data.setdefault("label", p.stem)
            packs[p.stem] = data
    return packs


def load(ids) -> tuple[list[dict], list[str]]:
    """(fixed terms, house rules) of the chosen packs; unknown ids are skipped."""
    packs = all_packs()
    terms, rules = [], []
    for i in ids or []:
        pk = packs.get(i)
        if not pk:
            print(f"glossary {i!r} not found; translating without it")
            continue
        terms += [t for t in pk.get("terms", []) if t.get("source") and t.get("target")]
        rules += list(pk.get("rules", []))
    return terms, rules
