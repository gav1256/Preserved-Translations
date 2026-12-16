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
    """A question on the running heads with one tick per way of reading
    (a "form"), each shown cut from a page: a head that stands in pieces
    or cut short on some pages (heads.find_whole), boxes that read two
    heads as one (heads.find_double), boxes of one sign among the heads
    (heads.find_signs: SIGN_PICS places of each are shown). self.answer:
    (ids of the forms to mend, ids of the forms to leave) or None."""

    def __init__(self, book, whole: dict, parent=None):
        super().__init__(parent)
        from .. import heads
        self.answer: tuple[list[str], list[str]] | None = None
        self.whole = whole
        kind = self.kind = whole.get("kind", "whole")
        pp = f"{whole['pages']} page{'' if whole['pages'] == 1 else 's'}"
        self.setWindowTitle({"signs": "Boxes of one sign among the running heads",
                             "double": "Two running heads in one box"}.get(kind, "Running head in pieces"))
        self.resize(860, 560)
        v = QVBoxLayout(self)
        if kind == "signs":
            text = (f"On {pp} a box among the running heads reads one sign or letter. Most are an ornament, a rule "
                    "or a speck that was read as print; they would be drawn and translated like a head. Each sign "
                    "is shown below, boxed on its pages. Leave the tick where nothing of the text is printed in the "
                    "box (the boxes are dropped, on pages read later too); take it off where it is a letter or "
                    "number that belongs to the page.")
        elif kind == "double":
            text = (f"On {pp} two running heads that stand side by side were read as one box. Each such box is "
                    "shown below. Leave the tick where the box holds two heads (it is split in two, each head "
                    "in its own box); take it off where it is one head.")
        else:
            hows = {f["how"] for f in whole["forms"]}
            ways = [w for h, w in (("split", "in pieces (two boxes side by side)"), ("part", "only in part"),
                                   ("sign", "as one sign in a box as wide as the head")) if h in hows]
            text = (f"On most pages the head reads <b>{whole['head']}</b>. On {pp} it was read "
                    + (", ".join(ways[:-1]) + " or " + ways[-1] if len(ways) > 1 else ways[0] if ways else "in pieces")
                    + ". Each way it was read is shown below, boxed on a page. Leave the tick where the whole head is "
                    "printed; take it off where something else stands.")
        intro = QLabel(text)
        intro.setTextFormat(Qt.RichText)
        intro.setWordWrap(True)
        v.addWidget(intro)
        inner = QWidget()
        g = QGridLayout(inner)
        self.ticks: dict[str, QCheckBox] = {}
        self.pictures = 0
        for r, f in enumerate(whole["forms"]):
            n = len(f["places"])
            what = {"split": "in pieces", "part": "a part",
                    "sign": "one sign" if kind == "signs" else "read as one sign"}.get(f["how"], f["how"])
            count = f"{n} {'place' if kind == 'signs' else 'page'}{'' if n == 1 else 's'}"
            # two heads: the count first, so that the line of Hebrew after it keeps its order
            tick = QCheckBox(f"{f['read']}\n{count}: {' + '.join(f.get('heads') or [])}" if kind == "double" else
                             f"{f['read']}\n{what}, {count}")
            tick.setChecked(True)
            tick.toggled.connect(self._count)
            self.ticks[f["id"]] = tick
            g.addWidget(tick, r, 0)
            pic = QLabel()
            pm = None
            if r < GROUP_SHOWN and kind == "signs":      # a sign is judged by its places: show a few side by side
                from PIL import Image
                cuts = [x for x in (heads.place_picture(book, pl, 6.0, least=24) for pl in f["places"][:GROUP_SHOWN])
                        if x is not None][:heads.SIGN_PICS]
                if cuts:
                    h = max(c.height for c in cuts)
                    cuts = [c.resize((max(1, c.width * h // c.height), h)) for c in cuts]
                    strip = Image.new("RGB", (sum(c.width for c in cuts) + 8 * (len(cuts) - 1), h), "white")
                    x = 0
                    for c in cuts:
                        strip.paste(c, (x, 0))
                        x += c.width + 8
                    pm = pixmap(strip, 560, 44)
            elif r < GROUP_SHOWN:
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
        if self.kind == "signs":
            self.b_yes.setText(f"Drop the {pages} ticked boxes" if pages != 1 else "Drop the ticked box")
        elif self.kind == "double":
            self.b_yes.setText(f"Split the {pages} ticked boxes in two" if pages != 1 else "Split the ticked box in two")
        else:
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


class DroppedHeadsDialog(QDialog):
    """The boxes dropped from the running heads (heads.dropped_boxes: boxes
    of one sign), each with a tick and cut from its page, to bring back
    (heads.bring_back). Nothing is ticked at first. self.picked: the "n" of
    the ticked boxes once "Bring back" is pressed."""

    def __init__(self, book, boxes: list[dict], parent=None):
        super().__init__(parent)
        from .. import heads
        self.picked: list[int] = []
        self.setWindowTitle("Boxes dropped from the running heads")
        self.resize(760, 560)
        v = QVBoxLayout(self)
        intro = QLabel(f"These {len(boxes)} boxes of one sign were dropped from the running heads by your answer. "
                       "Each is shown boxed on its page. Tick one that holds a letter, number or sign that "
                       "belongs to the page: it is put back as it was read, and is not dropped again.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        # a sign as such: not dropped on the pages read later, whichever of its boxes come back here
        self.never: list[str] = []
        self.sign_ticks: dict[str, QCheckBox] = {}
        counts: dict[str, int] = {}
        for e in boxes:
            counts[e["sign"]] = counts.get(e["sign"], 0) + 1
        v.addWidget(QLabel("Never drop this sign on the pages read later:"))
        srow = QGridLayout()
        per_row = 8
        for k, (sign, n) in enumerate(sorted(counts.items(), key=lambda kv: -kv[1])):
            t = QCheckBox(f"“{sign}”\u200e ({n})")
            t.setToolTip("Boxes of this sign stay in the running heads of the pages read from now on. "
                         "The boxes dropped already stay dropped unless you tick them below.")
            t.toggled.connect(self._count)
            self.sign_ticks[sign] = t
            srow.addWidget(t, k // per_row, k % per_row)
        srow.setColumnStretch(per_row, 1)
        v.addLayout(srow)
        inner = QWidget()
        g = QGridLayout(inner)
        self.ticks: dict[int, QCheckBox] = {}
        self.pictures = 0
        pics = {}
        for e in boxes:                  # the boxes whose page picture is at hand first: those can be judged
            if len(pics) < 4 * GROUP_SHOWN:
                pics[e["n"]] = pixmap(heads.place_picture(book, [e["key"], [e["id"]], e["bbox"]], 6.0, least=24),
                                      560, 44)
        boxes = sorted(boxes, key=lambda e: pics.get(e["n"]) is None)
        for r, e in enumerate(boxes):
            tick = QCheckBox(f"“{e['text']}”\u200e\n{e['key']}")
            tick.toggled.connect(self._count)
            self.ticks[e["n"]] = tick
            g.addWidget(tick, r, 0)
            pic = QLabel()
            pm = pics.get(e["n"])
            if pm is not None:
                pic.setPixmap(pm)
                self.pictures += 1
            else:
                pic.setText("(no picture of this page at hand)")
            g.addWidget(pic, r, 1)
        g.setRowStretch(len(boxes), 1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(inner)
        v.addWidget(area, 1)
        row = QHBoxLayout()
        b_all = QPushButton("Tick all")
        b_all.setAutoDefault(False)
        b_all.clicked.connect(lambda: [t.setChecked(True) for t in self.ticks.values()])
        self.b_back = QPushButton()
        self.b_back.setAutoDefault(False)
        self.b_back.clicked.connect(self.back)
        b_close = QPushButton("Close")
        b_close.setAutoDefault(False)
        b_close.clicked.connect(self.reject)
        row.addWidget(b_all)
        row.addStretch(1)
        row.addWidget(self.b_back)
        row.addWidget(b_close)
        v.addLayout(row)
        self._count()

    def _count(self, *_):
        n = sum(t.isChecked() for t in self.ticks.values())
        k = sum(t.isChecked() for t in getattr(self, "sign_ticks", {}).values())
        self.b_back.setText(("Bring back the ticked box" if n == 1 else f"Bring back the {n} ticked boxes") if n or not k
                            else "Never drop the ticked sign" + ("s" if k > 1 else ""))
        self.b_back.setEnabled(bool(n or k))

    def back(self):
        self.picked = [i for i, t in self.ticks.items() if t.isChecked()]
        self.never = [s for s, t in self.sign_ticks.items() if t.isChecked()]
        if self.picked or self.never:
            self.accept()
