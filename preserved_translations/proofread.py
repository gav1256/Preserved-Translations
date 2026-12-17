"""AI proofreading of a poor scan's OCR text (opt-in, text only).

Some books are printed in a face our readers hardly know (Vaybertaytsh,
worn early prints): after every reader and the engine's own look-alike
repairs, a tenth of the letters can still be wrong (סנה for שנה, ימכא for
ימצא). The connected AI model then gets the page's OCR TEXT, line by line,
with what the book is and which letters its face confuses, and sends the
lines back corrected. It never sees the page image.

Each word it changes is kept plain when the change only swaps letters that
look alike in print (ש/ס, ו/ז, צ/כ ...: a reading of the same shapes);
any other change, a word it restores from context, is put in {curly
braces}, like the AI guesses for spots no reader could read, so a reader
can always tell. What was read before is kept in work/proofread.json
({page: [{"seg", "line", "before", "after"}]}), and the line keeps it as
"ocr_text". Boxes a person typed or settled are left alone.
"""
from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from sefer_ocr import fileio
from sefer_ocr.layout import join_lines

try:
    from sefer_ocr.adapt import STRONG_LOOKALIKE as _LOOK
except ImportError:     # an engine before the look-alike repairs of poor faces
    _LOOK = {frozenset(p) for p in "בכ דר הח חת הת וי וז ון טמ סם גנ עצ סש טש עט נכ בצ זן זי אח הם כצ כפ".split()}

FINAL = str.maketrans("ךםןףץ", "כמנפצ")
_WORD = re.compile("[\u05d0-\u05ea\u05f0-\u05f2]+")
CONTEXT_LINES = 4

SYSTEM = """You proofread the OCR text of a scanned page of an old {src} book, line by line.
The scan is poor and the typeface is one the OCR hardly knows, so many words are misread,
mostly by letters that look alike in this print{pairs}. Your job is to give back the text that
is actually printed.

Rules:
- Return exactly the same number of lines, in the same order: line N of your reply is line N
  as printed. Never merge, split, move or drop lines.
- Correct misread letters and words. Use the book's subject, the sentence and the lines around
  it. Prefer the reading that differs from the OCR by look-alike letters.
- Keep the book's own spelling, abbreviations (with ' and "), numbers in letters, and
  punctuation. Do not modernise, vocalise, translate, explain or complete what is not there.
- A line that is a heading or a running head stays as short as it is.
- If a word cannot be made out at all, keep the OCR's reading.

Reply with JSON only: {{"lines": ["...", "..."]}}"""


def _norm(w: str) -> str:
    return w.translate(FINAL)


def lookalike_only(a: str, b: str) -> bool:
    """B differs from A only by letters that look alike in print, and at
    most one thin stroke (ו or י) the reader dropped or added."""
    if abs(len(a) - len(b)) == 1:
        long, short = (a, b) if len(a) > len(b) else (b, a)
        return any(c in "וי" and _same_shapes(long[:i] + long[i + 1:], short)
                   for i, c in enumerate(long))
    return _same_shapes(a, b)


def _same_shapes(a: str, b: str) -> bool:
    if len(a) != len(b) or _norm(a) == _norm(b):
        return _norm(a) == _norm(b)
    return all(_norm(x) == _norm(y) or frozenset(x + y) in _LOOK or frozenset(_norm(x + y)) in _LOOK
               for x, y in zip(a, b))


def mark(before: str, after: str) -> str:
    """AFTER with each run of words that is not BEFORE's own word or a
    look-alike reading of it in {curly braces}."""
    bt, at = before.split(), after.replace("{", "").replace("}", "").split()
    core = lambda t: "".join(_WORD.findall(t))
    ok = [False] * len(at)
    sm = SequenceMatcher(None, [core(t) for t in bt], [core(t) for t in at], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            ok[j1:j2] = [True] * (j2 - j1)
        elif op == "replace" and i2 - i1 == j2 - j1:
            for k in range(j2 - j1):  # word for word
                ok[j1 + k] = lookalike_only(core(bt[i1 + k]), core(at[j1 + k]))
    for j, t in enumerate(at):
        if not core(t):
            ok[j] = True
    out, j = [], 0
    while j < len(at):
        if ok[j]:
            out.append(at[j])
            j += 1
            continue
        k = j
        while k + 1 < len(at) and not ok[k + 1]:
            k += 1
        run = at[j:k + 1]
        lead = re.match(r"^[^\u05d0-\u05ea]*", run[0]).group(0)
        trail = re.search(r"[^\u05d0-\u05ea]*$", run[-1]).group(0)
        body = " ".join(run)[len(lead):len(" ".join(run)) - len(trail) or None]
        out.append(f"{lead}{{{body}}}{trail}")
        j = k + 1
    return " ".join(out)


def _lines(lay: dict):
    """(segment index, line index, line) of the page's text lines to proofread."""
    for si, s in enumerate(lay.get("segments", [])):
        if s.get("kind") not in (None, "text") or s.get("fixed_by"):
            continue
        for li, ln in enumerate(s.get("lines", [])):
            if (ln.get("text") or "").strip() and _WORD.search(ln["text"]):
                yield si, li, ln


def proofread(work: Path, backend: str = "anthropic", src: str = "Hebrew", about: str = "",
              pages: list[str] | None = None, log=print, **kw) -> dict:
    """Proofread the pages of WORK (all, or PAGES by layout stem) with the
    AI model. Returns {page: number of lines changed}."""
    from .providers.llm import LLM
    work = Path(work)
    llm = LLM(backend, model=kw.get("model") or None, api_key=kw.get("api_key"),
              base_url=kw.get("base_url"), effort=kw.get("effort", "medium"))
    rec_path = work / "proofread.json"
    try:
        record = json.loads(rec_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = {}
    done: dict[str, int] = {}
    context: list[str] = []
    for lp in sorted((work / "layout").glob("*.json")):
        if pages and lp.stem not in pages:
            continue
        lay = json.loads(lp.read_text(encoding="utf-8"))
        rows = list(_lines(lay))
        if not rows:
            continue
        pairs = lay.get("strong_pairs") or {}
        said = ", ".join(f"{a} read for {'/'.join(bs)}" for a, bs in pairs.items())
        system = SYSTEM.format(src=src, pairs=f" (in this book: {said})" if said else "")
        user = json.dumps({"book": about, "page": lp.stem, "lines_before": context[-CONTEXT_LINES:],
                           "lines": [ln.get("ocr_text") or ln["text"] for _, _, ln in rows]}, ensure_ascii=False)
        try:
            reply = llm.complete(system, user)
            got = json.loads(reply[reply.find("{"):reply.rfind("}") + 1])["lines"]
        except Exception as e:      # one page's failure does not stop the book
            log(f"{lp.stem}: not proofread ({e})")
            continue
        if len(got) != len(rows):
            log(f"{lp.stem}: not proofread (the model sent {len(got)} lines for {len(rows)})")
            continue
        n, notes = 0, []
        touched = set()
        for (si, li, ln), new in zip(rows, got):
            before = ln.get("ocr_text") or ln["text"]
            new = " ".join(str(new).split())
            if not new or new == before:
                continue
            ln["ocr_text"] = before
            ln["text"] = mark(before, new)
            ln["proofread"] = True
            touched.add(si)
            notes.append({"seg": si, "line": li, "before": before, "after": ln["text"]})
            n += 1
        for si in touched:
            s = lay["segments"][si]
            s["text"] = join_lines(ln["text"] for ln in s["lines"] if ln.get("text"))
        if n:
            lay["proofread"] = llm.model
            fileio.write_json(lp, lay)
            record[lp.stem] = notes
            fileio.write_json(rec_path, record)
        context += [ln["text"] for _, _, ln in rows]
        done[lp.stem] = n
        log(f"{lp.stem}: {n} of {len(rows)} lines corrected")
    return done
