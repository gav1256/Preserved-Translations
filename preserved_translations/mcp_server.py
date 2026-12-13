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

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

GUIDE = """Preserved Translations translates scanned books while keeping each page's
layout. Workflow: list_books -> (read_pages if a book is not read yet) ->
repeat get_next_page / save_page until no page is left -> render_book.
Pages come in reading order with the context of the pages before, so
translate them one at a time, in order. Follow the instructions in each
request exactly, and save each page as soon as it is translated. Tell the
user the PDF path at the end. After read_pages, tell the user which photos
pages_to_rescan asks for (missing, blurred or cut-off pages), by image number
and printed page; they may not be able to rescan, so carry on translating."""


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
        package (.zip or its folder), a PDF, a page image, or a folder of page
        images. A folder of book folders adds each sub-folder as its own book
        (then a list is returned)."""
        from pathlib import Path
        books = lib.import_any([Path(path).expanduser()], title or None)
        if len(books) == 1:
            return json.dumps(books[0].status(), ensure_ascii=False)
        return json.dumps([b.status() for b in books], ensure_ascii=False)
    if not remote:
        server.tool()(import_book)

    def replace_page(book_id: str, page_key: str, photo_path: str) -> str:
        """Put a new photo (an image or a one-page PDF on this computer) in
        place of a page named in pages_to_rescan (its "key"), and read it."""
        from pathlib import Path
        b = lib.get(book_id)
        files = jobs.photos_from([Path(photo_path).expanduser()], b.work)
        b.replace_page(page_key, files[0])
        quiet(jobs.extract_book, b)
        return pages_to_rescan(book_id)

    def add_pages(book_id: str, after_key: str, photo_paths: list[str]) -> str:
        """Add photos of missing pages (images or a PDF, in order) after the
        page named by after_key (the "after" key in pages_to_rescan), and read them."""
        from pathlib import Path
        b = lib.get(book_id)
        files = jobs.photos_from([Path(p).expanduser() for p in photo_paths], b.work)
        b.add_pages(after_key, files)
        quiet(jobs.extract_book, b)
        return pages_to_rescan(book_id)
    if not remote:
        server.tool()(replace_page)
        server.tool()(add_pages)

    @server.tool()
    def read_pages(book_id: str) -> str:
        """Run OCR and layout analysis on every page of a book that has not been
        read yet. Slow (several seconds a page); for big books prefer the desktop app."""
        problems = jobs.check_setup()
        if any("Tesseract" in p for p in problems):
            return "Cannot read pages: " + " ".join(problems)
        b = lib.get(book_id)
        quiet(jobs.extract_book, b)
        return json.dumps(b.status(), ensure_ascii=False) + "\n\n" + pages_to_rescan(book_id)

    @server.tool()
    def pages_to_rescan(book_id: str) -> str:
        """Photos the person should take again, if they still have the book:
        pages missing by the printed page numbers, pages out of order or sent
        twice, and pages that read badly (blurred, glare, text cut off at the
        edge, low OCR confidence). Each names the upload image number, the
        file, and the book's printed page. Tell the person; do not stop the
        translation for it."""
        from sefer_ocr import rescan
        b = lib.get(book_id)
        rep = jobs.rescan_report(b)
        if not rep.get("images"):
            return "This book has not been read yet: call read_pages first."
        return rescan.summary(rep) + ("\n\n" + json.dumps(rep["rescan"], ensure_ascii=False) if rep["rescan"] else "")

    @server.tool()
    def get_next_page(book_id: str) -> str:
        """The next page to translate, as a text request: translation instructions,
        what the book is, its glossary, the paragraphs just before (already
        translated) and the paragraphs of this page. Translate them and send the
        JSON object the instructions ask for with save_page."""
        b = lib.get(book_id)
        if not b.status()["extracted"]:
            return "This book has not been read yet: call read_pages first."
        nxt = jobs.next_request(b)
        if nxt is None:
            return "All pages are translated. Call render_book."
        return (f"Book: {b.title}. Page {nxt['page']} ({nxt['pages_left']} pages left).\n"
                "Reply by calling save_page with this page id and ONLY the JSON object "
                "described below.\n\n" + nxt["request"])

    @server.tool()
    def save_page(book_id: str, page: str, answer: str) -> str:
        """Store the translation of one page: the JSON object (as text) that the
        request from get_next_page asks for. Then call get_next_page again."""
        b = lib.get(book_id)
        ok = jobs.save_answer(b, page, answer)
        left = len(jobs.pages_to_translate(b))
        if not ok:
            return (f"Page {page} is not complete: some paragraphs had no translation. "
                    "Call get_next_page to see what is still needed.")
        return f"Saved page {page}. {left} pages left." + (" Call render_book." if not left else "")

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
        key_file.write_text(secrets.token_urlsafe(24), encoding="utf-8")
    key = key_file.read_text(encoding="utf-8").strip()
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
