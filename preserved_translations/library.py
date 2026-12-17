"""The book library used by the desktop app and the MCP server.

    <library>/
      <book-id>/
        book.json      title, language, source, settings (written by us)
        source/        the imported package, unpacked as it came
        work/          the pipeline's work folder: pages/, layout/, translations/, out/

A book backup (backup.py: one .daflingo.zip with everything made for a
book) comes back in through the same import; a book already in the library
is not written over that way.

Books come in as a Sefer Scanner package (a .zip, or the unzipped folder),
a PDF, or a set of page images (several selected images make one book, in
natural filename order). A folder of book folders (e.g. vFlat_Scans/<book>/)
imports each sub-folder as its own book. Package format: docs/BOOK-PACKAGE.md.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"}
MAX_UNPACKED = 8 * 1024 ** 3      # refuse zips that unpack to more than 8 GB
MAX_FILES = 20000


def default_root() -> Path:
    env = os.environ.get("PRESERVED_TRANSLATIONS_LIBRARY")
    if env:
        return Path(env).expanduser()
    try:
        from platformdirs import user_documents_dir
        return Path(user_documents_dir()) / "Preserved Translations"
    except ImportError:
        return Path.home() / "Documents" / "Preserved Translations"


def slugify(s: str) -> str:
    s = re.sub(r"[^\w\-]+", "-", s.strip(), flags=re.U).strip("-").lower()
    return s[:60] or "book"


class PackageError(ValueError):
    pass


def safe_unzip(zp: Path, dest: Path) -> None:
    """Unzip, refusing paths that leave dest, links, and zip bombs."""
    with zipfile.ZipFile(zp) as z:
        infos = z.infolist()
        if len(infos) > MAX_FILES:
            raise PackageError(f"{zp.name}: too many files ({len(infos)})")
        if sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise PackageError(f"{zp.name}: unpacks to more than {MAX_UNPACKED // 1024 ** 3} GB")
        root = dest.resolve()
        for i in infos:
            name = i.filename.replace("\\", "/")
            parts = PurePosixPath(name).parts
            if name.startswith("/") or ".." in parts or (parts and ":" in parts[0]):
                raise PackageError(f"{zp.name}: unsafe path in zip: {i.filename}")
            if stat.S_ISLNK(i.external_attr >> 16):
                raise PackageError(f"{zp.name}: zip contains a link: {i.filename}")
            if parts and (parts[0] == "__MACOSX" or parts[-1] == ".DS_Store"):
                continue
            target = (root / name).resolve()
            if root not in target.parents and target != root:
                raise PackageError(f"{zp.name}: unsafe path in zip: {i.filename}")
            if i.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)


def _pdf_pages(pdfs: list[Path]) -> int:
    """Pages in the PDFs (0 when one cannot be opened)."""
    n = 0
    for p in pdfs:
        try:
            import fitz
            with fitz.open(p) as doc:
                n += doc.page_count
        except Exception:  # noqa: BLE001 - counted when the pages are read
            pass
    return n


def _detect_language(book: "Book") -> None:
    """What a new book is written in, from a few sample pages, right at
    import, so it starts out set the right way round (a Hebrew sefer from
    Hebrew into English) instead of only once its pages are read. Left for
    the reading step when Tesseract is not installed yet."""
    if book.info.get("language") == "en":
        return
    from . import jobs
    if not jobs.find_tesseract():
        return
    try:
        jobs.detect_script(book)
    except Exception as e:  # noqa: BLE001 - the reading step tries again
        print(f"could not tell the book's language yet ({e})", flush=True)


def _natural(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.as_posix())]


PAGE_EXT = IMAGE_EXT | {".pdf"}


def _visible(p: Path) -> bool:
    return not p.name.startswith(".") and p.name != "__MACOSX"


def _holds_pages(folder: Path) -> bool:
    return any(p.suffix.lower() in PAGE_EXT or p.name == "book.json"
               for p in folder.rglob("*") if p.is_file() and _visible(p))


def book_folders(folder: Path) -> list[Path]:
    """The books in a folder of books, such as vFlat_Scans/<book name>/ for
    each book: its sub-folders that hold pages, and any .zip packages in it.
    Empty when the folder is one book itself (it has book.json, page images or
    a PDF of its own, or only one sub-folder with pages, or a "pages" folder)."""
    folder = Path(folder)
    if not folder.is_dir() or (folder / "book.json").exists():
        return []
    items = [p for p in folder.iterdir() if _visible(p)]
    if any(p.is_file() and p.suffix.lower() in PAGE_EXT for p in items):
        return []
    if any(p.is_dir() and p.name.lower() == "pages" for p in items):
        return []
    books = [p for p in items if (p.is_dir() and _holds_pages(p))
             or (p.is_file() and p.suffix.lower() == ".zip" and zipfile.is_zipfile(p))]
    if len(books) < 2 and not any(p.suffix.lower() == ".zip" for p in books):
        return []
    return sorted(books, key=lambda p: _natural(Path(p.name)))


def find_package_root(folder: Path) -> Path:
    """The folder holding book.json (the zip may or may not wrap it in <slug>/)."""
    if (folder / "book.json").exists():
        return folder
    hits = sorted(p.parent for p in folder.rglob("book.json"))
    if hits:
        return min(hits, key=lambda p: len(p.parts))
    subs = [p for p in folder.iterdir() if p.is_dir() and p.name != "__MACOSX"]
    files = [p for p in folder.iterdir() if p.is_file()]
    return subs[0] if len(subs) == 1 and not files else folder


def read_package(root: Path) -> dict:
    """Title, language and the ordered page files (or a PDF) of an unpacked package."""
    meta = {}
    bj = root / "book.json"
    if bj.exists():
        try:
            meta = json.loads(bj.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise PackageError(f"book.json is not valid JSON: {e}") from None
        if meta.get("format_version", 1) > 1:
            raise PackageError(f"package format version {meta['format_version']} is newer than this app "
                               "understands; update Preserved Translations")
    pages: list[Path] = []
    for entry in sorted(meta.get("pages") or [], key=lambda e: e.get("page", 0)):
        f = entry.get("file")
        if not f:
            continue
        p = (root / f).resolve()
        if root.resolve() not in p.parents:
            raise PackageError(f"book.json points outside the package: {f}")
        if p.exists():
            pages.append(p)
    if not pages:
        d = root / "pages" if (root / "pages").is_dir() else root
        pages = sorted((p for p in d.iterdir() if p.suffix.lower() in IMAGE_EXT), key=_natural)
    if not pages and not meta:  # e.g. a vFlat export: images in sub-folders
        pages = sorted((p for p in root.rglob("*") if p.suffix.lower() in IMAGE_EXT
                        and not p.name.startswith(".")), key=lambda p: _natural(p.relative_to(root)))
    pdfs = sorted(root.glob("*.pdf"), key=_natural) or \
        sorted((p for p in root.rglob("*.pdf") if not p.name.startswith(".")), key=_natural)
    if not pages and not pdfs:
        raise PackageError("no page images or PDF found in the package")
    return {
        "title": meta.get("title") or root.name,
        "language": meta.get("language") or "",
        "reading_direction": meta.get("reading_direction") or "",
        "pages": pages,
        "pdf": pdfs[0] if pdfs else None,
        "pdfs": pdfs,
        "dpi": int(meta.get("dpi") or 300),
        "meta": meta,
    }


@dataclass
class Book:
    root: Path

    @property
    def id(self) -> str:
        return self.root.name

    @property
    def info(self) -> dict:
        p = self.root / "book.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def save_info(self, **changes) -> dict:
        info = {**self.info, **changes}
        from .files import write_json
        write_json(self.root / "book.json", info)
        return info

    @property
    def title(self) -> str:
        return self.info.get("title") or self.id

    @property
    def work(self) -> Path:
        return self.root / "work"

    def inputs(self) -> list[Path]:
        """What the extract step reads: page images already copied into work/pages/, or the PDF."""
        info = self.info
        if info.get("input") == "pdf":
            return [self.root / "source" / f for f in info.get("pdfs") or [info["pdf"]]]
        return [self.work / "pages" / n for n in info.get("page_files", [])]

    def status(self) -> dict:
        w = self.work
        names = lambda d, ext: {p.stem for p in (w / d).glob(ext)} if (w / d).is_dir() else set()
        layouts, outs = names("layout", "*.json"), names("out", "*.jpg")
        trs = set()
        for st in names("translations", "*.json"):
            try:
                if not json.loads((w / "translations" / f"{st}.json").read_text(encoding="utf-8")).get("_partial"):
                    trs.add(st)
            except (ValueError, OSError):
                pass
        info = self.info
        n = len(info.get("page_files", []))
        if not n:                                # a PDF: its pages, before they are read too
            if info.get("input") == "pdf" and info.get("pdf_pages") is None:
                info = self.save_info(pdf_pages=_pdf_pages(self.inputs()))
            n = max(len(layouts), int(info.get("pdf_pages") or 0))
        pdf = self.output_pdf()
        try:
            from .jobs import languages
            src, tgt = languages(self)
        except Exception:  # noqa: BLE001 - a book.json from an older version
            src, tgt = "", info.get("target", "Hebrew")
        return {"id": self.id, "title": self.title, "pages": n, "extracted": len(layouts),
                "translated": len(trs & layouts), "rendered": len(outs & layouts),
                "pdf": str(pdf) if pdf.exists() else None,
                "language": info.get("language", ""), "from": src, "target": tgt}

    def output_pdf(self) -> Path:
        return self.root / f"{slugify(self.title)}-translated.pdf"

    # --- pages sent again (rescan) ------------------------------------------
    def upload_names(self) -> dict[str, str]:
        """Page key (p001) -> the file name the person uploaded, so a request
        to rescan names the photo they know."""
        info = self.info
        return {Path(n).stem: src for n, src in zip(info.get("page_files", []), info.get("page_sources", []))}

    def _as_pages(self) -> None:
        """A PDF book becomes a book of page images (the pages the extract
        step already rendered), so single pages can be replaced or added."""
        info = self.info
        if info.get("input") == "pages":
            return
        pages = self.work / "pages"
        names = sorted(p.name for p in pages.glob("*.png")) if pages.is_dir() else []
        if not names:
            raise PackageError("read the pages first (step 1), then replace or add pages")
        self.save_info(input="pages", page_files=names, pages_are_single=False,
                       page_sources=[f"{n} (from the PDF)" for n in names])

    # --- the same picture twice ---------------------------------------------
    def _keys(self) -> dict:
        """Page key -> (file hash, thumbnail) of the photo it was made from,
        in work/pictures.json (to know a photo sent again byte for byte, or
        saved again in another format)."""
        try:
            raw = json.loads((self.work / "pictures.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        import numpy as np
        return {k: (v[0], np.asarray(v[1], dtype=np.float32)) for k, v in raw.items()}

    def _save_keys(self, keys: dict) -> None:
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "pictures.json").write_text(
            json.dumps({k: [h, [[round(float(x), 1) for x in row] for row in th]] for k, (h, th) in keys.items()}),
            encoding="utf-8")

    def copy_of(self, photo: Path, keys: dict | None = None) -> str | None:
        """The page this photo is an exact copy of, if any."""
        from sefer_ocr.retakes import picture_key, same_picture
        keys = self._keys() if keys is None else keys
        k = picture_key(photo)
        return next((stem for stem, v in keys.items() if same_picture(k, v) and self._same_as_page(photo, stem)), None)

    def _same_as_page(self, photo: Path, stem: str) -> bool:
        """Close-up check against the page's own image (thumbnails can't tell
        two blank pages with different numbers apart)."""
        from sefer_ocr.retakes import same_pixels
        name = next((n for n in self.info.get("page_files", []) if Path(n).stem == stem), None)
        page = self.work / "pages" / name if name else None
        try:
            return bool(page and page.exists() and same_pixels(Path(photo), page))
        except OSError:
            return False

    def _note_dropped(self, names: list[str]) -> None:
        if names:
            self.save_info(dropped_copies=(self.info.get("dropped_copies") or []) + names)

    def _forget(self, stem: str) -> None:
        """Drop everything made from one page (it will be read again)."""
        w = self.work
        for f in (w / "rescan.json", w / "layout" / f"{stem}.json", w / "translations" / f"{stem}.json", w / "out" / f"{stem}.jpg",
                  w / "translations" / f"{stem}.paras.json"):
            if f.exists():
                f.unlink()
        # requests and answers: the page's own and those of its further
        # requests (<stem>~2, ...), so an old answer cannot meet new text
        for d in (w / "requests", w / "answers", w / "answers" / "stale", w / "audit"):
            if not d.is_dir():
                continue
            for f in list(d.iterdir()):
                if f.is_file() and (f.stem == stem or f.name.startswith(stem + "~")) \
                        and f.suffix in (".txt", ".json", ".hash"):
                    f.unlink()
        from .check import set_page_flags
        set_page_flags(w, stem, {})

    def _save_page(self, src: Path, name: str) -> None:
        from PIL import Image
        dst = self.work / "pages" / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(src) as im:
            im.convert("RGB").save(dst)

    def replace_page(self, key: str, photo: Path) -> str:
        """Put a new photo in place of page `key` (its layout file's name);
        it is read again on the next 'Read pages'."""
        self._as_pages()
        info = self.info
        files = info["page_files"]
        i = next((i for i, n in enumerate(files) if Path(n).stem == key), None)
        if i is None:
            raise KeyError(f"no page {key!r} in this book")
        self._save_page(Path(photo), files[i])
        from sefer_ocr.retakes import picture_key
        keys = self._keys()
        keys[key] = picture_key(Path(photo))
        self._save_keys(keys)
        srcs = info.get("page_sources") or list(files)
        srcs += [""] * (len(files) - len(srcs))
        srcs[i] = Path(photo).name
        self._forget(key)
        self.save_info(page_sources=srcs)
        return key

    def add_pages(self, after: str | None, photos: list[Path], skipped: list[str] | None = None) -> list[str]:
        """Insert new photos after page `after` (None: before the first), in
        the order given. Their names sort between the neighbours (p012a,
        p012b...), so every step keeps the book's order. A photo that is an
        exact copy of a page already in the book (or of one before it in
        `photos`) is not added: its name goes in `skipped`. (Another photo of
        a page already there is added; reading finds it and uses it as a
        second reading of that page.)"""
        from sefer_ocr.retakes import picture_key, same_picture, same_pixels
        self._as_pages()
        keys = self._keys()
        fresh = []
        for ph in photos:
            k = picture_key(Path(ph))
            if any(same_picture(k, v) and self._same_as_page(ph, stem) for stem, v in keys.items()) or \
                    any(same_picture(k, fk) and same_pixels(Path(ph), Path(f)) for f, fk in fresh):
                if skipped is not None:
                    skipped.append(Path(ph).name)
                continue
            fresh.append((ph, k))
        self._note_dropped([Path(ph).name for ph in photos if all(ph is not f for f, _ in fresh)])
        if not fresh:
            return []
        info = self.info
        files = list(info["page_files"])
        srcs = info.get("page_sources") or list(files)
        srcs += [""] * (len(files) - len(srcs))
        ext = ".png"
        if after is None:
            # before the first page: p001 -> p000a
            i, base = 0, (Path(files[0]).stem[:-1] + "0") if files else "p000"
        else:
            i = next((i + 1 for i, n in enumerate(files) if Path(n).stem == after), None)
            if i is None:
                raise KeyError(f"no page {after!r} in this book")
            base = Path(files[i - 1]).stem
        taken = {Path(n).stem for n in files}
        new = []
        letters = "abcdefghijklmnopqrstuvwxyz"
        k = 0
        for ph, key in fresh:
            while True:
                stem = base + letters[k % 26] * (k // 26 + 1)
                k += 1
                if stem not in taken:
                    break
            taken.add(stem)
            self._save_page(Path(ph), stem + ext)
            keys[stem] = key
            files.insert(i, stem + ext)
            srcs.insert(i, Path(ph).name)
            i += 1
            new.append(stem)
        self.save_info(page_files=files, page_sources=srcs)
        self._save_keys(keys)
        (self.work / "rescan.json").unlink(missing_ok=True)
        return new

    def move_page(self, key: str, after: str) -> str:
        """Put page `key` after page `after` (a page uploaded out of order)."""
        self._as_pages()
        name = next((n for n in self.info["page_files"] if Path(n).stem == key), None)
        if name is None:
            raise KeyError(f"no page {key!r} in this book")
        keys = self._keys()
        keys.pop(key, None)              # the page moves: not a copy of itself
        self._save_keys(keys)
        new = self.add_pages(after, [self.work / "pages" / name])[0]
        srcs = dict(zip(self.info["page_files"], self.info.get("page_sources") or []))
        self.remove_page(key)
        files = self.info["page_files"]
        self.save_info(page_sources=[srcs.get(name, "") if Path(n).stem == new else srcs.get(n, "") for n in files])
        return new

    def swap_pages(self, a: str, b: str) -> None:
        """Two pages change places (facing pages a scanner app saved the
        wrong way round): every file made from each page changes name with
        the other, so nothing is read again."""
        self._as_pages()
        info = self.info
        files = list(info["page_files"])
        stems = [Path(n).stem for n in files]
        if a not in stems or b not in stems:
            raise KeyError(f"no page {a if a not in stems else b!r} in this book")
        ia, ib = stems.index(a), stems.index(b)
        na, nb = files[ia], files[ib]
        w = self.work
        per_page = [("layout", ".json"), ("translations", ".json"), ("out", ".jpg"),
                    ("requests", ".txt"), ("answers", ".json")]

        def swap(pa: Path, pb: Path) -> None:
            tmp = pa.with_name(pa.name + ".swap")
            if pa.exists():
                pa.rename(tmp)
            if pb.exists():
                pb.rename(pa)
            if tmp.exists():
                tmp.rename(pb)
        swap(w / "pages" / na, w / "pages" / nb)
        for d, ext in per_page:
            swap(w / d / f"{a}{ext}", w / d / f"{b}{ext}")
        for stem, name in ((a, na), (b, nb)):         # a layout names its image
            lp = w / "layout" / f"{stem}.json"
            if lp.exists():
                lay = json.loads(lp.read_text(encoding="utf-8"))
                if lay.get("image") in (na, nb):
                    lay["image"] = name
                    lp.write_text(json.dumps(lay, ensure_ascii=False, indent=1), encoding="utf-8")
        srcs = list(info.get("page_sources") or files)
        srcs += [""] * (len(files) - len(srcs))
        srcs[ia], srcs[ib] = srcs[ib], srcs[ia]
        keys = self._keys()
        ka, kb = keys.pop(a, None), keys.pop(b, None)
        if kb is not None:
            keys[a] = kb
        if ka is not None:
            keys[b] = ka
        self._save_keys(keys)
        (w / "rescan.json").unlink(missing_ok=True)
        self.save_info(page_sources=srcs)

    def remove_page(self, key: str) -> None:
        """Take a page out of the book (a photo uploaded twice)."""
        self._as_pages()
        info = self.info
        files = list(info["page_files"])
        srcs = info.get("page_sources") or list(files)
        i = next((i for i, n in enumerate(files) if Path(n).stem == key), None)
        if i is None:
            raise KeyError(f"no page {key!r} in this book")
        self._forget(key)
        keys = self._keys()
        if keys.pop(key, None) is not None:
            self._save_keys(keys)
        f = self.work / "pages" / files[i]
        if f.exists():
            f.unlink()
        del files[i]
        if i < len(srcs):
            del srcs[i]
        self.save_info(page_files=files, page_sources=srcs)


class Library:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else default_root()
        self.root.mkdir(parents=True, exist_ok=True)

    def books(self) -> list[Book]:
        bs = [Book(p) for p in self.root.iterdir() if (p / "book.json").exists()]
        return sorted(bs, key=lambda b: b.info.get("added", ""), reverse=True)

    def get(self, book_id: str) -> Book:
        p = (self.root / book_id).resolve()
        if p.parent != self.root.resolve() or not (p / "book.json").exists():
            raise KeyError(f"no book {book_id!r} in the library")
        return Book(p)

    def _new_dir(self, title: str) -> Path:
        base = slugify(title)
        p, n = self.root / base, 2
        while p.exists():
            p, n = self.root / f"{base}-{n}", n + 1
        p.mkdir(parents=True)
        return p

    def import_path(self, src: Path, title: str | None = None) -> Book:
        """Import a Sefer Scanner package (.zip or folder), a PDF, or one image."""
        src = Path(src)
        if not src.exists():
            raise FileNotFoundError(src)
        if src.suffix.lower() == ".pdf" or src.suffix.lower() in IMAGE_EXT:
            return self.import_files([src], title)
        from . import backup
        if backup.is_backup(src):                 # a book saved with "Back up this book"
            return backup.restore(self, src, on_existing="ask")["book"]
        staging = self.root / f".importing-{os.getpid()}-{int(time.time() * 1000)}"
        staging.mkdir()
        try:
            if src.is_dir():
                shutil.copytree(src, staging / "pkg")
            elif zipfile.is_zipfile(src):
                safe_unzip(src, staging / "pkg")
            else:
                raise PackageError(f"{src.name}: not a book package (.zip), folder, PDF or image")
            root = find_package_root(staging / "pkg")
            pkg = read_package(root)
            if not pkg["meta"].get("title"):
                # a folder is named by the folder the person picked, not one inside it
                pkg["title"] = src.name if src.is_dir() else \
                    (src.stem if root == staging / "pkg" else root.name)
            title = title or pkg["title"]
            book_dir = self._new_dir(title)
            shutil.move(str(root), book_dir / "source")
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        shutil.rmtree(staging, ignore_errors=True)
        pkg = read_package(book_dir / "source")
        return self._finish(Book(book_dir), title, pkg, origin=src.name)

    def import_files(self, files: list[Path], title: str | None = None) -> Book:
        """Several page images (or PDFs) as one book, in natural filename order
        (page2 before page10). The title is their folder's name when they share one."""
        files = sorted((Path(f) for f in files), key=lambda p: (_natural(Path(p.name)), _natural(p)))
        if not title:
            parents = {f.resolve().parent for f in files}
            title = parents.pop().name if len(parents) == 1 and len(files) > 1 else files[0].stem
            title = title or files[0].stem
        book_dir = self._new_dir(title)
        src = book_dir / "source"
        src.mkdir()
        copied, used = [], set()
        for f in files:
            name, n = f.name, 2
            while name.lower() in used:          # same name from two folders
                name, n = f"{f.stem}-{n}{f.suffix}", n + 1
            used.add(name.lower())
            shutil.copy2(f, src / name)
            copied.append(src / name)
        pkg = read_package(src)
        imgs = [p for p in copied if p.suffix.lower() in IMAGE_EXT]
        if imgs:
            pkg["pages"] = imgs                  # keep the order chosen above
        return self._finish(Book(book_dir), title, pkg, origin=files[0].name)

    def import_any(self, paths: list[Path], title: str | None = None,
                   errors: list[str] | None = None) -> list[Book]:
        """What the app does with files and folders picked or dropped together:
        several images (or PDFs) make one book, as before; each folder or .zip is its own
        book, and a folder of book folders gives one book per sub-folder.
        With errors given, a book that can't be imported is noted there and the
        rest go on; without it the first problem is raised."""
        paths = [Path(p) for p in paths]
        loose = [p for p in paths if p.is_file() and p.suffix.lower() in PAGE_EXT]
        jobs_: list = []                           # (callable, label)
        if len(loose) > 1:
            jobs_.append((lambda: self.import_files(loose, title), loose[0].parent.name or loose[0].name))
            paths = [p for p in paths if p not in loose]
        for p in paths:
            shelf = book_folders(p) if p.is_dir() else []
            for q in shelf or [p]:
                t = title if len(paths) == 1 and not shelf else None
                jobs_.append((lambda q=q, t=t: self.import_path(q, t), q.name))
        books = []
        for run, label in jobs_:
            try:
                books.append(run())
            except (PackageError, OSError) as e:
                if errors is None:
                    raise
                errors.append(f"{label}: {e}")
        return books

    def _finish(self, book: Book, title: str, pkg: dict, origin: str) -> Book:
        pages_dir = book.work / "pages"
        pages_dir.mkdir(parents=True, exist_ok=True)
        page_files = []
        if pkg["pages"]:
            # the extract step turns images upright in place, so it works on copies
            from PIL import Image
            from sefer_ocr.retakes import picture_key, same_picture, same_pixels
            keys, kept, dropped = {}, [], []
            for p in pkg["pages"]:                # the same picture twice: keep one
                k = picture_key(p)
                if any(same_picture(k, v) and same_pixels(p, q) for q, v in kept):
                    dropped.append(p.name)
                else:
                    kept.append((p, k))
            pkg["pages"] = [p for p, _ in kept]
            width = max(3, len(str(len(pkg["pages"]))))
            for i, (p, k) in enumerate(kept, 1):
                name = f"p{i:0{width}d}.png"
                keys[Path(name).stem] = k
                if p.suffix.lower() == ".png":
                    shutil.copy2(p, pages_dir / name)
                else:
                    with Image.open(p) as im:
                        im.convert("RGB").save(pages_dir / name)
                page_files.append(name)
            book.save_info(input="pages", page_sources=[p.name for p in pkg["pages"]])
            book._save_keys(keys)
            book._note_dropped(dropped)
        else:
            from sefer_ocr.textlayer import has_text_layer
            rel = [p.relative_to(book.root / "source").as_posix() for p in pkg["pdfs"]]
            layer = any(has_text_layer(p) for p in pkg["pdfs"])
            book.save_info(input="pdf", pdf=rel[0], pdfs=rel, text_layer=layer, pdf_pages=_pdf_pages(pkg["pdfs"]))
        book.save_info(title=title, language=pkg["language"], reading_direction=pkg["reading_direction"],
                       dpi=pkg["dpi"], page_files=page_files, origin=origin,
                       made_by=pkg["meta"].get("made_by", ""),
                       target="English" if pkg["language"] == "he" else "Hebrew",
                       pages_are_single=bool(pkg["meta"].get("pages_are_single")) and bool(page_files),
                       added=time.strftime("%Y-%m-%dT%H:%M:%S"))
        _detect_language(book)
        return book

    def delete(self, book_id: str) -> None:
        shutil.rmtree(self.get(book_id).root)
