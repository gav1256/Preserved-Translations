"""The window's "Book" menu: back up a book to one file and bring it back,
and the book's word list (how each name and term is written)."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from .. import backup, jobs, terms
from ..library import PackageError


class WordListDialog(QDialog):
    """"Word list": the book's glossary (work/glossary.json), one line per
    name or term: the word as the book prints it, how the translation
    writes it, a note."""

    def __init__(self, title: str, rows: list[dict], rtl_source: bool = True, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Word list: {title}")
        self.resize(640, 480)
        v = QVBoxLayout(self)
        intro = QLabel("How this book's translation writes each name and term. The translator adds words as it "
                       "goes. Change a line, add one or remove one; pages translated after that follow it.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Find a word…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.apply_filter)
        v.addWidget(self.filter)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["In the book", "In the translation", "Note"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Interactive)
        h.setSectionResizeMode(1, QHeaderView.Interactive)
        h.setStretchLastSection(True)
        self.table.setColumnWidth(0, 190)
        self.table.setColumnWidth(1, 210)
        self.rtl = rtl_source
        for r in rows:
            self._add(r.get("source", ""), r.get("target", ""), r.get("note", ""))
        v.addWidget(self.table, 1)
        self.count = QLabel()
        row = QHBoxLayout()
        add = QPushButton("Add a word")
        add.clicked.connect(self.add_row)
        self.b_remove = QPushButton("Remove")
        self.b_remove.clicked.connect(self.remove_rows)
        row.addWidget(add)
        row.addWidget(self.b_remove)
        row.addWidget(self.count)
        row.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        v.addLayout(row)
        self._count()

    def _add(self, source: str, target: str, note: str) -> int:
        i = self.table.rowCount()
        self.table.insertRow(i)
        for c, text in enumerate((source, target, note)):
            it = QTableWidgetItem(str(text or ""))
            if c == 0 and self.rtl:
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(i, c, it)
        return i

    def _count(self):
        n = self.table.rowCount()
        self.count.setText(f"{n} word{'' if n == 1 else 's'}")

    def add_row(self):
        self.filter.clear()
        i = self._add("", "", "")
        self._count()
        self.table.scrollToBottom()
        self.table.setCurrentCell(i, 0)
        self.table.editItem(self.table.item(i, 0))

    def remove_rows(self):
        for i in sorted({ix.row() for ix in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(i)
        self._count()

    def apply_filter(self, text: str):
        t = text.strip().lower()
        for i in range(self.table.rowCount()):
            cells = " ".join(self.table.item(i, c).text() for c in range(3)).lower()
            self.table.setRowHidden(i, bool(t) and t not in cells)

    def rows(self) -> list[dict]:
        return [{"source": self.table.item(i, 0).text(), "target": self.table.item(i, 1).text(),
                 "note": self.table.item(i, 2).text()} for i in range(self.table.rowCount())]


class BookMenu:
    """Mixed into the main window (which has book(), lib, say(), start(), refresh())."""

    def make_menu(self):
        m = self.menuBar().addMenu("&Book")
        self.a_backup = m.addAction("Back up this book…")
        self.a_backup.setToolTip("Save everything made for this book in one file, to keep or to move to another computer.")
        self.a_backup.triggered.connect(lambda: self.backup_dialog())
        self.a_restore = m.addAction("Bring back a backup…")
        self.a_restore.triggered.connect(lambda: self.restore_dialog())
        self.a_copies = m.addAction("Show automatic copies")
        self.a_copies.setToolTip("After reading or translating, a small copy of the book's text and translations "
                                 "is kept here (the last five).")
        self.a_copies.triggered.connect(self.open_backups)
        m.addSeparator()
        self.a_conv = m.addAction("Names and terms…")
        self.a_conv.triggered.connect(lambda: self.open_conventions())
        self.a_words = m.addAction("Word list…")
        self.a_words.triggered.connect(lambda: self.open_word_list())
        m.addSeparator()
        self.a_facing = m.addAction("Make facing edition")
        self.a_facing.setToolTip("A PDF with each page of the book beside its translation at a reading size. A "
                                 "long translation goes on over more pages; a line in the margin shows which "
                                 "lines each one covers.")
        self.a_facing.triggered.connect(lambda: self.make_facing())
        m.setToolTipsVisible(True)
        m.aboutToShow.connect(self._menu_state)

    def _menu_state(self):
        b, idle = self.book(), self.thread is None
        self.a_backup.setEnabled(bool(b) and idle)
        self.a_restore.setEnabled(idle)
        self.a_copies.setEnabled(bool(b))
        self.a_conv.setEnabled(bool(b) and self.b_conv.isEnabled())
        self.a_words.setEnabled(bool(b) and idle)
        self.a_facing.setEnabled(bool(b) and idle and b.status()["translated"] > 0)

    def make_facing(self):
        b = self.book()
        if b:
            self.start("Make facing edition", jobs.facing_book, b, then=lambda pdf: self.say(f"✓ Wrote {pdf}"))

    # --- backup -------------------------------------------------------------------
    def backup_dialog(self):
        b = self.book()
        if not b:
            return
        start = Path.home() / "Documents"
        f, _ = QFileDialog.getSaveFileName(self, "Back up this book",
                                           str((start if start.is_dir() else Path.home()) / f"{b.id}{backup.SUFFIX}"),
                                           "Book backup (*.zip)")
        if not f:
            return
        box = QMessageBox(QMessageBox.Question, "Back up this book",
                          "Include the page pictures?\n\nWith pictures the file can move the book to another "
                          "computer. Without them the file is small and holds your fixes, word list, settings "
                          "and translations.", parent=self)
        yes = box.addButton("With pictures", QMessageBox.YesRole)
        no = box.addButton("Text only", QMessageBox.NoRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() not in (yes, no):
            return
        self.backup_to(Path(f), pictures=box.clickedButton() is yes)

    def backup_to(self, dest: Path, pictures: bool = True):
        b = self.book()
        dest = Path(dest)
        if dest.suffix.lower() != ".zip":
            dest = dest.with_name(dest.name + backup.SUFFIX)
        self.start("Back up this book", backup.export_book, b, dest, pictures,
                   then=lambda p: self.say(f"✓ Backup saved: {p}"))

    def restore_dialog(self):
        f, _ = QFileDialog.getOpenFileName(self, "Bring back a backup", str(Path.home() / "Documents"),
                                           "Book backup (*.zip)")
        if not f:
            return
        zp = Path(f)
        try:
            old = backup.existing(self.lib, zp)
        except PackageError:
            QMessageBox.warning(self, "Bring back a backup",
                                "This file is not a book backup made with “Back up this book”.")
            return
        how = "ask"
        if old is not None:
            box = QMessageBox(QMessageBox.Question, "This book is already in the library",
                              f"The backup holds {backup.describe(zp)}.\n\n“{old.title}” is in the library "
                              "now. Replace it with the backup, or add the backup as a second book?\n\n"
                              "Before replacing, a small copy of the book as it is now is kept "
                              "(Book → Show automatic copies).", parent=self)
            rep = box.addButton("Replace", QMessageBox.DestructiveRole)
            cop = box.addButton("Add as a copy", QMessageBox.AcceptRole)
            box.addButton(QMessageBox.Cancel)
            box.setDefaultButton(cop)
            box.exec()
            if box.clickedButton() not in (rep, cop):
                return
            how = "replace" if box.clickedButton() is rep else "copy"
        self.restore_from(zp, how)

    def restore_from(self, zp: Path, how: str = "ask"):
        def then(res):
            b = res["book"]
            self.say(("✓ Replaced" if res["replaced"] else "✓ Added") + f" “{b.title}” from the backup."
                     + (f" The book as it was: {res['kept']}" if res["kept"] else ""))
            for n in res["notes"]:
                self.say(n)
            self.refresh(select=b.id)
        self.start("Bring back a backup", backup.restore, self.lib, Path(zp), how, then=then)

    def open_backups(self):
        b = self.book()
        d = backup.backups_dir(self.lib.root) / b.id if b else backup.backups_dir(self.lib.root)
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def copy_after_job(self, label: str, book_id: str | None):
        """After reading or translating: a small copy of the book's text
        files, in the background (the last five are kept)."""
        if not book_id or not label.startswith(("Read pages", "Translate")):
            return None
        try:
            b = self.lib.get(book_id)
        except (KeyError, OSError):
            return None

        def run():
            try:
                backup.auto_copy(b)
            except Exception:  # noqa: BLE001 - a copy that fails must not disturb the work
                pass
        t = threading.Thread(target=run, daemon=True, name="daflingo-copy")
        t.start()
        return t

    # --- word list ----------------------------------------------------------------
    def open_word_list(self):
        from .. import jobs
        b = self.book()
        if not b:
            return
        dlg = WordListDialog(b.title, terms.list_terms(b), jobs.is_hebrew_letters(b), self)
        if dlg.exec() == QDialog.Accepted:
            n = terms.save_terms(b, dlg.rows())
            what = [f"{v} {k}" for k, v in n.items() if v]
            self.say("Word list saved: " + (", ".join(what) if what else "no changes")
                     + (". Pages already translated stay as they are." if what and b.status()["translated"] else "."))
            return n
