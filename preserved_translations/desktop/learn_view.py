"""Learning mode window: the book in its own language, with the translation
of the tapped word or selected phrase in a side panel (see ..learn)."""
from __future__ import annotations

import html
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontDatabase, QPen, QPixmap, QTextCursor,
                           QTextDocument)
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGraphicsPixmapItem, QGraphicsRectItem,
                               QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QPushButton, QSplitter, QStackedWidget,
                               QTextBrowser, QVBoxLayout, QWidget)

from ..learn import LearnBook, Word, highlight, is_rtl, markup_html, phrase

SEL = QColor(255, 200, 0, 90)
UNCLEAR = QColor(200, 30, 30)
HOVER = QColor(80, 140, 255, 45)
_fonts_loaded = False


def book_font(rtl: bool, size: int = 20) -> QFont:
    """A book face for the text view: Frank Ruehl or Noto Serif Hebrew for
    Hebrew (the app ships Noto), a serif for Latin script."""
    global _fonts_loaded
    if not _fonts_loaded:
        from ..render import FONT_DIRS
        for d in FONT_DIRS:
            if d.is_dir():
                for f in list(d.glob("*Hebrew*.ttf")) + list(d.glob("FrankRuehl*.ttf")):
                    QFontDatabase.addApplicationFont(str(f))
        _fonts_loaded = True
    fams = set(QFontDatabase.families())
    want = ["Frank Ruehl CLM", "Noto Serif Hebrew", "David", "Times New Roman"] if rtl else \
        ["Georgia", "Times New Roman", "Liberation Serif", "Noto Serif", "DejaVu Serif"]
    f = QFont(next((w for w in want if w in fams), "serif"), size)
    f.setStyleHint(QFont.Serif)
    return f


class _Signals(QObject):
    gloss = Signal(str, object, str)  # request key, gloss, error


class PageView(QGraphicsView):
    """The page image with a box over every word. Tap = word, drag = phrase."""
    picked = Signal(int, int)  # first and last word index (reading order)
    mark_clicked = Signal(int)  # an unclear word's box was clicked: its place in the marks

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setDragMode(QGraphicsView.NoDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setMouseTracking(True)
        self.words: list[Word] = []
        self.boxes: list[QGraphicsRectItem] = []
        self.sel: tuple[int, int] | None = None
        self._anchor: int | None = None
        self._hover: int | None = None
        self._fit = True
        self.marks: list[QGraphicsRectItem] = []

    def set_marks(self, boxes: list[list[int]]):
        """Box these places of the page in red (the page's unclear words)."""
        for r in self.marks:
            self.scene().removeItem(r)
        self.marks = []
        for x0, y0, x1, y1 in boxes:
            m = max(2, (y1 - y0) // 10)
            r = QGraphicsRectItem(x0 - m, y0 - m, x1 - x0 + 2 * m, y1 - y0 + 2 * m)
            r.setPen(QPen(UNCLEAR, max(2, (y1 - y0) // 14)))
            r.setBrush(QBrush(QColor(200, 30, 30, 28)))
            r.setToolTip("Unclear word: click to say what is printed")
            r.setZValue(2)
            self.scene().addItem(r)
            self.marks.append(r)

    def _mark_at(self, pos) -> int | None:
        p = self.mapToScene(pos)
        return next((k for k, r in enumerate(self.marks) if r.rect().contains(p)), None)

    def set_page(self, image: Path | None, words: list[Word]):
        sc = self.scene()
        sc.clear()
        self.marks = []
        self.words, self.boxes, self.sel, self._anchor, self._hover = words, [], None, None, None
        pm = QPixmap(str(image)) if image and image.exists() else QPixmap()
        if pm.isNull():
            sc.addText("The page image is missing from the book's work folder.")
        else:
            sc.addItem(QGraphicsPixmapItem(pm))
            sc.setSceneRect(QRectF(pm.rect()))
        for w in words:
            x0, y0, x1, y1 = w.box
            r = QGraphicsRectItem(x0, y0 - 2, x1 - x0, y1 - y0 + 4)
            r.setPen(QPen(Qt.NoPen))
            r.setBrush(QBrush(Qt.transparent))
            r.setData(0, w.i)
            sc.addItem(r)
            self.boxes.append(r)
        self._fit = True
        self.fit()

    def fit(self):
        if self.scene().sceneRect().width() > 0:
            self.fitInView(self.scene().sceneRect(), Qt.KeepAspectRatio)

    def zoom(self, f: float):
        self._fit = False
        self.scale(f, f)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._fit:
            self.fit()

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.zoom(1.15 if e.angleDelta().y() > 0 else 1 / 1.15)
        else:
            super().wheelEvent(e)

    def _word_at(self, pos) -> int | None:
        from ..learn import word_at
        p = self.mapToScene(pos)
        w = word_at(self.words, p.x(), p.y(), slack=max(3, int(4 / max(self.transform().m11(), 0.05))))
        return w.i if w else None

    def _paint(self):
        lo, hi = sorted(self.sel) if self.sel else (-1, -2)
        for k, r in enumerate(self.boxes):
            col = SEL if lo <= k <= hi else (HOVER if k == self._hover else None)
            r.setBrush(QBrush(col) if col else QBrush(Qt.transparent))

    def select(self, a: int, b: int, emit: bool = True):
        self.sel = (a, b)
        self._paint()
        if emit:
            self.picked.emit(*sorted((a, b)))

    def show_words(self, a: int, b: int):
        """Mark words a..b (a search hit) and bring them into view."""
        if not (0 <= a < len(self.boxes)):
            return
        b = min(b, len(self.boxes) - 1)
        self.select(a, b, emit=False)
        r = self.boxes[a].sceneBoundingRect().united(self.boxes[b].sceneBoundingRect())
        self.centerOn(r.center())

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            k = self._mark_at(e.position().toPoint())
            if k is not None:
                self.mark_clicked.emit(k)
                return
            i = self._word_at(e.position().toPoint())
            self._anchor = i
            if i is not None:
                self.sel = (i, i)
                self._paint()
                return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        i = self._word_at(e.position().toPoint())
        if self._anchor is not None and e.buttons() & Qt.LeftButton:
            if i is not None:
                self.sel = (self._anchor, i)
        elif i != self._hover:
            self._hover = i
            self.viewport().setCursor(Qt.PointingHandCursor if i is not None else Qt.ArrowCursor)
        self._paint()
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._anchor is not None and self.sel:
            self._anchor = None
            self.picked.emit(*sorted(self.sel))
            return
        self._anchor = None
        super().mouseReleaseEvent(e)


class TextView(QTextBrowser):
    """The page's text, paragraph by paragraph, in a book face. Click a word
    or select a phrase."""
    picked = Signal(str, str)  # text, paragraph id

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setOpenLinks(False)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.pids: list[str] = []

    def set_paragraphs(self, paras: list[dict], rtl: bool):
        doc = QTextDocument(self)
        doc.setDefaultFont(book_font(rtl, 18))
        opt = doc.defaultTextOption()
        opt.setTextDirection(Qt.RightToLeft if rtl else Qt.LeftToRight)
        opt.setAlignment(Qt.AlignRight if rtl else Qt.AlignLeft)
        doc.setDefaultTextOption(opt)
        cur = QTextCursor(doc)
        self.pids = []
        for k, p in enumerate(paras):
            if k:
                cur.insertBlock()
            fmt = cur.blockFormat()
            fmt.setBottomMargin(12)
            prtl = is_rtl(p["source"])
            fmt.setLayoutDirection(Qt.RightToLeft if prtl else Qt.LeftToRight)
            fmt.setAlignment(Qt.AlignRight if prtl else Qt.AlignLeft)
            cur.setBlockFormat(fmt)
            cf = cur.charFormat()
            cf.setFontWeight(QFont.Bold if p.get("heading") else QFont.Normal)
            cur.setCharFormat(cf)
            cur.insertText(p["source"])
            self.pids.append(p["id"])
        self.setDocument(doc)

    def show_text(self, text: str, pid: str):
        """Select a search hit, looked for from the start of its paragraph."""
        doc = self.document()
        start = 0
        if pid in self.pids:
            start = doc.findBlockByNumber(self.pids.index(pid)).position()
        cur = doc.find(text, start)
        if cur.isNull():
            cur = doc.find(text, 0)
        if not cur.isNull():
            self.setTextCursor(cur)
            self.ensureCursorVisible()

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if e.button() != Qt.LeftButton:
            return
        cur = self.textCursor()
        if not cur.hasSelection():
            cur = self.cursorForPosition(e.position().toPoint())
            cur.select(QTextCursor.WordUnderCursor)
            self.setTextCursor(cur)
        text = cur.selectedText().replace(" ", " ").strip()
        if text:
            b = self.document().findBlock(cur.selectionStart()).blockNumber()
            self.picked.emit(text, self.pids[b] if 0 <= b < len(self.pids) else "")


class LearnWindow(QMainWindow):
    """Read the original; the side panel translates what you pick."""

    def __init__(self, work: Path, title: str, src: str, tgt: str, provider_factory=None,
                 provider_name: str = "", parent=None, find: str = "", library_book=None):
        super().__init__(parent)
        self.setWindowTitle(f"Learn: {title}")
        self.resize(1300, 860)
        self.book = LearnBook(work, src, tgt)
        self.library_book = library_book   # given: the page's unclear words are boxed and can be settled here
        self.unclear: list[dict] = []
        self.make_provider = provider_factory
        self.provider_name = provider_name
        self.sig = _Signals()
        self.sig.gloss.connect(self._got_gloss)
        self.cur: dict | None = None  # what the panel shows: text, stem, pid
        self._pending: set[str] = set()

        bar = QHBoxLayout()
        self.prev = QPushButton("◀")
        self.next = QPushButton("▶")
        self.pages = QComboBox()
        for s in self.book.stems:
            self.pages.addItem(s + ("" if self.book.translated(s) else "  (not translated)"), s)
        self.mode = QComboBox()
        self.mode.addItems(["Page (as printed)", "Text"])
        zin, zout, zfit = QPushButton("+"), QPushButton("−"), QPushButton("Fit")
        self.prev.clicked.connect(lambda: self.pages.setCurrentIndex(max(0, self.pages.currentIndex() - 1)))
        self.next.clicked.connect(lambda: self.pages.setCurrentIndex(
            min(self.pages.count() - 1, self.pages.currentIndex() + 1)))
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find a word or phrase in the book…")
        self.find.setClearButtonEnabled(True)
        self.find.setMinimumWidth(260)
        self.find.returnPressed.connect(self.do_find)
        for w in (self.prev, self.pages, self.next, QLabel("  View"), self.mode, zout, zin, zfit):
            bar.addWidget(w)
        bar.addStretch(1)
        bar.addWidget(self.find)

        self.page_view = PageView()
        self.text_view = TextView()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.page_view)
        self.stack.addWidget(self.text_view)
        zin.clicked.connect(lambda: self.page_view.zoom(1.25))
        zout.clicked.connect(lambda: self.page_view.zoom(0.8))
        zfit.clicked.connect(lambda: (setattr(self.page_view, "_fit", True), self.page_view.fit()))
        self.mode.currentIndexChanged.connect(self.stack.setCurrentIndex)

        side = QWidget()
        sv = QVBoxLayout(side)
        self.panel = QTextBrowser()
        self.panel.setOpenLinks(False)
        self.ask_btn = QPushButton("Explain with the translator")
        self.ask_btn.clicked.connect(lambda: self.ask(force=True))
        self.auto = QCheckBox("Look up words automatically")
        self.auto.setChecked(self.can_ask())
        self.auto.setEnabled(self.can_ask())
        self.found_lbl = QLabel()
        self.found = QListWidget()
        self.found.setWordWrap(True)
        self.found.currentItemChanged.connect(self.go_to_hit)
        self.found_box = QWidget()
        fv = QVBoxLayout(self.found_box)
        fv.setContentsMargins(0, 0, 0, 0)
        fv.addWidget(self.found_lbl)
        fv.addWidget(self.found, 1)
        self.found_box.hide()
        vs = QSplitter(Qt.Vertical)
        vs.addWidget(self.panel)
        vs.addWidget(self.found_box)
        vs.setSizes([500, 300])
        tip = QLabel("Tap a word, or drag across a phrase.")
        tip.setStyleSheet("color: #666")
        sv.addWidget(tip)
        self.unclear_lbl = QLabel()
        self.unclear_lbl.setWordWrap(True)
        self.unclear_lbl.setStyleSheet("color: #b01e1e")
        self.unclear_lbl.hide()
        sv.addWidget(self.unclear_lbl)
        sv.addWidget(vs, 1)
        sv.addWidget(self.ask_btn)
        sv.addWidget(self.auto)

        split = QSplitter()
        split.addWidget(self.stack)
        split.addWidget(side)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setSizes([900, 400])
        central = QWidget()
        cv = QVBoxLayout(central)
        cv.addLayout(bar)
        cv.addWidget(split, 1)
        self.setCentralWidget(central)

        self.page_view.picked.connect(self.picked_words)
        self.page_view.mark_clicked.connect(self.mark_clicked)
        self.text_view.picked.connect(self.picked_text)
        self.pages.currentIndexChanged.connect(self.show_page)
        self._intro()
        if self.book.stems:
            first = next((k for k, s in enumerate(self.book.stems) if self.book.translated(s)), 0)
            self.pages.setCurrentIndex(first)
            self.show_page()
        if find:
            self.find_text(find)

    def find_text(self, q: str):
        """Search the book (also called from the main window)."""
        self.find.setText(q)
        self._last_q = None
        self.do_find()

    # --- pages ----------------------------------------------------------------
    @property
    def stem(self) -> str:
        return self.pages.currentData() or ""

    def show_page(self, *_):
        s = self.stem
        if not s:
            return
        self.page_view.set_page(self.book.image(s), self.book.words(s))
        paras = self.book.paragraphs(s)
        self.text_view.set_paragraphs(paras, is_rtl(" ".join(p["source"] for p in paras)))
        self.prev.setEnabled(self.pages.currentIndex() > 0)
        self.next.setEnabled(self.pages.currentIndex() < self.pages.count() - 1)
        self.cur = None
        self._intro()
        self.show_unclear()

    # --- unclear words, boxed in place ------------------------------------------
    def show_unclear(self):
        """Box the page's unclear words (the ones the main window lists)."""
        from .. import jobs
        b = self.library_book
        self.unclear = []
        if b is not None:
            try:
                self.unclear = [e for e in jobs.unclear_words(b, limit=None)
                                if e["where"]["key"] == self.stem and e.get("bbox")]
            except (OSError, ValueError, KeyError):
                self.unclear = []
        self.page_view.set_marks([e["bbox"] for e in self.unclear])
        n = len(self.unclear)
        self.unclear_lbl.setVisible(bool(n))
        self.unclear_lbl.setText(f"{n} unclear word{'' if n == 1 else 's'} on this page, boxed in red. "
                                 "Click one to say what is printed.")

    def word_choices(self, e: dict) -> list[tuple[str, str]]:
        """(what the menu says, the text) for one unclear word: right as
        read, then what the other readers read."""
        from .. import spots
        out = [(f"It is right: “{e['ocr']}”", e["ocr"])]
        for s in spots.word_suggestions(self.library_book, e):
            out.append((f"Use “{s['text']}” ({s['by']})", s["text"]))
        return out

    def fix_mark(self, e: dict, text: str) -> bool:
        """Settle one boxed word with TEXT (the same as OCR read: right as read)."""
        from .. import jobs
        text = " ".join(text.split())
        if not text:
            return False
        ok = jobs.fix_word(self.library_book, e, text, "right as read" if text == e["ocr"] else "typed")
        if text != e["ocr"]:
            self.show_page()                    # the page's words changed: read them anew
        else:
            self.show_unclear()
        main = self.parent()
        if main is not None and hasattr(main, "show_rescan"):
            main.show_rescan(self.library_book)  # the main window's list follows
        return ok

    def word_group(self, e: dict) -> dict | None:
        """The row of the main window's list that holds this boxed word
        with the other places OCR read it the same way (jobs.word_rows),
        this place first; None for a word read so only here."""
        from .. import jobs
        me = jobs.item_id(e)
        try:
            rows = jobs.word_rows(self.library_book, limit=None)
        except (OSError, ValueError, KeyError):
            return None
        for r in rows:
            g = r.get("group") or []
            mine = next((x for x in g if jobs.item_id(x) == me), None)
            if mine is not None:
                return {**r, **mine, "group": [mine] + [x for x in g if x is not mine], "core": r["core"],
                        "core_offer": r.get("core_offer", "")}
        return None

    def group_ask(self, e: dict, ask=None) -> int:
        """The places of one unclear word together (the window the main
        list opens), from a boxed word on the page: one answer for the
        ticked ones. ask(row) stands in for the window (tests): (text,
        how, entries) or None. Returns how many places took the answer."""
        from .. import jobs, spots
        row, b = self.word_group(e), self.library_book
        if row is None:
            return 0
        from .ask_dialogs import GROUP_SHOWN
        if ask is not None:
            got = ask(row)
        else:
            from .ask_dialogs import WordGroupDialog
            sugg = spots.word_suggestions(b, row)
            dlg = WordGroupDialog(b, row, self, suggestion=sugg[0]["text"] if sugg else "")
            got = dlg.answer if dlg.exec() else None
        if not got:
            return 0
        text, how, entries = got
        plain = spots.plain_words(b)
        n = jobs.fix_group(b, entries, text, how, teach=len(entries) >= min(len(row["group"]), GROUP_SHOWN))
        self.said = ((f"“{row['core']}” is right as read in {n} place{'' if n == 1 else 's'}." if how == "right as read"
                      else f"Saved “{text}” for “{row['core']}” in {n} place{'' if n == 1 else 's'}.")
                     + spots.stopped_text(spots.plain_words(b) - plain))
        self.show_page()                        # words of this page may have changed: read them anew
        main = self.parent()
        if main is not None and hasattr(main, "show_rescan"):
            main.show_rescan(b)
            if hasattr(main, "say"):
                main.say(self.said)
        return n

    def mark_clicked(self, k: int):
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QInputDialog, QMenu
        if not 0 <= k < len(self.unclear):
            return
        e = self.unclear[k]
        menu = QMenu(self)
        acts = {menu.addAction(label): text for label, text in self.word_choices(e)}
        typ = menu.addAction("Type the word…")
        row = self.word_group(e)
        grp = menu.addAction(f"Look at the {len(row['group'])} places of this word…") if row else None
        got = menu.exec(QCursor.pos())
        if grp is not None and got is grp:
            self.group_ask(e)
        elif got is typ:
            text, ok = QInputDialog.getText(self, "Unclear word", "Type the boxed word as printed.", text=e["ocr"])
            if ok and text.strip():
                self.fix_mark(e, text)
        elif got in acts:
            self.fix_mark(e, acts[got])

    def _intro(self):
        self.ask_btn.setEnabled(False)
        msg = ("<p style='color:#555'>Tap a word on the page to see what it means here. Drag across "
               "several words for a phrase. The paragraph's translation is shown under it.</p>")
        if not self.can_ask():
            msg += ("<p style='color:#555'>To have single words and phrases explained, choose an API "
                    "key or a local model under Settings → Translator. With “Claude or ChatGPT app” "
                    "or “By hand”, you see the book's glossary and the paragraph's translation.</p>")
        self.panel.setHtml(msg)

    # --- search ---------------------------------------------------------------
    def do_find(self):
        q = self.find.text().strip()
        if not q:
            self.found_box.hide()
            return
        if q == getattr(self, "_last_q", None) and self.found.count():
            # Enter again: the next match
            self.found.setCurrentRow((self.found.currentRow() + 1) % self.found.count())
            return
        self._last_q = q
        hits = self.book.search(q)
        self.found.blockSignals(True)
        self.found.clear()
        for h in hits:
            rtl = is_rtl(h["text"])
            snip = f"{h['before']} «{h['text']}» {h['after']}".strip()
            it = QListWidgetItem(f"{h['stem']}:  {snip}")
            it.setData(Qt.UserRole, h)
            if rtl:
                it.setTextAlignment(Qt.AlignRight)
            self.found.addItem(it)
        self.found.blockSignals(False)
        n = len(hits)
        self.found_lbl.setText(f"<b>{n}{'+' if n >= 500 else ''} place{'s' if n != 1 else ''}</b> with "
                               f"“{html.escape(q)}”" + ("" if n else ": not in the book's text"))
        self.found_box.show()
        if hits:
            self.found.setCurrentRow(0)

    def go_to_hit(self, item, *_):
        if item is None:
            return
        h = item.data(Qt.UserRole)
        k = self.pages.findData(h["stem"])
        if k >= 0 and k != self.pages.currentIndex():
            self.pages.setCurrentIndex(k)  # loads the page
        self.page_view.show_words(h["first"], h["last"])
        ws = self.page_view.words
        if 0 <= h["first"] < len(ws):
            self.text_view.show_text(h["text"], ws[h["first"]].para)
        self.picked_words(h["first"], h["last"], mark=False)

    # --- picking --------------------------------------------------------------
    def picked_words(self, a: int, b: int, mark: bool = True):
        ws = phrase(self.page_view.words, a, b)
        if not ws:
            return
        if mark and len(ws) < abs(b - a) + 1:
            self.page_view.select(ws[0].i, ws[-1].i, emit=False)
        self.show_selection(" ".join(w.text for w in ws), ws[0].para)

    def picked_text(self, text: str, pid: str):
        words = text.split()
        if len(words) > 40:
            text = " ".join(words[:40])
        self.show_selection(text, pid)

    def show_selection(self, text: str, pid: str):
        text = text.strip(" \t.,;:!?\"'()[]") or text
        self.cur = {"text": text, "stem": self.stem, "pid": pid}
        self.render_panel()
        if self.book.cached_gloss(text, self.stem, pid) is None and self.can_ask() and self.auto.isChecked():
            self.ask()

    # --- panel ----------------------------------------------------------------
    def render_panel(self, error: str = ""):
        c = self.cur
        if not c:
            return
        rtl = is_rtl(c["text"])
        para = self.book.paragraph(c["stem"], c["pid"]) if c["pid"] else None
        gloss = self.book.cached_gloss(c["text"], c["stem"], c["pid"])
        key = LearnBook.gloss_key(c["text"], c["stem"], c["pid"])
        fam = book_font(rtl).family()
        out = [f"<div dir='{'rtl' if rtl else 'ltr'}' style=\"font-family:'{fam}'; font-size:26px\">"
               f"{html.escape(c['text'])}</div>"]
        if gloss:
            out.append(f"<p style='font-size:20px'><b>{markup_html(gloss['translation'])}</b></p>")
            if gloss.get("base_form"):
                out.append(f"<p style='color:#555'>Dictionary form: {html.escape(gloss['base_form'])}</p>")
            if gloss.get("note"):
                out.append(f"<p style='color:#555'>{markup_html(gloss['note'])}</p>")
        elif key in self._pending:
            out.append("<p style='color:#777'>Looking it up…</p>")
        elif error:
            out.append(f"<p style='color:#b00'>Could not look it up: {html.escape(error)}</p>")
        hits = self.book.glossary_hits(c["text"])
        if hits:
            out.append("<p><b>In this book's glossary</b></p><ul>")
            for h in hits:
                note = f" <span style='color:#666'>({html.escape(h['note'])})</span>" if h.get("note") else ""
                out.append(f"<li>{html.escape(h['source'])} → <b>{html.escape(h['target'])}</b>{note}</li>")
            out.append("</ul>")
        if para:
            tr = para["translation"]
            tdir = "rtl" if is_rtl(tr) else "ltr"
            out.append("<hr><p><b>This paragraph</b></p>")
            if para["keep"]:
                out.append("<p style='color:#666'>Printed in the translation's language already.</p>")
            elif tr:
                out.append(f"<div dir='{tdir}' style='font-size:15px'>"
                           f"{highlight(tr, (gloss or {}).get('match', ''))}</div>")
            else:
                out.append("<p style='color:#666'>This paragraph has not been translated yet.</p>")
        self.panel.setHtml("".join(out))
        self.ask_btn.setEnabled(self.can_ask() and key not in self._pending)
        self.ask_btn.setText("Explain again with the translator" if gloss else "Explain with the translator")

    # --- the model (text only) ------------------------------------------------
    def can_ask(self) -> bool:
        return self.make_provider is not None and self.provider_name not in ("", "manual", "mcp")

    def ask(self, force: bool = False):
        c = self.cur
        if not c or not self.can_ask():
            return
        key = LearnBook.gloss_key(c["text"], c["stem"], c["pid"])
        if key in self._pending or (not force and self.book.cached_gloss(c["text"], c["stem"], c["pid"])):
            return
        self._pending.add(key)
        self.render_panel()
        text, stem, pid = c["text"], c["stem"], c["pid"]

        def work():
            try:
                g = self.book.ask(self.make_provider(), text, stem, pid)
                self.sig.gloss.emit(key, g, "")
            except Exception as e:  # shown in the panel
                from ..errors import explain
                self.sig.gloss.emit(key, None, explain(e))
        threading.Thread(target=work, daemon=True).start()

    def _got_gloss(self, key: str, gloss, err: str):
        self._pending.discard(key)
        c = self.cur
        if c and LearnBook.gloss_key(c["text"], c["stem"], c["pid"]) == key:
            self.render_panel(error=err)
