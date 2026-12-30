"""The desktop window (PySide6 / Qt): library on the left, the chosen book on
the right, settings for the translation back-end and for Claude/ChatGPT."""
from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem,
                               QTabWidget, QVBoxLayout, QWidget)

from .. import jobs, vflat
from ..errors import STOPPED, Stopped
from ..library import Library, PackageError
from ..prompt import CONVENTION_LABELS
from ..providers import models
from ..providers.llm import BACKENDS, LLM
from ..scripts import SCRIPTS
from ..styles import STYLES, packs
from . import settings as S
from .book_menu import BookMenu

MCP_LABEL = "AI desktop app via MCP (Claude, ChatGPT…: uses your membership)"
TARGETS = ["Hebrew", "English", "Yiddish", "French", "Spanish", "Russian"]

SUBSCRIPTION_NOTE = (
    "<b>Using your Claude or ChatGPT subscription</b><br>"
    "Claude Pro/Max and ChatGPT Plus/Pro memberships can't be plugged into other apps as an "
    "API key; Anthropic's terms forbid it, and OpenAI only allows it for a few approved partners. "
    "The allowed way is the other direction: the Claude or ChatGPT <i>desktop app</i> starts this "
    "translator as a tool (MCP), reads each page's text from it, translates it with your "
    "membership, and hands the translation back. Grok memberships (SuperGrok, X Premium) have "
    "no such route yet: use an xAI API key for Grok.")


class _ModelSignal(QObject):
    done = Signal(str, list)


class _UpdateSignal(QObject):
    found = Signal(str)


_fetchers: list = []  # keep the signal objects alive while their threads run


def fetch_models(backend: str, key: str | None, base_url: str | None, then=None, force: bool = False):
    """Reads a service's model list in the background (at most once a day,
    unless forced) and calls then(backend, models) on the window's thread."""
    import threading
    sig = _ModelSignal()
    if then:
        sig.done.connect(then)
    _fetchers.append(sig)

    def run():
        got = models.refresh(backend, key, base_url, force=force) or []
        sig.done.emit(backend, got)
    threading.Thread(target=run, daemon=True).start()


class Worker(QObject):
    line = Signal(str)
    done = Signal(object, str)  # result, error
    progress = Signal(int, int, str)  # pages done, pages in all, note

    def __init__(self, fn, *a, **kw):
        super().__init__()
        self.fn, self.a, self.kw = fn, a, kw
        self.stop = threading.Event()  # set by the Stop button and by closing the window
        self.stopped = False

    def report(self, done, total, note=""):
        """The job's progress callback (jobs.extract_book, translate): shows
        how far it is, and stops the job here when Stop was pressed."""
        if self.stop.is_set():
            raise Stopped()
        self.progress.emit(int(done), int(total), str(note or ""))

    def run(self):
        class Stream:
            def write(s, text):
                for ln in text.splitlines():
                    if ln.strip():
                        self.line.emit(ln)
                return len(text)

            def flush(s):
                pass
        try:
            with contextlib.redirect_stdout(Stream()):
                r = self.fn(*self.a, **self.kw)
            self.done.emit(r, "")
        except Stopped:
            self.stopped = True
            self.done.emit(None, "")
        except Exception as e:  # shown to the user in plain words; the technical text goes to the log
            from ..errors import explain, scrub
            self.line.emit(scrub(traceback.format_exc(limit=3)))
            self.done.emit(None, explain(e))


class SettingsDialog(QDialog):
    def __init__(self, st: S.Settings, parent=None):
        super().__init__(parent)
        self.st = st
        self.setWindowTitle("Translation settings")
        self.resize(660, 640)
        tabs = QTabWidget()

        # --- back-end -------------------------------------------------------
        w = QWidget()
        f = QFormLayout(w)
        self.backend = QComboBox()
        for b in BACKENDS.values():
            self.backend.addItem(b.label, b.name)
        self.backend.addItem(MCP_LABEL, "mcp")
        self.backend.addItem("By hand (translations written into the work folder)", "manual")
        self.backend.setCurrentIndex(max(0, self.backend.findData(st.backend)))
        self.model = QComboBox()
        self.model.setEditable(True)
        self.base_url = QLineEdit()
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        test = QPushButton("Test connection / list models")
        test.clicked.connect(self.test)
        f.addRow("Default translator", self.backend)
        per_book = QLabel("Each book can use its own translator: pick it next to the book's title.")
        per_book.setWordWrap(True)
        f.addRow(per_book)
        f.addRow("Model", self.model)
        f.addRow("Server address", self.base_url)
        f.addRow("API key", self.key)
        f.addRow("", test)
        f.addRow(self.hint)
        self.chunk = QSpinBox()
        self.chunk.setRange(0, 40000)
        self.chunk.setSingleStep(500)
        self.chunk.setSpecialValueText("Automatic (by translation type)")
        self.chunk.setSuffix(" characters")
        self.chunk.setValue(st.chunk_chars)
        self.chunk.setToolTip("How much of the book's text goes in one request. Whole paragraphs only; a "
                              "longer paragraph is sent in parts. Smaller requests are translated more "
                              "carefully; automatic is 3,500 for shiurim, 6,000 otherwise, 2,500 for local models.")
        f.addRow("Text per request", self.chunk)
        self.edit_pass = QCheckBox("Editor pass: a second request edits each draft against the original")
        self.edit_pass.setChecked(st.edit_pass)
        self.audit_pass = QCheckBox("Checker pass: a third request checks each translation and fixes "
                                    "meaning errors (doubts go to work/audit)")
        self.audit_pass.setChecked(st.audit_pass)
        passes = QLabel("Both passes cost one more request each and work with API back-ends "
                        "(not with the desktop-app or by-hand modes).")
        passes.setWordWrap(True)
        f.addRow(self.edit_pass)
        f.addRow(self.audit_pass)
        f.addRow(passes)
        self.instructions = QPlainTextEdit()
        self.instructions.setPlaceholderText(STYLE_EXAMPLES)
        self.instructions.setPlainText(st.translation_instructions)
        self.instructions.setMinimumHeight(90)
        self.instructions.setToolTip("Sent with every part of every book, to the translator and the checker. "
                                     "A book can add its own or leave these out: Style instructions… beside "
                                     "the book.")
        f.addRow("Style instructions\nfor every book", self.instructions)
        self.backend.currentIndexChanged.connect(self.load_backend)
        self._prev = None
        tabs.addTab(w, "Translator")

        # --- MCP ------------------------------------------------------------
        m = QWidget()
        v = QVBoxLayout(m)
        note = QLabel(SUBSCRIPTION_NOTE)
        note.setWordWrap(True)
        v.addWidget(note)
        cmd, args = S.mcp_command()
        cmdline = " ".join(f'"{x}"' if " " in x else x for x in [cmd, *args])
        g1 = QGroupBox("Claude desktop app")
        l1 = QVBoxLayout(g1)
        b1 = QPushButton("Add Preserved Translations to Claude Desktop")
        b1.clicked.connect(self.add_claude)
        l1.addWidget(QLabel("Adds this translator to Claude Desktop's tools. Restart Claude Desktop "
                            "afterwards, then ask: “Translate the book … with Preserved Translations”."))
        l1.addWidget(b1)
        g2 = QGroupBox("ChatGPT desktop app")
        l2 = QVBoxLayout(g2)
        lab = QLabel("In the ChatGPT desktop app, open Settings → MCP servers (Codex), add a "
                     "STDIO server named preserved-translations with this command:")
        lab.setWordWrap(True)
        l2.addWidget(lab)
        cl = QLineEdit(cmdline)
        cl.setReadOnly(True)
        l2.addWidget(cl)
        b2 = QPushButton("Copy command")
        b2.clicked.connect(lambda: QGuiApplication.clipboard().setText(cmdline))
        l2.addWidget(b2)
        v.addWidget(g1)
        v.addWidget(g2)
        v.addStretch(1)
        tabs.addTab(m, "Claude / ChatGPT (MCP)")

        # --- API keys, all in one place ----------------------------------------
        k = QWidget()
        fk = QFormLayout(k)
        knote = QLabel("Keys for the AI services you want to use. Each is kept in this computer's keychain. "
                       "A pay-as-you-go API key is separate from a Claude.ai / ChatGPT / Gemini membership "
                       "(a membership is used through the MCP route instead).")
        knote.setWordWrap(True)
        fk.addRow(knote)
        self.keys = {}
        for b in BACKENDS.values():
            if not b.key_env:
                continue
            e = QLineEdit(S.Settings.api_key(b.name))
            e.setEchoMode(QLineEdit.Password)
            e.setPlaceholderText(f"not set (or set {b.key_env})")
            e.setModified(False)
            self.keys[b.name] = e
            fk.addRow(b.label, e)
        tabs.addTab(k, "API keys")

        # --- folders --------------------------------------------------------
        o = QWidget()
        fo = QFormLayout(o)
        self.library = QLineEdit(st.library or str(Library().root if not st.library else st.library))
        self.tess = QLineEdit(st.tesseract)
        self.tess.setPlaceholderText(jobs.find_tesseract() or "not found: install Tesseract OCR")
        fo.addRow("Library folder", self.library)
        fo.addRow("Tesseract program", self.tess)
        tabs.addTab(o, "Folders")

        # --- OCR ------------------------------------------------------------
        r = QWidget()
        fr = QFormLayout(r)
        self.gocr = QCheckBox("Read English text with Google Cloud Vision")
        self.gocr.setChecked(st.english_ocr == "google")
        self.gkey = QLineEdit(S.Settings.api_key(S.Settings.GOOGLE))
        self.gkey.setEchoMode(QLineEdit.Password)
        self.gkey.setPlaceholderText("Google API key with the Cloud Vision API enabled")
        self.gkey.setModified(False)
        gnote = QLabel("Reads old English print more accurately (on our test pages 97.5% → 99% of words). "
                       "Hebrew is always read on this computer. Sends page images to Google; the first "
                       "1,000 pages a month are free, then $1.50 per 1,000.")
        gnote.setWordWrap(True)
        fr.addRow(self.gocr)
        fr.addRow("API key", self.gkey)
        fr.addRow(gnote)
        self.page_workers = QSpinBox()
        self.page_workers.setRange(1, max(1, min(S.Settings.MAX_PAGE_WORKERS, os.cpu_count() or 1)))
        self.page_workers.setValue(min(st.page_workers, self.page_workers.maximum()))
        self.page_workers.setToolTip("1 reads the pages one after another and leaves the computer free for "
                                     "other programs. More reads a book faster and uses that many processor "
                                     "cores while it reads. The result is the same.")
        fr.addRow("Pages read at once", self.page_workers)
        off = set(st.data.get("spot_off") or [])
        self.sp_dicta = QCheckBox("Dicta's free OCR (Hebrew)")
        self.sp_dicta.setChecked("dicta" not in off)
        self.sp_google = QCheckBox("Google Vision (with the key above)")
        self.sp_google.setChecked("google" not in off)
        self.sp_heocr = QCheckBox("Second reader on this computer (Hebrew)")
        self.sp_heocr.setChecked("heocr" not in off)
        self.sp_heocr.setToolTip("A reader that is not our OCR, run on this computer; nothing is sent. Tried first "
                                 "on unclear spots and words. It also reads every line once for quote marks OCR "
                                 "missed (a few seconds a page).")
        self.sp_first = QComboBox()
        for name, label in (("dicta", "Dicta"), ("google", "Google Vision"), ("engine", "Our OCR, close up")):
            self.sp_first.addItem(label, name)
        self.sp_first.setCurrentIndex(max(0, self.sp_first.findData(st.data.get("spot_first", "dicta"))))
        chnote = QLabel("Unclear spots (often headings in a display typeface) are read again by the second "
                        "reader on this computer, by these, then by "
                        "our own OCR close up, then by the AI model below if you turn it on. A reading of real "
                        "words that two readers agree on, or that is close to what OCR read, is used; you are "
                        "asked only about the rest, with the readings offered as suggestions. Only the small "
                        "crop of a spot is sent, never a page. Dicta's service is free for non-commercial use. "
                        "Single unclear words go the same way. What is settled without asking follows your "
                        "own answers in each book (Book → Readers' record).")
        chnote.setWordWrap(True)
        fr.addRow(QLabel("<b>Unclear spots</b>"))
        fr.addRow(self.sp_heocr)
        fr.addRow(self.sp_dicta)
        fr.addRow(self.sp_google)
        fr.addRow("Try first", self.sp_first)
        fr.addRow(chnote)
        self.spots = QCheckBox("Before asking me, let an AI model try to read unclear spots")
        self.spots.setChecked(bool(st.spot_reader))
        self.spot_backend = QComboBox()
        for b in BACKENDS.values():
            if not b.local or b.name == "ollama":
                self.spot_backend.addItem(b.label, b.name)
        self.spot_backend.setCurrentIndex(max(0, self.spot_backend.findData(st.spot_reader or "anthropic")))
        self.spot_model = QLineEdit(st.data.get("spot_model", ""))
        self.spot_model.setPlaceholderText("default: the back-end's default model (Claude: claude-opus-5-5)")
        snote = QLabel("Off by default. When on, only the small cropped picture of each spot OCR could not "
                       "read is sent to this model (never whole pages); what it cannot read is still shown "
                       "to you. Uses the API key set for that back-end on the Translator tab. The model "
                       "must accept images (Claude, GPT, Gemini, Grok; local: a vision model).")
        snote.setWordWrap(True)
        self.initials = QCheckBox("Let the AI model above name decorated first letters our OCR cannot read")
        self.initials.setChecked(bool(st.initial_reader))
        inote = QLabel("On when a Claude key is set. Only a small crop of the letter and the start of its "
                       "line is sent, and the model answers with the letter alone.")
        inote.setWordWrap(True)
        self.proof = QCheckBox("For a very poor scan, let the AI model above proofread the OCR text")
        self.proof.setChecked(bool(st.data.get("ai_proofread")))
        self.proof.setEnabled(self.spots.isChecked())
        self.spots.toggled.connect(self.proof.setEnabled)
        pnote = QLabel("Off by default. Only for a book our OCR reads badly (an old typeface it hardly knows): "
                       "after reading, the model gets the page's TEXT, never its picture, and corrects misread "
                       "letters. A change of look-alike letters (ש/ס, ו/ז) is taken as it is; a word it restores "
                       "beyond that is put in {curly braces}. Book → Proofread with AI does it at any time.")
        pnote.setWordWrap(True)
        fr.addRow(self.spots)
        fr.addRow("AI reader", self.spot_backend)
        fr.addRow("Model", self.spot_model)
        fr.addRow(snote)
        fr.addRow(self.proof)
        fr.addRow(pnote)
        self.guesses = QCheckBox("Where a scan is too poor for every reader, let the AI model fill in its best "
                                 "guess, shown in {curly braces}")
        self.guesses.setChecked(st.ai_guesses)
        self.guesses.setEnabled(self.spots.isChecked())
        self.spots.toggled.connect(self.guesses.setEnabled)
        gnote = QLabel("Off by default; needs the AI reader above. Our OCR and the other readers always go "
                       "first: only a spot or word none of them can settle gets the model's guess. Every "
                       "guessed word is put in {curly braces} in the book's own text and in the translation, "
                       "so readers can tell a guess from what is printed. Guesses are listed with what was "
                       "settled without asking you (Book → Readers' record); one you say is right loses its "
                       "braces.")
        gnote.setWordWrap(True)
        fr.addRow(self.guesses)
        fr.addRow(gnote)
        fr.addRow(self.initials)
        fr.addRow(inote)
        tabs.addTab(r, "OCR")

        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(bb)
        self.load_backend()

    def _store_current(self):
        b = self._prev
        if not b or b in ("mcp", "manual"):
            return
        self.st.set(b, "model", self._model_value())
        self.st.set(b, "base_url", self.base_url.text().strip())
        if self.key.isModified():
            if not S.Settings.set_api_key(b, self.key.text().strip()):
                QMessageBox.warning(self, "API key", "No system keychain is available, so the key was "
                                    "not saved. Set it as an environment variable instead.")

    def load_backend(self):
        self._store_current()
        b = self.backend.currentData()
        self._prev = b
        info = BACKENDS.get(b)
        for wdg in (self.model, self.base_url, self.key):
            wdg.setEnabled(info is not None)
        self.model.clear()
        if info:
            self.fill_models(b, self.st.model_choice(b))
            if info.key_env and S.Settings.api_key(b):
                fetch_models(b, S.Settings.api_key(b), self.st.base_url(b) or None, self._models_came)
            self.base_url.setText(self.st.base_url(b))
            self.base_url.setEnabled(info.base_url is not None)
            self.key.setEnabled(info.key_env is not None or b == "openai-compatible")
            self.key.setText(S.Settings.api_key(b))
            self.key.setModified(False)
        hints = {
            "ollama": "Install Ollama (ollama.com), then pull a model that writes good Hebrew, e.g. "
                      "`ollama pull qwen3:14b` or a larger one. Runs on your computer; nothing leaves it. "
                      "Small local models translate noticeably worse than Claude or GPT.",
            "lmstudio": "Start LM Studio's local server (Developer tab → Start server) with a model loaded.",
            "mcp": SUBSCRIPTION_NOTE + "<br><br>Set it up on the “Claude / ChatGPT (MCP)” tab. With this "
                   "choice the app reads and renders the pages; the translating is done from the chat app.",
            "manual": "Each page's request is written to work/requests/<page>.txt in the book's folder; put the "
                      "answer in work/answers/<page>.json and click Translate again.",
            "anthropic": "Pay-as-you-go key from console.anthropic.com (separate from a Claude.ai membership).",
            "openai": "Pay-as-you-go key from platform.openai.com (separate from a ChatGPT membership).",
            "xai": "Pay-as-you-go key from console.x.ai (separate from SuperGrok / X Premium).",
        }
        self.hint.setText(hints.get(b, ""))

    def _model_value(self) -> str:
        """The picked model: "auto", an id from the list, or one typed in."""
        text = self.model.currentText().strip()
        i = self.model.currentIndex()
        if i >= 0 and self.model.itemText(i) == text:
            return self.model.itemData(i) or text
        return text

    def fill_models(self, b: str, choice: str):
        """Auto first (API services), then the service's models, newest first."""
        info = BACKENDS[b]
        self.model.blockSignals(True)
        self.model.clear()
        if not info.local:
            now = models.resolve(b, "auto", info.default_model)
            self.model.addItem(f"Auto (now {now})", "auto")
            for m in models.models_for(b):
                self.model.addItem(m, m)
        i = self.model.findData(choice) if choice else 0
        if i >= 0:
            self.model.setCurrentIndex(i)
        else:
            self.model.setEditText(choice)
        self.model.blockSignals(False)

    def _models_came(self, b: str, got: list):
        if got and self.backend.currentData() == b:
            self.fill_models(b, self._model_value())

    def test(self):
        self._store_current()
        b = self.backend.currentData()
        if b not in BACKENDS:
            return
        if not BACKENDS[b].local:
            got = models.refresh(b, self.key.text().strip() or None, self.base_url.text().strip() or None,
                                 force=True)
            if got is None:
                QMessageBox.warning(self, "Connection", "Could not read the model list: check the key "
                                    "and the internet connection.")
                return
            self.fill_models(b, self._model_value())
            QMessageBox.information(self, "Connection", f"Connected. {len(got)} models available.")
            return
        try:
            llm = LLM(b, model=self.model.currentText().strip() or None,
                      api_key=self.key.text().strip() or None, base_url=self.base_url.text().strip() or None)
            ids = llm.list_models()
        except Exception as e:
            QMessageBox.warning(self, "Connection", f"Could not connect: {e}")
            return
        cur = self.model.currentText()
        self.model.clear()
        self.model.addItems(ids)
        self.model.setEditText(cur or (ids[0] if ids else ""))
        QMessageBox.information(self, "Connection", f"Connected. {len(ids)} models available.")

    def add_claude(self):
        try:
            p = S.add_to_claude_desktop(self.library.text().strip())
        except Exception as e:
            QMessageBox.warning(self, "Claude Desktop", f"Could not update Claude Desktop's settings: {e}")
            return
        QMessageBox.information(self, "Claude Desktop", f"Added to {p}.\nRestart Claude Desktop to use it.")

    def accept(self):
        self._store_current()
        self.st.backend = self.backend.currentData()
        self.st.data["chunk_chars"] = self.chunk.value()
        self.st.data["edit_pass"] = self.edit_pass.isChecked()
        self.st.data["audit_pass"] = self.audit_pass.isChecked()
        from ..prompt import clean_instructions
        self.st.data["translation_instructions"] = clean_instructions(self.instructions.toPlainText())
        for name, e in self.keys.items():
            if e.isModified() and not S.Settings.set_api_key(name, e.text().strip()):
                QMessageBox.warning(self, "API key", "No system keychain is available, so the key was not "
                                    f"saved. Set {BACKENDS[name].key_env} as an environment variable instead.")
        self.st.data["library"] = self.library.text().strip()
        self.st.data["tesseract"] = self.tess.text().strip()
        self.st.data["english_ocr"] = "google" if self.gocr.isChecked() else "tesseract"
        self.st.data["page_workers"] = self.page_workers.value()
        self.st.data["spot_reader"] = self.spot_backend.currentData() if self.spots.isChecked() else ""
        self.st.data["ai_guesses"] = self.guesses.isChecked()
        self.st.data["spot_off"] = [n for n, cb in (("heocr", self.sp_heocr), ("dicta", self.sp_dicta),
                                                    ("google", self.sp_google))
                                    if not cb.isChecked()]
        self.st.data["spot_first"] = self.sp_first.currentData()
        self.st.data["spot_model"] = self.spot_model.text().strip()
        self.st.data["ai_proofread"] = self.proof.isChecked()
        self.st.data["initial_reader"] = self.spot_backend.currentData() if self.initials.isChecked() else ""
        if self.gkey.isModified() and not S.Settings.set_api_key(S.Settings.GOOGLE, self.gkey.text().strip()):
            QMessageBox.warning(self, "API key", "No system keychain is available, so the Google key was "
                                "not saved. Set GOOGLE_VISION_API_KEY as an environment variable instead.")
        self.st.save()
        super().accept()


def _dropped_paths(e) -> list[Path]:
    return [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]


class RescanTable(QTableWidget):
    """The "Pages to rescan" table: Page number, Image, Reason. A photo
    dropped on a row is put in for that row."""
    dropped = Signal(int, list)          # row, paths

    def __init__(self):
        super().__init__(0, 4)
        self.setHorizontalHeaderLabels(["", "Page number", "Image", "Reason"])
        self.verticalHeader().hide()
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setWordWrap(True)
        h = self.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.Interactive)
        h.setStretchLastSection(True)
        self.setColumnWidth(2, 220)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DropOnly)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = _dropped_paths(e)
        if paths:
            e.acceptProposedAction()
            self.dropped.emit(self.rowAt(int(e.position().y())), paths)


class DropZone(QLabel):
    """Drop new photos here: each is matched to its row by its page number."""
    dropped = Signal(list)
    clicked = Signal()

    def __init__(self, text: str):
        super().__init__(text)
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setMinimumHeight(54)
        self.setStyleSheet("QLabel{border:2px dashed #888;border-radius:8px;padding:8px;color:#555}")
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = _dropped_paths(e)
        if paths:
            e.acceptProposedAction()
            self.dropped.emit(paths)

    def mousePressEvent(self, e):
        self.clicked.emit()


class VflatDialog(QDialog):
    """vFlat's folders as books: tick the ones to import."""

    def __init__(self, st: S.Settings, lib: Library, parent=None):
        super().__init__(parent)
        self.st, self.lib = st, lib
        self.setWindowTitle("Books from vFlat")
        self.resize(640, 480)
        v = QVBoxLayout(self)
        intro = QLabel(
            "In vFlat on your phone, open a folder and use <b>Send to PC</b>; vFlat Desktop "
            "(<a href='https://pc.vflat.com'>pc.vflat.com</a>, a vFlat Premium feature) saves the photos on this "
            "computer, one folder per vFlat folder. Each folder is a book here. Photos you send later to a book "
            "you imported (pages you were asked to rescan) are picked up and put in their place.")
        intro.setWordWrap(True)
        intro.setOpenExternalLinks(True)
        v.addWidget(intro)
        row = QHBoxLayout()
        self.dir_lbl = QLabel()
        self.dir_lbl.setWordWrap(True)
        ch = QPushButton("Change folder…")
        ch.clicked.connect(self.change_dir)
        row.addWidget(self.dir_lbl, 1)
        row.addWidget(ch)
        v.addLayout(row)
        self.list = QListWidget()
        v.addWidget(self.list, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Import ticked books")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.fill()

    def folder(self) -> Path | None:
        d = self.st.vflat_dir
        return Path(d) if d and Path(d).is_dir() else vflat.find_save_dir()

    def change_dir(self):
        cur = self.folder()
        d = QFileDialog.getExistingDirectory(self, "The folder vFlat Desktop saves into", str(cur or Path.home()))
        if d:
            self.st.vflat_dir = d
            self.st.save()
            self.fill()

    def fill(self):
        self.list.clear()
        d = self.folder()
        if not d:
            self.dir_lbl.setText("vFlat's folder was not found. Install vFlat Desktop and send a folder from "
                                 "your phone, or pick the folder it saves into.")
            return
        self.dir_lbl.setText(f"vFlat folder: <b>{d}</b>")
        books = vflat.list_books(d, self.lib)
        if not books:
            self.list.addItem("No vFlat folders here yet. Send one from vFlat on your phone (Send to PC).")
        for b in books:
            text = f"{b['name']}  ·  {b['photos']} photos" + (f"  ·  from {b['device']}" if b["device"] else "")
            it = QListWidgetItem()
            if b["book"]:
                text += "  ·  in your library" + (f", {b['new']} new photo(s) to take in" if b["new"] else "")
                it.setFlags(it.flags() & ~Qt.ItemIsUserCheckable & ~Qt.ItemIsEnabled)
            else:
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Unchecked)
            it.setText(text)
            it.setData(Qt.UserRole, b["path"])
            self.list.addItem(it)

    def chosen(self) -> list[Path]:
        out = []
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.flags() & Qt.ItemIsUserCheckable and it.checkState() == Qt.Checked:
                out.append(Path(it.data(Qt.UserRole)))
        return out


class ConventionsDialog(QDialog):
    """"Names and terms": how this book's translation writes the Divine
    name, names of people and of places, Torah terms, which pronunciation,
    and references (work/book.json "conventions", sent with every request)."""

    def __init__(self, title: str, conv: dict, parent=None):
        super().__init__(parent)
        self.conv = dict(conv)
        self.setWindowTitle(f"Names and terms: {title}")
        f = QFormLayout(self)
        intro = QLabel("How the translation of this book writes names and terms. The translator is told these "
                       "with every page, so the whole book is written one way.")
        intro.setWordWrap(True)
        f.addRow(intro)
        self.boxes: dict[str, QComboBox] = {}
        for key, (label, choices) in CONVENTION_LABELS.items():
            box = QComboBox()
            for val, text in choices.items():
                box.addItem(text, val)
            cur = str(self.conv.get(key) or "").strip()
            if key == "supplied_words" and not cur:
                cur = "brackets"                    # a book begun before this choice: brackets, as it was told
            if cur and cur.lower() not in choices:  # a sentence of the person's own, written into book.json
                box.addItem("Your own wording: " + (cur if len(cur) <= 50 else cur[:50] + "…"), cur)
            box.addItem("No rule (the translator decides)", "")
            i = box.findData(cur.lower() if cur.lower() in choices else cur)
            box.setCurrentIndex(i if i >= 0 else box.count() - 1)
            self.boxes[key] = box
            f.addRow(label, box)
        note = QLabel("Pages already translated stay as they are. A paragraph that breaks one of these "
                      "(“God” in a book that writes Hashem) is asked for once more, and if it still does, it "
                      "is listed under “Paragraphs to look at”.")
        note.setWordWrap(True)
        f.addRow(note)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def chosen(self) -> dict:
        """The book's choices with the window's picks (other keys of the book's own are kept)."""
        out = dict(self.conv)
        for key, box in self.boxes.items():
            out[key] = box.currentData() or ""
        return out


class StyleDialog(QDialog):
    """"Style instructions": how the person wants this book's translation
    written, in their own words (book.json "instructions"), with or without
    the ones for every book (Settings → Translator). Sent with every request,
    to the translator, the editor and the checker."""

    def __init__(self, title: str, text: str, use_default: bool, app_wide: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Style instructions: {title}")
        self.resize(620, 520)
        v = QVBoxLayout(self)
        intro = QLabel("Tell the translator how you want this book's translation written: its style, its "
                       "language, who it is for. Write it as you would to a person. It is sent with every "
                       "part of the book, and the checker pass corrects what does not follow it.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText(STYLE_EXAMPLES)
        self.text.setPlainText(text)
        v.addWidget(self.text, 1)
        self.use_default = QCheckBox("Also use my instructions for every book (Settings → Translator)")
        self.use_default.setChecked(use_default)
        v.addWidget(self.use_default)
        self.app_wide = QLabel()
        self.app_wide.setWordWrap(True)
        self.app_wide.setText(("<i>For every book:</i> " + _html(app_wide[:400] + ("…" if len(app_wide) > 400 else "")))
                              if app_wide.strip() else "<i>You have no instructions for every book yet.</i>")
        self.app_wide.setEnabled(use_default)
        self.use_default.toggled.connect(self.app_wide.setEnabled)
        v.addWidget(self.app_wide)
        note = QLabel("Where this book's instructions and the ones for every book differ, this book's win. "
                      "Pages already translated stay as they are: use “Translate this page again” for one, "
                      "or remove the translation to have the book done again.")
        note.setWordWrap(True)
        v.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)


def _html(text: str) -> str:
    import html
    return html.escape(text).replace("\n", "<br>")


STYLE_EXAMPLES = ("For example:\n"
                  "• Plain modern English for teenagers; short sentences.\n"
                  "• Keep Hebrew and Yiddish terms (tzaddik, davening) and explain each the first time.\n"
                  "• British spelling.\n"
                  "• Write Hashem, never God. Address the reader as 'you'.")


class Main(BookMenu, QMainWindow):
    def __init__(self):
        super().__init__()
        self.st = S.Settings()
        jobs.find_tesseract(self.st.tesseract or None)
        self.lib = Library(Path(self.st.library) if self.st.library else None)
        self.thread: QThread | None = None
        self._not_checked: set[str] = set()   # books whose first check was stopped
        self.setWindowTitle("DafLingo")
        self.resize(1000, 640)
        self.setAcceptDrops(True)

        left = QWidget()
        lv = QVBoxLayout(left)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self.show_book)
        self.list.currentItemChanged.connect(lambda *_: self.offer_undo(None))
        imp = QPushButton("Import book…")
        imp.setToolTip("A Sefer Scanner package (.zip), a vFlat export (PDF, images or .zip), or page images. "
                       "Select several images to make them one book, in filename order. "
                       "You can also drop files or folders here; each folder becomes its own book.")
        imp.clicked.connect(self.import_dialog)
        impd = QPushButton("Import folder…")
        impd.setToolTip("A folder with one book's page images, or a folder of book folders "
                        "(e.g. VFlat_Scans with a folder per book): each sub-folder becomes its own book, "
                        "named after the folder.")
        impd.clicked.connect(self.import_folder_dialog)
        impv = QPushButton("From vFlat…")
        impv.setToolTip("Your vFlat folders (sent with vFlat's Send to PC) as books: pick which to import.")
        impv.clicked.connect(self.vflat_dialog)
        logo = QLabel()
        logo.setPixmap(brand_logo(self))
        logo.setToolTip("DafLingo")
        lv.addWidget(logo)
        lv.addWidget(QLabel("<b>Books</b>"))
        lv.addWidget(self.list, 1)
        imps = QHBoxLayout()
        imps.addWidget(imp)
        imps.addWidget(impd)
        imps.addWidget(impv)
        lv.addLayout(imps)
        self.b_ask = QPushButton("Ask your books…")
        self.b_ask.setToolTip("Ask questions about what your books say, answered by the AI you connected from "
                              "the books' own text, with a link to every page it uses (like NotebookLM). "
                              "The search runs on this computer; only the question and the passages found are sent.")
        self.b_ask.clicked.connect(self.open_ask)
        lv.addWidget(self.b_ask)

        right = QWidget()
        rv = QVBoxLayout(right)
        self.title = QLabel()
        self.title.setStyleSheet("font-size: 18px; font-weight: 600")
        self.stat = QLabel()
        self.stat.setWordWrap(True)
        row = QHBoxLayout()
        self.target = QComboBox()
        self.target.setEditable(True)
        self.target.addItems(TARGETS)
        self.target.currentTextChanged.connect(self.set_target)
        self.backend_lbl = QLabel()
        self.style = QComboBox()
        for sty in STYLES.values():
            self.style.addItem(sty.label, sty.id)
            self.style.setItemData(self.style.count() - 1, sty.description, Qt.ToolTipRole)
        self.style.currentIndexChanged.connect(self.set_style)
        self.packs = QComboBox()
        self.packs.setToolTip("Fixed names and spellings for one circle of books (your own: JSON files "
                              "in the settings folder, glossaries/<name>.json)")
        self.packs.addItem("No extra glossary", "")
        for pid, pk in packs.all_packs().items():
            self.packs.addItem(pk.get("label", pid), pid)
            self.packs.setItemData(self.packs.count() - 1, pk.get("description", ""), Qt.ToolTipRole)
        self.packs.currentIndexChanged.connect(self.set_packs)
        row.addWidget(QLabel("Type"))
        row.addWidget(self.style)
        row.addWidget(self.packs)
        row.addWidget(QLabel("into"))
        row.addWidget(self.target)
        row.addStretch(1)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find a word or phrase in this book…")
        self.find.setClearButtonEnabled(True)
        self.find.setMinimumWidth(240)
        self.find.setToolTip("Searches the text read from the pages (OCR) and opens the page where it is.")
        self.find.returnPressed.connect(self.find_in_book)
        row.addWidget(self.find)
        trow = QHBoxLayout()  # this book's translator
        trow.addWidget(self.backend_lbl)
        self.translator_box = QComboBox()
        self.translator_box.setMinimumWidth(380)
        self.translator_box.setToolTip("Which AI translates this book: an API service (key in Settings → API "
                                       "keys), the Claude/ChatGPT desktop app (MCP), a local model, or by hand.")
        self.translator_box.currentIndexChanged.connect(self.set_translator)
        trow.addWidget(self.translator_box)
        self.script = QComboBox()
        self.script.setToolTip("What the book is written in. It picks the OCR models (Hebrew print, Rashi "
                               "script, Yiddish) and tells the translator the language. Found from a few "
                               "pages when the book is first read; change it if it is wrong.")
        self.script.currentIndexChanged.connect(self.set_script)
        trow.addWidget(QLabel("Written in:"))
        trow.addWidget(self.script)
        # the book's other languages, up to two (scripts.also)
        self.also_boxes = []
        for k in range(2):
            box = QComboBox()
            box.setToolTip("Another language the book has (Yiddish stories in a Hebrew sefer, Latin or English "
                           "passages, a Hebrew page in an English book). Its OCR models are read too, and it is "
                           "translated into the same language as the rest. Auto takes what the pages show, "
                           "while “Written in” is on Auto; once you pick the main language yourself, only the "
                           "languages you pick here are read.")
            box.currentIndexChanged.connect(self.set_also)
            trow.addWidget(QLabel("and" if k else "also:"))
            trow.addWidget(box)
            self.also_boxes.append(box)
        self.b_conv = QPushButton("Names and terms…")
        self.b_conv.clicked.connect(self.open_conventions)
        trow.addWidget(self.b_conv)
        self.b_style = QPushButton("Style instructions…")
        self.b_style.setToolTip("Your own instructions on how this book's translation is written (style, "
                                "language, who it is for), sent with every part of the book.")
        self.b_style.clicked.connect(self.open_style)
        trow.addWidget(self.b_style)
        trow.addStretch(1)
        sett = QPushButton("Settings…")
        sett.clicked.connect(self.open_settings)
        trow.addWidget(sett)
        btns = QHBoxLayout()
        self.b_read = QPushButton("1. Read pages (OCR)")
        self.b_tr = QPushButton("2. Translate")
        self.b_ren = QPushButton("3. Make translated PDF")
        self.b_all = QPushButton("Do all")
        self.b_rebuild = QPushButton("Rebuild pages (PDF + Word)")
        self.b_rebuild.setToolTip("Set the book again on clean new pages from its OCR, in the book's own layout "
                                  "(columns, headings, footnotes, ornaments), in its own language and in the "
                                  "translation: a vector PDF and an editable Word file with the fonts inside.")
        self.b_open = QPushButton("Open PDF")
        self.b_learn = QPushButton("Learn")
        self.b_learn.setToolTip("Read the book in its own language; tap a word or select a phrase to see "
                                "its translation beside the page. Search the book's text there too.")
        self.b_web = QPushButton("Website")
        self.b_web.setToolTip("Make the reading website for all your books (a folder of web pages: original, "
                              "translated and side-by-side pages, Learn and Find) and open it in your browser. "
                              "It stays on this computer unless you put the folder online.")
        self.b_folder = QPushButton("Show files")
        self.b_del = QPushButton("Remove book")
        for b, fn in ((self.b_read, self.read_clicked), (self.b_tr, self.do_translate), (self.b_ren, self.do_render),
                      (self.b_all, self.do_all), (self.b_rebuild, self.do_rebuild), (self.b_open, self.open_pdf),
                      (self.b_learn, self.open_learn),
                      (self.b_web, self.make_website), (self.b_folder, self.open_folder),
                      (self.b_del, self.delete_book)):
            b.clicked.connect(fn)
            btns.addWidget(b)
        # a long job: how far it is, and Stop
        self.progress = QWidget()
        pr = QHBoxLayout(self.progress)
        pr.setContentsMargins(0, 0, 0, 0)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.progress_lbl = QLabel()
        self.b_stop = QPushButton("Stop")
        self.b_stop.setToolTip("Stops after the page being worked on. What is finished is saved; press the "
                               "same button again later to go on from there.")
        self.b_stop.clicked.connect(self.stop_job)
        pr.addWidget(self.bar, 1)
        pr.addWidget(self.progress_lbl)
        pr.addWidget(self.b_stop)
        self.progress.hide()
        self._closing = False
        # paragraphs the free check still doubts (work/audit/flags.json), after translating
        self.flags_box = QWidget()
        fb = QVBoxLayout(self.flags_box)
        fb.setContentsMargins(0, 0, 0, 0)
        self.flags_lbl = QLabel()
        self.flags_lbl.setWordWrap(True)
        self.flags_table = QTableWidget(0, 3)
        self.flags_table.setHorizontalHeaderLabels(["Page", "Paragraph", "What to look at"])
        self.flags_table.verticalHeader().hide()
        self.flags_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.flags_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.flags_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.flags_table.setWordWrap(True)
        fh = self.flags_table.horizontalHeader()
        fh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        fh.setSectionResizeMode(1, QHeaderView.Interactive)
        fh.setStretchLastSection(True)
        self.flags_table.setColumnWidth(1, 260)
        self.flags_table.itemSelectionChanged.connect(self.flag_selected)
        self.flags_table.itemDoubleClicked.connect(lambda *_: self.flag_open())
        self.flag_text = QPlainTextEdit()
        self.flag_text.setReadOnly(True)
        self.flag_text.setMaximumHeight(96)
        self._flags: list[dict] = []
        frow = QHBoxLayout()
        self.b_flag_open = QPushButton("Open the page")
        self.b_flag_open.setToolTip("Opens the page in Learn, to read the original beside its translation.")
        self.b_flag_again = QPushButton("Translate this page again")
        self.b_flag_again.setToolTip("Asks the translator for this one page again (the other pages are left as "
                                     "they are). The translation it has now is kept in the book's work folder "
                                     "(audit/earlier) and put back if the new one cannot be had.")
        self.b_flag_ok = QPushButton("It is fine: take off the list")
        for b_, fn in ((self.b_flag_open, self.flag_open), (self.b_flag_again, self.flag_again),
                       (self.b_flag_ok, self.flag_dismiss)):
            b_.clicked.connect(fn)
            frow.addWidget(b_)
        frow.addStretch(1)
        fb.addWidget(self.flags_lbl)
        fb.addWidget(self.flags_table, 1)
        fb.addWidget(self.flag_text)
        fb.addLayout(frow)
        self.flags_box.hide()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        # an answer that can be taken back (Drop these boxes?): a line above the messages with Undo
        self.undo_row = QWidget()
        ur = QHBoxLayout(self.undo_row)
        ur.setContentsMargins(0, 0, 0, 0)
        self.undo_lbl = QLabel()
        self.undo_lbl.setWordWrap(True)
        self.b_undo = QPushButton("Undo")
        self.b_undo.clicked.connect(self.undo_last)
        b_keep = QPushButton("Keep it")
        b_keep.clicked.connect(lambda: self.offer_undo(None))
        ur.addWidget(self.undo_lbl, 1)
        ur.addWidget(self.b_undo)
        ur.addWidget(b_keep)
        self.undo_row.hide()
        self._undo = None
        # a newer Daflingo is out (appupdate.py): a line with Download and Not now
        self.update_row = QWidget()
        upr = QHBoxLayout(self.update_row)
        upr.setContentsMargins(0, 0, 0, 0)
        self.update_lbl = QLabel()
        self.update_lbl.setWordWrap(True)
        b_get = QPushButton("Download")
        b_get.setToolTip("Opens the download for this computer on daflingo.com. Install it over this copy: "
                         "your books and settings are kept.")
        b_get.clicked.connect(self.download_update)
        self.b_update_now = QPushButton("Update now")
        self.b_update_now.setToolTip("Downloads the new version, checks it, and installs it over this copy. "
                                     "Daflingo closes and opens again; your books and settings are kept.")
        self.b_update_now.clicked.connect(self.update_now)
        b_later = QPushButton("Not now")
        b_later.clicked.connect(self.skip_update)
        upr.addWidget(self.update_lbl, 1)
        upr.addWidget(self.b_update_now)
        upr.addWidget(b_get)
        upr.addWidget(b_later)
        self.update_row.hide()
        self._new_version = ""
        # pages to photograph again (sefer_ocr.rescan), after reading
        self.rescan_box = QWidget()
        rb = QVBoxLayout(self.rescan_box)
        rb.setContentsMargins(0, 0, 0, 0)
        self.rescan_lbl = QLabel()
        self.rescan_lbl.setWordWrap(True)
        self.rescan_table = RescanTable()
        self.rescan_table.itemSelectionChanged.connect(self.rescan_selected)
        self.rescan_table.dropped.connect(self.rescan_row_drop)
        self._rows: list[dict] = []
        self.dropzone = DropZone("Drop new photos here (or click to choose them). Each one's page number is "
                                 "read and it goes to its row; a photo that can't be matched is listed below, "
                                 "to drop on its row.")
        self.dropzone.dropped.connect(self.rescan_drop_any)
        self.dropzone.clicked.connect(lambda: self.rescan_drop_any(self._photos("New photos", many=True)))
        self.unmatched = QLabel()
        self.unmatched.setWordWrap(True)
        self.unmatched.hide()
        self.b_number = QPushButton("Type page number…")
        self.b_number.clicked.connect(self.rescan_number)
        rrow = QHBoxLayout()
        self.b_replace = QPushButton("Replace with new photo…")
        self.b_add = QPushButton("Add missing pages…")
        self.b_move = QPushButton("Move to its place")
        self.b_remove = QPushButton("Remove this image")
        self.b_skip = QPushButton("Can't rescan: skip")
        self.b_type = QPushButton("Type the text…")
        self.b_close = QPushButton("Close-up photo…")
        self.b_ai = QPushButton("Try other readers")
        self.b_word_ok = QPushButton("It is right")
        self.b_word_ok.setToolTip("The word is printed as OCR read it. It is taken off the list.")
        self.b_word_use = QPushButton()
        self.b_word_use.setToolTip("Another reader read the boxed word this way. Use it if that is what is printed.")
        self.b_twin = QPushButton("Which is printed?…")
        self.b_twin.setToolTip("The running head was read two ways (or misread, or in pieces) on many pages. "
                               "See it in print and answer once: every page is mended.")
        self.b_head_undo = QPushButton("Undo the last answer")
        self.b_head_undo.clicked.connect(self.head_undo)
        self.b_head_undo.hide()
        self.b_group = QPushButton()
        self.b_group.setToolTip("OCR read this word the same way in several places. See them together and give "
                                "one answer; untick any place that differs.")
        self.crop = QLabel()
        self.crop.setAlignment(Qt.AlignCenter)
        self.crop.hide()
        for b, fn in ((self.b_replace, self.rescan_replace), (self.b_add, self.rescan_add),
                      (self.b_move, self.rescan_move), (self.b_remove, self.rescan_remove), (self.b_skip, self.rescan_skip)):
            b.clicked.connect(fn)
            rrow.addWidget(b)
        rrow.insertWidget(rrow.count() - 1, self.b_head_undo)
        for b, fn in ((self.b_twin, self.twin_ask), (self.b_group, self.group_ask),
                      (self.b_word_use, self.word_use), (self.b_type, self.spot_type), (self.b_word_ok, self.word_ok),
                      (self.b_close, self.spot_photo), (self.b_ai, self.spot_ai)):
            b.clicked.connect(fn)
            rrow.insertWidget(rrow.count() - 1, b)
        self.b_skip.setToolTip("Keep the page as it is and stop asking (e.g. the book is no longer at hand).")
        rrow.insertWidget(0, self.b_number)
        rb.addWidget(self.rescan_lbl)
        rb.addWidget(self.dropzone)
        rb.addWidget(self.unmatched)
        rb.addWidget(self.rescan_table, 1)
        rb.addWidget(self.crop)
        rb.addLayout(rrow)
        self.rescan_box.hide()
        # photos sent from vFlat after the book was imported
        self.vflat_row = QWidget()
        vr = QHBoxLayout(self.vflat_row)
        vr.setContentsMargins(0, 0, 0, 0)
        self.vflat_lbl = QLabel()
        self.vflat_lbl.setWordWrap(True)
        self.b_vflat = QPushButton("Take them in")
        self.b_vflat.setToolTip("Read each new photo's page number and put it in its place: a missing page is "
                                "added, a page you were asked to retake is replaced, and a page already there "
                                "is used as a second reading.")
        self.b_vflat.clicked.connect(self.vflat_sync)
        vr.addWidget(self.vflat_lbl, 1)
        vr.addWidget(self.b_vflat)
        self.vflat_row.hide()
        # the pages read as another language than the book is set to (work/language.json)
        self.lang_row = QWidget()
        lr = QHBoxLayout(self.lang_row)
        lr.setContentsMargins(0, 0, 0, 0)
        self.lang_lbl = QLabel()
        self.lang_lbl.setWordWrap(True)
        self.b_lang_use = QPushButton()
        self.b_lang_keep = QPushButton()
        self.b_lang_use.clicked.connect(self.lang_use)
        self.b_lang_keep.clicked.connect(self.lang_keep)
        lr.addWidget(self.lang_lbl, 1)
        lr.addWidget(self.b_lang_use)
        lr.addWidget(self.b_lang_keep)
        self.lang_row.hide()
        self.vflat_timer = QTimer(self)
        self.vflat_timer.timeout.connect(self.show_vflat)
        self.vflat_timer.start(20000)
        rv.addWidget(self.title)
        rv.addWidget(self.stat)
        rv.addLayout(trow)
        rv.addLayout(row)
        rv.addLayout(btns)
        rv.addWidget(self.progress)
        rv.addWidget(self.vflat_row)
        rv.addWidget(self.lang_row)
        rv.addWidget(self.make_update_row())
        rv.addWidget(self.rescan_box, 1)
        rv.addWidget(self.flags_box, 1)
        rv.addWidget(self.update_row)
        rv.addWidget(self.undo_row)
        rv.addWidget(self.log, 1)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(1, 3)
        self.setCentralWidget(split)
        self.make_menu()
        self.refresh()
        for name, info in BACKENDS.items():  # keep model lists current (once a day)
            if info.key_env and S.Settings.api_key(name):
                fetch_models(name, S.Settings.api_key(name), self.st.base_url(name) or None,
                             lambda *_: self.fill_translators())
        problems = jobs.check_setup(self.st.tesseract or None)
        for p in problems:
            self.say("⚠ " + p)
        from .. import appupdate
        failed = appupdate.after_start(S.config_dir())   # what the last update left, and whether it worked
        if failed:
            self.say("⚠ " + failed)
        self.check_for_update()

    # --- a newer version of the app -----------------------------------------------
    def check_for_update(self):
        """Asks in the background (at most once a day) whether a newer
        Daflingo is out; if so, shows the update line."""
        if os.environ.get("DAFLINGO_NO_UPDATE_CHECK") or self.st.data.get("check_updates") is False:
            return
        from .. import appupdate
        sig = _UpdateSignal(self)
        sig.found.connect(self.offer_update)
        self._update_sig = sig

        def run():
            v = appupdate.to_offer(S.config_dir())
            if v:
                sig.found.emit(v)
        threading.Thread(target=run, daemon=True).start()

    def offer_update(self, version: str):
        from .. import __version__
        from .. import appupdate
        self._new_version = version
        here = appupdate.can_update_here()
        self.b_update_now.setVisible(here)
        self.update_lbl.setText(f"Daflingo {version} is out (you have {__version__}).")
        self.update_row.show()
        self.say(f"A newer Daflingo is out: {version}. Press "
                 + ("Update now to install it." if here else "Download to get it."))

    def update_now(self):
        """Downloads the new version in the background, checks its checksum,
        then closes the app; a helper swaps the program folder and opens the
        new version (appupdate.py)."""
        from .. import appupdate
        v = self._new_version
        if not v:
            return
        if self.thread is not None:
            QMessageBox.information(self, "Update Daflingo", f"“{self._job[0]}” is still running. Update when "
                                    "it has finished, or stop it first.")
            return
        if QMessageBox.question(self, "Update Daflingo", (
                f"Download Daflingo {v} and install it over this copy?\n\nThe download is checked before it is "
                "used. Daflingo then closes and opens again by itself. Your books, settings and keys are "
                "kept.")) != QMessageBox.Yes:
            return
        self.b_update_now.setEnabled(False)

        def go(prep):
            self.b_update_now.setEnabled(True)
            if not prep:
                return
            try:
                appupdate.start_swap(prep, S.config_dir())
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "Update Daflingo", f"Could not start the update ({e}). "
                                    "Press Download to install it by hand.")
                return
            self.say(f"Installing Daflingo {v}: it opens again in a moment.")
            self.close()
            QApplication.quit()
        self.start(f"Update to Daflingo {v}", appupdate.prepare, v, then=go, progress="Downloading")
        self.worker.done.connect(lambda r, err: self.b_update_now.setEnabled(True))

    def download_update(self):
        from .. import appupdate
        QDesktopServices.openUrl(QUrl(appupdate.download_url()))

    def skip_update(self):
        from .. import appupdate
        if self._new_version:
            appupdate.dismiss(S.config_dir(), self._new_version)
        self.update_row.hide()

    # --- helpers --------------------------------------------------------------
    def say(self, text: str):
        self.log.appendPlainText(text)

    def offer_undo(self, text: str | None, undo=None):
        """Show TEXT with an Undo button above the messages; UNDO(book)
        takes the answer back and returns what to say. None: no undo (hidden)."""
        b = self.book()
        self._undo = (b.id, undo) if text and undo and b else None
        self.undo_lbl.setText(text or "")
        self.undo_row.setVisible(self._undo is not None)

    def undo_last(self):
        got, b = self._undo, self.book()
        if got and self.thread is not None:
            self.say("Undo when the work running now has finished.")
            return
        self.offer_undo(None)
        if not got or not b or b.id != got[0]:
            return
        self.say(got[1](b))
        self.show_rescan(self.book())

    def book(self):
        it = self.list.currentItem()
        return self.lib.get(it.data(Qt.UserRole)) if it else None

    def refresh(self, select: str | None = None):
        cur = select or (self.list.currentItem().data(Qt.UserRole) if self.list.currentItem() else None)
        self.list.blockSignals(True)
        self.list.clear()
        for b in self.lib.books():
            st = b.status()
            it = QListWidgetItem(f"{st['title']}\n{st['translated']}/{st['pages']} pages translated")
            it.setData(Qt.UserRole, b.id)
            self.list.addItem(it)
            if b.id == cur:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        if not self.list.currentItem() and self.list.count():
            self.list.setCurrentRow(0)
        self.show_book()
        self.backend_lbl.setText("Translator:")
        self.fill_translators()

    def _lock_target(self):
        """A type made for one language (shiurim: English) fixes the target."""
        fixed = STYLES[self.style.currentData() or "general"].target
        if fixed:
            self.target.blockSignals(True)
            self.target.setCurrentText(fixed)
            self.target.blockSignals(False)
        self.target.setEnabled(not fixed and self.thread is None)

    def set_style(self, *_):
        b = self.book()
        if b:
            sid = self.style.currentData()
            b.save_info(style=sid)
            fixed = STYLES[sid].target
            if fixed:
                b.save_info(target=fixed)
            self._lock_target()

    def fill_script(self):
        """Auto (with what was found) and the Hebrew-letter scripts."""
        b = self.book()
        box = self.script
        box.blockSignals(True)
        box.clear()
        found = SCRIPTS.get((b.info.get("script_detected") or "") if b else "")
        box.addItem("Auto: " + (found.label if found else "found when the pages are read"), "auto")
        for sc in SCRIPTS.values():
            box.addItem(sc.label, sc.id)
        box.setCurrentIndex(max(0, box.findData((b.info.get("script") or "auto") if b else "auto")))
        box.setEnabled(b is not None and self.thread is None)
        box.blockSignals(False)

    def fill_also(self):
        """Auto (with what was found, while the main language is on Auto),
        None, and every language, for each of the two other languages."""
        from ..scripts import SCRIPTS, also
        b = self.book()
        info = b.info if b else {}
        slots = list(info.get("also") or [])[:2]
        slots += ["auto"] * (2 - len(slots))
        took = also(info)
        auto_ok = (info.get("script") or "auto") == "auto"
        found = [SCRIPTS[x].language for x in info.get("also_detected") or [] if x in SCRIPTS]
        for k, box in enumerate(self.also_boxes):
            box.blockSignals(True)
            box.clear()
            if auto_ok:
                pick = [sc for sc in took if sc.id not in slots]
                n_before = sum(1 for v in slots[:k] if v == "auto")
                lab = pick[n_before].language if n_before < len(pick) and slots[k] == "auto" else "none found"
                box.addItem(f"Auto: {lab}", "auto")
            else:
                box.addItem("None" + (f" (found: {', '.join(found)})" if found else ""), "auto")
            box.addItem("None", "none")
            for sc in SCRIPTS.values():
                box.addItem(sc.label, sc.id)
            box.setCurrentIndex(max(0, box.findData(slots[k])))
            box.setEnabled(b is not None and self.thread is None)
            box.blockSignals(False)

    def set_also(self, *_):
        b = self.book()
        if not b:
            return
        old = jobs.ocr_options(b)
        b.save_info(also=[box.currentData() or "auto" for box in self.also_boxes])
        self.fill_also()
        self.ask_read_again(b, old)

    def ask_read_again(self, b, old):
        if jobs.ocr_options(b) == old or not b.status()["extracted"]:
            return  # same OCR models, or nothing read yet: the translator just uses the new languages
        if QMessageBox.question(self, "Read again?", "This book was read with other OCR models. "
                                "Read its pages again with the models for these languages?\n\nWhat was read and "
                                "translated so far is moved to an “earlier-…” folder in the book's work "
                                "folder, not deleted.") == QMessageBox.Yes:
            moved = jobs.set_aside_reading(b)
            if moved:
                self.say(f"Moved the earlier reading to {moved}.")
            self.do_read()

    def set_script(self, *_):
        b = self.book()
        if not b:
            return
        old = jobs.ocr_options(b)
        b.save_info(script=self.script.currentData() or "auto")
        self.fill_also()
        if jobs.ocr_options(b) == old or not b.status()["extracted"]:
            return  # same OCR models, or nothing read yet: the translator just uses the new language
        if QMessageBox.question(self, "Read again?", "This book was read with the models for another script. "
                                "Read its pages again with the models for this one?\n\nWhat was read and "
                                "translated so far is moved to an “earlier-…” folder in the book's work "
                                "folder, not deleted.") == QMessageBox.Yes:
            moved = jobs.set_aside_reading(b)
            if moved:
                self.say(f"Moved the earlier reading to {moved}.")
            self.do_read()

    def set_packs(self, *_):
        b = self.book()
        if b:
            pid = self.packs.currentData()
            b.save_info(glossaries=[pid] if pid else [])

    def _label(self, name: str) -> str:
        if name in BACKENDS:
            b = BACKENDS[name]
            return b.label + ("" if not b.key_env or S.Settings.api_key(name) else " (no key yet)")
        return {"mcp": MCP_LABEL, "manual": "By hand (work folder)"}.get(name, name)

    def fill_translators(self):
        """The translator picker: the app default, then every back-end."""
        box = self.translator_box
        box.blockSignals(True)
        box.clear()
        box.addItem(f"App default: {self._label(self.st.backend)}", "")
        for name in [*BACKENDS, "mcp", "manual"]:
            box.addItem(self._label(name), name)
        b = self.book()
        box.setCurrentIndex(max(0, box.findData((b.info.get("backend") or "") if b else "")))
        box.setEnabled(b is not None and self.thread is None)
        box.blockSignals(False)

    def translator(self, b=None) -> str:
        """This book's translator, or the app default."""
        b = b or self.book()
        name = (b.info.get("backend") or "") if b else ""
        return name if name in BACKENDS or name in ("mcp", "manual") else self.st.backend

    def set_translator(self, *_):
        b = self.book()
        if b:
            b.save_info(backend=self.translator_box.currentData() or "")

    def show_book(self, *_):
        b = self.book()
        has = b is not None
        for w in (self.b_read, self.b_tr, self.b_ren, self.b_all, self.b_rebuild, self.b_open, self.b_learn, self.find,
                  self.b_web, self.b_folder, self.b_del, self.target, self.style, self.packs, self.b_style):
            w.setEnabled(has and self.thread is None)
        if not has:
            self.b_conv.setEnabled(False)
            self.flags_box.hide()
            self.update_row.hide()
            self.title.setText("No books yet")
            self.stat.setText("Import a package from Sefer Scanner (AirDrop/Files the .zip to this computer), "
                              "a PDF, page images, or a folder of book folders. You can drop them on this window.")
            return
        st = b.status()
        self.title.setText(st["title"])
        lang = {"he": "Hebrew", "en": "English"}.get(st["language"], st["language"] or "not given")
        self.stat.setText(f"{st['pages']} pages · book language: {lang} · read: {st['extracted']} · "
                          f"translated: {st['translated']} · rendered: {st['rendered']}"
                          + (f"<br>PDF: {st['pdf']}" if st["pdf"] else ""))
        self.target.blockSignals(True)
        self.target.setCurrentText(jobs.languages(b)[1])
        self.target.blockSignals(False)
        info = b.info
        chosen = ((self.style, info.get("style") or "general"), (self.packs, (info.get("glossaries") or [""])[0]))
        for box, val in chosen:
            box.blockSignals(True)
            box.setCurrentIndex(max(0, box.findData(val)))
            box.blockSignals(False)
        self._lock_target()
        self.fill_translators()
        self.fill_script()
        self.fill_also()
        self.b_open.setEnabled(bool(st["pdf"]) and self.thread is None)
        self.b_learn.setEnabled(st["extracted"] > 0)
        self.find.setEnabled(st["extracted"] > 0)
        fits = jobs.conventions_apply(b)
        self.b_conv.setEnabled(fits and self.thread is None)
        self.b_conv.setToolTip("How this book's translation writes the Divine name (Hashem, G-d, God), names of "
                               "people (Moshe or Moses) and places (Egypt or Mitzrayim), Torah terms, which "
                               "pronunciation, and references." if fits else
                               "For a book in Hebrew letters translated into English with the General type. "
                               "(The Shiurim type has its own fixed way of writing names and terms.)")
        self.show_rescan(b)
        self.show_flags(b)
        self.show_vflat()
        self.show_language(b)
        self.show_update(b)

    # --- the language the pages read as --------------------------------------------
    def show_language(self, b):
        sg = jobs.script_suggestion(b) if b else None
        self._lang = sg
        if not sg:
            self.lang_row.hide()
            return
        short = lambda label: label.split(" (")[0]  # noqa: E731
        self.lang_lbl.setText(f"The pages read as <b>{sg['label']}</b>. This book is set to "
                              f"{sg['now'] or 'another language'}."
                              + (" Using it means reading the pages again." if sg["reread"] else ""))
        self.b_lang_use.setText(f"Use {short(sg['label'])}")
        self.b_lang_keep.setText(f"Keep {short(sg['now'])}" if sg["now"] else "Keep as it is")
        for w in (self.b_lang_use, self.b_lang_keep):
            w.setEnabled(self.thread is None)
        self.lang_row.show()

    def lang_use(self):
        sg = getattr(self, "_lang", None)
        i = self.script.findData(sg["script"]) if sg else -1
        if i >= 0:
            self.script.setCurrentIndex(i)      # as if picked by hand: asks about reading again when needed
            self.say(f"This book is now set to {sg['label']}.")
            self.show_language(self.book())

    def lang_keep(self):
        sg, b = getattr(self, "_lang", None), self.book()
        if sg and b:
            jobs.decline_script(b, sg["script"])
            self.show_language(b)

    # --- photos sent from vFlat later --------------------------------------------
    def show_vflat(self):
        b = self.book()
        new = vflat.new_photos(b) if b else []
        if not new:
            self.vflat_row.hide()
            return
        try:        # looked at as they arrive, without OCR: a blurred photo is named while the book is still open
            quick = vflat.quick_text(vflat.quick_check(b))
        except Exception:  # noqa: BLE001 - a photo still being written
            quick = ""
        self.vflat_lbl.setText(f"<b>{len(new)} new photo(s)</b> in this book's vFlat folder."
                               + (f" <span style='color:#b00020'>{quick}</span>" if quick else ""))
        self.b_vflat.setEnabled(self.thread is None)
        self.vflat_row.show()

    def vflat_sync(self):
        b = self.book()
        if not b:
            return

        def work():
            res = vflat.sync(b)
            if res["added"] or res["replaced"]:
                jobs.extract_book(b)          # read the new pages; the rescan table is checked again
            return res

        def then(res):
            parts = [f"{len(res[k])} {w}" for k, w in (("added", "added"), ("replaced", "replaced"),
                                                       ("second", "kept as second readings")) if res[k]]
            if res["unplaced"]:
                parts.append(f"{len(res['unplaced'])} without a readable page number (place them with the "
                             "buttons in the rescan list: " + ", ".join(res["unplaced"]) + ")")
            self.say("vFlat photos: " + ("; ".join(parts) or "nothing new"))
        self.start("New photos from vFlat", work, then=then)

    def vflat_dialog(self):
        dlg = VflatDialog(self.st, self.lib, self)
        if dlg.exec() != QDialog.Accepted:
            return
        folders = dlg.chosen()
        if not folders:
            return
        problems: list[str] = []

        def work():
            ids = []
            for f in folders:
                try:
                    ids.append(vflat.import_book(self.lib, f).id)
                except (PackageError, OSError) as e:
                    problems.append(f"{f.name}: {e}")
            return ids

        def then(ids):
            self.say(f"Imported {len(ids)} book(s) from vFlat.")
            if problems:
                QMessageBox.warning(self, "Import", "These could not be imported:\n\n" + "\n".join(problems))
            if ids:
                self.refresh(select=ids[-1])
        self.start("Import from vFlat", work, then=then)

    # --- pages to rescan --------------------------------------------------------
    def _check_later(self, b) -> bool:
        """A book not checked yet whose check takes a while (page numbers to
        read from many pictures, or many pages): the check runs in the
        background with its progress and Stop, and the list comes when it is
        done. True when the list is not shown now."""
        if self.thread is not None:
            return True      # not while another job reads or changes the pages: shown when it ends
        if b.id in self._not_checked:
            return True      # the check was stopped: started again when the app opens next
        if jobs.numbers_to_read(b) < 5 and b.status()["extracted"] < 60:
            return False
        self.start("Check the pages", jobs.check_pages, b, quiet=True, progress="Reading page numbers")
        return True

    def show_rescan(self, b):
        if b and b.status()["extracted"] and not (b.work / "rescan.json").exists() and self._check_later(b):
            self.rescan_box.hide()
            return
        rep = jobs.rescan_report(b) if b and b.status()["extracted"] else {"rescan": []}
        rows = jobs.table_rows(b, rep) if b and b.status()["extracted"] else []
        self.rescan_table.setRowCount(0)
        self._rows = rows
        words = [r for r in rows if r["action"] == "word"]
        twins = [r for r in rows if r["action"] == "twin"]
        todo = [r for r in rows if not r.get("done") and r["action"] not in ("word", "twin")]
        if not rows:
            self.rescan_box.hide()
            return
        n = rep.get("numbering") or {}
        nums = f" Printed page numbers found from {n['first']} to {n['last']}." if n.get("found") else ""
        notes = [r["text"] for r in rep.get("rescan", []) if r["action"] in ("order",)]
        n_words = jobs.word_count(b, rep) if words else 0
        head = (f"pages to rescan ({len(todo)}). Photograph these again and drop the photos here; the rest "
                "of the book is kept." if todo or not (words or twins) else "no pages to rescan.")
        if twins and all(len(r["twin"].get("words") or []) > 1 for r in twins):
            head += (f" Running head read two ways ({len(twins)}): one answer mends every page."
                     if len(twins) == 1 else
                     f" Running heads read two ways ({len(twins)}): one answer each mends every page.")
        elif twins:
            head += (f" Running heads to look at ({len(twins)}): read two ways, misread, in pieces or with boxes to drop; one answer "
                     "each mends every page.")
        if words:
            shown = sum(len(r.get("group") or [r]) for r in words)
            grouped = sum(1 for r in words if r.get("group"))
            head += (f" Unclear words ({n_words}): single words OCR was not sure of. Look at each one, type it "
                     "as printed or say it is right."
                     + (f" A word read the same in several places is one row ({grouped} such): one answer for all."
                        if grouped else "")
                     + (f" The {shown} least sure are shown." if n_words > shown else ""))
        from .. import gold
        record = gold.report(b, quick=True)["lines"][:1] if words else []      # the rest: Book → Readers' record
        self.rescan_lbl.setText(f"<b>{b.title}</b>: {head}{nums}"
                                + ("<br>" + "<br>".join(notes + record) if notes or record else ""))
        icons = {"add": "➕", "retake": "📷", "move": "↕", "remove": "✂", "unclear": "✎", "word": "✎", "check": "🔍",
                 "number": "#", "order": "⇄", "done": "✓", "twin": "≈"}
        self.rescan_table.setRowCount(len(rows))
        from .. import spots
        for i, e in enumerate(rows):
            cells = (icons.get(e["action"], "•"),) + jobs.row_cells(e)
            if e["action"] in ("unclear", "word"):
                sg = spots.suggestions_for(b, e) if e["action"] == "unclear" else spots.word_suggestions(b, e)
                if sg and not e.get("offer"):      # an offered quote mark says its suggestion itself
                    cells = cells[:3] + (cells[3] + f". Other readers suggest: “{sg[0]['text'][:50]}”"
                                         + (f" (+{len(sg) - 1} more)" if len(sg) > 1 else ""),)
            for c, t in enumerate(cells):
                it = QTableWidgetItem(t)
                it.setToolTip(e.get("text", ""))
                if e.get("done"):
                    it.setForeground(Qt.darkGreen)
                self.rescan_table.setItem(i, c, it)
        self.rescan_table.resizeRowsToContents()
        self.rescan_box.show()
        first = next((i for i, r in enumerate(rows) if not r.get("done")), 0)
        self.rescan_table.selectRow(first)

    def rescan_selected(self, *_):
        e = self._entry()
        busy = self.thread is not None
        act = e["action"] if e else ""
        self.b_replace.setEnabled(not busy and act in ("retake", "check", "number"))
        self.b_move.setEnabled(not busy and act == "move")
        self.b_add.setEnabled(not busy and act == "add")
        self.b_remove.setEnabled(not busy and act == "remove")
        self.b_skip.setEnabled(not busy and bool(e) and not e.get("done") and act not in ("order", "number", "twin"))
        self.b_number.setVisible(act == "number")
        self.b_number.setEnabled(not busy)
        spot = act == "unclear"
        twin = act == "twin"
        group = act == "word" and bool(e.get("group"))
        word = act == "word" and not group
        self.b_twin.setVisible(twin)
        self.b_twin.setEnabled(not busy)
        kept = []
        if twin and self.book():
            from .. import heads
            kept = heads.undo_list(self.book())
        self.b_head_undo.setVisible(bool(kept))
        self.b_head_undo.setEnabled(not busy)
        if kept:
            self.b_head_undo.setToolTip("Takes back the last answer on the running heads (" + kept[0]["when"]
                                        .replace("T", " ") + "): " + kept[0]["what"] + " Every page it changed is "
                                        "put back as it was and the question is asked again. The last "
                                        f"{heads.UNDO_KEEP} answers can be taken back, the last first.")
        if twin:
            self.b_twin.setText("Is it printed whole?…" if e["twin"].get("kind") == "whole" else
                                "Drop these boxes?…" if e["twin"].get("kind") == "signs" else
                                "Split it in two?…" if e["twin"].get("kind") == "double" else
                                "Is it the same word?…" if len(e["twin"]["words"]) == 1 else "Which is printed?…")
        self.b_group.setVisible(group)
        self.b_group.setEnabled(not busy)
        if group:
            self.b_group.setText(f"Look at the {len(e['group'])} places…")
        for w in (self.b_type, self.b_close, self.b_ai):
            w.setVisible(spot)
            w.setEnabled(not busy)
        self.b_ai.setVisible(spot or word or group)
        sugg = []
        if word and self.book():
            from .. import spots
            sugg = spots.word_suggestions(self.book(), e)
        self.b_word_use.setVisible(bool(sugg))
        self.b_word_use.setEnabled(not busy)
        if sugg:
            self.b_word_use.setText(f"Use “{sugg[0]['text']}”")
        self.b_type.setVisible(spot or word)
        self.b_type.setText("Type the word…" if word else "Type the text…")
        self.b_word_ok.setVisible(word)
        self.b_word_ok.setEnabled(not busy)
        self.b_skip.setVisible(not word and not group and not twin)
        for w in (self.b_replace, self.b_add, self.b_move, self.b_remove):
            w.setVisible(not spot and not word and not group and not twin)
        self.crop.hide()
        b = self.book()
        pic = None
        if twin and b:
            from .. import heads
            from .ask_dialogs import pixmap
            t = e["twin"]
            pm = pixmap(next((x for x in (heads.place_picture(b, pl) for f in t["forms"] for pl in f["places"][:6])
                              if x is not None), None) if t.get("kind") in ("whole", "signs", "double") else
                        heads.picture(b, t, (t.get("like") or t["words"])[0] if len(t["words"]) == 1
                                      else t["words"][0]), 900, 44)
            if pm is not None:
                self.crop.setPixmap(pm)
                self.crop.show()
            return
        if (word or group) and b:
            im = jobs.word_picture(b, e)
            if im is not None:
                import io
                buf = io.BytesIO()
                im.save(buf, "PNG")
                pm = QPixmap()
                pm.loadFromData(buf.getvalue())
                if pm.height() < 56:                  # small print: show it larger
                    pm = pm.scaledToHeight(56, Qt.SmoothTransformation)
                if pm.width() > 900:
                    pm = pm.scaledToWidth(900, Qt.SmoothTransformation)
                self.crop.setPixmap(pm)
                self.crop.show()
            return
        if spot and b and e.get("crop") and (b.work / e["crop"]).exists():
            pic, width = b.work / e["crop"], 900
        elif act == "number" and b:
            lp = b.work / "layout" / f"{e['where']['key']}.json"
            if lp.exists():
                import json
                pic = b.work / "pages" / json.loads(lp.read_text(encoding="utf-8")).get("image", "")
            width = 420
        if pic is not None and pic.is_file():
            pm = QPixmap(str(pic))
            if act == "number":
                pm = pm.scaledToHeight(min(pm.height(), 560), Qt.SmoothTransformation)
            elif pm.width() > width:
                pm = pm.scaledToWidth(width, Qt.SmoothTransformation)
            self.crop.setPixmap(pm)
            self.crop.show()

    def _entry(self):
        r = self.rescan_table.currentRow()
        return self._rows[r] if 0 <= r < len(self._rows) else None

    def rescan_row_drop(self, row: int, paths: list):
        """Photos dropped on one row: put in for that row (its page number is
        checked first), then the new pages are read."""
        b = self.book()
        if not b or self.thread:
            return
        if not (0 <= row < len(self._rows)) or self._rows[row].get("done"):
            self.rescan_drop_any(paths)
            return
        e = self._rows[row]
        try:
            files = jobs.photos_from([Path(p) for p in paths], b.work)
            r = jobs.place_on_row(b, e, files)
            if not r["ok"] and r.get("number") is not None:
                if QMessageBox.question(self, "Page number", f"{r['file']} shows page {r['number']}, but this row "
                                        f"is for {r['expected']}. Put it here anyway?") != QMessageBox.Yes:
                    return
                r = jobs.place_on_row(b, e, files, number_check=False)
        except (KeyError, ValueError, OSError) as err:
            QMessageBox.warning(self, "New photo", str(err))
            return
        if not r["ok"]:
            QMessageBox.information(self, "New photo", r.get("reason", "Not placed."))
            return
        if r.get("copies"):
            self.say("Left out (already in the book, the same picture): " + ", ".join(r["copies"]))
        self.show_rescan(b)
        self._reread(f"✓ {jobs.row_cells(e)[0] or 'Row'}: photo {r['how']}.")

    def rescan_drop_any(self, paths: list):
        """Photos dropped on the drop zone: each goes to its row by the page
        number read on it; the ones that can't be matched are listed."""
        b = self.book()
        if not b or not paths or self.thread:
            return

        def then(r):
            msg = [f"Placed {len(r['placed'])} photo(s) by their page numbers."]
            if r["copies"]:
                msg.append(f"Left out {len(r['copies'])} exact copy(ies) of photos already in the book: "
                           + ", ".join(r["copies"]) + ".")
            self.say(" ".join(msg))
            if r["unmatched"]:
                self.unmatched.setText("<b>Not matched</b>, drop these on their row: " + ", ".join(
                    f"{u['file']} ({'no page number read' if u['number'] is None else 'p. %d: no row for it' % u['number']})"
                    for u in r["unmatched"]))
                self.unmatched.show()
            else:
                self.unmatched.hide()
            self.show_rescan(b)
            if r["placed"]:
                self._reread("Reading the new photos…")
        self.start("Place new photos", jobs.place_photo_files, b, [Path(p) for p in paths], then=then)

    def rescan_number(self):
        e, b = self._entry(), self.book()
        if not e or e["action"] != "number":
            return
        guess = jobs._label_value(e["where"].get("printed", "")) or 1
        n, ok = QInputDialog.getInt(self, "Page number", f"The page number printed on {e['where'].get('file')}:",
                                    int(guess), 1, 99999)
        if ok:
            jobs.set_page_number(b, e["where"], n)
            self.say(f"{e['where'].get('file')} is p. {n}.")
            self.show_rescan(b)

    def _photos(self, title: str, many: bool) -> list[Path]:
        filt = "Pages (*.png *.jpg *.jpeg *.tif *.tiff *.webp *.pdf);;All files (*)"
        start = str(Path.home() / "Downloads")
        if many:
            files, _ = QFileDialog.getOpenFileNames(self, title, start, filt)
        else:
            f, _ = QFileDialog.getOpenFileName(self, title, start, filt)
            files = [f] if f else []
        return [Path(f) for f in files]

    def _reread(self, what: str):
        self.say(what + " Reading the new pages…")
        self.do_read()

    def rescan_replace(self):
        e, b = self._entry(), self.book()
        if not e:
            return
        ref = e["where"]
        files = self._photos(f"New photo for image {ref['image']}", many=False)
        if not files:
            return
        try:
            files = jobs.photos_from(files, b.work)
            b.replace_page(ref["key"], files[0])
        except (KeyError, ValueError, OSError) as err:
            QMessageBox.warning(self, "Replace page", str(err))
            return
        self._reread(f"Replaced image {ref['image']} with {files[0].name}.")

    def rescan_add(self):
        e, b = self._entry(), self.book()
        if not e:
            return
        files = self._photos("Photos of the missing pages, in order", many=True)
        if not files:
            return
        try:
            files = jobs.photos_from(files, b.work)
            new = b.add_pages(e["after"]["key"], files)
        except (KeyError, ValueError, OSError) as err:
            QMessageBox.warning(self, "Add pages", str(err))
            return
        self._reread(f"Added {len(new)} photo(s) after image {e['after']['image']}.")

    def rescan_move(self):
        e, b = self._entry(), self.book()
        if not e:
            return
        try:
            b.move_page(e["where"]["key"], e["after"]["key"])
        except KeyError as err:
            QMessageBox.warning(self, "Move page", str(err))
            return
        self._reread(f"Moved image {e['where']['image']} to after image {e['after']['image']}.")

    def rescan_remove(self):
        e, b = self._entry(), self.book()
        if not e:
            return
        ref = e["where"]
        if QMessageBox.question(self, "Remove image", f"Remove image {ref['image']} from the book? "
                                "(Its photo and anything made from it.)") != QMessageBox.Yes:
            return
        b.remove_page(ref["key"])
        self.say(f"Removed image {ref['image']}.")
        jobs.check_pages(b)
        self.refresh()

    def _ask_text(self, e, start: str, how: str):
        from PySide6.QtWidgets import QInputDialog
        text, ok = QInputDialog.getMultiLineText(
            self, "Text of this spot", f"Image {e['where']['image']}"
            + (f", {e['where']['printed']}" if e['where'].get('printed') else "")
            + ": type or correct the text exactly as printed.", start)
        if ok and text.strip():
            same = jobs.same_misreads(self.book(), e)
            if same:
                where = ", ".join(str(x["where"]["image"]) for x in same[:12]) + ("…" if len(same) > 12 else "")
                if QMessageBox.question(
                        self, "Text of this spot",
                        f"OCR read {len(same)} other spot{'s' if len(same) > 1 else ''} in just the same way "
                        f"(“{e.get('ocr', '')[:50]}”, on image{'s' if len(same) > 1 else ''} {where}), in type "
                        "of the same size. Put this text there too?") != QMessageBox.Yes:
                    same = []
            same = jobs.fix_spot(self.book(), e, text, how, also=same)
            self.say(f"Saved the text of the spot on image {e['where']['image']}"
                     + (f" and of {len(same)} more read the same way" if same else "")
                     + "; those pages will be translated again." if same else
                     f"Saved the text of the spot on image {e['where']['image']}; that page will be "
                     "translated again.")
            self.show_rescan(self.book())

    def _word_done(self, e, ok: bool, said: str):
        b = self.book()
        row = self.rescan_table.currentRow()
        self.say(said if ok else "That page was read again since; the list was made anew.")
        self.show_rescan(b)
        if 0 <= row < len(self._rows):                # stay at the same place: the next word
            self.rescan_table.selectRow(row)

    def _ask_same(self, e, text: str, n: int) -> bool:
        """OCR read N more unclear words just like this one: the same answer for them?"""
        right = text == e.get("ocr")
        box = QMessageBox(QMessageBox.Question, "Unclear word",
                          f"OCR read “{e.get('ocr', '')}” the same way in {n} more place{'s' if n > 1 else ''}. "
                          + ("Mark them right too?" if right else f"Put “{text}” there too?"), parent=self)
        yes = box.addButton(f"{'Mark' if right else 'Fix'} {n} more like this", QMessageBox.YesRole)
        box.addButton("Only this one", QMessageBox.NoRole)
        box.exec()
        return box.clickedButton() is yes

    def _word_fix(self, e, text: str):
        """Set one unclear word; when OCR read other unclear words just the
        same way, offer the same answer for them."""
        b = self.book()
        text = " ".join(text.split())
        right = text == e.get("ocr")
        how = "right as read" if right else "typed"
        from .. import spots
        same = jobs.same_words(b, e)
        if same and not self._ask_same(e, text, len(same)):
            same = []
        plain = spots.plain_words(b)
        done, n = jobs.fix_words_like(b, e, text, how, same)
        more = f", and {n} more like it" if n else ""
        self._word_done(e, done, (f"“{e.get('ocr', '')}” is right as read{more}." if right else
                                  f"Saved “{text}” for “{e.get('ocr', '')}” on image {e['where']['image']}{more}; "
                                  f"{'those pages' if n else 'that page'} will be translated again.")
                        + spots.stopped_text(spots.plain_words(self.book()) - plain))

    def word_type(self, e):
        from .. import spots
        sugg = [s["text"] for s in spots.word_suggestions(self.book(), e)]
        label = (f"Image {e['where']['image']}" + (f", {e['where']['printed']}" if e['where'].get('printed') else "")
                 + ": type the boxed word as printed.")
        if sugg:
            text, ok = QInputDialog.getItem(self, "Unclear word", label + " Other readers' readings are in the list.",
                                            [e.get("ocr", "")] + sugg, 0, True)
        else:
            text, ok = QInputDialog.getText(self, "Unclear word", label, text=e.get("ocr", ""))
        if ok and text.strip():
            self._word_fix(e, text)

    def twin_ask(self, *_, ask=None):
        """A running head read two ways: both shown from the print, one
        answer for the whole book. ask(twin) stands in for the window (tests)."""
        from .. import heads
        e, b = self._entry(), self.book()
        if not e or e["action"] != "twin" or not b:
            return
        t = e["twin"]
        if t.get("kind") in ("whole", "signs", "double"):
            # a head in pieces, boxes of one sign, two heads in one box: (forms to mend, forms to leave)
            if ask is not None:
                got = ask(t)
            else:
                from .ask_dialogs import HeadWholeDialog
                dlg = HeadWholeDialog(b, t, self)
                got = dlg.answer if dlg.exec() else None
            if got is None:
                return
            r = heads.answer_forms(b, t, got[0], got[1])
            said = heads.said_forms(t, r, got[0])
            self.say("\u200e" + said)                   # a sentence that starts with a Hebrew head stays left to right
            self.show_rescan(self.book())
            undo = r.get("undo") or {}
            if undo.get("places"):
                n, pages = len(undo["places"]), len({p[0] for p in undo["places"]})
                self.offer_undo(f"{n} box{'' if n == 1 else 'es'} of one sign dropped from the running heads of "
                                f"{pages} page{'' if pages == 1 else 's'}.", lambda book: heads.said_undo(
                                    heads.undo_drop(book, undo)))
            elif undo.get("token"):
                self._offer_head_undo(said, undo["token"])
            return
        if ask is not None:
            got = ask(t)                             # the word, or (word, readings like it, readings apart)
        else:
            from .ask_dialogs import HeadTwinDialog
            dlg = HeadTwinDialog(b, t, self)
            got = (dlg.printed, dlg.like, dlg.apart) if dlg.exec() else None
        if got is None:
            return
        printed, like, apart = got if isinstance(got, tuple) else (got, [], [])
        if printed is None:
            return
        r = heads.answer(b, t, printed, like, apart)
        b = self.book()                              # the answer is in book.json now
        said = (heads.said(r, printed) if printed or len(t["words"]) > 1 else
                "Noted: they are other heads. Not asked again." + heads.said_rest(r))
        self.say("\u200e" + said)
        self.show_rescan(b)
        if (r.get("undo") or {}).get("token"):
            self._offer_head_undo(said, r["undo"]["token"])

    def _offer_head_undo(self, said: str, token: str):
        """After an answer on the running heads: what it did, with Undo (heads.undo_answer)."""
        from .. import heads
        self.offer_undo("Last answer: " + said.split(" No question on the running heads is left.")[0],
                        lambda book: heads.said_undo(heads.undo_answer(book, token)))

    def head_undo(self):
        """Undo the last answer on the running heads (the head questions' row; the last UNDO_KEEP are kept)."""
        from .. import heads
        b = self.book()
        if not b:
            return
        if self.thread is not None:
            self.say("Undo when the work running now has finished.")
            return
        self.offer_undo(None)
        self.say(heads.said_undo(heads.undo_answer(b)))
        self.show_rescan(self.book())

    def group_ask(self, *_, ask=None):
        """An unclear word read the same in several places: all shown
        together, one answer for the ticked ones. ask(row) stands in for
        the window (tests): (text, how, entries) or None."""
        from .. import spots
        e, b = self._entry(), self.book()
        if not e or not e.get("group") or not b:
            return
        if ask is not None:
            got = ask(e)
        else:
            from .ask_dialogs import WordGroupDialog
            sugg = spots.word_suggestions(b, e)
            dlg = WordGroupDialog(b, e, self, suggestion=sugg[0]["text"] if sugg else "")
            got = dlg.answer if dlg.exec() else None
        if not got:
            return
        text, how, entries = got
        from .ask_dialogs import GROUP_SHOWN
        plain = spots.plain_words(b)
        # a place shown and set aside: the word is not the same everywhere, so the offers go on
        n = jobs.fix_group(b, entries, text, how, teach=len(entries) >= min(len(e["group"]), GROUP_SHOWN))
        ocr = e.get("core") or e.get("ocr", "")
        self._word_done(e, bool(n), (f"“{ocr}” is right as read in {n} place{'' if n == 1 else 's'}."
                                     if how == "right as read" else
                                     f"Saved “{text}” for “{ocr}” in {n} place{'' if n == 1 else 's'}; "
                                     f"{'that page' if n == 1 else 'those pages'} will be translated again.")
                        + spots.stopped_text(spots.plain_words(self.book()) - plain))

    def word_use(self):
        """The first reading another reader gave for the word."""
        from .. import spots
        e = self._entry()
        sugg = spots.word_suggestions(self.book(), e) if e and e["action"] == "word" else []
        if sugg:
            self._word_fix(e, sugg[0]["text"])

    def word_ok(self):
        e = self._entry()
        if e and e["action"] == "word":
            self._word_fix(e, e.get("ocr", ""))

    def spot_type(self):
        e = self._entry()
        if not e:
            return
        if e["action"] == "word":
            self.word_type(e)
            return
        from .. import spots
        sugg = spots.suggestions_for(self.book(), e)
        if sugg:
            mine = "Type it myself…"
            items = [f"{s['text']}   ({s['by']})" for s in sugg] + [mine]
            pick, ok = QInputDialog.getItem(self, "Text of this spot", "Other readers read this spot as follows. "
                                            "Pick the right one (you can correct it next), or type it yourself:",
                                            items, 0, False)
            if not ok:
                return
            if pick != mine:
                self._ask_text(e, sugg[items.index(pick)]["text"], "picked")
                return
        self._ask_text(e, e.get("ocr", ""), "typed")

    def spot_photo(self):
        e = self._entry()
        if not e:
            return
        files = self._photos("Close-up photo of this spot", many=False)
        if not files:
            return
        try:
            files = jobs.photos_from(files, self.book().work)
            text = jobs.read_photo_text(files[0], self.book())
        except OSError as err:
            QMessageBox.warning(self, "Close-up photo", str(err))
            return
        if not text:
            QMessageBox.information(self, "Close-up photo", "No text could be read in that photo; type it "
                                    "instead, or try a sharper photo.")
        self._ask_text(e, text or e.get("ocr", ""), "photo")

    def spot_ai(self):
        b = self.book()
        if b:
            self._resolve_spots(b)

    def _resolve_spots(self, b, then=None):
        """Other readers try every unclear spot; only what they can't settle is left for the person."""
        from .. import spots
        self.st.apply_spot_env()

        def done(r):
            w = r.get("words") or {}
            said = []
            if r["settled"] or r["left"]:
                said.append(f"Unclear spots: {r['settled']} settled without asking you"
                            + (" (" + ", ".join(f"{spots.NAMES[k]} {v}" for k, v in r["by"].items()) + ")"
                               if r["by"] else "") + f"; {r['left']} left for you.")
            g = r.get("guessed", 0) + w.get("guessed", 0)
            if g:
                said.append(f"AI guesses: the AI model filled in {g} place{'' if g == 1 else 's'} no reader "
                            "could read, in {curly braces}.")
            if w.get("settled") or w.get("left"):
                said.append(f"Unclear words: {w['settled']} settled without asking you"
                            + (f" ({w['changed']} changed)" if w.get("changed") else "")
                            + f"; {w['left']} left for you.")
            q = r.get("quotes") or {}
            if q.get("changed"):
                said.append(f"Quote marks: {q['changed']} taken from the second reader.")
            if q.get("offered"):
                said.append(f"{q['offered']} word{'' if q['offered'] == 1 else 's'} this book writes with a quote "
                            "mark stand without one: listed with the unclear words.")
            h = (r.get("heads") or {}).get("changed", 0)
            if h:
                ht = (r.get("heads") or {}).get("translated", 0)
                said.append(f"Running heads: {h} mended from the second reader"
                            + (f" ({ht} on translated pages, which keep their translation)." if ht else "."))
            tw = len((r.get("twins") or {}).get("pages") or [])
            if tw:
                said.append(f"Running heads: {tw} more mended by your earlier answer.")
            if said or not then:
                self.say(" ".join(said) or "No unclear spots or words.")
            self.show_rescan(b)
            if then:
                then()
        self.start("Read unclear spots", spots.resolve, b, self.st.spot_chain, self.st.spot_reader,
                   then=done, progress="Second look", **self.st.spot_kwargs())

    def rescan_skip(self):
        e, b = self._entry(), self.book()
        if e:
            jobs.skip_rescan(b, e)
            self.show_rescan(b)

    def set_target(self, t):
        b = self.book()
        if b and t.strip():
            b.save_info(target=t.strip())

    def start(self, label: str, fn, *a, then=None, progress: str = "", **kw):
        """Run fn in the background. progress: for a job that reports its
        pages and can be stopped (it takes a progress callback), the word
        for the bar: "Reading", "Translating"."""
        if self.thread:
            return
        self.say(f"— {label}")
        self.bar.setRange(0, 0)
        self.progress_lbl.setText(progress + "…" if progress else "")
        self.b_stop.setVisible(bool(progress))
        self.b_stop.setEnabled(True)
        self.b_stop.setText("Stop")
        self.progress.show()
        self.thread = QThread()
        self.worker = Worker(fn, *a, **kw)
        if progress:
            self.worker.kw["progress"] = self.worker.report
            self.worker.progress.connect(self._progress)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.line.connect(self.say)

        self._job = (label, then)
        self._job_book = self.list.currentItem().data(Qt.UserRole) if self.list.currentItem() else None
        self._pace = [progress, None, 0, 0.0]  # word, pages done at the first report, pages done, time of the first
        self.worker.done.connect(self._finished)  # bound method of the window: runs in the UI thread
        self.thread.start()
        self.show_book()

    def _progress(self, done: int, total: int, note: str):
        pace = self._pace
        if pace[1] is None or done < pace[2]:  # the first report, or the count began again (a second reading)
            pace[1], pace[3] = done, time.monotonic()
        pace[2] = done
        if total > 0:
            self.bar.setRange(0, total)
            self.bar.setValue(done)
        if not self.worker.stop.is_set():
            self.progress_lbl.setText(jobs.progress_text(pace[0], done, total, time.monotonic() - pace[3], pace[1])
                                      + (f" ({note})" if note.startswith("waiting") else ""))

    def stop_job(self):
        """Stop: the job ends at its next page or request; what is finished is kept."""
        if self.thread is None or not self._pace[0]:
            return
        self.worker.stop.set()
        self.b_stop.setEnabled(False)
        self.b_stop.setText("Stopping…")
        self.progress_lbl.setText("Stopping after this page. What is finished is saved.")

    def closeEvent(self, e):
        """Closing during a job: ask, stop the job safely, then close."""
        if self.thread is None:
            e.accept()
            return
        e.ignore()
        if self._closing:
            return  # already asked: the window closes when the job has stopped
        label = self._job[0]
        can_stop = bool(self._pace[0])
        if QMessageBox.question(self, "DafLingo is still working", (
                f"“{label}” is still running.\n\nStop it and close? The pages finished so far are saved, and "
                "the same button goes on from there next time." if can_stop else
                f"“{label}” is still running and cannot be stopped half way.\n\nClose the window as soon as "
                "it has finished?")) != QMessageBox.Yes:
            return
        self._closing = True
        if can_stop:
            self.stop_job()
        else:
            self.progress_lbl.setText("The window closes when this has finished.")

    def _finished(self, result, err):
        label, then = self._job
        stopped = self.worker.stopped
        self.thread.quit()
        self.thread.wait()
        self.thread = None
        self.progress.hide()
        if self._closing:
            self.close()
            return
        if stopped and label == "Check the pages":
            self.say("■ Stopped. The page numbers read so far are kept: the check goes on from there "
                     "when DafLingo is opened again.")
            if getattr(self, "_job_book", None):
                self._not_checked.add(self._job_book)
        elif stopped:
            self.say("■ " + STOPPED)
        if err:
            self.say("✗ " + err)
            QMessageBox.warning(self, label, err)
        else:
            self.copy_after_job(label, getattr(self, "_job_book", None))
        self.refresh()
        if not err and not stopped and then:
            then(result)

    # --- names and terms ----------------------------------------------------------
    def open_conventions(self):
        b = self.book()
        if not b:
            return
        dlg = ConventionsDialog(b.title, jobs.book_conventions(b), self)
        if dlg.exec() == QDialog.Accepted:
            conv = jobs.set_conventions(b, dlg.chosen())
            self.say("Names and terms saved for this book"
                     + (" (pages already translated stay as they are)." if b.status()["translated"] else "."))
            return conv

    def open_style(self):
        b = self.book()
        if not b:
            return
        info = b.info
        dlg = StyleDialog(b.title, info.get("instructions") or "", info.get("instructions_default", True) is not False,
                          self.st.translation_instructions, self)
        if dlg.exec() == QDialog.Accepted:
            r = jobs.set_style_instructions(b, dlg.text.toPlainText(), dlg.use_default.isChecked())
            self.say(("Style instructions saved for this book" if r["sent"] else
                      "This book now has no style instructions")
                     + (" (pages already translated stay as they are)." if b.status()["translated"] else "."))

    # --- paragraphs to look at ------------------------------------------------------
    def show_flags(self, b):
        rows = jobs.flag_rows(b) if b and b.status()["translated"] else []
        self._flags = rows
        self.flags_table.setRowCount(0)
        if not rows:
            self.flags_box.hide()
            return
        self.flags_lbl.setText(f"<b>Paragraphs to look at ({len(rows)})</b>. Each translated paragraph is "
                               "checked against its original (length, numbers, references, this book's names "
                               "and terms). These still looked wrong after asking for them a second time.")
        self.flags_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for c, t in enumerate(jobs.flag_cells(r)):
                it = QTableWidgetItem(t)
                it.setToolTip(t)
                self.flags_table.setItem(i, c, it)
        self.flags_table.resizeRowsToContents()
        self.flags_box.show()
        self.flags_table.selectRow(0)

    def _flag(self) -> dict | None:
        i = self.flags_table.currentRow()
        return self._flags[i] if 0 <= i < len(self._flags) else None

    def flag_selected(self, *_):
        r = self._flag()
        busy = self.thread is not None
        self.b_flag_open.setEnabled(bool(r))
        self.b_flag_ok.setEnabled(bool(r) and not busy)
        self.b_flag_again.setEnabled(bool(r) and not busy)
        self.flag_text.setPlainText(f"Original: {r['source']}\n\nTranslation: {r['translation'] or '(none)'}"
                                    if r else "")

    def flag_open(self):
        r = self._flag()
        if r:
            self.open_learn(page=r["page"])

    def flag_dismiss(self):
        r, b = self._flag(), self.book()
        if r and b:
            jobs.dismiss_flag(b, r)
            self.show_flags(b)

    def flag_again(self):
        r, b = self._flag(), self.book()
        if not r or not b:
            return
        name = self.translator(b)
        if name in ("mcp", "manual"):
            QMessageBox.information(self, "Translate this page again", "This book is translated from the Claude "
                                    "or ChatGPT desktop app, or by hand, so a page cannot be asked for again "
                                    "from here. Open the page and correct it there, or choose an API translator "
                                    "for this book.")
            return
        try:
            kw = self.st.provider_kwargs(name)
        except Exception as e:
            QMessageBox.warning(self, "Translate", str(e))
            return

        def after(missing):
            self.say(f"Page {r['page']} was not translated again: its earlier translation is kept."
                     if r["page"] in missing else f"✓ Page {r['page']} translated again.")
        self.start(f"Translate page {r['page']} again", jobs.retranslate_page, b, r["page"], name,
                   then=after, progress="Translating", **kw)

    # --- actions --------------------------------------------------------------
    def import_dialog(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Import book", str(Path.home() / "Downloads"),
            "Books (*.zip *.pdf *.png *.jpg *.jpeg *.tif *.tiff *.webp);;All files (*)")
        if files:
            self.import_files([Path(f) for f in files])

    def import_folder_dialog(self):
        d = QFileDialog.getExistingDirectory(self, "Import a book folder, or a folder of book folders",
                                             str(Path.home()))
        if d:
            self.import_files([Path(d)])

    def import_files(self, files: list[Path]):
        """Several images: one book in filename order. Each folder or .zip: its own
        book. A folder of book folders: one book per sub-folder."""
        problems: list[str] = []

        def work():
            return [b.id for b in self.lib.import_any(files, errors=problems)]

        def then(ids):
            msg = f"Imported {len(ids)} book(s)."
            if problems:
                msg += f" Skipped {len(problems)}: " + "; ".join(problems)
                QMessageBox.warning(self, "Import", "These could not be imported:\n\n" + "\n".join(problems))
            self.say(msg)
            if ids:
                self.refresh(select=ids[-1])
        self.start("Import", work, then=then)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.import_files([Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()])

    def read_clicked(self, *_):
        """The Read button. A book whose pages were all (or partly) read before
        asks whether to read every page again; reading only adds pages not read
        yet otherwise, so pressing it again would seem to do nothing."""
        b = self.book()
        st = b.status() if b else {}
        if not st.get("extracted"):
            return self.do_read()
        new = max(0, st["pages"] - st["extracted"])
        box = QMessageBox(self)
        box.setWindowTitle("Read pages")
        box.setText(f"{st['extracted']} of {st['pages']} pages were read before."
                    + (f" {new} page{'' if new == 1 else 's'} not read yet." if new else ""))
        box.setInformativeText("Reading all pages again moves what was read and translated so far to an "
                               "“earlier-…” folder in the book's work folder (not deleted); the pages are "
                               "then translated again.")
        again = box.addButton("Read all pages again", QMessageBox.AcceptRole)
        only = box.addButton(f"Read only the {new} new page{'' if new == 1 else 's'}", QMessageBox.AcceptRole) \
            if new else None
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(only or again)
        box.exec()
        if box.clickedButton() is again:
            moved = jobs.set_aside_reading(b)
            if moved:
                self.say(f"Moved the earlier reading to {moved}.")
            self.do_read()
        elif only is not None and box.clickedButton() is only:
            self.do_read()

    def do_read(self, *_, then=None):
        problems = [p for p in jobs.check_setup(self.st.tesseract or None) if "Tesseract" in p]
        if problems:
            QMessageBox.warning(self, "Tesseract OCR", "\n".join(problems))
            return
        def after(result):
            b = self.book()
            if self.st.initial_reader and b and not getattr(after, "letters_done", False):
                after.letters_done = True
                self.start("AI reads decorated first letters", jobs.read_initials_with_ai, b,
                           self.st.initial_reader, then=lambda r: after(result), **self.st.initial_kwargs())
                return
            if self.st.ai_proofread and b and not getattr(after, "proof_done", False) and jobs.needs_proofread(b):
                after.proof_done = True
                self.start("AI proofreads the text", jobs.proofread_book, b, self.st.spot_reader,
                           then=lambda r: after(result), progress="Proofreading", **self.st.spot_kwargs())
                return
            rep = jobs.rescan_report(b) if b and self.st.spot_chain else {}
            quotes = bool(rep) and "heocr" in self.st.spot_chain and jobs.is_hebrew_letters(b)   # quote marks
            if rep and (any(e["action"] == "unclear" for e in rep["rescan"]) or rep.get("unclear_words") or quotes):
                self._resolve_spots(b, then=lambda: then and then(result))
            elif then:
                then(result)
        self.start("Read pages", jobs.extract_book, self.book(), then=after, progress="Reading")

    def do_translate(self, *_, then=None):
        b = self.book()
        name = self.translator(b)
        if name == "mcp":
            QMessageBox.information(self, "Translate from Claude or ChatGPT", (
                f"Open the Claude or ChatGPT desktop app and ask:\n\n“Translate the book “{b.title}” with "
                "Preserved Translations.”\n\nIt will fetch the pages' text from this library, translate "
                "them with your membership and save them here. Then click “Make translated PDF”.\n\n"
                "Set it up once under Settings → Claude / ChatGPT (MCP)."))
            return
        if not b.status()["extracted"]:
            QMessageBox.information(self, "Translate", "Read the pages first (step 1).")
            return
        try:
            kw = self.st.provider_kwargs(name)
        except Exception as e:
            QMessageBox.warning(self, "Translate", str(e))
            return

        def after(missing):
            if missing:
                self.say(f"{len(missing)} pages still have no translation.")
            if then:
                then(missing)
        self.start(f"Translate into {jobs.languages(b)[1]}", jobs.translate_book, b, name,
                   then=after, progress="" if name == "manual" else "Translating", **kw)

    def do_render(self, *_):
        self.start("Make translated PDF", jobs.render_book, self.book(),
                   then=lambda pdf: self.say(f"✓ Wrote {pdf}"))

    def do_rebuild(self, *_):
        self.start("Rebuild pages", jobs.rebuild_book, self.book(),
                   then=lambda paths: self.say("✓ Wrote " + ", ".join(str(p) for p in paths)))

    def do_all(self):
        if self.translator() == "mcp":
            self.do_read(then=lambda _: self.do_translate())
            return
        self.do_read(then=lambda _: self.do_translate(then=lambda _m: self.do_render()))

    def open_pdf(self):
        st = self.book().status()
        if st["pdf"]:
            QDesktopServices.openUrl(QUrl.fromLocalFile(st["pdf"]))

    def find_in_book(self):
        q = self.find.text().strip()
        if q:
            self.open_learn(find=q)

    def open_learn(self, *_, find: str = "", page: str = "", parent=None):
        """Learning mode: the original page, with the translation of a tapped
        word or selected phrase in a side panel (text-only model look-ups).
        find: a word or phrase to look for in the book's OCR text; page: the
        page to open at (a paragraph to look at). parent: the dialog it is
        opened from (a window opened under an open dialog must belong to
        it, or it takes no clicks until the dialog closes)."""
        old = getattr(self, "_learn", None)
        b = self.book()
        if parent is not None and old is not None and old.parent() is not parent:
            old.close()
            old = None
        if old is not None and old.isVisible() and old.book.work == b.work:
            old.raise_()
            old.activateWindow()
            if find:
                old.find_text(find)
            if page:
                old.pages.setCurrentIndex(max(0, old.pages.findData(page)))
            return old
        from .learn_view import LearnWindow
        name = self.translator(b)
        src, tgt = jobs.languages(b)

        def make_provider():
            from ..providers import get_provider
            kw = self.st.provider_kwargs(name)
            if name != "openai":
                kw["effort"] = "low"  # a word or phrase: quick answers
            return get_provider(name, **kw)
        factory = None if name in ("manual", "mcp") else make_provider
        self._learn = LearnWindow(b.work, b.title, src, tgt, factory, name, parent or self, find=find, library_book=b)
        if page:
            self._learn.pages.setCurrentIndex(max(0, self._learn.pages.findData(page)))
        self._learn.show()
        return self._learn

    def open_ask(self, *_):
        """Ask your books: a chat answered from the books' text (askbooks.py)."""
        old = getattr(self, "_ask", None)
        if old is not None and old.isVisible():
            old.raise_()
            old.activateWindow()
            return old
        from .ask_view import AskWindow

        def provider_for(b):
            name = self.translator(b) if b else self.st.backend
            if name in ("manual", "mcp", ""):
                return name, None

            def make():
                from ..providers import get_provider
                kw = self.st.provider_kwargs(name)
                if name != "openai":
                    kw["effort"] = "medium"
                return get_provider(name, **kw)
            return self._label(name), make

        def open_page(book_id, stem):
            self.refresh(select=book_id)
            self.open_learn(page=stem)
        b = self.book()
        self._ask = AskWindow(self.lib, provider_for, open_page, b.id if b else "", self)
        self._ask.show()
        return self._ask

    def make_website(self, *_):
        self.start("Make website", jobs.make_website, self.lib,
                   then=lambda page: QDesktopServices.openUrl(QUrl.fromLocalFile(str(page))))

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.book().root)))

    def delete_book(self):
        b = self.book()
        if QMessageBox.question(self, "Remove book", f"Remove “{b.title}” and all its files from the "
                                "library? This cannot be undone.") == QMessageBox.Yes:
            self.lib.delete(b.id)
            self.refresh()

    def open_settings(self):
        if SettingsDialog(self.st, self).exec():
            self.lib = Library(Path(self.st.library) if self.st.library else None)
            jobs.find_tesseract(self.st.tesseract or None)
            self.refresh()


def brand_logo(widget) -> QPixmap:
    """The DafLingo logo (Daf navy, Lingo teal; the light version on a dark theme), 48 px high."""
    from importlib import resources
    dark = widget.palette().window().color().lightness() < 128
    f = resources.files("preserved_translations").joinpath(
        "web", "daflingo-logo-dark.png" if dark else "daflingo-logo.png")
    pm = QPixmap(str(f))
    if pm.isNull():
        return pm
    pm.setDevicePixelRatio(2.0)  # the file is drawn at twice the size, for sharp high-DPI screens
    return pm


def app_icon() -> QIcon:
    """The DafLingo icon, in every size we ship (web/icons)."""
    from importlib import resources
    icon = QIcon()
    d = resources.files("preserved_translations").joinpath("web", "icons")
    for size in (16, 24, 32, 48, 64, 128, 256, 512):
        f = d.joinpath(f"icon-{size}.png")
        if f.is_file():
            icon.addFile(str(f))
    return icon


def run():
    from ..native import load_fribidi
    load_fribidi()
    if sys.platform == "win32":  # our own taskbar icon, not python's, when run from source
        with contextlib.suppress(Exception):
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DafLingo.Desktop")
    app = QApplication(sys.argv)
    app.setApplicationName("Preserved Translations")  # keeps the settings and library where they are
    app.setApplicationDisplayName("DafLingo")
    app.setWindowIcon(app_icon())
    w = Main()
    w.show()
    for a in sys.argv[1:]:  # files opened with the app (e.g. a .zip double-clicked)
        if os.path.exists(a):
            w.import_files([Path(a)])
    sys.exit(app.exec())
