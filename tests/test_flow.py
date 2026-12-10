"""Reading order, paragraphs and page-to-page links on synthetic pages
(black bars for words), so no book text or scans are needed."""
import re

import numpy as np

from preserved_translations import flow

XH = 20          # letter height
PITCH = 40       # line to line
NONE = re.compile(r"$^")


def draw_line(ink, x0, x1, y, word=70, space=14):
    """A line of 'words' from x0 to x1 (bars of letter height)."""
    x, k = x0, y // PITCH
    while x + 20 <= x1:
        # word lengths vary from line to line, as in print: spaces that line
        # up down the page would read as a column gutter
        w = min(word - 30 + (k * 37) % 61, x1 - x)
        ink[y:y + XH, x:x + w] = 255
        x += w + space
        k += 3
    # justified: the line is flush with both edges
    ink[y:y + XH, x0:x0 + 20] = 255
    ink[y:y + XH, x1 - 20:x1] = 255


def column(ink, x0, x1, y0, n, short=(), indent=(), rtl=True):
    """n lines; lines in `short` end early, lines in `indent` start late
    (both measured on the reading side)."""
    for i in range(n):
        a, b = x0, x1
        if i in short:
            a, b = (x1 - (x1 - x0) // 3, x1) if rtl else (x0, x0 + (x1 - x0) // 3)
        if i in indent:
            a, b = (a, b - 60) if rtl else (a + 60, b)
        draw_line(ink, a, b, y0 + i * PITCH)


def page(two_columns=True, rtl=True):
    ink = np.zeros((1400, 1100), np.uint8)
    if two_columns:
        # right column: a paragraph ending on a short line, then one that runs
        # to the foot of the column; left column carries it on, then ends open
        column(ink, 600, 1000, 100, 24, short=(9,), rtl=rtl)
        column(ink, 100, 500, 100, 24, short=(14,), rtl=rtl)
    else:
        column(ink, 100, 1000, 100, 24, short=(9,), rtl=rtl)
    return ink


def analyse(ink, rtl=True):
    return flow.analyse_page(ink, [], "rtl" if rtl else "ltr", NONE, NONE, 0, 0, ())


def main_paras(r):
    return [p for p in r["paragraphs"] if not p.get("role")]


def test_rtl_reads_right_column_first():
    r = analyse(page())
    ps = main_paras(r)
    assert len(ps) == 3
    xs = [p["segs"][0]["bbox"][0] for p in ps]
    assert xs[0] > 550 and xs[1] > 550 and xs[2] < 550
    # the second paragraph runs from the right column into the left one
    assert len({sg["bbox"][0] > 550 for sg in ps[1]["segs"]}) == 2


def test_ltr_reads_left_column_first():
    r = analyse(page(rtl=False), rtl=False)
    ps = main_paras(r)
    assert ps[0]["segs"][0]["bbox"][0] < 550


def test_open_end_and_fresh_start():
    ps = main_paras(analyse(page()))
    assert not ps[0]["open_end"]                 # ends on a short line
    assert ps[1]["starts_fresh"]
    assert ps[-1]["open_end"]                     # last line is full: runs over the page


def test_columns_do_not_join_across_gutter():
    r = analyse(page())
    for p in r["paragraphs"]:
        for sg in p["segs"]:
            for ln in sg["lines"]:
                x0, _, x1, _ = ln["bbox"]
                assert x1 - x0 < 600


def test_link_pages_joins_open_paragraph_to_continuation():
    a = analyse(page())
    nxt = np.zeros((1400, 1100), np.uint8)
    # next page: first line is full width, no indent: a continuation
    column(nxt, 100, 1000, 100, 20, short=(5,))
    b = analyse(nxt)

    def as_page(key, r):
        return {"key": key, "streams": [s for s in r["streams"] if s["level"] >= 0],
                "paragraphs": {p["id"]: p for p in r["paragraphs"]}}
    links = flow.link_pages([as_page("a", a), as_page("b", b)])
    assert len(links) == 1
    assert links[0][0].startswith("a/") and links[0][1].startswith("b/")


def test_split_text_by_room_and_markup():
    text = "one two three four. five six **seven eight** nine ten"
    parts = flow.split_text(text, [1, 1])
    assert len(parts) == 2
    assert " ".join(parts).replace("**", "") == text.replace("**", "")
    for p in parts:
        assert p.count("**") % 2 == 0
    assert flow.split_text("x", [3]) == ["x"]


def test_direction_of():
    assert flow.direction_of("Hebrew") == "rtl"
    assert flow.direction_of("English") == "ltr"


def test_indent_under_open_line_is_not_a_new_paragraph():
    # Hebrew sefer style: a large opening word, and the line under the first
    # one set in from the right. The first line stops mid-sentence, so the
    # indent is style, not a new paragraph; an indent after a closed line is.
    def ln(y, x0, x1, text):
        return flow.Line([x0, y, x1, y + 30], 20.0, 30, text)
    lines = [ln(0, 100, 900, "אאא בבב גגג. דדד ההה"),
             ln(45, 100, 820, "ווו זזז חחח טטט"),
             ln(90, 100, 900, "ייי כככ לגג ממם ננן."),
             ln(135, 100, 820, "ססס עעע פפפ צצצ"),
             ln(180, 100, 900, "קקק רררר שששש תתתת")]
    paras = flow.paragraphs([flow.Block(lines)], "rtl", (":",))
    assert [len(p) for p in paras] == [3, 2]
