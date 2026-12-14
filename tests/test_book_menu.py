"""The window's Book menu: back up a book, bring a backup back, the word
list (offscreen Qt; skipped where Qt cannot start)."""
import json

from preserved_translations import backup, terms

from .test_app_window import shot, wait_for, window  # noqa: F401 - the window fixture


def test_menu_backup_and_bring_back(window, tmp_path):  # noqa: F811
    w = window
    b = w.book()
    names = [a.text() for a in w.menuBar().actions()[0].menu().actions() if a.text()]
    assert names == ["Back up this book…", "Bring back a backup…", "Show automatic copies",
                     "Names and terms…", "Word list…", "Make facing edition"]
    terms.set_term(b, "משה", "Moshe")
    w.backup_to(tmp_path / "kept", pictures=False)          # a name without .zip gets the ending
    assert wait_for(w.qapp, lambda: w.thread is None)
    zp = tmp_path / "kept.daflingo.zip"
    assert backup.is_backup(zp) and "Backup saved" in w.log.toPlainText()
    assert backup.existing(w.lib, zp).id == b.id
    # work done after the backup, then the backup is put back in the book's place
    terms.set_term(b, "משה", "Moses")
    w.restore_from(zp, "replace")
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert terms.list_terms(b)[0]["target"] == "Moshe"
    assert "Replaced" in w.log.toPlainText() and "The book as it was" in w.log.toPlainText()
    assert len(w.lib.books()) == 1
    # without a choice a book in the library is left alone, and the person is told
    terms.set_term(b, "משה", "Moses")
    w.restore_from(zp)
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert terms.list_terms(b)[0]["target"] == "Moses" and any("already in the library" in str(s) for s in w.said)
    w.restore_from(zp, "copy")
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert len(w.lib.books()) == 2 and w.book().title.endswith("(copy)")


def test_copy_after_a_long_job(window):  # noqa: F811
    w = window
    b = w.book()
    assert w.copy_after_job("Make website", b.id) is None
    t = w.copy_after_job("Translate into English", b.id)
    t.join(20)
    copies = backup.auto_copies(b)
    assert len(copies) == 1 and not backup.read_manifest(copies[0])["pictures"]


def test_word_list(window, tmp_path, monkeypatch):  # noqa: F811
    from preserved_translations.desktop import book_menu as M
    w = window
    b = w.book()
    (b.work / "glossary.json").write_text(json.dumps({"terms": [
        {"source": "רמב״ם", "target": "Rambam", "note": "", "first": "p001"},
        {"source": "בית המקדש", "target": "the Temple", "note": "", "first": "p002"}]}, ensure_ascii=False), "utf-8")
    dlg = M.WordListDialog(b.title, terms.list_terms(b), True, w)
    assert dlg.table.rowCount() == 2 and dlg.count.text() == "2 words"
    dlg.filter.setText("temple")
    assert dlg.table.isRowHidden(0) and not dlg.table.isRowHidden(1)
    dlg.filter.clear()
    dlg.show()
    w.qapp.processEvents()
    shot(dlg, "word-list", tmp_path)
    dlg.close()

    def edit(self):  # change one, remove one, add one (and an empty line, which is dropped)
        self.table.item(1, 1).setText("the Beit HaMikdash")
        self.table.selectRow(0)
        self.remove_rows()
        self.add_row()
        i = self.table.rowCount() - 1
        self.table.item(i, 0).setText("משה רבינו")
        self.table.item(i, 1).setText("Moshe Rabbeinu")
        self.add_row()
        return M.QDialog.Accepted
    monkeypatch.setattr(M.WordListDialog, "exec", edit)
    assert w.open_word_list() == {"added": 1, "changed": 1, "removed": 1}
    got = terms.list_terms(b)
    assert [(t["source"], t["target"]) for t in got] == [("בית המקדש", "the Beit HaMikdash"),
                                                         ("משה רבינו", "Moshe Rabbeinu")]
    assert got[0]["first"] == "p002" and "Word list saved: 1 added, 1 changed, 1 removed" in w.log.toPlainText()
    # the translator is given the person's wording on the next request
    from preserved_translations.translate import relevant_terms
    assert relevant_terms(got, "ויבא משה רבינו אל בית המקדש")[0]["target"] in ("the Beit HaMikdash", "Moshe Rabbeinu")


def test_terms_set_and_remove(window):  # noqa: F811
    b = window.book()
    assert terms.set_term(b, " שבת ", "Shabbat") == "added"
    assert terms.set_term(b, "שבת", "Shabbos", "Ashkenazi") == "changed"
    assert [(t["target"], t["note"]) for t in terms.list_terms(b)] == [("Shabbos", "Ashkenazi")]
    assert terms.remove_term(b, "שבת") and not terms.remove_term(b, "שבת") and terms.list_terms(b) == []
