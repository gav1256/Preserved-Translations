"""Learning mode: word boxes on the page, paragraph translations, glossary and
text-only look-ups (a synthetic page; no book content in the repository)."""
import json
import os

import numpy as np
import pytest
from PIL import Image, ImageDraw

from preserved_translations import learn
from tests.conftest import _font

LINES = ["The Temple courtyard was surrounded", "by a wall of hewn stone."]


@pytest.fixture
def work(tmp_path):
    w = tmp_path / "work"
    for d in ("layout", "pages", "translations"):
        (w / d).mkdir(parents=True)
    im = Image.new("RGB", (1200, 400), "white")
    d = ImageDraw.Draw(im)
    f = _font(40)
    lines = []
    y = 60
    for t in LINES:
        d.text((100, y), t, font=f, fill="black")
        x0, y0, x1, y1 = d.textbbox((100, y), t, font=f)
        lines.append({"bbox": [x0 - 2, y0 - 2, x1 + 2, y1 + 2], "text": t, "conf": 95, "height": y1 - y0})
        y += 70
    im.save(w / "pages" / "b_001.png")
    seg = {"id": "s1", "kind": "text", "bbox": [lines[0]["bbox"][0], lines[0]["bbox"][1],
                                                 max(l["bbox"][2] for l in lines), lines[-1]["bbox"][3]],
           "lines": lines, "text": " ".join(LINES), "para": "p1", "stream": "0:0"}
    head = {"id": "s0", "kind": "skip", "bbox": [0, 0, 10, 10], "lines": [], "text": ""}
    lay = {"image": "b_001.png", "size": [1200, 400], "extractor": 3, "segments": [head, seg],
           "paragraphs": [{"id": "p1", "stream": "0:0", "segs": ["s1"], "heading": False}],
           "streams": [{"id": "0:0", "paragraphs": ["p1"]}]}
    (w / "layout" / "b_001.json").write_text(json.dumps(lay), encoding="utf-8")
    (w / "translations" / "b_001.json").write_text(json.dumps({"s1": "חצר המקדש הייתה מוקפת חומה של אבני גזית."},
                                                              ensure_ascii=False), encoding="utf-8")
    (w / "translations" / "b_001.paras.json").write_text(
        json.dumps({"p1": "חצר המקדש הייתה מוקפת **חומה** של אבני גזית."}, ensure_ascii=False), encoding="utf-8")
    (w / "glossary.json").write_text(json.dumps({"terms": [
        {"source": "Temple", "target": "המקדש", "note": "", "first": "b_001"},
        {"source": "hewn stone", "target": "אבני גזית", "note": "", "first": "b_001"}]}, ensure_ascii=False), encoding="utf-8")
    (w / "book.json").write_text(json.dumps({"title": "Test", "source_language": "English",
                                             "target_language": "Hebrew"}), encoding="utf-8")
    return w


def test_split_line_finds_word_spaces(work):
    gray = np.asarray(Image.open(work / "pages" / "b_001.png").convert("L"))
    ink = learn.ink_of(gray)
    lay = json.loads((work / "layout" / "b_001.json").read_text(encoding="utf-8"))
    ln = lay["segments"][1]["lines"][0]
    words = ln["text"].split()
    boxes = learn.split_line(ink, ln["bbox"], words, rtl=False)
    assert len(boxes) == len(words)
    xs = [b[0] for b in boxes]
    assert xs == sorted(xs)  # left to right
    # each box holds ink and boxes do not overlap
    for a, b in zip(boxes, boxes[1:]):
        assert a[2] <= b[0]
    # the longest word gets the widest box
    widths = [b[2] - b[0] for b in boxes]
    assert widths.index(max(widths)) == words.index("surrounded")
    # right-to-left: the same line read from the right; the first word is the rightmost
    rboxes = learn.split_line(ink, ln["bbox"], words[::-1], rtl=True)
    assert rboxes == boxes[::-1]


def test_split_line_tight_space_beats_wide_gap_in_a_word():
    """A justified line squeezes one word space below the white inside a word
    (here: before a superscript note number); the boxes still follow the words."""
    words = ["increased.", "Thus,", "when", "Temple41", "will"]
    letter, space = 10, 20
    ink = np.zeros((40, 800), bool)
    x, truth = 0, []
    for w, gap in zip(words, [3, space, space, space, 0]):  # "increased. Thus," almost touch
        if w == "Temple41":  # "Temple" + wide white + note number
            ink[5:35, x:x + 60] = True
            ink[5:20, x + 85:x + 100] = True
            truth.append((x, x + 100))
            x += 100
        else:
            ink[5:35, x:x + letter * len(w)] = True
            truth.append((x, x + letter * len(w)))
            x += letter * len(w)
        x += gap
    boxes = learn.split_line(ink, [0, 0, x, 40], words, rtl=False)
    assert [(b[0], b[2]) for b in boxes] == truth


def test_split_line_falls_back_to_lengths():
    ink = np.zeros((50, 400), bool)
    ink[10:40, 0:400] = True  # one solid bar: no gaps to find
    boxes = learn.split_line(ink, [0, 0, 400, 50], ["ab", "abcdef"], rtl=False)
    assert len(boxes) == 2 and boxes[0][2] < boxes[1][2] and boxes[0][2] - boxes[0][0] < boxes[1][2] - boxes[1][0]


def test_page_words_and_cache(work):
    words = learn.page_words(work, "b_001")
    assert [w.text for w in words] == " ".join(LINES).split()
    assert all(w.para == "p1" and w.seg == "s1" for w in words)
    assert (work / "learn" / "b_001.words.json").exists()
    again = learn.page_words(work, "b_001")
    assert [w.box for w in again] == [w.box for w in words]
    w = words[1]  # "Temple"
    cx, cy = (w.box[0] + w.box[2]) / 2, (w.box[1] + w.box[3]) / 2
    assert learn.word_at(words, cx, cy).text == "Temple"
    assert learn.word_at(words, 5, 5) is None
    assert [x.text for x in learn.phrase(words, 10, 8)] == ["of", "hewn", "stone."]


def test_paragraphs_glossary_and_lookup(work):
    b = learn.LearnBook(work)
    assert (b.src, b.tgt) == ("English", "Hebrew")
    assert b.translated("b_001")
    [p] = b.paragraphs("b_001")
    assert p["id"] == "p1" and "**חומה**" in p["translation"] and p["source"].startswith("The Temple")
    assert [h["target"] for h in b.glossary_hits("Temple")] == ["המקדש"]
    assert [h["target"] for h in b.glossary_hits("of hewn stone")] == ["אבני גזית"]
    assert [h["target"] for h in b.glossary_hits("hewn")] == ["אבני גזית"]
    assert b.glossary_hits("courtyard") == []

    seen = {}

    class Fake:
        def complete(self, system, user):
            seen["system"], seen["user"] = system, json.loads(user)
            return 'Sure: {"translation": "חומה", "match": "חומה", "base_form": "wall", "note": ""}'

    assert b.cached_gloss("wall", "b_001", "p1") is None
    g = b.ask(Fake(), "wall", "b_001", "p1")
    assert g["translation"] == "חומה"
    assert b.cached_gloss("wall", "b_001", "p1")["match"] == "חומה"
    # text only: selection, paragraph, its translation, profile and glossary; no image
    assert set(seen["user"]) == {"book", "selection", "paragraph", "paragraph_translation", "glossary"}
    assert seen["user"]["selection"] == "wall" and "hewn stone" in seen["user"]["paragraph"]
    assert "English" in seen["system"] and "Hebrew" in seen["system"]
    assert "png" not in json.dumps(seen["user"])


def test_highlight():
    h = learn.highlight("ולהגרים: גרים שנתגיירו", "גרים")
    assert h.index("background") > h.index("ולהגרים")  # whole word, not the inside of another
    assert "<b>x</b>" in learn.markup_html("**x**")
    assert learn.highlight("a <b> c", "") == "a &lt;b&gt; c"


def test_learn_window(work):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:  # no GL libraries on this machine
        pytest.skip(str(e))
    from preserved_translations.desktop.learn_view import LearnWindow
    app = QApplication.instance() or QApplication([])

    class Fake:
        def complete(self, system, user):
            return '{"translation": "חומה", "match": "חומה", "base_form": "", "note": ""}'

    w = LearnWindow(work, "Test", "English", "Hebrew", lambda: Fake(), "anthropic")
    assert w.stem == "b_001" and len(w.page_view.words) == 11
    w.auto.setChecked(False)
    w.page_view.select(1, 1)
    assert w.cur["text"] == "Temple"
    assert "המקדש" in w.panel.toPlainText()  # glossary
    w.text_view.picked.emit("wall", "p1")
    w.ask()
    for _ in range(200):
        app.processEvents()
        if w.book.cached_gloss("wall", "b_001", "p1") and not w._pending:
            break
        import time
        time.sleep(0.01)
    app.processEvents()
    assert "חומה" in w.panel.toPlainText()
    w.close()


def test_search(work):
    m = learn.match_words
    assert m("ולהגרים: גרים שנתגיירו".split(), "גרים") == [(0, 0), (1, 1)]  # with prefixes
    assert m("הַמִּקְדָּשׁ".split(), "מקדש") == [(0, 0)]                        # vowel points ignored
    assert m("The Temple, was".split(), "temple was") == [(1, 2)]
    assert m("a b c".split(), "") == []
    b = learn.LearnBook(work)
    hits = b.search("hewn stone")
    assert [(h["stem"], h["first"], h["last"], h["text"]) for h in hits] == [("b_001", 9, 10, "hewn stone.")]
    assert hits[0]["before"].endswith("wall of")
    # word indices are those of the page's word boxes
    assert [w.text for w in b.words("b_001")[9:11]] == ["hewn", "stone."]
    assert b.search("nowhere") == []


def test_learn_window_find(work):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:
        pytest.skip(str(e))
    from preserved_translations.desktop.learn_view import LearnWindow
    QApplication.instance() or QApplication([])
    w = LearnWindow(work, "Test", "English", "Hebrew", None, "manual", find="courtyard was")
    assert w.found.count() == 1
    assert w.page_view.sel == (2, 3) and w.cur["text"] == "courtyard was"
    assert w.text_view.textCursor().selectedText() == "courtyard was"
    w.find_text("zzz")
    assert w.found.count() == 0 and "not in the book" in w.found_lbl.text()
    w.close()


def _find_vectors():
    import json
    from pathlib import Path
    return json.loads((Path(__file__).parent / "find_vectors.json").read_text(encoding="utf-8"))


def test_find_vectors():
    """Abbreviations however their marks are typed, vowel points, maqaf,
    final letters: the cases shared with the website's matcher."""
    for v in _find_vectors():
        assert [list(h) for h in learn.match_words(v["words"], v["query"])] == v["hits"], v["name"]


def test_find_vectors_website_matcher():
    """web/reader.js keeps its own copy of the matcher: the same cases."""
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(Path(__file__).parent / "find_vectors.js")], capture_output=True, text=True,
                       encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
