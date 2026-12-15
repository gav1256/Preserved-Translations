"""Questions asked once for many places: a running head read two ways
(heads.py), and an unclear word OCR read the same in several places
(jobs.word_rows). Each shows the print cut from the pages, so the person
answers from what they see."""
from __future__ import annotations

import io

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

GROUP_SHOWN = 30      # places of one word shown at a time (the rest come with the next look)


def pixmap(im, width: int = 0, least_height: int = 0) -> QPixmap | None:
    """A PIL image as a QPixmap, no wider than WIDTH, small print enlarged to LEAST_HEIGHT."""
    if im is None:
        return None
    buf = io.BytesIO()
    im.save(buf, "PNG")
    pm = QPixmap()
    pm.loadFromData(buf.getvalue())
    if least_height and pm.height() < least_height:
        pm = pm.scaledToHeight(least_height, Qt.SmoothTransformation)
    if width and pm.width() > width:
        pm = pm.scaledToWidth(width, Qt.SmoothTransformation)
    return pm


class HeadTwinDialog(QDialog):
    """A running head the book has in two (or more) readings one letter
    apart: a head of each cut from its page, and one button per reading.
    self.printed: the word chosen, "" for "more than one is printed", None
    when the person closed the window."""

    def __init__(self, book, twin: dict, parent=None):
        super().__init__(parent)
        from .. import heads
        self.printed: str | None = None
        self.setWindowTitle("Running head: which is printed?")
        v = QVBoxLayout(self)
        n = twin["pages"]
        intro = QLabel("The head at the top of the pages was read in " + ("two" if len(twin["words"]) == 2 else
                       str(len(twin["words"]))) + " ways that differ in one letter. Look at the print and say which "
                       f"word stands there. Your answer is put on every page ({sum(n.values())} have one of them).")
        intro.setWordWrap(True)
        v.addWidget(intro)
        grid = QGridLayout()
        self.buttons: dict[str, QPushButton] = {}
        self.pictures = 0
        for r, w in enumerate(twin["words"]):
            lab = QLabel(f"read as <b>{w}</b><br>on {n[w]} page{'' if n[w] == 1 else 's'}")
            lab.setTextFormat(Qt.RichText)
            grid.addWidget(lab, r, 0)
            pic = QLabel()
            pm = pixmap(heads.picture(book, twin, w), 520, 44)
            if pm is not None:
                pic.setPixmap(pm)
                pic.setFrameShape(QFrame.Box)
                self.pictures += 1
            else:
                pic.setText("(no picture of such a page at hand)")
            grid.addWidget(pic, r, 1)
            b = QPushButton(f"“{w}” is printed")
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, w=w: self.choose(w))
            self.buttons[w] = b
            grid.addWidget(b, r, 2)
        v.addLayout(grid)
        hint = QLabel(f"The Hebrew word list knows “{twin['suggest']}” best; the print decides."
                      if twin.get("suggest") else "")
        hint.setStyleSheet("color: gray")
        v.addWidget(hint)
        row = QHBoxLayout()
        self.b_both = QPushButton("More than one is printed" if len(twin["words"]) > 2 else "Both are printed")
        self.b_both.setToolTip("These are different heads of the book. Nothing is changed, and this is not asked again.")
        self.b_both.setAutoDefault(False)
        self.b_both.clicked.connect(lambda: self.choose(""))
        b_later = QPushButton("Not now")
        b_later.setAutoDefault(False)
        b_later.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(self.b_both)
        row.addWidget(b_later)
        v.addLayout(row)

    def choose(self, word: str):
        self.printed = word
        self.accept()


class WordGroupDialog(QDialog):
    """The places of one unclear word, each cut from its page with the
    word boxed and a tick: one answer for the ticked places.
    self.answer: (text, how, [entries]) or None."""

    def __init__(self, book, row: dict, parent=None, suggestion: str = ""):
        super().__init__(parent)
        from .. import jobs
        self.answer: tuple[str, str, list[dict]] | None = None
        group = row["group"]
        self.shown = group[:GROUP_SHOWN]
        ocr = row.get("core") or row.get("ocr", "")
        self.ocr = ocr
        self.setWindowTitle("Unclear word in several places")
        self.resize(820, 560)
        v = QVBoxLayout(self)
        offer = row.get("core_offer") or row.get("offer") or ""
        intro = QLabel(f"OCR read <b>{ocr}</b> in {len(group)} places"
                       + (f"; this book writes <b>{offer}</b>" if offer else "") + ". The word is boxed in each. "
                       "Untick a place where something else is printed, then give one answer for the ticked ones."
                       + (f" The first {len(self.shown)} are shown; the rest come next." if len(group) > len(self.shown)
                          else ""))
        intro.setTextFormat(Qt.RichText)
        intro.setWordWrap(True)
        v.addWidget(intro)
        inner = QWidget()
        iv = QVBoxLayout(inner)
        self.ticks: list[QCheckBox] = []
        for e in self.shown:
            line = QHBoxLayout()
            w = e.get("where") or {}
            tick = QCheckBox(f"image {w.get('image', '')}" + (f", {w['printed']}" if w.get("printed") else ""))
            tick.setChecked(True)
            tick.setMinimumWidth(150)
            tick.toggled.connect(self._count)
            self.ticks.append(tick)
            line.addWidget(tick)
            pic = QLabel()
            pm = pixmap(jobs.word_picture(book, e), 600, 44)
            if pm is not None:
                pic.setPixmap(pm)
            else:
                pic.setText(jobs.word_context(book, e) or "(no picture)")
            line.addWidget(pic, 1)
            iv.addLayout(line)
        iv.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(inner)
        v.addWidget(area, 1)
        row_l = QHBoxLayout()
        row_l.addWidget(QLabel("Printed word:"))
        self.text = QLineEdit(offer or jobs.word_edges(suggestion)[1] or ocr)
        self.text.setLayoutDirection(Qt.RightToLeft if any("֐" <= c <= "׿" for c in ocr) else Qt.LeftToRight)
        self.text.textChanged.connect(self._count)
        row_l.addWidget(self.text, 1)
        self.b_fix = QPushButton()
        self.b_fix.clicked.connect(self.fix)
        self.b_right = QPushButton()
        self.b_right.setToolTip("The word is printed as OCR read it in the ticked places. They are taken off the list.")
        self.b_right.setAutoDefault(False)
        self.b_right.clicked.connect(self.right)
        b_cancel = QPushButton("Not now")
        b_cancel.setAutoDefault(False)
        b_cancel.clicked.connect(self.reject)
        for b in (self.b_fix, self.b_right, b_cancel):
            row_l.addWidget(b)
        v.addLayout(row_l)
        self._count()

    def chosen(self) -> list[dict]:
        return [e for e, t in zip(self.shown, self.ticks) if t.isChecked()]

    def _count(self, *_):
        n = len(self.chosen())
        text = " ".join(self.text.text().split())
        self.b_fix.setText(f"Put “{text}” in the {n} ticked" if n != 1 else f"Put “{text}” in the ticked one")
        self.b_fix.setEnabled(bool(n) and bool(text) and text != self.ocr)
        self.b_right.setText(f"“{self.ocr}” is right in the {n} ticked" if n != 1 else f"“{self.ocr}” is right there")
        self.b_right.setEnabled(bool(n))

    def fix(self):
        text = " ".join(self.text.text().split())
        if text and text != self.ocr and self.chosen():
            self.answer = (text, "typed", self.chosen())
            self.accept()

    def right(self):
        if self.chosen():
            self.answer = (self.ocr, "right as read", self.chosen())
            self.accept()
