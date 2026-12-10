"""MCP server: lets the Claude or ChatGPT desktop app translate a book with the
user's own subscription. The chat model does the translating; this server
reads the pages (our OCR), hands the model the TEXT of each page (never the
image), stores the translation it sends back, and renders the finished book.

    python -m preserved_translations mcp              # stdio, for desktop apps
    python -m preserved_translations mcp --http 8765  # streamable HTTP, for a tunnel

The HTTP mode is for chat apps that only reach servers on the internet (ChatGPT
on the web, Grok connectors) through a tunnel. It serves at a secret URL path,
binds to this computer only, and leaves out import_book, so a remote caller
cannot read other files on the computer.

Then ask the chat: "Translate the book <title> with Preserved Translations".
"""
from __future__ import annotations

import contextlib
import io
import json

from . import jobs
from .library import Library
from .prompt import SYSTEM

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

GUIDE = """Preserved Translations translates scanned books while keeping each page's
layout. Workflow: list_books -> (read_pages if a book is not read yet) ->
repeat get_pages_to_translate / save_translation until nothing is left ->
render_book. Translate only from the segment text you are given; follow the
instructions returned with the pages exactly, and save each page as soon as it
is translated. Tell the user the PDF path at the end."""

TEXT_ONLY = ("\nYou do not see the page image: work from the OCR text of each segment, fixing "
             "obvious OCR errors from context. Use the boxes (x0, y0, x1, y1) to see which "
             "segments are next to each other.")


def build(library: Library | None = None, remote: bool = False) -> _Server:
    lib = library or Library()
    server = _Server(name="preserved-translations", instructions=GUIDE)

    def quiet(fn, *a, **kw):  # stdio carries the protocol: keep pipeline prints off stdout
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            return fn(*a, **kw)

    @server.tool()
    def list_books() -> str:
        """Books in the Preserved Translations library with their progress
        (pages, how many are read by OCR, translated, and rendered)."""
        return json.dumps([b.status() for b in lib.books()], ensure_ascii=False, indent=1)

    def import_book(path: str, title: str = "") -> str:
        """Add a book to the library from a file on this computer: a Sefer Scanner
        package (.zip or its folder), a PDF, or a page image."""
        from pathlib import Path
        b = lib.import_path(Path(path).expanduser(), title or None)
        return json.dumps(b.status(), ensure_ascii=False)
    if not remote:
        server.tool()(import_book)

    @server.tool()
    def read_pages(book_id: str) -> str:
        """Run OCR and layout analysis on every page of a book that has not been
        read yet. Slow (several seconds a page); for big books prefer the desktop app."""
        problems = jobs.check_setup()
        if any("Tesseract" in p for p in problems):
            return "Cannot read pages: " + " ".join(problems)
        b = lib.get(book_id)
        quiet(jobs.extract_book, b)
        return json.dumps(b.status(), ensure_ascii=False)

    @server.tool()
    def get_pages_to_translate(book_id: str, count: int = 1) -> str:
        """The next untranslated pages of a book, as text: for each page its id and
        its OCR segments (id, kind, box, text), plus the translation instructions.
        Answer each page with save_translation."""
        b = lib.get(book_id)
        todo = jobs.pages_to_translate(b)
        if not todo:
            st = b.status()
            if st["extracted"] == 0:
                return "This book has not been read yet: call read_pages first."
            return "All pages are translated. Call render_book."
        tgt = b.info.get("target", "Hebrew")
        src = "Hebrew" if b.info.get("language") == "he" else "English"
        pages = [{"page": p, "segments": jobs.page_segments(b, p)} for p in todo[:max(1, min(count, 5))]]
        return json.dumps({
            "book": b.title, "pages_left": len(todo),
            "instructions": SYSTEM.format(src=src, tgt=tgt) + TEXT_ONLY +
            "\nCall save_translation once per page with that JSON object.",
            "pages": pages,
        }, ensure_ascii=False)

    @server.tool()
    def save_translation(book_id: str, page: str, translation: dict) -> str:
        """Store the translation of one page: a JSON object mapping segment id to the
        translated text, or to {"he": text, "merge": [ids]} as the instructions say."""
        b = lib.get(book_id)
        n = jobs.save_translation(b, page, translation)
        left = len(jobs.pages_to_translate(b))
        return f"Saved {n} segments for {page}. {left} pages left."

    @server.tool()
    def render_book(book_id: str) -> str:
        """Put the translations back into the page images and write the translated
        PDF. Returns the PDF's path on this computer."""
        b = lib.get(book_id)
        pdf = quiet(jobs.render_book, b)
        return f"Wrote {pdf}"

    return server


def main(http_port: int | None = None, library: str | None = None):
    from .native import load_fribidi
    load_fribidi()
    jobs.find_tesseract()
    from pathlib import Path
    lib = Library(Path(library)) if library else None
    if not http_port:
        build(lib).run("stdio")
        return
    import secrets
    import sys
    key_file = (lib.root if lib else Library().root) / ".mcp-http-key"
    if not key_file.exists():
        key_file.write_text(secrets.token_urlsafe(24))
    key = key_file.read_text().strip()
    try:
        from mcp.server.transport_security import TransportSecuritySettings
        sec = {"transport_security": TransportSecuritySettings(enable_dns_rebinding_protection=False)}
    except ImportError:
        sec = {}
    path = f"/{key}/mcp"
    print(f"MCP server on http://127.0.0.1:{http_port}{path}\n"
          f"Point your tunnel at port {http_port} and give the chat app https://<tunnel-host>{path}\n"
          "Keep this URL private: anyone who has it can read and change your translations.", file=sys.stderr)
    build(lib, remote=True).run("streamable-http", host="127.0.0.1", port=http_port,
                                streamable_http_path=path, **sec)
