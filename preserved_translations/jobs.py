"""The pipeline steps for one library book, shared by the desktop app and the
MCP server: read the pages (OCR + layout), translate, put the translation back
into the pages and write the PDF."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from .library import Book


def find_tesseract(extra: str | None = None) -> str | None:
    """Path of the tesseract program; adds its folder to PATH so sefer_ocr finds it."""
    cands = [extra] if extra else []
    cands += [shutil.which("tesseract"),
              r"C:\Program Files\Tesseract-OCR\tesseract.exe",
              r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
              "/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract", "/usr/bin/tesseract"]
    for c in cands:
        if c and Path(c).is_file():
            d = str(Path(c).parent)
            if d not in os.environ.get("PATH", "").split(os.pathsep):
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            return c
    return None


def check_setup(tesseract: str | None = None) -> list[str]:
    """Problems that stop the pipeline on this computer, in plain words."""
    problems = []
    t = find_tesseract(tesseract)
    if not t:
        problems.append("Tesseract OCR is not installed. Mac: `brew install tesseract tesseract-lang`. "
                        "Windows: install it from https://github.com/UB-Mannheim/tesseract/wiki and tick "
                        "Hebrew under additional languages.")
    else:
        import subprocess
        try:
            langs = subprocess.run([t, "--list-langs"], capture_output=True, text=True, timeout=30).stdout.split()
        except (OSError, subprocess.SubprocessError):
            langs = []
        for need in ("eng", "heb"):
            if need not in langs:
                problems.append(f"Tesseract has no '{need}' language data; install the {need} traineddata.")
    from .native import load_fribidi
    load_fribidi()
    from PIL import features
    if not features.check("raqm"):
        problems.append("Right-to-left text support (FriBiDi) is missing, so Hebrew would come out in the "
                        "wrong order. Mac: `brew install fribidi`. The packaged app includes it.")
    try:
        from .render import font
        font("regular", 20)
    except FileNotFoundError:
        problems.append("No Hebrew font found: put NotoSerifHebrew-Regular.ttf and -Bold.ttf "
                        "(or Culmus FrankRuehlCLM) in preserved_translations/fonts/.")
    return problems


def languages(book: Book) -> tuple[str, str]:
    """(source, target) language names for the pipeline."""
    info = book.info
    from .styles import get as get_style
    sty = get_style(info.get("style"))  # e.g. shiurim: Hebrew, always into English
    src = {"he": "Hebrew", "en": "English"}.get(info.get("language", ""), sty.source or "English")
    return src, sty.target or info.get("target") or ("English" if src == "Hebrew" else "Hebrew")


def english_reader() -> str:
    """'google' when the app's settings ask for Google Vision on English lines
    and a key is set, else 'tesseract'."""
    try:
        from .desktop.settings import Settings
        return Settings().apply_ocr_env()
    except Exception:  # noqa: BLE001 - settings or keychain unavailable
        return "tesseract"


def extract_book(book: Book, dpi: int | None = None, langs: str = "eng+heb",
                 english_ocr: str | None = None) -> list[Path]:
    """OCR + layout (reading order, paragraphs) for every page not read yet.
    english_ocr: 'google' re-reads English lines with Google Vision
    (sefer_ocr.google_ocr); None takes the app's setting.
    Pages from Sefer Scanner are already flat single pages, so they are not
    split at a fold or dewarped again. A PDF's own text layer (vFlat and
    other scanner apps) is then checked against our OCR."""
    from sefer_ocr import extract as ex
    info = book.info
    src, tgt = languages(book)
    eng = english_ocr or english_reader()
    if not info.get("pages_are_single"):
        out = ex.extract(book.inputs(), book.work, dpi or min(300, info.get("dpi", 200)), langs,
                         source=src, target=tgt, english_ocr=eng)
        if info.get("text_layer"):
            from sefer_ocr.textlayer import apply_to_work
            for pdf in book.inputs():
                if pdf.suffix.lower() == ".pdf":
                    st = apply_to_work(pdf, book.work)
                    if st["pages"]:
                        print(f"compared with the PDF's own text on {st['pages']} pages: "
                              f"{st['matched']} lines matched, {st['words_changed']} words corrected", flush=True)
        return out
    layout_dir = book.work / "layout"
    layout_dir.mkdir(parents=True, exist_ok=True)
    keep = "heb" if tgt == "Hebrew" else ""
    out = []
    for img in book.inputs():
        lp = layout_dir / (img.stem + ".json")
        if not lp.exists():
            ex.upright(img)
            data = ex.analyse_v3(img, langs, gutter=0, source=src, target=tgt, keep_lang=keep)  # 0 = no fold
            data["curl"] = []
            if eng == "google":
                from sefer_ocr import google_ocr
                google_ocr.apply(data, google_ocr.annotate(img, google_ocr.api_key()))
            data["source"] = img.name
            lp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"extracted {img.name}: {len(data['segments'])} segments", flush=True)
        out.append(lp)
    links = ex.write_links(book.work)
    print(f"{len(links)} paragraphs run on to the next page", flush=True)
    return out


def translate_options(book: Book) -> dict:
    """The book's translation type and glossaries, and the app's request size
    and second passes (the passes need an API back-end)."""
    info = book.info
    opts = {"style": info.get("style") or "general", "glossaries": info.get("glossaries") or []}
    try:
        from .desktop.settings import Settings
        st = Settings()
        opts.update(chunk_chars=st.chunk_chars or None, edit_pass=st.edit_pass, audit_pass=st.audit_pass)
    except Exception:  # noqa: BLE001 - no settings (tests, servers)
        pass
    return opts


def translate_book(book: Book, provider: str, **kw) -> list[str]:
    """Translates every page that has no translation yet, in reading order
    (with the book profile, glossary and paragraph context), a few
    paragraphs per request; returns pages still missing."""
    from .translate import translate
    src, tgt = languages(book)
    opts = translate_options(book)
    if provider == "manual":
        opts.pop("edit_pass", None)
        opts.pop("audit_pass", None)
    opts.update(kw)
    return translate(book.work, provider, src=src, tgt=tgt, notes=book.info.get("notes", ""), **opts)


def render_book(book: Book) -> Path:
    from .native import load_fribidi
    load_fribidi()
    from .render import render, to_pdf
    pages = render(book.work)
    if not pages:
        raise RuntimeError("nothing to render: read the pages first")
    pdf = book.output_pdf()
    to_pdf(pages, pdf)
    return pdf


def pages_to_translate(book: Book) -> list[str]:
    from .translate import is_done
    return [p.stem for p in sorted((book.work / "layout").glob("*.json")) if not is_done(book.work, p.stem)]


def next_request(book: Book) -> dict | None:
    """For a chat app doing the translating (MCP): the request text for the
    next page, exactly what an API model would get (instructions, book
    profile, glossary, context and paragraphs). None when all are done."""
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        missing = translate_book(book, "manual")
    if not missing:
        return None
    # a page with many paragraphs is asked for in several requests: <page>, <page>~2, ...
    marker = book.work / "requests" / "next.json"
    page = json.loads(marker.read_text(encoding="utf-8"))["request"] if marker.exists() else missing[0]
    req = book.work / "requests" / f"{page}.txt"
    return {"page": page, "pages_left": len(missing), "request": req.read_text(encoding="utf-8")}


def save_answer(book: Book, page: str, answer: str) -> bool:
    """Stores a chat app's answer for one request (a page, or part of one:
    <page>~2) and lets the translate step take it in. True when it was taken
    in: the page is translated, or the next request is a different one."""
    import contextlib
    import io
    from .providers import parse_json_object
    from .translate import is_done
    stem = page.split("~")[0]
    if not (book.work / "layout" / f"{stem}.json").exists() or "/" in page or "\\" in page:
        raise KeyError(f"no page {page!r} in this book")
    parse_json_object(answer)  # refuse anything that is not the JSON object asked for
    ans = book.work / "answers"
    ans.mkdir(parents=True, exist_ok=True)
    (ans / f"{page}.json").write_text(answer, encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        translate_book(book, "manual")
    if is_done(book.work, stem):
        return True
    marker = book.work / "requests" / "next.json"
    return marker.exists() and json.loads(marker.read_text(encoding="utf-8"))["request"] != page
