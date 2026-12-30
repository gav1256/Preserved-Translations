"""Command line:  python -m preserved_translations run book.pdf -o work/"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sefer_ocr.cli import add_extract_args
from sefer_ocr.extract import extract

from .facing import facing, to_facing_pdf
from .providers.llm import BACKENDS
from .styles import STYLES
from .render import render, to_pdf
from .translate import translate


def main(argv=None):
    ap = argparse.ArgumentParser(prog="preserved_translations",
                                 description="Translate scanned books, keeping layout, images and handwriting.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("extract", "run"):
        s = sub.add_parser(name)
        s.add_argument("inputs", nargs="+", type=Path, help="PDF files or page images, in reading order")
        s.add_argument("-o", "--work", type=Path, required=True)
        add_extract_args(s)
    for name in ("translate", "run"):
        s = sub.choices.get(name) or sub.add_parser(name)
        if name == "translate":
            s.add_argument("-o", "--work", type=Path, required=True)
        s.add_argument("--provider", default="anthropic", choices=["manual", *BACKENDS],
                       help="ollama/lmstudio: local model; xai, gemini, openrouter: API key in XAI_API_KEY etc.")
        s.add_argument("--base-url", default=None, help="server address for openai-compatible/ollama/lmstudio")
        s.add_argument("--model", default=None)
        s.add_argument("--book-notes", default="",
                       help="what the book is, in your words (added to work/book.json and sent with "
                            "every request), e.g. 'Chassidic commentary on the weekly parsha'")
        s.add_argument("--instructions", default="",
                       help="how you want the translation written (style, language, spelling...), in your "
                            "own words; sent with every request, e.g. 'Plain modern English for teenagers; "
                            "write Hashem, not God'. @file.txt reads them from a file")
        s.add_argument("--style", default="general", choices=sorted(STYLES),
                       help="translation type: general (any language), or shiurim (Hebrew shiurim and "
                            "Chassidic seforim into fluent Torah English)")
        s.add_argument("--glossary", action="append", default=[], metavar="NAME",
                       help="add an optional book glossary, e.g. amshinov (repeatable)")
        s.add_argument("--chunk-chars", type=int, default=None,
                       help="source characters per request (default: the type's size; 2500 for local models)")
        s.add_argument("--edit-pass", action="store_true",
                       help="second request per chunk: edit the draft against the source")
        s.add_argument("--audit-pass", action="store_true",
                       help="checking request per chunk: apply minimal corrections, list doubts in work/audit")
    for name in ("extract", "translate", "run"):
        s = sub.choices[name]
        s.add_argument("--source", default=None,
                       help="language of the book (default English; Hebrew books are read right to left)")
        s.add_argument("--target", default="Hebrew", help="language to translate into")
    for name in ("render", "run"):
        s = sub.choices.get(name) or sub.add_parser(name)
        if name == "render":
            s.add_argument("-o", "--work", type=Path, required=True)
        s.add_argument("--pdf", type=Path, default=None, help="also write all pages into this PDF")
        s.add_argument("--direction", default="auto", choices=["auto", "rtl", "ltr"],
                       help="script direction of the translation (auto: from its letters)")
        s.add_argument("--facing", action="store_true",
                       help="bilingual facing-page edition (ArtScroll style): each book page, cut "
                            "from its spread, faces its translated twin; --pdf writes this edition")
        s.add_argument("--spreads", action="store_true",
                       help="with --facing: one image per opening, both pages side by side")
        s.add_argument("--book-dir", default="auto", choices=["auto", "rtl", "ltr"],
                       help="with --facing: reading direction of the original book; rtl puts the "
                            "original on the right page (auto: from the source text)")
        s.add_argument("--overflow", default="auto", choices=["auto", "always", "never"],
                       help="with --facing: a page whose translation had to be set too small in "
                            "place (a Gemara page) becomes running text over several facing pages, "
                            "with a margin line on the original beside what each one covers "
                            "(auto: only those pages)")
    for name in ("render", "run"):
        sub.choices[name].add_argument(
            "--clean", action="store_true",
            help="set the translation on clean new pages in the book's layout (fonts, columns, headings, "
                 "footnotes, ornaments) instead of over the scan; with --pdf writes that PDF, and with "
                 "--facing pairs clean pages of the original and the translation")
    s = sub.add_parser("proofread", help="opt-in: the AI model corrects a poor scan's OCR text (text only, "
                       "never the image); words it restores beyond look-alike letters go in {curly braces}")
    s.add_argument("-o", "--work", type=Path, required=True)
    s.add_argument("--provider", default="anthropic", choices=list(BACKENDS))
    s.add_argument("--model", default=None)
    s.add_argument("--base-url", default=None)
    s.add_argument("--source", default="Hebrew")
    s.add_argument("--about", default="", help="what the book is, in your words")
    s.add_argument("--pages", nargs="*", default=None, help="page names (layout file stems); default all")
    s = sub.add_parser("rebuild", help="set the book again on clean new pages from its OCR, keeping its "
                       "layout: a vector PDF with embedded fonts, an editable Word file, page images")
    s.add_argument("-o", "--work", type=Path, required=True)
    s.add_argument("--text", default="original", choices=["original", "translation"],
                   help="the book's own text, or the translation set in the same places")
    s.add_argument("--fonts", default="seforim", help="font set: seforim (Frank Ruhl), david, modern")
    s.add_argument("--trim", default="auto", help="page size, e.g. '17x24 cm', A5, '6x9 in' (auto: from the scans)")
    s.add_argument("--no-docx", action="store_true")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--flow", action="store_true",
                   help="translation: only the flowing edition (a readable size, its own page breaks, the printed "
                        "page noted in the margin) instead of the printed page's layout")
    g.add_argument("--keep-layout", action="store_true",
                   help="translation: only the printed page's layout, however small the text comes out "
                        "(default: both when the layout comes out under 8 pt, and the flowing edition is the result)")
    s.add_argument("--facing", type=Path, default=None, metavar="PDF",
                   help="write the facing edition from flow pages to this PDF instead: each scanned page faces "
                        "its translation at a reading size; a long translation runs over further pages, with a "
                        "margin line on the original beside the lines each one covers")
    s = sub.add_parser("app", help="open the desktop app")
    s = sub.add_parser("mcp", help="run the MCP server for the Claude or ChatGPT desktop app")
    s.add_argument("--http", type=int, default=None, metavar="PORT",
                   help="serve streamable HTTP on this port instead of stdio")
    s.add_argument("--library", default=None, help="library folder (default: Documents/Preserved Translations)")
    s = sub.add_parser("import", help="add books to the library: a Sefer Scanner package (.zip/folder), a PDF, "
                       "page images (several = one book), or a folder of book folders (one book each)")
    s.add_argument("inputs", nargs="+", type=Path)
    s.add_argument("--title", default=None)
    s.add_argument("--library", default=None)
    s = sub.add_parser("backup", help="save one book of the library as a single file (.daflingo.zip): its "
                       "settings, names and terms, glossary, fixes, translations, and the page pictures")
    s.add_argument("book", help="the book's id or title (see `backup --list`)", nargs="?")
    s.add_argument("-o", "--out", type=Path, default=None, help="file or folder to write (default: <library>/_backups)")
    s.add_argument("--no-pictures", action="store_true", help="text files only: small, for the same book later")
    s.add_argument("--list", action="store_true", help="list the library's books")
    s.add_argument("--library", default=None)
    s = sub.add_parser("restore", help="bring a book backup (.daflingo.zip) into the library")
    s.add_argument("file", type=Path)
    g = s.add_mutually_exclusive_group()
    g.add_argument("--replace", action="store_true", help="the book is in the library already: put the backup in "
                   "its place (a small copy of the book as it was is kept in <library>/_backups)")
    g.add_argument("--copy", action="store_true", help="the book is in the library already: add the backup as another book")
    s.add_argument("--library", default=None)
    s = sub.add_parser("ask", help="ask a question about your books: answered from their own text by your AI, "
                       "with the pages it comes from (--search-only: just find the passages, nothing is sent)")
    s.add_argument("question")
    s.add_argument("--book", default=None, help="one book's id (default: every book in the library)")
    s.add_argument("--provider", default="anthropic", choices=list(BACKENDS))
    s.add_argument("--model", default=None)
    s.add_argument("--base-url", default=None)
    s.add_argument("--search-only", action="store_true")
    s.add_argument("--library", default=None)
    s = sub.add_parser("website", help="make the reading website (a folder of web pages) for the library's books")
    s.add_argument("-o", "--out", type=Path, default=None,
                   help="folder to write (default: <library>/_website)")
    s.add_argument("--library", default=None)
    s.add_argument("--work", type=Path, default=None,
                   help="a single work folder instead of the library (with --title)")
    s.add_argument("--title", default=None)
    a = ap.parse_args(argv)

    if a.cmd == "app":
        from .desktop.app import run
        return run()
    if a.cmd == "mcp":
        from .mcp_server import main as mcp_main
        return mcp_main(http_port=a.http, library=a.library)
    if a.cmd == "import":
        from .library import Library
        lib = Library(a.library)
        problems: list[str] = []
        for b in lib.import_any(a.inputs, a.title, errors=problems):
            print(f"imported {b.title!r} as {b.id} ({len(b.info.get('page_files', []))} pages); "
                  f"work folder: {b.work}")
        for p in problems:
            print("skipped", p, file=sys.stderr)
        if problems:
            sys.exit(1)
        return

    if a.cmd == "proofread":
        from .proofread import proofread
        proofread(a.work, a.provider, src=a.source, about=a.about, pages=a.pages,
                  model=a.model, base_url=a.base_url)
        return
    if a.cmd == "ask":
        return _ask(a)
    if a.cmd == "website":
        return _website(a)
    if a.cmd in ("backup", "restore"):
        return _backup(a)

    if a.cmd in ("extract", "run"):
        extract(a.inputs, a.work, a.dpi, a.langs, version=a.extractor, dewarp=not a.no_dewarp,
                tessdata=a.tessdata_dir, keep_lang=a.keep_lang, source=a.source or "English",
                target=a.target, rashi_mode=a.rashi, english_ocr=a.english_ocr)
    if a.cmd in ("translate", "run"):
        kw = {}
        if a.model:
            kw["model"] = a.model
        if a.base_url:
            kw["base_url"] = a.base_url
        instr = a.instructions
        if instr.startswith("@"):
            instr = Path(instr[1:]).read_text(encoding="utf-8")
        missing = translate(a.work, a.provider, src=a.source, tgt=a.target, notes=a.book_notes,
                            instructions=instr, style=a.style, glossaries=a.glossary, chunk_chars=a.chunk_chars,
                            edit_pass=a.edit_pass, audit_pass=a.audit_pass, **kw)
        if missing:
            print(f"{len(missing)} pages have no translation yet in {a.work/'translations'}")
    if a.cmd == "rebuild" and a.facing:
        from .rebuild import facing_flow
        print("wrote", facing_flow(a.work, a.facing, font_set=a.fonts)["pdf"])
        return
    if a.cmd == "rebuild":
        from .rebuild import rebuild
        res = rebuild(a.work, a.text, docx=not a.no_docx, font_set=a.fonts, trim=a.trim,
                      flow=True if a.flow else False if a.keep_layout else "auto")
        for k in ("layout_pdf", "layout_docx", "pdf", "docx"):
            if res.get(k):
                print("wrote", res[k])
        return
    if a.cmd in ("render", "run") and a.clean:
        from .rebuild import rebuild
        if a.facing:
            from .facing import facing_clean
            pages, rtl = facing_clean(a.work, book_dir=a.book_dir, spreads=a.spreads)
            if a.pdf and pages:
                to_facing_pdf(pages, a.pdf, rtl, a.spreads)
                print("wrote", a.pdf)
        else:
            res = rebuild(a.work, "translation")
            if a.pdf and res.get("pdf"):
                import shutil
                shutil.copyfile(res["pdf"], a.pdf)
                print("wrote", a.pdf)
        return
    if a.cmd in ("render", "run"):
        pages = render(a.work, direction=a.direction)
        if a.facing:
            pages, rtl = facing(a.work, book_dir=a.book_dir, spreads=a.spreads, overflow=a.overflow)
            if a.pdf and pages:
                to_facing_pdf(pages, a.pdf, rtl, a.spreads)
                print("wrote", a.pdf)
        elif a.pdf:
            to_pdf(pages, a.pdf)
            print("wrote", a.pdf)


def find_book(lib, name: str):
    """A book by id, or by title (any letter case)."""
    try:
        return lib.get(name)
    except (KeyError, OSError):
        hits = [b for b in lib.books() if b.title.strip().lower() == name.strip().lower()]
        if len(hits) == 1:
            return hits[0]
        raise SystemExit(f"no book {name!r} in the library" if not hits else
                         f"{len(hits)} books are called {name!r}; give the id: " + ", ".join(b.id for b in hits))


def _backup(a):
    from . import backup
    from .library import Library, PackageError
    lib = Library(a.library)
    if a.cmd == "backup":
        if a.list or not a.book:
            for b in lib.books():
                print(f"{b.id}\t{b.title}")
            return
        out = backup.export_book(find_book(lib, a.book), a.out, pictures=not a.no_pictures)
        print("wrote", out)
        return
    try:
        res = backup.restore(lib, a.file, "replace" if a.replace else "copy" if a.copy else "ask")
    except backup.BookExists as e:
        sys.exit(f"“{e.title}” ({e.book_id}) is already in the library. Nothing was changed. "
                 "Run again with --replace (the book as it is now is copied to _backups first) or --copy.")
    except PackageError as e:
        sys.exit(str(e))
    b = res["book"]
    print(("replaced" if res["replaced"] else "added"), repr(b.title), "as", b.id, f"({res['files']} files)")
    if res["kept"]:
        print("the book as it was:", res["kept"])
    for n in res["notes"]:
        print(n)


def _website(a):
    from types import SimpleNamespace

    from .library import Library, slugify
    from .website import export_site
    if a.work:
        title = a.title or a.work.resolve().name
        book = SimpleNamespace(id=slugify(title), title=title, work=a.work)
        page = export_site([book], a.out or a.work / "website")
    else:
        from .jobs import make_website, website_dir
        lib = Library(a.library)
        page = make_website(lib, a.out or website_dir(lib))
    print("open", page)


if __name__ == "__main__":
    main()


def _ask(a):
    from . import askbooks, jobs
    from .library import Library
    lib = Library(a.library)
    books = [lib.get(a.book)] if a.book else lib.books()
    idx = [askbooks.book_index(b, *jobs.languages(b)) for b in books]
    if a.search_only:
        for p in askbooks.search(idx, a.question):
            print(f"{p.ref()}  [{p.stem}/{p.pid}]\n  {p.text[:300]}\n  {p.translation[:300]}\n")
        return
    from .providers import get_provider
    kw = {k: v for k, v in (("model", a.model), ("base_url", a.base_url)) if v}
    ans = askbooks.ask(get_provider(a.provider, **kw), idx, a.question)
    print(ans.answer, "\n")
    for p in ans.cited():
        print(f"[{p.n}] {p.ref()}  ({p.stem})")
