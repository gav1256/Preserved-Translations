"""vFlat as a source of books.

vFlat's own way to get scans onto a computer is "Send to PC": the vFlat
Desktop app (pc.vflat.com, a vFlat Premium feature) receives what the phone
sends and saves it in a folder the person chooses, one sub-folder per vFlat
folder:

    <save folder>/<device> - <vFlat folder name>/<vFlat folder name> - <n>.jpg

where n is vFlat's own number for the photo. This module only reads that
folder (and vFlat Desktop's settings file, to find it); it never talks to
vFlat's servers or the phone.

- find_save_dir(): the folder vFlat Desktop saves into.
- list_books(): each vFlat folder as a book (name, device, photos, and the
  library book it was imported as, if any).
- import_book(): one vFlat folder into the library, in vFlat's order.
- fix_facing_order(): after reading, undo vFlat's swapped facing pages
  (right-to-left books came out left page first, pair by pair).
- sync(): photos added to the vFlat folder since: each is placed by its
  printed page number: a missing page is added in its place, a page the
  rescan table asked to retake is replaced, and a page already there is
  kept as a second reading of it (better-read lines are taken from it).
- quick_check(): the new photos looked at as they arrive, without OCR:
  one far less sharp than the book's other photos, or saved twice, is
  named at once, while the book is still open on the table.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from difflib import SequenceMatcher
from pathlib import Path

from .library import IMAGE_EXT, Book, Library, _natural

APP_DIR = "vFlat Send to PC"
SEP = " - "


def settings_file() -> Path:
    """vFlat Desktop's settings.json (it names the save folder)."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / APP_DIR / "settings.json"


def find_save_dir(settings: Path | None = None) -> Path | None:
    """Where vFlat Desktop saves what the phone sends: its settings' saveDirectory,
    else a 'vFlat' folder in Documents or the home folder. None if not found."""
    p = Path(settings) if settings else settings_file()
    try:
        d = json.loads(p.read_text(encoding="utf-8")).get("saveDirectory")
        if d and Path(d).is_dir():
            return Path(d)
    except (OSError, ValueError, AttributeError):
        pass
    for c in (Path.home() / "Documents" / "vFlat", Path.home() / "vFlat", Path.home() / "Documents" / "VFlat_Scans"):
        if c.is_dir():
            return c
    return None


def photo_number(p: Path) -> int | None:
    """vFlat's number of a photo: '<folder> - 12.jpg' -> 12."""
    m = re.search(r"(\d+)$", Path(p).stem)
    return int(m.group(1)) if m else None


def photos(folder: Path) -> list[Path]:
    """The folder's photos in vFlat's order (its numbers)."""
    fs = [p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXT
          and not p.name.startswith(".")]
    return sorted(fs, key=lambda p: (photo_number(p) is None, photo_number(p) or 0, _natural(Path(p.name))))


def split_name(folder: Path, files: list[Path] | None = None) -> tuple[str, str]:
    """(device, book name) of '<device> - <name>'. The photos are named
    '<name> - <n>.jpg', which tells where the device part ends even when the
    name has ' - ' in it too."""
    name = Path(folder).name
    for f in (files or [])[:5]:
        stem = re.sub(r"\s*-\s*\d+$", "", f.stem)
        if stem and name.endswith(SEP + stem):
            return name[: -len(SEP + stem)], stem
    if SEP in name:
        dev, book = name.split(SEP, 1)
        return dev, book
    return "", name


def _linked(lib: Library) -> dict[str, Book]:
    """Library books by the vFlat folder they came from (folder name)."""
    out = {}
    for b in lib.books():
        v = b.info.get("vflat") or {}
        key = v.get("folder_name") or b.info.get("origin")
        if key:
            out.setdefault(key, b)
    return out


def list_books(save_dir: Path, lib: Library | None = None) -> list[dict]:
    """Each vFlat folder: {path, name, device, photos, book (library id or ''), new}."""
    save_dir = Path(save_dir)
    if not save_dir.is_dir():
        return []
    linked = _linked(lib) if lib else {}
    out = []
    for d in sorted((p for p in save_dir.iterdir() if p.is_dir() and not p.name.startswith(".")),
                    key=lambda p: _natural(Path(p.name))):
        fs = photos(d)
        if not fs:
            continue
        dev, name = split_name(d, fs)
        b = linked.get(d.name)
        if b and not b.info.get("vflat"):
            link(b, d)                  # imported before as a plain folder
        new = len(new_photos(b, d)) if b else 0
        out.append({"path": str(d), "name": name, "device": dev, "photos": len(fs),
                    "book": b.id if b else "", "new": new})
    return out


def import_book(lib: Library, folder: Path, title: str | None = None) -> Book:
    """One vFlat folder as a book: its photos in vFlat's order, named after
    the vFlat folder (without the device). The folder is remembered, so
    photos added to it later can be picked up (sync)."""
    folder = Path(folder)
    fs = photos(folder)
    if not fs:
        raise FileNotFoundError(f"no photos in {folder}")
    _, name = split_name(folder, fs)
    book = lib.import_files(fs, title or name)
    book.save_info(origin=folder.name, vflat=_link_info(folder, [f.name for f in fs]))
    return book


def _link_info(folder: Path, seen: list[str]) -> dict:
    return {"folder": str(folder), "folder_name": folder.name, "seen": sorted(set(seen)),
            "order_checked": False, "second": {}, "unplaced": []}


def link(book: Book, folder: Path) -> dict:
    """Tie a book imported before (e.g. with 'Import folder') to its vFlat
    folder. Photos already in the book, or older than the book, count as seen."""
    folder = Path(folder)
    info = book.info
    added = info.get("added", "")
    import time
    seen = set(info.get("page_sources") or [])
    for f in photos(folder):
        if added and time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(f.stat().st_mtime)) <= added:
            seen.add(f.name)
    v = _link_info(folder, list(seen))
    v["order_checked"] = True          # it was read (and put in order) before
    book.save_info(vflat=v)
    return v


def folder_of(book: Book) -> Path | None:
    v = book.info.get("vflat") or {}
    p = Path(v["folder"]) if v.get("folder") else None
    return p if p and p.is_dir() else None


def new_photos(book: Book | None, folder: Path | None = None) -> list[Path]:
    """Photos in the book's vFlat folder it has not taken in yet."""
    if book is None:
        return []
    folder = Path(folder) if folder else folder_of(book)
    if not folder or not folder.is_dir():
        return []
    v = book.info.get("vflat")
    if not v:
        return []
    seen = set(v.get("seen") or [])
    return [f for f in photos(folder) if f.name not in seen]


# --- new photos looked at as they arrive (no OCR) --------------------------------
BLURRED = 0.4          # a photo under this share of the book's usual sharpness looks blurred
QUICK_REF = 12         # photos the book already has that give its usual sharpness
_quick: dict[tuple, tuple] = {}      # (path, size, time) -> (sharpness, hash of the bytes)


def sharpness(photo: Path, height: int = 1600, tile: int = 64) -> float | None:
    """How sharp the print of a photo is, without reading it: the variance
    of the Laplacian over the squares that hold print, with the contrast
    taken out and every photo scaled to one height, so photos of one book
    compare. About 0.4-0.6 for a sharp page; a photo out of focus or moved
    gets under half of that. None: no print found (a blank page, a picture)."""
    import cv2
    import numpy as np
    try:
        g = cv2.imdecode(np.fromfile(str(photo), np.uint8), cv2.IMREAD_GRAYSCALE)
    except OSError:
        return None
    if g is None or g.shape[0] < 200 or g.shape[1] < 200:
        return None
    k = height / g.shape[0]
    g = cv2.resize(g, (max(8, int(g.shape[1] * k)), height), interpolation=cv2.INTER_AREA).astype(np.float32)
    lap = cv2.Laplacian(g, cv2.CV_32F)
    vals = []
    for y in range(0, g.shape[0] - tile + 1, tile):
        for x in range(0, g.shape[1] - tile + 1, tile):
            sd = float(g[y:y + tile, x:x + tile].std())
            if sd >= 25:
                vals.append(float(lap[y:y + tile, x:x + tile].var()) / sd ** 2)
    return float(np.median(vals)) if len(vals) >= 12 else None


def _looked(p: Path) -> tuple | None:
    try:
        st = p.stat()
    except OSError:
        return None
    return _quick.get((str(p), st.st_size, st.st_mtime_ns))


def _look(p: Path) -> tuple | None:
    import hashlib
    try:
        st = p.stat()
        k = (str(p), st.st_size, st.st_mtime_ns)
        if k not in _quick:
            _quick[k] = (sharpness(p), hashlib.sha1(p.read_bytes()).hexdigest())
        return _quick[k]
    except OSError:
        return None


def quick_check(book: Book | None, budget: int = 8) -> list[dict]:
    """The new photos in the book's vFlat folder that should be taken again,
    found without OCR as they arrive: [{"photo": file name, "number":
    vFlat's number, "what": "blurred" | "same", "as": the other photo's
    number}]. blurred: under BLURRED of the usual sharpness of the book's
    photos (the median of the new ones and the last QUICK_REF it has);
    same: the very same picture as another photo of the folder. At most
    BUDGET photos are measured per call (a twentieth of a second each); the
    rest wait for the next call, so the window never stands still."""
    new = new_photos(book)
    if not new:
        return []
    folder = new[0].parent
    names = {f.name for f in new}
    old = [f for f in photos(folder) if f.name not in names][-QUICK_REF:]
    for f in new + old:
        if budget <= 0:
            break
        if _looked(f) is None:
            _look(f)
            budget -= 1
    got = {f: _looked(f) for f in new + old}
    vals = sorted(v[0] for v in got.values() if v and v[0] is not None)
    usual = vals[len(vals) // 2] if len(vals) >= 5 else None
    by_hash: dict[str, Path] = {}
    out = []
    for f in old + new:
        v = got.get(f)
        if not v:
            continue
        first = by_hash.setdefault(v[1], f)
        if f.name not in names:
            continue
        if first is not f:
            out.append({"photo": f.name, "number": photo_number(f), "what": "same", "as": photo_number(first)})
        elif usual and v[0] is not None and v[0] < BLURRED * usual:
            out.append({"photo": f.name, "number": photo_number(f), "what": "blurred"})
    return out


def quick_text(found: list[dict]) -> str:
    """quick_check's findings in a line for the person ('' when none)."""
    blurred = [str(d["number"] or d["photo"]) for d in found if d["what"] == "blurred"]
    same = [f"{d['number'] or d['photo']} (as {d['as']})" for d in found if d["what"] == "same"]
    parts = []
    if blurred:
        parts.append(f"Photo{'s' if len(blurred) > 1 else ''} {', '.join(blurred[:8])}{'…' if len(blurred) > 8 else ''} "
                     f"look{'' if len(blurred) > 1 else 's'} blurred: take {'them' if len(blurred) > 1 else 'it'} again.")
    if same:
        parts.append(f"Saved twice: {', '.join(same[:8])}{'…' if len(same) > 8 else ''}.")
    return " ".join(parts)


# --- printed page numbers ------------------------------------------------------

def _hebrew(lay: dict) -> bool:
    return lay.get("source_lang", lay.get("source")) == "Hebrew" or lay.get("direction") == "rtl"


def number_candidates(lay: dict) -> list[tuple[int, float]]:
    """Printed page number candidates of one single-page layout."""
    from sefer_ocr import rescan
    W, H = lay.get("size", [0, 0])
    lines, hf = [], set()
    for sg in lay.get("segments", []):
        for ln in sg.get("lines", []):
            lines.append(ln)
            if sg.get("role") in ("head", "foot"):
                hf.add(id(ln))
    return rescan.number_candidates(lines, [0, 0, W, H], hf, _hebrew(lay))


def _layouts(book: Book) -> list[tuple[str, dict]]:
    """(key, layout) of the book's pages, in the book's order."""
    out = []
    for n in book.info.get("page_files", []):
        lp = book.work / "layout" / f"{Path(n).stem}.json"
        if lp.exists():
            out.append((lp.stem, json.loads(lp.read_text(encoding="utf-8"))))
    return out


def printed_numbers(book: Book) -> dict[str, int]:
    """Page key -> printed page number, fitted as one rising sequence (pages
    whose number is not printed get it from their neighbours)."""
    from sefer_ocr import rescan
    lays = _layouts(book)
    slots = [number_candidates(l) for _, l in lays]
    chain, step = rescan.fit_numbers(slots)
    if step < 1:
        return {}                       # folio numbering (daf): not matched page by page
    nums = rescan.number_of_slots(len(slots), chain, step)
    return {k: int(n) for (k, _), n in zip(lays, nums) if n is not None}


def _best(cands: list[tuple[int, float]], min_score: float = 1.5) -> int | None:
    return cands[0][0] if cands and cands[0][1] >= min_score else None


# --- vFlat's swapped facing pages ---------------------------------------------------

def binding_side(img: Path) -> str:
    """Which edge of a page photo the binding was on: 'right' (a left-hand
    page), 'left' (a right-hand page) or '' (can't tell). The paper curves
    into the binding, so that edge comes out darker."""
    import numpy as np
    from PIL import Image
    with Image.open(img) as im:
        if im.width > im.height:
            return "wide"                # a photo of a whole spread or a page sideways: not one of a pair
        g = np.asarray(im.convert("L").resize((400, 560)), dtype=float)
    band = g[int(g.shape[0] * 0.15):int(g.shape[0] * 0.85)]
    cols = band.mean(axis=0)
    left, right = cols[:12].mean(), cols[-12:].mean()
    if right < left - 3:
        return "right"
    if left < right - 3:
        return "left"
    return ""


def swapped_pairs(sides: list[str], vnums: list[int | None],
                  numbers: list[int | None] | None = None) -> list[int]:
    """Where vFlat saved a right-to-left book's facing pages swapped: the
    index of the first photo of each pair to swap back.

    vFlat's two-page mode splits each photo of an open book into its left
    page, then its right page. In a right-to-left book the right page comes
    first, so every such pair is the wrong way round. A pair is a left-hand
    page (binding on its right) followed by a right-hand page, with vFlat
    numbers n, n+1; elsewhere the pairing of the nearest clear pair (the
    parity of n) decides, unless the two are clearly in order already.
    sides: binding_side() of each photo ('wide': never paired).
    numbers: the printed page numbers read (None: not read); where pairs
    clearly read n, n+1 rather than n+1, n, nothing is swapped (a book
    photographed one page at a time)."""
    n = len(sides)
    sure = [i for i in range(n - 1) if sides[i] == "right" and sides[i + 1] == "left"
            and vnums[i] is not None and vnums[i + 1] == vnums[i] + 1]
    if not sure:
        return []
    pairs, taken = [], set()
    for i in range(n - 1):
        va, vb = vnums[i], vnums[i + 1]
        if i in taken or va is None or vb != va + 1 or "wide" in (sides[i], sides[i + 1]):
            continue
        if i in sure:
            ok = True
        else:
            if sides[i] == "left" and sides[i + 1] in ("right", ""):
                continue                      # this pair is the right way round
            # the pair just before sets the step; else the nearest clear pair
            near = pairs[-1] if pairs and pairs[-1] == i - 2 else min(sure, key=lambda j: abs(j - i))
            ok = (vnums[near] - va) % 2 == 0
        if ok:
            pairs.append(i)
            taken |= {i, i + 1}
    if numbers:
        swapped = sum(1 for i in pairs if numbers[i] is not None and numbers[i + 1] is not None
                      and numbers[i + 1] == numbers[i] - 1)
        in_order = sum(1 for i in pairs if numbers[i] is not None and numbers[i + 1] is not None
                       and numbers[i + 1] == numbers[i] + 1)
        if in_order >= max(3, 2 * swapped):   # a few chance readings (list numbers) don't count
            return []
    return pairs


def _swap_files(a: Path, b: Path) -> None:
    if a.exists() and b.exists():
        t = a.with_name(a.name + ".swap")
        a.rename(t)
        b.rename(a)
        t.rename(b)
    elif a.exists():
        a.rename(b)
    elif b.exists():
        b.rename(a)


def swap_pages(book: Book, ka: str, kb: str) -> None:
    """Swap two pages' places in the book: their photos and everything made
    from them (read text, translation, rendered page) trade names."""
    info = book.info
    files = info["page_files"]
    na = next(n for n in files if Path(n).stem == ka)
    nb = next(n for n in files if Path(n).stem == kb)
    w = book.work
    _swap_files(w / "pages" / na, w / "pages" / nb)
    for d, ext in (("layout", ".json"), ("translations", ".json"), ("out", ".jpg"),
                   ("requests", ".txt"), ("answers", ".json")):
        _swap_files(w / d / f"{ka}{ext}", w / d / f"{kb}{ext}")
    for k, n in ((ka, na), (kb, nb)):    # a layout names its own image
        lp = w / "layout" / f"{k}.json"
        if lp.exists():
            lay = json.loads(lp.read_text(encoding="utf-8"))
            lay["image"] = n
            lp.write_text(json.dumps(lay, ensure_ascii=False, indent=1), encoding="utf-8")
    srcs = list(info.get("page_sources") or [])
    ia, ib = files.index(na), files.index(nb)
    if max(ia, ib) < len(srcs):
        srcs[ia], srcs[ib] = srcs[ib], srcs[ia]
    book.save_info(page_sources=srcs)


def fix_facing_order(book: Book) -> list[tuple[str, str]]:
    """After the pages are read: if vFlat saved the facing pages of this book
    swapped pair by pair, put them back in order. Returns the pairs swapped."""
    lays = _layouts(book)
    srcs = dict(zip((Path(n).stem for n in book.info.get("page_files", [])), book.info.get("page_sources") or []))
    vnums = [photo_number(Path(srcs.get(k, ""))) if srcs.get(k) else None for k, _ in lays]
    info = book.info
    if info.get("reading_direction") != "rtl" and info.get("language") != "he" and \
            not any(l.get("direction") == "rtl" for _, l in lays[:20]):
        return []                       # left-to-right books come out of vFlat in order
    sides = [binding_side(book.work / "pages" / l.get("image", k + ".png"))
             if (book.work / "pages" / l.get("image", k + ".png")).exists() else "" for k, l in lays]
    nums = [_best(number_candidates(l)) for _, l in lays]
    done = []
    for i in swapped_pairs(sides, vnums, nums):
        ka, kb = lays[i][0], lays[i + 1][0]
        swap_pages(book, ka, kb)
        done.append((ka, kb))
    if done:
        (book.work / "rescan.json").unlink(missing_ok=True)
        try:
            from sefer_ocr import extract as ex
            ex.write_links(book.work)    # paragraphs running on to the next page
        except Exception:  # noqa: BLE001 - links are redone on the next read
            pass
    return done


# --- photos added later ---------------------------------------------------------------

def read_photo(book: Book, photo: Path, work: Path) -> dict:
    """OCR one new photo on its own (as the book's pages are read)."""
    from PIL import Image
    from sefer_ocr import extract as ex
    from . import jobs
    src, tgt = jobs.languages(book)
    work.mkdir(parents=True, exist_ok=True)
    img = work / (Path(photo).stem + ".png")
    with Image.open(photo) as im:
        im.convert("RGB").save(img)
    ex.upright(img)
    keep = "heb" if tgt == "Hebrew" else ""
    lay = ex.analyse_v3(img, "eng+heb", gutter=0, source=src, target=tgt, keep_lang=keep)
    lay["image"] = img.name
    return lay


def _norm(t: str) -> str:
    return re.sub(r"[֑-ׇ\W_]+", "", t or "")


def second_reading(book: Book, key: str, dup: dict) -> int:
    """Use a second photo of page `key` to fix its badly read lines: where
    the same line reads with clearly higher confidence there, take that
    reading. Returns the number of lines changed."""
    lp = book.work / "layout" / f"{key}.json"
    if not lp.exists():
        return 0
    lay = json.loads(lp.read_text(encoding="utf-8"))
    other = [ln for sg in dup.get("segments", []) for ln in sg.get("lines", []) if (ln.get("text") or "").strip()]
    changed = 0
    for sg in lay.get("segments", []):
        if sg.get("fixed_by") or sg.get("kind") == "keep":
            continue
        for ln in sg.get("lines", []):
            t = ln.get("text") or ""
            if not t.strip():
                continue
            best, score = None, 0.0
            for o in other:
                r = SequenceMatcher(None, _norm(t), _norm(o["text"])).ratio()
                if r > score:
                    best, score = o, r
            if best is None or score < 0.6 or score == 1.0:
                continue
            if float(best.get("conf", 0)) >= float(ln.get("conf", 0)) + 10:
                if sg.get("text") and t in sg["text"]:
                    sg["text"] = sg["text"].replace(t, best["text"], 1)
                ln["text"], ln["conf"] = best["text"], best.get("conf", ln.get("conf"))
                ln["second_reading"] = True
                changed += 1
    if changed:
        lp.write_text(json.dumps(lay, ensure_ascii=False, indent=1), encoding="utf-8")
        tr = book.work / "translations" / f"{key}.json"   # translated from the old text
        if tr.exists():
            print(f"page {key} read better from the second photo; translate it again to use that", flush=True)
    return changed


def sync(book: Book, log=print) -> dict:
    """Take in the photos added to the book's vFlat folder since it was
    imported. Each is read and placed by its printed page number:
      - a number the book does not have: added between its neighbours
        (a missing page from the rescan table);
      - a page the rescan table asked to retake: replaces it;
      - a page already there: kept as a second reading of it.
    Photos whose number can't be read are listed under 'unplaced' for the
    person to place with the rescan table's buttons. The new and replaced
    pages are read on the next 'Read pages'."""
    from . import jobs
    new = new_photos(book)
    res = {"added": [], "replaced": [], "second": [], "unplaced": []}
    if not new:
        return res
    by_num = printed_numbers(book)                     # key -> printed
    key_of = {n: k for k, n in by_num.items()}
    rep = jobs.rescan_report(book)
    retake = {e["where"]["key"] for e in rep.get("rescan", []) if e["action"] in ("retake", "check") and e.get("where")}
    tmp = book.work / "incoming" / "vflat"
    v = dict(book.info.get("vflat") or {})
    seen = set(v.get("seen") or [])
    second = dict(v.get("second") or {})
    unplaced = list(v.get("unplaced") or [])
    for ph in new:
        try:
            lay = read_photo(book, ph, tmp)
        except Exception as e:  # noqa: BLE001 - one photo failing must not stop the rest
            log(f"could not read {ph.name}: {e}")
            continue
        n = _best(number_candidates(lay), 1.0)
        if n is None:
            res["unplaced"].append(ph.name)
            unplaced.append(str(ph))
            log(f"{ph.name}: no page number read; place it with the buttons below")
        elif n in key_of:
            k = key_of[n]
            if k in retake:
                book.replace_page(k, ph)
                res["replaced"].append((ph.name, n, k))
                log(f"{ph.name} is p. {n}: replaced the page you were asked to retake")
            else:
                fixed = second_reading(book, k, lay)
                d = book.work / "second" / k
                d.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ph, d / ph.name)
                second.setdefault(k, []).append(ph.name)
                res["second"].append((ph.name, n, k, fixed))
                log(f"{ph.name} is p. {n}, already in the book: kept as a second reading"
                    + (f" ({fixed} lines read better)" if fixed else ""))
        else:
            lower = [m for m in key_of if m < n]
            after = key_of[max(lower)] if lower else None
            k = book.add_pages(after, [ph])[0]
            key_of[n] = k
            res["added"].append((ph.name, n, k))
            log(f"{ph.name} is p. {n}: added in its place")
        seen.add(ph.name)
        v.update(seen=sorted(seen), second=second, unplaced=unplaced)
        book.save_info(vflat=v)                         # after each photo: a crash keeps what was done
    shutil.rmtree(tmp, ignore_errors=True)
    if res["second"] and not (res["added"] or res["replaced"]):
        jobs.check_pages(book, quiet=True)               # second readings may clear unclear spots
    return res
