"""The pipeline steps for one library book, shared by the desktop app and the
MCP server: read the pages (OCR + layout), translate, put the translation back
into the pages and write the PDF."""
from __future__ import annotations

import inspect
import json
import os
import shutil
import time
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
                        "Hebrew under additional languages. Linux: `sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-heb` "
                        "(Fedora: `sudo dnf install tesseract tesseract-langpack-eng tesseract-langpack-heb`; "
                        "Arch: `sudo pacman -S tesseract tesseract-data-eng tesseract-data-heb`).")
    else:
        import subprocess
        err = ""
        try:
            r = subprocess.run([t, "--list-langs"], capture_output=True, text=True, timeout=30,
                               encoding="utf-8", errors="replace")
            langs, err = r.stdout.split(), (r.stderr or "").strip()
            if r.returncode and not err:
                err = f"it stopped with exit code {r.returncode}"
        except (OSError, subprocess.SubprocessError) as e:
            langs, err = [], f"{type(e).__name__}: {e}"
        if not langs:
            # tesseract did not run at all, or listed nothing: its own words say why
            # (a library it needs, a broken install) rather than "no language data"
            problems.append(f"Tesseract OCR ({t}) did not start properly"
                            + (f": {' '.join(err.split())[:400]}" if err else "") + ". "
                            "Reinstall tesseract with its English and Hebrew language data.")
        else:
            for need in ("eng", "heb"):
                if need not in langs:
                    problems.append(f"Tesseract has no '{need}' language data; install the {need} traineddata"
                                    " (Debian/Ubuntu: tesseract-ocr-" + need + ", Fedora: tesseract-langpack-"
                                    + need + ", Arch: tesseract-data-" + need + ").")
    from .native import load_fribidi
    load_fribidi()
    from PIL import features
    if not features.check("raqm"):
        problems.append("Right-to-left text support (FriBiDi) is missing, so Hebrew would come out in the "
                        "wrong order. Mac: `brew install fribidi`. Linux: `sudo apt install libfribidi0`. "
                        "The packaged app includes it.")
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
    rtl = (bool(sc) and sc.id != "english") or src == "Hebrew"
    tgt = info.get("target")
    if rtl and tgt == "Hebrew":  # the import default; a Hebrew-letter book goes into English
        tgt = None
    return src, sty.target or tgt or ("English" if rtl else "Hebrew")


def also_languages(book: Book) -> list[str]:
    """The book's other languages, as the translator is told them
    ("Yiddish", "English" ...; scripts.also): none when the person picked
    the book's language alone."""
    from .scripts import also_languages as names
    return names(book.info)


def is_hebrew_letters(book: Book) -> bool:
    """A book printed in Hebrew letters (Hebrew, Aramaic, Yiddish ...)."""
    from .scripts import chosen
    sc = chosen(book.info)
    if sc is not None and not sc.hebrew_letters:   # French, Russian, Greek, Arabic ...
        return False
    return bool(sc) or languages(book)[0] == "Hebrew"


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
    book.save_info(script_detected=res["script"], script_why=res["why"],
                   also_detected=[x for x in res.get("also") or [] if x in scripts.SCRIPTS][:scripts.MAX_ALSO])
    if res["script"]:
        print(f"this book looks like {scripts.SCRIPTS[res['script']].label} ({res['why']}); "
              "change it next to the book's title if it is not", flush=True)
    other = scripts.also(book.info)
    if other:
        print("it also has " + " and ".join(sc.language for sc in other) + "; their models are read too", flush=True)
    return res


def find_other_languages(book: Book) -> list[str]:
    """After the pages are read: the book's other languages from all its
    text (scripts.found_in_pages), kept as "also_detected" for the slots
    left on Auto. Returns the ids found."""
    from . import scripts
    try:
        res = scripts.found_in_pages(book.work, book.info)
    except Exception as e:  # noqa: BLE001 - advice only: the book reads on as it is
        print(f"could not tell the book's other languages ({e})", flush=True)
        return []
    before = list(book.info.get("also_detected") or [])
    if res["also"] != before:
        book.save_info(also_detected=res["also"], also_why=res["why"])
        if res["also"]:
            print("the pages also have " + " and ".join(scripts.SCRIPTS[x].language for x in res["also"])
                  + f" ({res['why']}); change it next to the book's title if it is not", flush=True)
    return res["also"]


SCRIPT_WORDS = 300   # words read before the pages' own language is taken as the book's


def script_suggestion(book: Book) -> dict | None:
    """After the pages are read the page reader tells the book's language
    from all its text (work/language.json), which is surer than the few
    sample pages the first guess was made from. When that is not what the
    book is set to: {"script", "label", "now" (the label it is set to, or
    ""), "why", "reread": the OCR models differ, so the pages would have to
    be read again}. None when they agree, too little was read, or the
    person already said no to this one."""
    from .scripts import SCRIPTS, chosen
    try:
        lj = json.loads((book.work / "language.json").read_text(encoding="utf-8"))
        sid = lj.get("script") or ""
        words = sum(int(v) for v in (lj.get("words") or {}).values())
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    info = book.info
    cur = chosen(info)
    if sid not in SCRIPTS or (cur and cur.id == sid) or words < SCRIPT_WORDS or info.get("script_declined") == sid:
        return None
    new = SCRIPTS[sid]
    opts = {"hebrew_model": new.hebrew_model, "rashi_mode": new.rashi, "adapt": new.adapt}
    have = {k: v for k, v in ocr_options(book).items() if k in opts}
    return {"script": sid, "label": new.label, "now": cur.label if cur else "", "why": lj.get("why", ""),
            "reread": bool(have) and have != opts}


def decline_script(book: Book, sid: str) -> None:
    """The person keeps the book's script: this one is not suggested again."""
    book.save_info(script_declined=sid)


def use_read_language(book: Book) -> dict | None:
    """A book left on "Auto" follows what its pages read as, when that needs
    no other OCR models (Hebrew that turns out to be Aramaic and Hebrew, or
    the other way): only the translator is told another language. Anything
    else (the person picked the script, or the pages would have to be read
    again) stays a suggestion for the person. Returns the suggestion taken."""
    sg = script_suggestion(book)
    info = book.info
    if not sg or sg["reread"] or (info.get("script") or "auto") != "auto" or not info.get("script_detected"):
        return None
    book.save_info(script_detected=sg["script"], script_why=sg["why"])
    print(f"the pages read as {sg['label']} (first taken for {sg['now']}); the translator is told so. "
          "Change it next to the book's title if it is not.", flush=True)
    return sg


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
    """The OCR models for the book's script (scripts.py). A book in another
    alphabet also names the language the engine reads it as ("source")."""
    from .scripts import also, chosen, engine_also
    sc = chosen(book.info)
    if not sc:
        return {}
    opts = {"hebrew_model": sc.hebrew_model, "rashi_mode": sc.rashi, "adapt": sc.adapt}
    if not sc.hebrew_letters:
        opts["source"] = sc.ocr
    if sc.rashi == "off" and sc.hebrew_letters and any(o.id == "rashi" for o in also(book.info)):
        opts["rashi_mode"] = "auto"     # Rashi-script commentary in a modern Hebrew or Yiddish book
    own = ("Yiddish" if sc.id == "yiddish" else "Hebrew") if sc.hebrew_letters else sc.ocr
    names = [n for n in engine_also(book.info) if n != own]   # Aramaic in a Hebrew book: the same models
    if names or (book.info.get("script") or "auto") != "auto":
        # the book's other languages (sefer_ocr.mixed). Its language picked by hand: the
        # languages picked and no others (an empty list: the engine looks for nothing more)
        opts["also"] = names
    return opts


def english_reader() -> str:
    """'google' when the app's settings ask for Google Vision on English lines
    and a key is set, else 'tesseract'."""
    try:
        from .desktop.settings import Settings
        return Settings().apply_ocr_env()
    except Exception:  # noqa: BLE001 - settings or keychain unavailable
        return "tesseract"


def extract_book(book: Book, dpi: int | None = None, langs: str = "eng+heb",
                 english_ocr: str | None = None, progress=None, workers: int | None = None) -> list[Path]:
    """OCR + layout (reading order, paragraphs) for every page not read yet.
    english_ocr: 'google' re-reads English lines with Google Vision
    (sefer_ocr.google_ocr); None takes the app's setting.
    Pages from Sefer Scanner are already flat single pages, so they are not
    split at a fold or dewarped again. A PDF's own text layer (vFlat and
    other scanner apps) is then checked against our OCR.
    progress(done, total, image name): called after each page read.
    workers: pages read at the same time (None: the app's setting, 1 by
    default). Pages read before are not read again."""
    out = _extract(book, dpi, langs, english_ocr, progress, workers)
    # photos OCR read sideways or upside down (tesseract's own orientation
    # guess fails on pages with large pictures): turn them and read again, once
    if turn_pages(book):
        out = _extract(book, dpi, langs, english_ocr, progress, workers)
    v = book.info.get("vflat")
    if v and not v.get("order_checked"):
        # vFlat saved some right-to-left books' facing pages swapped, pair by pair
        from . import vflat
        swapped = vflat.fix_facing_order(book)
        if swapped:
            print(f"vFlat saved {len(swapped)} pairs of facing pages swapped; put them back in order", flush=True)
        book.save_info(vflat={**book.info["vflat"], "order_checked": True})
    # the same page photographed twice: one page, read from both photos
    if merge_retakes(book):
        out = [p for p in out if p.exists()]
    # facing pages saved the wrong way round: put them in order
    if order_pages(book):
        out = sorted((book.work / "layout").glob("*.json"))
    check_pages(book)
    use_read_language(book)
    find_other_languages(book)
    return out


def merge_retakes(book: Book) -> list[dict]:
    """Pages photographed twice (a page sent again, a scanner app that saved
    it twice): the clearer photo stays as the page, the other one is used as
    a second reading of its words and then taken out of the book (its photo
    is kept in work/retakes/). Returns what was merged."""
    from sefer_ocr import retakes
    groups = retakes.find_retakes(book.work)
    if not groups:
        return []
    seen = retakes.book_words(book.work)
    names = book.upload_names()
    keep_dir = book.work / "retakes"
    done = []
    for keep, drops in groups:
        for d in drops:
            n = retakes.merge_reading(book.work, keep, d, seen=seen)
            lp = book.work / "layout" / f"{d}.json"
            img = book.work / "pages" / json.loads(lp.read_text(encoding="utf-8")).get("image", d + ".png")
            if img.exists():
                keep_dir.mkdir(exist_ok=True)
                shutil.copy2(img, keep_dir / img.name)
            book.remove_page(d)
            done.append({"kept": keep, "kept_file": names.get(keep, keep), "dropped": d,
                         "file": names.get(d, d), "words": n})
            print(f"{names.get(d, d)} is another photo of the same page as {names.get(keep, keep)}: "
                  f"used it to correct {n} word(s), not added as a page", flush=True)
    book.save_info(retakes=(book.info.get("retakes") or []) + done)
    return done


def order_pages(book: Book) -> list[list[str]]:
    """Facing pages a scanner app saved the wrong way round (299, 298, 301,
    300...), found by their page numbers: they change places. Returns the
    pairs (page keys)."""
    rep = check_pages(book, quiet=True)
    pairs = [[a["key"], b["key"]] for a, b in rep.get("swapped") or []]
    for a, b in pairs:
        book.swap_pages(a, b)
    if pairs:
        try:
            from sefer_ocr import extract as ex
            ex.write_links(book.work)           # paragraphs running on to the next page
        except Exception:  # noqa: BLE001 - links are a nicety; the order is what matters
            pass
        print(f"{len(pairs)} pair(s) of facing pages were saved the wrong way round; put them in order", flush=True)
        book.save_info(swapped=(book.info.get("swapped") or []) + pairs)
    return pairs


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


def page_workers() -> int:
    """Pages read at the same time: the app's setting ("Pages read at
    once"), 1 unless the person raised it (the computer is usually doing
    other work too)."""
    try:
        from .desktop.settings import Settings
        return Settings().page_workers
    except Exception:  # noqa: BLE001 - settings unavailable
        return 1


def _extract(book: Book, dpi: int | None, langs: str, english_ocr: str | None, progress=None,
             workers: int | None = None) -> list[Path]:
    """Read the book's pages not read yet. Every kind of book (a PDF, photos
    that may be spreads, a scanner app's flat single pages) goes through the
    engine's one entry, sefer_ocr.extract.read_book, so each gets the same
    reading, the same passes over the whole book afterwards (letter
    look-alikes, known texts, the reader tuned to the book) and the same
    care for a page that cannot be read. Single pages differ in one thing:
    they are not split at a fold or straightened again (single_pages)."""
    from sefer_ocr import extract as ex
    if not hasattr(ex, "read_book"):
        raise RuntimeError("This version needs a newer sefer-ocr (the reading engine): "
                           "pip install -U -r requirements.txt")
    if not (book.work / "layout").is_dir() or not any((book.work / "layout").glob("*.json")):
        detect_script(book)
    info = book.info
    src, tgt = languages(book)
    # the OCR reads every Hebrew-letter book as Hebrew script; the models come from its script.
    # A book in another alphabet is read as its language (French, Russian ...: its own model)
    src = "Hebrew" if is_hebrew_letters(book) else src
    opts = ocr_options(book)
    src = opts.pop("source", None) or src
    if opts.get("also") and "also" not in inspect.signature(ex.read_book).parameters:
        print("this engine reads only the book's own language; update it (pip install -U -r requirements.txt) "
              "to read its other languages too", flush=True)
        opts.pop("also")
    eng = english_ocr or english_reader()
    n = max(1, int(workers if workers is not None else page_workers()))
    if progress is None and n > 1:
        # pages read in processes of their own do not write to this log
        def progress(done, total, name):
            print(f"read {done} of {total} pages ({name})", flush=True)
    out = ex.read_book(book.inputs(), book.work, dpi or min(300, info.get("dpi", 200)), langs,
                       source=src, target=tgt, english_ocr=eng, workers=n, progress=progress,
                       single_pages=bool(info.get("pages_are_single")), **opts)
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


NUMBERS_BY_PICTURE = "numbers_pictures.json"


def _number_reader_tag() -> str:
    """A short mark of the engine's page-number reader: page numbers kept by
    the picture are read again when the reader itself has changed."""
    import hashlib
    import inspect
    from sefer_ocr import rescan
    src = ""
    for name in ("printed_number", "_read_digits", "_digit_groups", "_tess_words"):
        f = getattr(rescan, name, None)
        try:
            src += inspect.getsource(f) if f else name
        except (OSError, TypeError):
            src += name
    return hashlib.sha1(src.encode("utf-8")).hexdigest()[:12]


def _number_slots(book: Book, typed: dict) -> list[tuple]:
    """Each printed page of a picture whose page number the check reads from
    the picture: (key, part, layout path, layout stamp, picture, picture
    stamp, page box, size). Parts as the engine's check makes them (two for
    a spread, right first in a right-to-left book); pages whose number the
    person typed are left out (the check does not read them)."""
    out = []
    for lp in sorted((book.work / "layout").glob("*.json")):
        try:
            lay = json.loads(lp.read_text(encoding="utf-8"))
            lstamp = lp.stat().st_mtime
        except (OSError, ValueError):
            continue
        img = book.work / "pages" / lay.get("image", lp.stem + ".png")
        try:
            st = img.stat()
        except OSError:
            continue
        W, H = lay.get("size", [0, 0])
        g = lay.get("gutter")
        parts = [(0, g), (g, W)] if g else [(0, W)]
        if lay.get("direction") == "rtl":
            parts = parts[::-1]
        pstamp = f"{st.st_size}:{st.st_mtime_ns}"
        for pi, (a, b) in enumerate(parts):
            t = typed.get(f"{lp.stem}:{pi}", typed.get(lp.stem) if pi == 0 else None)
            if isinstance(t, (int, float)) and t > 0:
                continue
            out.append((lp.stem, pi, lp, lstamp, img, pstamp, [a, 0, b, H], [W, H]))
    return out


def _number_state(e, p, lstamp, pstamp, box) -> str:
    """Whether a page's number is read already: "picture" (kept for this
    picture), "engine" (the engine's store has it for this layout, and no
    other picture of the page was read since), "" (to read)."""
    if isinstance(p, dict) and p.get("box") == box:
        return "picture" if p.get("picture") == pstamp else ""
    return "engine" if isinstance(e, dict) and e.get("stamp") == lstamp else ""


def read_page_numbers(book: Book, progress=None, threads: int | None = None) -> dict:
    """Read the printed page number of each page picture that the check has
    not read yet, page by page with progress, and keep the readings: in the
    engine's store (work/rescan/numbers.json, by the layout's stamp) and in
    work/rescan/numbers_pictures.json by the picture's stamp, so a page whose
    layout changed (a head mended, a word fixed) is not read again while its
    picture is the same. The check (rescan.check) then finds every number
    read. Readings run on up to `threads` pages at once.
    Returns {"read": pages read now, "kept": taken from the picture store, "pages": pages with a picture}."""
    from concurrent.futures import ThreadPoolExecutor
    from sefer_ocr import rescan
    d = book.work / "rescan"
    eng_p, pic_p = d / "numbers.json", d / NUMBERS_BY_PICTURE

    def load(p):
        try:
            v = json.loads(p.read_text(encoding="utf-8"))
            return v if isinstance(v, dict) else {}
        except (OSError, ValueError):
            return {}
    try:
        typed = json.loads((book.work / "page_numbers.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        typed = {}
    eng, pic = load(eng_p), load(pic_p)
    tag = _number_reader_tag()
    if pic.get("reader") != tag:
        pic = {"reader": tag, "pages": {}}
    kept_pages = pic.setdefault("pages", {})
    slots = _number_slots(book, typed if isinstance(typed, dict) else {})
    todo: dict = {}
    kept = 0
    for key, pi, lp, lstamp, img, pstamp, box, size in slots:
        ck = f"{key}:{pi}"
        e, p = eng.get(ck), kept_pages.get(ck)
        state = _number_state(e, p, lstamp, pstamp, box)
        if state == "engine":
            kept_pages[ck] = {"picture": pstamp, "box": box, "cands": e.get("cands", [])}
        elif state == "picture":
            if not (isinstance(e, dict) and e.get("stamp") == lstamp):
                eng[ck] = {"stamp": lstamp, "cands": p["cands"]}
                kept += 1
        else:
            todo.setdefault((key, str(img)), []).append((ck, lstamp, pstamp, box, size))
    total = sum(len(v) for v in todo.values())

    def read(item):
        (key, img), parts = item
        import cv2
        import numpy as np
        from PIL import Image
        with Image.open(img) as im:
            gray = np.array(im.convert("L"))
        W, H = parts[0][4]
        if W and gray.shape[1] != W:
            gray = cv2.resize(gray, (W, H), interpolation=cv2.INTER_AREA)
        return [(ck, lstamp, pstamp, box, [list(x) for x in rescan.printed_number(gray, box)])
                for ck, lstamp, pstamp, box, _ in parts]

    done = 0
    n = threads or max(1, min(4, (os.cpu_count() or 2) - 1))
    pool = ThreadPoolExecutor(max_workers=n) if total else None
    try:
        if pool:
            if progress:
                progress(0, total, "")
            from concurrent.futures import as_completed
            futs = [pool.submit(read, it) for it in todo.items()]
            for f in as_completed(futs):
                try:
                    got = f.result()
                except (OSError, ValueError):
                    continue
                for ck, lstamp, pstamp, box, cands in got:
                    eng[ck] = {"stamp": lstamp, "cands": cands}
                    kept_pages[ck] = {"picture": pstamp, "box": box, "cands": cands}
                    done += 1
                if progress:
                    progress(done, total, "")
    finally:
        if pool:
            pool.shutdown(wait=True, cancel_futures=True)
        live = {f"{s[0]}:{s[1]}" for s in slots}
        pic["pages"] = {k: v for k, v in kept_pages.items() if k in live}
        if done or kept or not pic_p.exists() or len(pic["pages"]) != len(kept_pages):
            d.mkdir(parents=True, exist_ok=True)
            pic_p.write_text(json.dumps(pic), encoding="utf-8")
        if done or kept:
            eng_p.write_text(json.dumps(eng), encoding="utf-8")
    return {"read": done, "kept": kept, "pages": len(slots)}


def numbers_to_read(book: Book) -> int:
    """How many page pictures the next check would read the number of (not
    yet read, by the layout's or the picture's stamp)."""
    d = book.work / "rescan"
    try:
        eng = json.loads((d / "numbers.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        eng = {}
    try:
        pic = json.loads((d / NUMBERS_BY_PICTURE).read_text(encoding="utf-8")).get("pages", {})
    except (OSError, ValueError, AttributeError):
        pic = {}
    try:
        typed = json.loads((book.work / "page_numbers.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        typed = {}
    n = 0
    for key, pi, _, lstamp, _, pstamp, box, _ in _number_slots(book, typed if isinstance(typed, dict) else {}):
        if not _number_state(eng.get(f"{key}:{pi}"), pic.get(f"{key}:{pi}"), lstamp, pstamp, box):
            n += 1
    return n


STATS_KEPT = "page_stats.json"
_STATS_LOCK = __import__("threading").Lock()


def _stats_reader_tag() -> str:
    """A short mark of the engine's page measures (sharpness, glare, cut
    edges...): measures kept by the picture are taken again when that code
    changed."""
    import hashlib
    import inspect
    from sefer_ocr import rescan
    src = ""
    for name in ("page_stats", "_sharpness", "_contrast", "_washed_cells", "_letters_at_edge", "_letter_row",
                 "_where", "_union", "wordish", "_hebrew_words"):
        f = getattr(rescan, name, None)
        try:
            src += inspect.getsource(f) if f else name
        except (OSError, TypeError):
            src += name
    return hashlib.sha1(src.encode("utf-8")).hexdigest()[:12]


def _stats_key(gray, lines, page_box, hebrew, lex, head_foot) -> str:
    """What one page's measures depend on: the picture (a sample of its
    pixels and its size), the page's lines as the layout has them, the
    page's half, which lines are heads and feet, and the word list."""
    import hashlib
    h = hashlib.sha1()
    h.update(repr(gray.shape).encode())
    h.update(gray[::7, ::7].tobytes())
    hf = sorted(i for i, ln in enumerate(lines) if id(ln) in (head_foot or set()))
    h.update(json.dumps([lines, list(page_box), bool(hebrew), hf, len(lex) if lex else 0],
                        sort_keys=True, default=str, ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()


class _KeptStats:
    """While the engine's check runs, its page measures (rescan.page_stats,
    about half the time of a check whose page numbers are read) are taken
    from work/rescan/page_stats.json when the page's picture and lines are
    the same as when they were measured, and kept there otherwise. Only
    the pages measured in this check stay in the file."""

    def __init__(self, book: Book):
        self.path = book.work / "rescan" / STATS_KEPT
        self.old: dict = {}
        self.new: dict = {}
        self.hits = 0

    def __enter__(self):
        from sefer_ocr import rescan
        _STATS_LOCK.acquire()
        self.tag = _stats_reader_tag()
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("reader") == self.tag and isinstance(d.get("pages"), dict):
                self.old = d["pages"]
        except (OSError, ValueError):
            pass
        self.orig = orig = getattr(rescan, "page_stats", None)
        if orig is None:
            return self

        def kept(gray, lines, page_box, hebrew, lex, head_foot=None):
            try:
                k = _stats_key(gray, lines, page_box, hebrew, lex, head_foot)
            except (TypeError, ValueError, AttributeError):
                return orig(gray, lines, page_box, hebrew, lex, head_foot)
            hit = self.old.get(k)
            if isinstance(hit, dict):
                self.hits += 1
            else:
                hit = json.loads(json.dumps(orig(gray, lines, page_box, hebrew, lex, head_foot),
                                            default=lambda o: o.item() if hasattr(o, "item") else str(o)))
            self.new[k] = hit
            return {k2: (list(v) if isinstance(v, list) else v) for k2, v in hit.items()}
        rescan.page_stats = kept
        return self

    def __exit__(self, *exc):
        from sefer_ocr import rescan
        if self.orig is not None:
            rescan.page_stats = self.orig
        try:
            if self.new and (self.new.keys() != self.old.keys() or not self.path.exists()):
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps({"reader": self.tag, "pages": self.new}, ensure_ascii=False),
                                     encoding="utf-8")
        except OSError:
            pass
        finally:
            _STATS_LOCK.release()
        return False


class _Pictures:
    """While the engine's check runs, the page pictures are opened ahead of
    it, a few at a time on other cores, in the order the check takes them
    (the layouts' order): opening a photo is most of what is left of a
    check once the page numbers and measures are kept. The check gets the
    very picture it would have opened (in grey); at most AHEAD wait."""
    AHEAD = 6

    def __init__(self, book: Book, threads: int | None = None):
        self.work = book.work
        self.threads = threads or max(1, min(3, (os.cpu_count() or 2) - 1))

    def __enter__(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from sefer_ocr import rescan
        self.rescan, self.real = rescan, getattr(rescan, "Image", None)
        self.ready: dict = {}
        self.feeder = self.pool = None
        if self.real is None or not hasattr(self.real, "open"):
            return self
        self.lock = threading.Lock()
        self.room = threading.Semaphore(self.AHEAD)
        self.stop = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=self.threads)
        real, outer = self.real, self

        def grey(p):
            with real.open(p) as im:
                return im.convert("L")

        def ahead():
            for lp in sorted((self.work / "layout").glob("*.json")):
                try:
                    lay = json.loads(lp.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                img = self.work / "pages" / lay.get("image", lp.stem + ".png")
                if not img.exists():
                    continue
                while not self.room.acquire(timeout=0.2):
                    if self.stop.is_set():
                        return
                if self.stop.is_set():
                    return
                with self.lock:
                    self.ready[str(img)] = self.pool.submit(grey, img)

        class Shim:
            """PIL.Image for the check: open() hands over a picture opened ahead."""
            def __getattr__(self, name):
                return getattr(real, name)

            def open(self, fp, *a, **kw):
                with outer.lock:
                    fut = outer.ready.pop(str(fp), None)
                if fut is None:
                    return real.open(fp, *a, **kw)
                outer.room.release()
                try:
                    return fut.result()
                except Exception:       # noqa: BLE001 - the check opens it itself and says what is wrong
                    return real.open(fp, *a, **kw)
        self.feeder = threading.Thread(target=ahead, daemon=True)
        rescan.Image = Shim()
        self.feeder.start()
        return self

    def __exit__(self, *exc):
        if self.feeder is None:
            return False
        self.rescan.Image = self.real
        self.stop.set()
        self.feeder.join(timeout=5)
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.ready.clear()
        return False


def check_pages(book: Book, quiet: bool = False, progress=None) -> dict:
    """Which photos to take again (missing pages by the printed page
    numbers, blurred, glare, cut off, badly read): work/rescan.json, and
    its summary printed. Items the person chose to skip are left out.
    The page numbers are read first (read_page_numbers: progress per page,
    kept by the picture's stamp); each page's measures are kept by its
    picture and lines (_KeptStats), so a check after a fix measures only
    the pages that changed."""
    from sefer_ocr import rescan
    restore_fixes(book)
    if (book.work / "layout").is_dir():
        read_page_numbers(book, progress=progress)
    with _KeptStats(book), _Pictures(book):
        report = rescan.check(book.work, upload_names=book.upload_names())
    skip = set(book.info.get("rescan_skipped") or [])
    report["rescan"] = [e for e in report["rescan"] if item_id(e) not in skip]
    if not quiet:
        print(rescan.summary(report), flush=True)
    return report


def item_id(entry: dict) -> str:
    """A name for one rescan request that stays the same when the book is
    checked again (the page keys, not the image numbers, which shift)."""
    if entry.get("action") == "twin":
        return f"twin:{entry['twin']['id']}"
    if entry.get("action") == "word":
        return f"word:{entry['where']['key']}:{entry['seg']}:{entry['line']}:{entry['word']}"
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
            "Transcribe exactly as printed: do not correct spelling, and never replace a word with a more "
            "likely one. Copy misprints, unusual spellings, rare, Aramaic and Yiddish words and words you "
            "do not know letter for letter. Keep abbreviations as printed, with their geresh (\u05f3) and "
            "gershayim (\u05f4); do not expand them. "
            "Do not translate, explain or guess at text that is cut off. Reply with the text only. If you "
            f"cannot read it with confidence, reply only {UNREADABLE}.")


def read_spots_with_ai(book: Book, backend: str, chain: tuple = ("heocr", "engine"), **kw) -> dict:
    """Opt-in: an AI model reads each unclear spot (only its crop is sent).
    Its reading goes through the same judge as every other reader's
    (spots.judge): it is put into the layout only where a reader that only
    reads (CHAIN: by default the second reader and our own OCR close up,
    both on this computer) bears
    out each word of it; otherwise it is kept as a suggestion for the
    person, who is still asked. Returns {"read": spots settled, "left": n,
    "suggested": spots left that have a suggestion}."""
    from . import spots
    r = spots.resolve_spots(book, [*chain, "ai"], ai=backend, **kw)
    sugg = spots.load_suggestions(book.work)
    left = [e for e in rescan_report(book).get("rescan", []) if e["action"] == "unclear"]
    return {"read": r["settled"], "left": r["left"],
            "suggested": sum(1 for e in left if sugg.get(item_id(e) + ":" + e["seg"]))}


POOR_WORDS = 0.90   # a book whose words are in the word list less often than this is a poor scan


def needs_proofread(book: Book) -> bool:
    """A Hebrew-letter book read so poorly that the AI proofreading helps:
    the engine found a face it hardly knows (strong look-alike pairs), or
    under POOR_WORDS of its words are in the word list. Pages proofread
    before do not count."""
    if not is_hebrew_letters(book):
        return False
    import re as _re
    try:
        from sefer_ocr import lexicon
        lex = lexicon.load()
    except Exception:
        lex = None
    n = k = 0
    for lp in sorted((book.work / "layout").glob("*.json")):
        try:
            lay = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if lay.get("proofread"):
            continue
        if lay.get("strong_pairs"):
            return True
        if lex:
            for s in lay.get("segments", []):
                for w in _re.findall("[\u05d0-\u05ea]{2,}", s.get("text") or ""):
                    n += 1
                    k += lex.get(w, 0) >= lexicon.MIN_COUNT
    return n >= 200 and k / n < POOR_WORDS


def proofread_book(book: Book, backend: str, progress=None, **kw) -> dict:
    """Opt-in: the AI model proofreads the OCR text of the pages not
    proofread yet (text only; proofread.py). Returns {page: lines changed}."""
    from .proofread import proofread
    todo = []
    for lp in sorted((book.work / "layout").glob("*.json")):
        try:
            if not json.loads(lp.read_text(encoding="utf-8")).get("proofread"):
                todo.append(lp.stem)
        except (OSError, ValueError):
            pass
    if not todo:
        return {}
    src, _ = languages(book)
    about = " ".join(x for x in (book.title, book.info.get("notes", "")) if x)
    out = {}

    def log(msg):
        print(msg, flush=True)
        if progress:
            progress(len(out), len(todo), msg.split(":")[0])
    for stem in todo:
        out.update(proofread(book.work, backend, src=src, about=about, pages=[stem], log=log, **kw))
    return out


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


def history_path(work: Path) -> Path:
    return Path(work) / "rescan" / "history.jsonl"


def _page_stamp(book: Book, key: str) -> list[int]:
    """Size and time of a page's image: a fix is put back only on the photo
    it was made on, not on a new photo of the page."""
    try:
        st = (book.work / "pages" / f"{key}.png").stat()
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return []


def set_spot_text(book: Book, key: str, seg_id: str, text: str, how: str, extra: dict | None = None) -> None:
    """Put the settled text of a spot into its box (sefer_ocr.rescan.set_text:
    the box gets fixed_by, the page is translated again) and note it in
    work/rescan/history.jsonl (when, where, what OCR read, the text, how), so
    that restore_fixes can put it back if the page is read again or a pass
    over the book rebuilds the box from its lines."""
    from sefer_ocr import rescan
    lp = book.work / "layout" / f"{key}.json"
    sg = next((x for x in json.loads(lp.read_text(encoding="utf-8"))["segments"] if x.get("id") == seg_id), None)
    rescan.set_text(book.work, key, seg_id, text, how)      # KeyError: no such box
    note = {"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "key": key, "seg": seg_id, "bbox": sg.get("bbox"),
            "old": sg.get("ocr_text", sg.get("text", "")), "new": " ".join(text.split()), "how": how,
            "page": _page_stamp(book, key)}
    from . import gold
    if extra:
        note.update(extra)
    elif gold.by_person(how):       # the person's own answer: kept with what the readers read (the gold set)
        got = gold.readings_for(book.work, f"spot:{key}:{seg_id}", None)
        if got:
            note["readings"] = got
    hp = history_path(book.work)
    hp.parent.mkdir(parents=True, exist_ok=True)
    with hp.open("a", encoding="utf-8") as f:
        f.write(json.dumps(note, ensure_ascii=False) + "\n")


def _overlap(a: list, b: list) -> float:
    """Shared area of two boxes over the area of both together."""
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    both = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - w * h
    return w * h / both if both > 0 else 0.0


def _inside(a, b) -> bool:
    """Does most of box A lie in box B?"""
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    area = (a[2] - a[0]) * (a[3] - a[1])
    return w > 0 and h > 0 and area > 0 and w * h >= 0.5 * area


def restore_fixes(book: Book) -> int:
    """Put back spots that were settled (typed by the person, read from a
    close-up, or settled by other readers) and then lost: the page was read
    again (the reader tuned to the book reads every page a second time), or
    a pass over the whole book rebuilt the box's text from its lines. The
    last fix noted for each box in work/rescan/history.jsonl is put back
    when the page's photo is still the one it was made on and a box is still
    in that place. A page photographed again is left as it now reads.
    Returns the number of boxes put back."""
    from sefer_ocr import rescan
    try:
        lines = history_path(book.work).read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    last: dict[tuple, dict] = {}
    words: list[dict] = []
    for ln in lines:
        try:
            h = json.loads(ln)
            if h.get("kind") == "word":
                words.append(h)
                continue
            if h.get("joined"):      # pieces of a running head made one box (heads.join): what was noted
                for k in [k for k in last if k[0] == h["key"] and _inside(k[1], h["bbox"])]:   # for a piece is over
                    del last[k]
            last[(h["key"], tuple(h["bbox"]))] = h
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    n = 0
    for h in last.values():
        lp = book.work / "layout" / f"{h['key']}.json"
        if h.get("joined") or h.get("split"):
            continue                 # after a re-read the pieces are joined (or the box split) again by heads.apply_answers
        if not h.get("page") or h["page"] != _page_stamp(book, h["key"]) or not lp.exists():
            continue
        try:
            segs = json.loads(lp.read_text(encoding="utf-8")).get("segments", [])
        except ValueError:
            continue
        best = max((x for x in segs if x.get("id") and x.get("bbox")),
                   key=lambda x: (_overlap(x["bbox"], h["bbox"]), x.get("id") == h["seg"]), default=None)
        if best is None or _overlap(best["bbox"], h["bbox"]) < 0.5:
            continue
        if best.get("fixed_by") and best.get("text") == h["new"]:
            continue                                  # still there
        rescan.set_text(book.work, h["key"], best["id"], h["new"], h["how"])
        n += 1
    n += _restore_words(book, words)
    if n:
        print(f"{n} spots settled before were put back after the pages were read again", flush=True)
    return n


# --- single unclear words (the engine's "unclear_words") ---------------------------
WORD_ROWS = 200     # unclear words shown at a time (the least sure of the book)


def unclear_words(book: Book, report: dict | None = None, limit: int | None = WORD_ROWS) -> list[dict]:
    """Single words OCR was not sure of, in boxes that read well otherwise
    (sefer_ocr.rescan "unclear_words"), as rows like the unclear spots:
    {"action": "word", "where", "seg", "line", "word", "ocr", "crop",
    "bbox", "line_bbox", "conf", "text"}. The least sure LIMIT of the book,
    in page order; words the person settled or skipped are left out."""
    from sefer_ocr import rescan
    rep = report if report is not None else rescan_report(book)
    skip = set(book.info.get("rescan_skipped") or [])
    out = []
    for u in rep.get("unclear_words") or []:
        try:
            e = {"action": "word", "where": u["where"], "seg": u["seg"], "line": int(u["line"]),
                 "word": int(u["word"]), "ocr": u.get("text", ""), "crop": u.get("crop", ""),
                 "bbox": u.get("bbox"), "line_bbox": u.get("line_bbox"), "conf": u.get("conf")}
            e["text"] = f"Unclear word on {rescan.describe(u['where'])}: OCR read “{e['ocr']}”."
        except (KeyError, TypeError, ValueError):
            continue
        if item_id(e) not in skip:
            out.append(e)
    # words this book writes with a quote mark, standing without one (spots.quote_marks): cheap to settle
    from . import spots
    have = {(e["where"]["key"], e["seg"], e["line"], e["word"]) for e in out}
    refs = None
    for r in spots.quote_offers(book):
        try:
            key = r["where"]["key"]
            if (key, r["seg"], int(r["line"]), int(r["word"])) in have:
                continue
            if refs is None:
                refs = _page_refs(book, rep)
            e = {"action": "word", "where": refs.get(key) or {"image": key, "key": key}, "seg": r["seg"],
                 "line": int(r["line"]), "word": int(r["word"]), "ocr": r["ocr"], "crop": "", "bbox": r.get("bbox"),
                 "line_bbox": r.get("line_bbox"), "conf": None, "offer": r["offer"]}
            e["text"] = (f"Quote mark on {rescan.describe(e['where'])}? OCR read “{e['ocr']}”; this book "
                         f"writes “{e['offer']}”.")
        except (KeyError, TypeError, ValueError):
            continue
        if item_id(e) not in skip:
            out.append(e)
    if limit is not None and len(out) > limit:
        keep = {id(e) for e in sorted(out, key=lambda e: e["conf"] if e["conf"] is not None else 100)[:limit]}
        out = [e for e in out if id(e) in keep]
    return out


def _page_refs(book: Book, rep: dict) -> dict:
    """{page key: how the report names the page ("image 3 (049.jpg), p. 49")}."""
    refs = {}

    def walk(x):
        if isinstance(x, dict):
            if "key" in x and "image" in x and x["key"] not in refs:
                refs[x["key"]] = {k: v for k, v in x.items() if k != "slot"}
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk({k: v for k, v in rep.items() if k != "unclear_words"})
    walk([u.get("where") for u in rep.get("unclear_words") or [] if isinstance(u, dict)])
    return refs


def word_count(book: Book, report: dict | None = None) -> int:
    return len(unclear_words(book, report, limit=None))


GROUP_MIN = 2       # unclear words OCR read the same in this many places or more are one row of the table
_EDGE = "()[],.;:!?-–—*"    # signs that stand round a word and are not part of it ("(פר" and "פר," are one word)


def word_edges(token: str) -> tuple[str, str, str]:
    """(what stands before the word, the word, what stands after): "(פר," -> ("(", "פר", ",")."""
    core = token.strip(_EDGE)
    if not core:
        return "", token, ""
    i = token.index(core)
    return token[:i], core, token[i + len(core):]


def word_rows(book: Book, report: dict | None = None, limit: int | None = WORD_ROWS) -> list[dict]:
    """The unclear words as the table shows them: grouped by word. Words
    OCR read with the same letters and marks (and, for an offered quote
    mark, with the same offer) in GROUP_MIN places or more are one row: its
    least sure place, with "group": all its places (that one first, then
    in page order) and "core": the word without the signs round it, so
    one look and one answer settle them together ("עמ: 5 places"). A comma
    or bracket beside the word does not part them ("(פר" with "פר,"). A
    word of one letter is never grouped. The LIMIT least sure rows of the
    book; groups first (the most places first), then the single words in
    page order."""
    words = unclear_words(book, report, limit=None)
    by: dict[tuple, list[dict]] = {}
    for e in words:
        by.setdefault((word_edges(e["ocr"])[1], word_edges(e.get("offer") or "")[1]), []).append(e)
    conf = lambda e: e["conf"] if e["conf"] is not None else 100  # noqa: E731
    groups, singles = [], []
    for (core, offer), es in by.items():
        if len(es) >= GROUP_MIN and len(core) >= 2:
            first = min(es, key=conf)
            groups.append({**first, "group": [first] + [e for e in es if e is not first], "core": core,
                           "core_offer": offer})
        else:
            singles += es
    rows = groups + singles
    if limit is not None and len(rows) > limit:
        keep = {id(r) for r in sorted(rows, key=conf)[:limit]}
        rows = [r for r in rows if id(r) in keep]
    order = {id(e): i for i, e in enumerate(words)}
    singles = sorted((r for r in rows if "group" not in r), key=lambda r: order.get(id(r), 0))
    return sorted((r for r in rows if "group" in r), key=lambda r: -len(r["group"])) + singles


def fix_group(book: Book, entries: list[dict], text: str, how: str = "typed", teach: bool = True) -> int:
    """The person looked at the places of one row of word_rows together and
    gave them one answer: the word TEXT for each of ENTRIES (how='typed';
    the signs round the word in each place stay: "(פר" becomes "(פר'"), or
    each is right as read (how='right as read'; TEXT is not used). Each
    place is the person's own answer (they saw every one), so each counts
    in the readers' record. TEACH False: the person set some of the places
    shown aside (something else is printed there), so "right as read" for
    the others does not stop the quote offers of the word (fix_word).
    Returns how many took the answer."""
    right = how.startswith("right as read")
    text = word_edges(" ".join((text or "").split()))[1].strip()
    if not (text or right) or not entries:
        return 0
    n = 0
    # from the end of each line backwards, so a text of two words moves no word still to do
    for e in sorted(entries, key=lambda e: (e["where"]["key"], e["seg"], e["line"], -e["word"])):
        pre, _, post = word_edges(e.get("ocr", ""))
        n += fix_word(book, e, e.get("ocr", "") if right else pre + text + post, how, recheck=False, teach=teach)
    if len(text.split()) != 1 or n < len(entries):
        check_pages(book, quiet=True)
    return n


def word_picture(book: Book, entry: dict, pad: float = 6.0):
    """A PIL image of an unclear word in its place: the stretch of its line
    around it (PAD line heights each side), the word boxed. Cut from the
    page's picture; when that is not at hand, the crop the check saved (the
    word with its neighbours, not boxed); None when there is neither."""
    from PIL import Image, ImageDraw
    bb, lb = entry.get("bbox"), entry.get("line_bbox")
    try:
        lay = json.loads((book.work / "layout" / f"{entry['where']['key']}.json").read_text(encoding="utf-8"))
        page = book.work / "pages" / lay.get("image", "")
        if bb and lb and page.is_file():
            with Image.open(page) as im:
                im = im.convert("RGB")
                h = max(8, lb[3] - lb[1])
                x0, x1 = max(0, int(bb[0] - pad * h)), min(im.width, int(bb[2] + pad * h))
                y0, y1 = max(0, lb[1] - h // 2), min(im.height, lb[3] + h // 2)
                if x1 - x0 > 4 and y1 - y0 > 4:
                    cut = im.crop((x0, y0, x1, y1))
                    m = max(2, h // 10)
                    ImageDraw.Draw(cut).rectangle((bb[0] - x0 - m, bb[1] - y0 - m, bb[2] - x0 + m, bb[3] - y0 + m),
                                                  outline=(200, 30, 30), width=max(2, h // 14))
                    return cut
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        crop = book.work / (entry.get("crop") or "")
        if entry.get("crop") and crop.is_file():
            with Image.open(crop) as im:
                return im.convert("RGB")
    except OSError:
        pass
    return None


def word_context(book: Book, entry: dict, around: int = 4) -> str:
    """The words of the line around an unclear word, the word itself in
    [[ ]], as the line reads now: "... כל [[במתולות]] היה ..."."""
    try:
        lay = json.loads((book.work / "layout" / f"{entry['where']['key']}.json").read_text(encoding="utf-8"))
        sg = next(x for x in lay["segments"] if x.get("id") == entry["seg"])
        toks = (sg["lines"][entry["line"]].get("text") or "").split()
    except (OSError, ValueError, KeyError, IndexError, StopIteration):
        return ""
    i = entry["word"]
    if not 0 <= i < len(toks):
        return ""
    return " ".join(toks[max(0, i - around):i] + [f"[[{toks[i]}]]"] + toks[i + 1:i + 1 + around])


def _word_now(book: Book, entry: dict) -> str | None:
    """The word of the entry as the layout has it now (None: no such word)."""
    from sefer_ocr import layout as L
    try:
        lay = json.loads((book.work / "layout" / f"{entry['where']['key']}.json").read_text(encoding="utf-8"))
        sg = next(x for x in lay["segments"] if x.get("id") == entry["seg"])
        ws = L.line_words(sg["lines"][entry["line"]]) or []
        return ws[entry["word"]]["text"]
    except (OSError, ValueError, KeyError, IndexError, StopIteration, TypeError):
        return None


def note_word(book: Book, entry: dict, text: str, how: str, extra: dict | None = None) -> None:
    """One word's fix written into work/rescan/history.jsonl."""
    from . import gold
    key = entry["where"]["key"]
    bb, lb = entry.get("bbox") or [0, 0, 0, 0], entry.get("line_bbox")
    note = {"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": "word", "key": key, "seg": entry["seg"],
            "line_bbox": lb, "x0": bb[0], "x1": bb[2], "old": entry.get("ocr", ""), "new": text, "how": how,
            "page": _page_stamp(book, key)}
    if extra:
        note.update(extra)          # a reader's fix: the rule that settled it and what the readers read
    elif gold.by_person(how):       # the person's own answer: kept with what the readers read (the gold set)
        got = gold.readings_for(book.work, item_id(entry), entry.get("ocr", ""))
        if got:
            note["readings"] = got
    hp = history_path(book.work)
    hp.parent.mkdir(parents=True, exist_ok=True)
    with hp.open("a", encoding="utf-8") as f:
        f.write(json.dumps(note, ensure_ascii=False) + "\n")


def fix_word(book: Book, entry: dict, text: str, how: str = "typed", recheck: bool = True,
             extra: dict | None = None, teach: bool = True) -> bool:
    """The person typed ONE unclear word as printed (how='typed'), or said it
    is right as read (text = what OCR read, how='right as read'). Only that
    word of the line changes (sefer_ocr.rescan.set_word); the page is
    translated again. Noted in work/rescan/history.jsonl, so restore_fixes
    puts it back when the page is read again. False when the page was read
    again since and the word is no longer there (the list is then made anew;
    recheck=False: by the caller, after all its words). A word offered
    with a quote mark ("offer") that the person says is right as read in
    spots.PLAIN_MIN places, and gives the mark in none, is not offered
    again in this book (spots.note_offer; TEACH False: this answer is not
    counted for that)."""
    from sefer_ocr import rescan
    key = entry["where"]["key"]
    text = " ".join((text or "").split())
    if not text:
        return False
    if entry.get("offer"):
        from . import spots
        spots.drop_offer(book, entry)       # settled either way (or gone): not offered again
    if _word_now(book, entry) != entry.get("ocr"):
        if recheck:
            check_pages(book, quiet=True)
        return False
    # a word that is right as read changes no text: the page keeps its translation
    keep = [(f, f.read_bytes()) for f in (book.work / "translations" / f"{key}.json", book.work / "out" / f"{key}.jpg")
            if text == entry.get("ocr") and f.exists()]
    try:
        rescan.set_word(book.work, key, entry["seg"], entry["line"], entry["word"], text, how)
    except KeyError:
        check_pages(book, quiet=True)
        return False
    for f, data in keep:
        f.write_bytes(data)
    note_word(book, entry, text, how, extra)
    if entry.get("offer") and not str(how).startswith("auto"):
        right = text == entry.get("ocr")
        if teach or not right:              # a mark given always counts: the word is written both ways here
            from . import spots
            spots.note_offer(book, entry, right)
    if len(text.split()) != 1:
        if recheck:
            check_pages(book, quiet=True)  # the line has more words now: the other words' places moved
        return True
    # one word for one word: take it off the list without checking the whole book again
    rp = book.work / "rescan.json"
    try:
        rep = json.loads(rp.read_text(encoding="utf-8"))
        me = (key, entry["seg"], entry["line"], entry["word"])
        rep["unclear_words"] = [u for u in rep.get("unclear_words") or []
                                if (u["where"]["key"], u["seg"], u["line"], u["word"]) != me]
        rp.write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError, KeyError):
        check_pages(book, quiet=True)
    return True


SAME_CONF = 15      # "read the same way": the confidences lie within this of each other


def same_words(book: Book, entry: dict, report: dict | None = None) -> list[dict]:
    """The other unclear words of the book that OCR read letter for letter
    as it read this one and about as surely (within SAME_CONF points): the
    same word in the same type is misread the same way each time, so one
    answer can settle them all. All of the book's, not only the rows shown."""
    ocr, c = entry.get("ocr") or "", entry.get("conf")
    if len(ocr) < 2:
        return []
    me = item_id(entry)
    return [e for e in unclear_words(book, report, limit=None)
            if e["ocr"] == ocr and item_id(e) != me
            and (c is None or e["conf"] is None or abs(e["conf"] - c) <= SAME_CONF)]


def fix_words_like(book: Book, entry: dict, text: str, how: str, also: list[dict]) -> tuple[bool, int]:
    """fix_word for ENTRY and, with the same text, for the words in ALSO
    (same_words of ENTRY); those are noted as "typed, as on p012". Returns
    (was ENTRY's word set, how many of ALSO took the text)."""
    ok, n, me = False, 0, item_id(entry)
    # from the end of each line backwards, so a text of two words moves no word still to do
    for e in sorted([entry, *also], key=lambda e: (e["where"]["key"], e["seg"], e["line"], -e["word"])):
        if item_id(e) == me:
            ok = fix_word(book, e, text, how, recheck=False)
        else:
            n += fix_word(book, e, text, f"{how}, as on {entry['where']['key']}", recheck=False)
    if len(text.split()) != 1 or not ok or n < len(also):
        check_pages(book, quiet=True)
    return ok, n


def _restore_words(book: Book, notes: list[dict]) -> int:
    """restore_fixes for single words: the last fix noted for each word is
    put back into the line that lies in the same place, on the same photo."""
    from sefer_ocr import layout as L, rescan
    last: dict[tuple, dict] = {}
    for h in notes:
        try:
            last[(h["key"], tuple(h["line_bbox"]), h["x0"], h["x1"])] = h
        except (KeyError, TypeError):
            continue
    n = 0
    lays: dict[str, dict | None] = {}
    for h in last.values():
        key = h["key"]
        if not h.get("page") or h["page"] != _page_stamp(book, key):
            continue
        if key not in lays:
            try:
                lays[key] = json.loads((book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                lays[key] = None
        lay = lays[key]
        if not lay:
            continue
        best = max(((sg, li, ln) for sg in lay.get("segments", []) if sg.get("id") and not sg.get("fixed_by")
                    for li, ln in enumerate(sg.get("lines", [])) if ln.get("bbox")),
                   key=lambda t: _overlap(t[2]["bbox"], h["line_bbox"]), default=None)
        if best is None or _overlap(best[2]["bbox"], h["line_bbox"]) < 0.5:
            continue
        sg, li, ln = best
        w = h["x1"] - h["x0"]
        if any(min(f["x1"], h["x1"]) - max(f["x0"], h["x0"]) > 0.5 * w for f in ln.get("word_fixes", [])):
            continue                                  # still there
        ws = L.line_words(ln) or []
        wi = next((i for i, x in enumerate(ws) if x["x0"] is not None and
                   min(x["x1"], h["x1"]) - max(x["x0"], h["x0"]) > 0.5 * w), None)
        if wi is None:
            continue
        try:
            rescan.set_word(book.work, key, sg["id"], li, wi, h["new"], h["how"])
        except KeyError:
            continue
        lays.pop(key, None)                           # read it again for the next word of the page
        n += 1
    return n


def _spot_shape(book: Book, entry: dict, cache: dict) -> tuple[str, float] | None:
    """(role, line height) of an unclear spot's box."""
    key = entry["where"]["key"]
    if key not in cache:
        try:
            cache[key] = json.loads((book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))["segments"]
        except (OSError, ValueError, KeyError):
            cache[key] = []
    sg = next((x for x in cache[key] if x.get("id") == entry["seg"]), None)
    if sg is None:
        return None
    hs = sorted(float(l.get("height") or 0) for l in sg.get("lines", []) if l.get("height"))
    return (sg.get("role") or sg.get("kind") or "", hs[len(hs) // 2] if hs else 0.0)


def same_misreads(book: Book, entry: dict, report: dict | None = None) -> list[dict]:
    """The other unclear spots of the book that OCR read letter for letter as
    it read this one, in type of the same size (line height within 15%) and
    the same kind of box: a section title or a running line printed on many
    pages is misread the same way each time, so one answer settles them all.
    Spots already settled are not among them."""
    ocr = " ".join((entry.get("ocr") or "").split())
    if len(ocr) < 4:
        return []
    cache: dict = {}
    mine = _spot_shape(book, entry, cache)
    out = []
    for e in (report or rescan_report(book)).get("rescan", []):
        if e.get("action") != "unclear" or (e["where"]["key"], e["seg"]) == (entry["where"]["key"], entry["seg"]) \
                or " ".join((e.get("ocr") or "").split()) != ocr:
            continue
        other = _spot_shape(book, e, cache)
        if not mine or not other or mine[0] != other[0]:
            continue
        if mine[1] and other[1] and abs(mine[1] - other[1]) > 0.15 * max(mine[1], other[1]):
            continue
        out.append(e)
    return out


def fix_spot(book: Book, entry: dict, text: str, how: str, also: list[dict] | None = None) -> list[dict]:
    """The person typed the text of an unclear spot (how='typed'), picked a
    reader's suggestion ('picked'), or sent a close-up photo of it that we
    read (how='photo'). also: other spots OCR misread in just the same way
    (same_misreads) that get the same text; their fixed_by names the spot
    the text came from ("typed, as on p012 s3"). Returns the spots in `also`
    that were given the text."""
    set_spot_text(book, entry["where"]["key"], entry["seg"], text, how)
    done = []
    for e in also or []:
        try:
            set_spot_text(book, e["where"]["key"], e["seg"], text,
                          f"{how}, as on {entry['where']['key']} {entry['seg']}")
        except (KeyError, OSError, ValueError):
            continue
        done.append(e)
    check_pages(book, quiet=True)
    return done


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
    other = also_languages(book)
    if other:
        opts.setdefault("also", other)
    return translate(book.work, provider, src=src, tgt=tgt, notes=book.info.get("notes", ""), **opts)


# ---------------------------------------------------------------- names and terms (book.json "conventions")

def conventions_apply(book: Book) -> bool:
    """The listed choices are written for a book in Hebrew letters going
    into English, under a translation type that leaves them open (shiurim
    has its own house style for them)."""
    from . import styles
    from .check import script_of_language
    src, tgt = languages(book)
    if styles.get(book.info.get("style")).conventions is None:
        return False
    return tgt == "English" and (is_hebrew_letters(book) or script_of_language(src) == "hebrew")


def book_conventions(book: Book) -> dict:
    """The book's choices for the app's "Names and terms" window."""
    from . import styles
    from .translate import book_conventions as read
    src, tgt = languages(book)
    src = "Hebrew" if is_hebrew_letters(book) else src
    return read(book.work, styles.get(book.info.get("style")), src, tgt)


def set_conventions(book: Book, conv: dict) -> dict:
    from .translate import save_conventions
    return save_conventions(book.work, conv)


# ---------------------------------------------------------------- paragraphs to look at (work/audit/flags.json)

def plain_reason(why: str) -> str:
    """One reason from the free check (check.py), as a sentence for a
    person who is not a programmer."""
    import re
    from .prompt import CONVENTION_LABELS
    m = re.match(r"(part \d+ of \d+: )?(.*)", why, re.S)
    part, text = (m.group(1) or ""), m.group(2)
    c = re.match(r"against the book's conventions \((.+?): (.+?)\): (.*)", text, re.S)
    if c:
        label, choices = CONVENTION_LABELS.get(c.group(1).replace(" ", "_"), (c.group(1), {}))
        text = f"Writes {c.group(3)}, but this book's Names and terms say: {label}: " \
               f"{choices.get(c.group(2), c.group(2))}"
    elif text.startswith("not translated:"):
        left_out = "left it out" in text
        text = "Not translated: " + ("the translator skipped this paragraph" if left_out else
                                     "the translation service would not or could not translate this paragraph")
    elif text.startswith("bold (**)"):
        text = "Bold lettering is opened and not closed (a stray ** in the translation)"
    text = text[:1].upper() + text[1:]
    return (f"{part[:1].upper() + part[1:]}" if part else "") + text


def flag_rows(book: Book) -> list[dict]:
    """The paragraphs the free check still doubts after asking for them
    again, in book order: one row per paragraph with its page, how the
    paragraph opens, its translation and the reasons in plain words."""
    from .check import load_flags
    from .files import read_json
    from .translate import para_text
    flags = load_flags(book.work)
    if not flags:
        return []
    rows = []
    stems = sorted(p.stem for p in (book.work / "layout").glob("*.json"))
    for n, stem in enumerate(stems, 1):
        pf = flags.get(stem)
        if not isinstance(pf, dict) or not pf:
            continue
        lay = read_json(book.work / "layout" / f"{stem}.json", {})  # only the listed pages are opened
        paras = lay.get("paragraphs") if isinstance(lay, dict) else None
        done = read_json(book.work / "translations" / f"{stem}.paras.json", {})
        done = done if isinstance(done, dict) else {}
        order = {para["id"]: (k, para) for k, para in enumerate(paras or [], 1)}
        for pid in sorted(pf, key=lambda q: order.get(q, (len(order) + 1, None))[0]):
            why = pf[pid]
            if not why:
                continue
            k, para = order.get(pid, (0, None))
            why = [why] if isinstance(why, str) else list(why)
            rows.append({"page": stem, "number": n, "of": len(stems), "para": pid, "para_number": k,
                         "source": para_text(lay, para) if para else "", "translation": done.get(pid) or "",
                         "reasons": [plain_reason(str(w)) for w in why]})
    return rows


def flag_cells(row: dict) -> tuple[str, str, str]:
    """(page, paragraph, what to look at) for one row of "Paragraphs to look at"."""
    start = " ".join(row["source"].split())
    start = start if len(start) <= 60 else start[:60].rsplit(" ", 1)[0] + "…"
    return (f"{row['number']} of {row['of']} ({row['page']})",
            f"{row['para_number']}: {start}" if row["para_number"] else row["para"],
            "; ".join(row["reasons"]))


def dismiss_flag(book: Book, row: dict) -> None:
    """The person looked and the paragraph is fine: take it off the list."""
    from .check import load_flags, set_page_flags
    pf = dict(load_flags(book.work).get(row["page"]) or {})
    if pf.pop(row["para"], None) is not None:
        set_page_flags(book.work, row["page"], pf)


def set_page_aside(book: Book, stem: str) -> Path | None:
    """Before a page is translated again: its translation moves to
    work/audit/earlier/ (not deleted), so the page counts as not translated."""
    tr = book.work / "translations"
    files = [f for f in (tr / f"{stem}.json", tr / f"{stem}.paras.json") if f.exists()]
    if not files:
        return None
    dest = book.work / "audit" / "earlier"
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        _replace_patiently(f, dest / f.name)
    return dest


def _replace_patiently(src: Path, dst: Path, tries: int = 20) -> None:
    """os.replace, waiting a moment while Windows reports the file in use:
    a virus scanner or the search indexer often holds a just-written file
    for a fraction of a second. A file kept open (a viewer) still fails."""
    import time
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.1)


def retranslate_page(book: Book, stem: str, provider: str, **kw) -> list[str]:
    """Translate one page again (the page of a paragraph to look at); the
    other pages are left as they are. The earlier translation is kept in
    work/audit/earlier/ and put back if the new one cannot be had."""
    dest = set_page_aside(book, stem)
    from .translate import forget_page_answers
    forget_page_answers(book.work, stem)   # a kept answer would give the same text again
    ok = False
    try:
        missing = translate_book(book, provider, only={stem}, **kw)
        ok = stem not in missing
        return missing
    finally:
        if dest and not ok:
            for f in dest.glob(f"{stem}*.json"):
                if f.name in (f"{stem}.json", f"{stem}.paras.json"):
                    os.replace(f, book.work / "translations" / f.name)


# ---------------------------------------------------------------- progress of a long job

def progress_text(what: str, done: int, total: int, seconds: float = 0.0, done_at_start: int = 0) -> str:
    """The line beside the progress bar: "Reading: page 12 of 300, about
    25 min left". The time left is worked out from this run's pages only."""
    if total <= 0:
        return what
    if what == "Downloading":   # the app's own update (appupdate.download): megabytes, not pages
        text = f"{what}: {done} of {total} MB"
    else:
        text = f"{what}: page {min(done + 1, total)} of {total}" if done < total else f"{what}: all {total} pages done"
    made = done - done_at_start
    if made >= 2 and seconds > 0 and done < total:
        left = seconds / made * (total - done)
        if left >= 5400:
            text += f", about {left / 3600:.0f} h left"
        elif left >= 90:
            text += f", about {left / 60:.0f} min left"
        else:
            text += ", about a minute left"
    return text


def translate_options(book: Book) -> dict:
    """The book's translation type and glossaries, and the app's request size
    and second passes (the passes need an API back-end)."""
    info = book.info
    opts = {"style": info.get("style") or "general", "glossaries": info.get("glossaries") or []}
    app_wide = ""
    try:
        from .desktop.settings import Settings
        st = Settings()
        opts.update(chunk_chars=st.chunk_chars or None, edit_pass=st.edit_pass, audit_pass=st.audit_pass)
        app_wide = st.translation_instructions
    except Exception:  # noqa: BLE001 - no settings (tests, servers)
        pass
    opts["instructions"] = style_instructions(book, app_wide)
    return opts


# ---------------------------------------------------------------- the reader's style instructions

def style_instructions(book: Book, app_wide: str | None = None) -> str:
    """What is sent with every translation request of this book about the
    style and language of the translation: the app's instructions for every
    book (Settings), unless the book leaves them out (book.json
    "instructions_default": false), and then the book's own (book.json
    "instructions")."""
    from .prompt import joined_instructions
    if app_wide is None:
        try:
            from .desktop.settings import Settings
            app_wide = Settings().translation_instructions
        except Exception:  # noqa: BLE001
            app_wide = ""
    info = book.info
    return joined_instructions(app_wide, info.get("instructions") or "", info.get("instructions_default", True) is not False)


def set_style_instructions(book: Book, text: str | None = None, use_default: bool | None = None) -> dict:
    """Saves the book's own instructions and whether the app's go with them;
    None leaves that one as it is. Pages already translated keep their
    translation (Translate this page again asks for one with them)."""
    from .prompt import clean_instructions
    changes = {}
    if text is not None:
        changes["instructions"] = clean_instructions(text)
    if use_default is not None:
        changes["instructions_default"] = bool(use_default)
    if changes:
        book.save_info(**changes)
    return {"instructions": book.info.get("instructions") or "",
            "use_app_instructions": book.info.get("instructions_default", True) is not False,
            "sent": style_instructions(book)}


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
        res = rebuild(book.work, text, progress=lambda m: print(m, flush=True), title=book.title)
        tag = "rebuilt" if text == "original" else "rebuilt-translated"
        for key, ext in (("pdf", ".pdf"), ("docx", ".docx")):
            if res.get(key):
                dst = book.root / f"{slugify(book.title)}-{tag}{ext}"
                shutil.copyfile(res[key], dst)
                out.append(dst)
    if not out:
        raise RuntimeError("nothing to rebuild: read the pages first")
    return out


def facing_book(book: Book) -> Path:
    """The facing edition from flow pages (rebuild/flow.py facing_edition):
    each page of the book as photographed, facing its translation as
    running text at a reading size; a translation longer than a page goes
    on over further pages, the original repeated beside each with a line in
    the margin at the lines it covers. Written next to the book."""
    import shutil

    from .library import slugify
    from .rebuild import facing_flow
    if not book.status()["translated"]:
        raise RuntimeError("no translated pages yet")
    rep = facing_flow(book.work, title=book.title, progress=lambda m: print(m, flush=True))
    dst = book.root / f"{slugify(book.title)}-facing-reading.pdf"
    shutil.copyfile(rep["pdf"], dst)
    return dst


def book_overview(book: Book) -> dict:
    """Where a book stands, as the app's window shows it: progress, the
    languages and type, photos to take again, unclear spots and words,
    paragraphs to look at, the files made, and the next step."""
    from .scripts import chosen
    st = book.status()
    info = book.info
    src, tgt = languages(book)
    sc = chosen(info)
    out = {"id": st["id"], "title": st["title"], "pages": st["pages"], "read": st["extracted"],
           "translated": st["translated"], "rendered": st["rendered"], "from": src, "into": tgt,
           "type": info.get("style") or "general", "written_in": sc.label if sc else "", "also_in": also_languages(book),
           "translator": info.get("backend") or "app default"}
    if st["extracted"]:
        rep = rescan_report(book)
        acts: dict[str, int] = {}
        for e in rep.get("rescan") or []:
            n = len(e.get("pages") or []) if e["action"] in ("assumed", "network") else len(e.get("pairs") or [1]) \
                if e["action"] == "order" else 1
            acts[e["action"]] = acts.get(e["action"], 0) + n
        names = {"add": "missing", "retake": "to_retake", "check": "to_check", "move": "out_of_place",
                 "remove": "sent_twice", "assumed": "page_number_assumed", "order": "pairs_put_in_order",
                 "network": "read_without_online_reader"}
        out["photos"] = {names[k]: v for k, v in acts.items() if k in names}
        out["unclear_spots"] = acts.get("unclear", 0)
        out["unclear_words"] = word_count(book, rep)
        from . import heads
        twins = heads.twins(book)
        if twins:                           # running heads read two ways: one answer each mends every page
            out["head_twins"] = len(twins)
        sg = script_suggestion(book)
        if sg:
            out["pages_read_as"] = sg["label"]
    if st["translated"]:
        out["paragraphs_to_look_at"] = len(flag_rows(book))
    made = sorted(p.name for p in book.root.iterdir() if p.is_file() and p.suffix.lower() in (".pdf", ".docx")
                  and p.name not in set(info.get("page_files") or []) and p != book.root / (info.get("pdf") or ""))
    out["made"] = made
    if st["extracted"] < st["pages"] or not st["extracted"]:
        out["next"] = "read the pages"
    elif st["translated"] < st["extracted"]:
        out["next"] = "translate"
    elif out.get("paragraphs_to_look_at") or out.get("unclear_spots") or out.get("unclear_words") \
            or out.get("head_twins"):
        out["next"] = "look at what is listed, then make the editions"
    else:
        out["next"] = "make the editions" if not made else "done"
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
    obj = parse_json_object(answer, salvage=False)  # refuse anything that is not the JSON object asked for
    ans = book.work / "answers"
    ans.mkdir(parents=True, exist_ok=True)
    # the answer says which request it is for (the one now waiting), so it
    # is never applied to other text should the page change
    hf = book.work / "requests" / f"{page}.hash"
    if hf.exists():
        obj["request_hash"] = hf.read_text(encoding="utf-8").strip()
        answer = json.dumps(obj, ensure_ascii=False, indent=1)
    (ans / f"{page}.json").write_text(answer, encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        translate_book(book, "manual")
    if is_done(book.work, stem):
        return True
    marker = book.work / "requests" / "next.json"
    return marker.exists() and json.loads(marker.read_text(encoding="utf-8"))["request"] != page


# --- new photos dropped on the "Pages to rescan" table -------------------------
def _label_value(label: str) -> float | None:
    """'p. 27' -> 27, 'daf 5' -> 5, 'daf 5b' -> 5.5."""
    import re
    m = re.match(r"(?:p\.|daf)\s*(\d+)(b?)$", (label or "").strip())
    return int(m.group(1)) + (0.5 if m.group(2) else 0) if m else None


def photo_number(photo: Path, book: Book) -> int | None:
    """The printed page number of a new photo: read at the foot or head
    centre first (quick), else by reading the whole photo."""
    import tempfile

    import numpy as np
    from PIL import Image
    from sefer_ocr import rescan
    with Image.open(photo) as im:
        gray = np.array(im.convert("L"))
    c = rescan.printed_number(gray, [0, 0, gray.shape[1], gray.shape[0]])
    if c and c[0][1] >= 2.0:
        return c[0][0]
    from sefer_ocr import extract as ex
    src, tgt = languages(book)
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d) / (Path(photo).stem + ".png")
        with Image.open(photo) as im:
            im.convert("RGB").save(tmp)
        ex.upright(tmp)
        data = ex.analyse_v3(tmp, "eng+heb", gutter=0, source=src, target=tgt, keep_lang="")
        with Image.open(tmp) as im:
            gray = np.array(im.convert("L"))
    segs = data.get("segments", [])
    lines = [l for s in segs for l in s.get("lines", [])]
    hf = {id(l) for s in segs if s.get("role") in ("head", "foot") for l in s.get("lines", [])}
    W, H = data.get("size") or [gray.shape[1], gray.shape[0]]
    c = rescan.number_candidates(lines, [0, 0, W, H], hf, src == "Hebrew")
    c2 = rescan.printed_number(gray, [0, 0, gray.shape[1], gray.shape[0]])
    best = sorted(c + c2, key=lambda kv: -kv[1])
    return best[0][0] if best and best[0][1] >= 2.0 else None


def _mark_done(book: Book, entry: dict, photo: Path, how: str) -> None:
    done = [d for d in (book.info.get("rescan_done") or []) if d.get("id") != item_id(entry)]
    done.append({"id": item_id(entry), "text": entry.get("text", ""), "file": Path(photo).name, "how": how,
                 "page": _row_page(entry)})
    book.save_info(rescan_done=done)


def _row_page(entry: dict) -> str:
    """The printed page(s) a row of the table is about, as the person reads them."""
    if entry.get("action") == "add":
        r = row_expects(entry)
        if not r:
            return ""
        lo, hi = r[0] - 0.5 + 1, r[1] + 0.5 - 1
        daf = "daf" in (entry.get("after") or {}).get("printed", "")
        if daf:
            return f"daf {lo:g}" if lo == hi else f"daf {lo:g}–{hi:g}"
        return f"p. {int(lo)}" if lo == hi else f"pp. {int(lo)}–{int(hi)}"
    w = entry.get("where") or {}
    return w.get("printed", "") + (" (assumed)" if w.get("printed") and w.get("assumed") else "")


def _image_name(ref: dict) -> str:
    f = ref.get("file") or ref.get("key", "")
    if ref.get("pdf_page"):
        f = f"page {ref['pdf_page']} of {f}"
    return f"{ref.get('image')} ({f})" if ref.get("image") else f


def row_cells(entry: dict) -> tuple[str, str, str]:
    """(page number, image, reason) for one row of the "Pages to rescan" table."""
    act = entry["action"]
    if act == "done":
        return (entry.get("page", ""), entry.get("file", ""), f"Done ({entry.get('how', '')}): {entry['text']}")
    if act == "number":
        w = entry["where"]
        return (_row_page(entry), _image_name(w), "No page number read (the photo may be fine): "
                "check the page, type its number, or drop a new photo")
    if act == "add" and entry.get("blank"):
        return (_row_page(entry), f"between {_image_name(entry['after'])} and {_image_name(entry['before'])}",
                f"Probably blank (the back of the section title on {_image_name(entry['blank'])}): "
                "add a photo only if it has print")
    if act == "add":
        return (_row_page(entry), f"between {_image_name(entry['after'])} and {_image_name(entry['before'])}",
                "Missing: photograph and add" + (f" ({entry['text'].split(':')[0].replace('Missing ', '')})"
                                                 if " of " in entry["text"].split(":")[0] else ""))
    if act in ("order", "assumed"):
        return ("", "", entry["text"])
    if act == "network":                      # read without a web reader: the photos are fine
        n = len(entry.get("pages") or [])
        return ("", f"{n} photo{'' if n == 1 else 's'}", "Connection: " + entry["text"])
    if act == "twin":
        t = entry["twin"]
        if t.get("kind") == "signs":             # head boxes of one sign (heads.find_signs)
            n = sum(len(f["places"]) for f in t["forms"])
            return (f"{t['pages']} page{'' if t['pages'] == 1 else 's'}", "running head",
                    f"{n} box{'' if n == 1 else 'es'} of one sign among the heads "
                    f"({', '.join(f['read'] + chr(0x200e) for f in t['forms'][:6])}{'…' if len(t['forms']) > 6 else ''}): "
                    "drop them? One answer for all")
        if t.get("kind") == "double":            # two heads read as one box (heads.find_double)
            return (f"{t['pages']} page{'' if t['pages'] == 1 else 's'}", "running head",
                    f"Two heads in one box (“{t['forms'][0]['read']}”\u200e): split it in two? One answer for all")
        if t.get("kind") == "whole":             # a head in pieces (heads.find_whole)
            return (f"{t['pages']} page{'' if t['pages'] == 1 else 's'}", "running head",
                    f"In pieces or cut short{' (or read as one sign)' if any(f.get('how') == 'sign' for f in t['forms']) else ''}: "
                    f"is “{t['head']}”\u200e printed whole there? One answer mends them")
        like = t.get("like") or []
        reads = lambda ws: ", ".join(f"“{w}”\u200e ({t['pages'][w]})" for w in ws)  # noqa: E731
        if len(t["words"]) == 1:                 # a head word with readings like it and no twin
            return (f"{sum(t['pages'][w] for w in like)} pages", "running head",
                    f"Is “{t['words'][0]}”\u200e printed here too: {reads(like[:5])}{'…' if len(like) > 5 else ''}? "
                    "One answer mends every page")
        return (f"{sum(t['pages'].values())} pages", "running head",
                "Which is printed: " + " or ".join(f"“{w}”\u200e ({t['pages'][w]})" for w in t["words"])
                + (f" (and {len(like)} reading{'' if len(like) == 1 else 's'} like them)" if like else "")
                + "? One answer mends every page")
    w = entry.get("where") or {}
    img = _image_name(w) + (f", {w['side']} page" if w.get("side") else "")
    text = entry["text"]
    if act in ("retake", "check"):
        reason = text.split(": ", 1)[1] if ": " in text else text
        if w.get("printed") and reason.startswith(w["printed"] + ": "):
            reason = reason[len(w["printed"]) + 2:]
        reason = ("Retake: " if act == "retake" else "Check: ") + reason
    elif act == "unclear":
        reason = f"Unclear spot: OCR read “{entry.get('ocr', '')[:50]}”" + \
                 (" (clear photo, unusual type: type it)" if entry.get("clear") else "")
    elif act == "word" and entry.get("group"):
        n = len(entry["group"])
        pages = []
        for g in entry["group"]:
            pg = _row_page(g) or str((g.get("where") or {}).get("image", ""))
            if pg and pg not in pages:
                pages.append(pg)
        reason = (f"Unclear word in {n} places: OCR read “{(entry.get('core') or entry.get('ocr', ''))[:40]}”"
                  + (f"; this book writes “{entry.get('core_offer') or entry['offer']}”" if entry.get("offer") else "")
                  + ". Look at them together: one answer")
        return (f"{n} places", ", ".join(pages[:4]) + ("…" if len(pages) > 4 else ""), reason)
    elif act == "word":
        reason = f"Unclear word: OCR read “{entry.get('ocr', '')[:40]}”"
    elif act == "move":
        reason = "Out of place: " + text.split(": it ", 1)[-1]
    elif act == "remove":
        reason = "Same page twice? " + text.split(" looks like ", 1)[-1]
    else:
        reason = text
    return (_row_page(entry), img, reason)


def row_expects(entry: dict) -> tuple[float, float] | None:
    """The page numbers a photo for this row may carry: (low, high), or None
    when the row has no number to check against."""
    if entry.get("action") == "add":
        a = _label_value((entry.get("after") or {}).get("printed", ""))
        b = _label_value((entry.get("before") or {}).get("printed", ""))
        if a is not None and b is not None:
            return a + 0.5, b - 0.5
        return None
    v = _label_value((entry.get("where") or {}).get("printed", ""))
    return (v, v) if v is not None else None


def place_on_row(book: Book, entry: dict, photos: list[Path], number_check: bool = True) -> dict:
    """New photo(s) dropped on one row of the table: a retake replaces the
    page, missing pages go in where they belong, a photo for an unclear spot
    or a page to check is kept as a second reading of that page. With
    number_check, a photo whose printed page number is read and does not fit
    the row is not placed: {"ok": False, "number": n, "expected": "p. 12"}."""
    act = entry["action"]
    if act in ("move", "remove", "order", "assumed", "word", "twin") or entry.get("done"):
        return {"ok": False, "reason": "this row takes no photo"}
    copies = [p for p in photos if book.copy_of(p)]
    photos = [p for p in photos if p not in copies]
    if not photos:
        return {"ok": False, "copies": [p.name for p in copies], "reason": "already in the book (the same picture)"}
    if number_check:
        want = row_expects(entry)
        for p in photos:
            n = photo_number(p, book)
            if want and n is not None and not want[0] <= n <= want[1]:
                return {"ok": False, "number": n, "file": p.name, "expected": _row_page(entry)}
    if act in ("retake", "number"):
        book.replace_page(entry["where"]["key"], photos[0])
        how = "replaced"
    elif act == "add":
        book.add_pages(entry["after"]["key"], photos)
        how = "added"
    else:   # unclear spot, page to check: another photo of the page
        book.add_pages(entry["where"]["key"], photos)
        how = "second photo"
    _mark_done(book, entry, photos[0], how)
    return {"ok": True, "how": how, "copies": [p.name for p in copies]}


def place_photos(book: Book, photos: list[Path]) -> dict:
    """New photos dropped on the general drop zone: each one's printed page
    number is read and the photo goes where it belongs: in place of a page
    to retake, among the missing pages, or (another photo of a page already
    in the book) beside it as a second reading. Exact copies of photos in the
    book are left out. Photos whose number can't be read or fits nowhere are
    returned as unmatched, to be dropped on their row.
    {"placed": [{"file", "number", "how", "row"}], "copies": [...], "unmatched": [{"file", "number"}]}"""
    rep = rescan_report(book)
    rows = rep.get("rescan") or []
    pages = [(r["key"], _label_value(r.get("printed", ""))) for r in rep.get("page_numbers") or []]
    out: dict = {"placed": [], "copies": [], "unmatched": []}
    numbered = []
    for p in photos:
        if book.copy_of(p):
            out["copies"].append(p.name)
            continue
        n = photo_number(p, book)
        if n is None:
            out["unmatched"].append({"file": p.name, "number": None})
        else:
            numbered.append((n, p))
    used_rows: set[str] = set()
    for n, p in sorted(numbered, key=lambda t: t[0]):
        row = next((e for e in rows if e["action"] == "retake" and row_expects(e) == (n, n)), None)
        if row:
            book.replace_page(row["where"]["key"], p)
            _mark_done(book, row, p, "replaced")
            out["placed"].append({"file": p.name, "number": n, "how": "replaced", "row": row["text"]})
            continue
        row = next((e for e in rows if e["action"] == "add" and row_expects(e)
                    and row_expects(e)[0] <= n <= row_expects(e)[1]), None)
        here = [k for k, v in pages if v is not None and v == n]
        before = [k for k, v in pages if v is not None and v < n]
        if row or here:
            after = here[-1] if here else (before[-1] if before else row["after"]["key"])
            new = book.add_pages(after, [p])
            if not new:
                out["copies"].append(p.name)
                continue
            pages.insert(next((i + 1 for i, (k, _) in enumerate(pages) if k == after), len(pages)), (new[0], n))
            how = "added" if row and not here else "second photo"
            hit = row or next((e for e in rows if e.get("where", {}).get("key") in here), None)
            if hit:
                if row:
                    used_rows.add(item_id(row))
                _mark_done(book, hit, p, how)
            out["placed"].append({"file": p.name, "number": n, "how": how, "row": hit["text"] if hit else ""})
        else:
            out["unmatched"].append({"file": p.name, "number": n})
    return out


def set_page_number(book: Book, ref: dict, number: int) -> dict:
    """The person typed the printed number of a page none could be read on
    (work/page_numbers.json, used by the check as read). Returns the new check."""
    key = ref["key"]
    if ref.get("side"):
        lp = book.work / "layout" / f"{key}.json"
        rtl = lp.exists() and json.loads(lp.read_text(encoding="utf-8")).get("direction") == "rtl"
        first = "right" if rtl else "left"
        key += ":0" if ref["side"] == first else ":1"
    p = book.work / "page_numbers.json"
    try:
        typed = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        typed = {}
    typed[key] = int(number)
    p.write_text(json.dumps(typed, indent=1), encoding="utf-8")
    (book.work / "rescan.json").unlink(missing_ok=True)
    return check_pages(book, quiet=True)


def place_photo_files(book: Book, files: list[Path]) -> dict:
    """place_photos() for files as dropped (PDFs become page images first)."""
    return place_photos(book, photos_from(files, book.work))


def table_rows(book: Book, report: dict | None = None) -> list[dict]:
    """The rows of the "Pages to rescan" table: rows already done (a photo
    placed for them) first, with done=True, then what the check asks for,
    with each page whose number was assumed as a row of its own, then the
    running heads read two ways (heads.rows) and the unclear words, grouped
    by word (word_rows)."""
    rep = report or rescan_report(book)
    rows = []
    for d in book.info.get("rescan_done") or []:
        rows.append({"action": "done", "done": True, "text": d.get("text", ""), "file": d.get("file", ""),
                     "how": d.get("how", ""), "page": d.get("page", "")})
    for e in rep.get("rescan") or []:
        if e["action"] == "assumed":
            for r in e.get("pages") or []:
                rows.append({"action": "number", "where": r,
                             "text": f"No page number read on {r.get('file') or r['key']}; "
                                     f"counted as {r.get('printed')} from the pages around it."})
        else:
            rows.append(e)
    from . import heads
    return rows + heads.rows(book) + word_rows(book, rep)
