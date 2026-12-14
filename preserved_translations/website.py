"""The reading website: a folder of plain web pages for reading the library's
books in a browser, made from the books' work folders.

    <site>/
      index.html                 the library: every book, with its first page
      assets/reader.css, reader.js, library.css
      books/<book-id>/
        index.html               the reader
        book.js                  title, languages, page list (with the printed page
                                 numbers), contents, glossary
        search.js                every page's words (OCR text), for Find
        pages/<stem>.js          one page: word boxes, paragraphs and their
                                 translations, saved word glosses
        img/<stem>.o.jpg         the page as scanned (work/pages)
        img/<stem>.t.jpg         the translated page (work/out), when made

It needs no server and makes no requests to anything: data is in .js files
loaded by <script> tags, so the folder works when opened straight from the
disk (file://) as well as from any static web host. The only links that lead
out are the source links (a verse the engine recognised, to that verse on
Sefaria), and only when the reader taps one. Nothing is sent to an AI
model while reading: Learn shows the paragraph translations, the glossary and
the word glosses the desktop app already saved.

The site holds the books' scans and text: it is private until the person puts
it somewhere. Pages carry "noindex" so search engines leave them out if it is
put online.
"""
from __future__ import annotations

import html
import json
import shutil
from importlib import resources
from pathlib import Path

from PIL import Image

from . import learn

SITE_VERSION = 1
MAX_SIDE = 2200        # longest side of an exported page image, in pixels
THUMB_SIDE = 360
JPEG_QUALITY = 82
ASSETS = ("reader.js", "reader.css", "library.css", "daflingo-logo.svg", "daflingo-logo-dark.svg",
          "daflingo-icon.svg", "daflingo-icon-small.svg", "favicon.ico", "apple-touch-icon.png")


def _js(var_call: str, data) -> str:
    """A .js file that hands data to the page: works from file:// where fetch() does not."""
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"{var_call}({body});\n"


def _fresh(dst: Path, src: Path) -> bool:
    return dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime


def _save_image(src: Path, dst: Path, side: int = MAX_SIDE) -> tuple[int, int]:
    """Copy a page image as a JPEG no larger than `side`; return the SOURCE size
    (word boxes are in source pixels). Skipped when dst is newer than src."""
    with Image.open(src) as im:
        size = im.size
        if _fresh(dst, src):
            return size
        im = im.convert("RGB")
        if max(im.size) > side:
            im.thumbnail((side, side), Image.LANCZOS)
        dst.parent.mkdir(parents=True, exist_ok=True)
        im.save(dst, "JPEG", quality=JPEG_QUALITY, optimize=False, progressive=True)
    return size


def _asset(name: str) -> str:
    return resources.files("preserved_translations").joinpath("web", name).read_text(encoding="utf-8")


def _page_label(i: int, stem: str) -> str:
    return str(i + 1)


_HEB_VALUE = {c: v for c, v in zip("אבגדהוזחטיכלמנסעפצקרשת", (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 20, 30, 40, 50, 60, 70, 80, 90,
                                                              100, 200, 300, 400))}
_HEB_VALUE.update({"ך": 20, "ם": 40, "ן": 50, "ף": 80, "ץ": 90})


def page_value(text) -> float | None:
    """The number a printed page label stands for: digits, or Hebrew letters (קנד = 154)."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    t = "".join(c for c in str(text or "") if c.isalnum())
    if t.isdigit():
        return float(int(t))
    if t and len(t) <= 5 and all(c in _HEB_VALUE for c in t):
        return float(sum(_HEB_VALUE[c] for c in t))
    return None


def _printed(lay: dict) -> list[dict]:
    """The printed page numbers of a photo (two for a spread), as the engine
    fitted them to the book's sequence: [{"n": 154, "label": "קנד"}]."""
    out = []
    for r in lay.get("page_numbers") or []:
        if isinstance(r, dict) and r.get("number") is not None:
            n = r["number"]
            out.append({"n": n, "label": str(r.get("label") or (int(n) if float(n) == int(n) else n))})
    return out


def merge_refs(refs: list[str]) -> list[str]:
    """Verses in a row as one reference: Genesis 12:3, 12:4, 12:5 -> Genesis 12:3-5."""
    out: list[list] = []                       # [book and chapter, first verse, last verse]
    for r in dict.fromkeys(refs):
        head, _, verse = r.rpartition(":")
        if head and verse.isdigit():
            v = int(verse)
            if out and out[-1][0] == head and out[-1][2] is not None and v == out[-1][2] + 1:
                out[-1][2] = v
                continue
            out.append([head, v, v])
        else:
            out.append([r, None, None])
    return [h if a is None else f"{h}:{a}" if a == b else f"{h}:{a}-{b}" for h, a, b in out]


def _para_refs(lay: dict, para: dict) -> list[str]:
    """Known texts the engine recognised in a paragraph's lines ("known": "Genesis 12:3")."""
    segs = {sg.get("id"): sg for sg in lay.get("segments", [])}
    refs = [ln["known"] for sid in para.get("segs", []) for ln in (segs.get(sid) or {}).get("lines") or []
            if isinstance(ln.get("known"), str) and ln["known"].strip()]
    return merge_refs(refs)


def contents(found: list[dict]) -> tuple[list[dict], str]:
    """The book's table of contents for the reader. found: per exported page,
    {"printed": [...], "index": [(title, page_ref)], "heads": [(source, translation)]}.
    The book's own contents entries where at least three lead to a page that
    is here (by its printed number); else the headings in order. Each entry:
    {"t": title, "i": page index, "p": printed label, "tr": translation}."""
    by_num: dict[float, tuple[int, str]] = {}
    for i, f in enumerate(found):
        for pr in f["printed"]:
            by_num.setdefault(float(pr["n"]), (i, pr["label"]))
    entries, seen = [], set()
    for f in found:
        for title, ref in f["index"]:
            v = page_value(ref)
            title = " ".join(str(title).split())
            if v is None or v not in by_num or not title or (title, v) in seen:
                continue
            seen.add((title, v))
            i, label = by_num[v]
            entries.append({"t": title[:140], "i": i, "p": label})
    if len(entries) >= 3:
        return entries, "index"
    heads = []
    for i, f in enumerate(found):
        label = f["printed"][0]["label"] if f["printed"] else ""
        for src, tr in f["heads"]:
            src = " ".join(src.split())
            if 1 < len(src) <= 140:
                e = {"t": src, "i": i, "p": label}
                if tr and tr != src:
                    e["tr"] = " ".join(tr.split())[:140]
                heads.append(e)
    return heads[:1500], "headings" if heads else ""


def _cover(src: Path, dst: Path, page: dict) -> None:
    """The library's picture of a book: the first book page of its first photo."""
    if _fresh(dst, src):
        return
    a, b = page["cuts"][0]
    with Image.open(src) as im:
        k = im.width / page["w"]
        im = im.convert("RGB").crop((int(a * k), 0, int(b * k), im.height))
        im.thumbnail((THUMB_SIDE, THUMB_SIDE), Image.LANCZOS)
        im.save(dst, "JPEG", quality=JPEG_QUALITY)


def _book_pages(lay: dict, img: Path, width: int) -> list[list[int]]:
    """x ranges of the book pages in the photo (two for a spread), as the
    facing edition cuts them."""
    from .facing import fold_of
    try:
        opts = lay.get("options") or {}
        if "fold" in opts or "gutter" in lay:
            fold = fold_of(lay, None)
        else:
            with Image.open(img) as im:
                fold = fold_of(lay, im.convert("RGB"))
    except Exception:  # noqa: BLE001 - no fold found: one page
        fold = None
    if not fold or not 0 < fold < width:
        return [[0, width]]
    return [[0, int(fold)], [int(fold), width]]


def export_book(work: Path, dest: Path, title: str, book_id: str, src: str = "", tgt: str = "",
                log=print) -> dict:
    """Write one book's reader into dest. Returns its entry for the library page."""
    work = Path(work)
    dest = Path(dest)
    lb = learn.LearnBook(work, src, tgt)
    if not lb.stems:
        raise ValueError(f"{title}: no pages have been read yet (run Read pages first)")
    (dest / "pages").mkdir(parents=True, exist_ok=True)
    (dest / "img").mkdir(parents=True, exist_ok=True)
    glosses = lb._json(lb._gloss_path(), {})
    # note markers ([^x] in the translation, notes.py): written [^12] for the reader,
    # which raises them and links each to its note; a note on another page is listed
    from . import notes as NT
    nd = NT.load(work)
    elsewhere: dict = {}
    for (mark_page, label), note_page in NT.note_pages(nd).items():
        if note_page != mark_page:
            elsewhere.setdefault(mark_page, {})[NT.shown(label)] = note_page
            elsewhere.setdefault(note_page, {})["<" + NT.shown(label)] = mark_page
    numbered = lambda t: NT.TOKEN.sub(lambda m: f"[^{NT.shown(m.group(1))}]{m.group(2)}", t)  # noqa: E731
    pages, search, rtl_votes, found = [], {}, 0, []
    for i, stem in enumerate(lb.stems):
        img = lb.image(stem)
        if not img or not img.exists():
            log(f"{stem}: page image missing, skipped")
            continue
        w, h = _save_image(img, dest / "img" / f"{stem}.o.jpg")
        lay = dict(lb.layout(stem))
        topts = (lb._json(work / "translations" / f"{stem}.json", {}) or {}).get("_options") or {}
        if "fold" in topts:  # a fold set by hand in the translation file, as the facing edition reads it
            lay["options"] = {**(lay.get("options") or {}), "fold": topts["fold"]}
        cuts = _book_pages(lay, img, w)
        out = work / "out" / f"{stem}.jpg"
        has_tr = out.exists()
        if has_tr:
            _save_image(out, dest / "img" / f"{stem}.t.jpg")
        words = lb.words(stem)
        paras = lb.paragraphs(stem, raw=True)
        for p in paras:
            if "[^" in (p["translation"] or ""):
                p["translation"] = numbered(p["translation"])
        pidx = {p["id"]: k for k, p in enumerate(paras)}
        text = " ".join(x.text for x in words)
        rtl_votes += len(text) if learn.is_rtl(text) else -len(text)
        prefix = f"{stem}/"
        page = {
            "stem": stem, "w": w, "h": h,
            "words": [[x.text, *x.box, pidx.get(x.para, -1)] for x in words],
            "paras": [{"id": p["id"], "source": p["source"], "tr": p["translation"],
                       "heading": p["heading"], "keep": p["keep"],
                       **({"refs": r} if (r := _para_refs(lay, p)) else {})} for p in paras],
            "glosses": {k[len(prefix):]: v for k, v in glosses.items() if k.startswith(prefix)},
        }
        if stem in elsewhere:   # {"12": page of note 12, "<12": page of the marker of this page's note 12}
            page["notes"] = elsewhere[stem]
        (dest / "pages" / f"{stem}.js").write_text(_js("PT.page", page), encoding="utf-8")
        search[stem] = [x.text for x in words]
        printed = _printed(lay)
        found.append({"printed": printed,
                      "index": [(sg.get("text") or "", sg.get("page_ref")) for sg in lay.get("segments", [])
                                if sg.get("role") == "index"],
                      "heads": [(p["source"], "" if p["keep"] else p["translation"]) for p in paras if p["heading"]]})
        pages.append({"stem": stem, "label": _page_label(i, stem), "w": w, "h": h,
                      "tr": has_tr, "translated": lb.translated(stem), "cuts": cuts,
                      **({"printed": [pr["label"] for pr in printed], "nums": [pr["n"] for pr in printed]}
                         if printed else {})})
    if not pages:
        raise ValueError(f"{title}: no page images found")
    gl = [{k: t.get(k, "") for k in ("source", "target", "note")} for t in lb.glossary() if t.get("source")]
    rtl = rtl_votes > 0
    for p in pages:  # the book pages of a photographed spread, in reading order
        if not rtl:
            p["cuts"].sort()
        else:
            p["cuts"].sort(reverse=True)
    toc, toc_kind = contents(found)
    book = {"version": SITE_VERSION, "id": book_id, "title": title, "src": lb.src, "tgt": lb.tgt,
            "rtl": rtl, "pages": pages, "glossary": gl, "toc": toc, "toc_kind": toc_kind}
    (dest / "book.js").write_text(_js("PT.book", book), encoding="utf-8")
    (dest / "search.js").write_text(_js("PT.search", search), encoding="utf-8")
    (dest / "index.html").write_text(_asset("reader.html").replace("{{TITLE}}", html.escape(title)),
                                     encoding="utf-8")
    # stale pages of an earlier export (a page removed from the book)
    keep = {p["stem"] for p in pages}
    for f in list((dest / "pages").glob("*.js")) + list((dest / "img").glob("*.jpg")):
        if f.name.split(".")[0] not in keep:
            f.unlink()
    for p in pages:
        if not p["tr"]:
            (dest / "img" / f"{p['stem']}.t.jpg").unlink(missing_ok=True)
    _cover(dest / "img" / f"{pages[0]['stem']}.o.jpg", dest / "cover.jpg", pages[0])
    n_tr = sum(1 for p in pages if p["translated"])
    log(f"✓ {title}: {len(pages)} pages, {n_tr} translated"
        + (f", contents: {len(toc)} entries" if toc else ""))
    return {"id": book_id, "title": title, "src": lb.src, "tgt": lb.tgt, "pages": len(pages),
            "translated": n_tr, "rtl": book["rtl"]}


def export_site(books, out: Path, languages=None, log=print) -> Path:
    """books: Library Book objects (anything with .id, .title and .work).
    languages(book) -> (source, target) names; default: from the work folder.
    Writes the site into `out` and returns the library page."""
    out = Path(out)
    (out / "assets").mkdir(parents=True, exist_ok=True)
    for name in ASSETS:
        data = resources.files("preserved_translations").joinpath("web", name).read_bytes()
        (out / "assets" / name).write_bytes(data)
    entries = []
    for b in books:
        src, tgt = languages(b) if languages else ("", "")
        try:
            entries.append(export_book(b.work, out / "books" / b.id, b.title, b.id, src, tgt, log=log))
        except ValueError as e:
            log(f"– {e}")
    keep = {e["id"] for e in entries}
    if (out / "books").is_dir():
        for d in (out / "books").iterdir():
            if d.is_dir() and d.name not in keep and (d / "book.js").exists():
                shutil.rmtree(d)  # a book taken out of the library (only folders we wrote)
    lib = _asset("library.html").replace("{{BOOKS}}", json.dumps(entries, ensure_ascii=False)
                                         .replace("</", "<\\/"))
    page = out / "index.html"
    page.write_text(lib, encoding="utf-8")
    log(f"✓ Website: {len(entries)} book(s) in {out}")
    return page
