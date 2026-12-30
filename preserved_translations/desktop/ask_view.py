"""Ask your books: a chat about what the library's books say, answered by the
AI the person connected, from the books' own text, with links to the pages.
The search runs on this computer (askbooks.py); only the question and the
passages found go to the AI, as text."""
from __future__ import annotations

import html
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QMainWindow, QPlainTextEdit, QPushButton,
                               QTextBrowser, QVBoxLayout, QWidget)

from .. import askbooks, jobs


class _Signals(QObject):
    done = Signal(str, object, str)   # scope, Answer, error


class AskWindow(QMainWindow):
    """lib: the Library. provider_for(book or None) -> (backend name, factory or None).
    open_page(book_id, stem): show a cited page."""

    def __init__(self, lib, provider_for, open_page, book_id: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ask your books")
        self.resize(900, 760)
        self.lib, self.provider_for, self.open_page = lib, provider_for, open_page
        self.chats = askbooks.load_chats(lib.root)
        self.busy = False
        self.sig = _Signals()
        self.sig.done.connect(self._done)

        top = QHBoxLayout()
        self.scope = QComboBox()
        self.scope.addItem("All books", "")
        for b in lib.books():
            self.scope.addItem(b.title, b.id)
        if book_id:
            self.scope.setCurrentIndex(max(0, self.scope.findData(book_id)))
        self.scope.currentIndexChanged.connect(self.show_chat)
        new = QPushButton("New chat")
        new.setToolTip("Forget this conversation (for the books chosen) and start again.")
        new.clicked.connect(self.new_chat)
        top.addWidget(QLabel("Ask about"))
        top.addWidget(self.scope, 1)
        top.addWidget(new)

        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self.link)
        self.q = QPlainTextEdit()
        self.q.setPlaceholderText("Ask a question about what your books say… (Ctrl+Enter to ask)")
        self.q.setMaximumHeight(90)
        self.q.installEventFilter(self)
        self.b_ask = QPushButton("Ask")
        self.b_ask.clicked.connect(self.ask)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color: #666")
        row = QHBoxLayout()
        row.addWidget(self.q, 1)
        row.addWidget(self.b_ask)

        central = QWidget()
        v = QVBoxLayout(central)
        v.addLayout(top)
        v.addWidget(self.view, 1)
        v.addLayout(row)
        v.addWidget(self.status)
        self.setCentralWidget(central)
        self.show_chat()

    # --- state -------------------------------------------------------------
    def key(self) -> str:
        return self.scope.currentData() or ""

    def books(self):
        k = self.key()
        return [self.lib.get(k)] if k else self.lib.books()

    def eventFilter(self, obj, e):
        if obj is self.q and e.type() == e.Type.KeyPress and e.key() in (Qt.Key_Return, Qt.Key_Enter) \
                and e.modifiers() & (Qt.ControlModifier | Qt.MetaModifier):
            self.ask()
            return True
        return super().eventFilter(obj, e)

    def backend(self):
        k = self.key()
        return self.provider_for(self.lib.get(k) if k else None)

    def show_chat(self, *_):
        name, factory = self.backend()
        chat = self.chats.get(self.key(), [])
        parts = []
        if not chat:
            parts.append("<p style='color:#555'>Ask anything about what these books say: where a subject comes up, "
                         "what the author says about it, a summary of a chapter. The answer comes from the books' "
                         "own text, and every point links to its page.<br><br>"
                         "The pages are searched on this computer; only your question and the passages found are "
                         "sent to your AI, as text.</p>")
        for i, a in enumerate(chat):
            parts.append(f"<p><b>{html.escape(a.question)}</b></p>{askbooks.answer_html(a, i)}<hr>")
        self.view.setHtml("".join(parts))
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())
        if factory is None:
            self.status.setText("To ask, connect an AI in Settings (your own API key, or a local model). "
                                "In Claude or ChatGPT's desktop app, the search_books tool does the same.")
        elif not self.busy:
            self.status.setText(f"Answers come from {name}.")
        self.b_ask.setEnabled(factory is not None and not self.busy)

    # --- asking ------------------------------------------------------------
    def ask(self):
        text = self.q.toPlainText().strip()
        name, factory = self.backend()
        if not text or factory is None or self.busy:
            return
        key, books, chat = self.key(), self.books(), list(self.chats.get(self.key(), []))
        self.busy = True
        self.b_ask.setEnabled(False)
        self.status.setText("Searching the books and asking…")

        def work():
            try:
                idx = [askbooks.book_index(b, *jobs.languages(b)) for b in books]
                self.sig.done.emit(key, askbooks.ask(factory(), idx, text, chat), "")
            except Exception as e:  # shown under the chat
                from ..errors import explain
                self.sig.done.emit(key, None, explain(e))
        threading.Thread(target=work, daemon=True).start()

    def _done(self, key: str, ans, err: str):
        self.busy = False
        if ans is not None:
            self.chats.setdefault(key, []).append(ans)
            askbooks.save_chats(self.lib.root, self.chats)
            if key == self.key():
                self.q.clear()
        self.show_chat()
        if err:
            self.status.setText(f"Could not answer: {err}")

    def new_chat(self):
        self.chats.pop(self.key(), None)
        askbooks.save_chats(self.lib.root, self.chats)
        self.show_chat()

    def link(self, url):
        s = url.toString()
        if not s.startswith("ask:"):
            return
        try:
            turn, n = (int(x) for x in s[4:].split(":"))
            if n < 1:
                return
            p = self.chats.get(self.key(), [])[turn].sources[n - 1]
        except (ValueError, IndexError):
            return
        self.open_page(p.book_id, p.stem)
