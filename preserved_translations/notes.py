"""Note markers and the notes they call.

The page reader marks raised note markers on a line (layout schema 2:
line["marks"] = [{kind: sup, text, word}]) and moves the text under the
separator to a stream of notes, but nothing says which note a marker calls,
and a translation loses the markers unless they are carried through it.
This module does both halves:

* tokens. In the text the model gets, a marker is written [^x] (x: the
  printed marker, [^יב], [^3]) and the numeral a note opens with is written
  [^x]: (as Markdown footnotes are). check_markers() says what is wrong
  with the tokens of a translation (lost, twice, another order, unknown);
  repair() puts back what was lost and drops what was added.
  The translations on disk keep the tokens; show() writes them the way a
  page prints them (a raised number, "13." before a note).

* links. Book(pages) reads the whole book: it splits each page's notes at
  the numeral they open with, links every marker to the note of the same
  number on the same page or the next one, uses the run of numbers to
  mend a misread numeral on either side, and joins text with no numeral at
  the top of a page's notes to the last note of the page before.
  Book.write(work) keeps the result in work/notes.json.
"""
from __future__ import annotations

import difflib
import re
from pathlib import Path

from .files import read_json, write_json

TOKEN = re.compile(r"\[\^([^\]\s\[]{1,6})\](:?)")
_LABEL = re.compile(r"^(?:[א-ת]{1,4}|\d{1,3}|[a-z]{1,2}|[*†‡])$")
_LEAD = re.compile(r"^([א-ת]{1,4}|\d{1,3})[.)]$")
_LOOSE = re.compile(r"^([א-ת]{1,4})\.+$")
_PUNCT = "'\"׳״.,:;־-"
SUP = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
_FINALS = str.maketrans("ךםןףץ", "כמנפצ")
_GEM = {c: v for c, v in zip("אבגדהוזחטיכלמנסעפצקרשת",
                             [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 200, 300, 400])}
_NUMERAL = re.compile(r"^ת*[קרש]?(?:טו|טז|[יכלמנסעפצ]?[א-ט]?)$")


def value(label: str) -> int | None:
    """The number a marker reads as (digits, or a Hebrew numeral written
    properly), as sefer_ocr.marks.value has it."""
    if not label:
        return None
    if label.isdigit():
        return int(label)
    h = label.translate(_FINALS)
    if not re.fullmatch(r"[א-ת]+", h) or not _NUMERAL.match(h) or h.endswith(("יה", "יו")):
        return None
    return sum(_GEM[c] for c in h)


def shown(label: str) -> str:
    """What a marker is called in a translation: its number in digits
    (יב -> 12); a letter or an asterisk stays."""
    v = value(label)
    return str(v) if v is not None and re.search(r"[א-ת\d]", label) else label


# ---------------------------------------------------------------- tokens in text

def tokens(text: str) -> list[tuple[str, bool]]:
    """[(label, opens a note)] of the tokens of a text, in order."""
    return [(m.group(1), bool(m.group(2))) for m in TOKEN.finditer(text or "")]


def strip(text: str) -> str:
    """The text without its marker tokens."""
    return re.sub(r"[ \t]{2,}", " ", TOKEN.sub("", text or "")).strip() if "[^" in (text or "") else (text or "")


def show(text: str, raised: bool = True) -> str:
    """Tokens written as a page prints them: a marker as raised digits
    joined to the word before it (word¹²; word,¹² when a comma or a full
    stop follows the marker), the numeral a note opens with as
    "12.". raised=False: markers as [12] (for a face with no raised digits)."""
    if "[^" not in (text or ""):
        return text or ""

    def one(m):
        s = shown(m.group(1))
        if m.group(2):
            return s + "."
        if raised and s.isdigit():
            return s.translate(SUP)
        return s if s in "*†‡" else f"[{s}]"
    out = re.sub(r"[ \t]*(\[\^[^\]\s\[]{1,6}\])(?!:)", r"\1", text)      # the marker closes up to its word
    # ... and stands after the comma or full stop that follows it (word,¹²), as English sets it
    out = re.sub(r"((?:\[\^[^\]\s\[]{1,6}\])+)(?!:)([.,;:!?]+)", r"\2\1", out)
    return TOKEN.sub(one, out)


def _dist(a: str, b: str) -> int:
    d = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, d[0] = d[0], i
        for j, cb in enumerate(b, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (ca != cb))
    return d[-1]


def check_markers(source: str, translation: str) -> list[str]:
    """What is wrong with the marker tokens of a translation of this source
    (each must come back once, in the source's order); [] when all is well."""
    want = tokens(source)
    if not want and "[^" not in (translation or ""):
        return []
    got = tokens(normalise(source, translation))
    if got == want:
        return []
    name = lambda t: f"[^{t[0]}]" + (":" if t[1] else "")  # noqa: E731
    why = []
    lost = [t for t in dict.fromkeys(want) if got.count(t) < want.count(t)]
    twice = [t for t in dict.fromkeys(got) if t in want and got.count(t) > want.count(t)]
    new = [t for t in dict.fromkeys(got) if t not in want]
    if lost:
        why.append("note markers of the source that are not in the translation: " + ", ".join(map(name, lost))
                   + " (each [^x] is copied as it is, once, at its place)")
    if twice:
        why.append("note markers written more than once: " + ", ".join(map(name, twice)))
    if new:
        why.append("note markers the source does not have: " + ", ".join(map(name, new)))
    if not why:
        why.append("the note markers are not in the order of the source: " + " ".join(map(name, want)))
    return why


def normalise(source: str, translation: str) -> str:
    """A marker the model wrote in another form of the same number ([^12]
    for [^יב], [^ יב], [^יב.]) is written back as the source has it."""
    want = tokens(source)
    if not want or "[^" not in (translation or ""):
        return translation or ""
    labels = [l for l, _ in want]
    by_value = {}
    for l in labels:
        v = value(l)
        if v is not None:
            by_value.setdefault(v, l)
    text = re.sub(r"\[\^\s*([^\]\s\[]{1,6}?)[.\s]*\]", r"[^\1]", translation)

    def one(m):
        l = m.group(1)
        if l in labels:
            return m.group(0)
        v = value(l)
        if v is not None and v in by_value:
            return f"[^{by_value[v]}]{m.group(2)}"
        return m.group(0)
    return TOKEN.sub(one, text)


def repair(source: str, translation: str) -> tuple[str, list[str]]:
    """The translation with its marker tokens made right where a program
    can: other spellings of a marker written as the source has it, markers
    the source does not have and second copies taken out, a lost marker
    put back at the end of the word that stands where it stood in the
    source (by share of the text). Returns (text, what was done): what was
    done is for a person to see (work/audit/flags.json)."""
    want = tokens(source)
    if not want and "[^" not in (translation or ""):
        return translation, []
    text = normalise(source, translation)
    if tokens(text) == want:
        return text, []
    done = []
    left = list(want)
    dropped = []

    def keep(m):
        t = (m.group(1), bool(m.group(2)))
        if t in left:
            left.remove(t)
            return m.group(0)
        dropped.append(m.group(0))
        return ""
    text = TOKEN.sub(keep, text)
    if dropped:
        text = re.sub(r"[ \t]{2,}", " ", text).strip()
        done.append("note markers taken out of the translation (the source does not have them, or has them once): "
                    + ", ".join(dict.fromkeys(dropped)))
    if left:
        # where each token stands in the source, as a share of its letters
        plain_len = max(1, len(TOKEN.sub("", source)))
        at, cut = [], 0
        for m in TOKEN.finditer(source):
            at.append(((m.group(1), bool(m.group(2))), (m.start() - cut) / plain_len))
            cut += m.end() - m.start()
        for k, (t, share) in enumerate(at):
            if t not in left:
                continue
            left.remove(t)
            # between the tokens that are there: after the one before it, before the one after it
            lo, hi = 0, len(text)
            have = [(m.start(), m.end(), (m.group(1), bool(m.group(2)))) for m in TOKEN.finditer(text)]
            before = [t2 for t2, _ in at[:k]]
            after = [t2 for t2, _ in at[k + 1:]]
            for a, b, t2 in have:
                if t2 in before:
                    lo = max(lo, b)
                elif t2 in after:
                    hi = min(hi, a)
            tok = f"[^{t[0]}]" + (":" if t[1] else "")
            if t[1] and share < 0.02 and lo == 0:
                text = (tok + " " + text.lstrip()).strip()
            else:
                pos = min(max(int(round(share * len(TOKEN.sub("", text)))), lo), max(lo, hi))
                m = re.compile(r"(?<=\S)(?=\s|$)").search(text, pos)      # the end of the word there
                pos = m.start() if m and m.start() <= max(lo, hi) else max(lo, min(pos, hi))
                text = (text[:pos].rstrip() + " " + tok + " " + text[pos:].lstrip()).strip()
            done.append(f"note marker {tok} did not come back in the translation: the program put it back near "
                        "where it stands in the source; check its place")
    if not done and tokens(text) != want:
        done.append("the note markers are not in the order of the source: " + " ".join(
            f"[^{l}]" + (":" if d else "") for l, d in want))
    return text, done


# ---------------------------------------------------------------- the book's notes

def _is_head(lay: dict, para: dict) -> bool:
    return para.get("role") in ("head", "foot", "pageno") or str(para.get("stream", "")).endswith(":h")


def _is_note_stream(st: dict, segs: dict, paras: dict) -> bool:
    if str(st.get("id", "")).endswith((":h", ":i", ":t")):
        return False
    if str(st.get("id", "")).endswith(":n") or (st.get("level") or 0) >= 1:
        return True
    return False


def _seg_marks(seg: dict) -> dict[int, str]:
    """{index of a token of the segment's text: marker label} for the
    raised markers the reader found on the segment's lines. The segment's
    text is not always its lines joined (a dash dropped, a spot typed
    over), so the lines' words are matched to the text's words."""
    found = []      # (index among all the lines' words, label)
    words, n = [], 0
    for ln in seg.get("lines") or []:
        toks = (ln.get("text") or "").split()
        for m in ln.get("marks") or []:
            lab = str(m.get("text") or "").strip("()[]")
            w = m.get("word")
            if m.get("kind", "sup") != "sup" or not isinstance(w, int) or not 0 <= w < len(toks) \
                    or not _LABEL.match(lab):
                continue
            if toks[w].strip(_PUNCT + "()[]") != lab:
                continue
            found.append((n + w, lab))
        words += toks
        n += len(toks)
    if not found:
        return {}
    own = (seg.get("text") or "").split()
    if own == words:
        return dict(found)
    back = {}
    for a, b, size in difflib.SequenceMatcher(None, words, own, autojunk=False).get_matching_blocks():
        for k in range(size):
            back[a + k] = b + k
    return {back[i]: lab for i, lab in found if i in back}


class Book:
    """The markers and notes of a book. pages: [(stem, layout)] in book order.

    marks: [{page, para, seg, token, label, value, note: index into notes | None}]
    notes: [{page, para, seg, token, label, value, mid, guess, marks: [index into marks]}]
    continued: {page: the page before, whose last note goes on at the top of this page's notes}
    """

    def __init__(self, pages: list, links: dict | None = None):
        self.pages = pages
        self.marks: list[dict] = []
        self.notes: list[dict] = []
        self.continued: dict[str, str] = {}
        self.notes_from: dict[str, str] = {}     # page -> the piece of its main text where notes begin
        self._ref: dict[tuple, dict[int, str]] = {}    # (page, seg) -> {token: label as written in the text}
        self._def: dict[tuple, dict[int, str]] = {}
        self._links = links or {}
        self._read()

    # --- reading the book
    def _read(self) -> None:
        cands: list[dict] = []          # numerals a note may open with
        sg_o: dict[tuple, int] = {}     # (page index, segment) -> its place in the page's reading order
        loose: list[dict] = []
        last_note_para: dict[int, tuple] = {}
        first_note_seg: dict[int, tuple] = {}
        for k, (stem, lay) in enumerate(self.pages):
            segs = {s["id"]: s for s in lay.get("segments", [])}
            paras = {p["id"]: p for p in lay.get("paragraphs", [])}
            note_paras, marked, o = [], {}, 0
            main_paras = []
            for st in lay.get("streams", []):
                isnote = _is_note_stream(st, segs, paras)
                for pid in st.get("paragraphs", []):
                    p = paras.get(pid)
                    if p is None or _is_head(lay, p):
                        continue
                    for sid in p["segs"]:
                        sg = segs.get(sid)
                        if sg is None or sg.get("kind") == "skip":
                            continue
                        ms = _seg_marks(sg)
                        marked[sid] = ms
                        o += 1
                        sg_o[(k, sid)] = o
                        for tok, lab in sorted(ms.items()):
                            self.marks.append({"page": stem, "k": k, "para": pid, "seg": sid, "token": tok,
                                               "label": lab, "value": value(lab), "note": None, "o": o})
                    (note_paras if isnote else main_paras).append(p)
            # (notes the reader left in the main text are looked for there too: only a
            # numeral at the head of a piece of text, and only one a marker calls)
            for p in main_paras + note_paras:
                in_main = p in main_paras
                for sid in p["segs"]:
                    sg = segs.get(sid)
                    if sg is None or sg.get("kind") in ("skip", "keep"):
                        continue
                    toks = (sg.get("text") or "").split()
                    if not toks:
                        continue
                    if not in_main:
                        first_note_seg.setdefault(k, (p["id"], sid))
                    depth = 0
                    for j, t in enumerate(toks):
                        if j in marked.get(sid, {}):
                            continue
                        if in_main and j:
                            break
                        m = _LEAD.match(t) if j == 0 else re.match(r"^([א-ת]{1,4}|\d{1,3})\.$", t)
                        if m and value(m.group(1)) is not None and (
                                j == 0 or (depth <= 0 and re.search(r"[.:…]$", toks[j - 1]) and j + 1 < len(toks))):
                            cands.append({"page": stem, "k": k, "para": p["id"], "seg": sid, "token": j,
                                          "label": m.group(1), "value": value(m.group(1)), "mid": j > 0,
                                          "foot": str(p.get("stream", "")).endswith(":n"), "main": in_main,
                                          "o": sg_o.get((k, sid), 0)})
                        elif j == 0 and not in_main and _LOOSE.match(t):
                            loose.append({"page": stem, "k": k, "para": p["id"], "seg": sid, "token": 0,
                                          "label": _LOOSE.match(t).group(1), "n": len(cands)})
                        depth += t.count("(") + t.count("[") - t.count(")") - t.count("]")
            if note_paras:
                last_note_para[k] = (stem, note_paras[-1])
        self._accept(cands)
        self._mend(loose)
        self.notes.sort(key=lambda n: (n["k"], n["order"]))
        idx = {id(n): i for i, n in enumerate(self.notes)}
        for mi, m in enumerate(self.marks):
            n = m.pop("_note", None)
            if n is not None:
                m["note"] = idx[id(n)]
                n["marks"].append(mi)
        for m in self.marks:
            if m["note"] is None and (m["label"].startswith("0") or m["value"] is None and m["label"] not in "*†‡"):
                continue      # not a number and no note answers it: not taken for a marker
            lab = self.notes[m["note"]]["label"] if m["note"] is not None else m["label"]
            self._ref.setdefault((m["page"], m["seg"]), {})[m["token"]] = lab
        for n in self.notes:
            self._def.setdefault((n["page"], n["seg"]), {})[n["token"]] = n["label"]
        # a page whose notes open without a numeral: the last note of the page before goes on
        opened = {(n["page"], n["seg"]) for n in self.notes if n["token"] == 0}
        has = {n["k"] for n in self.notes}
        for k, (pid, sid) in first_note_seg.items():
            stem = self.pages[k][0]
            if k == 0 or (stem, sid) in opened or k - 1 not in has or k - 1 not in last_note_para:
                continue
            pstem, plast = last_note_para[k - 1]
            if plast.get("open_end") or self._links.get(f"{pstem}/{plast['id']}", "").startswith(stem + "/"):
                self.continued[stem] = pstem

    def _accept(self, cands: list[dict]) -> None:
        """Which numerals open a note: one a marker of the same number on
        the page or the page before calls, one that goes on from the note
        before it (12 after 11), and on a page of footnotes a run of two or
        more. Each is linked to its marker."""
        by_page: dict[int, list[dict]] = {}
        for m in self.marks:
            by_page.setdefault(m["k"], []).append(m)
        runs = set()
        page_c: dict[int, list[dict]] = {}
        for c in cands:
            page_c.setdefault(c["k"], []).append(c)
        for k, cs in page_c.items():
            lead = [c for c in cs if not c["mid"] and c["foot"]]
            best: list[dict] = []
            for i in range(len(lead)):
                run = [lead[i]]
                for c in lead[i + 1:]:
                    if c["label"].isdigit() == run[-1]["label"].isdigit() and 1 <= c["value"] - run[-1]["value"] <= 3:
                        run.append(c)
                if len(run) > len(best):
                    best = run
            if len(best) >= 2:
                runs.update(id(c) for c in best)
        last = None
        for order, c in enumerate(cands):
            mark = None
            for kk in (c["k"], c["k"] - 1):
                free = [m for m in by_page.get(kk, []) if m["value"] == c["value"] and "_note" not in m
                        and m["label"].isdigit() == c["label"].isdigit() and (m["seg"], m["k"]) != (c["seg"], c["k"])
                        and not (c["main"] and kk == c["k"] and m["o"] >= c["o"])]
                if free:
                    mark = free[-1] if kk < c["k"] else free[0]
                    break
            step = c["value"] - last["value"] if last is not None and last["k"] >= c["k"] - 1 \
                and last["label"].isdigit() == c["label"].isdigit() else None
            if c["main"]:
                ok = mark is not None or (step is not None and 1 <= step <= 3 and last["k"] == c["k"]
                                          and last.get("main"))
            else:
                ok = mark is not None and (not c["mid"] or step is None or 1 <= step <= 3) \
                    or step is not None and (step == 1 if c["mid"] else 1 <= step <= 3) \
                    or id(c) in runs
            if not ok:
                continue
            note = {**{x: c[x] for x in ("page", "k", "para", "seg", "token", "label", "value", "mid")},
                    "guess": False, "marks": [], "order": order}
            if c["main"]:
                note["in_main"] = True
                self.notes_from.setdefault(c["page"], c["seg"])
            self.notes.append(note)
            if mark is not None:
                mark["_note"] = note
            last = c

    def _mend(self, loose: list[dict]) -> None:
        """Misreads, by the run of numbers. A marker with no note: a note
        of the page (or the next) that no marker calls, whose number lies
        between the notes of the markers on each side, or an opening word
        one letter away from the marker's numeral (בב. for נב.)."""
        for i, m in enumerate(self.marks):
            if "_note" in m or m["value"] is None and not m["label"]:
                continue
            prev = next((x for x in reversed(self.marks[:i]) if "_note" in x), None)
            nxt = next((x for x in self.marks[i + 1:] if "_note" in x), None)
            lo = prev["_note"] if prev is not None and prev["k"] >= m["k"] - 1 else None
            hi = nxt["_note"] if nxt is not None and nxt["k"] <= m["k"] + 1 else None
            called = {id(x["_note"]) for x in self.marks if "_note" in x}

            def between(k, order):
                return (lo is None or (lo["k"], lo["order"]) < (k, order)) and \
                    (hi is None or (k, order) < (hi["k"], hi["order"]))
            free = [n for n in self.notes if id(n) not in called and n["k"] in (m["k"], m["k"] + 1)
                    and between(n["k"], n["order"]) and (lo is None or n["value"] > lo["value"])
                    and (hi is None or n["value"] < hi["value"])]
            fits = m["value"] is not None and (lo is None or m["value"] > lo["value"]) \
                and (hi is None or m["value"] < hi["value"])
            if fits:        # the marker reads as a number that belongs here: its note was not found, not misread
                free = []
            near = [n for n in free if _dist(n["label"], m["label"]) <= 1]
            pick = near[0] if near else (free[0] if len(free) == 1 and (lo is not None or hi is not None) else None)
            if pick is not None:
                m["_note"] = pick
                pick["guess"] = True
                continue
            if not fits:
                continue
            taken = {(n["page"], n["seg"], n["token"]) for n in self.notes}
            for c in loose:
                if c["k"] not in (m["k"], m["k"] + 1) or (c["page"], c["seg"], 0) in taken \
                        or len(c["label"]) != len(m["label"]) or _dist(c["label"], m["label"]) > 1 \
                        or not between(c["k"], c["n"] - 0.5):
                    continue
                note = {"page": c["page"], "k": c["k"], "para": c["para"], "seg": c["seg"], "token": 0,
                        "label": m["label"], "value": m["value"], "mid": False, "guess": True, "marks": [],
                        "order": c["n"] - 0.5}
                self.notes.append(note)
                m["_note"] = note
                break

    # --- the text the model gets
    def seg_text(self, stem: str, seg: dict) -> str:
        """The segment's text with its markers as [^x] and the numerals its
        notes open with as [^x]: ."""
        text = seg.get("text") or ""
        refs = self._ref.get((stem, seg["id"]))
        defs = self._def.get((stem, seg["id"]))
        if not refs and not defs:
            return text
        toks = text.split()
        for j, lab in (refs or {}).items():
            if j < len(toks):
                core = toks[j].strip(_PUNCT + "()[]")
                a = toks[j].find(core) if core else -1
                tail = toks[j][a + len(core):] if a >= 0 else ""
                toks[j] = f"[^{lab}]" + re.sub(r"[()\[\]]", "", tail)
        for j, lab in (defs or {}).items():
            if j < len(toks):
                toks[j] = f"[^{lab}]:"
        return " ".join(toks)

    def para_text(self, stem: str, lay: dict, para: dict) -> str:
        segs = {s["id"]: s for s in lay["segments"]}
        return " ".join(t for t in (self.seg_text(stem, segs[s]) for s in para["segs"] if s in segs) if t).strip()

    # --- on disk
    def data(self) -> dict:
        marks = [{k: v for k, v in m.items() if k not in ("k", "o")} for m in self.marks]
        notes = [{k: v for k, v in n.items() if k not in ("k", "order")} for n in self.notes]
        return {"version": 1, "marks": marks, "notes": notes, "continued": self.continued,
                "notes_from": self.notes_from,
                "counts": {"marks": len(marks), "marks_linked": sum(m["note"] is not None for m in marks),
                           "notes": len(notes), "notes_called": sum(bool(n["marks"]) for n in notes),
                           "guessed": sum(n["guess"] for n in notes), "pages_continued": len(self.continued)}}

    def write(self, work: Path) -> dict:
        d = self.data()
        if d["marks"] or d["notes"] or (Path(work) / "notes.json").exists():
            write_json(Path(work) / "notes.json", d)
        return d


def load(work: Path) -> dict:
    d = read_json(Path(work) / "notes.json", {})
    return d if isinstance(d, dict) else {}


def note_pages(data: dict) -> dict[tuple, str]:
    """{(page of a marker, label of its note): the page the note is on}."""
    out = {}
    notes = data.get("notes") or []
    for m in data.get("marks") or []:
        n = m.get("note")
        if isinstance(n, int) and 0 <= n < len(notes):
            out[(m["page"], notes[n]["label"])] = notes[n]["page"]
    return out


def of_work(work: Path) -> Book:
    """The notes of the book in a work folder, read from its layouts."""
    from .translate import load_pages
    work = Path(work)
    pages = load_pages(work)
    fl = read_json(work / "flow.json", {})
    links = {a: b for a, b in (fl.get("links") or [])} if isinstance(fl, dict) else {}
    return Book(pages, links)
