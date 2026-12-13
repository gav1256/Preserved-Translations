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
    from .scripts import chosen
    from .styles import get as get_style
    sty = get_style(info.get("style"))  # e.g. shiurim: Hebrew, always into English
    sc = chosen(info)  # Hebrew, Aramaic, Biblical Hebrew, Yiddish ... (scripts.py)
    src = sc.language if sc else {"he": "Hebrew", "en": "English"}.get(info.get("language", ""),
                                                                    sty.source or "English")
    rtl = bool(sc) or src == "Hebrew"
    tgt = info.get("target")
    if rtl and tgt == "Hebrew":  # the import default; a Hebrew-letter book goes into English
        tgt = None
    return src, sty.target or tgt or ("English" if rtl else "Hebrew")


def is_hebrew_letters(book: Book) -> bool:
    """A book printed in Hebrew letters (Hebrew, Aramaic, Yiddish ...)."""
    from .scripts import chosen
    return bool(chosen(book.info)) or languages(book)[0] == "Hebrew"


def detect_script(book: Book, force: bool = False) -> dict:
    """Finds what the book is written in from a few sample pages, once
    (book.json "script_detected"); the person's own choice ("script")
    always wins. Only for books that may be in Hebrew letters."""
    info = book.info
    if not force and (info.get("script_detected") is not None or info.get("language") == "en"):
        return {"script": info.get("script_detected") or "", "why": info.get("script_why", "")}
    from . import scripts
    try:
        res = scripts.detect(book.inputs())
    except Exception as e:  # noqa: BLE001 - reading goes on with the default
        print(f"could not tell the book's script ({e}); reading it as {scripts.SCRIPTS[scripts.DEFAULT].label}",
              flush=True)
        res = {"script": scripts.DEFAULT, "why": "not detected"}
    book.save_info(script_detected=res["script"], script_why=res["why"])
    if res["script"]:
        print(f"this book looks like {scripts.SCRIPTS[res['script']].label} ({res['why']}); "
              "change it next to the book's title if it is not", flush=True)
    return res


def set_aside_reading(book: Book) -> Path | None:
    """Before reading a book again with other models: move what was read
    and translated (layout, flow, translations, rendered pages, requests and
    answers) into work/earlier-<time>/, so nothing is lost. Returns that
    folder, or None when nothing had been read."""
    import time
    w = book.work
    names = ["layout", "translations", "out", "requests", "answers", "audit", "flow.json", "rescan.json",
             "style_state.json"]
    have = [w / n for n in names if (w / n).exists()]
    if not (w / "layout").is_dir() or not any((w / "layout").glob("*.json")):
        return None
    dest = w / time.strftime("earlier-%Y%m%d-%H%M%S")
    dest.mkdir()
    for p in have:
        shutil.move(str(p), str(dest / p.name))
    return dest


def ocr_options(book: Book) -> dict:
    """The OCR models for the book's script (scripts.py)."""
    from .scripts import chosen
    sc = chosen(book.info)
    if not sc:
        return {}
    return {"hebrew_model": sc.hebrew_model, "rashi_mode": sc.rashi, "adapt": sc.adapt}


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
    out = _extract(book, dpi, langs, english_ocr)
    # photos OCR read sideways or upside down (tesseract's own orientation
    # guess fails on pages with large pictures): turn them and read again, once
    if turn_pages(book):
        out = _extract(book, dpi, langs, english_ocr)
    v = book.info.get("vflat")
    if v and not v.get("order_checked"):
        # vFlat saved some right-to-left books' facing pages swapped, pair by pair
        from . import vflat
        swapped = vflat.fix_facing_order(book)
        if swapped:
            print(f"vFlat saved {len(swapped)} pairs of facing pages swapped; put them back in order", flush=True)
        book.save_info(vflat={**book.info["vflat"], "order_checked": True})
    check_pages(book)
    return out


def turn_pages(book: Book) -> list[str]:
    """Turn the page images the check found read the wrong way up, and drop
    what was read from them. Returns their keys."""
    from PIL import Image
    p = book.work / "rescan.json"
    if not p.exists():
        return []
    done = []
    rep = json.loads(p.read_text(encoding="utf-8"))
    turns: dict[str, int] = {}
    for pg in rep.get("pages_to_check", []):
        if pg.get("turn"):
            turns.setdefault(pg["key"], pg["turn"])   # both pages of a spread turn together
    for key, deg in turns.items():
        lp = book.work / "layout" / f"{key}.json"
        if not lp.exists():
            continue
        img = book.work / "pages" / json.loads(lp.read_text(encoding="utf-8")).get("image", key + ".png")
        if not img.exists():
            continue
        with Image.open(img) as im:
            im.rotate(-deg, expand=True).save(img)
        book._forget(key)
        print(f"turned {img.name} by {deg}° and reading it again", flush=True)
        done.append(key)
    return done


def _extract(book: Book, dpi: int | None, langs: str, english_ocr: str | None) -> list[Path]:
    from sefer_ocr import extract as ex
    if not (book.work / "layout").is_dir() or not any((book.work / "layout").glob("*.json")):
        detect_script(book)
    info = book.info
    src, tgt = languages(book)
    # the OCR reads every Hebrew-letter book as Hebrew script; the models come from its script
    src = "Hebrew" if is_hebrew_letters(book) else src
    opts = ocr_options(book)
    eng = english_ocr or english_reader()
    if not info.get("pages_are_single"):
        out = ex.extract(book.inputs(), book.work, dpi or min(300, info.get("dpi", 200)), langs,
                         source=src, target=tgt, english_ocr=eng, **opts)
        if info.get("text_layer"):
            from sefer_ocr.textlayer import apply_to_work
            for pdf in book.inputs():
                if pdf.suffix.lower() == ".pdf":
                    st = apply_to_work(pdf, book.work)
                    if st["pages"]:
                        print(f"compared with the PDF's own text on {st['pages']} pages: "
                              f"{st['matched']} lines matched, {st['words_changed']} words corrected", flush=True)
        check_pages(book, quiet=True)
        return out
    layout_dir = book.work / "layout"
    layout_dir.mkdir(parents=True, exist_ok=True)
    keep = "heb" if tgt == "Hebrew" else ""
    heb = "heb"
    if src == "Hebrew":  # the same Hebrew and Rashi-script models as a PDF book
        from sefer_ocr import models
        ex.TESSDATA, heb = models.hebrew_setup(opts.get("hebrew_model", "rivok"), None)
    out, new = [], []
    for img in book.inputs():
        lp = layout_dir / (img.stem + ".json")
        if not lp.exists():
            ex.upright(img)
            data = ex.analyse_v3(img, langs, gutter=0, source=src, target=tgt, keep_lang=keep,  # 0 = no fold
                                 rashi_mode=opts.get("rashi_mode", "auto"), heb_model=heb)
            new.append(lp)
            data["curl"] = []
            if eng == "google":
                from sefer_ocr import google_ocr
                google_ocr.apply(data, google_ocr.annotate(img, google_ocr.api_key()))
            data["source"] = img.name
            lp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"extracted {img.name}: {len(data['segments'])} segments", flush=True)
        out.append(lp)
    if new and src == "Hebrew":
        from sefer_ocr import adapt
        adapt.fix_square(new)  # Rashi-script letters read into square-type words
    links = ex.write_links(book.work)
    print(f"{len(links)} paragraphs run on to the next page", flush=True)
    check_pages(book, quiet=True)
    return out


def check_pages(book: Book, quiet: bool = False) -> dict:
    """Which photos to take again (missing pages by the printed page
    numbers, blurred, glare, cut off, badly read): work/rescan.json, and
    its summary printed. Items the person chose to skip are left out."""
    from sefer_ocr import rescan
    report = rescan.check(book.work, upload_names=book.upload_names())
    skip = set(book.info.get("rescan_skipped") or [])
    report["rescan"] = [e for e in report["rescan"] if item_id(e) not in skip]
    if not quiet:
        print(rescan.summary(report), flush=True)
    return report


def item_id(entry: dict) -> str:
    """A name for one rescan request that stays the same when the book is
    checked again (the page keys, not the image numbers, which shift)."""
    refs = [entry.get(k) for k in ("where", "after", "before") if entry.get(k)]
    return entry["action"] + ":" + ",".join(r["key"] + (r.get("side") or "") for r in refs)


def rescan_report(book: Book) -> dict:
    """The last check of the book's pages (made by extract_book), or a new one."""
    p = book.work / "rescan.json"
    if not (book.work / "layout").is_dir():
        return {"rescan": [], "images": 0, "pages": 0, "numbering": {}}
    report = check_pages(book, quiet=True) if not p.exists() else json.loads(p.read_text(encoding="utf-8"))
    skip = set(book.info.get("rescan_skipped") or [])
    report["rescan"] = [e for e in report.get("rescan", []) if item_id(e) not in skip]
    return report


def photos_from(files: list[Path], work: Path, dpi: int = 300) -> list[Path]:
    """Page images from what the person sent back: images as they are, a
    PDF (a vFlat export of the pages rescanned) as one image per page."""
    out = []
    for f in files:
        f = Path(f)
        if f.suffix.lower() == ".pdf":
            from sefer_ocr.extract import render_pdf
            out += render_pdf(f, work / "incoming", dpi)
        else:
            out.append(f)
    return out


UNREADABLE = "UNREADABLE"


def spot_prompt(src: str) -> str:
    return (f"This is a small piece of a scanned page of a {src} book. Transcribe exactly the printed text "
            "you see, line by line joined with spaces, keeping vowel points and punctuation as printed. "
            "Do not translate, explain or guess at text that is cut off. Reply with the text only. If you "
            f"cannot read it with confidence, reply only {UNREADABLE}.")


def read_spots_with_ai(book: Book, backend: str, **kw) -> dict:
    """Opt-in: an AI model reads each unclear spot (only its crop is sent).
    Its readings go into the layout; spots it cannot read stay for the
    person. Returns {"read": n, "left": n}."""
    from sefer_ocr import rescan
    from .providers.llm import LLM
    rep = rescan_report(book)
    spots = [e for e in rep.get("rescan", []) if e["action"] == "unclear" and e.get("crop")]
    if not spots:
        return {"read": 0, "left": 0}
    llm = LLM(backend, model=kw.get("model") or None, api_key=kw.get("api_key"), base_url=kw.get("base_url"))
    src, _ = languages(book)
    n = 0
    for e in spots:
        crop = book.work / e["crop"]
        if not crop.exists():
            continue
        try:
            text = llm.read_image(crop.read_bytes(), spot_prompt(src))
        except Exception as err:  # noqa: BLE001 - one spot failing must not stop the rest
            print(f"AI could not read the spot on image {e['where']['image']}: {err}", flush=True)
            continue
        if text and UNREADABLE not in text:
            rescan.set_text(book.work, e["where"]["key"], e["seg"], text, "ai")
            print(f"AI read the spot on image {e['where']['image']}: {text[:80]}", flush=True)
            n += 1
    rep = check_pages(book, quiet=True)
    left = sum(1 for e in rep["rescan"] if e["action"] == "unclear")
    return {"read": n, "left": left}


def read_initials_with_ai(book: Book, backend: str, **kw) -> dict:
    """Decorated first letters (drop caps) that our OCR could not read, or
    read without being sure: the connected AI model names the letter from a
    small crop of it and the start of its line (nothing else is sent), and
    the letter is joined to its word again. Until our own letter model reads
    them. Returns {"asked": n, "changed": n}."""
    from sefer_ocr import elements
    from .providers.llm import LLM
    items = [e for e in elements.initials(book.work) if e.get("crop") and not e.get("read_by")]
    if not items:
        return {"asked": 0, "changed": 0}
    llm = LLM(backend, model=kw.get("model") or None, api_key=kw.get("api_key"), base_url=kw.get("base_url"))
    asked = changed = 0
    for e in items:
        try:
            ans = llm.read_image((book.work / e["crop"]).read_bytes(), elements.INITIAL_PROMPT)
        except Exception as err:  # noqa: BLE001 - one letter failing must not stop the rest
            print(f"AI could not read the first letter on page {e['key']}: {err}", flush=True)
            continue
        asked += 1
        word = elements.set_initial(book.work, e["key"], e["index"], ans, "ai")
        if word and word != e["word"]:
            changed += 1
            print(f"AI read the first letter on page {e['key']}: {e['word']} -> {word}", flush=True)
    return {"asked": asked, "changed": changed}


def fix_spot(book: Book, entry: dict, text: str, how: str) -> None:
    """The person typed the text of an unclear spot (how='typed'), or sent a
    close-up photo of it that we read (how='photo')."""
    from sefer_ocr import rescan
    rescan.set_text(book.work, entry["where"]["key"], entry["seg"], text, how)
    check_pages(book, quiet=True)


def read_photo_text(photo: Path, book: Book) -> str:
    """OCR a close-up photo of one spot (shown to the person before it is used)."""
    from sefer_ocr import rescan
    src, _ = languages(book)
    return rescan.read_closeup(Path(photo), is_hebrew_letters(book))


def skip_rescan(book: Book, entry: dict) -> None:
    """The person cannot or will not rescan this: stop asking."""
    skip = list(book.info.get("rescan_skipped") or [])
    if item_id(entry) not in skip:
        skip.append(item_id(entry))
    book.save_info(rescan_skipped=skip)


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


def rebuild_book(book: Book, which: str = "both") -> list[Path]:
    """Clean rebuild (rebuild/): the book set again on fresh pages, from its
    OCR, instead of painted over the scans. Writes a vector PDF and an
    editable Word file of the original text and, when there are
    translations, of the translation, next to the book. which: original,
    translation or both."""
    import shutil

    from .rebuild import rebuild
    from .library import slugify
    trs = list((book.work / "translations").glob("*.json")) if (book.work / "translations").is_dir() else []
    texts = ["original", "translation"] if which == "both" else [which]
    if "translation" in texts and not trs:
        texts.remove("translation")
    out = []
    for text in texts:
        res = rebuild(book.work, text, progress=lambda m: print(m, flush=True))
        tag = "rebuilt" if text == "original" else "rebuilt-translated"
        for key, ext in (("pdf", ".pdf"), ("docx", ".docx")):
            if res.get(key):
                dst = book.root / f"{slugify(book.title)}-{tag}{ext}"
                shutil.copyfile(res[key], dst)
                out.append(dst)
    if not out:
        raise RuntimeError("nothing to rebuild: read the pages first")
    return out


def website_dir(lib) -> Path:
    """Where the app writes the reading website: beside the books."""
    return lib.root / "_website"


def make_website(lib, out: Path | None = None) -> Path:
    """The reading website for every book of the library (see website.py).
    Pages already exported and unchanged are not made again."""
    from .website import export_site
    books = lib.books()
    if not books:
        raise RuntimeError("the library has no books yet")
    return export_site(books, out or website_dir(lib), languages=languages)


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
