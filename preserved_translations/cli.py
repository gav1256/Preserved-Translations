"""Command line:  python -m preserved_translations run book.pdf -o work/"""
from __future__ import annotations

import argparse
from pathlib import Path

from .extract import extract
from .facing import facing, to_facing_pdf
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
        s.add_argument("--extractor", type=int, default=2, choices=[1, 2],
                       help="2 (default): split spreads, dewarp, lighting fix, better Hebrew; "
                            "1: the original extractor, to reuse translations made with it")
        s.add_argument("--tessdata-dir", default=None,
                       help="folder with extra tesseract models, e.g. tessdata_best or DictaRashi")
        s.add_argument("--keep-lang", default="heb",
                       help="tesseract model for re-reading kept (target-script) text; '' to skip")
        s.add_argument("--no-dewarp", action="store_true", help="extractor 2 without straightening curved lines")
    for name in ("translate", "run"):
        s = sub.choices.get(name) or sub.add_parser(name)
        if name == "translate":
            s.add_argument("-o", "--work", type=Path, required=True)
        s.add_argument("--provider", default="anthropic", choices=["anthropic", "openai", "manual"])
        s.add_argument("--model", default=None)
        s.add_argument("--target", default="Hebrew")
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
    a = ap.parse_args(argv)

    if a.cmd in ("extract", "run"):
        extract(a.inputs, a.work, a.dpi, a.langs, version=a.extractor, dewarp=not a.no_dewarp,
                tessdata=a.tessdata_dir, keep_lang=a.keep_lang)
    if a.cmd in ("translate", "run"):
        kw = {"tgt": a.target}
        if a.model:
            kw["model"] = a.model
        if a.provider == "manual":
            kw = {}
        missing = translate(a.work, a.provider, **kw)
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
