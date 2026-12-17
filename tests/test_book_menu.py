"""The window's Book menu: back up a book, bring a backup back, the word
list (offscreen Qt; skipped where Qt cannot start)."""
import json
import sys

from preserved_translations import backup, terms

from .test_app_window import shot, wait_for, window  # noqa: F401 - the window fixture


def test_menu_backup_and_bring_back(window, tmp_path):  # noqa: F811
    w = window
    b = w.book()
    names = [a.text() for a in w.menuBar().actions()[0].menu().actions() if a.text()]
    assert names == ["Back up this book…", "Bring back a backup…", "Show automatic copies",
                     "Names and terms…", "Word list…", "Readers' record…", "Find the page pictures…", "Update this book…",
                     "Proofread with AI (text only)…", "Make facing edition"]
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


def _translated_with_a_word_written_two_ways(b):
    """Five translated paragraphs that all have פסקה: the list says
    "paragraph"; one keeps it, three say "section" (which the translator
    proposed three times), one says neither."""
    tr = {"page_001": {"p1": "The first paragraph says this."},
          "page_002": {"p1": "This section goes on.", "p2": "A passage of text.", "p3": "Another section here."},
          "page_003": {"p1": "The last section ends."}}
    (b.work / "translations").mkdir(exist_ok=True)
    for stem, paras in tr.items():
        (b.work / "translations" / f"{stem}.paras.json").write_text(json.dumps(paras), "utf-8")
        (b.work / "translations" / f"{stem}.json").write_text(
            json.dumps({"s" + k[1:]: v for k, v in paras.items()}), "utf-8")
    (b.work / "glossary.json").write_text(json.dumps({"terms": [
        {"source": "פסקה", "target": "paragraph", "note": "", "first": "page_001",
         "variants": {"section": {"n": 3, "first": "page_002", "last": "page_003"}}},
        {"source": "מילה", "target": "word", "note": "", "first": "page_001"}]}, ensure_ascii=False), "utf-8")
    terms.refresh(b)


def test_word_list_shows_uses_and_offers_the_other_wording(window, tmp_path, monkeypatch):  # noqa: F811
    from preserved_translations.desktop import book_menu as M
    w = window
    b = w.book()
    _translated_with_a_word_written_two_ways(b)
    look = terms.suggestions(b)
    assert look[0]["cost"] == {"paragraphs": 5, "in_place": 1, "again": 1, "pages": 1}
    dlg = M.WordListDialog(b.title, terms.list_with_usage(b), True, w, look=look)
    assert not dlg.table.isColumnHidden(3) and dlg.table.item(0, 3).text() == "⚠ 1 of 5"
    assert dlg.table.item(0, 4).text() == "section (3)" and dlg.table.item(1, 3).text() == "0 of 5"
    assert dlg.only_look.text() == "Only words to look at (1)"
    dlg.only_look.setChecked(True)
    assert not dlg.table.isRowHidden(0) and dlg.table.isRowHidden(1)
    dlg.show()
    dlg.table.selectRow(0)
    w.qapp.processEvents()
    said = dlg.look_lbl.text()
    assert "also wrote this as “section” (3 times)" in said and "4 of the 5 paragraphs" in said
    assert "replaced at once in 1 paragraph, 1 to translate again (about 1 request)" in said
    assert dlg.b_use.text() == "Use “section”" and not dlg.b_use.isHidden()
    shot(dlg, "word-list-look", tmp_path)
    dlg.use_suggestion()
    assert dlg.rows()[0] == {"source": "פסקה", "target": "section", "note": ""} and dlg.b_use.isHidden()
    dlg.close()

    # saved from the window: replaced in place, and only the paragraph left is offered to the translator
    def edit(self):
        self.table.selectRow(0)
        self.use_suggestion()
        return M.QDialog.Accepted
    monkeypatch.setattr(M.WordListDialog, "exec", edit)
    offered = []
    monkeypatch.setattr(type(w), "offer_retranslate", lambda self, book, paras: offered.append(paras))
    assert w.open_word_list() == {"added": 0, "changed": 1, "removed": 0}
    assert "The new wording was put in 1 place." in w.log.toPlainText()
    assert offered == [[{"page": "page_002", "para": "p2"}]]
    now = json.loads((b.work / "translations" / "page_001.paras.json").read_text("utf-8"))
    assert now["p1"] == "The first section says this."
    t = terms.list_terms(b)[0]
    assert t["target"] == "section" and t["by"] == "person" and "variants" not in t


def test_changed_word_translates_only_its_paragraphs_again(window, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QMessageBox
    w = window
    b = w.book()
    _translated_with_a_word_written_two_ways(b)
    res = terms.change_term(b, "פסקה", "section")
    clicked = []

    def run(box):                                   # the person presses "Translate 1 again"
        btn = next(x for x in box.buttons() if x.text().startswith("Translate"))
        clicked.append((box.text(), btn.text()))
        box.clickedButton = lambda: btn
        return 0
    monkeypatch.setattr(QMessageBox, "exec", run)
    assert w.offer_retranslate(b, res["to_translate_again"]) is True
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert clicked[0][1] == "Translate 1 again" and "1 paragraph on 1 page still has the old wording" in clicked[0][0]
    asked = [[p["id"] for p in req["paragraphs"]] for _, req in w.fake.calls]
    # only that paragraph went to the model (twice: the made-up model leaves the word out, so it is asked once more)
    assert asked and all(a == ["p2"] for a in asked)
    assert "1 paragraph translated again" in w.log.toPlainText()
    assert json.loads((b.work / "translations" / "page_002.paras.json").read_text("utf-8"))["p1"] == "This section goes on."


def test_readers_record_window(window, tmp_path, monkeypatch):  # noqa: F811
    from preserved_translations import gold
    from preserved_translations.desktop import book_menu as M
    w = window
    b = w.book()
    dlg = M.ReadersDialog(b, w)
    assert "No record yet" in dlg.lines.text() and not dlg.b_check.isEnabled()
    dlg.close()
    notes = [{"kind": "word", "key": "p001", "seg": "s1", "line_bbox": [0, 50 * i, 900, 50 * i + 40], "x0": 10,
              "x1": 90, "old": f"wosd{i}", "new": f"word{i}", "how": "typed",
              "readings": [["heocr", f"word{i}" if i else "ward", True]]} for i in range(6)]
    (b.work / "rescan").mkdir(exist_ok=True)
    (b.work / "rescan" / "history.jsonl").write_text("".join(json.dumps(n) + "\n" for n in notes), "utf-8")
    dlg = M.ReadersDialog(b, w)
    assert "Second reader right 83% in this book (5 of 6 words you answered)." in dlg.lines.text()
    dlg.show()
    w.qapp.processEvents()
    shot(dlg, "readers-record", tmp_path)
    # the check: each sampled word is asked about; what the person says is noted
    rows = [{"ocr": "entered", "was": "enlered"}, {"ocr": "tbe", "was": "tbe"}, {"ocr": "x", "was": "x"}]
    monkeypatch.setattr(gold, "sample", lambda book, n=10: rows)
    answers = iter(["", "the", None])
    monkeypatch.setattr(M.ReadersDialog, "ask", lambda self, e: next(answers))
    got = []
    monkeypatch.setattr(gold, "check_settled", lambda book, e, text=None: got.append((e["ocr"], text)) or True)
    dlg.check()
    assert got == [("entered", None), ("tbe", "the")] and dlg.checked == (2, 1)
    dlg.close()


def test_update_offered_once_and_run_from_the_menu(window, monkeypatch):  # noqa: F811
    from preserved_translations import jobs, update

    from .test_update import NEW, OLD, as_read_by_engine, text_of, translated
    w = window
    b = w.book()
    # a book with nothing to update: looked at off the window's thread, no offer
    assert wait_for(w.qapp, lambda: not update.stale(b)) and w.update_row.isHidden()
    # the same book as an older engine left it: one abbreviation read with a maqaf, on a translated page
    lp = b.work / "layout" / "page_001.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    lay["segments"][0]["text"] = OLD
    lp.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    as_read_by_engine(b.work)
    translated(b.work, "page_001")
    w.show_book()
    w.qapp.processEvents()
    assert not update.stale(b) and w.update_row.isHidden()     # looked at once per engine version, not after every change
    b.save_info(update_check=None)                             # as when a newer engine is installed
    w.show_book()
    assert wait_for(w.qapp, lambda: not w.update_row.isHidden())
    assert w.update_lbl.text() == ("This book was read by an older version. 3 pages can be updated without "
                                   "reading again.")
    assert [x.text() for x in (w.b_update, w.b_update_no)] == ["See what changes…", "Not now"]
    shot(w, "update-offer", w.lib.root.parent)
    # Not now: not offered again, the menu still has it
    w.b_update_no.click()
    w.show_book()
    w.qapp.processEvents()
    assert w.update_row.isHidden() and update.offer(b) is None
    w._menu_state()
    assert w.a_update.isEnabled()
    # the menu: the summary first; "Not now" changes nothing
    seen = []
    w.update_book(ask=lambda rep: seen.append(rep["lines"]) or False)
    assert wait_for(w.qapp, lambda: w.thread is None and seen)
    assert text_of(b, "page_001") == OLD and seen[0][0].startswith("3 pages of 3 can be updated.")
    # "Update": done, the changed paragraph is listed and offered to be translated again alone
    offered = []
    monkeypatch.setattr(w, "offer_retranslate", lambda book, paras, **kw: offered.append((paras, kw)))
    w.update_book(ask=lambda rep: True)
    assert wait_for(w.qapp, lambda: w.thread is None and offered)
    assert text_of(b, "page_001") == NEW
    assert offered[0][0] == [{"page": "page_001", "para": "p1"}] and offered[0][1]["title"] == "Update this book"
    assert "3 pages of 3 updated." in w.log.toPlainText()
    assert [r["para"] for r in jobs.flag_rows(b)] == ["p1"] and not w.flags_box.isHidden()
    w.update_book(ask=lambda rep: seen.append("asked") or True)
    assert wait_for(w.qapp, lambda: w.thread is None and "This book is up to date." in w.log.toPlainText())
    assert "asked" not in seen and w.update_row.isHidden()


def test_update_question_and_translate_again_wording(window, tmp_path, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QMessageBox
    w = window
    shown = []

    def run(box):
        shown.append((box.text(), box.informativeText(), sorted(x.text() for x in box.buttons())))
        if len(shown) == 1:
            box.show()
            w.qapp.processEvents()
            shot(box, "update-question", tmp_path)
            box.hide()
        box.clickedButton = lambda: next(x for x in box.buttons() if x.text().startswith(("Update", "Translate")))
        return 0
    monkeypatch.setattr(QMessageBox, "exec", run)
    lines = ["41 pages of 607 can be updated. No page is read again, and what you typed or fixed stays.",
             "120 abbreviations with quote marks put right (read as a hyphen before)", "2 boxes moved to the footnotes",
             "3 translated pages: some words change. Their paragraphs will be listed under “Paragraphs to look "
             "at”; the translation stays."]
    assert w.update_ask({"lines": lines}) is True
    assert shown[0][0] == lines[0] and "• 2 boxes moved to the footnotes" in shown[0][1]
    assert shown[0][2] == ["Not now", "Update"]
    monkeypatch.setattr(w, "start", lambda *a, **k: None)
    w.offer_retranslate(w.book(), [{"page": "page_001", "para": "p1"}, {"page": "page_001", "para": "p2"}],
                        title="Update this book", why="{has} words that changed after {it} {was} translated")
    assert shown[1][0].startswith("2 paragraphs on 1 page have words that changed after they were translated. "
                                  "Translate only those paragraphs again?")


def test_readers_record_checks_settled_headings_too(window, tmp_path, monkeypatch):  # noqa: F811
    from PIL import Image
    from PySide6.QtWidgets import QMessageBox
    from preserved_translations import gold, jobs
    from preserved_translations.desktop import book_menu as M
    w = window
    b = w.book()
    lp = b.work / "layout" / "page_001.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    lay["image"] = "page_001.png"
    lay["segments"][0].update(bbox=[100, 20, 600, 60], role="head", text="פניני שטחה")
    lp.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    (b.work / "pages").mkdir(exist_ok=True)
    Image.new("RGB", (1000, 400), "white").save(b.work / "pages" / "page_001.png")
    jobs.set_spot_text(b, "page_001", "s1", "פניני שמחה", "auto: second reader", extra={"rule": "heads"})
    dlg = M.ReadersDialog(b, w)
    assert dlg.settled.text() == "1 heading or spot settled without asking, not checked yet."
    assert dlg.b_check.text() == "Check 1 of them"
    shown = []

    def run(box):
        # macOS leaves a message box without a title (Qt drops it there)
        shown.append((box.windowTitle() if sys.platform != "darwin" else "Check a settled spot", box.text(), sorted(x.text() for x in box.buttons()),
                      not box.iconPixmap().isNull()))
        box.clickedButton = lambda: next(x for x in box.buttons() if x.text() == "Right")
        return 0
    monkeypatch.setattr(QMessageBox, "exec", run)
    dlg.check()
    assert shown == [("Check a settled spot", "Settled as “פניני שמחה” (OCR read “פניני שטחה”).\n"
                      "Is that what is printed here?", ["Right", "Stop", "Type the text…"], True)]
    assert dlg.checked == (1, 0) and gold.scores(b.work)["rules"] == {"heads": {"n": 1, "right": 1}}
    assert dlg.settled.text() == "Nothing settled to check."
    dlg.close()


def test_word_list_shows_the_paragraphs_of_a_word(window, tmp_path, monkeypatch):  # noqa: F811
    from preserved_translations.desktop import book_menu as M
    w = window
    b = w.book()
    _translated_with_a_word_written_two_ways(b)
    look = terms.suggestions(b)
    rows = terms.paragraphs(b, look[0]["missed"])
    assert [(r["page"], r["para"], r["number"], r["of"]) for r in rows] == [
        ("page_002", "p1", 2, 3), ("page_002", "p2", 2, 3), ("page_002", "p3", 2, 3), ("page_003", "p1", 3, 3)]
    assert rows[0]["translation"] == "This section goes on." and "פסקה" in rows[0]["source"]
    opened = []
    dlg = M.WordListDialog(b.title, terms.list_with_usage(b), True, w, look=look,
                           paragraphs=lambda rs: terms.paragraphs(b, rs),
                           open_page=lambda page, word, parent: opened.append((page, word, parent)))
    dlg.show()
    dlg.table.selectRow(0)
    w.qapp.processEvents()
    assert dlg.b_show.text() == "Show the 4 paragraphs" and not dlg.b_show.isHidden()
    dlg.table.selectRow(1)                   # a word that is not one to look at: no such button
    w.qapp.processEvents()
    assert dlg.look_box.isHidden()
    dlg.table.selectRow(0)
    monkeypatch.setattr(M.ParagraphsDialog, "exec", lambda self: self.show() or 0)
    sub = dlg.show_paragraphs()
    w.qapp.processEvents()
    assert sub.windowTitle() == "“פסקה”: 4 paragraphs"
    text = sub.view.toPlainText()
    assert "Page 2 of 3 (page_002)" in text and "This section goes on." in text and "A passage of text." in text
    assert "<b>" not in text and "The last section ends." in text
    html = sub.view.toHtml()
    assert "font-weight:600" in html or "font-weight:700" in html      # the word and its wordings stand out
    shot(sub, "word-list-paragraphs", tmp_path)
    sub.open("3")                            # "Open this page in Learn": the page, the word to find, under this dialog
    assert opened == [("page_003", "פסקה", sub)]
    sub.close()
    dlg.close()
    # from the window: Learn opens at the page, belonging to the dialog it was opened from
    lw = w.open_learn(find="פסקה", page="page_003", parent=dlg)
    w.qapp.processEvents()
    assert lw.parent() is dlg and lw.stem == "page_003"
    lw.close()


def test_readers_record_series_field(window):  # noqa: F811
    from preserved_translations.desktop import book_menu as M
    w = window
    b = w.book()
    dlg = M.ReadersDialog(b, w)
    assert dlg.series.text() == ""
    dlg.series.setText("  Mossad   Press ")
    dlg.set_series()
    assert b.info["series"] == "Mossad Press" and M.ReadersDialog(b, w).series.text() == "Mossad Press"
    dlg.close()


def test_menu_proofread_with_ai(window, monkeypatch):  # noqa: F811
    w = window
    b = w.book()
    seen = {}

    def fake(book, backend, progress=None, **kw):
        seen["args"] = (book.id, backend)
        return {"p1": 3, "p2": 0}
    monkeypatch.setattr(jobs_mod(), "proofread_book", fake)
    w.proofread()                       # no AI reader chosen yet: the person is told where
    assert "args" not in seen and any("Settings" in str(s) for s in w.said)
    w.st.data["spot_reader"] = "anthropic"
    w.proofread()
    assert wait_for(w.qapp, lambda: w.thread is None)
    assert seen["args"] == (b.id, "anthropic")
    assert "3 lines corrected on 2 pages" in w.log.toPlainText()


def jobs_mod():
    from preserved_translations import jobs
    return jobs
