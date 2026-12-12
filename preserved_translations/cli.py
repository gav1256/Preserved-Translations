"""Command line:  python -m preserved_translations run book.pdf -o work/"""
from __future__ import annotations

import argparse
from pathlib import Path

from .extract import extract
from .facing import facing, to_facing_pdf
from .providers.llm import BACKENDS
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
        s.add_argument("--dpi", type=int, default=150)
        s.add_argument("--langs", default="eng+heb", help="tesseract languages present on the page")
        s.add_argument("--extractor", type=int, default=3, choices=[1, 2, 3],
                       help="3 (default): extractor 2 plus reading order, columns and commentary "
                            "streams, paragraphs and paragraphs that run over the page; "
                            "2: split spreads, dewarp, lighting fix, better Hebrew, OCR's own grouping; "
                            "1: the original extractor, to reuse translations made with it")
        s.add_argument("--tessdata-dir", default=None,
                       help="folder with extra tesseract models, e.g. tessdata_best or DictaRashi")
        s.add_argument("--keep-lang", default="heb",
                       help="tesseract model for re-reading kept (target-script) text; '' to skip")
        s.add_argument("--rashi", default="auto", choices=["auto", "all", "off"],
                       help="Hebrew books: re-read Rashi-script commentary with Dicta's DictaRashi model "
                            "(downloaded once, CC BY-NC 4.0). auto (default): commentary streams, kept where "
                            "it reads better; all: every Hebrew line; off: stock tesseract only")
        s.add_argument("--no-dewarp", action="store_true", help="extractor 2 without straightening curved lines")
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
    s = sub.add_parser("app", help="open the desktop app")
    s = sub.add_parser("mcp", help="run the MCP server for the Claude or ChatGPT desktop app")
    s.add_argument("--http", type=int, default=None, metavar="PORT",
                   help="serve streamable HTTP on this port instead of stdio")
    s.add_argument("--library", default=None, help="library folder (default: Documents/Preserved Translations)")
    s = sub.add_parser("import", help="add a Sefer Scanner package (.zip/folder), PDF or images to the library")
    s.add_argument("inputs", nargs="+", type=Path)
    s.add_argument("--title", default=None)
    s.add_argument("--library", default=None)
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
        b = lib.import_path(a.inputs[0], a.title) if len(a.inputs) == 1 else lib.import_files(a.inputs, a.title)
        print(f"imported {b.title!r} as {b.id} ({len(b.info.get('page_files', []))} pages); work folder: {b.work}")
        return

    if a.cmd in ("extract", "run"):
        extract(a.inputs, a.work, a.dpi, a.langs, version=a.extractor, dewarp=not a.no_dewarp,
                tessdata=a.tessdata_dir, keep_lang=a.keep_lang, source=a.source or "English",
                target=a.target, rashi_mode=a.rashi)
    if a.cmd in ("translate", "run"):
        kw = {}
        if a.model:
            kw["model"] = a.model
        if a.base_url:
            kw["base_url"] = a.base_url
        missing = translate(a.work, a.provider, src=a.source, tgt=a.target, notes=a.book_notes, **kw)
        if missing:
            print(f"{len(missing)} pages have no translation yet in {a.work/'translations'}")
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


if __name__ == "__main__":
    main()
