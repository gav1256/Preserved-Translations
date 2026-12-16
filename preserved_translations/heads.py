"""Head twins: one question for the whole book.

A running head is the same few words on many pages. Where OCR misreads a
word of it the same way page after page (שעד for שער: ד for ר in a display
face), the book has two heads that differ in one letter and both stand on
many pages, mixed through the same stretch of the book. No reader can
settle that (the second reader read שעד on those pages too), but the person
can, once: twins() finds such pairs, the window shows one head of each
cut from its page and asks which is printed, and answer() mends every page.

* Two head words are twins when they have the same length (3 letters or
  more) and differ in one letter, each stands in the heads of HEAD_PAGES
  pages (and of one page in a hundred), both stand beside the same word
  (or alone), and their pages are mixed: going through the book the head
  changes from one to the other many times. Two real heads (פרק יא, then
  פרק יב) change once.
* Twins that share a word are one family and one question (שמחה, שטחה,
  שמהה): every other reading becomes the one the person says is printed.
* The answer is kept in book.json ("head_twins"), so pages read later are
  mended too (apply_answers, run with the second look), and "both are
  printed" is not asked again.
* A page already translated keeps its translation. Only the head's box
  changes; where the same head, read right, is translated elsewhere in the
  book, that translation is put in (no request to any model); otherwise the
  head's translation stays as it was.

* Readings like a head word (round 11): a word that stands where a head
  word stands (the same neighbours), is LIKE letters or fewer from it (a
  letter changed, put in or left out: שכוחה, שממחה beside שמחה), is rare
  beside it, mixed among its pages, and unknown to the word list (or far
  rarer there) joins that word's question as "like": shown with a tick
  each, mended by the same answer. A head word with such readings and no
  twin is a question too ("is “שמחה” printed there too?").
* A head in pieces (find_whole): the boxes of one row that together read a
  head the book has whole on many pages ("פניני" and "שמחה" side by side),
  or one box with a part of it where the whole head stands on the pages
  around ("שמחה" alone). One question per head ("kind": "whole"): the boxes
  are joined into one with the whole head, or the part gets the whole text.
  A box of one sign that spans much of the place where the head stands on
  the pages around, on a page without that head (round 15: "שׁ" under
  "פניני שמחה"), is the head misread: asked about here ("how": "sign"),
  not offered for dropping with the boxes of one sign.

* Boxes of one sign (find_signs, round 12): a head box that reads "-", "₪"
  or one letter on a page that has a whole head is an ornament or a speck
  read as print. One question for all of them ("kind": "signs"), each sign
  with a tick and pictures; the ticked ones leave the layout (drop), on
  pages read later too. A digit or a letter that could be the page number
  is offered only where the page has its page number in a box of its own.
* Two heads in one box (find_double): a box that reads two whole heads
  one after the other ("שער מקור שמחה פניני שמחה"). One question ("kind":
  "double"); the box is split into two where the first head ends.
* Known heads (find_known): once the person has answered, the pages read
  later are not asked about again: a head there that is a letter or two
  from a head the book has on many pages, standing where that head stands
  on the pages around, becomes that head ("auto: known head", rule
  "head-known"). It is listed with what was settled without asking
  (Readers' record, "Check 10"), and the rule is turned off by the book's
  record like any other.

Each mended head is noted in work/rescan/history.jsonl as "typed, as on
<page shown>" with the rule "head-twin" (or "head-whole"): put back after a
re-read, and no entry of the readers' record (it is the copy of one answer).
"""
from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

from .spots import HEAD_PAGES, HEAD_SHARE, _QUOTE, _letters, _one_off

MIN_LETTERS = 3       # shorter words are numbers as often as words (יא beside יב)
MIXED = 0.2           # the head changes from one twin to the other at least this often (of the rarer one's pages) ...
MIXED_MIN = 3         # ... and at least this many times
SHOW = 6              # heads kept per word to cut a picture from (the first whose page picture is at hand)
RULE = "head-twin"
LIKE = 2              # a reading like a head word: at most this many letters changed, put in or left out ...
LIKE_LONG = 4         # ... two only in words of this many letters or more
LIKE_SHARE = 0.25     # ... on at most this share of the word's pages
LIKE_LEX = 10         # ... and unknown to the word list, or this many times rarer in it than the head word
LIKE_KNOWN = 0.02     # a reading the word list knows beside a head word it does not: on this share of its pages at most
WHOLE_RULE = "head-whole"
GAP = 3.0             # boxes of one line may be pieces of one head when the space between them is under this many heights
NEAR = 6              # a head counts as standing "around" a page within this many pages with heads
SPLIT_OFF = 2         # pieces that read the whole head but for this many letters (in a head of SPLIT_LONG letters) ...
SPLIT_LONG = 8        # ... one letter in a shorter head
PART_MIN = 3          # one box with a part of the head: at least this many letters of it
SIGN_LEN = 3          # a box of one sign: at most this many signs, one letter or digit among them at most
SIGN_PICS = 3         # places of one sign shown in the window
SIGN_WIDE = 0.3       # a box of one sign as wide as this share of a head that stands there nearby is that head misread ...
SIGN_IN = 0.02        # ... when it lies within the head's span (this share of the page's width either side)
DOUBLE_RULE = "head-double"
KNOWN_RULE = "head-known"
KNOWN_HOW = "auto: known head"
KNOWN_AT = 0.06       # "where that head stands": both ends within this share of the page's width
KNOWN_MIN = 4         # a known head has this many letters or more
DASH_RULE = "head-dash"
DASH_HOW = "auto: dash in a head"
DASH_SIGNS = set("-–—־")


def cache_path(work: Path) -> Path:
    return Path(work) / "rescan" / "head_twins.json"


def twin_id(words) -> str:
    return "|".join(sorted(words))


def answers(book) -> dict:
    """{twin id: the word that is printed, or "" for "both are printed"}."""
    got = book.info.get("head_twins")
    return dict(got) if isinstance(got, dict) else {}


def _stamp(work: Path) -> list:
    """Number, sizes and times of the layouts: what twins() was counted from."""
    n = size = when = 0
    try:
        with os.scandir(Path(work) / "layout") as it:
            for f in it:
                if f.name.endswith(".json"):
                    st = f.stat()
                    n, size, when = n + 1, size + st.st_size, max(when, st.st_mtime_ns)
    except OSError:
        pass
    return [n, size, when]


def _heads(work: Path):
    """(page key, layout, head box) for every running head of the book, in page order."""
    d = Path(work) / "layout"
    for lp in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            lay = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for sg in lay.get("segments", []) if isinstance(lay, dict) else []:
            if sg.get("role") == "head" and sg.get("id") and sg.get("text"):
                yield lp.stem, lay, sg


def _scan(work: Path, numbered: set | None = None) -> list[tuple]:
    """(page key, page width, reading right to left?, head box) for every running head, in page order.
    NUMBERED (a set) gets the keys of the pages whose page number has a box of its own."""
    out = []
    for key, lay, sg in _heads(work):
        size = lay.get("size") or [0, 0]
        out.append((key, float(size[0] or 0), lay.get("direction", "rtl") != "ltr", sg))
        if numbered is not None and key not in numbered and any(
                x.get("role") == "pageno" for x in lay.get("segments", [])):
            numbered.add(key)
    return out


def _apart(a: str, b: str, most: int = LIKE) -> int:
    """How many letters apart two words are (a letter changed, put in or
    left out), counted up to MOST + 1."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            new.append(min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (x != y)))
        if min(new) > most:
            return most + 1
        row = new
    return min(row[-1], most + 1)


def _words(text: str) -> list[str]:
    return [w for w in (_letters(t) for t in str(text or "").translate(_QUOTE).split()) if w]


def find(work: Path, gone: set | None = None, apart: set | None = None, both: list | None = None,
         scan: list | None = None) -> list[dict]:
    """The twins of a book, by its layouts alone: [{"id", "words" (the one
    on most pages first), "like": readings like them (see _like), "pages":
    {word: n}, "keys": {word: [page keys]}, "show": {word: [[page key, box
    id, bbox], ...]}, "suggest"}], the family on most pages first. Twins
    that share a word are one family (שמחה, שטחה, שמהה: one question). A
    head word without a twin is listed when it has readings like it (one
    word in "words"). GONE: words the person already said are not printed
    (they are mended, not asked about). APART: readings the person said
    are other heads (never offered as "like" again). BOTH: families the
    person said are different heads (sets of words): not twins, but each
    word may still have readings like it. "show": heads to cut from their
    pages for each word, of the usual height, reading like the most common
    head with that word."""
    pages: dict[str, list[str]] = {}            # word -> page keys, in order
    beside: dict[str, Counter] = {}             # word -> (side, neighbour) -> pages
    place: dict[str, dict] = {}                 # word -> (word before, word after) -> page keys
    texts: dict[str, Counter] = {}              # word -> head text -> times
    boxes: dict[tuple, list] = {}               # (word, head text) -> heads to show
    with_head = set()
    for key, _, _, sg in scan if scan is not None else _scan(work):
        ws = _words(sg["text"])
        with_head.add(key)
        for i, w in enumerate(ws):
            if len(w) < MIN_LETTERS or w in (gone or ()):
                continue
            if not pages.get(w) or pages[w][-1] != key:
                pages.setdefault(w, []).append(key)
            near = beside.setdefault(w, Counter())
            before, after = ws[i - 1] if i else "", ws[i + 1] if i + 1 < len(ws) else ""
            near[("before", before)] += 1
            near[("after", after)] += 1
            place.setdefault(w, {}).setdefault((before, after), []).append(key)
            texts.setdefault(w, Counter())[" ".join(ws)] += 1
            if sg.get("bbox") and not sg.get("fixed_by"):
                boxes.setdefault((w, " ".join(ws)), []).append([key, sg["id"], list(sg["bbox"])])
    least = max(HEAD_PAGES, -(-len(with_head) * HEAD_SHARE // 1))
    many = sorted((w for w in pages if len(pages[w]) >= least), key=lambda w: (-len(pages[w]), w))
    group = {w: w for w in many}                # each word's family, named by its first word
    both = [set(x) for x in both or []]

    def top(w):
        while group[w] != w:
            w = group[w]
        return w
    for i, a in enumerate(many):
        for b in many[i + 1:]:
            if not _one_off(a, b) or any(a in x and b in x for x in both):
                continue
            if not any(n >= HEAD_PAGES and beside[b][k] >= HEAD_PAGES for k, n in beside[a].items()):
                continue
            pa, pb = set(pages[a]), set(pages[b])
            run = [k in pa for k in sorted(pa ^ pb)]          # pages that have one of the two
            turns = sum(x != y for x, y in zip(run, run[1:]))
            if turns >= max(MIXED_MIN, MIXED * min(len(pa), len(pb))) and top(a) != top(b):
                group[top(b)] = top(a)
    try:
        from sefer_ocr import lexicon
        lex = lexicon.load() or {}
    except Exception:  # noqa: BLE001 - without the word list the head on most pages is suggested
        lex = {}
    families = [[w for w in many if top(w) == first] for first in many if first == top(first)]
    in_twins = {w for f in families if len(f) > 1 for w in f}
    out, taken = [], set()
    for words in families:                      # the family on most pages first: it takes its readings first
        if words[0] in taken:
            continue
        like = [w for w in pages if w not in in_twins and w not in taken and w not in words
                and w not in (apart or ()) and not any(w in x and x & set(words) for x in both)
                and _like(w, words, pages, beside, place, lex)]
        like.sort(key=lambda w: (-len(pages[w]), w))
        taken.update(like)
        if len(words) < 2 and not like:
            continue
        show = {}
        for w in words + like:
            cand = next((boxes[(w, t)] for t, _ in texts[w].most_common() if (w, t) in boxes), [])
            mid = sorted(c[2][3] - c[2][1] for c in cand)[len(cand) // 2] if cand else 0
            show[w] = sorted(cand, key=lambda c: abs((c[2][3] - c[2][1]) - mid))[:SHOW]
        # the word the word list knows best is the likelier print; else the one on most pages (the first)
        out.append({"id": twin_id(words), "words": words, "like": like,
                    "pages": {w: len(pages[w]) for w in words + like},
                    "keys": {w: pages[w] for w in words + like}, "show": show,
                    "suggest": max(words, key=lambda w: lex.get(w) or 0)})
    return out


def _like(s: str, words: list[str], pages: dict, beside: dict, place: dict, lex: dict) -> bool:
    """Is the head word S a misreading of one of WORDS (a family of head
    words, the one on most pages first)? It is LIKE letters or fewer from
    one of them, on few pages beside theirs, unknown to the word list (or
    far rarer in it), stands where they stand (the word before and the
    word after are words they have beside them on HEAD_PAGES pages), and
    is mixed among their pages there: a page or two at a time, with their
    pages before and after. A real head of its own (the next chapter's)
    stands on pages in a row, at one end of theirs."""
    if not s.isalpha() or len(pages[s]) > LIKE_SHARE * len(pages[words[0]]):
        return False
    most = lambda w: LIKE if min(len(s), len(w)) >= LIKE_LONG else 1  # noqa: E731
    if not any(1 <= _apart(s, w, most(w)) <= most(w) for w in words):
        return False
    known, best = lex.get(s) or 0, max(lex.get(w) or 0 for w in words)
    if known and (known * LIKE_LEX > best if best else len(pages[s]) > LIKE_KNOWN * len(pages[words[0]])):
        return False
    before = Counter()
    after = Counter()
    for w in words:
        for (side, nb), n in beside[w].items():
            (before if side == "before" else after)[nb] += n
    there = [c for c in place[s] if before[c[0]] >= HEAD_PAGES and after[c[1]] >= HEAD_PAGES]
    if 3 * sum(len(place[s][c]) for c in there) < 2 * sum(len(v) for v in place[s].values()):
        return False
    theirs, mine = set(), set()
    for c in there:
        mine.update(place[s][c])
        for w in words:
            theirs.update(place[w].get(c, ()))
    mine -= theirs
    run = [k in mine for k in sorted(theirs | mine)]
    turns = sum(x != y for x, y in zip(run, run[1:]))
    runs = sum(x and not y for x, y in zip(run, [False] + run))
    return bool(mine) and turns >= 2 and 2 * runs >= len(mine)


# --- a head in pieces ----------------------------------------------------------
def whole_id(head: str) -> str:
    return "whole:" + head


def form_id(head: str, read: str) -> str:
    return head + "|" + read


def whole_answers(book) -> dict:
    """{form id (the whole head | the pieces as read): True (put it whole) or False (leave them)}."""
    got = book.info.get("head_whole")
    return {k: bool(v) for k, v in got.items()} if isinstance(got, dict) else {}


def _rows(boxes: list, rtl: bool) -> list[list]:
    """The head boxes of one page as runs of neighbours: boxes on one line
    (half of the lower one's height shared), in reading order, with less
    than GAP heights of space between one and the next."""
    runs: list[list] = []
    left = sorted(boxes, key=lambda sg: -sg["bbox"][2] if rtl else sg["bbox"][0])
    for sg in left:
        bb = sg["bbox"]
        last = runs[-1][-1]["bbox"] if runs else None
        if last is not None:
            share = min(bb[3], last[3]) - max(bb[1], last[1])
            h = min(bb[3] - bb[1], last[3] - last[1])
            gap = (last[0] - bb[2]) if rtl else (bb[0] - last[2])
            lap = 0.8 * min(bb[2] - bb[0], last[2] - last[0])          # two boxes may hold some of the same print
            if h > 0 and share >= 0.5 * h and -lap <= gap < GAP * max(bb[3] - bb[1], last[3] - last[1]):
                runs[-1].append(sg)
                continue
        runs.append([sg])
    return runs


def find_whole(work: Path, scan: list | None = None, doubt: set | None = None) -> list[dict]:
    """Heads that stand in pieces, by the layouts alone. A whole head is a
    head of two words or more that one box has on many pages (HEAD_PAGES,
    and one page in a hundred). Its pieces on another page:

    * "split": two boxes or more side by side on one line that together
      read the head: letter for letter, or but for a letter or two where
      the head stands whole within NEAR pages and no box of the book reads
      what the pieces read on two pages (that would be a head of its own);
    * "part": one box that reads a part of the head (PART_MIN letters or
      more, in order), stands where the head's box stands on a page within
      NEAR pages (of the head that is nearest, when it is a part of
      several), and has no head box beside it on the side the rest of the
      head would stand.

    DOUBT: words still asked about (find: a twin, a reading like a head
    word); a head with one of them is not taken for a whole head yet.

    Returns [{"kind": "whole", "id", "head": the whole head as most pages
    write it, "pages": n, "forms": [{"id", "read": the pieces as read
    (" | " between boxes), "how": "split", "part" or "sign" (_wide_sign:
    a box of one sign that spans the head's place), "places": [[page key,
    [box ids in reading order], the box round them all], ...]}]}], the
    head with most pieces first; a form's places in page order."""
    scan = scan if scan is not None else _scan(work)
    by_page: dict[str, list] = {}
    width, rtl_of = {}, {}
    one = Counter()                              # what one box reads (its words) -> pages
    raw: dict[tuple, Counter] = {}
    where: dict[tuple, list] = {}                # whole head -> [(page index, x0, x1 as shares of the width)]
    tall: dict[tuple, dict] = {}                 # whole head -> {page index: (y0, y1 as shares of the width)}
    for key, w, rtl, sg in scan:
        if not sg.get("bbox"):
            continue
        by_page.setdefault(key, []).append(sg)
        width[key], rtl_of[key] = w, rtl
    order = {k: i for i, k in enumerate(by_page)}
    for key, sgs in by_page.items():
        for sg in sgs:
            ws = tuple(_words(sg["text"]))
            one[ws] += 1
            raw.setdefault(ws, Counter())[_norm(sg["text"])] += 1
            if width[key]:
                where.setdefault(ws, []).append((order[key], sg["bbox"][0] / width[key], sg["bbox"][2] / width[key]))
                tall.setdefault(ws, {})[order[key]] = (sg["bbox"][1] / width[key], sg["bbox"][3] / width[key])
    least = max(HEAD_PAGES, -(-len(by_page) * HEAD_SHARE // 1))
    wholes = [t for t, n in one.most_common() if n >= least and len(t) >= 2 and not set(t) & (doubt or set())]
    letters = {t: "".join(t) for t in wholes}

    def near(t, i):
        return any(abs(j - i) <= NEAR for j, _, _ in where.get(t, ()))
    found: dict[tuple, dict] = {}

    apart = kept_apart(work)

    taken: set = set()

    def put(t, read, how, key, sgs):
        bb = [min(s["bbox"][0] for s in sgs), min(s["bbox"][1] for s in sgs),
              max(s["bbox"][2] for s in sgs), max(s["bbox"][3] for s in sgs)]
        if len(sgs) > 1 and _is_apart(apart, key, bb):
            return                               # the person split these pieces back (unjoin)
        taken.update((key, s["id"]) for s in sgs)
        found.setdefault(t, {}).setdefault((read, how), []).append([key, [s["id"] for s in sgs], bb])
    for key, sgs in by_page.items():
        i = order[key]
        for run in _rows(sgs, rtl_of[key]):
            if not all(_ours(s) for s in run):
                continue                         # what the person typed stays as typed
            used = set()
            for same in (True, False):           # letter for letter first, then but for a letter or two
                for n in range(len(run), 1, -1):                         # the longest stretch of boxes first
                    for a in range(0, len(run) - n + 1):
                        part = run[a:a + n]
                        if used & {id(s) for s in part}:
                            continue
                        words = tuple(w for s in part for w in _words(s["text"]))
                        got = "".join(words)
                        best = None
                        for t in wholes:
                            off = 0 if same else SPLIT_OFF if len(letters[t]) >= SPLIT_LONG else 1
                            d = _apart(got, letters[t], off)
                            if d <= off and (same or (one[words] < 2 and near(t, i))):
                                if best is None or d < best[0]:
                                    best = (d, t)
                        if best:
                            put(best[1], " | ".join(_norm(s["text"]) for s in part), "split", key, part)
                            used |= {id(s) for s in part}
            for n, sg in enumerate(run):
                ws = tuple(_words(sg["text"]))
                got = "".join(ws)
                if id(sg) in used or not width[key] or len(got) < PART_MIN or ws in letters:
                    continue
                x0, x1 = sg["bbox"][0] / width[key], sg["bbox"][2] / width[key]
                best = None
                for t in wholes:
                    at = letters[t].find(got)
                    if got == letters[t] or at < 0:
                        continue
                    # where the rest of the head would stand there is no head box (it would be the rest, misread)
                    if (at > 0 and n > 0) or (at + len(got) < len(letters[t]) and n + 1 < len(run)):
                        continue
                    for j, a, b in where[t]:
                        if abs(j - i) <= NEAR and j != i and x0 >= a - 0.04 and x1 <= b + 0.04:
                            if best is None or abs(j - i) < best[0]:
                                best = (abs(j - i), t)
                if best:
                    put(best[1], _norm(sg["text"]), "part", key, [sg])
        for sg in sgs:
            t = None if (key, sg["id"]) in taken else _wide_sign(sg, key, i, sgs, width, wholes, letters, where, tall)
            if t:
                put(t, _norm(sg["text"]), "sign", key, [sg])
    out = []
    for t, forms in found.items():
        head = raw[t].most_common(1)[0][0]
        fs = [{"id": form_id(head, read), "read": read, "how": how, "places": places}
              for (read, how), places in sorted(forms.items(), key=lambda kv: (-len(kv[1]), kv[0]))]
        out.append({"kind": "whole", "id": whole_id(head), "head": head,
                    "pages": len({pl[0] for f in fs for pl in f["places"]}), "forms": fs})
    return sorted(out, key=lambda w: (-w["pages"], w["head"]))


def _wide_sign(sg: dict, key: str, i: int, sgs: list, width: dict, wholes: list, letters: dict,
               where: dict, tall: dict) -> tuple | None:
    """A box of one sign (_sign) that is a whole head misread (round 15:
    "שׁ" for "פניני שמחה"): on a page within NEAR the head stands where the
    box stands: the box lies within the head's span (SIGN_IN of the page's
    width either side), is SIGN_WIDE of its width or more, and its middle
    is on the head's line; and no box of this page reads that head (but
    for a letter or two). Returns the head (its words), or None. Not a
    dash (find_dashes joins those) and not a box the person typed."""
    w = width.get(key)
    if not w or not _sign(sg.get("text")) or _is_dash(sg.get("text")) or not _ours(sg):
        return None
    x0, y0, x1, y1 = (v / w for v in sg["bbox"])
    mid = (y0 + y1) / 2
    have = ["".join(_words(s["text"])) for s in sgs if s is not sg]
    best = None
    for t in wholes:
        if any(_apart(h, letters[t], 2) <= 2 for h in have):
            continue                              # the page has this head already
        near = [(j, a, b) for j, a, b in where.get(t, ()) if j != i and abs(j - i) <= NEAR]
        if not near:
            continue
        wide = sorted(b - a for _, a, b in near)[len(near) // 2]        # the head's width there (a box cut short is no measure)
        for j, a, b in near:
            if best and abs(j - i) >= best[0]:
                continue
            ta, tb = tall[t].get(j, (0.0, 0.0))
            if (x0 >= a - SIGN_IN and x1 <= b + SIGN_IN and x1 - x0 >= SIGN_WIDE * wide
                    and ta - (tb - ta) / 2 <= mid <= tb + (tb - ta) / 2):
                best = (abs(j - i), t)
    return best[1] if best else None


# --- boxes of one sign, two heads in one box, known heads (round 12) -------------------
def _book(scan: list, doubt: set | None = None) -> dict:
    """The head boxes of a book counted as find_whole counts them:
    {"by_page": {key: [boxes]}, "order": {key: its place among the pages
    with heads}, "width", "rtl", "one": what one box reads (its words) ->
    boxes, "raw": words -> the texts as written, "where": words -> [(page
    place, x0, x1 as shares of the width)], "least": boxes that make a
    head of the book, "wholes": the heads of two words or more that many
    boxes have (without a word of DOUBT)}."""
    by_page: dict[str, list] = {}
    width, rtl_of = {}, {}
    one, raw, where = Counter(), {}, {}
    for key, w, rtl, sg in scan:
        if sg.get("bbox"):
            by_page.setdefault(key, []).append(sg)
            width[key], rtl_of[key] = w, rtl
    order = {k: i for i, k in enumerate(by_page)}
    for key, sgs in by_page.items():
        for sg in sgs:
            ws = tuple(_words(sg["text"]))
            one[ws] += 1
            raw.setdefault(ws, Counter())[_norm(sg["text"])] += 1
            if width[key]:
                where.setdefault(ws, []).append((order[key], sg["bbox"][0] / width[key], sg["bbox"][2] / width[key]))
    least = max(HEAD_PAGES, -(-len(by_page) * HEAD_SHARE // 1))
    wholes = {t for t, n in one.items() if n >= least and len(t) >= 2 and not set(t) & (doubt or set())}
    return {"by_page": by_page, "order": order, "width": width, "rtl": rtl_of, "one": one, "raw": raw,
            "where": where, "least": least, "wholes": wholes}


def _sign(text: str) -> str:
    """What a box of one sign reads ("-", "₪", "א", "-."), or "" for a box with more in it."""
    t = "".join(_norm(text).split())
    return t if t and len(t) <= SIGN_LEN and sum(c.isalnum() for c in t) <= 1 else ""


def _may_be_number(sign: str) -> bool:
    """Could this sign be a page number (a digit, or a Hebrew letter: א is page 1)?"""
    return any(c.isdigit() or "א" <= c <= "ת" for c in sign)


def sign_answers(book) -> dict:
    """{a sign: True (such boxes are dropped) or False (they stay)}."""
    got = book.info.get("head_signs")
    return {k: bool(v) for k, v in got.items()} if isinstance(got, dict) else {}


def double_answers(book) -> dict:
    """{a box's text that reads two heads: True (split it) or False (leave it)}."""
    got = book.info.get("head_double")
    return {k: bool(v) for k, v in got.items()} if isinstance(got, dict) else {}


def _is_dash(text: str) -> bool:
    t = "".join(_norm(text).split())
    return bool(t) and len(t) <= 2 and set(t) <= DASH_SIGNS


def find_dashes(work: Path, scan: list | None = None) -> list[list]:
    """Dashes printed inside a running head or a heading among the heads
    ("דבר בעתו - פרשיות" read as three boxes): a head box that reads only
    a dash, on one line with a box of words on each side, less than GAP
    heights (of that box) away from it; both heads, or both headings.
    [[page key, [box before, dash, box after] (reading order), the three
    as one line, "head" or "heading"], ...]. Boxes the person typed are
    left."""
    bk = _book(scan if scan is not None else _scan(work))
    out = []
    lays: dict = {}
    apart = kept_apart(work)

    def headings(key):
        """The page's heading boxes (a dash among the heads may stand in a heading read in pieces)."""
        if key not in lays:
            try:
                lay = json.loads((Path(work) / "layout" / f"{key}.json").read_text(encoding="utf-8"))
                lays[key] = [x for x in lay.get("segments", []) if x.get("role") == "heading" and x.get("bbox")
                             and x.get("id") and x.get("text")]
            except (OSError, ValueError):
                lays[key] = []
        return lays[key]

    def words(x):
        t = str(x.get("text"))
        return not _sign(t) and not _is_dash(t) and sum(c.isalpha() for c in t) >= 2
    for key, sgs in bk["by_page"].items():
        for d in sgs:
            if not _is_dash(d.get("text")):
                continue
            dx0, dy0, dx1, dy1 = d["bbox"]
            side: dict[int, tuple] = {}
            for x in sgs + headings(key):
                if x is d:
                    continue
                x0, y0, x1, y1 = x["bbox"]
                if min(y1, dy1) - max(y0, dy0) < 0.5 * max(1, min(y1 - y0, dy1 - dy0)):
                    continue                                  # not on the dash's line
                for s_, gap in ((1, x0 - dx1), (-1, dx0 - x1)):   # 1: to the right of the dash
                    if -2 <= gap < GAP * (y1 - y0) and (s_ not in side or gap < side[s_][0]):
                        side[s_] = (gap, x)
            if len(side) < 2:
                continue
            a, b = side[1][1], side[-1][1]
            if not bk["rtl"][key]:
                a, b = b, a
            bb = [min(x["bbox"][0] for x in (a, d, b)), min(x["bbox"][1] for x in (a, d, b)),
                  max(x["bbox"][2] for x in (a, d, b)), max(x["bbox"][3] for x in (a, d, b))]
            if _is_apart(apart, key, bb) or _is_apart(apart, key, d["bbox"]):
                continue                              # the person split this one back (unjoin)
            if words(a) and words(b) and all(map(_ours, (a, d, b))) and a.get("role") == b.get("role"):
                out.append([key, [a["id"], d["id"], b["id"]], f"{_norm(a['text'])} - {_norm(b['text'])}",
                            a.get("role")])
    return out


def into_heading(book, key: str, ids: list[str]) -> str:
    """A dash among the running heads that stands inside a heading read in
    pieces (IDS: the heading box before it, the dash, the box after it):
    the dash becomes a part of the heading, in the paragraph of the box
    before it, after that box; its own paragraph goes. Noted as "auto:
    dash in a head" (rule "head-dash"). A translated page is left as it
    is: "kept"; else "mended". KeyError: no such box."""
    import time
    from . import jobs
    from .files import write_json
    work = book.work
    if (work / "translations" / f"{key}.json").exists():
        return "kept"
    _keep(key)
    lp = work / "layout" / f"{key}.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    by = {sg.get("id"): sg for sg in lay["segments"]}
    a, d = by[ids[0]], by[ids[1]]
    import copy
    was = {"box": copy.deepcopy(d), **_place_of(lay, d["id"], {d["id"]})}
    para = next(p for p in lay.get("paragraphs") or [] if a["id"] in (p.get("segs") or []))
    gone = {p.get("id") for p in lay.get("paragraphs") or [] if p.get("segs") == [d["id"]]}
    lay["paragraphs"] = [p for p in lay["paragraphs"] if p.get("id") not in gone]
    for p in lay["paragraphs"]:
        if d["id"] in (p.get("segs") or []):
            p["segs"] = [x for x in p["segs"] if x != d["id"]]
    for st in lay.get("streams") or []:
        if isinstance(st.get("paragraphs"), list):
            st["paragraphs"] = [x for x in st["paragraphs"] if x not in gone]
    para["segs"].insert(para["segs"].index(a["id"]) + 1, d["id"])
    d.update(role=a.get("role"), fixed_by=DASH_HOW)
    for k in ("stream", "half"):
        if k in a:
            d[k] = a[k]
    if "para" in d or "para" in a:
        d["para"] = para.get("id")
    write_json(lp, lay)
    hp = jobs.history_path(work)
    hp.parent.mkdir(parents=True, exist_ok=True)
    with hp.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "key": key, "seg": d["id"],
                            "bbox": list(d["bbox"]), "old": d.get("text", ""), "new": d.get("text", ""),
                            "how": DASH_HOW, "page": jobs._page_stamp(book, key), "rule": DASH_RULE,
                            "was": was}, ensure_ascii=False) + "\n")
    (work / "out" / f"{key}.jpg").unlink(missing_ok=True)
    return "mended"


def find_signs(work: Path, scan: list | None = None, numbered: set | None = None,
               doubt: set | None = None, skip: set | None = None) -> dict | None:
    """The head boxes of one sign, by the layouts alone: a box among the
    running heads that reads one sign or letter (_sign), on a page that
    has a whole head of the book in another box. Such a box is an
    ornament, a rule or a speck read as print; it is drawn and translated
    like a head. A digit or a Hebrew letter is taken only on a page whose
    page number stands in a box of its own (NUMBERED: those pages' keys;
    with SCAN given and NUMBERED None, no digit or letter is taken): there
    it cannot be the page number, so dropping it changes no numbering.
    Boxes the person typed are left. Returns one question for them all:
    {"kind": "signs", "id": "signs", "pages": n, "forms": [{"id", "read":
    the sign, "how": "sign", "places": [[page key, [box id], bbox], ...]}]}
    (the sign in most places first), or None. SKIP: (page key, box id)
    of boxes not to offer (a whole head misread as one sign, still asked
    about as such: find_whole, "sign")."""
    if scan is None:
        numbered = set()
        scan = _scan(work, numbered)
    bk = _book(scan, doubt)
    dashes = {(key, ids[1]) for key, ids, *_ in find_dashes(work, scan)}    # joined, not dropped (settle_rest)
    found: dict[str, list] = {}
    for key, sgs in bk["by_page"].items():
        if not any(tuple(_words(s["text"])) in bk["wholes"] for s in sgs):
            continue
        for sg in sgs:
            sign = _sign(sg["text"])
            if (key, sg["id"]) in dashes or (key, sg["id"]) in (skip or ()):
                continue
            if not sign or not _ours(sg) or (_may_be_number(sign) and key not in (numbered or ())):
                continue
            found.setdefault(sign, []).append([key, [sg["id"]], list(sg["bbox"])])
    if not found:
        return None
    forms = [{"id": sign, "read": sign, "how": "sign", "places": places}
             for sign, places in sorted(found.items(), key=lambda kv: (-len(kv[1]), kv[0]))]
    return {"kind": "signs", "id": "signs", "head": "", "forms": forms,
            "pages": len({pl[0] for f in forms for pl in f["places"]})}


def find_double(work: Path, scan: list | None = None, doubt: set | None = None) -> dict | None:
    """Boxes that read two whole heads of the book one after the other
    ("שער מקור שמחה פניני שמחה": the head of the part and the book's name,
    printed side by side, read as one line). Word for word, and only where
    the box can be cut in one place. Returns one question for them all:
    {"kind": "double", "id": "double", "pages": n, "forms": [{"id", "read":
    the box's text, "how": "double", "heads": [the first head, the second],
    "places": [[page key, [box id], bbox, where to cut (x; None: by the
    letters)], ...]}]}, or None. Where to cut: the two heads are often of
    two sizes, so the place is taken from the nearest page (within NEAR)
    that has both heads in boxes of their own, side by side in the same
    stretch of the page: the middle of the space between them there."""
    bk = _book(scan if scan is not None else _scan(work), doubt)
    wholes, raw, order, width = bk["wholes"], bk["raw"], bk["order"], bk["width"]
    at: dict[tuple, dict] = {}                   # whole head -> {page place: (x0, x1 as shares of the width)}
    for t in wholes:
        for j, x0, x1 in bk["where"].get(t, ()):
            at.setdefault(t, {})[j] = (x0, x1)

    def cut_at(key, bbox, ta, tb):
        w, i = width[key], order[key]
        if not w:
            return None
        x0, x1 = bbox[0] / w, bbox[2] / w
        for j in sorted(set(at.get(ta, {})) & set(at.get(tb, {})), key=lambda j: abs(j - i)):
            if abs(j - i) > NEAR:
                break
            (a0, a1), (b0, b1) = at[ta][j], at[tb][j]
            u0, u1 = min(a0, b0), max(a1, b1)
            lo, hi = (b1, a0) if a0 > b0 else (a1, b0)       # the space between the two there
            if lo <= hi and abs(u0 - x0) <= KNOWN_AT and abs(u1 - x1) <= KNOWN_AT and (a0 > b0) == bk["rtl"][key]:
                return int(round(bbox[0] + ((lo + hi) / 2 - u0) / (u1 - u0) * (bbox[2] - bbox[0])))
        return None
    found: dict[str, dict] = {}
    for key, sgs in bk["by_page"].items():
        for sg in sgs:
            ws = tuple(_words(sg["text"]))
            if len(ws) < 4 or ws in wholes or not _ours(sg):
                continue
            cuts = [k for k in range(2, len(ws) - 1) if ws[:k] in wholes and ws[k:] in wholes]
            if len(cuts) != 1:
                continue
            ta, tb = ws[:cuts[0]], ws[cuts[0]:]
            a, b = (raw[t].most_common(1)[0][0] for t in (ta, tb))
            f = found.setdefault(_norm(sg["text"]), {"heads": [a, b], "places": []})
            f["places"].append([key, [sg["id"]], list(sg["bbox"]), cut_at(key, sg["bbox"], ta, tb)])
    if not found:
        return None
    forms = [{"id": read, "read": read, "how": "double", **f}
             for read, f in sorted(found.items(), key=lambda kv: (-len(kv[1]["places"]), kv[0]))]
    return {"kind": "double", "id": "double", "head": "", "forms": forms,
            "pages": len({pl[0] for f in forms for pl in f["places"]})}


def seen_path(work: Path) -> Path:
    return Path(work) / "rescan" / "head_seen.json"


def note_seen(book) -> None:
    """Remember which pages the book had when the person answered a
    question on its heads (each with its photo's stamp): the pages read
    after that are the ones find_known may mend without asking."""
    from . import jobs
    d = Path(book.work) / "layout"
    seen = {lp.stem: jobs._page_stamp(book, lp.stem) for lp in (sorted(d.glob("*.json")) if d.is_dir() else [])}
    try:
        seen_path(book.work).parent.mkdir(parents=True, exist_ok=True)
        seen_path(book.work).write_text(json.dumps(seen), encoding="utf-8")
    except OSError:
        pass


def later_pages(book) -> set | None:
    """The keys of the pages read (or photographed again) since the
    person last answered a question on the heads; None when no answer
    was noted yet."""
    from . import jobs
    try:
        seen = json.loads(seen_path(book.work).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(seen, dict):
        return None
    d = Path(book.work) / "layout"
    return {lp.stem for lp in (d.glob("*.json") if d.is_dir() else [])
            if lp.stem not in seen or seen[lp.stem] != jobs._page_stamp(book, lp.stem)}


def _lexicon() -> dict:
    try:
        from sefer_ocr import lexicon
        return lexicon.load() or {}
    except Exception:  # noqa: BLE001 - no word list: nothing is mended without asking
        return {}


def find_known(work: Path, later: set, lex: dict | None = None, scan: list | None = None,
               own: int = HEAD_PAGES, known_from: set | None = None, keep: set | None = None) -> list[list]:
    """Heads on the pages LATER (page keys) that are a known head of the
    book misread: [[page key, box id, the known head, what the box
    reads], ...]. A known head is what one box reads on many of the other
    pages, the ones the person's answers were given for (HEAD_PAGES of
    them, and one in a hundred; KNOWN_MIN letters or more): a misreading
    that comes back on the later pages does not become a head by that. A
    box is that head misread when

    * it stands where the head stands on a page within NEAR pages (both
      ends within KNOWN_AT of the page's width);
    * it has the same number of words, and the words that differ are each
      LIKE letters or fewer apart (two only in words of LIKE_LONG letters
      or more; none in a word under MIN_LETTERS: יא beside יב is the next
      chapter), two letters in the whole head at most; or the same letters
      with the spaces elsewhere;
    * no word of it that differs is known to the word list (LEX), unless
      the head's word is LIKE_LEX times better known, and none is a word
      of another known head;
    * what it reads stands in fewer than OWN boxes of the book (a head
      of its own comes back page after page), and only one known head
      fits.

    KEEP: words the person said are printed as they are (a head of its
    own, both of twins printed): a box with one of them is left.
    KNOWN_FROM: the pages whose heads make the known heads (default: those
    not in LATER; all pages for the pages the answers covered, settle_rest).

    Without the word list nothing is returned: only the list tells a
    misreading (שמחו) from another word (שמחים). Boxes the person typed
    are left."""
    lex = _lexicon() if lex is None else lex
    if not lex or not later:
        return []
    bk = _book(scan if scan is not None else _scan(work))
    one, where, order, width = bk["one"], bk["where"], bk["order"], bk["width"]
    base = (lambda key: key in known_from) if known_from is not None else (lambda key: key not in later)
    seen = Counter(tuple(_words(sg["text"])) for key, sgs in bk["by_page"].items() if base(key) for sg in sgs)
    least = max(HEAD_PAGES, -(-sum(1 for key in bk["by_page"] if base(key)) * HEAD_SHARE // 1))
    known = {t for t, n in seen.items() if n >= least and len("".join(t)) >= KNOWN_MIN}
    head_words = {w for t in known for w in t}

    def fits(ws: tuple, t: tuple) -> bool:
        if len(ws) != len(t):
            return "".join(ws) == "".join(t)
        total = 0
        for a, k in zip(ws, t):
            if a == k:
                continue
            most = LIKE if min(len(a), len(k)) >= LIKE_LONG else 1
            d = _apart(a, k, most)
            if min(len(a), len(k)) < MIN_LETTERS or not a.isalpha() or d > most or a in head_words:
                return False
            if lex.get(a) and lex[a] * LIKE_LEX > (lex.get(k) or 0):
                return False
            total += d
        return 1 <= total <= LIKE
    out = []
    for key, sgs in bk["by_page"].items():
        if key not in later or not width[key]:
            continue
        i = order[key]
        for sg in sgs:
            ws = tuple(_words(sg["text"]))
            if not ws or not _ours(sg) or one[ws] >= own or ws in known or set(ws) & (keep or set()):
                continue
            x0, x1 = sg["bbox"][0] / width[key], sg["bbox"][2] / width[key]
            got = [t for t in known if fits(ws, t) and any(
                abs(j - i) <= NEAR and j != i and abs(x0 - a) <= KNOWN_AT and abs(x1 - b) <= KNOWN_AT
                for j, a, b in where[t])]
            if len(got) == 1:
                out.append([key, sg["id"], bk["raw"][got[0]].most_common(1)[0][0], _norm(sg["text"])])
    return out


def gone_words(book) -> dict[str, str]:
    """{a word the person said is not printed: the word that is}."""
    out = {}
    for tid, printed in answers(book).items():
        words = tid.split("|")
        if printed and printed in words:
            out.update({w: printed for w in words if w != printed})
    likes = book.info.get("head_likes")
    for w, printed in (likes.items() if isinstance(likes, dict) else ()):
        if isinstance(printed, str) and printed and w != printed:
            out[w] = printed                     # a reading like a head word, said to be that word
    return out


def apart_words(book) -> set:
    """Readings the person said are heads of their own (not offered as "like" again)."""
    got = book.info.get("head_apart")
    return set(got) if isinstance(got, list) else set()


def kept_words(book) -> set:
    """Words the person said are printed as they are: heads of their own,
    and both words of twins they said are both printed."""
    return apart_words(book) | {w for tid, printed in answers(book).items() if not printed for w in tid.split("|")}


def has_answers(book) -> bool:
    return bool(gone_words(book) or any(whole_answers(book).values()) or any(sign_answers(book).values())
                or any(double_answers(book).values()))


def _twins(book, scan: list) -> list[dict]:
    """find() without what the person has answered."""
    return find(book.work, set(gone_words(book)), apart_words(book),
                [tid.split("|") for tid, printed in answers(book).items() if not printed], scan)


def _doubt(found: list[dict]) -> set:
    """The head words still asked about (twins, readings like a head word)."""
    return {w for t in found if t.get("kind") is None
            for w in (t["words"] if len(t["words"]) > 1 else []) + t["like"]}


def twins(book) -> list[dict]:
    """The questions on running heads still to ask the person: find()
    without the twins answered, then find_whole() without the forms
    answered (entries with "kind": "whole"), then the boxes that read two
    heads ("kind": "double") and the boxes of one sign ("kind": "signs"),
    each without what was answered; these two only when nothing before
    them is left to ask. Counted once per state of the
    layouts and answers (work/rescan/head_twins.json): the window asks
    after every answer."""
    from . import jobs
    if not jobs.is_hebrew_letters(book):
        return []
    done, whole = answers(book), whole_answers(book)
    signs, double = sign_answers(book), double_answers(book)
    info = book.info
    stamp = _stamp(book.work) + [sorted(done.items()), sorted((info.get("head_likes") or {}).items()),
                                 sorted(apart_words(book)), sorted(whole.items()), sorted(signs.items()),
                                 sorted(double.items()), 15]
    p = cache_path(book.work)
    try:
        kept = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = None
    if isinstance(kept, dict) and kept.get("stamp") == json.loads(json.dumps(stamp)) \
            and isinstance(kept.get("twins"), list):
        return kept["twins"]
    numbered: set = set()
    scan = _scan(book.work, numbered)
    found = _twins(book, scan)
    doubt = _doubt(found)
    def add(w, said):
        if w:
            w["forms"] = [f for f in w["forms"] if f["id"] not in said]
            w["pages"] = len({pl[0] for f in w["forms"] for pl in f["places"]})
            if w["forms"]:
                found.append(w)
    for w in find_whole(book.work, scan, doubt):
        add(w, whole)
    # the two below are counted from the book's whole heads, and each answer above makes more of them:
    # asked last, one at a time, so that each is asked once for the whole book
    if not found:
        add(find_double(book.work, scan, doubt), double)
    if not found:
        add(find_signs(book.work, scan, numbered, doubt), signs)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"stamp": stamp, "twins": found}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return found


LRM = "\u200e"        # after a Hebrew word in an English sentence, so the number that follows stays behind it


def _n(n: int, what: str = "page") -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def row_text(t: dict) -> str:
    if t.get("kind") == "signs":
        n = sum(len(f["places"]) for f in t["forms"])
        return (f"{n} box{'' if n == 1 else 'es'} among the running heads of {_n(t['pages'])} "
                f"read one sign ({', '.join(f['read'] + LRM for f in t['forms'][:6])}{'…' if len(t['forms']) > 6 else ''}). "
                "Drop them? One answer for all.")
    if t.get("kind") == "double":
        return (f"On {_n(t['pages'])} two running heads were read as one box "
                f"(“{t['forms'][0]['read']}”{LRM}). Split it in two? One answer for all.")
    if t.get("kind") == "whole":
        sign = " (or misread as one sign)" if any(f.get("how") == "sign" for f in t["forms"]) else ""
        return (f"The running head “{t['head']}”{LRM} stands in pieces or cut short{sign} on {_n(t['pages'])}. "
                "Is it printed whole there? One answer mends them.")
    n = t["pages"]
    reads = ", ".join(f"“{w}”{LRM} on {_n(n[w])}" for w in t["words"])
    like = t.get("like") or []
    more = (f" {_n(len(like), 'more reading')} like {'it' if len(t['words']) == 1 else 'them'} on "
            f"{_n(sum(n[w] for w in like))} ({', '.join(like[:6])}{'…' if len(like) > 6 else ''}).") if like else ""
    if len(t["words"]) == 1:
        return (f"The running head reads {reads}.{more} Is “{t['words'][0]}”{LRM} printed there too? "
                "One answer mends every page.")
    return f"The running head reads {reads}: one letter apart.{more} Which is printed? One answer mends every page."


def rows(book) -> list[dict]:
    """twins() as rows of the "Pages to rescan" table."""
    return [{"action": "twin", "twin": t, "where": {}, "text": row_text(t)} for t in twins(book)]


def picture(book, twin: dict, word: str, pad: float = 0.6):
    """A head with WORD cut from its page (a PIL image), or None when no
    page with it has its picture at hand. The heads kept in "show" first,
    then any page whose head has the word."""
    from PIL import Image

    def cut(key, bbox, lay=None):
        try:
            lay = lay or json.loads((book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))
            with Image.open(book.work / "pages" / lay.get("image", "")) as im:
                x0, y0, x1, y1 = bbox
                m = int(pad * max(8, y1 - y0))
                return im.convert("RGB").crop((max(0, x0 - m), max(0, y0 - m), min(im.width, x1 + m),
                                               min(im.height, y1 + m)))
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            return None
    for show in (twin.get("show") or {}).get(word) or []:
        im = cut(show[0], show[2])
        if im is not None:
            return im
    for key in (twin.get("keys") or {}).get(word) or []:
        try:
            lay = json.loads((book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not (book.work / "pages" / str(lay.get("image", ""))).is_file():
            continue
        for sg in lay.get("segments", []):
            if sg.get("role") == "head" and sg.get("bbox") and word in _words(sg.get("text")):
                im = cut(key, sg["bbox"], lay)
                if im is not None:
                    return im
    return None


def place_picture(book, place: list, pad: float = 4.0, least: int = 8):
    """The pieces of a head (a place of find_whole: [page key, box ids, the
    box round them]) cut from the page with room on both sides, where the
    rest of the head would stand; None without the page's picture. LEAST:
    the height a small box is taken to have (a box of one sign is a few
    dots high: the room round it is counted from this)."""
    from PIL import Image, ImageDraw
    try:
        lay = json.loads((book.work / "layout" / f"{place[0]}.json").read_text(encoding="utf-8"))
        with Image.open(book.work / "pages" / lay.get("image", "")) as im:
            x0, y0, x1, y1 = place[2]
            h = max(least, y1 - y0)
            box = (max(0, int(x0 - pad * h)), max(0, y0 - h // 2 - (h - (y1 - y0))), min(im.width, int(x1 + pad * h)),
                   min(im.height, y1 + h // 2 + (h - (y1 - y0))))
            cut = im.convert("RGB").crop(box)
            m = max(2, h // 8)
            ImageDraw.Draw(cut).rectangle((x0 - box[0] - m, y0 - box[1] - m, x1 - box[0] + m, y1 - box[1] + m),
                                          outline=(200, 60, 40), width=max(1, h // 20))
            return cut
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None


def _ours(sg: dict) -> bool:
    """May a question's answer change this head? Not one the person typed themselves."""
    return str(sg.get("fixed_by") or "auto").startswith(("auto", "typed, as on"))


def _swap(text: str, to: dict[str, str]) -> str | None:
    """TEXT with each word that TO names made the word it gives (quote
    marks and other signs round it stay), or None when it has none."""
    toks, hit = str(text or "").split(), False
    for i, tok in enumerate(toks):
        w = _letters(tok.translate(_QUOTE))
        if w in to:
            toks[i] = tok.replace(w, to[w]) if w in tok else to[w]
            hit = True
    return " ".join(toks) if hit else None


def _norm(text: str) -> str:
    return " ".join(str(text or "").translate(_QUOTE).split())


def translated_heads(work: Path) -> dict[str, str]:
    """{head text: its translation} from the pages already translated (the
    translation most pages with that head have)."""
    got: dict[str, Counter] = {}
    for key, lay, sg in _heads(work):
        try:
            tr = json.loads((Path(work) / "translations" / f"{key}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        t = tr.get(sg["id"]) if isinstance(tr, dict) and not tr.get("_partial") else None
        if isinstance(t, str) and t.strip():
            got.setdefault(_norm(sg["text"]), Counter())[t.strip()] += 1
    return {k: c.most_common(1)[0][0] for k, c in got.items()}


def mend(book, key: str, seg: str, text: str, how: str, donors: dict[str, str] | None = None,
         extra: dict | None = None) -> str:
    """Put TEXT into a running head. A page not yet translated: "mended".
    A translated page keeps its translation; the head's own is taken from
    DONORS (translated_heads) where the same head is translated elsewhere:
    "translated", else it stays as it was: "kept". KeyError: no such box."""
    from . import jobs
    work = book.work
    _keep(key)
    tp, pp, jp = work / "translations" / f"{key}.json", work / "translations" / f"{key}.paras.json", \
        work / "out" / f"{key}.jpg"
    was = {f: f.read_bytes() for f in (tp, jp) if f.exists()}
    jobs.set_spot_text(book, key, seg, text, how, extra=extra or {"rule": RULE})
    if tp not in was:
        return "mended"
    tp.write_bytes(was[tp])
    new = (donors or {}).get(_norm(text))
    try:
        tr = json.loads(was[tp].decode("utf-8"))
    except ValueError:
        tr = None
    if not new or not isinstance(tr, dict) or tr.get(seg) == new:
        if jp in was:
            jp.write_bytes(was[jp])            # nothing the picture shows has changed
        return "kept"
    from .files import read_json, write_json
    tr[seg] = new
    write_json(tp, tr)
    paras = read_json(pp, None)
    if isinstance(paras, dict):
        lay = read_json(work / "layout" / f"{key}.json", {})
        for para in lay.get("paragraphs", []) if isinstance(lay, dict) else []:
            if para.get("segs") == [seg] and para.get("id") in paras:
                paras[para["id"]] = new
                write_json(pp, paras)
    return "translated"


def _take_out(lay: dict, gone: set) -> set:
    """Take the boxes GONE (ids) out of a layout, with the paragraphs
    that held nothing else. Returns the ids of those paragraphs."""
    lay["segments"] = [sg for sg in lay["segments"] if sg.get("id") not in gone]
    left = set()
    for para in lay.get("paragraphs") or []:
        if para.get("segs") and set(para["segs"]) <= gone:
            left.add(para.get("id"))
        elif para.get("segs"):
            para["segs"] = [x for x in para["segs"] if x not in gone]
    if left:
        lay["paragraphs"] = [para for para in lay["paragraphs"] if para.get("id") not in left]
        for st in lay.get("streams") or []:
            if isinstance(st.get("paragraphs"), list):
                st["paragraphs"] = [x for x in st["paragraphs"] if x not in left]
    for el in lay.get("elements") or []:
        if isinstance(el, dict) and isinstance(el.get("holds"), list):
            el["holds"] = [x for x in el["holds"] if x not in gone]
    return left


def dropped_path(work: Path) -> Path:
    return Path(work) / "rescan" / "head_dropped.jsonl"


def _place_of(lay: dict, seg: str, gone: set) -> dict:
    """Where box SEG stands in its layout, to put it back (bring_back): the
    box before it, its paragraph when that held only boxes that go, with
    the paragraph before it and its stream, and the elements that hold it."""
    import copy
    ids = [sg.get("id") for sg in lay.get("segments") or []]
    i = ids.index(seg)
    out: dict = {"after_box": ids[i - 1] if i else None}
    paras = lay.get("paragraphs") or []
    for n, para in enumerate(paras):
        if seg in (para.get("segs") or []) and not set(para["segs"]) <= gone:
            j = para["segs"].index(seg)
            out["in_para"] = [para.get("id"), para["segs"][j - 1] if j else None]
            break
        if seg in (para.get("segs") or []) and set(para["segs"]) <= gone:
            out["para"] = copy.deepcopy(para)
            out["after_para"] = paras[n - 1].get("id") if n else None
            for st in lay.get("streams") or []:
                sp = st.get("paragraphs")
                if isinstance(sp, list) and para.get("id") in sp:
                    j = sp.index(para["id"])
                    out["stream"] = [st.get("id"), sp[j - 1] if j else None]
            break
    holds = [n for n, el in enumerate(lay.get("elements") or [])
             if isinstance(el, dict) and seg in (el.get("holds") or [])]
    if holds:
        out["holds"] = holds
        els = lay["elements"]
        out["holds_after"] = [els[n]["holds"][els[n]["holds"].index(seg) - 1] if els[n]["holds"].index(seg) else None
                              for n in holds]
    return out


def _hold(lay: dict, e: dict, sid: str) -> None:
    """Put box SID back into the elements that held it (E: _place_of), where it stood among their boxes."""
    els = lay.get("elements") or []
    after = e.get("holds_after") or []
    for j, n in enumerate(e.get("holds") or []):
        if n < len(els) and isinstance(els[n], dict) and isinstance(els[n].get("holds"), list):
            h = els[n]["holds"]
            if j < len(after):
                h.insert(h.index(after[j]) + 1 if after[j] in h else 0 if after[j] is None else len(h), sid)
            else:
                h.append(sid)


def drop(book, key: str, segs: list[str]) -> str:
    """Take head boxes of one sign out of a page's layout (with their
    paragraphs, and their translations on a translated page, whose picture
    is made again). The boxes are kept in work/rescan/head_dropped.jsonl,
    one line each, as they were. Returns "mended" (a page not yet
    translated) or "kept" (a translated page: the rest of its translation
    stays). KeyError: no such box."""
    import time
    from .files import read_json, write_json
    work = book.work
    _keep(key)
    lp = work / "layout" / f"{key}.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    out = [sg for sg in lay["segments"] if sg.get("id") in set(segs)]
    if not out:
        raise KeyError(f"no such box on {key}: {segs!r}")
    gone = {sg["id"] for sg in out}
    where = {sg["id"]: _place_of(lay, sg["id"], gone) for sg in out}
    tp, pp = work / "translations" / f"{key}.json", work / "translations" / f"{key}.paras.json"
    tr = read_json(tp, None) if tp.exists() else None
    paras0 = read_json(pp, None) if isinstance(tr, dict) and pp.exists() else None
    for i, w in where.items():         # their translations, for an undo
        if isinstance(tr, dict) and isinstance(tr.get(i), str):
            w["tr"] = tr[i]
        pid = (w.get("para") or {}).get("id")
        if isinstance(paras0, dict) and isinstance(paras0.get(pid), str):
            w["para_tr"] = paras0[pid]
    left = _take_out(lay, gone)
    write_json(lp, lay)
    dp = dropped_path(work)
    dp.parent.mkdir(parents=True, exist_ok=True)
    with dp.open("a", encoding="utf-8") as f:
        for sg in out:
            f.write(json.dumps({"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "key": key, "box": sg, **where[sg["id"]]},
                               ensure_ascii=False) + "\n")
    if not isinstance(tr, dict):
        return "mended"
    (work / "out" / f"{key}.jpg").unlink(missing_ok=True)
    if any(i in tr for i in gone):
        write_json(tp, {k: v for k, v in tr.items() if k not in gone})
    paras = read_json(pp, None)
    if isinstance(paras, dict) and any(i in paras for i in left):
        write_json(pp, {k: v for k, v in paras.items() if k not in left})
    return "kept"


BACK_HOW = "brought back"


def dropped_boxes(book) -> list[dict]:
    """The head boxes dropped (drop: the boxes of one sign), from
    work/rescan/head_dropped.jsonl, as they were, oldest first:
    [{"n": line, "key", "id", "text", "sign", "bbox", "when"}]."""
    p = dropped_path(book.work)
    out = []
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for n, ln in enumerate(lines):
        try:
            e = json.loads(ln)
            box = e["box"]
            out.append({"n": n, "key": e["key"], "id": box["id"], "text": str(box.get("text", "")),
                         "sign": _sign(box.get("text", "")) or _norm(box.get("text", "")),
                         "bbox": list(box.get("bbox") or [0, 0, 0, 0]), "when": e.get("when", "")})
        except (ValueError, KeyError, TypeError):
            continue
    return out


def dropped_picture(book, e: dict):
    """A dropped box (an entry of dropped_boxes) cut from its page with room
    round it, the box marked; None without the page's picture."""
    return place_picture(book, [e["key"], [e["id"]], e["bbox"]])


def _put_back(lay: dict, e: dict, how: str = BACK_HOW) -> str:
    """Put the dropped box of line E (head_dropped.jsonl, or a box a join
    took out) back into LAY, with a paragraph of its own (or into the
    paragraph it shared with boxes still there, "in_para"). Returns the
    box's id (a new one when its old id was taken since)."""
    import copy
    box = copy.deepcopy(e["box"])
    segs = lay.setdefault("segments", [])
    ids = [sg.get("id") for sg in segs]
    if box.get("id") in ids:
        box["id"] = _new_id(ids, str(box.get("id"))[:1] or "s")
    sid = box["id"]
    if how:
        box["fixed_by"] = how
    shared = next((x for x in lay.get("paragraphs") or [] if isinstance(e.get("in_para"), list)
                   and x.get("id") == e["in_para"][0] and isinstance(x.get("segs"), list)), None)
    if shared is not None:
        at = ids.index(e["after_box"]) + 1 if e.get("after_box") in ids else len(segs)
        prev = e["in_para"][1]
        shared["segs"].insert(shared["segs"].index(prev) + 1 if prev in shared["segs"] else 0, sid)
        if "para" in box:
            box["para"] = shared.get("id")
        segs.insert(at, box)
        _hold(lay, e, sid)
        return sid
    at = (ids.index(e["after_box"]) + 1 if e.get("after_box") in ids else
          0 if "after_box" in e and e["after_box"] is None else None)
    heads = [i for i, sg in enumerate(segs) if sg.get("role") == "head" and sg.get("bbox")]
    if at is None and heads and box.get("bbox"):
        cx = (box["bbox"][0] + box["bbox"][2]) / 2
        near = min(heads, key=lambda i: abs((segs[i]["bbox"][0] + segs[i]["bbox"][2]) / 2 - cx)
                   + abs(segs[i]["bbox"][1] - box["bbox"][1]))
        at = near + 1
    paras = lay.setdefault("paragraphs", [])
    pids = [x.get("id") for x in paras]
    para, after, stream = e.get("para"), e.get("after_para"), e.get("stream")
    if not isinstance(para, dict):          # dropped before round 13: like the paragraph of the box beside it
        nb = segs[at - 1] if at else None
        like = next((x for x in paras if nb and nb.get("id") in (x.get("segs") or [])), None)
        para = {k: v for k, v in (like or {}).items() if k not in ("segs",)} or {"stream": box.get("stream")}
        after = like.get("id") if like else None
        st = next((x for x in lay.get("streams") or [] if like and like.get("id") in (x.get("paragraphs") or [])), None)
        stream = [st.get("id"), like.get("id")] if st else None
    para = copy.deepcopy(para)
    if para.get("id") in pids or not para.get("id"):
        para["id"] = _new_id(pids, "p")
    para["segs"] = [sid]
    if "para" in box or any("para" in sg for sg in segs):
        box["para"] = para["id"]
    segs.insert(len(segs) if at is None else at, box)
    paras.insert(pids.index(after) + 1 if after in pids else 0 if after is None and pids else len(paras), para)
    for st in lay.get("streams") or []:
        sp = st.get("paragraphs")
        if stream and st.get("id") == stream[0] and isinstance(sp, list):
            sp.insert(sp.index(stream[1]) + 1 if stream[1] in sp else 0 if stream[1] is None else len(sp), para["id"])
    _hold(lay, e, sid)
    return sid


def _put_all(lay: dict, es: list, how: str = BACK_HOW) -> list:
    """Put the boxes of ES back into LAY (_put_back), the last taken out
    first (undone in turn); a box whose neighbour was taken out with it,
    after it. Returns [(entry, its id now)]."""
    put, es = [], list(es)
    while es:
        have = {sg.get("id") for sg in lay.get("segments") or []}
        e = next((e for e in es if e.get("after_box") in have or e.get("after_box") is None), es[0])
        es.remove(e)
        put.append((e, _put_back(lay, e, how)))
    return put


def bring_back(book, which: list, how: str | None = BACK_HOW) -> dict:
    """Put dropped head boxes back on their pages (WHICH: their "n" in
    dropped_boxes, or [page key, box id] pairs), each with a paragraph of
    its own and marked as the person's ("brought back"), so no
    answer drops it again. On a translated page the box is translated as
    it reads (a sign is the same in any language) and the page's picture
    is made again. When no box of a sign is left dropped, the sign is no
    longer dropped on pages read later either. HOW None (undo_drop): the
    boxes come back exactly as they were, unmarked, and no answer is
    changed. Returns {"back": n, "pages": [...]}."""
    from .files import read_json, write_json
    work = book.work
    dp = dropped_path(work)
    try:
        lines = dp.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {"back": 0, "pages": []}
    want_n = {w for w in which if isinstance(w, int)}
    want_p = {(w[0], w[1]) for w in which if isinstance(w, (list, tuple)) and len(w) == 2}
    picked: dict[str, list] = {}
    keep = []
    for n, ln in enumerate(lines):
        try:
            e = json.loads(ln)
            hit = n in want_n or (e["key"], e["box"]["id"]) in want_p
        except (ValueError, KeyError, TypeError):
            hit = False
        if hit:
            picked.setdefault(e["key"], []).append((n, e))
        else:
            keep.append(ln)
    out = {"back": 0, "pages": []}
    done = set()
    for key, es in picked.items():
        lp = work / "layout" / f"{key}.json"
        try:
            lay = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            keep += [lines[n] for n, _ in es]
            continue
        put = _put_all(lay, [e for _, e in es][::-1], how)
        write_json(lp, lay)
        done.update(n for n, _ in picked[key])
        out["back"] += len(put)
        out["pages"].append(key)
        tp, pp = work / "translations" / f"{key}.json", work / "translations" / f"{key}.paras.json"
        tr = read_json(tp, None) if tp.exists() else None
        if isinstance(tr, dict):
            (work / "out" / f"{key}.jpg").unlink(missing_ok=True)
            pid = {x["segs"][0]: x.get("id") for x in lay.get("paragraphs") or [] if len(x.get("segs") or []) == 1}
            for e, sid in put:
                tr[sid] = e["tr"] if how is None and isinstance(e.get("tr"), str) else str(e["box"].get("text", ""))
            write_json(tp, tr)
            paras = read_json(pp, None)
            if isinstance(paras, dict):
                for e, sid in put:
                    if pid.get(sid):
                        paras[pid[sid]] = (e["para_tr"] if how is None and isinstance(e.get("para_tr"), str)
                                           else str(e["box"].get("text", "")))
                write_json(pp, paras)
    if done:
        dp.write_text("".join(x + "\n" for x in keep), encoding="utf-8")
    if done and how:
        signs = {_sign(e["box"].get("text", "")) for es in picked.values() for _, e in es}
        still = {b["sign"] for b in dropped_boxes(book)}
        said = sign_answers(book)
        back = {s: False for s in signs if s and s not in still and said.get(s)}
        if back:
            book.save_info(head_signs={**said, **back})
    return out


def _undo_dir(work: Path) -> Path:
    return Path(work) / "rescan" / "undo"


def _stamp_of(f: Path):
    try:
        st = f.stat()
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return None


UNDO_KEEP = 5         # head answers that can be taken back, the last first
HEAD_INFO = ("head_twins", "head_likes", "head_apart", "head_whole", "head_signs", "head_double")
NOTES = ("rescan/history.jsonl", "rescan/head_dropped.jsonl")
_ACTIVE: list = []    # the _Snap of the answer being applied now: every page it changes is kept first


def _keep(key: str) -> None:
    """Before a page's files change: keep them for the answer's undo (_Snap)."""
    if _ACTIVE:
        _ACTIVE[-1].page(key)


class _Snap:
    """The files of the pages an answer on the running heads changes, kept
    as they were before it (work/rescan/undo/<token>/, the last UNDO_KEEP
    answers), with the lengths of the notes kept in the history and of the
    dropped boxes, the list of pages to rescan, the pages seen and every
    answer given before. undo_answer puts them all back when nothing has
    changed them since. Used as `with _Snap(book, what) as snap:`: every
    page that mend, join, split, drop and into_heading change meanwhile is
    kept (_keep)."""
    NAMES = ("layout/{k}.json", "translations/{k}.json", "translations/{k}.paras.json", "out/{k}.jpg")

    def __init__(self, book, what: str = ""):
        import shutil
        import time
        import uuid
        self.book, self.work = book, Path(book.work)
        root = _undo_dir(self.work)
        for old in ("manifest.json", "rescan.json", "files"):            # one answer kept as before round 15
            x = root / old
            shutil.rmtree(x, ignore_errors=True) if x.is_dir() else x.unlink(missing_ok=True)
        self.token = f"{time.time_ns():x}{uuid.uuid4().hex[:6]}"         # in the order made
        self.d = root / self.token
        (self.d / "files").mkdir(parents=True, exist_ok=True)
        w, rp, sp = self.work, self.work / "rescan.json", seen_path(self.work)
        self.m = {"token": self.token, "what": what, "when": time.strftime("%Y-%m-%dT%H:%M:%S"),
                  "info": {k: book.info.get(k) for k in HEAD_INFO}, "pages": {},
                  "notes": {n: _stamp_of(w / n) for n in NOTES}, "rescan": rp.exists(),
                  "seen": sp.exists()}
        self.m["history"], self.m["dropped"] = ((self.m["notes"][n] or [0])[0] for n in NOTES)
        if rp.exists():
            shutil.copy2(rp, self.d / "rescan.json")
        if sp.exists():
            shutil.copy2(sp, self.d / "head_seen.json")

    def __enter__(self):
        _ACTIVE.append(self)
        return self

    def __exit__(self, *exc):
        _ACTIVE.remove(self)
        if exc[0] is not None:
            import shutil
            shutil.rmtree(self.d, ignore_errors=True)
        return False

    def page(self, key: str) -> None:
        import shutil
        if key in self.m["pages"]:
            return
        had = []
        for n, name in enumerate(self.NAMES):
            f = self.work / name.format(k=key)
            if f.exists():
                shutil.copy2(f, self.d / "files" / f"{key}.{n}")
                had.append(n)
        self.m["pages"][key] = had

    def done(self, what: str | None = None) -> str:
        """Note how the answer left the files (an undo only when they are still so); returns the undo's token."""
        import shutil
        w = self.work
        if what is not None:
            self.m["what"] = what
        self.m["after"] = {name.format(k=k): _stamp_of(w / name.format(k=k)) for k in self.m["pages"] for name in self.NAMES}
        for name in NOTES + ("rescan.json",):
            self.m["after"][name] = _stamp_of(w / name)
        (self.d / "manifest.json").write_text(json.dumps(self.m, ensure_ascii=False), encoding="utf-8")
        for old in [x["token"] for x in undo_list(self.book)][UNDO_KEEP:]:
            shutil.rmtree(_undo_dir(w) / old, ignore_errors=True)
        return self.token


def undo_list(book) -> list[dict]:
    """The head answers that can be taken back, the last first: [{"token",
    "what": what the answer did, as said, "when", "pages": n}]."""
    out = []
    d = _undo_dir(book.work)
    for x in sorted(d.iterdir(), reverse=True) if d.is_dir() else []:
        try:
            m = json.loads((x / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({"token": m.get("token"), "what": m.get("what") or "", "when": m.get("when") or "",
                    "pages": len(m.get("pages") or {})})
    return out


def forget_undo(book) -> None:
    import shutil
    shutil.rmtree(_undo_dir(book.work), ignore_errors=True)


def _undo_exact(book, token: str) -> dict | None:
    """Put back the files kept before the answer of TOKEN (_Snap), when it
    is the last answer kept and no file has changed since. Returns
    {"back", "pages", "exact", "what"} or None."""
    import shutil
    w = Path(book.work)
    kept = undo_list(book)
    if not kept or kept[0]["token"] != token:
        return None
    d = _undo_dir(w) / token
    try:
        m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if any(_stamp_of(w / n) != st for n, st in (m.get("after") or {}).items()):
        return None
    back = 0
    try:
        dp = dropped_path(w)
        back = max(0, len(dp.read_text(encoding="utf-8").splitlines()) - len(
            dp.read_bytes()[:m["dropped"]].decode("utf-8").splitlines())) if dp.exists() else 0
    except (OSError, UnicodeDecodeError):
        pass
    for key, had in m["pages"].items():
        for n, name in enumerate(_Snap.NAMES):
            f = w / name.format(k=key)
            if n in had:
                f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(d / "files" / f"{key}.{n}", f)
            else:
                f.unlink(missing_ok=True)
    notes = m.get("notes") or {NOTES[0]: [m["history"], 0], NOTES[1]: [m["dropped"], 0]}
    for name, st in notes.items():
        f = w / name
        if st is None:
            f.unlink(missing_ok=True)                    # made by the answer
            continue
        size, when = st
        if f.exists():
            with f.open("r+b") as fh:
                fh.truncate(size)
            if when:
                os.utime(f, ns=(when, when))             # as it was: an undo of the answer before is still exact
    if m.get("rescan"):
        shutil.copy2(d / "rescan.json", w / "rescan.json")
    if "seen" in m:
        if m["seen"]:
            shutil.copy2(d / "head_seen.json", seen_path(w))
        else:
            seen_path(w).unlink(missing_ok=True)
    said = m.get("info") if isinstance(m.get("info"), dict) else {"head_signs": m.get("signs")}
    info = {k: v for k, v in book.info.items() if k not in said}
    from .files import write_json
    write_json(book.root / "book.json", {**info, **{k: v for k, v in said.items() if v is not None}})
    shutil.rmtree(d, ignore_errors=True)
    return {"back": back, "pages": sorted(m["pages"]), "exact": True, "what": m.get("what") or ""}


def undo_answer(book, token: str | None = None) -> dict:
    """Take back the last answer on the running heads (TOKEN: that
    answer's, or None for the last one kept): every page it changed, the
    notes and the answers as they were, so the question is asked again.
    Only while nothing has changed those files since; an answer that can
    no longer be taken back is forgotten (and the ones before it).
    Returns as _undo_exact, or {"error": why}."""
    kept = undo_list(book)
    if not kept:
        return {"error": "No answer on the running heads is kept to take back."}
    if token and kept[0]["token"] != token:
        return {"error": "Only the last answer can be taken back; take back the ones after it first."}
    got = _undo_exact(book, kept[0]["token"])
    if got is None:
        forget_undo(book)
        return {"error": "The pages that answer changed have changed since; it can no longer be taken back."}
    return got


def undo_drop(book, undo: dict) -> dict:
    """Undo the answer to "Drop these boxes?" (UNDO: what answer_forms
    returned under "undo": the boxes it dropped, the signs answered and a
    token of the files kept before it). When nothing has changed those
    pages since, every page the answer changed (the boxes dropped, and what
    was settled after the last question) is put back as it was, with the
    notes and answers ("exact"). Else the boxes come back as they were
    (bring_back, unmarked) and the answers for those signs are forgotten.
    Either way the question is asked again. Returns as bring_back."""
    if undo.get("token"):
        got = _undo_exact(book, undo["token"])
        if got is not None:
            return got
        import shutil
        shutil.rmtree(_undo_dir(book.work) / str(undo["token"]), ignore_errors=True)
    places = [list(p) for p in undo.get("places") or []]
    r = bring_back(book, places, how=None) if places else {"back": 0, "pages": []}
    said = sign_answers(book)
    gone = [x for x in undo.get("signs") or [] if x in said]
    if gone:
        book.save_info(head_signs={k: v for k, v in said.items() if k not in gone})
    return r


def said_undo(r: dict) -> str:
    """What undo_drop or undo_answer did, as a sentence for the window."""
    if r.get("error"):
        return r["error"]
    n, p = r.get("back", 0), len(r.get("pages") or [])
    if not n and r.get("exact"):
        return (f"Undone: the answer is taken back" + (f"; {p} page{'' if p == 1 else 's'} as before it" if p else "")
                + ". The question is asked again.")
    return (f"Undone: {n} box{'' if n == 1 else 'es'} put back in the running heads as they were read"
            + (f"; {p} page{'' if p == 1 else 's'} as before the answer" if r.get("exact") else
               f" on {p} page{'' if p == 1 else 's'}") + ". The question on them is asked again.")


def never_drop(book, signs: list[str]) -> list[str]:
    """Boxes of these signs are not dropped from the running heads of the
    pages read later (the person's tick in the dropped-box window); boxes
    dropped already stay dropped until brought back. Returns the signs
    whose answer changed."""
    said = sign_answers(book)
    new = [x for x in signs if x and said.get(x) is not False]
    if new:
        book.save_info(head_signs={**said, **{x: False for x in new}})
    return new


def _new_id(have, letter: str) -> str:
    """An id not among HAVE: the letter and the next number ("s15")."""
    n = max((int(x[1:]) for x in have if isinstance(x, str) and x[:1] == letter and x[1:].isdigit()), default=0)
    return f"{letter}{n + 1}"


def split(book, key: str, seg: str, parts: list[str], how: str, donors: dict[str, str] | None = None,
          cut: int | None = None) -> str:
    """The head box SEG of a page reads two heads, PARTS (the first as
    one reads, then the second): it becomes two boxes, cut at the x CUT
    (find_double: where the space between the two stands on a page near
    by), or, without it, where the first head ends by the letters of each.
    The first keeps the box's id, the second gets a new id and a paragraph
    of its own after the first's. A page not yet translated: "mended". A
    translated page is split only when both heads are translated elsewhere
    in the book (DONORS): "translated"; else nothing changes: "kept".
    Noted in history.jsonl with "split", so an older fix of the whole box
    is not put back into a half. KeyError: no such box."""
    import copy
    import time
    from . import jobs
    from .files import read_json, write_json
    work = book.work
    _keep(key)
    lp = work / "layout" / f"{key}.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    at = next((i for i, sg in enumerate(lay["segments"]) if sg.get("id") == seg), None)
    if at is None:
        raise KeyError(f"no such box on {key}: {seg!r}")
    first = lay["segments"][at]
    a, b = (" ".join(t.split()) for t in parts)
    tp, pp = work / "translations" / f"{key}.json", work / "translations" / f"{key}.paras.json"
    tr = read_json(tp, None) if tp.exists() else None
    ta, tb = (donors or {}).get(_norm(a)), (donors or {}).get(_norm(b))
    if isinstance(tr, dict) and (tr.get("_partial") or not ta or not tb):
        return "kept"
    x0, y0, x1, y1 = first["bbox"]
    la, lb = len(a.replace(" ", "")), len(b.replace(" ", ""))
    w, gap = x1 - x0, max(2, (y1 - y0) // 4)
    share = (la + 0.5) / (la + lb + 1)
    if cut is not None and not x0 + gap < cut < x1 - gap:
        cut = None
    if lay.get("direction", "rtl") != "ltr":
        cut = int(round(x1 - share * w)) if cut is None else cut
        ba, bb = [min(x1 - 1, cut + gap // 2), y0, x1, y1], [x0, y0, max(x0 + 1, cut - gap // 2), y1]
    else:
        cut = int(round(x0 + share * w)) if cut is None else cut
        ba, bb = [x0, y0, max(x0 + 1, cut - gap // 2), y1], [min(x1 - 1, cut + gap // 2), y0, x1, y1]
    old = str(first.get("ocr_text", first.get("text", "")))
    line = {k: v for k, v in ((first.get("lines") or [{}])[0]).items() if k in ("conf", "body")}
    second = copy.deepcopy(first)
    new_id = _new_id([sg.get("id") for sg in lay["segments"]], str(seg)[:1] or "s")
    for sg, text, box in ((first, a, ba), (second, b, bb)):
        sg.update(ocr_text=old, text=text, fixed_by=how, bbox=box,
                  lines=[{**line, "bbox": list(box), "text": text, "height": box[3] - box[1]}])
    second.update(id=new_id, split_from=seg)
    second.pop("joined", None)
    lay["segments"].insert(at + 1, second)
    new_para = None
    for n, para in enumerate(lay.get("paragraphs") or []):
        if seg not in (para.get("segs") or []):
            continue
        if para["segs"] == [seg]:                # a paragraph of its own: the second head gets one too
            new_para = {**copy.deepcopy(para), "segs": [new_id],
                        "id": _new_id([x.get("id") for x in lay["paragraphs"]], str(para.get("id"))[:1] or "p")}
            lay["paragraphs"].insert(n + 1, new_para)
            second["para"] = new_para["id"]
            for st in lay.get("streams") or []:
                if isinstance(st.get("paragraphs"), list) and para.get("id") in st["paragraphs"]:
                    st["paragraphs"].insert(st["paragraphs"].index(para["id"]) + 1, new_para["id"])
        else:
            para["segs"].insert(para["segs"].index(seg) + 1, new_id)
        break
    for el in lay.get("elements") or []:
        if isinstance(el, dict) and isinstance(el.get("holds"), list) and seg in el["holds"]:
            el["holds"].insert(el["holds"].index(seg) + 1, new_id)
    write_json(lp, lay)
    hp = jobs.history_path(work)
    hp.parent.mkdir(parents=True, exist_ok=True)
    with hp.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "key": key, "seg": seg, "bbox": [x0, y0, x1, y1],
                            "old": old, "new": f"{a} | {b}", "how": how, "page": jobs._page_stamp(book, key),
                            "rule": DOUBLE_RULE, "split": [new_id]}, ensure_ascii=False) + "\n")
    (work / "out" / f"{key}.jpg").unlink(missing_ok=True)
    if not isinstance(tr, dict):
        return "mended"
    tr[seg], tr[new_id] = ta, tb
    write_json(tp, tr)
    paras = read_json(pp, None)
    if isinstance(paras, dict) and new_para is not None:
        for para in lay["paragraphs"]:
            if para.get("segs") == [seg] and para.get("id") in paras:
                paras[para["id"]] = ta
                paras[new_para["id"]] = tb
                write_json(pp, paras)
    return "translated"


def join(book, key: str, segs: list[str], text: str, how: str, donors: dict[str, str] | None = None,
         rule: str = WHOLE_RULE) -> str:
    """The head boxes SEGS of a page (pieces of one head, in reading
    order) become one box that reads TEXT: the first box grows round the
    others, which leave the layout with their paragraphs. A page not yet
    translated: "mended". A translated page keeps its translation; the
    head's is taken from DONORS where the same head is translated
    elsewhere ("translated"), else the pieces' translations are put
    together ("kept"); the page's picture is made again (a box is gone).
    Noted in history.jsonl with "joined": not put back box by box after a
    re-read (apply_answers joins the pieces again). KeyError: no such box."""
    import time
    from . import jobs
    from .files import read_json, write_json
    work = book.work
    _keep(key)
    lp = work / "layout" / f"{key}.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    by = {sg.get("id"): sg for sg in lay["segments"]}
    parts = [by[i] for i in segs]
    first, gone = parts[0], {sg["id"] for sg in parts[1:]}
    if not gone:
        raise KeyError(f"one box is not pieces: {segs!r}")
    text = " ".join(text.split())
    import copy
    order = [sg.get("id") for sg in lay["segments"]]
    was = {"boxes": [copy.deepcopy(sg) for sg in parts],
           "where": {i: _place_of(lay, i, gone) for i in sorted(gone, key=order.index)}}
    tp, pp = work / "translations" / f"{key}.json", work / "translations" / f"{key}.paras.json"
    tr0, paras0 = read_json(tp, None) if tp.exists() else None, read_json(pp, None) if pp.exists() else None
    if isinstance(tr0, dict):
        was["tr"] = {i: tr0[i] for i in segs if isinstance(tr0.get(i), str)}
    if isinstance(paras0, dict):
        pids = {x.get("id") for x in lay.get("paragraphs") or [] if set(x.get("segs") or []) & set(segs)}
        was["paras"] = {i: paras0[i] for i in pids if isinstance(paras0.get(i), str)}
    bb = [min(sg["bbox"][0] for sg in parts), min(sg["bbox"][1] for sg in parts),
          max(sg["bbox"][2] for sg in parts), max(sg["bbox"][3] for sg in parts)]
    old = " ".join(str(sg.get("ocr_text", sg.get("text", ""))) for sg in parts)
    line = {k: v for k, v in ((first.get("lines") or [{}])[0]).items() if k in ("conf", "body")}
    first.update(ocr_text=old, text=text, fixed_by=how, bbox=bb, joined=sorted(gone),
                 lines=[{**line, "bbox": list(bb), "text": text, "height": bb[3] - bb[1]}])
    left = _take_out(lay, gone)
    write_json(lp, lay)
    hp = jobs.history_path(work)
    hp.parent.mkdir(parents=True, exist_ok=True)
    with hp.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "key": key, "seg": first["id"], "bbox": bb,
                            "old": old, "new": text, "how": how, "page": jobs._page_stamp(book, key),
                            "rule": rule, "joined": sorted(gone), "was": was}, ensure_ascii=False) + "\n")
    (work / "out" / f"{key}.jpg").unlink(missing_ok=True)
    tr = read_json(tp, None) if tp.exists() else None
    if not isinstance(tr, dict):
        return "mended"
    if tr.get("_partial"):
        return "kept"
    new = (donors or {}).get(_norm(text))
    what = "translated" if new else "kept"
    new = new or " ".join(tr[i].strip() for i in segs if isinstance(tr.get(i), str) and tr[i].strip())
    for i in gone:
        tr.pop(i, None)
    if new:
        tr[first["id"]] = new
    write_json(tp, tr)
    paras = read_json(pp, None)
    if isinstance(paras, dict):
        for pid in left:
            paras.pop(pid, None)
        for para in lay.get("paragraphs") or []:
            if para.get("segs") == [first["id"]] and new and para.get("id") in paras:
                paras[para["id"]] = new
        write_json(pp, paras)
    return what


SPLIT_HOW = "split back"
JOIN_RULES = (DASH_RULE, WHOLE_RULE)


def apart_path(work: Path) -> Path:
    return Path(work) / "rescan" / "head_apart.json"


def kept_apart(work: Path) -> dict[str, list]:
    """Places the person split back after a join (unjoin): {page key:
    [box of the joined line, ...]}. No join is made there again, also
    after the page is read again."""
    try:
        d = json.loads(apart_path(work).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _is_apart(apart: dict, key: str, bb) -> bool:
    from .gold import _iou
    return any(_iou(bb, x) >= 0.5 for x in apart.get(key) or [])


def join_note(book, key: str, seg: str) -> dict | None:
    """The last note of a join that box SEG of page KEY stands for (join
    or into_heading, rules head-dash and head-whole) when it can be undone
    (the boxes were kept: made by this version or later) and the box still
    reads what the join made; else None."""
    from . import gold
    stack: list = []                 # a box joined twice (the second join took in one more piece): undone in turn
    for h in gold.notes(book.work):
        if h.get("key") != key or h.get("seg") != seg:
            continue
        if h.get("how") == SPLIT_HOW:
            if stack:
                stack.pop()
        elif h.get("rule") in JOIN_RULES and isinstance(h.get("was"), dict):
            stack.append(h)
        elif h.get("joined") or h.get("rule") in JOIN_RULES:
            stack.append(None)       # a join made before its boxes were kept
    last = stack[-1] if stack else None
    if last is None:
        return None
    try:
        lay = json.loads((book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    sg = next((x for x in lay.get("segments") or [] if x.get("id") == seg), None)
    if sg is None or _norm(sg.get("text", "")) != _norm(last.get("new", "")):
        return None
    return last


def unjoin(book, key: str, seg: str) -> str:
    """The person says a join was wrong (Readers' record, Check 10): the
    line is split back into the boxes it was made of, as they read before
    (a dash taken into a heading goes back to a box of its own among the
    heads), marked "split back" so no answer joins them again, and the
    place is kept apart (head_apart.json) also after a re-read. A
    translated page gets the pieces' translations back. The person's
    "wrong" counts in the rule's record. Returns "split" (or "changed":
    the box no longer reads what the join made)."""
    import copy
    import time
    from . import jobs
    from .files import read_json, write_json
    h = join_note(book, key, seg)
    if h is None:
        return "changed"
    work, was = book.work, h["was"]
    lp = work / "layout" / f"{key}.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    if "boxes" in was:                       # join: the first box as it was, the others put back
        first = copy.deepcopy(was["boxes"][0])
        first["fixed_by"] = SPLIT_HOW
        lay["segments"] = [first if sg.get("id") == seg else sg for sg in lay["segments"]]
        by = {b.get("id"): b for b in was["boxes"][1:]}
        es = [{"box": by[i], **place} for i, place in (was.get("where") or {}).items() if i in by]
        put = _put_all(lay, es[::-1], SPLIT_HOW)
        ids = [seg] + [sid for _, sid in sorted(put, key=lambda p: [b.get("id") for b in was["boxes"]]
                                                .index(p[0]["box"].get("id")))]
        texts = [str(b.get("text", "")) for b in was["boxes"]]
    else:                                    # into_heading: the dash back in a box of its own
        _take_out(lay, {seg})
        sid = _put_back(lay, {**was, "box": was["box"]}, SPLIT_HOW)
        ids, texts = [sid], [str(was["box"].get("text", ""))]
    write_json(lp, lay)
    tp, pp = work / "translations" / f"{key}.json", work / "translations" / f"{key}.paras.json"
    tr = read_json(tp, None) if tp.exists() else None
    if isinstance(tr, dict) and "boxes" in was:
        for b, sid in zip(was["boxes"], ids):
            t = (was.get("tr") or {}).get(b.get("id"))
            tr[sid] = t if isinstance(t, str) else str(b.get("text", ""))
        write_json(tp, tr)
        paras = read_json(pp, None)
        if isinstance(paras, dict):
            for para in lay.get("paragraphs") or []:
                if para.get("id") in (was.get("paras") or {}) and set(para.get("segs") or []) & set(ids):
                    paras[para["id"]] = was["paras"][para["id"]]
                elif len(para.get("segs") or []) == 1 and para["segs"][0] in ids[1:]:
                    paras[para.get("id")] = tr.get(para["segs"][0], "")
            write_json(pp, paras)
    elif isinstance(tr, dict):              # a dash is the same in any language
        tr[ids[0]] = texts[0]
        write_json(tp, tr)
        paras = read_json(pp, None)
        pid = next((x.get("id") for x in lay.get("paragraphs") or [] if x.get("segs") == ids), None)
        if isinstance(paras, dict) and pid:
            paras[pid] = texts[0]
            write_json(pp, paras)
    (work / "out" / f"{key}.jpg").unlink(missing_ok=True)
    ap = apart_path(work)
    apart = kept_apart(work)
    apart.setdefault(key, []).append(list(h["bbox"]))
    ap.parent.mkdir(parents=True, exist_ok=True)
    ap.write_text(json.dumps(apart, ensure_ascii=False), encoding="utf-8")
    hp = jobs.history_path(work)
    with hp.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "key": key, "seg": seg,
                            "bbox": list(h["bbox"]), "old": h.get("old", ""), "new": " | ".join(texts),
                            "how": SPLIT_HOW, "page": jobs._page_stamp(book, key), "rule": h.get("rule"),
                            "split": ids, "wrong": True}, ensure_ascii=False) + "\n")
    return "split"


def _apply_whole(book, forms: list[dict], head: str) -> dict:
    """Put HEAD whole at the places of FORMS (find_whole): pieces are
    joined, a part gets the whole text. When a box that leaves the layout
    is on the list of pages to rescan, it is taken off the list."""
    out = {"mended": 0, "translated": 0, "kept": 0, "pages": []}
    donors, left = None, set()
    for f in forms:
        for key, segs, _ in f["places"]:
            if donors is None:
                donors = translated_heads(book.work)
            try:
                if len(segs) > 1:
                    what = join(book, key, segs, head, f"typed, as on {key}", donors)
                    left.update((key, x) for x in segs[1:])
                else:
                    what = mend(book, key, segs[0], head, f"typed, as on {key}", donors, {"rule": WHOLE_RULE})
            except (KeyError, OSError, ValueError, StopIteration):
                continue
            out[what] += 1
            if key not in out["pages"]:
                out["pages"].append(key)
    _off_list(book, left)
    return out


def _off_list(book, left: set) -> None:
    """Boxes that left their layouts (LEFT: (page key, box id)) are no
    spots or words to ask about: off the list of pages to rescan, without
    checking the whole book again."""
    rp = book.work / "rescan.json"
    if not left or not rp.exists():
        return
    from .files import read_json, write_json
    rep = read_json(rp, None)
    there = lambda e: isinstance(e, dict) and ((e.get("where") or {}).get("key"), e.get("seg")) in left  # noqa: E731
    if isinstance(rep, dict):
        n = len(rep.get("rescan") or []) + len(rep.get("unclear_words") or [])
        for k in ("rescan", "unclear_words"):
            if isinstance(rep.get(k), list):
                rep[k] = [e for e in rep[k] if not there(e)]
        if len(rep.get("rescan") or []) + len(rep.get("unclear_words") or []) != n:
            write_json(rp, rep)


def _apply_signs(book, forms: list[dict], snap: "_Snap | None" = None) -> dict:
    """Drop the boxes at the places of FORMS (find_signs). SNAP: the pages
    are kept as they were first (undo_drop)."""
    out = {"mended": 0, "translated": 0, "kept": 0, "pages": []}
    left = set()
    for f in forms:
        for key, segs, _ in f["places"]:
            if snap is not None:
                snap.page(key)
            try:
                what = drop(book, key, segs)
            except (KeyError, OSError, ValueError):
                continue
            left.update((key, x) for x in segs)
            out[what] += len(segs)
            if key not in out["pages"]:
                out["pages"].append(key)
    _off_list(book, left)
    out["dropped"] = sorted([k, x] for k, x in left)
    return out


def _apply_double(book, forms: list[dict]) -> dict:
    """Split the boxes at the places of FORMS (find_double) into their two heads."""
    out = {"mended": 0, "translated": 0, "kept": 0, "pages": []}
    donors = None
    for f in forms:
        for key, segs, *more in f["places"]:
            if donors is None:
                donors = translated_heads(book.work)
            try:
                what = split(book, key, segs[0], f["heads"], f"typed, as on {key}", donors,
                             more[1] if len(more) > 1 else None)
            except (KeyError, OSError, ValueError):
                continue
            out[what] += 1
            if key not in out["pages"]:
                out["pages"].append(key)
    return out


def answer_forms(book, q: dict, yes: list[str] | None = None, no: list[str] | None = None) -> dict:
    """The person's answer for a question with forms (an entry of twins()
    with "kind": "whole", "double" or "signs"): YES: the ids of the forms
    to mend (None: every form), NO: the ids of the forms to leave (not
    asked again). Whole: the head is put whole; double: the box is split
    in two; signs: the boxes are dropped. The answer is kept for the pages
    read later. Returns as answer()."""
    kind = q.get("kind")
    if kind == "whole":
        return answer_whole(book, q, yes, no)
    if kind not in ("signs", "double"):
        raise ValueError(f"not a question with forms: {kind!r}")
    ids = [f["id"] for f in q["forms"]]
    no = [i for i in (no or []) if i in ids]
    yes = [i for i in (ids if yes is None else yes) if i in ids and i not in no]
    name, kept = ("head_signs", sign_answers(book)) if kind == "signs" else ("head_double", double_answers(book))
    with _Snap(book) as snap:
        book.save_info(**{name: {**kept, **{i: True for i in yes}, **{i: False for i in no}}})
        forms = [f for f in q["forms"] if f["id"] in yes]
        r = _apply_signs(book, forms, snap) if kind == "signs" else _apply_double(book, forms)
        note_seen(book)
        r = _rest_after(book, r, snap)
    r["undo"] = {"token": snap.done(_said_forms(q, r, yes))}            # undo_answer
    if kind == "signs":
        r["undo"].update(places=r.pop("dropped", []), signs=yes + no)    # undo_drop
    return r


def known_likes(book, later: set, scan: list | None = None) -> dict[str, str]:
    """{a reading: the head word it is}, for the readings like a head word
    (find: "like") that stand only on the pages LATER, where the head word
    is one the person has answered for before (they said it is printed,
    for a twin or for readings like it): the question "is it printed here
    too?" was answered for this word once."""
    said = {w for w in list(answers(book).values()) + list((book.info.get("head_likes") or {}).values())
            if isinstance(w, str) and w}
    out = {}
    for t in _twins(book, scan if scan is not None else _scan(book.work)):
        if len(t["words"]) == 1 and t["words"][0] in said:
            out.update({w: t["words"][0] for w in t["like"] if set(t["keys"][w]) <= later})
    return out


def apply_known(book, later: set) -> dict:
    """Mend heads of the pages LATER without asking: the readings like a
    head word the person answered for before (known_likes), then the
    heads find_known takes for a known head misread. Each is noted as
    "auto: known head" with the rule "head-known", so it is listed with
    what was settled without asking (gold.settled: "Check 10") and put
    back after a re-read. Not done when the book's record turned the rule
    off. Returns as answer()."""
    from . import gold
    out = {"mended": 0, "translated": 0, "kept": 0, "pages": []}
    if not later or KNOWN_RULE in gold.book_policy(book)["off"]:
        return out
    donors = None
    to = known_likes(book, later)
    todo = [(key, sg["id"], _swap(sg["text"], to)) for key, _, sg in _heads(book.work)
            if key in later and _ours(sg)] if to else []
    for n in (0, 1):
        for key, seg, head, *_ in todo:
            if head is None:
                continue
            if donors is None:
                donors = translated_heads(book.work)
            try:
                what = mend(book, key, seg, head, KNOWN_HOW, donors, {"rule": KNOWN_RULE})
            except (KeyError, OSError, ValueError, StopIteration):
                continue
            out[what] += 1
            if key not in out["pages"]:
                out["pages"].append(key)
        todo = find_known(book.work, later, keep=kept_words(book)) if not n else []
    return out


def answer_whole(book, whole: dict, yes: list[str] | None = None, no: list[str] | None = None) -> dict:
    """The person's answer for a head in pieces (an entry of twins() with
    "kind": "whole"): YES: the ids of the forms where the head is printed
    whole (None: every form; the pieces are joined, a part gets the whole
    text), NO: the ids of the forms to leave as they are (not asked
    again). Returns as answer()."""
    ids = [f["id"] for f in whole["forms"]]
    no = [i for i in (no or []) if i in ids]
    yes = [i for i in (ids if yes is None else yes) if i in ids and i not in no]
    with _Snap(book) as snap:
        book.save_info(head_whole={**whole_answers(book), **{i: True for i in yes}, **{i: False for i in no}})
        r = _apply_whole(book, [f for f in whole["forms"] if f["id"] in yes], whole["head"])
        note_seen(book)
        r = _rest_after(book, r)
    r["undo"] = {"token": snap.done(_said_forms(whole, r, yes))}
    return r


def _apply(book, to: dict[str, str], shown: str) -> dict:
    """Mend every head that has a word TO names. Heads the person typed
    themselves are left as typed."""
    out = {"mended": 0, "translated": 0, "kept": 0, "pages": []}
    donors = None
    todo = [(key, sg["id"], _swap(sg["text"], to)) for key, _, sg in _heads(book.work) if _ours(sg)]
    for key, seg, text in todo:
        if text is None:
            continue
        if donors is None:
            donors = translated_heads(book.work)
        try:
            what = mend(book, key, seg, text, f"typed, as on {shown or key}", donors)
        except (KeyError, OSError, ValueError, StopIteration):
            continue
        out[what] += 1
        if key not in out["pages"]:
            out["pages"].append(key)
    return out


def answer(book, twin: dict, printed: str | None, like: list[str] | None = None,
           apart: list[str] | None = None) -> dict:
    """The person's answer for a twin: PRINTED is one of its words (every
    head with one of the others is mended), or None/"" for "more than one
    is printed" (nothing changes; not asked again). LIKE: the readings of
    twin["like"] that are the printed word misread (mended with the
    others; needs PRINTED). APART: the readings of twin["like"] that are
    heads of their own (left, and not offered again). Returns {"mended":
    heads on pages not yet translated, "translated": heads on translated
    pages that got a translation from the same head elsewhere, "kept":
    heads on translated pages whose translation stays, "pages": [...]}."""
    printed = printed or ""
    if twin.get("kind") == "whole":
        raise ValueError("a head in pieces: see answer_whole")
    if printed and printed not in twin["words"]:
        raise ValueError(f"{printed!r} is not one of {twin['words']!r}")
    offered = twin.get("like") or []
    apart = [w for w in apart or [] if w in offered]
    like = [w for w in like or [] if w in offered and w not in apart] if printed else []
    info = {}
    if len(twin["words"]) > 1:
        info["head_twins"] = {**answers(book), twin["id"]: printed}
    if like:
        kept = book.info.get("head_likes")
        info["head_likes"] = {**(kept if isinstance(kept, dict) else {}), **{w: printed for w in like}}
    if apart:
        info["head_apart"] = sorted(apart_words(book) | set(apart))
    with _Snap(book) as snap:
        if info:
            book.save_info(**info)
        note_seen(book)
        to = {w: printed for w in [*twin["words"], *like] if w != printed} if printed else {}
        shown = next((s[0] for s in (twin.get("show") or {}).get(printed) or []), "")
        r = _rest_after(book, _apply(book, to, shown) if to else {"mended": 0, "translated": 0, "kept": 0, "pages": []})
    r["undo"] = {"token": snap.done(_said(r, printed) if printed or len(twin["words"]) > 1 else
                                    "Noted: they are other heads.")}
    return r


def settle_rest(book, snap: "_Snap | None" = None) -> dict:
    """Once the person has answered the last question on the heads, what
    is left is settled without asking, on every page: a dash between two
    pieces of a head (find_dashes) is joined with them into one box ("auto:
    dash in a head", rule "head-dash"), and a head a letter or two from a
    head the book has all through (find_known, the known heads counted on
    every page) is mended ("auto: known head", rule "head-known"). Both are
    listed with what was settled without asking (Readers' record, "Check
    10") and put back after a re-read; the book's record can turn either
    rule off. Returns as answer(), with "dashes" and "known": how many."""
    from . import gold
    out = {"mended": 0, "translated": 0, "kept": 0, "pages": [], "dashes": 0, "known": 0}
    if not has_answers(book):
        return out
    off = set(gold.book_policy(book)["off"])
    donors = None
    todo = []
    if DASH_RULE not in off:
        todo = find_dashes(book.work)
    for key, ids, text, role in todo:
        donors = translated_heads(book.work) if donors is None else donors
        try:
            if snap is not None:
                snap.page(key)
            what = (join(book, key, ids, text, DASH_HOW, donors, DASH_RULE) if role == "head" else
                    into_heading(book, key, ids))
        except (KeyError, OSError, ValueError, StopIteration):
            continue
        if what == "kept" and role != "head":
            continue
        out[what] += 1
        out["dashes"] += 1
        if key not in out["pages"]:
            out["pages"].append(key)
    if KNOWN_RULE not in off:
        d = Path(book.work) / "layout"
        allp = {lp.stem for lp in d.glob("*.json")} if d.is_dir() else set()
        for key, seg, head, _ in find_known(book.work, allp, known_from=allp, keep=kept_words(book)):
            donors = translated_heads(book.work) if donors is None else donors
            try:
                if snap is not None:
                    snap.page(key)
                what = mend(book, key, seg, head, KNOWN_HOW, donors, {"rule": KNOWN_RULE})
            except (KeyError, OSError, ValueError, StopIteration):
                continue
            out[what] += 1
            out["known"] += 1
            if key not in out["pages"]:
                out["pages"].append(key)
    return out


def _rest_after(book, r: dict, snap: "_Snap | None" = None) -> dict:
    """After an answer: when no question on the heads is left, settle_rest
    (its result in r["rest"])."""
    if twins(book):
        return r
    r["rest"] = settle_rest(book, snap)
    return r


def said_rest(r: dict) -> str:
    """What settle_rest did after an answer, as a sentence (or "")."""
    rest = r.get("rest") or {}
    parts = []
    if rest.get("dashes"):
        parts.append(f"{rest['dashes']} dash{'' if rest['dashes'] == 1 else 'es'} between two pieces of a head "
                     "joined with them into one line")
    if rest.get("known"):
        parts.append(f"{rest['known']} head{'' if rest['known'] == 1 else 's'} a letter or two from a head of the "
                     "book mended")
    return (" No question on the running heads is left. Without asking: " + "; ".join(parts)
            + " (Book → Readers' record → Check 10 shows them).") if parts else ""


def apply_answers(book) -> dict:
    """The answers given before, on the pages read since: every head that
    still has a word the person said is not printed, then the heads in
    pieces of the forms the person said are printed whole. Returns as
    answer()."""
    gone = gone_words(book)
    out = _apply(book, gone, "") if gone else {"mended": 0, "translated": 0, "kept": 0, "pages": []}

    def add(r):
        for k in ("mended", "translated", "kept"):
            out[k] += r[k]
        out["pages"] += [k for k in r["pages"] if k not in out["pages"]]
    later = later_pages(book)
    if later is None:
        note_seen(book)                          # answers of an older version: the pages of today were all seen
    elif later:
        r = apply_known(book, later)
        out["known"] = r["mended"] + r["translated"] + r["kept"]
        add(r)
    said = whole_answers(book)
    yes = {i for i, v in said.items() if v}
    for w in find_whole(book.work) if yes else []:
        add(_apply_whole(book, [f for f in w["forms"] if f["id"] in yes], w["head"]))
    yes = {i for i, v in double_answers(book).items() if v}
    w = find_double(book.work) if yes else None
    if w:
        add(_apply_double(book, [f for f in w["forms"] if f["id"] in yes]))
    yes = {i for i, v in sign_answers(book).items() if v}
    # a whole head misread as one sign that is not answered yet is asked about as a head, not dropped
    skip = {(pl[0], x) for w in (find_whole(book.work) if yes else []) for f in w["forms"]
            if f["how"] == "sign" and f["id"] not in said for pl in f["places"] for x in pl[1]}
    w = find_signs(book.work, skip=skip) if yes else None
    if w:
        add(_apply_signs(book, [f for f in w["forms"] if f["id"] in yes]))
    if has_answers(book) and not twins(book):
        rest = settle_rest(book)              # no question left: what is left is settled on every page
        if rest["pages"]:
            out["known"] = out.get("known", 0) + rest["known"]
            add(rest)
    if out["pages"]:
        print(f"running heads: {len(out['pages'])} more mended by your earlier answer"
              + (f" ({out['known']} of them a letter or two from a head of the book: see Readers' record)"
                 if out.get("known") else ""), flush=True)
    return out


def said_forms(q: dict, r: dict, yes: list) -> str:
    """What answer_forms() did, as a sentence for the window."""
    return _said_forms(q, r, yes) + said_rest(r)


def _said_forms(q: dict, r: dict, yes: list) -> str:
    n = r["mended"] + r["translated"] + r["kept"]
    if q.get("kind") == "whole":
        return _said(r, q["head"]) if yes else "Left as they are. Not asked again."
    if not yes:
        return "Left as they are. Not asked again."
    if q.get("kind") == "signs":
        return (f"{n} box{'' if n == 1 else 'es'} of one sign dropped from the running heads of {_n(len(r['pages']))}. "
                "The same is done on pages read later." if n else "No box needed dropping.")
    s = (f"The box is split into its two heads on {_n(r['mended'] + r['translated'])}."
         if r["mended"] + r["translated"] else "No box was split.")
    if r["kept"]:
        s += (f" {_n(r['kept'], 'translated page')} left as {'it is' if r['kept'] == 1 else 'they are'}: the two heads "
              "are not translated elsewhere in the book yet.")
    return s


def said(r: dict, printed: str) -> str:
    """What answer() did, as a sentence for the window."""
    return _said(r, printed) + said_rest(r)


def _said(r: dict, printed: str) -> str:
    n = r["mended"] + r["translated"] + r["kept"]
    if not n:
        return "Noted: more than one is printed. Not asked again." if not printed else "No head needed mending."
    s = f"“{printed}” put into the running head of {len(r['pages'])} page{'' if len(r['pages']) == 1 else 's'}."
    if r["translated"]:
        s += (f" {r['translated']} translated page{'' if r['translated'] == 1 else 's'} got the head's translation "
              "from the same head elsewhere in the book.")
    if r["kept"]:
        s += (f" {r['kept']} translated page{'' if r['kept'] == 1 else 's'} keep the head's translation as it was.")
    return s
