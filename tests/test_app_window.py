"""The desktop window's "Names and terms", progress bar with Stop, closing
during a job, and "Paragraphs to look at" (offscreen Qt; skipped where Qt
cannot start). Set DAFLINGO_UI_SHOTS to a folder to keep pictures of them."""
import json
import os
import time
from pathlib import Path

import pytest

from preserved_translations import jobs
from preserved_translations import translate as T
from preserved_translations.check import load_flags
from preserved_translations.prompt import DEFAULT_CONVENTIONS
from tests.test_translate_chunks import Fake, make_work, para


def shot(widget, name: str, tmp_path) -> Path:
    d = Path(os.environ.get("DAFLINGO_UI_SHOTS") or tmp_path)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"ui-{name}.png"
    assert widget.grab().save(str(p))
    return p


def wait_for(app, done, seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if done():
            app.processEvents()
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def window(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError as e:  # no GL libraries on this machine
        pytest.skip(str(e))
    from preserved_translations.desktop import app as A
    from preserved_translations.desktop import settings as S
    qapp = QApplication.instance() or QApplication([])
    lib = tmp_path / "library"
    root = lib / "test-book"
    make_work(root / "work", [[para(1, 300)], [para(i, 300) for i in range(1, 4)], [para(4, 300)]])
    (root / "work" / "book.json").write_text(json.dumps({"title": "t", "conventions": dict(DEFAULT_CONVENTIONS)}),
                                             encoding="utf-8")
    (root / "work" / "rescan.json").write_text(json.dumps({"rescan": []}), encoding="utf-8")
    (root / "book.json").write_text(json.dumps({"title": "Sefer for the test", "language": "he"}), encoding="utf-8")
    conf = tmp_path / "conf"
    conf.mkdir()
    (conf / "settings.json").write_text(json.dumps({"library": str(lib), "backend": "openai"}), encoding="utf-8")
    monkeypatch.setattr(S, "config_dir", lambda: conf)
    monkeypatch.setattr(S.Settings, "api_key", staticmethod(lambda name: ""))
    monkeypatch.setattr(S.Settings, "provider_kwargs", lambda self, name: {})
    monkeypatch.setattr(jobs, "check_setup", lambda *a, **k: [])
    monkeypatch.setattr(jobs, "translate_options", lambda book: {"style": "general"})
    fake = Fake(words={"פסקה 2": "and God spoke in Mitzrayim"})
    monkeypatch.setattr(T, "get_provider", lambda name, **k: fake)
    said = []
    for kind in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, kind, lambda *a, **k: said.append(a[1:]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: said.append(a[1:]) or QMessageBox.Yes)
    w = A.Main()
    w.resize(1100, 760)
    w.show()
    qapp.processEvents()
    w.fake, w.said, w.qapp, w.module = fake, said, qapp, A
    yield w
    if w.thread is not None:
        w.worker.stop.set()
        wait_for(qapp, lambda: w.thread is None)
    w._closing = False
    w.close()


def test_names_and_terms(window, tmp_path, monkeypatch):
    w, A = window, window.module
    b = w.book()
    assert w.b_conv.isEnabled() and "Moshe or Moses" in w.b_conv.toolTip()
    dlg = A.ConventionsDialog(b.title, jobs.book_conventions(b), w)
    assert list(dlg.boxes) == ["divine_name", "names", "places", "terms", "pronunciation", "references",
                               "supplied_words"]
    assert [bx.currentData() for bx in dlg.boxes.values()] == list(DEFAULT_CONVENTIONS.values())
    assert dlg.chosen() == DEFAULT_CONVENTIONS
    dlg.show()
    w.qapp.processEvents()
    shot(dlg, "names-and-terms", tmp_path)
    dlg.close()

    def pick(self):  # the person picks G-d and Hebrew place names, and saves
        self.boxes["divine_name"].setCurrentIndex(self.boxes["divine_name"].findData("g-d"))
        self.boxes["places"].setCurrentIndex(self.boxes["places"].findData("hebrew"))
        return A.QDialog.Accepted
    monkeypatch.setattr(A.ConventionsDialog, "exec", pick)
    w.open_conventions()
    conv = json.loads((b.work / "book.json").read_text(encoding="utf-8"))["conventions"]
    assert conv == dict(DEFAULT_CONVENTIONS, divine_name="g-d", places="hebrew")
    assert "Names and terms saved" in w.log.toPlainText()
    # a sentence of the person's own in book.json is shown and kept; "no rule" takes a key out
    own = dict(conv, terms="Chassidic terms stay in Hebrew with a gloss the first time", house="Rebbe, not Rabbi")
    dlg = A.ConventionsDialog(b.title, own, w)
    assert dlg.boxes["terms"].currentText().startswith("Your own wording: Chassidic terms")
    assert dlg.chosen() == own
    dlg.boxes["references"].setCurrentIndex(dlg.boxes["references"].findData(""))
    assert "references" not in jobs.set_conventions(b, dlg.chosen())
    # the shiurim type has its own house style: the button is off and says why
    b.save_info(style="shiurim")
    w.show_book()
    assert not w.b_conv.isEnabled() and "Shiurim" in w.b_conv.toolTip()


def test_progress_bar_stop_and_going_on(window, tmp_path):
    w = window
    assert not w.progress.isVisible()
    w.do_translate()
    assert w.thread is not None and w.progress.isVisible() and w.b_stop.isVisible()
    assert not w.b_tr.isEnabled() and not w.b_conv.isEnabled()
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert not w.progress.isVisible() and w.b_tr.isEnabled()
    assert w.book().status()["translated"] == 3 and not w.said
    # a slow job: the bar counts pages, Stop ends it at the next page and nothing after it runs
    seen, after = [], []

    def slow(progress=None):
        for i in range(200):
            progress(i, 200, f"page_{i:03d}")
            seen.append(i)
            time.sleep(0.02)
    w.start("Read pages", slow, then=after.append, progress="Reading")
    assert wait_for(w.qapp, lambda: w.bar.maximum() == 200 and w.bar.value() >= 3)
    assert w.progress_lbl.text().startswith("Reading: page ") and " of 200" in w.progress_lbl.text()
    shot(w, "progress-and-stop", tmp_path)
    w.b_stop.click()
    assert not w.b_stop.isEnabled() and "Stopping" in w.progress_lbl.text()
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert len(seen) < 200 and after == [] and not w.said          # no error box: stopping is not an error
    assert "Stopped. What was finished is saved" in w.log.toPlainText()
    assert not w.progress.isVisible() and w.b_read.isEnabled()
    # a job that reports no pages has no Stop button
    w.start("Make website", lambda: time.sleep(0.05))
    assert w.progress.isVisible() and not w.b_stop.isVisible()
    assert wait_for(w.qapp, lambda: w.thread is None)


def test_closing_during_a_job_asks_stops_and_then_closes(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    w = window
    seen = []

    def slow(progress=None):
        for i in range(500):
            progress(i, 500, "")
            seen.append(i)
            time.sleep(0.02)
    w.start("Read pages", slow, progress="Reading")
    assert wait_for(w.qapp, lambda: len(seen) >= 2)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: w.said.append(a[1:]) or QMessageBox.No)
    w.close()
    assert w.isVisible() and w.thread is not None and not w.worker.stop.is_set()   # "No": it goes on
    assert "Stop it and close?" in w.said[-1][1]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: w.said.append(a[1:]) or QMessageBox.Yes)
    w.close()
    assert w.isVisible() and w.worker.stop.is_set()                 # still open until the job has stopped
    asked = len(w.said)
    w.close()
    assert len(w.said) == asked                                     # not asked twice
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert not w.isVisible() and len(seen) < 500


def test_paragraphs_to_look_at(window, tmp_path):
    w = window
    assert not w.flags_box.isVisible()
    w.do_translate()
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert w.flags_box.isVisible() and w.flags_table.rowCount() == 1
    cells = [w.flags_table.item(0, c).text() for c in range(3)]
    assert cells[0] == "2 of 3 (page_002)" and cells[1].startswith("2: פסקה 2")
    assert "Writes 'God'" in cells[2] and "Names of places" in cells[2]
    assert "Paragraphs to look at (1)" in w.flags_lbl.text()
    assert "God spoke in Mitzrayim" in w.flag_text.toPlainText()
    shot(w, "paragraphs-to-look-at", tmp_path)
    # open the page
    w.b_flag_open.click()
    assert w._learn.stem == "page_002"
    w._learn.close()
    # translate the page again: one request, this time as the book writes; the list empties
    w.fake.words.clear()
    calls = len(w.fake.calls)
    w.b_flag_again.click()
    assert w.thread is not None and w.b_stop.isVisible()
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert len(w.fake.calls) == calls + 1 and load_flags(w.book().work) == {}, w.log.toPlainText()[-3000:]
    assert not w.flags_box.isVisible() and "Page page_002 translated again" in w.log.toPlainText()
    assert w.book().status()["translated"] == 3


def test_take_a_paragraph_off_the_list(window):
    w = window
    w.do_translate()
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert w.flags_table.rowCount() == 1
    w.b_flag_ok.click()
    assert load_flags(w.book().work) == {} and not w.flags_box.isVisible()
    # by hand or from the chat app: a page cannot be asked for again from here, and the window says so
    w.book().save_info(backend="manual")
    w._flags = [{"page": "page_002", "para": "p2"}]
    w.flags_table.setRowCount(1)
    w.flags_table.selectRow(0)
    w.flag_again()
    assert w.thread is None and "cannot be asked for again" in w.said[-1][1]


def test_read_button_offers_to_read_every_page_again(window, monkeypatch):
    """Pressing Read on a book read before asks: read every page again (the
    earlier reading set aside) or only pages not read yet. It used to read
    only new pages, so on a fully read book it seemed to skip them all."""
    from PySide6.QtWidgets import QMessageBox
    w, A = window, window.module
    b = w.book()
    reads = []
    monkeypatch.setattr(A.Main, "do_read", lambda self, *a, **k: reads.append(sorted(
        p.name for p in (b.work / "layout").glob("*.json")) if (b.work / "layout").is_dir() else []))
    pick = {}
    shown = []

    def exec_(box):
        shown.append([bt.text() for bt in box.buttons()])
        box._clicked = next(bt for bt in box.buttons() if pick["text"] in bt.text())
        return 0
    monkeypatch.setattr(QMessageBox, "exec", exec_)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: box._clicked)
    before = sorted(p.name for p in (b.work / "layout").glob("*.json"))
    assert before
    pick["text"] = "Cancel"
    w.read_clicked()
    assert reads == [] and not any(" new page" in t for t in shown[-1])     # every page read: no "new" choice
    pick["text"] = "Read all pages again"
    w.read_clicked()
    assert reads == [[]]                                   # nothing left to skip: every page is read
    assert list(b.work.glob("earlier-*/layout/*.json"))    # the earlier reading kept, not deleted


def test_other_language_pickers(window, monkeypatch):
    """Two "also" pickers next to "Written in": Auto shows what was found
    while the main language is Auto; picking the main language by hand
    leaves only the languages picked."""
    from PySide6.QtWidgets import QMessageBox
    w = window
    b = w.book()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    b.save_info(script="auto", script_detected="hebrew", also_detected=["yiddish"], also=["auto", "auto"])
    w.fill_script()
    w.fill_also()
    assert w.also_boxes[0].itemText(0) == "Auto: Yiddish" and w.also_boxes[1].itemText(0) == "Auto: none found"
    w.also_boxes[1].setCurrentIndex(w.also_boxes[1].findData("latin"))
    assert b.info["also"] == ["auto", "latin"]
    from preserved_translations import jobs
    assert jobs.also_languages(b) == ["Latin", "Yiddish"]
    w.script.setCurrentIndex(w.script.findData("hebrew"))
    assert jobs.also_languages(b) == ["Latin"]
    assert w.also_boxes[0].itemText(0).startswith("None (found: Yiddish")


def test_ask_your_books_button(window):
    w = window
    assert w.b_ask.isEnabled() and "NotebookLM" in w.b_ask.toolTip()
    ask = w.open_ask()
    assert ask.isVisible() and ask.key() == w.book().id and ask.b_ask.isEnabled()
    assert "ChatGPT models" in ask.status.text()
    assert w.open_ask() is ask       # one window
    ask.open_page("test-book", "page_002")
    assert w._learn.pages.currentData() == "page_002"
    w._learn.close()
    ask.close()
