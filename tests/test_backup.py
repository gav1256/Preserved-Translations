"""Book backup and move (backup.py): one file out, the same book back in."""
import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from preserved_translations import backup
from preserved_translations.library import Library, PackageError


def _book(tmp_path, package, name="lib"):
    lib = Library(tmp_path / name)
    b = lib.import_path(package)
    w = b.work
    for d in ("layout", "translations", "answers", "audit", "rescan", "learn", "out"):
        (w / d).mkdir(parents=True, exist_ok=True)
    (w / "book.json").write_text(json.dumps({"title": "Test", "conventions": {"divine_name": "hashem"}}), "utf-8")
    (w / "glossary.json").write_text(json.dumps({"terms": [{"source": "משה", "target": "Moshe"}]},
                                                ensure_ascii=False), "utf-8")
    (w / "layout" / "p001.json").write_text(json.dumps({"image": "p001.png", "segments": [
        {"id": "s1", "text": "typed fix", "fixed_by": "typed"}]}), "utf-8")
    (w / "translations" / "p001.json").write_text('{"s1": "שלום"}', "utf-8")
    (w / "answers" / "p001.json").write_text('{"translations": {}}', "utf-8")
    (w / "audit" / "flags.json").write_text('{"p001": {"a": ["x"]}}', "utf-8")
    (w / "rescan" / "history.jsonl").write_text('{"key": "p001", "new": "typed fix"}\n', "utf-8")
    (w / "learn" / "glosses.json").write_text('{"בית": "house"}', "utf-8")
    (w / "out" / "p001.jpg").write_bytes(b"\xff\xd8jpeg")
    b.save_info(style="shiurim", translator="ollama", glossaries=["amshinov"])
    return lib, b


def _hashes(root: Path) -> dict:
    """Every file of the book (but the copy of the package as it came in:
    the page pictures the app works on are in work/pages)."""
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and p.relative_to(root).parts[0] in ("work", "book.json")}


def test_export_delete_import_every_hash_matches(tmp_path, package):
    lib, b = _book(tmp_path, package)
    before = _hashes(b.root)
    assert any(k.startswith("work/pages/") for k in before)
    zp = backup.export_book(b, tmp_path / "out")
    assert zp.name == "test-book.daflingo.zip" and backup.is_backup(zp)
    assert "with page pictures" in backup.describe(zp)
    lib.delete(b.id)
    assert not lib.books()
    back = lib.import_path(zp)                      # the ordinary import takes a backup
    assert back.id == b.id and back.info["style"] == "shiurim" and back.info["translator"] == "ollama"
    assert _hashes(back.root) == before
    assert not list(lib.root.glob(".restoring-*"))


def test_move_to_another_library(tmp_path, package):
    _, b = _book(tmp_path, package)
    zp = backup.export_book(b, tmp_path / "b.zip")
    other = Library(tmp_path / "other")
    res = backup.restore(other, zp)
    assert res["book"].id == b.id and not res["replaced"] and res["pictures"]
    assert _hashes(res["book"].root) == _hashes(b.root)


def test_existing_book_is_not_written_over_without_asking(tmp_path, package):
    lib, b = _book(tmp_path, package)
    zp = backup.export_book(b, tmp_path / "b.zip", pictures=False)
    (b.work / "glossary.json").write_text('{"terms": []}', "utf-8")        # work done after the backup
    before = _hashes(b.root)
    with pytest.raises(backup.BookExists):
        backup.restore(lib, zp)
    with pytest.raises(PackageError):
        lib.import_path(zp)
    assert _hashes(b.root) == before and len(lib.books()) == 1
    # a copy: the book stays, another one is added
    res = backup.restore(lib, zp, "copy")
    assert res["book"].id != b.id and res["book"].title == "Test Book (copy)" and res["notes"]
    assert _hashes(b.root) == before
    # replace: the text files become the backup's, the pictures stay, and the book as it was is kept
    res = backup.restore(lib, zp, "replace")
    assert res["replaced"] and res["book"].id == b.id
    assert json.loads((b.work / "glossary.json").read_text("utf-8"))["terms"][0]["target"] == "Moshe"
    assert (b.work / "pages" / "p001.png").exists() and (b.work / "out" / "p001.jpg").exists()
    kept = backup.read_manifest(res["kept"])
    assert kept and not kept["pictures"]
    with zipfile.ZipFile(res["kept"]) as z:
        assert json.loads(z.read("book/work/glossary.json")) == {"terms": []}


def test_replace_with_pictures_keeps_made_files(tmp_path, package):
    lib, b = _book(tmp_path, package)
    zp = backup.export_book(b, tmp_path / "b.zip")
    (b.root / "test-book-translated.pdf").write_bytes(b"%PDF")
    (b.work / "translations" / "p002.json").write_text("{}", "utf-8")      # made after the backup
    res = backup.restore(lib, zp, "replace")
    assert res["replaced"] and not (b.work / "translations" / "p002.json").exists()
    assert (b.root / "test-book-translated.pdf").exists()
    assert not list(lib.root.glob(".replaced-*")) and len(lib.books()) == 1


def test_text_only_backup_is_small_and_notes_changed_photos(tmp_path, package):
    lib, b = _book(tmp_path, package)
    zp = backup.export_book(b, tmp_path / "b.zip", pictures=False)
    with zipfile.ZipFile(zp) as z:
        names = z.namelist()
    assert not [n for n in names if n.endswith((".png", ".jpg"))]
    assert "book/work/rescan/history.jsonl" in names and "book/work/learn/glosses.json" in names
    pics = json.loads((b.work / "pictures.json").read_text("utf-8"))
    pics["p001"][0] = "another photo"
    (b.work / "pictures.json").write_text(json.dumps(pics), "utf-8")
    res = backup.restore(lib, zp, "replace")
    assert any("different photo" in n and "p001" in n for n in res["notes"])
    # a book whose pages are gone cannot take a text-only backup in place
    (b.work / "pages" / "p002.png").unlink()
    with pytest.raises(PackageError, match="no page pictures"):
        backup.restore(lib, zp, "replace")


def _rezip(src: Path, dst: Path, change):
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        items = {i.filename: zin.read(i) for i in zin.infolist()}
        change(items)
        for name, data in items.items():
            zout.writestr(name, data)
    return dst


def test_unsafe_or_damaged_backups_are_refused(tmp_path, package):
    lib, b = _book(tmp_path, package)
    zp = backup.export_book(b, tmp_path / "b.zip", pictures=False)
    lib.delete(b.id)
    outside = tmp_path / "evil.txt"

    def traversal(items):
        m = json.loads(items["backup.json"])
        items["../evil.txt"] = b"x"
        m["files"]["../evil.txt"] = hashlib.sha256(b"x").hexdigest()
        items["backup.json"] = json.dumps(m).encode()

    def elsewhere(items):                       # a listed file outside book/work
        m = json.loads(items["backup.json"])
        items["book/extra/x.json"] = b"{}"
        m["files"]["book/extra/x.json"] = hashlib.sha256(b"{}").hexdigest()
        items["backup.json"] = json.dumps(m).encode()

    def unlisted(items):
        items["book/work/sneak.json"] = b"{}"

    def damaged(items):
        items["book/work/glossary.json"] = b'{"terms": [{"source": "x", "target": "changed"}]}'

    def missing(items):
        del items["book/work/glossary.json"]

    def newer(items):
        m = json.loads(items["backup.json"])
        m["format_version"] = 99
        items["backup.json"] = json.dumps(m).encode()

    def relist(items, name, data):
        m = json.loads(items["backup.json"])
        items[name] = data
        m["files"][name] = hashlib.sha256(data).hexdigest()
        items["backup.json"] = json.dumps(m).encode()

    def pages_outside(items):                   # book.json sends the reader to a file outside the book
        info = json.loads(items["book/book.json"])
        info["page_files"] = ["../../../secret.png"]
        relist(items, "book/book.json", json.dumps(info).encode())

    def picture_outside(items):                 # a layout names a picture outside the book
        relist(items, "book/work/layout/p001.json", json.dumps({"image": "../../../secret.png", "segments": []}).encode())

    for i, change in enumerate((traversal, elsewhere, unlisted, damaged, missing, newer, pages_outside,
                                picture_outside)):
        bad = _rezip(zp, tmp_path / f"bad{i}.zip", change)
        with pytest.raises(PackageError):
            backup.restore(lib, bad)
        assert not lib.books() and not outside.exists(), change.__name__
        assert not list(lib.root.glob(".restoring-*"))
    # a strange book id in the manifest cannot name a folder outside the library
    odd = _rezip(zp, tmp_path / "odd.zip", lambda it: it.__setitem__(
        "backup.json", json.dumps({**json.loads(it["backup.json"]), "book_id": "../../x"}).encode()))
    res = backup.restore(lib, odd)
    assert res["book"].root.parent == lib.root and res["book"].id == "test-book"
    assert not backup.is_backup(package)           # a Sefer Scanner package is not a backup


def test_automatic_copies_keep_the_last_five(tmp_path, package):
    lib, b = _book(tmp_path, package)
    first = backup.auto_copy(b)
    assert first and first.parent == lib.root / "_backups" / b.id
    assert backup.auto_copy(b) is None              # nothing changed: no new copy
    for i in range(7):
        (b.work / "glossary.json").write_text(json.dumps({"terms": [{"source": str(i), "target": "t"}]}), "utf-8")
        assert backup.auto_copy(b)
    copies = backup.auto_copies(b)
    assert len(copies) == 5 and first not in copies
    with zipfile.ZipFile(copies[-1]) as z:
        assert json.loads(z.read("book/work/glossary.json"))["terms"][0]["source"] == "6"
    assert [x.id for x in lib.books()] == [b.id]    # the copies folder is not a book


def test_cli_backup_and_restore(tmp_path, package, capsys):
    from preserved_translations.cli import main
    lib, b = _book(tmp_path, package)
    out = tmp_path / "moved.daflingo.zip"
    main(["backup", "Test Book", "-o", str(out), "--library", str(lib.root)])
    assert out.exists() and "wrote" in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        main(["restore", str(out), "--library", str(lib.root)])
    assert "already in the library" in str(e.value)
    main(["restore", str(out), "--copy", "--library", str(lib.root)])
    assert len(lib.books()) == 2
    main(["restore", str(out), "--library", str(tmp_path / "fresh")])
    assert [x.id for x in Library(tmp_path / "fresh").books()] == [b.id]
