"""The window's "Book" menu: back up a book to one file and bring it back,
and the book's word list (how each name and term is written)."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from .. import backup, jobs, terms, update
from ..library import PackageError

SPLIT_BACK = "\0split"     # the person said a joined line is wrong: split it back (heads.unjoin)


class _UpdateSignal(QObject):
    done = Signal(str, object)


class WordListDialog(QDialog):
    """"Word list": the book's glossary (work/glossary.json), one line per
    name or term: the word as the book prints it, how the translation
    writes it, a note; and, once pages are translated, how often the
    translation kept that wording and what else the translator wrote
    (terms.list_with_usage). LOOK: the words to look at (terms.conflicts,
    with "suggest" and "cost" where a change is offered: terms.suggestions)."""

    def __init__(self, title: str, rows: list[dict], rtl_source: bool = True, parent=None, look: list[dict] | None = None,
                 paragraphs=None, open_page=None):
        """paragraphs(rows) -> the text of [{"page", "para"}] (terms.paragraphs
        of the book); open_page(page, word, parent): opens the page in Learn."""
        super().__init__(parent)
        self.paragraphs, self.open_page = paragraphs, open_page
        self.setWindowTitle(f"Word list: {title}")
        self.resize(860, 520)
        v = QVBoxLayout(self)
        intro = QLabel("How this book's translation writes each name and term. The translator adds words as it "
                       "goes. Change a line, add one or remove one; pages translated after that follow it.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        top = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Find a word…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.apply_filter)
        top.addWidget(self.filter, 1)
        self.look = {terms._norm(c["source"]): c for c in look or []}
        self.only_look = QCheckBox(f"Only words to look at ({len(self.look)})")
        self.only_look.setToolTip("Words the translator also wrote another way, or that some paragraphs do not follow.")
        self.only_look.setVisible(bool(self.look))
        self.only_look.toggled.connect(lambda *_: self.apply_filter(self.filter.text()))
        top.addWidget(self.only_look)
        v.addLayout(top)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["In the book", "In the translation", "Note", "Kept", "Also written"])
        self.table.horizontalHeaderItem(3).setToolTip("In how many of the translated paragraphs that have the word "
                                                      "the translation has this wording.")
        self.table.horizontalHeaderItem(4).setToolTip("Other wordings the translator proposed for the word, and how often.")
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        h = self.table.horizontalHeader()
        for c in range(4):
            h.setSectionResizeMode(c, QHeaderView.Interactive)
        h.setStretchLastSection(True)
        for c, wd in enumerate((170, 200, 150, 80)):
            self.table.setColumnWidth(c, wd)
        self.rtl = rtl_source
        for r in rows:
            self._add(r.get("source", ""), r.get("target", ""), r.get("note", ""), r)
        used = any(r.get("uses") or r.get("variants") for r in rows)
        self.table.setColumnHidden(3, not used)
        self.table.setColumnHidden(4, not used)
        v.addWidget(self.table, 1)
        # the word selected, when it is one to look at
        self.look_box = QWidget()
        lb = QHBoxLayout(self.look_box)
        lb.setContentsMargins(0, 0, 0, 0)
        self.look_lbl = QLabel()
        self.look_lbl.setWordWrap(True)
        self.b_use = QPushButton()
        self.b_use.clicked.connect(self.use_suggestion)
        self.b_show = QPushButton()
        self.b_show.setToolTip("The paragraphs that have this word and not this wording, each with its translation.")
        self.b_show.clicked.connect(lambda: self.show_paragraphs())
        lb.addWidget(self.look_lbl, 1)
        lb.addWidget(self.b_show)
        lb.addWidget(self.b_use)
        self.look_box.hide()
        v.addWidget(self.look_box)
        self.table.itemSelectionChanged.connect(self.show_look)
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

    def _add(self, source: str, target: str, note: str, info: dict | None = None) -> int:
        i = self.table.rowCount()
        self.table.insertRow(i)
        info = info or {}
        uses, kept = int(info.get("uses") or 0), int(info.get("kept") or 0)
        var = info.get("variants") or []
        also = ", ".join(f"{x['target']} ({x.get('n', 1)})" for x in var if isinstance(x, dict))
        c = self.look.get(terms._norm(source)) if source else None
        for col, text in enumerate((source, target, note, f"{kept} of {uses}" if uses else "", also)):
            it = QTableWidgetItem(str(text or ""))
            if col == 0:
                it.setData(Qt.UserRole, source)
                if self.rtl:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if col >= 3:
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            if col == 3 and c:
                it.setText("⚠ " + it.text())
                it.setToolTip(self.look_text(c))
            self.table.setItem(i, col, it)
        return i

    @staticmethod
    def look_text(c: dict) -> str:
        """Why a word is one to look at, and what a change would take, in plain words."""
        out = []
        if c.get("variants"):
            out.append("The translator also wrote this as " + ", ".join(
                f"“{x['target']}” ({x.get('n', 1)} time{'' if int(x.get('n', 1)) == 1 else 's'})"
                for x in c["variants"][:3]) + ".")
        missed = len(c.get("missed") or [])
        if missed:
            out.append(f"{missed} of the {c.get('uses', missed)} paragraphs with this word do not have “{c['target']}”.")
        cost = c.get("cost")
        if c.get("suggest") and cost:
            out.append(f"Changing to “{c['suggest']}”: replaced at once in {cost['in_place']} paragraph"
                       f"{'' if cost['in_place'] == 1 else 's'}"
                       + (f", {cost['again']} to translate again (about {cost['pages']} "
                          f"request{'' if cost['pages'] == 1 else 's'})." if cost["again"] else ", none to translate again."))
        return " ".join(out)

    def _look_row(self) -> tuple[int, dict | None]:
        i = self.table.currentRow()
        it = self.table.item(i, 0) if i >= 0 else None
        return i, (self.look.get(terms._norm(it.data(Qt.UserRole) or "")) if it and it.data(Qt.UserRole) else None)

    def show_look(self):
        i, c = self._look_row()
        self.look_box.setVisible(bool(c))
        if not c:
            return
        self.look_lbl.setText(self.look_text(c))
        sg = c.get("suggest") or ""
        self.b_use.setVisible(bool(sg) and self.table.item(i, 1).text().strip() != sg)
        self.b_use.setText(f"Use “{sg}”")
        n = len(c.get("missed") or [])
        self.b_show.setVisible(bool(n) and self.paragraphs is not None)
        self.b_show.setText(f"Show the {n} paragraphs" if n != 1 else "Show the paragraph")

    def show_paragraphs(self):
        """The word's paragraphs with their translations, to decide on the
        wording with the text in view."""
        i, c = self._look_row()
        if not c or self.paragraphs is None:
            return None
        dlg = ParagraphsDialog(c, self.paragraphs(c.get("missed") or []), self.rtl, self, self.open_page)
        self._shown = dlg
        dlg.exec()
        return dlg

    def use_suggestion(self):
        """The wording offered goes into the line; it is saved with Save."""
        i, c = self._look_row()
        if c and c.get("suggest"):
            self.table.item(i, 1).setText(c["suggest"])
            self.show_look()

    def _count(self):
        n = self.table.rowCount()
        self.count.setText(f"{n} word{'' if n == 1 else 's'}")

    def add_row(self):
        self.filter.clear()
        self.only_look.setChecked(False)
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
        only = self.only_look.isChecked()
        for i in range(self.table.rowCount()):
            cells = " ".join(self.table.item(i, c).text() for c in range(3)).lower()
            src = self.table.item(i, 0).data(Qt.UserRole) or ""
            self.table.setRowHidden(i, (bool(t) and t not in cells) or (only and terms._norm(src) not in self.look))

    def rows(self) -> list[dict]:
        return [{"source": self.table.item(i, 0).text(), "target": self.table.item(i, 1).text(),
                 "note": self.table.item(i, 2).text()} for i in range(self.table.rowCount())]


class ParagraphsDialog(QDialog):
    """The paragraphs of one word to look at: where each is, its text with
    the word marked, and its translation. A link opens the page in Learn."""

    def __init__(self, word: dict, paras: list[dict], rtl: bool = True, parent=None, open_page=None):
        import html
        import re
        from PySide6.QtWidgets import QTextBrowser
        super().__init__(parent)
        self.word, self.paras, self.open_page = word, paras, open_page
        n = len(paras)
        self.setWindowTitle(f"“{word['source']}”: {n} paragraph{'' if n == 1 else 's'}")
        self.resize(760, 560)
        v = QVBoxLayout(self)
        also = ", ".join(f"“{x['target']}”" for x in (word.get("variants") or [])[:3] if isinstance(x, dict))
        top = QLabel(f"The word list writes “{word['source']}” as “{word.get('target', '')}”. "
                     f"{'This paragraph does' if n == 1 else 'These paragraphs do'} not have that wording."
                     + (f" The translator also wrote {also}." if also else ""))
        top.setWordWrap(True)
        v.addWidget(top)
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(lambda url: self.open(url.toString()))
        mark = re.compile("(" + re.escape(html.escape(word["source"])) + ")")
        forms = [x for x in [word.get("target", "")] + [v_.get("target", "") for v_ in word.get("variants") or []
                                                         if isinstance(v_, dict)] if x]
        mark_tr = re.compile("(" + "|".join(re.escape(html.escape(f)) for f in forms) + ")", re.I) if forms else None
        out = []
        for k, p in enumerate(paras):
            src = mark.sub(r"<b>\1</b>", html.escape(p["source"]))
            tr = html.escape(p["translation"])
            tr = mark_tr.sub(r"<b>\1</b>", tr) if mark_tr else tr
            link = f' · <a href="{k}">Open this page in Learn</a>' if open_page else ""
            out.append(f"<p><i>Page {p['number']} of {p['of']} ({html.escape(p['page'])}){link}</i></p>"
                       f"<p dir=\"{'rtl' if rtl else 'ltr'}\" style=\"font-size:15pt\">{src}</p>"
                       f"<p style=\"font-size:11pt\">{tr}</p>")
        self.view.setHtml("<hr>".join(out) or "<p>These paragraphs are no longer translated.</p>")
        v.addWidget(self.view, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def open(self, k: str):
        try:
            p = self.paras[int(k)]
        except (ValueError, IndexError):
            return None
        return self.open_page(p["page"], self.word["source"], self) if self.open_page else None


class ReadersDialog(QDialog):
    """"Readers' record": how often each reader was right in this book, by
    the person's own answers (gold.report), and a way to check a few of the
    words that were settled without asking."""

    def __init__(self, book, parent=None):
        super().__init__(parent)
        from .. import gold
        self.book, self.gold = book, gold
        self.setWindowTitle(f"Readers' record: {book.title}")
        self.resize(560, 320)
        v = QVBoxLayout(self)
        intro = QLabel("Your own answers for unclear words and spots are the measure. What is settled without "
                       "asking you follows it: a reader that proves right here is trusted more, one that "
                       "does not, less.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        self.lines = QLabel()
        self.lines.setWordWrap(True)
        self.lines.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.lines, 1)
        srow = QHBoxLayout()
        srow.addWidget(QLabel("Series:"))
        self.series = QLineEdit(self.gold.series_name(book))
        self.series.setPlaceholderText("a name for books of one print, e.g. the publisher's (optional)")
        self.series.setToolTip("Books printed alike (one publisher, one type) can share their record. Give them "
                               "the same name here. A new book then starts from what the others showed, with "
                               "twice the usual number of answers, until it has answers of its own.")
        self.series.editingFinished.connect(self.set_series)
        srow.addWidget(self.series, 1)
        v.addLayout(srow)
        row = QHBoxLayout()
        self.settled = QLabel()
        self.b_check = QPushButton("Check 10 of them")
        self.b_check.setToolTip("Shows ten of the settled words (each in its line), headings and spots. Say if "
                                "each is right, or type it.")
        self.b_check.clicked.connect(self.check)
        row.addWidget(self.settled, 1)
        row.addWidget(self.b_check)
        v.addLayout(row)
        prow = QHBoxLayout()
        self.plain = QLabel()
        self.plain.setWordWrap(True)
        self.b_plain = QPushButton("Offer them again")
        self.b_plain.setToolTip("You said these words are right as read, so the book stopped offering them a quote "
                                "mark. This brings the offers back.")
        self.b_plain.clicked.connect(self.offer_again)
        prow.addWidget(self.plain, 1)
        prow.addWidget(self.b_plain)
        v.addLayout(prow)
        drow = QHBoxLayout()
        self.dropped = QLabel()
        self.dropped.setWordWrap(True)
        self.b_dropped = QPushButton("Look at them…")
        self.b_dropped.setToolTip("Each dropped box cut from its page, with a tick to bring it back.")
        self.b_dropped.clicked.connect(self.bring_back)
        drow.addWidget(self.dropped, 1)
        drow.addWidget(self.b_dropped)
        v.addLayout(drow)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        v.addWidget(bb)
        self.fill()

    def set_series(self):
        name = " ".join(self.series.text().split())
        if name != self.gold.series_name(self.book):
            self.book.save_info(series=name)
            self.fill()

    def fill(self):
        rep = self.gold.report(self.book)
        self.lines.setText("\n".join(rep["lines"]) or "No record yet. It starts with your first answers.")
        rows = self.gold.settled(self.book)
        n = len(rows)
        k = sum(1 for r in rows if r["action"] == "settled-spot")
        what = " and ".join(x for x in ((f"{n - k} word{'' if n - k == 1 else 's'}" if n - k else ""),
                                        (f"{k} heading{'' if k == 1 else 's'} or spot{'' if k == 1 else 's'}"
                                         if k else "")) if x)
        self.settled.setText(f"{what} settled without asking, not checked yet." if n else "Nothing settled to check.")
        self.b_check.setEnabled(bool(n))
        self.b_check.setText(f"Check {min(10, n)} of them" if n else "Check")
        from .. import spots
        plain = sorted(spots.plain_words(self.book))
        self.plain.setText("Not offered with a quote mark any more (you said they are right as read): "
                           + ", ".join(plain[:12]) + ("…" if len(plain) > 12 else "") + ".")
        self.plain.setVisible(bool(plain))
        self.b_plain.setVisible(bool(plain))
        from .. import heads
        boxes = heads.dropped_boxes(self.book)
        signs: dict[str, int] = {}
        for e in boxes:
            signs[e["sign"]] = signs.get(e["sign"], 0) + 1
        top = sorted(signs.items(), key=lambda kv: -kv[1])
        self.dropped.setText(
            f"{len(boxes)} box{'' if len(boxes) == 1 else 'es'} of one sign dropped from the running heads "
            f"of {len({e['key'] for e in boxes})} page{'' if len({e['key'] for e in boxes}) == 1 else 's'}: "
            + ", ".join(f"“{s}”\u200e" + (f" {n}" if n > 1 else "") for s, n in top[:8])   # each sign kept in its place
            + ("…" if len(top) > 8 else "."))
        self.dropped.setVisible(bool(boxes))
        self.b_dropped.setVisible(bool(boxes))

    def bring_back(self):
        from .. import heads
        from .ask_dialogs import DroppedHeadsDialog
        dlg = DroppedHeadsDialog(self.book, heads.dropped_boxes(self.book), self)
        parent = self.parent()
        say = parent.say if parent is not None and hasattr(parent, "say") else (lambda text: None)
        if dlg.exec() == QDialog.Accepted and dlg.picked:
            r = heads.bring_back(self.book, dlg.picked)
            self.brought = r
            say(f"{r['back']} box{'' if r['back'] == 1 else 'es'} put back in the running heads of "
                f"{len(r['pages'])} page{'' if len(r['pages']) == 1 else 's'}.")
        if dlg.result() == QDialog.Accepted and getattr(dlg, "never", None):
            new = heads.never_drop(self.book, dlg.never)
            if new:
                say("Not dropped on the pages read from now on: " + ", ".join(f"“{x}”\u200e" for x in new) + ".")
        self.fill()

    def offer_again(self):
        from .. import spots
        spots.offer_again(self.book)
        self.fill()

    def ask(self, e: dict) -> str | None:
        """One settled word shown in its line (or a settled spot, cut from
        the page): "" = right, a text = what is printed, None = stop."""
        import io
        from PySide6.QtGui import QPixmap
        from PySide6.QtWidgets import QInputDialog
        from .. import jobs
        spot = e["action"] == "settled-spot"
        title = "Check a settled " + ("spot" if spot else "word")
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setText(f"Settled as “{e['ocr']}”" + (f" (OCR read “{e['was']}”)." if e["was"] != e["ocr"] else
                                                  " (as OCR read it).")
                    + ("\nIs that what is printed here?" if spot else "\nIs that what is printed in the box?"))
        im = self.gold.spot_picture(self.book, e) if spot else jobs.word_picture(self.book, e)
        if im is not None:
            buf = io.BytesIO()
            im.save(buf, "PNG")
            pm = QPixmap()
            pm.loadFromData(buf.getvalue())
            box.setIconPixmap(pm.scaledToWidth(min(760, max(pm.width(), 300)), Qt.SmoothTransformation))
        yes = box.addButton("Right", QMessageBox.YesRole)
        from .. import heads
        joined = spot and heads.join_note(self.book, e["where"]["key"], e["seg"]) is not None
        split = box.addButton("Wrong: split it back", QMessageBox.NoRole) if joined else None
        if split is not None:
            split.setToolTip("These were separate boxes before they were joined into one line. Put them back as "
                             "they were; they are not joined again.")
        typ = box.addButton("Type the text…" if spot else "Type the word…", QMessageBox.NoRole)
        box.addButton("Stop", QMessageBox.RejectRole)
        self.last_box = box
        box.exec()
        if box.clickedButton() is yes:
            return ""
        if split is not None and box.clickedButton() is split:
            return SPLIT_BACK
        if box.clickedButton() is typ:
            text, ok = QInputDialog.getText(self, title, "Type it as printed." if spot else
                                            "Type the boxed word as printed.", text=e["ocr"])
            return " ".join(text.split()) if ok and text.strip() else None
        return None

    def check(self):
        done = wrong = 0
        for e in self.gold.sample(self.book, 10):
            said = self.ask(e)
            if said is None:
                break
            if said == SPLIT_BACK:
                from .. import heads
                if heads.unjoin(self.book, e["where"]["key"], e["seg"]) == "split":
                    done += 1
                    self.split_back = getattr(self, "split_back", 0) + 1
                continue
            if self.gold.check_settled(self.book, e, said or None):
                done += 1
                wrong += bool(said) and said != e["ocr"]
        self.checked = (done, wrong)
        self.fill()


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
        self.a_readers = m.addAction("Readers' record…")
        self.a_readers.setToolTip("How often each reader was right in this book, by your own answers; check a few "
                                  "of the words that were settled without asking you.")
        self.a_readers.triggered.connect(lambda: self.open_readers())
        self.a_pictures = m.addAction("Find the page pictures…")
        self.a_pictures.setToolTip("Pages read before whose pictures are not here (a backup without pictures): "
                                   "choose a folder of the book's photos. Each page gets the photo whose ink "
                                   "lies where the page's lines are, cut and scaled to fit.")
        self.a_pictures.triggered.connect(lambda: self.find_pictures())
        self.a_update = m.addAction("Update this book…")
        self.a_update.setToolTip("A book read by an older version of DafLingo gets the newer repairs (quote marks "
                                 "of abbreviations, notes and their numbers). No page is read again. You see what "
                                 "would change first.")
        self.a_update.triggered.connect(lambda: self.update_book())
        self.a_proof = m.addAction("Proofread with AI (text only)…")
        self.a_proof.setToolTip("For a scan our OCR reads badly: the AI reader set in Settings → OCR corrects the "
                                "text of the pages not proofread yet. Only text is sent. Words it restores beyond "
                                "look-alike letters are put in {curly braces}.")
        self.a_proof.triggered.connect(lambda: self.proofread())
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
        self.a_readers.setEnabled(bool(b) and idle and b.status()["extracted"] > 0)
        self.a_update.setEnabled(bool(b) and idle and b.status()["extracted"] > 0)
        self.a_pictures.setEnabled(bool(b) and idle and b.status()["extracted"] > 0)
        self.a_facing.setEnabled(bool(b) and idle and b.status()["translated"] > 0)
        self.a_proof.setEnabled(bool(b) and idle and b.status()["extracted"] > 0)

    def proofread(self):
        b = self.book()
        if not b:
            return
        if not self.st.spot_reader:
            QMessageBox.information(self, "Proofread with AI", "Choose the AI reader first: Settings → OCR, "
                                    "\"Before asking me, let an AI model try to read unclear spots\".")
            return

        def done(r):
            n = sum(r.values())
            self.say(f"✓ AI proofreading: {n} lines corrected on {len(r)} pages." if r
                     else "Every page was proofread before.")
            self.refresh()
        self.start("AI proofreads the text", jobs.proofread_book, b, self.st.spot_reader, then=done,
                   progress="Proofreading", **self.st.spot_kwargs())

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
            near = res.get("photos_near")
            if near and self.thread is None and self.ask_photos_near(*near):
                self.find_pictures(near[0])
        self.start("Bring back a backup", backup.restore, self.lib, Path(zp), how, then=then)

    def ask_photos_near(self, folder: str, n: int) -> bool:
        """A backup without pictures came in, with a folder of photos beside it: look there now?"""
        box = QMessageBox(QMessageBox.Question, "Find the page pictures",
                          f"This backup has no page pictures, and {n} photos sit beside it in\n{folder}\n\n"
                          "Look for the book's page pictures among them now? Each photo is matched to its page by "
                          "the page's text lines; a photo that is no page of the book is left.", parent=self)
        yes = box.addButton("Look for them", QMessageBox.YesRole)
        box.addButton("Not now", QMessageBox.NoRole)
        box.exec()
        return box.clickedButton() is yes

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

    # --- a book read by an older version --------------------------------------------
    def make_update_row(self) -> QWidget:
        """The line under the book's title that offers the update, once."""
        self.update_row = QWidget()
        r = QHBoxLayout(self.update_row)
        r.setContentsMargins(0, 0, 0, 0)
        self.update_lbl = QLabel()
        self.update_lbl.setWordWrap(True)
        self.b_update = QPushButton("See what changes…")
        self.b_update_no = QPushButton("Not now")
        self.b_update.clicked.connect(lambda: self.update_book())
        self.b_update_no.clicked.connect(lambda: self.update_decline())
        r.addWidget(self.update_lbl, 1)
        r.addWidget(self.b_update)
        r.addWidget(self.b_update_no)
        self.update_row.hide()
        self._update_sig = _UpdateSignal()
        self._update_sig.done.connect(self._update_checked)
        self._update_looking: set[str] = set()
        self._update_offer = None
        return self.update_row

    def show_update(self, b):
        """Offer the update when the book's pages are older than the
        engine. The look itself (a dry run) is made off the window's
        thread, and only when the book or the engine changed since."""
        self._update_offer = None
        self.update_row.hide()
        if b is None or self.thread is not None or not (b.work / "layout").is_dir():
            return
        if update.stale(b):
            if b.id not in self._update_looking:
                self._update_looking.add(b.id)
                sig, bid = self._update_sig, b.id

                def look():
                    try:
                        stamp = update.layout_stamp(b.work)
                        sig.done.emit(bid, (stamp, update.preview(b)) if stamp[0] else None)
                    except Exception:  # noqa: BLE001 - no offer for a book that cannot be looked through
                        sig.done.emit(bid, None)
                threading.Thread(target=look, daemon=True, name="daflingo-update-look").start()
            return
        o = update.offer(b)
        if not o:
            return
        self._update_offer = (b.id, o["digest"])
        n = o["pages"]
        self.update_lbl.setText(f"This book was read by an older version. {n} page{'' if n == 1 else 's'} can be "
                                "updated without reading again.")
        self.update_row.show()

    def _update_checked(self, book_id: str, got):
        self._update_looking.discard(book_id)
        try:
            b = self.lib.get(book_id)
        except (KeyError, OSError):
            return
        if got is None or self.thread is not None:
            return                      # looked at again when the book is next shown
        update.note_check(b, got[1], got[0])
        cur = self.book()
        if cur is not None and cur.id == book_id and not update.stale(b):
            self.show_update(b)

    def update_decline(self):
        b, o = self.book(), self._update_offer
        if b and o and o[0] == b.id:
            update.decline(b, o[1])
            self.say("Left as it is. “Update this book…” in the Book menu does it later.")
        self.update_row.hide()

    def update_book(self, ask=None):
        """Book > Update this book: what would change is shown first, then
        the person says Update or Not now. ask(rep) -> bool stands in for
        the question (tests)."""
        b = self.book()
        if not b or self.thread is not None:
            return

        def after(rep):
            self.say("✓ " + "\n".join(rep["lines"]))
            self.show_book()
            if rep["flagged"]:
                self.offer_retranslate(b, rep["flagged"], title="Update this book",
                                       why="{has} words that changed after {it} {was} translated")

        def show(rep):
            if not rep["needed"]:
                update.note_check(b, rep)
                self.say("✓ This book is up to date.")
                self.show_book()
                return
            if (ask or self.update_ask)(rep):
                self.start("Update this book", update.apply, b, then=after)
            else:
                update.decline(b, rep["digest"])
                self.show_book()
        self.start("Look at what an update would change", update.preview, b, then=show)

    def update_ask(self, rep: dict) -> bool:
        box = QMessageBox(QMessageBox.Question, "Update this book",
                          rep["lines"][0], parent=self)
        box.setInformativeText("\n".join("• " + ln for ln in rep["lines"][1:])
                               + "\n\nA small copy of the book is kept first (Book > Show automatic copies).")
        yes = box.addButton("Update", QMessageBox.YesRole)
        box.addButton("Not now", QMessageBox.NoRole)
        box.exec()
        return box.clickedButton() is yes

    # --- page pictures found again -------------------------------------------------
    def find_pictures(self, folder: str | None = None):
        from .. import pictures
        b = self.book()
        if not b:
            return
        if not pictures.missing(b):
            self.say("Every page of this book has its picture.")
            return
        if folder is None:
            near = b.info.get("photos_folder") or ""          # beside the backup it came from
            folder = QFileDialog.getExistingDirectory(self, "The folder with the book's photos",
                                                      near if near and Path(near).is_dir() else "")
        if not folder:
            return

        def after(r):
            if r:
                self.say(pictures.said(r))
            self.show_book()
        self.start("Find the page pictures", pictures.find_in_folder, b, Path(folder), then=after,
                   progress="Finding pictures")

    # --- readers' record ----------------------------------------------------------
    def open_readers(self):
        b = self.book()
        if not b:
            return
        dlg = ReadersDialog(b, self)
        dlg.exec()
        done, wrong = getattr(dlg, "checked", (0, 0))
        split = getattr(dlg, "split_back", 0)
        if done:
            self.say(f"Checked {done} settled: {done - wrong - split} right"
                     + (f", {wrong} corrected (those pages will be translated again)" if wrong else "")
                     + (f", {split} joined line{'' if split == 1 else 's'} split back into {'its' if split == 1 else 'their'}"
                        " boxes" if split else "") + ".")
            self.show_rescan(b)
        elif getattr(dlg, "brought", None):
            self.show_rescan(b)
        return dlg

    # --- word list ----------------------------------------------------------------
    def open_word_list(self):
        from .. import jobs
        b = self.book()
        if not b:
            return
        translated = b.status()["translated"] > 0
        look = []
        if translated:
            offers = {terms._norm(c["source"]): c for c in terms.suggestions(b)}
            look = [offers.get(terms._norm(c["source"]), c) for c in terms.conflicts(b)]
        was = {terms._norm(t["source"]): t for t in terms.list_terms(b)}
        dlg = WordListDialog(b.title, terms.list_with_usage(b) if translated else terms.list_terms(b),
                             jobs.is_hebrew_letters(b), self, look=look,
                             paragraphs=lambda rows: terms.paragraphs(b, rows),
                             open_page=lambda page, word, parent: self.open_learn(find=word, page=page, parent=parent))
        if dlg.exec() != QDialog.Accepted:
            return None
        rows = dlg.rows()
        # a wording changed in a book with translated pages: put in place of the old one where it stands
        places, again, changed = 0, [], 0
        for r in rows if translated else []:
            old = was.get(terms._norm(r["source"]))
            new = " ".join(r["target"].split())
            if old and new and new != " ".join(str(old.get("target", "")).split()):
                res = terms.change_term(b, r["source"], new, r["note"])
                changed += 1
                places += res["replaced"]["places"]
                again += [x for x in res["to_translate_again"] if x not in again]
        n = terms.save_terms(b, rows)
        n["changed"] += changed
        what = [f"{v} {k}" for k, v in n.items() if v]
        self.say("Word list saved: " + (", ".join(what) if what else "no changes")
                 + (f". The new wording was put in {places} place{'' if places == 1 else 's'}." if places else
                    ". Pages already translated stay as they are." if what and translated and not changed else "."))
        if again:
            self.offer_retranslate(b, again)
        return n

    def offer_retranslate(self, b, paragraphs: list[dict], title: str = "Word list",
                          why: str = "still {has} the old wording, written another way"):
        """Paragraphs that have a changed word and still not its new wording
        (or, after a book update, whose own words changed): translate only
        those again, when the person says so."""
        k, pages = len(paragraphs), len({x["page"] for x in paragraphs})
        why = why.format(has="has" if k == 1 else "have", it="it" if k == 1 else "they",
                         was="was" if k == 1 else "were")
        name = self.translator(b)
        if name in ("mcp", "manual"):
            self.say(f"{k} paragraph{'' if k == 1 else 's'} {why}; see “Paragraphs to look at”.")
            return False
        box = QMessageBox(QMessageBox.Question, title,
                          f"{k} paragraph{'' if k == 1 else 's'} on {pages} page{'' if pages == 1 else 's'} "
                          f"{why}. Translate only "
                          f"{'that paragraph' if k == 1 else 'those paragraphs'} again? About {pages} "
                          f"request{'' if pages == 1 else 's'}; the rest of each page is kept.", parent=self)
        yes = box.addButton(f"Translate {k} again", QMessageBox.YesRole)
        box.addButton("Not now", QMessageBox.NoRole)
        box.exec()
        if box.clickedButton() is not yes:
            return False
        try:
            kw = self.st.provider_kwargs(name)
        except Exception as e:  # noqa: BLE001 - no key set for this translator
            QMessageBox.warning(self, "Translate", str(e))
            return False

        def after(res):
            self.say(f"✓ {len(res['asked'])} paragraph{'' if len(res['asked']) == 1 else 's'} translated again.")
        self.start("Translate changed words again", terms.retranslate, b, None, paragraphs, name,
                   then=after, progress="Translating", **kw)
        return True
