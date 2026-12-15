"""A book read by an older version of the engine, brought up to date.

sefer_ocr.refresh repairs a work folder from its stored layouts, without
reading any page again: note numbers joined to their notes, notes moved to
the footnotes, stray note numbers put back, gershayim read as a maqaf
(כמ־ש), language tags, the paragraphs that run on to the next page, and a
doubt score for each stored word. The app's part is here:

* preview(book): what would change, nothing written (the summary the
  person sees first);
* apply(book): a small copy of the book is kept first (backup.auto_copy),
  then the update. Pages already translated follow the app's rules for a
  changed text:
  - a paragraph whose words changed keeps its translation and is listed
    under "Paragraphs to look at" (and can be translated again alone);
  - a page whose paragraphs changed (boxes moved to the footnotes, a
    paragraph more or less) is translated again as a whole: its
    translation moves to work/audit/earlier/, as for any page translated
    again;
* offer(book): should the app offer the update? Looked at once per engine
  version, and asked once: a "Not now" is remembered for exactly these
  changes, so a newer engine that would change something else is offered
  again.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

REASON = "the text changed after this paragraph was translated (book update)"
_PARTS = ("refresh", "doubt", "elements", "flow", "language", "marks", "quotes")


def engine_stamp() -> str:
    """Changes when the installed engine's update code does."""
    import sefer_ocr
    root = Path(sefer_ocr.__file__).parent
    size = 0
    for name in _PARTS:
        try:
            size += (root / f"{name}.py").stat().st_size
        except OSError:
            pass
    return f"{getattr(sefer_ocr, '__version__', '')}:{size}"


def layout_stamp(work: Path) -> list:
    """[how many layouts, the newest one's time]: cheap to take, and
    different after any page was read again or changed."""
    n = newest = 0
    d = Path(work) / "layout"
    if d.is_dir():
        for p in d.glob("*.json"):
            try:
                newest = max(newest, p.stat().st_mtime_ns)
                n += 1
            except OSError:
                pass
    return [n, newest]


def _source(book) -> str | None:
    from . import jobs
    try:
        return jobs.languages(book)[0]
    except Exception:  # noqa: BLE001 - the engine then finds the language from the pages
        return None


def _digest(rep: dict) -> str:
    what = {k: v for k, v in sorted(rep["by_page"].items())}
    blob = json.dumps([what, rep["links_added"], rep["links_removed"]], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def _translated(book) -> set[str]:
    from .translate import is_done
    d = book.work / "translations"
    if not d.is_dir():
        return set()
    return {p.stem for p in d.glob("*.json") if not p.stem.endswith(".paras") and is_done(book.work, p.stem)}


def _n(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def lines(rep: dict, text_pages: int = 0, again_pages: int = 0, done: bool = False) -> list[str]:
    """The report in plain sentences. done: after the update (what was
    done), else before it (what it would do)."""
    if not rep["changed"] and not (rep["links"] and (rep["links_added"] or rep["links_removed"])) \
            and not rep["by_page"]:
        return ["This book is up to date."]
    if rep["changed"]:
        out = [f"{_n(len(rep['changed']), 'page')} of {rep['pages']} {'updated' if done else 'can be updated'}. "
               "No page is read again, and what you typed or fixed stays."]
    else:
        out = ["The pages are up to date; only the book's lists are made again."]
    for key, text in (("quotes", "{n} abbreviation{s} with quote marks put right (read as a hyphen before)"),
                      ("joined", "{n} note number{s} joined to {its} note{s}"),
                      ("moved", "{n} box{es} moved to the footnotes"),
                      ("stray", "{n} stray note number{s} put back into the text"),
                      ("doubt", "{n} word{s} scored for how sure the reading is (for the unclear-words list)"),
                      ("language", "{n} page{s} tagged with {its} language{s}")):
        n = rep.get(key) or 0
        if n:
            out.append(text.format(n=n, s="" if n == 1 else "s", es="" if n == 1 else "es",
                                   its="its" if n == 1 else "their"))
    if rep["links"] and (rep["links_added"] or rep["links_removed"]):
        out.append(f"Paragraphs that run on to the next page: {rep['links'][0]} before, {rep['links'][1]} after")
    if text_pages:
        out.append(f"{_n(text_pages, 'translated page')}: some words change. "
                   + ("The paragraphs are" if done else "Their paragraphs will be")
                   + " listed under “Paragraphs to look at”; the translation stays.")
    if again_pages:
        out.append(f"{_n(again_pages, 'translated page')}: the paragraphs themselves change. "
                   + ("Translate makes them again" if done else "They will be translated again")
                   + "; the earlier translation is kept.")
    if rep["skipped"]:
        out.append(f"{_n(len(rep['skipped']), 'page')} left as {'it is' if len(rep['skipped']) == 1 else 'they are'} "
                   "(not read, or read by a much older version).")
    return out


def preview(book) -> dict:
    """What the update would change; nothing is written. The engine's
    report with "lines" (plain sentences), "digest" (a name for exactly
    these changes), "needed", and the translated pages it touches:
    "text_pages" (words change) and "again_pages" (boxes move)."""
    from sefer_ocr import refresh as R
    rep = R.refresh(book.work, write=False, source=_source(book))
    done = _translated(book)
    text_pages, again_pages = [], []
    for key, what in rep["by_page"].items():
        if key not in done:
            continue
        if what.get("moved") or what.get("stray", 0) > what.get("unmarked", 0):
            again_pages.append(key)
        elif what.get("quotes"):
            text_pages.append(key)
    rep["text_pages"], rep["again_pages"] = sorted(text_pages), sorted(again_pages)
    rep["needed"] = bool(rep["changed"] or rep["links_added"] or rep["links_removed"] or rep["by_page"])
    rep["digest"] = _digest(rep)
    rep["lines"] = lines(rep, len(text_pages), len(again_pages))
    return rep


def _shape(book, stem: str) -> dict | None:
    """{paragraph id: [stream, boxes, text]} of a page, None when unreadable."""
    from .files import read_json
    from .translate import para_text
    lay = read_json(book.work / "layout" / f"{stem}.json", None)
    if not isinstance(lay, dict) or not isinstance(lay.get("paragraphs"), list):
        return None
    try:
        return {p["id"]: [p.get("stream"), list(p.get("segs") or []), para_text(lay, p)] for p in lay["paragraphs"]}
    except (KeyError, TypeError):
        return None


def apply(book, copy: bool = True) -> dict:
    """Update the book. Returns the engine's report with "lines",
    "flagged": [{"page", "para"}] (translated paragraphs whose words
    changed: listed under "Paragraphs to look at") and "again": pages whose
    translation was set aside to be made again."""
    from sefer_ocr import refresh as R
    from . import jobs
    from .check import load_flags, set_page_flags
    src = _source(book)
    dry = R.refresh(book.work, write=False, source=src)
    watch = sorted(_translated(book) & set(dry["changed"]))
    before = {stem: _shape(book, stem) for stem in watch}
    if copy and dry["changed"]:
        try:
            from . import backup
            backup.auto_copy(book)
        except Exception:  # noqa: BLE001 - the update only changes what it can make again
            pass
    rep = R.refresh(book.work, write=True, source=src)
    flagged, again = [], []
    for stem in watch:
        was, now = before[stem], _shape(book, stem)
        if was is None or now is None or was == now:
            continue
        if list(was) != list(now) or any(was[p][:2] != now[p][:2] for p in was):
            again.append(stem)
            continue
        flagged += [{"page": stem, "para": p} for p in was if was[p][2] != now[p][2]]
    for stem in again:
        jobs.set_page_aside(book, stem)
        try:
            (book.work / "out" / f"{stem}.jpg").unlink()
        except OSError:
            pass
        set_page_flags(book.work, stem, {})
    by_page: dict[str, list[str]] = {}
    for f in flagged:
        by_page.setdefault(f["page"], []).append(f["para"])
    flags = load_flags(book.work)
    for stem, paras in by_page.items():
        pf = dict(flags.get(stem) or {})
        for p in paras:
            why = pf.get(p) or []
            why = [why] if isinstance(why, str) else list(why)
            if REASON not in why:
                why.append(REASON)
            pf[p] = why
        set_page_flags(book.work, stem, pf)
    if rep["changed"]:
        jobs.check_pages(book, quiet=True)      # the unclear-words list follows the new scores
    rep["flagged"], rep["again"] = flagged, again
    rep["lines"] = lines(rep, len(by_page), len(again), done=True)
    if rep["changed"]:
        book.save_info(updated={"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "engine": engine_stamp(),
                                "pages": len(rep["changed"])}, update_check=None)
    return rep


def stale(book) -> bool:
    """Would offer() make its dry run? Only for a book it has not looked at
    with this engine yet. Pages the person fixes or reads again later are
    this engine's own work, so they do not call for another look (a look
    after every fixed word would cost a second or two of the computer each
    time)."""
    c = book.info.get("update_check")
    return not isinstance(c, dict) or c.get("engine") != engine_stamp()


def note_check(book, rep: dict, stamp: list | None = None) -> dict:
    """Keep a preview's answer in the book's info (stamp: the layouts'
    stamp taken before the preview was made)."""
    c = {"layouts": stamp or layout_stamp(book.work), "engine": engine_stamp(), "pages": len(rep["changed"]),
         "of": rep["pages"], "digest": rep["digest"]}
    book.save_info(update_check=c)
    return c


def offer(book, force: bool = False) -> dict | None:
    """Should the app offer to update this book? {"pages": n, "of": n,
    "digest"} or None. The dry run (a second or two for a large book) is
    made once per book and engine version (stale); its answer is kept in
    the book's info."""
    stamp = layout_stamp(book.work)
    if not stamp[0]:
        return None
    if force or stale(book):
        try:
            c = note_check(book, preview(book), stamp)
        except Exception:  # noqa: BLE001 - a book the engine cannot look through is not offered
            return None
    else:
        c = book.info["update_check"]
    if not c.get("pages") or book.info.get("update_declined") == c.get("digest"):
        return None
    return {"pages": c["pages"], "of": c.get("of", stamp[0]), "digest": c["digest"]}


def decline(book, digest: str) -> None:
    """Not now: these changes are not offered again (the Book menu still has them)."""
    book.save_info(update_declined=digest)
