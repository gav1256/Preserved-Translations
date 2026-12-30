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
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server
    from mcp.server.fastmcp.exceptions import ToolError

GUIDE = """Preserved Translations translates scanned books while keeping each page's
layout. Workflow: list_books -> (read_pages if a book is not read yet) ->
repeat get_next_page / save_page until no page is left -> render_book.
Pages come in reading order with the context of the pages before, so
translate them one at a time, in order. Follow the instructions in each
request exactly, and save each page as soon as it is translated. Tell the
user the PDF path at the end. After read_pages, tell the user which photos
pages_to_rescan asks for (missing, blurred or cut-off pages), by image number
and printed page; they may not be able to rescan, so carry on translating.
read_pages reads a batch at a time: call it again until none is left, and say
how far it is. Before translating a Hebrew book into English, show the person
names_and_terms and ask if they want a change. After translating, show
paragraphs_to_look_at and words_to_look_at (change a word everywhere with
change_word). readers_record says how often each reader was right by the
person's own answers. head_twins lists running heads read two ways, misread
or in pieces (one answer mends every page). unclear_spots groups a word read
the same in several places: one fix_unclear_word call with "places" settles
them. book_overview says where a book stands in one
call. Other editions (clean rebuilt pages, the flowing
edition, facing pages, the website) come from make_outputs; backup_book saves
the whole book as one file. To answer questions about what the person's books
say, use search_books (and page_text to read around a passage), answer only
from the passages, and give the book and page of each point."""

PROMPT = """Translate the book "{title}" with Preserved Translations.
1. list_books: find the book. If it is not read yet, call read_pages until no page is left, and tell me how far it is.
2. Tell me which photos pages_to_rescan asks for, then carry on.
3. Show me names_and_terms for the book and ask if I want a change before you start.
4. Repeat get_next_page / save_page, one page at a time, in order, until no page is left.
5. Show me paragraphs_to_look_at, if any.
6. Call render_book and tell me where the PDF is. Ask if I also want the clean rebuilt pages or a backup."""


GROUP_PLACES = 30     # places of one word group listed at a time (as the app's window shows)


def _reason(e: BaseException, log: str = "") -> str:
    """What went wrong, in words the chat can pass on: the error itself and
    the last lines the pipeline printed before it."""
    from .errors import details, explain, scrub
    plain = explain(e, "the reading or translation step").replace(" Details are in the log below.", "")
    text = f"{plain}\nTechnical: {details(e)}"
    tail = [scrub(ln) for ln in (log or "").splitlines() if ln.strip()][-6:]
    if tail:
        text += "\nLast messages before it:\n" + "\n".join(ln[:300] for ln in tail)
    return text


def _explained(fn):
    """A tool whose failure tells the chat why. The MCP library passes on
    only "Error executing tool <name>" for an ordinary exception; a ToolError
    carries its text."""
    import functools

    @functools.wraps(fn)
    def run(*a, **kw):
        try:
            return fn(*a, **kw)
        except ToolError:
            raise
        except (Exception, SystemExit) as e:  # noqa: BLE001 - every failure gets its reason
            raise ToolError(_reason(e, getattr(e, "pt_log", ""))) from e
    return run


def build(library: Library | None = None, remote: bool = False) -> _Server:
    lib = library or Library()
    server = _Server(name="preserved-translations", instructions=GUIDE)
    _tool = server.tool

    def tool(*a, **kw):     # every tool below explains its failures (_explained)
        deco = _tool(*a, **kw)
        return lambda fn: deco(_explained(fn))
    server.tool = tool

    def quiet(fn, *a, **kw):  # stdio carries the protocol: keep pipeline prints off stdout
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                return fn(*a, **kw)
        except BaseException as e:
            e.pt_log = getattr(e, "pt_log", "") or buf.getvalue()   # what it printed: the reason, often
            raise

    def first_check(b, at_once: int = 40) -> str:
        """A book not checked yet with many page numbers to read from its
        pictures: read them `at_once` at a time (about a second each), so a
        chat call does not run for minutes. "" when the check can be made now."""
        from .errors import Stopped
        if (b.work / "rescan.json").exists() or not (b.work / "layout").is_dir():
            return ""
        left = jobs.numbers_to_read(b)
        if left <= at_once:
            return ""
        seen: list[int] = []

        def progress(done, total, note=""):
            seen.append(int(done))
            if done >= at_once and done < total:
                raise Stopped()
        try:
            jobs.read_page_numbers(b, progress=progress)
        except Stopped:
            pass
        left = jobs.numbers_to_read(b)
        if not left:
            return ""
        return (f"Checking the pages: the printed page numbers are read from the photos, {left} photos "
                "left (about a second each). Call this tool again to go on.")

    @server.tool()
    def list_books() -> str:
        """Books in the Preserved Translations library with their progress
        (pages, how many are read by OCR, translated, and rendered)."""
        return json.dumps([b.status() for b in lib.books()], ensure_ascii=False, indent=1)

    @server.tool()
    def book_overview(book_id: str) -> str:
        """Where one book stands, in one call (what the app's window shows):
        pages read and translated, languages and type, photos to take again,
        unclear spots and words, paragraphs to look at, files made, and the
        next step."""
        return json.dumps(quiet(jobs.book_overview, lib.get(book_id)), ensure_ascii=False, indent=1)

    def _indexes(book_id: str):
        from . import askbooks
        books = [lib.get(book_id)] if book_id else lib.books()
        return [askbooks.book_index(b, *jobs.languages(b)) for b in books]

    @server.tool()
    def search_books(query: str, book_id: str = "", limit: int = 10) -> str:
        """Search the text of the person's books (all of them, or one book_id)
        for passages that fit a question or a few words: to answer questions
        about what the books say, like a notebook of their sources. Each
        passage has its book, page (printed page number when known), heading,
        its own words (OCR text) and its translation. Search with the words the
        book itself would print (Hebrew, Aramaic...) as well as English; search
        again with other words when nothing fits. Answer only from what the
        passages say, and give the book and page of each point."""
        from dataclasses import asdict
        from . import askbooks
        found = askbooks.search(_indexes(book_id), query, limit=max(1, min(int(limit or 10), 40)))
        if not found:
            return "Nothing found. Try other words: the book's own spelling, a shorter form, or English."
        return json.dumps([{k: v for k, v in asdict(p).items() if k != "n"} for p in found],
                          ensure_ascii=False, indent=1)

    @server.tool()
    def page_text(book_id: str, page: str) -> str:
        """The whole text of one page of a book, paragraph by paragraph (its
        own words and their translation): to read around a passage that
        search_books found. page: the page's "stem" from search_books."""
        from . import askbooks
        ix = askbooks.book_index(lib.get(book_id), *jobs.languages(lib.get(book_id)))
        ps = [p for p in ix.passages if p.stem == page]
        if not ps:
            raise ToolError(f"no page {page!r} with text in this book (use the stem search_books gives)")
        return json.dumps({"book": ix.title, "page": ps[0].page,
                           "paragraphs": [{"heading": p.heading, "text": p.text, "translation": p.translation}
                                          for p in ps]}, ensure_ascii=False, indent=1)

    def import_book(path: str, title: str = "") -> str:
        """Add a book to the library from a file on this computer: a Sefer Scanner
        package (.zip or its folder), a PDF, a page image, or a folder of page
        images. A folder of book folders adds each sub-folder as its own book
        (then a list is returned)."""
        from pathlib import Path
        books = quiet(lib.import_any, [Path(path).expanduser()], title or None)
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
    def read_pages(book_id: str, pages: int = 20) -> str:
        """Run OCR and layout analysis on the pages of a book not read yet, up
        to `pages` at a time (several seconds a page). Call again until the
        answer says no page is left; tell the person how far it is."""
        from .errors import Stopped
        problems = jobs.check_setup()
        if any("Tesseract" in p for p in problems):
            return "Cannot read pages: " + " ".join(problems)
        b = lib.get(book_id)
        seen: list[int] = []

        def progress(done, total, name=""):
            seen.append(int(done))
            if pages > 0 and seen[-1] - seen[0] >= pages - 1 and done < total:
                raise Stopped()
        try:
            quiet(jobs.extract_book, b, progress=progress)
        except Stopped:
            st = b.status()
            left = max(0, st["pages"] - st["extracted"])
            return (f"Read {st['extracted']} of {st['pages']} pages" + (f"; {left} left" if left else "")
                    + ". Call read_pages again to go on.")
        except (Exception, SystemExit) as e:  # noqa: BLE001 - the reason, and what is saved
            st = b.status()
            raise ToolError(f"Reading stopped with an error after {st['extracted']} of {st['pages']} pages "
                            "(the pages read are saved; calling read_pages again goes on from there).\n"
                            + _reason(e, getattr(e, "pt_log", ""))) from e
        return ("No page is left to read.\n" + json.dumps(b.status(), ensure_ascii=False)
                + "\n\n" + pages_to_rescan(book_id))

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
        wait = first_check(b)
        if wait:
            return wait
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

    # --- what the desktop app can do, for a person who works from the chat --------
    @server.tool()
    def names_and_terms(book_id: str) -> str:
        """How this book's translation writes the Divine name, names of people
        and places, Torah terms, pronunciation and references: the choice made
        for each and the choices there are. Sent to the translator with every page."""
        from .prompt import CONVENTION_LABELS
        b = lib.get(book_id)
        conv = jobs.book_conventions(b)
        out = {"applies": jobs.conventions_apply(b), "choices": {
            k: {"what": label, "now": conv.get(k, ""), "can_be": opts} for k, (label, opts) in CONVENTION_LABELS.items()}}
        own = {k: v for k, v in conv.items() if k not in CONVENTION_LABELS}
        if own:
            out["own_rules"] = own
        if not out["applies"]:
            out["note"] = ("These are for a book in Hebrew letters translated into English with the General "
                           "type; this book does not use them.")
        return json.dumps(out, ensure_ascii=False, indent=1)

    @server.tool()
    def set_names_and_terms(book_id: str, choices: dict) -> str:
        """Change choices from names_and_terms, e.g. {"divine_name": "g-d",
        "pronunciation": "ashkenazi"}. A value may be one of the listed choices,
        the person's own sentence, or "" for no rule. Pages already translated
        stay as they are. Only on the person's word."""
        from .prompt import CONVENTION_LABELS
        b = lib.get(book_id)
        conv = dict(jobs.book_conventions(b))
        for k, v in (choices or {}).items():
            k = str(k).strip().lower().replace(" ", "_")
            if not k or len(k) > 40 or not isinstance(v, (str, type(None))):
                return f"Not saved: {k!r} needs a text value."
            v = (v or "").strip()
            if len(v) > 400:
                return f"Not saved: the rule for {k} is too long (400 letters at most)."
            opts = CONVENTION_LABELS.get(k, ("", {}))[1]
            conv[k] = v.lower() if v.lower() in opts else v
        jobs.set_conventions(b, conv)
        return "Saved. " + json.dumps(jobs.book_conventions(b), ensure_ascii=False)

    @server.tool()
    def word_list(book_id: str, find: str = "") -> str:
        """The book's word list (glossary): each name or term as the book
        prints it and the one way the translation writes it; once pages are
        translated also "uses" (paragraphs that have the word), "kept" (how
        many of them have this wording) and "also_written" (other wordings
        the translator proposed, with how often). find: only lines that hold
        this text. At most 300 lines are returned."""
        from . import terms
        rows = terms.list_with_usage(lib.get(book_id))
        f = find.strip().lower()
        hits = [t for t in rows if not f or f in f"{t.get('source', '')} {t.get('target', '')} {t.get('note', '')}".lower()]
        out = []
        for t in hits[:300]:
            row = {k: t[k] for k in ("source", "target", "note") if t.get(k)}
            if t.get("uses"):
                row.update(uses=t["uses"], kept=t["kept"])
            if t.get("variants"):
                row["also_written"] = [{"target": v["target"], "times": v.get("n", 1)} for v in t["variants"][:5]]
            out.append(row)
        return json.dumps({"words": len(rows), "shown": len(out), "list": out}, ensure_ascii=False)

    @server.tool()
    def words_to_look_at(book_id: str) -> str:
        """Words of the word list the person should look at, the most pressing
        first: the translator also wrote the word another way, or paragraphs
        that have the word do not have the list's wording. Each: the word, its
        wording now, uses and kept, also_written, why, and (when a change is
        worth offering) "suggest" with "cost": paragraphs replaced at once and
        paragraphs to translate again. Show them to the person; change a word
        with change_word only on their word."""
        from . import terms
        b = lib.get(book_id)
        offers = {terms._norm(c["source"]): c for c in terms.suggestions(b)}
        out = []
        for c in terms.conflicts(b)[:60]:
            c = offers.get(terms._norm(c["source"]), c)
            row = {"source": c["source"], "target": c["target"], "set_by": c["by"], "uses": c["uses"],
                   "kept": c["kept"], "why": c["why"],
                   "also_written": [{"target": v["target"], "times": v.get("n", 1)} for v in c["variants"][:5]],
                   "not_followed_in": c["missed"][:20]}
            if c.get("cost"):
                row["suggest"] = c["suggest"]
                row["cost"] = {"replaced_at_once": c["cost"]["in_place"], "to_translate_again": c["cost"]["again"],
                               "requests_about": c["cost"]["pages"]}
            out.append(row)
        return json.dumps(out, ensure_ascii=False, indent=1) if out else "No words to look at."

    @server.tool()
    def change_word(book_id: str, source: str, target: str, note: str = "") -> str:
        """Change how a word of the word list is written, in the pages already
        translated too: the new wording is put in place of the old one wherever
        the old one stands as written (no model), and the answer lists the
        paragraphs that have the word and still not its wording
        ("to_translate_again": translate each of those pages again with
        translate_page_again, or leave them: they are in paragraphs_to_look_at).
        Only on the person's word. For a word not in the list, or to remove
        one, use set_word."""
        from . import terms
        b = lib.get(book_id)
        if len(source) > 200 or len(target) > 200 or len(note) > 400 or not target.strip():
            return "Not saved: give the word and its new wording (200 letters at most)."
        if not any(terms._norm(t["source"]) == terms._norm(source) for t in terms.list_terms(b)):
            return f"{source!r} is not in the word list: add it with set_word."
        r = quiet(terms.change_term, b, source, target, note)
        return json.dumps({"was": r["old"], "now": " ".join(target.split()),
                           "replaced": {"paragraphs": r["replaced"]["paragraphs"], "places": r["replaced"]["places"],
                                        "pages": r["replaced"]["pages"]},
                           "to_translate_again": r["to_translate_again"][:80]}, ensure_ascii=False)

    @server.tool()
    def readers_record(book_id: str) -> str:
        """How often each reader was right in this book, by the person's own
        answers for unclear words and spots, and what that changed in what is
        settled without asking ("lines": sentences to show the person). Also
        "to_check": how many words and spots (headings) were settled without
        asking and not checked yet, with a sample of up to 10 (page key,
        spot, line and word (-1 for a whole spot), the text as settled, what
        OCR read, the line around it). Ask the person about each and call
        check_settled_word."""
        from . import gold, heads
        b = lib.get(book_id)
        rep = gold.report(b)
        left = gold.settled(b)
        smp = [{"page_key": e["where"]["key"], "spot": e["seg"], "line": e.get("line", -1), "word": e.get("word", -1),
                "settled_as": e["ocr"], "ocr_read": e["was"],
                "in_line": jobs.word_context(b, e) if e["action"] == "settled" else e["ocr"],
                **({"joined": True} if e["action"] == "settled-spot" and heads.join_note(b, e["where"]["key"], e["seg"])
                   else {})}
               for e in gold.sample(b, 10)]
        return json.dumps({"lines": rep["lines"] or ["No record yet. It starts with the person's first answers."],
                           "changed": rep["policy"], "to_check": len(left), "sample": smp},
                          ensure_ascii=False, indent=1)

    @server.tool()
    def check_settled_word(book_id: str, page_key: str, spot: str, line: int, word: int, text: str = "",
                           split_back: bool = False) -> str:
        """The person looked at a word or spot that was settled without
        asking (from readers_record "sample"; a whole spot has line and word
        -1): text empty = it is right; otherwise what the person says is
        printed (never your own guess). It counts in the record of the rule
        that settled it. A sample row with "joined": true is a line joined
        from boxes: split_back true when the person says the join is wrong."""
        from . import gold, heads
        b = lib.get(book_id)
        e = next((e for e in gold.settled(b) if e["where"]["key"] == page_key and e["seg"] == spot
                  and e.get("line", -1) == line and e.get("word", -1) == word), None)
        if e is None:
            return "No such settled word or spot: see readers_record."
        if split_back:
            if e["action"] != "settled-spot" or quiet(heads.unjoin, b, page_key, spot) != "split":
                return "Not split: this is not a joined line that can be split back. Give the text instead."
            return "Split back into the boxes it was joined from; it is not joined again."
        text = " ".join(text.split())
        if len(text) > (60 if e["action"] == "settled" else 400):
            return "Not saved: give only what is printed there."
        if not quiet(gold.check_settled, b, e, text or None):
            return "Not saved: the page was read again since. See readers_record."
        return "Noted as right." if not text or text == e["ocr"] else "Saved. The page will be translated again."

    @server.tool()
    def update_book(book_id: str, apply: bool = False) -> str:
        """A book read by an older version of DafLingo brought up to date
        without reading any page again (quote marks of abbreviations, note
        numbers joined to their notes, notes moved to the footnotes, page
        links). Call it first with apply false: "lines" says in plain words
        what would change; show that to the person. Only when they agree,
        call it again with apply true. Translated paragraphs whose words
        changed are then listed by paragraphs_to_look_at ("flagged");
        pages whose paragraphs changed are translated again ("again":
        get_next_page hands them out)."""
        from . import update
        b = lib.get(book_id)
        if not (b.work / "layout").is_dir():
            return "This book's pages are not read yet."
        if not apply:
            rep = quiet(update.preview, b)
            return json.dumps({"needed": rep["needed"], "lines": rep["lines"], "pages": len(rep["changed"]),
                               "translated_pages_with_changed_words": rep["text_pages"],
                               "translated_pages_to_translate_again": rep["again_pages"]}, ensure_ascii=False, indent=1)
        rep = quiet(update.apply, b)
        return json.dumps({"lines": rep["lines"], "pages": len(rep["changed"]), "flagged": rep["flagged"][:80],
                           "again": rep["again"]}, ensure_ascii=False, indent=1)

    @server.tool()
    def set_word(book_id: str, source: str, target: str = "", note: str = "") -> str:
        """Add a word to the book's word list or change how it is written
        (source: as the book prints it; target: as the translation writes it).
        An empty target removes the word. Later pages follow the list."""
        from . import terms
        b = lib.get(book_id)
        if len(source) > 200 or len(target) > 200 or len(note) > 400:
            return "Not saved: too long."
        if not target.strip():
            return "Removed." if terms.remove_term(b, source) else f"{source!r} is not in the word list."
        try:
            return f"{terms.set_term(b, source, target, note).capitalize()}: {source} = {target}"
        except ValueError as e:
            return f"Not saved: {e}"

    @server.tool()
    def paragraphs_to_look_at(book_id: str) -> str:
        """Paragraphs the free check still doubts after translating (left
        untranslated, much shorter than the original, a word the book's names
        and terms rule out...): page, paragraph, the original, the translation
        and why. Show them to the person."""
        rows = jobs.flag_rows(lib.get(book_id))
        if not rows:
            return "No paragraphs to look at."
        cut = lambda t: t if len(t) <= 600 else t[:600] + "…"
        return json.dumps([{"page": r["page"], "paragraph": r["para"], "source": cut(r["source"]),
                            "translation": cut(r["translation"]), "why": r["reasons"]} for r in rows[:60]],
                          ensure_ascii=False, indent=1) + (f"\n({len(rows) - 60} more)" if len(rows) > 60 else "")

    @server.tool()
    def paragraph_is_fine(book_id: str, page: str, paragraph: str) -> str:
        """Take a paragraph off the paragraphs_to_look_at list (the person
        looked and it is fine)."""
        b = lib.get(book_id)
        row = next((r for r in jobs.flag_rows(b) if r["page"] == page and r["para"] == paragraph), None)
        if row is None:
            return "That paragraph is not on the list."
        jobs.dismiss_flag(b, row)
        return f"Taken off the list. {len(jobs.flag_rows(b))} left."

    @server.tool()
    def translate_page_again(book_id: str, page: str) -> str:
        """Set one page's translation aside (kept in the book's work folder,
        audit/earlier) so that get_next_page hands the page out again."""
        from .translate import forget_page_answers
        b = lib.get(book_id)
        if "/" in page or "\\" in page or not (b.work / "layout" / f"{page}.json").exists():
            return f"No page {page!r} in this book."
        if jobs.set_page_aside(b, page) is None:
            return f"Page {page} has no translation yet: call get_next_page."
        forget_page_answers(b.work, page)
        for f in (b.work / "answers").glob(f"{page}*.json") if (b.work / "answers").is_dir() else []:
            if f.stem == page or f.stem.startswith(page + "~"):
                f.unlink()                       # the chat's own earlier answer would be taken in again
        (b.work / "requests" / "next.json").unlink(missing_ok=True)
        return f"Page {page} is set aside. Call get_next_page."

    @server.tool()
    def unclear_spots(book_id: str) -> str:
        """Places the OCR could not read with confidence. "spots": whole
        boxes (page key, spot id, what OCR read, suggestions). "words":
        single words (page key, spot, line, word, what OCR read, the line
        with the word in [[ ]], suggestions, "same": how many more OCR read
        just so). "word_groups": a word read the same in several places:
        "ocr_read", "places", "book_writes" (the book's spelling, if
        offered), "where": each place with its line. Text only. Ask the
        person what is printed, then call set_spot_text or
        fix_unclear_word (for a group: with "places", one answer for all)."""
        from . import spots
        b = lib.get(book_id)
        wait = first_check(b)
        if wait:
            return wait
        rep = jobs.rescan_report(b)
        found = [e for e in rep.get("rescan", []) if e.get("action") == "unclear"]
        rows = jobs.word_rows(b, rep, limit=60)
        if not found and not rows:
            return "No unclear spots."
        out = [{"page_key": e["where"]["key"], "spot": e["seg"], "printed_page": e["where"].get("printed"),
                "file": e["where"].get("file"), "ocr_read": e.get("ocr", ""),
                "suggestions": spots.suggestions_for(b, e)} for e in found[:80]]
        more = f"\n({len(found) - 80} more)" if len(found) > 80 else ""
        if not rows:                                # as before: a plain list of spots
            return json.dumps(out, ensure_ascii=False, indent=1) + more
        n = jobs.word_count(b, rep)
        place = lambda e: {"page_key": e["where"]["key"], "spot": e["seg"], "line": e["line"],  # noqa: E731
                           "word": e["word"], "printed_page": e["where"].get("printed")}
        ws = [{**place(e), "file": e["where"].get("file"),
               "ocr_read": e["ocr"], "in_line": jobs.word_context(b, e),
               "suggestions": [{"text": x["text"], "by": x["by"]} for x in spots.word_suggestions(b, e)],
               "same": len(jobs.same_words(b, e, rep))} for e in rows if not e.get("group")]
        groups = []
        for e in rows:
            if not e.get("group"):
                continue
            g = {"ocr_read": e.get("core") or e["ocr"], "places": len(e["group"])}
            if e.get("offer"):
                g["book_writes"] = e.get("core_offer") or e["offer"]
            sg = [{"text": x["text"], "by": x["by"]} for x in spots.word_suggestions(b, e)]
            if sg:
                g["suggestions"] = sg
            g["where"] = [{**place(x), "reads": x["ocr"], "in_line": jobs.word_context(b, x)}
                          for x in e["group"][:GROUP_PLACES]]
            if len(e["group"]) > GROUP_PLACES:
                g["more_places"] = len(e["group"]) - GROUP_PLACES     # listed after these are answered
            groups.append(g)
        shown = len(ws) + sum(len(e["group"]) for e in rows if e.get("group"))
        res = {"spots": out, "words": ws}
        if groups:
            res["word_groups"] = groups
        return json.dumps(res, ensure_ascii=False, indent=1) + more + \
            (f"\n({n - shown} more words; the least sure are listed)" if n > shown else "")

    @server.tool()
    def fix_unclear_word(book_id: str, page_key: str, spot: str, line: int, word: int, text: str,
                         also_same: bool = False, places: list[dict] | None = None) -> str:
        """Set ONE unclear word (from unclear_spots) to what the person
        says is printed (never your own guess). The same text as ocr_read
        means "it is right as read". also_same: the person agreed to give
        the same answer to the other words OCR read just so ("same").
        places: more places of the same word_groups entry ({"page_key",
        "spot", "line", "word"} each) the person answered for after seeing
        their lines: one call settles the group. Give the word without the
        comma or bracket beside it; each place keeps its own."""
        b = lib.get(book_id)
        every = jobs.unclear_words(b, limit=None)
        at = lambda k, s_, ln, w: next((e for e in every if e["where"]["key"] == k and e["seg"] == s_  # noqa: E731
                                        and e["line"] == ln and e["word"] == w), None)
        e = at(page_key, spot, line, word)
        if e is None:
            return "No such unclear word: see unclear_spots."
        text = " ".join(text.split())
        if not text or len(text) > 60:
            return "Not saved: give the one word printed there."
        if places:
            core = jobs.word_edges(e["ocr"])[1]
            group, missing = [e], 0
            for pl in places:
                try:
                    x = at(str(pl["page_key"]), str(pl["spot"]), int(pl["line"]), int(pl["word"]))
                except (KeyError, TypeError, ValueError):
                    return 'Not saved: each of places needs "page_key", "spot", "line" and "word".'
                if x is None:
                    missing += 1
                elif jobs.word_edges(x["ocr"])[1] != core:
                    return (f"Not saved: OCR read “{x['ocr']}” on {x['where']['key']}, not “{core}”: places takes "
                            "the places of one word_groups entry.")
                elif all(x is not y for y in group):
                    group.append(x)
            same = jobs.word_edges(text)[1] == core
            from . import spots
            plain = spots.plain_words(b)
            # "right as read" for every place of the word (as far as they are listed at a time) teaches the book
            # that the word stands without a quote mark; for some of them only, the offers go on
            all_of = sum(1 for x in every if jobs.word_edges(x["ocr"])[1] == core
                         and bool(x.get("offer")) == bool(e.get("offer")))
            n = quiet(jobs.fix_group, b, group, text, "right as read (chat)" if same else "typed (chat)",
                      len(group) >= min(all_of, GROUP_PLACES))
            if not n:
                return "Not saved: none of the places could be set (the pages were read again since). See unclear_spots."
            return ((f"Kept as read in {n} place{'' if n == 1 else 's'}." if same else
                     f"Saved in {n} place{'' if n == 1 else 's'}. Those pages will be translated again.")
                    + spots.stopped_text(spots.plain_words(lib.get(book_id)) - plain)
                    + (f" {len(group) - n} could not be set (the page was read again since)." if n < len(group) else "")
                    + (f" {missing} of the places are not on the list (any more)." if missing else ""))
        same = text == e["ocr"]
        like = jobs.same_words(b, e)
        ok, n = quiet(jobs.fix_words_like, b, e, text, "right as read (chat)" if same else "typed (chat)",
                      like if also_same else [])
        if not ok:
            return "Not saved: the page was read again since. See unclear_spots."
        more = (f" And {n} more like it." if n else
                f" OCR read {len(like)} more unclear words just the same way: ask the person whether they get "
                "the same answer, then call again for one of them with also_same true." if like else "")
        return ("Kept as read." if same else "Saved. The page will be translated again.") + more

    @server.tool()
    def head_twins(book_id: str) -> str:
        """Questions on the running heads, one answer each for the whole
        book. "words": readings one letter apart, on many pages
        ("word_list_prefers" is a hint). "read_like_it": rarer readings in
        the same place, likely the same word misread; with one word only,
        the question is about these. "whole_head": a head some pages have
        in pieces or cut ("read_as": each way it was read).
        "two_heads_in_one_box": two heads read as one line (split on
        yes). "boxes_of_one_sign": head boxes reading "-", "₪" or one
        letter: ornaments or specks (dropped on yes). Ask the person what
        is printed, then call answer_head_twin."""
        from . import heads
        b = lib.get(book_id)
        got = []
        for t in heads.twins(b):
            if t.get("kind") in ("signs", "double"):
                got.append({"twin": t["id"], "pages": t["pages"],
                            "boxes_of_one_sign" if t["kind"] == "signs" else "two_heads_in_one_box":
                            [{"form": f["read"], "pages": len(f["places"]), "first_page": f["places"][0][0],
                              **({"heads": f["heads"]} if f.get("heads") else {})} for f in t["forms"]]})
                continue
            if t.get("kind") == "whole":
                got.append({"twin": t["id"], "whole_head": t["head"], "pages": t["pages"],
                            "read_as": [{"form": f["read"], "how": f["how"], "pages": len(f["places"]),
                                         "first_page": f["places"][0][0]} for f in t["forms"]]})
                continue
            e = {"twin": t["id"], "words": [{"word": w, "pages": t["pages"][w], "first_page": t["keys"][w][0]}
                                            for w in t["words"]], "word_list_prefers": t["suggest"]}
            if t.get("like"):
                e["read_like_it"] = [{"word": w, "pages": t["pages"][w], "first_page": t["keys"][w][0]}
                                     for w in t["like"]]
            if len(t["words"]) == 1:
                e.pop("word_list_prefers")
            got.append(e)
        return json.dumps(got, ensure_ascii=False, indent=1) if got else "No running head is read two ways."

    @server.tool()
    def dropped_head_boxes(book_id: str, bring_back: list[str] | None = None,
                           never_drop: list[str] | None = None) -> str:
        """Head boxes of one sign dropped by an answer to "boxes_of_one_sign"
        (each: "place" = page key and box id, "read" = the sign). If the
        person says one held a letter, number or sign of the page, call
        again with bring_back = its places: the box is put back as read and
        is not dropped again. never_drop = signs the person wants kept on
        the pages read later."""
        from . import heads
        b = lib.get(book_id)
        if never_drop:
            new = heads.never_drop(b, [str(x).strip() for x in never_drop])
            if not bring_back:
                return ("Not dropped on the pages read from now on: " + ", ".join(new) + ".") if new else \
                    "Those signs were not dropped already."
        if bring_back:
            want = [tuple(str(x).split(":", 1)) for x in bring_back if ":" in str(x)]
            have = {(e["key"], e["id"]) for e in heads.dropped_boxes(b)}
            bad = [":".join(w) for w in want if w not in have]
            if bad or not want:
                return "Not brought back: no such dropped box: " + ", ".join(bad or map(str, bring_back)) + "."
            r = heads.bring_back(b, [list(w) for w in want])
            return (f"{r['back']} box{'' if r['back'] == 1 else 'es'} put back in the running heads of "
                    f"{len(r['pages'])} page{'' if len(r['pages']) == 1 else 's'}.")
        got = [{"place": f"{e['key']}:{e['id']}", "read": e["text"]} for e in heads.dropped_boxes(b)]
        return json.dumps(got, ensure_ascii=False, indent=1) if got else "No head box was dropped."

    @server.tool()
    def answer_head_twin(book_id: str, twin: str = "", printed: str = "", same_word: list[str] | None = None,
                         other_heads: list[str] | None = None, undo: bool = False) -> str:
        """The person's answer for one head_twins entry (never your own
        guess). printed = the word they say is printed (one of "words");
        empty = more than one is printed (not asked again). same_word:
        readings of "read_like_it" that are that word misread (mended);
        other_heads: heads of their own (left). "whole_head": same_word =
        forms where the whole head is printed. "two_heads_in_one_box" /
        "boxes_of_one_sign": same_word = forms to split / drop.
        undo=true (no twin): take back the last answer, when the person
        asks (the last 5 are kept)."""
        from . import heads
        b = lib.get(book_id)
        if undo:
            return heads.said_undo(quiet(heads.undo_answer, b))
        t = next((t for t in heads.twins(b) if t["id"] == twin), None)
        if t is None:
            return "No such entry: see head_twins."
        same, other = [" ".join(str(x).split()) for x in same_word or []], \
            [" ".join(str(x).split()) for x in other_heads or []]
        if t.get("kind") in ("whole", "signs", "double"):
            ids = {f["read"]: f["id"] for f in t["forms"]}
            if t["kind"] == "signs":             # a sign is given as it is ("-"), no spaces to tidy
                same, other = ["".join(x.split()) for x in same], ["".join(x.split()) for x in other]
            bad = [x for x in same + other if x not in ids]
            if bad or not (same or other):
                return "Not saved: same_word and other_heads take the forms listed: " + "; ".join(ids) + "."
            r = quiet(heads.answer_forms, b, t, [ids[x] for x in same], [ids[x] for x in other])
            return heads.said_forms(t, r, same)
        printed = " ".join(printed.split())
        if printed and printed not in t["words"]:
            return "Not saved: printed must be one of " + ", ".join(t["words"]) + ", or empty."
        bad = [x for x in same + other if x not in (t.get("like") or [])]
        if bad:
            return "Not saved: not among read_like_it: " + ", ".join(bad) + "."
        if same and not printed:
            return "Not saved: same_word needs printed (the word those readings are)."
        if len(t["words"]) == 1 and not (same or other):
            return "Not saved: say which of read_like_it are the same word (same_word) and which are other heads."
        r = quiet(heads.answer, b, t, printed, same, other)
        if not printed and len(t["words"]) == 1:
            return "Noted: they are other heads. Not asked again." + heads.said_rest(r)
        return heads.said(r, printed)

    @server.tool()
    def set_spot_text(book_id: str, page_key: str, spot: str, text: str) -> str:
        """Set the text of an unclear spot to what the person says is printed
        there (never your own guess). The page is translated again."""
        b = lib.get(book_id)
        e = next((e for e in jobs.rescan_report(b).get("rescan", []) if e.get("action") == "unclear"
                  and e["where"]["key"] == page_key and e["seg"] == spot), None)
        if e is None:
            return "No such unclear spot: see unclear_spots."
        if not text.strip() or len(text) > 2000:
            return "Not saved: give the text printed there."
        also = jobs.same_misreads(b, e)
        done = quiet(jobs.fix_spot, b, e, text, "typed (chat)", also)
        return "Saved." + (f" The same text was put on {len(done)} other spot(s) read the same way." if done else "")

    @server.tool()
    def set_book(book_id: str, target: str = "", style: str = "", script: str = "", notes: str = "",
                 series: str = "", also: str = "", instructions: str = "") -> str:
        """Change a book's settings; empty keeps a field. target: language to
        translate into. style: type id. script: what the book is printed in.
        notes: what the book is (sent with every page). series: a name shared
        by books of one print ("-" removes). also: up to two other languages,
        comma-separated script ids ("yiddish,english"), "auto" or "none".
        instructions: how the person wants the translation written, sent
        with every request ("-" clears).
        Call with only book_id to see the choices; "pages_read_as" is
        the script the read pages point to, when it is not the book's: ask
        the person before setting it."""
        from .scripts import SCRIPTS
        from .scripts import also as also_of
        from .styles import STYLES
        b = lib.get(book_id)
        if style and style not in STYLES:
            return "No such type. Types: " + ", ".join(f"{k} ({v.label})" for k, v in STYLES.items())
        if script and script != "auto" and script not in SCRIPTS:
            return "No such script. Scripts: auto, " + ", ".join(f"{k} ({v.label})" for k, v in SCRIPTS.items())
        slots = None
        if also.strip():
            slots = [x.strip().lower() for x in also.split(",") if x.strip()]
            if len(slots) > 2 or any(x not in SCRIPTS and x not in ("auto", "none") for x in slots):
                return ("Not saved: also takes up to two of auto, none, " + ", ".join(SCRIPTS) + ".")
            slots = (slots * 2)[:2] if slots in (["auto"], ["none"]) else (slots + ["none"])[:2]
        if max(len(target), len(notes) // 10, len(series)) > 60:
            return "Not saved: too long."
        changes = {k: v.strip() for k, v in (("target", target), ("style", style), ("script", script),
                                             ("notes", notes)) if v.strip()}
        if series.strip():
            changes["series"] = "" if series.strip() == "-" else " ".join(series.split())
        if slots is not None:
            changes["also"] = slots
        old = jobs.ocr_options(b)
        if changes:
            b.save_info(**changes)
        if instructions.strip():
            jobs.set_style_instructions(b, "" if instructions.strip() == "-" else instructions)
        src, tgt = jobs.languages(b)
        info = b.info
        out = {"from": src, "into": tgt, "style": info.get("style") or "general", "script": info.get("script") or "auto",
               "notes": info.get("notes", ""), "series": info.get("series", ""), "styles": list(STYLES),
               "scripts": ["auto", *SCRIPTS], "also": [sc.id for sc in also_of(info)],
               "also_found": info.get("also_detected") or [],
               "instructions": info.get("instructions") or "", "instructions_sent": jobs.style_instructions(b)}
        sg = jobs.script_suggestion(b)
        if sg:      # the person decides: tell them, and set script only if they say so
            out["pages_read_as"] = {"script": sg["script"], "label": sg["label"], "needs_reading_again": sg["reread"]}
        if changes and jobs.ocr_options(b) != old and b.status()["extracted"]:
            out["note"] = ("The pages were read with the models for another script. Reading them again is done "
                           "in the desktop app (pick the script there).")
        return json.dumps(out, ensure_ascii=False)

    @server.tool()
    def make_outputs(book_id: str, kinds: list[str]) -> str:
        """Make editions of a book and return their paths on this computer.
        kinds, any of: "pdf" (translation over the scans, as render_book),
        "facing" (original facing translation, set in place), "facing_flow"
        (each scanned page facing its translation at a reading size; long
        pages run over, a margin line shows the lines), "rebuild" (the original set on
        clean new pages, PDF + Word), "rebuild_translation" (the translation
        on clean pages), "flow" (the translation as running text at a reading
        size, PDF + Word), "website" (the reading website of the library)."""
        from .library import slugify
        b = lib.get(book_id)
        known = ("pdf", "facing", "facing_flow", "rebuild", "rebuild_translation", "flow", "website")
        bad = [k for k in kinds if k not in known]
        if bad or not kinds:
            return f"Unknown kind {bad[0]!r}. " * bool(bad) + "Kinds: " + ", ".join(known)
        if not b.status()["extracted"]:
            return "This book has not been read yet: call read_pages first."
        out, problems = {}, []
        for k in dict.fromkeys(kinds):
            try:
                if k == "pdf":
                    out[k] = [str(quiet(jobs.render_book, b))]
                elif k == "facing":
                    from .facing import facing, to_facing_pdf
                    from .native import load_fribidi
                    load_fribidi()
                    if not b.status()["rendered"]:
                        quiet(jobs.render_book, b)
                    pages, rtl = quiet(facing, b.work)
                    if not pages:
                        raise RuntimeError("no translated pages yet")
                    pdf = b.root / f"{slugify(b.title)}-facing.pdf"
                    quiet(to_facing_pdf, pages, pdf, rtl)
                    out[k] = [str(pdf)]
                elif k == "facing_flow":
                    out[k] = [str(quiet(jobs.facing_book, b))]
                elif k in ("rebuild", "rebuild_translation"):
                    if k == "rebuild_translation" and not b.status()["translated"]:
                        raise RuntimeError("no translated pages yet")
                    out[k] = [str(p) for p in quiet(jobs.rebuild_book, b, "original" if k == "rebuild" else "translation")]
                elif k == "flow":
                    import shutil

                    from .rebuild import rebuild
                    if not b.status()["translated"]:
                        raise RuntimeError("no translated pages yet")
                    res = quiet(rebuild, b.work, "translation", title=b.title, flow=True, progress=lambda m: None)
                    out[k] = []
                    for key, ext in (("pdf", ".pdf"), ("docx", ".docx")):
                        if res.get(key):
                            dst = b.root / f"{slugify(b.title)}-flowing{ext}"
                            shutil.copyfile(res[key], dst)
                            out[k].append(str(dst))
                else:
                    out[k] = [str(quiet(jobs.make_website, lib))]
            except Exception as e:  # noqa: BLE001 - one edition failing must not lose the others
                from .errors import scrub
                problems.append(f"{k}: {scrub(str(e))}")
        return json.dumps({"made": out, **({"problems": problems} if problems else {})}, ensure_ascii=False, indent=1)

    @server.tool()
    def backup_book(book_id: str, pictures: bool = True) -> str:
        """Save everything made for a book in one file (settings, names and
        terms, word list, fixes, translations; with pictures: the page images
        too, to move the book to another computer). Returns the file's path,
        under the library's _backups folder."""
        from . import backup
        b = lib.get(book_id)
        dest = backup._stamped(lib.root, b.id, "backup")
        return f"Wrote {backup.export_book(b, dest, pictures=bool(pictures))}"

    def find_page_pictures(book_id: str, folder: str = "", start: str = "", at_once: int = 80) -> str:
        """Find the pictures of pages that have none (a backup brought in
        without pictures) among the photos in FOLDER on this computer
        (empty: the folder found beside the backup). Each photo is matched
        by the page's text lines and put in place. Looks at AT_ONCE pages
        per call (about 0.3 s each), from page key START; the answer says
        where to go on."""
        from pathlib import Path

        from . import pictures
        b = lib.get(book_id)
        folder = folder or b.info.get("photos_folder") or ""
        if not folder or not Path(folder).expanduser().is_dir():
            return "Give the folder with the book's photos (folder)."
        left = [k for k in pictures.missing(b) if k >= start] if start else pictures.missing(b)
        if not left:
            return "Every page of this book has its picture." if not start else "No page from there lacks one."
        n = max(1, min(int(at_once or 80), 400))
        r = quiet(pictures.find_in_folder, b, Path(folder).expanduser(), keys=left[:n])
        more = left[n:]
        return pictures.said(r) + (f" {len(more)} more pages without a picture: call again with start=\"{more[0]}\"."
                                   if more else "")

    def restore_backup(path: str, if_exists: str = "ask") -> str:
        """Bring a book backup file (.daflingo.zip on this computer) into the
        library. If the book is already there nothing is changed and the
        answer says so: ask the person, then call again with if_exists
        "replace" (the book as it was is copied first) or "copy" (added as a
        second book)."""
        from pathlib import Path

        from . import backup
        from .library import PackageError
        if if_exists not in ("ask", "replace", "copy"):
            return 'if_exists is "ask", "replace" or "copy".'
        try:
            res = backup.restore(lib, Path(path).expanduser(), if_exists)
        except backup.BookExists as e:
            return (f"“{e.title}” is already in the library; nothing was changed. Ask the person: replace it "
                    'with the backup (if_exists "replace") or add the backup as a second book ("copy")?')
        except (PackageError, OSError) as e:
            return f"Not brought back: {e}"
        return json.dumps({"replaced": res["replaced"], "book": res["book"].status(),
                           "kept_copy": str(res["kept"]) if res["kept"] else None, "notes": res["notes"],
                           "photos_near": res.get("photos_near")}, ensure_ascii=False)
    if not remote:
        server.tool()(restore_backup)
        server.tool()(find_page_pictures)

    @server.prompt()
    def translate_a_book(title: str) -> str:
        """Translate a book of the library, step by step."""
        return PROMPT.format(title=title)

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
