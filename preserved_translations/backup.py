"""A book in one file: back it up, move it to another computer, bring it back.

    <title>.daflingo.zip
      backup.json        what this is, and the SHA-256 of every file in it
      book/book.json     the book's settings (title, languages, type, translator, glossaries)
      book/work/...      everything made for the book: layouts (with typed fixes),
                         work/book.json (profile, names and terms), glossary.json,
                         translations, kept answers, paragraphs to look at, rescan
                         list and history, Learn data; with pictures: the page
                         images and the pages already made
      book/source/...    with pictures, for a PDF book: the PDF

Without pictures the file is small (text files only): enough to put a
person's work back onto the same book, not to read its pages again.

Bringing a backup in is careful: the zip is unpacked beside the library
first (no path may leave it, no links, size limits), every file is checked
against its SHA-256, and a book already in the library is never written
over unless the caller says "replace" (then a small copy of the book as it
was is kept first, under <library>/_backups/<book>/).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import zipfile
from pathlib import Path

from .library import Book, Library, PackageError, safe_unzip, slugify

FORMAT = "daflingo-book-backup"
VERSION = 1
SUFFIX = ".daflingo.zip"
TEXT_EXT = {".json", ".jsonl", ".txt", ".hash", ".csv", ".md"}   # a person's work is in these
KEEP = 5                                                        # automatic copies kept per book


class BookExists(PackageError):
    """The backup's book is already in the library: ask the person first."""

    def __init__(self, book_id: str, title: str):
        super().__init__(f"“{title}” is already in the library. Bring the backup back from the Book menu "
                         "(or `restore --replace` / `restore --copy`) to replace the book or add a copy.")
        self.book_id, self.title = book_id, title


def backups_dir(lib_root: Path) -> Path:
    return Path(lib_root) / "_backups"


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _skip(p: Path) -> bool:
    n = p.name
    return n.startswith(".") or n.endswith((".tmp", ".swap")) or n == "Thumbs.db"


def book_files(book: Book, pictures: bool = True) -> list[tuple[Path, str]]:
    """(file, its name in the zip) for everything that goes into a backup."""
    root = book.root
    out = [(root / "book.json", "book/book.json")]
    tops = [book.work]
    if pictures and book.info.get("input") == "pdf":
        tops.append(root / "source")
    for top in tops:
        if not top.is_dir():
            continue
        for p in sorted(top.rglob("*")):
            if not p.is_file() or p.is_symlink() or any(_skip(q) for q in (p, *p.relative_to(top).parents)):
                continue
            if not pictures and p.suffix.lower() not in TEXT_EXT:
                continue
            out.append((p, "book/" + p.relative_to(root).as_posix()))
    return out


def export_book(book: Book, dest: Path | None = None, pictures: bool = True) -> Path:
    """Write the book's backup file and return its path. dest: a file, or a
    folder to put <book>.daflingo.zip in (default: the library's
    _backups/<book>/ folder). pictures=False: text files only."""
    if not (book.root / "book.json").exists():
        raise PackageError("this book has no book.json")
    dest = Path(dest) if dest else backups_dir(book.root.parent) / book.id
    if dest.is_dir() or not dest.suffix:
        dest.mkdir(parents=True, exist_ok=True)
        dest = dest / f"{book.id}{SUFFIX}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    files = book_files(book, pictures)
    sums: dict[str, str] = {}
    tmp = dest.with_name(f"{dest.name}.{os.getpid()}.tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            for p, name in files:
                # pictures are compressed already; the sum is of the bytes written,
                # so a file a job changes meanwhile still checks out
                kind = zipfile.ZIP_DEFLATED if p.suffix.lower() in TEXT_EXT else zipfile.ZIP_STORED
                h = hashlib.sha256()
                try:
                    zi = zipfile.ZipInfo.from_file(p, name)
                    zi.compress_type = kind
                    with open(p, "rb") as src, z.open(zi, "w", force_zip64=True) as out:
                        for block in iter(lambda: src.read(1 << 20), b""):
                            h.update(block)
                            out.write(block)
                except FileNotFoundError:        # removed while we were writing (a job at work)
                    continue
                sums[name] = h.hexdigest()
            manifest = {"format": FORMAT, "format_version": VERSION, "book_id": book.id, "title": book.title,
                        "made": time.strftime("%Y-%m-%dT%H:%M:%S"), "pictures": bool(pictures),
                        "pages": len(book.info.get("page_files") or []), "files": sums}
            z.writestr("backup.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        os.replace(tmp, dest)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return dest


def read_manifest(zp: Path) -> dict | None:
    """The backup's backup.json, or None when the file is not a book backup."""
    try:
        if not zipfile.is_zipfile(zp):
            return None
        with zipfile.ZipFile(zp) as z:
            if "backup.json" not in z.namelist() or z.getinfo("backup.json").file_size > 64 * 1024 ** 2:
                return None
            m = json.loads(z.read("backup.json").decode("utf-8"))
    except (OSError, ValueError, zipfile.BadZipFile, KeyError):
        return None
    return m if isinstance(m, dict) and m.get("format") == FORMAT else None


def is_backup(path: Path) -> bool:
    path = Path(path)
    return path.is_file() and path.suffix.lower() == ".zip" and read_manifest(path) is not None


def _checked(zp: Path, staging: Path) -> tuple[dict, Path]:
    """Unpack into staging and check every file; (manifest, the staged book folder)."""
    m = read_manifest(zp)
    if m is None:
        raise PackageError(f"{zp.name}: not a book backup")
    if int(m.get("format_version") or 1) > VERSION:
        raise PackageError(f"{zp.name}: made by a newer DafLingo; update the app to open it")
    sums = m.get("files")
    if not isinstance(sums, dict) or "book/book.json" not in sums:
        raise PackageError(f"{zp.name}: the backup lists no book")
    safe_unzip(zp, staging)                       # no path leaves staging, no links, size limits
    root = staging.resolve()
    found = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} - {"backup.json"}
    extra = sorted(n for n in found if n not in sums)
    if extra:
        raise PackageError(f"{zp.name}: holds a file the backup does not list ({extra[0]})")
    for name, want in sums.items():
        parts = name.split("/")
        ok = name == "book/book.json" or (len(parts) > 2 and parts[0] == "book" and parts[1] in ("work", "source"))
        if not ok or "\\" in name or ".." in parts or "" in parts:
            raise PackageError(f"{zp.name}: unexpected file in the backup ({name})")
        p = root / name
        if not p.is_file():
            raise PackageError(f"{zp.name}: a file is missing from the backup ({name}); the file may be cut short")
        if _sha(p) != want:
            raise PackageError(f"{zp.name}: a file is damaged ({name})")
    try:
        info = json.loads((root / "book" / "book.json").read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError):
        info = None
    if not isinstance(info, dict):
        raise PackageError(f"{zp.name}: the backup's book.json cannot be read")
    # the file names a book's own files give must stay inside the book
    names = [*(info.get("page_files") or []), *(info.get("pdfs") or []), *([info["pdf"]] if info.get("pdf") else [])]
    lay_dir = root / "book" / "work" / "layout"
    for lp in sorted(lay_dir.glob("*.json")) if lay_dir.is_dir() else []:
        try:
            lay = json.loads(lp.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(lay, dict) and lay.get("image") is not None:
            names.append(lay["image"])
            if not isinstance(lay["image"], str) or "/" in lay["image"]:
                raise PackageError(f"{zp.name}: a page names a picture outside the book ({lp.name})")
    for n in names:
        parts = str(n).replace("\\", "/").split("/")
        if not isinstance(n, str) or not n or n.startswith(("/", "~")) or ".." in parts or ":" in n:
            raise PackageError(f"{zp.name}: the book names a file outside itself ({n})")
    return m, root / "book"


def _picture_changes(old_work: Path, new_work: Path) -> list[str]:
    """Pages whose photo in the library is not the one the backup was made on."""
    def hashes(w):
        try:
            raw = json.loads((w / "pictures.json").read_text(encoding="utf-8"))
            return {k: v[0] for k, v in raw.items()}
        except (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError):
            return {}
    old, new = hashes(old_work), hashes(new_work)
    return sorted(k for k in new if k in old and old[k] != new[k])


def _book_id(m: dict, title: str) -> str:
    book_id = str(m.get("book_id") or "")
    if not re.fullmatch(r"[\w\-]{1,80}", book_id, flags=re.U) or book_id.startswith(("_", "-")):
        book_id = slugify(title)
    return book_id


def existing(lib: Library, zp: Path) -> Book | None:
    """The book in the library that this backup would replace, if any."""
    m = read_manifest(zp)
    if m is None:
        raise PackageError(f"{Path(zp).name}: not a book backup")
    root = lib.root / _book_id(m, str(m.get("title") or Path(zp).stem))
    return Book(root) if (root / "book.json").exists() else None


def restore(lib: Library, zp: Path, on_existing: str = "ask") -> dict:
    """Bring a backup into the library. on_existing, for a book that is
    already there: "ask" raises BookExists (nothing is changed), "replace"
    puts the backup in its place (a small copy of the book as it was is kept
    first), "copy" adds the backup as another book. Returns {"book": Book,
    "replaced", "pictures", "files", "kept": the copy kept before replacing,
    "notes": [sentences for the person], "photos_near": [a folder of photos
    beside a backup without pictures (pictures.photos_near; also kept in
    book.json as "photos_folder"), how many] or None}."""
    zp = Path(zp)
    if on_existing not in ("ask", "replace", "copy"):
        raise ValueError(on_existing)
    m = read_manifest(zp)
    if m is None:
        raise PackageError(f"{zp.name}: not a book backup")
    title = str(m.get("title") or zp.stem)
    book_id = _book_id(m, title)
    there = (lib.root / book_id / "book.json").exists()
    if there and on_existing == "ask":
        raise BookExists(book_id, Book(lib.root / book_id).title)
    staging = lib.root / f".restoring-{os.getpid()}-{int(time.time() * 1000)}"
    staging.mkdir()
    notes: list[str] = []
    kept = near = None
    try:
        m, staged = _checked(zp, staging)
        pictures = bool(m.get("pictures"))
        replaced = there and on_existing == "replace"
        if replaced:
            old = Book(lib.root / book_id)
            kept = export_book(old, _stamped(lib.root, book_id, "before-restore"), pictures=False)
            if pictures:
                aside = lib.root / f".replaced-{book_id}-{int(time.time() * 1000)}"
                os.replace(old.root, aside)
                try:
                    shutil.move(str(staged), old.root)
                except BaseException:
                    if not old.root.exists():
                        os.replace(aside, old.root)
                    raise
                for f in aside.iterdir():           # PDFs and Word files made before stay with the book
                    if f.is_file() and f.name != "book.json" and not (old.root / f.name).exists():
                        os.replace(f, old.root / f.name)
                shutil.rmtree(aside, ignore_errors=True)
            else:
                info = json.loads((staged / "book.json").read_text(encoding="utf-8"))
                names = info.get("page_files") or []
                if info.get("input") != "pdf":
                    gone = [n for n in names if not (old.work / "pages" / Path(n).name).exists()]
                    if gone:
                        raise PackageError(
                            f"{zp.name}: this backup has no page pictures, and the book in the library lacks "
                            f"{len(gone)} of its pages (first: {gone[0]}). Add it as a copy instead.")
                changed = _picture_changes(old.work, staged / "work")
                if changed:
                    notes.append(f"{len(changed)} page(s) have a different photo now than when the backup was "
                                 f"made ({', '.join(changed[:5])}{'…' if len(changed) > 5 else ''}): read them again.")
                # the book's text files become exactly the backup's; pictures stay
                if old.work.is_dir():
                    for p in sorted(old.work.rglob("*")):
                        if p.is_file() and p.suffix.lower() in TEXT_EXT and not _skip(p):
                            p.unlink()
                for p in sorted(staged.rglob("*")):
                    if p.is_file():
                        dst = old.root / p.relative_to(staged)
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(p, dst)
            book = old
        else:
            if there:                                  # copy
                target = lib._new_dir(title)
                target.rmdir()
            else:
                target = lib.root / book_id
                if target.exists():                    # a folder without book.json is in the way
                    target = lib._new_dir(title)
                    target.rmdir()
            shutil.move(str(staged), target)
            book = Book(target)
            if there:
                book.save_info(title=f"{title} (copy)")
            if not pictures:
                notes.append("This backup has no page pictures. The text and translations are here; "
                             "to show the pages again, Book → Find the page pictures… finds them in a folder "
                             "of the book's photos.")
                from . import pictures as pics
                near = pics.photos_near(zp.parent, lib.root) if pics.missing(book) else None
                if near:
                    book.save_info(photos_folder=str(near[0]))
                    notes.append(f"{near[1]} photos sit beside the backup ({near[0]}): the search can look there.")
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return {"book": book, "replaced": bool(there and on_existing == "replace"), "pictures": pictures,
            "files": len(m["files"]), "kept": kept, "notes": notes,
            "photos_near": [str(near[0]), near[1]] if near else None}


_COPY = re.compile(r"-(\d{8}-\d{6})(?:-(\d+))?(-[a-z\-]+)?\.daflingo\.zip$")


def _stamped(lib_root: Path, book_id: str, tag: str = "") -> Path:
    """A new file name under _backups/<book>/: <book>-<date>-<time>[-n][-tag]."""
    d = backups_dir(lib_root) / book_id
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    same = [_COPY.search(p.name) for p in d.glob(f"{book_id}-{stamp}*{SUFFIX}")]
    n = max((int(m.group(2) or 1) for m in same if m), default=0) + 1    # never a name used this second
    return d / f"{book_id}-{stamp}{f'-{n}' if n > 1 else ''}{'-' + tag if tag else ''}{SUFFIX}"


def auto_copies(book: Book) -> list[Path]:
    """The automatic copies of a book, oldest first (not the copies kept
    before a book was replaced: those are never cleared away)."""
    d = backups_dir(book.root.parent) / book.id
    if not d.is_dir():
        return []
    hits = [(m.group(1), int(m.group(2) or 1), p) for p in d.glob(f"*{SUFFIX}")
            if (m := _COPY.search(p.name)) and not m.group(3)]
    return [p for _, _, p in sorted(hits)]


def auto_copy(book: Book, keep: int = KEEP) -> Path | None:
    """A small copy (text files only, no pictures) of the book as it is now,
    under <library>/_backups/<book>/; the last `keep` are kept. None when
    nothing changed since the last copy. Called after a long job."""
    files = book_files(book, pictures=False)
    sums = {name: _sha(p) for p, name in files if p.exists()}
    have = auto_copies(book)
    if have:
        last = read_manifest(have[-1])
        if last and last.get("files") == sums:
            return None
    made = export_book(book, _stamped(book.root.parent, book.id), pictures=False)
    for old in auto_copies(book)[:-keep] if keep > 0 else []:
        try:
            old.unlink()
        except OSError:
            pass
    return made


def describe(zp: Path) -> str:
    """One line about a backup file, for the person."""
    m = read_manifest(zp)
    if m is None:
        return f"{Path(zp).name}: not a book backup"
    return (f"“{m.get('title')}”, {m.get('pages', '?')} pages, saved {str(m.get('made', ''))[:16].replace('T', ' ')}, "
            + ("with page pictures" if m.get("pictures") else "text only (no page pictures)"))
