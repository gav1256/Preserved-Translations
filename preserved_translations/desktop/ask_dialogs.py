"""Questions asked once for many places: a running head read two ways
or standing in pieces (heads.py), and an unclear word OCR read the same in several places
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
    Below them the readings like the head word (twin["like"]), each with a
    tick: the ticked ones are mended by the same answer. A head word with
    such readings and no twin has one button ("is printed in the ticked").
    self.printed: the word chosen, "" for "more than one is printed" (or
    "they are other heads"), None when the person closed the window;
    self.like: the readings ticked; self.apart: those the person unticked
    (heads of their own, not offered again)."""

    def __init__(self, book, twin: dict, parent=None):
        super().__init__(parent)
        from .. import heads
        self.printed: str | None = None
        self.like: list[str] = []
        self.apart: list[str] = []
        self.twin = twin
        words, like = twin["words"], twin.get("like") or []
        one = len(words) == 1
        self.setWindowTitle("Running head: is it the same word?" if one else "Running head: which is printed?")
        v = QVBoxLayout(self)
        n = twin["pages"]
        if one:
            text = (f"The head at the top of the pages reads “{words[0]}” on {n[words[0]]} pages. On "
                    f"{sum(n[w] for w in like)} more, a word like it stands in its place. Look at the print: where "
                    f"it is “{words[0]}” misread, leave the tick; where another word is printed, take the tick off.")
        else:
            text = ("The head at the top of the pages was read in " + ("two" if len(words) == 2 else str(len(words)))
                    + " ways that differ in one letter. Look at the print and say which word stands there. Your "
                    f"answer is put on every page ({sum(n[w] for w in words)} have one of them).")
        intro = QLabel(text)
        intro.setWordWrap(True)
        v.addWidget(intro)
        grid = QGridLayout()
        self.buttons: dict[str, QPushButton] = {}
        self.pictures = 0

        def picture(w, width=520):
            pic = QLabel()
            pm = pixmap(heads.picture(book, twin, w), width, 44)
            if pm is not None:
                pic.setPixmap(pm)
                pic.setFrameShape(QFrame.Box)
                self.pictures += 1
            else:
                pic.setText("(no picture of such a page at hand)")
            return pic
        for r, w in enumerate(words):
            lab = QLabel(f"read as <b>{w}</b><br>on {n[w]} page{'' if n[w] == 1 else 's'}")
            lab.setTextFormat(Qt.RichText)
            grid.addWidget(lab, r, 0)
            grid.addWidget(picture(w), r, 1)
            b = QPushButton(f"“{w}” is printed")
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, w=w: self.choose(w))
            self.buttons[w] = b
            grid.addWidget(b, r, 2)
        v.addLayout(grid)
        self.ticks: dict[str, QCheckBox] = {}
        if like:
            if not one:
                more = QLabel(f"{len(like)} more reading{'' if len(like) == 1 else 's'} like them stand in the same "
                              "place. The ticked ones get your answer too; take the tick off where another word is "
                              "printed.")
                more.setWordWrap(True)
                v.addWidget(more)
            inner = QWidget()
            g = QGridLayout(inner)
            for r, w in enumerate(like):
                tick = QCheckBox(f"{w}   ({n[w]} page{'' if n[w] == 1 else 's'})")
                tick.setChecked(True)
                tick.toggled.connect(self._count)
                self.ticks[w] = tick
                g.addWidget(tick, r, 0)
                g.addWidget(picture(w, 440) if r < GROUP_SHOWN else QLabel(""), r, 1)
            g.setRowStretch(len(like), 1)
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setWidget(inner)
            area.setMinimumHeight(min(320, 70 * len(like) + 20))
            v.addWidget(area, 1)
            self.resize(820, min(760, 260 + 70 * len(words) + 70 * len(like)))
        hint = QLabel(f"The Hebrew word list knows “{twin['suggest']}” best; the print decides."
                      if twin.get("suggest") and not one else "")
        hint.setStyleSheet("color: gray")
        v.addWidget(hint)
        row = QHBoxLayout()
        self.b_both = QPushButton("They are other heads" if one else
                                  "More than one is printed" if len(words) > 2 else "Both are printed")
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
        self._count()

    def _count(self, *_):
        if len(self.twin["words"]) == 1 and self.ticks:
            w = self.twin["words"][0]
            n = sum(t.isChecked() for t in self.ticks.values())
            self.buttons[w].setText(f"“{w}” is printed in the {n} ticked" if n != 1 else f"“{w}” is printed in the ticked one")
            self.buttons[w].setEnabled(bool(n))

    def choose(self, word: str):
        one = len(self.twin["words"]) == 1
        self.printed = word
        ticked = [w for w, t in self.ticks.items() if t.isChecked()]
        # no word chosen: a head word alone has only its readings to say "other heads" of; twins leave theirs for later
        self.like = ticked if word else []
        self.apart = [w for w in self.ticks if w not in ticked] if word else (list(self.ticks) if one else [])
        self.accept()


class HeadWholeDialog(QDialog):
    """A running head that stands in pieces or cut short on some pages
    (heads.find_whole): each way it was read is shown cut from a page,
    with a tick. self.answer: (ids of the forms where the head is printed
    whole, ids of the forms to leave) or None."""

    def __init__(self, book, whole: dict, parent=None):
        super().__init__(parent)
        from .. import heads
        self.answer: tuple[list[str], list[str]] | None = None
        self.whole = whole
        self.setWindowTitle("Running head in pieces")
        self.resize(860, 560)
        v = QVBoxLayout(self)
        intro = QLabel(f"On most pages the head reads <b>{whole['head']}</b>. On {whole['pages']} "
                       f"page{'' if whole['pages'] == 1 else 's'} it was read in pieces (two boxes side by side) or only "
                       "a part of it was read. Each way it was read is shown below, boxed on a page. Leave the tick "
                       "where the whole head is printed; take it off where something else stands.")
        intro.setTextFormat(Qt.RichText)
        intro.setWordWrap(True)
        v.addWidget(intro)
        inner = QWidget()
        g = QGridLayout(inner)
        self.ticks: dict[str, QCheckBox] = {}
        self.pictures = 0
        for r, f in enumerate(whole["forms"]):
            n = len(f["places"])
            what = "in pieces" if f["how"] == "split" else "a part"
            tick = QCheckBox(f"{f['read']}\n{what}, {n} page{'' if n == 1 else 's'}")
            tick.setChecked(True)
            tick.toggled.connect(self._count)
            self.ticks[f["id"]] = tick
            g.addWidget(tick, r, 0)
            pic = QLabel()
            pm = None
            if r < GROUP_SHOWN:
                pm = next((x for x in (pixmap(heads.place_picture(book, pl), 520, 44) for pl in f["places"][:GROUP_SHOWN])
                           if x is not None), None)
            if pm is not None:
                pic.setPixmap(pm)
                self.pictures += 1
            else:
                pic.setText("(no picture of such a page at hand)" if r < GROUP_SHOWN else "")
            g.addWidget(pic, r, 1)
        g.setRowStretch(len(whole["forms"]), 1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(inner)
        v.addWidget(area, 1)
        row = QHBoxLayout()
        self.b_yes = QPushButton()
        self.b_yes.setAutoDefault(False)
        self.b_yes.clicked.connect(self.yes)
        self.b_no = QPushButton("Leave them all")
        self.b_no.setToolTip("Nothing is changed, and these are not asked about again.")
        self.b_no.setAutoDefault(False)
        self.b_no.clicked.connect(lambda: self.done_with([]))
        b_later = QPushButton("Not now")
        b_later.setAutoDefault(False)
        b_later.clicked.connect(self.reject)
        row.addStretch(1)
        for b in (self.b_yes, self.b_no, b_later):
            row.addWidget(b)
        v.addLayout(row)
        self._count()

    def _ticked(self) -> list[str]:
        return [i for i, t in self.ticks.items() if t.isChecked()]

    def _count(self, *_):
        pages = sum(len(f["places"]) for f in self.whole["forms"] if f["id"] in self._ticked())
        self.b_yes.setText(f"Put “{self.whole['head']}” on the {pages} ticked pages" if pages != 1 else
                           f"Put “{self.whole['head']}” on the ticked page")
        self.b_yes.setEnabled(bool(pages))

    def done_with(self, yes: list[str]):
        self.answer = (yes, [i for i in self.ticks if i not in yes])
        self.accept()

    def yes(self):
        if self._ticked():
            self.done_with(self._ticked())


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
