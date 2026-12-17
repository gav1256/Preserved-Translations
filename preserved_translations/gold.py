"""The person's own answers as the book's gold set.

Every unclear word or spot the person typed, marked right or picked is noted
in work/rescan/history.jsonl with what OCR read and what the other readers
read there (the readers' readings are kept in work/rescan/readings.json when
they run, and copied into the note when the person answers). That is truth
for this book, for free. From it, per book:

* readers. How often each reader read the word the person then gave
  ("Second reader right 96% in this book");
* rules. How often each rule that settles a word without asking was right:
  from the words the person checked ("Check settled words" in the window:
  a sample of the settled words, right or typed again), and for the rules
  that are not in use yet, from what they would have done on the words the
  person answered;
* policy(). What is settled without asking follows the record:
  - a rule that settled words wrongly here is turned off for this book
    (OFF_WRONG wrong answers and under OFF_BELOW right);
  - a rule not in use (spots.LOOSE: a sure reader's other word that the
    word list does not know; the same letters by one unsure reader) is
    turned on when it would have been right on at least ON_MIN of the
    person's answers with at most one wrong in ON_PER;
  - for unclear spots, a reader that only reads and gave the person's text
    on at least TRUST_MIN spots, with at most one miss in ON_PER, is taken
    alone where its reading is of the same line.
  Turned off wins over turned on. Too few answers change nothing.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

PERSON = ("typed", "right as read", "picked", "photo", "checked", "split back")
ON_MIN = 20         # a rule is turned on after this many of the person's answers it would have settled,
ON_PER = 20         # with at most one wrong answer in this many
OFF_WRONG = 2       # a rule is turned off after this many wrong answers,
OFF_BELOW = 0.9     # when under this share of its checked words were right
TRUST_MIN = 15      # spots: a reader is taken alone after this many spots it read as the person gave them
SHOW_MIN = 5        # a score is shown from this many answers on
CARRY = 2           # from the other books of a series: this many times the counts above before anything is taken over
_NIQQUD = re.compile(r"[֑-ׇ]")
_QUOTE = str.maketrans({"״": '"', "“": '"', "”": '"', "„": '"', "׳": "'", "’": "'", "‘": "'"})

RULES = {  # each rule of spots.judge_word, as the person reads it
    "same-known": "a word a second reader read the same, that the word list knows",
    "same-sure": "a word the second reader read the same and is sure of",
    "same-two": "a word two readers read the same",
    "marks": "quote marks the second reader is sure of",
    "changed": "another word, where the word list knows it and not OCR's",
    "changed-sure": "another word the second reader is sure of",
    "same-unsure": "a word one reader read the same, though not surely",
    "quotes": "quote marks all through the book",
    "quotes-list": "a quote mark on a word this book writes with one",
    "spots": "an unclear spot the readers agreed on",
    "heads": "a running head, by the words the book's heads share",
    "head-known": "a running head a letter or two from a head the book has all through",
    "head-dash": "a dash between two pieces of a running head, joined with them into one line",
    "guess": "the AI model's guess at a spot or word no reader could read (in [brackets])",
}


def readings_path(work: Path) -> Path:
    return Path(work) / "rescan" / "readings.json"


def load_readings(work: Path) -> dict:
    try:
        d = json.loads(readings_path(work).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_readings(work: Path, data: dict) -> None:
    p = readings_path(work)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def readings_for(work: Path, sid: str, ocr: str | None) -> list:
    """What the readers read for this word or spot (a word: as long as
    OCR's text there is still the one they were asked about)."""
    r = load_readings(work).get(sid)
    return list(r.get("r") or []) if isinstance(r, dict) and (ocr is None or r.get("ocr") == ocr) else []


def by_person(how: str) -> bool:
    """Was this fix the person's own answer for this very word (not a
    reader's, and not the copy of an answer given elsewhere)?"""
    how = str(how or "")
    if ", as on " in how or how.startswith("auto"):
        return False
    return how.replace(" (chat)", "").strip() in PERSON


def _norm(t: str) -> str:
    """For comparing texts: no points, one kind of quote mark, and no square
    brackets (an AI guess the person says is right loses them)."""
    return " ".join(_NIQQUD.sub("", str(t or "")).translate(_QUOTE).replace("[", "").replace("]", "").split())


def _letters(t: str) -> str:
    return "".join(ch for ch in _NIQQUD.sub("", str(t or "")) if ch.isalnum())


def notes(work: Path) -> list[dict]:
    try:
        lines = (Path(work) / "rescan" / "history.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            h = json.loads(ln)
        except ValueError:
            continue
        if isinstance(h, dict) and h.get("key"):
            out.append(h)
    return out


def _iou(a, b) -> float:
    try:
        w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
        if w <= 0 or h <= 0:
            return 0.0
        both = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - w * h
        return w * h / both if both > 0 else 0.0
    except (TypeError, IndexError):
        return 0.0


def _same_place(a: dict, b: dict) -> bool:
    """The same word of the same line (the line may have been read again:
    its box then lies in the same place, not to the pixel)."""
    if a.get("key") != b.get("key") or (a.get("line_bbox") != b.get("line_bbox")
                                        and _iou(a.get("line_bbox"), b.get("line_bbox")) < 0.5):
        return False
    try:
        w = min(a["x1"] - a["x0"], b["x1"] - b["x0"])
        return min(a["x1"], b["x1"]) - max(a["x0"], b["x0"]) > 0.5 * w
    except (KeyError, TypeError):
        return False


def entries(work: Path) -> list[dict]:
    """The gold set: one entry per word or spot the person answered.
    {"kind": "word" | "spot", "key", "ocr": what OCR read, "truth": the
    person's text, "readings": [[reader, text, sure]] (spots: [reader, text]),
    "auto": None, or {"text", "by", "rule"} when a reader had settled it
    before the person looked}. The person's last answer for a place counts."""
    words: list[tuple[dict, dict | None, dict]] = []      # (first note of the place, auto note, person note)
    spots: dict[tuple, list] = {}
    open_words: list[list] = []                            # [first, auto, person] per place
    for h in notes(work):
        how = str(h.get("how") or "")
        if h.get("kind") == "word":
            slot = next((s for s in open_words if _same_place(s[0], h)), None)
            if slot is None:
                slot = [h, None, None]
                open_words.append(slot)
            if how.startswith("auto"):
                slot[1], slot[2] = h, None                 # settled again by a reader: what came before is void
                slot[0] = h
            elif by_person(how):
                slot[2] = h
        elif "kind" not in h and h.get("bbox"):
            k = (h["key"], tuple(h["bbox"]))
            slot = spots.setdefault(k, [h, None, None])
            if how.startswith("auto"):
                slot[0], slot[1], slot[2] = h, h, None
            elif by_person(how):
                slot[2] = h
    out = []
    for kind, slots in (("word", open_words), ("spot", list(spots.values()))):
        for first, auto, person in slots:
            if person is None:
                continue
            src = auto or first
            e = {"kind": kind, "key": first["key"], "ocr": src.get("old", ""), "truth": person.get("new", ""),
                 "wrong": bool(person.get("wrong")),            # the person said a join was wrong (heads.unjoin)
                 "readings": list((auto or person).get("readings") or first.get("readings") or []), "auto": None}
            if auto is not None:
                e["auto"] = {"text": auto.get("new", ""), "by": str(auto.get("how", ""))[6:],
                             "rule": auto.get("rule", "") or ("spots" if kind == "spot" else "")}
            out.append(e)
    return out


def _tally(d: dict, k: str, ok: bool) -> None:
    row = d.setdefault(k, {"n": 0, "right": 0})
    row["n"] += 1
    row["right"] += bool(ok)


def scores(work: Path, lex: dict | None = None, seen: dict | None = None, gold: list[dict] | None = None) -> dict:
    """{"answers": n, "words": n, "spots": n,
        "readers": {reader: {"n", "right"}}   words: the reader's word has the letters of the person's;
        "spot_readers": {reader: {"n", "right"}}   spots: every word of it has;
        "ocr": {"n", "right"}   how often OCR's own doubted word was right;
        "rules": {rule: {"n", "right"}}   words and spots settled without asking that the person then checked;
        "would": {rule: {"n", "right"}}}  rules not in use, on the words the person answered."""
    from . import spots as S
    gold = entries(work) if gold is None else gold
    out = {"answers": len(gold), "words": 0, "spots": 0, "readers": {}, "spot_readers": {}, "ocr": {"n": 0, "right": 0},
           "rules": {}, "would": {}}
    for e in gold:
        truth = e["truth"]
        if e["kind"] == "spot":
            out["spots"] += 1
            want = [_letters(t) for t in truth.split() if _letters(t)]
            done = set()
            for r in e["readings"]:
                if len(r) >= 2 and r[0] not in done:
                    done.add(r[0])                      # a reader's first reading
                    _tally(out["spot_readers"], r[0], [_letters(t) for t in str(r[1]).split() if _letters(t)] == want)
            if e["auto"]:       # a spot settled without asking that the person then checked
                _tally(out["rules"], e["auto"]["rule"],
                       not e.get("wrong") and _norm(e["auto"]["text"]) == _norm(truth))
            continue
        out["words"] += 1
        _tally(out, "ocr", _letters(e["ocr"]) == _letters(truth))
        done = set()
        for r in e["readings"]:
            if len(r) >= 2 and r[0] not in done:
                done.add(r[0])
                _tally(out["readers"], r[0], _letters(r[1]) == _letters(truth))
        if e["auto"]:
            _tally(out["rules"], e["auto"].get("rule") or "settled", _norm(e["auto"]["text"]) == _norm(truth))
        elif e["readings"]:
            rs = [(r[0], r[1], bool(r[2]) if len(r) > 2 else False) for r in e["readings"] if len(r) >= 2]
            pick = S.judge_word_rule(e["ocr"], rs, lex, seen or {}, {"on": list(S.LOOSE), "off": []})
            if pick and pick[2] in S.LOOSE:
                _tally(out["would"], pick[2], _letters(pick[0]) == _letters(truth))
    return out


def policy(work: Path, lex: dict | None = None, seen: dict | None = None, sc: dict | None = None,
           series: dict | None = None) -> dict:
    """What this book's record changes in what is settled without asking:
    {"off": [rules turned off], "on": [rules turned on], "trust": [readers
    taken alone on spots]}. Empty until there are enough answers.

    series: the summed scores of the other books of this book's series
    (series_scores), when the person named one. A series shares type and
    paper, so its record may stand in until this book has its own, with
    twice the counts (CARRY) and only where this book's own answers do not
    say otherwise:
    - a rule the series turned off is off here too, unless this book's own
      record of it is good (SHOW_MIN checked, OFF_BELOW right);
    - a rule is turned on, or a reader trusted alone on spots, from CARRY
      times the usual number of answers in the series, with at most one
      wrong in ON_PER, and not one wrong answer for it in this book.
    What came from the series is also listed under "carried"."""
    from . import spots as S
    sc = scores(work, lex, seen) if sc is None else sc
    off = sorted(k for k, r in sc["rules"].items()
                 if r["n"] - r["right"] >= OFF_WRONG and r["right"] < OFF_BELOW * r["n"])
    on = sorted(k for k, r in sc["would"].items()
                if k in S.LOOSE and k not in off and r["n"] >= ON_MIN and r["n"] - r["right"] <= r["n"] // ON_PER)
    trust = sorted(k for k, r in sc["spot_readers"].items()
                   if k not in ("ai", "engine") and r["n"] >= TRUST_MIN and r["n"] - r["right"] <= r["n"] // ON_PER)
    out = {"off": off, "on": on, "trust": trust}
    if not series:
        return out
    zero = {"n": 0, "right": 0}
    wrong = lambda d, k: d.get(k, zero)["n"] - d.get(k, zero)["right"]  # noqa: E731
    c_off = sorted(k for k, r in series.get("rules", {}).items()
                   if k not in off and r["n"] - r["right"] >= OFF_WRONG and r["right"] < OFF_BELOW * r["n"]
                   and not (sc["rules"].get(k, zero)["n"] >= SHOW_MIN
                            and sc["rules"][k]["right"] >= OFF_BELOW * sc["rules"][k]["n"]))
    c_on = sorted(k for k, r in series.get("would", {}).items()
                  if k in S.LOOSE and k not in on and k not in off and k not in c_off
                  and r["n"] >= CARRY * ON_MIN and r["n"] - r["right"] <= r["n"] // ON_PER
                  and not wrong(sc["would"], k) and not wrong(sc["rules"], k))
    c_trust = sorted(k for k, r in series.get("spot_readers", {}).items()
                     if k not in ("ai", "engine") and k not in trust
                     and r["n"] >= CARRY * TRUST_MIN and r["n"] - r["right"] <= r["n"] // ON_PER
                     and not wrong(sc["spot_readers"], k))
    if c_off or c_on or c_trust:
        out = {"off": sorted(off + c_off), "on": sorted(k for k in on + c_on if k not in c_off),
               "trust": sorted(trust + c_trust), "carried": {"off": c_off, "on": c_on, "trust": c_trust}}
    return out


def _lex_seen(book):
    from . import jobs
    try:
        from sefer_ocr import lexicon
        from sefer_ocr.retakes import book_words
        return (lexicon.load() if jobs.is_hebrew_letters(book) else None), book_words(book.work)
    except Exception:  # noqa: BLE001 - the scores are shown without the rules that need the word list
        return None, {}


# --- the record of the other books of one series ------------------------------------------
def series_name(book) -> str:
    return " ".join(str(getattr(book, "info", {}).get("series") or "").split())


def series_books(book) -> list:
    """The other books in the library the person put in the same series as
    this one (book.json "series": the same name, capitals aside)."""
    from .library import Book
    name = series_name(book).casefold()
    if not name:
        return []
    out = []
    try:
        folders = sorted(p for p in book.root.parent.iterdir() if p.is_dir() and p != book.root)
    except OSError:
        return []
    for p in folders:
        if not (p / "book.json").exists():
            continue
        try:
            other = Book(p)
            if series_name(other).casefold() == name:
                out.append(other)
        except (OSError, ValueError):
            continue
    return out


def series_scores(book, lex: dict | None = None) -> dict | None:
    """The scores of the other books of the series, added up ("rules",
    "would", "spot_readers", "books": how many have a record), or None when
    the book is in no series or no other book of it has answers. The rules
    not in use are scored without each book's own words (cheaper, and
    stricter: a word then counts as known only by the word list)."""
    total = {"rules": {}, "would": {}, "spot_readers": {}, "books": 0}
    for other in series_books(book):
        if not notes(other.work):
            continue
        sc = scores(other.work, lex, {})
        total["books"] += 1
        for part in ("rules", "would", "spot_readers"):
            for k, r in sc[part].items():
                row = total[part].setdefault(k, {"n": 0, "right": 0})
                row["n"] += r["n"]
                row["right"] += r["right"]
    return total if total["books"] else None


def book_policy(book) -> dict:
    series = series_scores(book) if series_name(book) else None
    if not notes(book.work) and not series:
        return {"off": [], "on": [], "trust": []}
    lex, seen = _lex_seen(book)
    if series:
        series = series_scores(book, lex)
    return policy(book.work, lex, seen, series=series)


def _pct(r: dict) -> str:
    return f"{round(100 * r['right'] / r['n'])}%"


def report(book, quick: bool = False) -> dict:
    """The book's scores and policy with the sentences the window shows:
    {"scores", "policy", "lines": [...]}; lines is empty until the person
    has answered SHOW_MIN words or spots. quick: the readers' scores only,
    without reading the book's words (for a line shown after every answer)."""
    from . import spots as S
    series = None if quick or not series_name(book) else series_scores(book)
    if not notes(book.work) and not series:
        return {"scores": scores(book.work, gold=[]), "policy": {"off": [], "on": [], "trust": []}, "lines": []}
    lex, seen = (None, {}) if quick else _lex_seen(book)
    if series:
        series = series_scores(book, lex)
    sc = scores(book.work, lex, seen)
    pol = policy(book.work, sc=sc, series=series)
    carried = pol.get("carried") or {"off": [], "on": [], "trust": []}
    lines = []
    name = lambda k: S.NAMES.get(k, k)
    cap = lambda s: s[:1].upper() + s[1:]
    for k, r in sorted(sc["readers"].items(), key=lambda kv: -kv[1]["n"]):
        if r["n"] >= SHOW_MIN:
            lines.append(f"{cap(name(k))} right {_pct(r)} in this book ({r['right']} of {r['n']} words you answered).")
    if sc["ocr"]["n"] >= SHOW_MIN:
        r = sc["ocr"]
        lines.append(f"OCR's own word was right in {r['right']} of the {r['n']} unclear words you answered.")
    for k, r in sorted(sc["spot_readers"].items(), key=lambda kv: -kv[1]["n"]):
        if r["n"] >= SHOW_MIN:
            lines.append(f"{cap(name(k))} right {_pct(r)} on unclear spots ({r['right']} of {r['n']} you answered).")
    checked = {"n": sum(r["n"] for r in sc["rules"].values()), "right": sum(r["right"] for r in sc["rules"].values())}
    if checked["n"]:
        lines.append(f"Settled without asking: {checked['right']} of the {checked['n']} you checked were right.")
    for k in pol["off"]:
        if k in carried["off"]:
            continue
        r = sc["rules"][k]
        lines.append(f"No longer settled without asking: {RULES.get(k, k)} "
                     f"({r['n'] - r['right']} of {r['n']} you checked were wrong).")
    for k in pol["on"]:
        if k in carried["on"]:
            continue
        r = sc["would"][k]
        lines.append(f"Now settled without asking: {RULES.get(k, k)} (right in {r['right']} of {r['n']} of your answers).")
    for k in pol["trust"]:
        if k in carried["trust"]:
            continue
        r = sc["spot_readers"][k]
        lines.append(f"{cap(name(k))} now settles unclear spots alone (right on {r['right']} of {r['n']}).")
    if series:
        sname, nb = series_name(book), series["books"]
        lines.append(f"Series “{sname}”: {nb} other book{'' if nb == 1 else 's'} with a record.")
        for k in carried["off"]:
            r = series["rules"][k]
            lines.append(f"From the series, no longer settled without asking: {RULES.get(k, k)} "
                         f"({r['n'] - r['right']} of {r['n']} checked there were wrong).")
        for k in carried["on"]:
            r = series["would"][k]
            lines.append(f"From the series, now settled without asking: {RULES.get(k, k)} "
                         f"(right in {r['right']} of {r['n']} answers there).")
        for k in carried["trust"]:
            r = series["spot_readers"][k]
            lines.append(f"From the series, {name(k)} settles unclear spots alone (right on {r['right']} of {r['n']} there).")
    return {"scores": sc, "policy": pol, "lines": lines}


# --- checking a sample of what was settled without asking ---------------------------
def settled_words(book) -> list[dict]:
    """The words a reader settled without asking that the person has not
    looked at since, where they still stand in the layout: rows like the
    unclear words' ({"action": "settled", "where", "seg", "line", "word",
    "ocr": the word as it stands, "was": what OCR read, "rule", "by",
    "bbox", "line_bbox"})."""
    from sefer_ocr import layout as L
    last: list[dict] = []
    for h in notes(book.work):
        if h.get("kind") != "word":
            continue
        i = next((i for i, o in enumerate(last) if _same_place(o, h)), None)
        if i is None:
            last.append(h)
        else:
            last[i] = h
    out, lays = [], {}
    for h in last:
        if not str(h.get("how") or "").startswith("auto"):
            continue
        key = h["key"]
        if key not in lays:
            try:
                lays[key] = json.loads((book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                lays[key] = None
        lay = lays[key]
        for sg in (lay or {}).get("segments", []):
            if not sg.get("id"):
                continue
            for li, ln in enumerate(sg.get("lines", [])):
                if _iou(ln.get("bbox"), h.get("line_bbox")) < 0.5:
                    continue
                ws = L.line_words(ln) or []
                wi = next((i for i, w in enumerate(ws) if w["x0"] is not None and _same_place(
                    {"key": key, "line_bbox": h.get("line_bbox"), "x0": w["x0"], "x1": w["x1"]}, h)), None)
                if wi is None or ws[wi]["text"] != h.get("new"):
                    continue
                text = (f"Settled without asking on {key}: “{h.get('new', '')}”"
                        + (f" (OCR read “{h.get('old', '')}”)" if h.get("old") != h.get("new") else ""))
                out.append({"action": "settled", "where": {"key": key, "image": lay.get("image", key)},
                            "seg": sg["id"], "line": li, "word": wi, "ocr": h.get("new", ""), "was": h.get("old", ""),
                            "rule": h.get("rule") or "settled", "by": str(h.get("how", ""))[6:],
                            "bbox": L.word_box(ln, ws[wi]), "line_bbox": list(ln["bbox"]), "text": text})
    return out


def settled_spots(book) -> list[dict]:
    """The spots (whole boxes: an unclear spot, a running head) a reader
    settled without asking that the person has not looked at since, where
    the text still stands: rows {"action": "settled-spot", "where", "seg",
    "ocr": the text as it stands, "was": what OCR read, "rule", "by", "bbox"}."""
    last: dict[tuple, dict] = {}
    for h in notes(book.work):
        if "kind" not in h and h.get("bbox"):
            last[(h["key"], tuple(h["bbox"]))] = h
    out, lays = [], {}
    for (key, bbox), h in last.items():
        if not str(h.get("how") or "").startswith("auto"):
            continue
        if key not in lays:
            try:
                lays[key] = json.loads((book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                lays[key] = None
        lay = lays[key]
        sg = next((x for x in (lay or {}).get("segments", []) if x.get("id") and x.get("bbox")
                   and (list(x["bbox"]) == list(bbox) or _iou(x["bbox"], bbox) >= 0.8)), None)
        if sg is None or _norm(sg.get("text")) != _norm(h.get("new")):
            continue
        out.append({"action": "settled-spot", "where": {"key": key, "image": lay.get("image", key)}, "seg": sg["id"],
                    "ocr": sg.get("text", ""), "was": h.get("old", ""), "rule": h.get("rule") or "spots",
                    "by": str(h.get("how", ""))[6:], "bbox": list(sg["bbox"]),
                    "text": f"Settled without asking on {key}: “{sg.get('text', '')}”"})
    return out


def settled(book) -> list[dict]:
    """Everything settled without asking and not checked yet: words, then spots."""
    return settled_words(book) + settled_spots(book)


def sample(book, n: int = 10) -> list[dict]:
    """N of the settled words and spots for the person to check, taken in
    turn from each rule (the rules with the fewest checked first, so that
    every rule gets a record), the same ones each time until they are checked."""
    import random
    rows = settled(book)
    checked = scores(book.work, gold=[e for e in entries(book.work) if e["auto"]])["rules"]
    by_rule: dict[str, list[dict]] = {}
    for r in rows:
        by_rule.setdefault(r["rule"], []).append(r)
    rnd = random.Random(f"{getattr(book, 'id', '')}:{sum(v['n'] for v in checked.values())}")
    for rs in by_rule.values():
        rnd.shuffle(rs)
    order = sorted(by_rule, key=lambda k: (checked.get(k, {"n": 0})["n"], k))
    out = []
    while len(out) < n and any(by_rule.values()):
        for k in order:
            if by_rule[k] and len(out) < n:
                out.append(by_rule[k].pop())
    return out


def spot_picture(book, entry: dict, pad: float = 0.6):
    """The settled spot cut from the page with some room round it (a PIL
    image), or None when the page's picture cannot be had."""
    from PIL import Image
    try:
        x0, y0, x1, y1 = entry["bbox"]
        if y1 - y0 < 12:        # a sign a few dots high (a dash joined into a heading): shown boxed, with its line
            from .heads import place_picture
            return place_picture(book, [entry["where"]["key"], [entry.get("seg")], entry["bbox"]], 6.0, least=24)
        lay = json.loads((book.work / "layout" / f"{entry['where']['key']}.json").read_text(encoding="utf-8"))
        with Image.open(book.work / "pages" / lay.get("image", "")) as im:
            m = int(pad * max(8, y1 - y0))
            return im.convert("RGB").crop((max(0, x0 - m), max(0, y0 - m), min(im.width, x1 + m),
                                           min(im.height, y1 + m)))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def check_settled(book, entry: dict, text: str | None = None) -> bool:
    """The person looked at a settled word or spot: it is right (text None
    or the text as it stands), or they typed what is printed. Either way
    it is noted, and counts in the record of the rule that settled it."""
    from . import jobs
    text = " ".join((text or "").split()) or entry["ocr"]
    if entry.get("rule") == "guess" and text == entry["ocr"]:
        from . import guesses               # an AI guess the person says is right is no longer a guess
        text = guesses.unbracket(book.work, entry["where"]["key"], text)
        if text != entry["ocr"]:
            if entry.get("action") != "settled-spot":
                return jobs.fix_word(book, entry, text, "checked", recheck=False)
            try:
                jobs.set_spot_text(book, entry["where"]["key"], entry["seg"], text, "checked")
            except (KeyError, OSError, ValueError, StopIteration):
                return False
            return True
    if entry.get("action") != "settled-spot":
        return jobs.fix_word(book, entry, text, "checked" if text == entry["ocr"] else "typed", recheck=False)
    key, right = entry["where"]["key"], _norm(text) == _norm(entry["ocr"])
    # a spot that is right as it stands changes no text: the page keeps its translation
    keep = [(f, f.read_bytes()) for f in (book.work / "translations" / f"{key}.json", book.work / "out" / f"{key}.jpg")
            if right and f.exists()]
    try:
        jobs.set_spot_text(book, key, entry["seg"], entry["ocr"] if right else text, "checked" if right else "typed")
    except (KeyError, OSError, ValueError, StopIteration):
        return False
    for f, data in keep:
        f.write_bytes(data)
    return True
