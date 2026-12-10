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


def test_justified_heading_over_each_column_stays_in_its_column():
    """A heading line set justified across its column, with word spaces as
    wide as the gutter, over each of two columns: each heading is one line
    in its own column, not pieces, and not one line across both columns."""
    ink = np.zeros((1400, 1100), np.uint8)
    for x0, x1 in ((600, 1000), (100, 500)):
        # three words spread over the column, with 60-100 px between them
        for a, b in ((x0, x0 + 90), (x0 + 170, x0 + 250), (x1 - 80, x1)):
            ink[60:60 + XH, a:b] = 255
        column(ink, x0, x1, 120, 20)
        # thin white columns down the text under the middle of each heading
        # space (between letters, as in print): the ink alone shows a
        # channel there, as it does for a gutter
        for g in (x0 + 128, x1 - 122):
            ink[120:260, g:g + 5] = 0
    lines, _, _ = flow.find_lines(ink)
    heads = sorted((l.bbox for l in lines if l.bbox[1] < 100), key=lambda b: b[0])
    assert len(heads) == 2
    assert abs(heads[0][0] - 100) < 5 and abs(heads[0][2] - 500) < 5
    assert abs(heads[1][0] - 600) < 5 and abs(heads[1][2] - 1000) < 5
    r = analyse(ink)
    order = [p["segs"][0]["bbox"] for p in main_paras(r)]
    # the right column (with its heading) is read before the left one
    assert order[0][0] >= 590


def test_first_line_of_two_columns_under_full_width_text_is_cut_at_the_gutter():
    """Two columns start under a paragraph set across the whole width. The
    lines above run through the gutter, so the ink alone does not show it
    on the columns' first line; the lines under it stand in two columns."""
    ink = np.zeros((1400, 1100), np.uint8)
    column(ink, 100, 1000, 100, 6)            # full width
    for i in range(6):  # with letters, not a word space, over the gutter below
        ink[100 + i * PITCH:100 + i * PITCH + XH, 490:550] = 255
    # first lines of the columns: the gutter (500-540) is as wide as the
    # word spaces of the text above
    for x0, x1 in ((540, 1000), (100, 500)):
        column(ink, x0, x1, 360, 12)
        for i in range(12):  # a solid last word: no river of word spaces down the column
            ink[360 + i * PITCH:360 + i * PITCH + XH, x1 - 60:x1] = 255
    lines, _, _ = flow.find_lines(ink)
    first = sorted((l.bbox for l in lines if 350 < l.bbox[1] < 380), key=lambda b: b[0])
    assert len(first) == 2
    assert first[0][2] <= 510 and first[1][0] >= 530


def test_first_column_line_is_cut_at_tight_leading(monkeypatch):
    """The same at tighter line spacing, where the rows next to the first
    one are also joined at first: they are cut one after another."""
    import sys
    monkeypatch.setattr(sys.modules[__name__], "PITCH", 30)
    ink = np.zeros((1400, 1100), np.uint8)
    column(ink, 100, 1000, 100, 6)
    for i in range(6):
        ink[100 + i * 30:100 + i * 30 + XH, 490:550] = 255
    for x0, x1 in ((540, 1000), (100, 500)):
        column(ink, x0, x1, 320, 12)
        for i in range(12):
            ink[320 + i * 30:320 + i * 30 + XH, x1 - 60:x1] = 255
    lines, _, _ = flow.find_lines(ink)
    assert not [l.bbox for l in lines if l.bbox[1] >= 315 and l.bbox[0] < 450 and l.bbox[2] > 600]


def test_heading_across_both_columns_is_not_cut_at_the_gutter():
    """A heading centred over two columns, with a word space where the
    gutter runs below it, stays one line."""
    ink = np.zeros((1400, 1100), np.uint8)
    column(ink, 100, 1000, 100, 5)
    for i in range(5):
        ink[100 + i * PITCH:100 + i * PITCH + XH, 490:550] = 255
    ink[310:310 + XH, 300:505] = 255
    ink[310:310 + XH, 535:800] = 255
    for x0, x1 in ((540, 1000), (100, 500)):
        column(ink, x0, x1, 370, 10)
        for i in range(10):
            ink[370 + i * PITCH:370 + i * PITCH + XH, x1 - 60:x1] = 255
    lines, _, _ = flow.find_lines(ink)
    assert [l.bbox[0::2] for l in lines if abs(l.bbox[1] - 310) < 5] == [[300, 800]]


def test_lone_line_across_the_gutter_starts_a_new_paragraph():
    def ln(y, x0, x1, text):
        return flow.Line([x0, y, x1, y + 30], 20.0, 30, text)
    right = flow.Block([ln(0 + 45 * i, 600, 1000, "אאא בבב גגג") for i in range(4)])
    head = flow.Block([ln(0, 100, 500, "דדד ההה ווו")])
    paras = flow.paragraphs([right, head], "rtl", (":",))
    assert len(paras) == 2


def test_columns_with_short_lines_beside_the_gutter_stay_apart():
    """Two columns whose lines next to the gutter are mostly short last lines
    of paragraphs: few rows near the gutter have text on both sides, so the
    ink test looks further up and down before it calls the white a word
    space, and the page-wide gutter cuts what is left."""
    ink = np.zeros((1400, 1100), np.uint8)
    # right column: every other line short (ends far from the gutter)
    column(ink, 600, 1000, 100, 24, short=tuple(range(0, 24, 2)))
    column(ink, 100, 550, 100, 24)
    lines, _, _ = flow.find_lines(ink)
    assert not [l.bbox for l in lines if l.bbox[0] < 540 and l.bbox[2] > 610]


def test_page_gutter_cuts_the_top_row_of_two_columns():
    """The first row of two columns right under a running head: the head
    runs across the gutter, so only the white running down the page shows
    the gutter there."""
    ink = np.zeros((1400, 1100), np.uint8)
    ink[40:60, 300:800] = 255  # head across the middle
    for x0, x1 in ((560, 1000), (100, 520)):
        column(ink, x0, x1, 100, 28)
    lines, _, xh = flow.find_lines(ink)
    gutters = flow.page_gutters(ink, [l.bbox for l in lines], PITCH, xh)
    assert gutters and 515 <= gutters[0][0] and gutters[0][1] <= 565
    assert not [l.bbox for l in lines if l.bbox[1] > 90 and l.bbox[0] < 500 and l.bbox[2] > 580]


def test_a_letter_a_word_space_from_its_line_joins_it():
    """A bold seif letter at the start of a line, a word space from the rest:
    a piece that narrow is never a column of its own."""
    ink = np.zeros((1400, 1100), np.uint8)
    column(ink, 100, 1000, 100, 20)
    for i in (3, 9, 15):  # the line starts with a lone letter, then a space
        y = 100 + i * PITCH
        ink[y:y + XH + 4, 100:1000] = 0
        ink[y:y + XH, 970:1000] = 255
        draw_line(ink, 100, 958, y)
    lines, _, _ = flow.find_lines(ink)
    assert not [l.bbox for l in lines if l.bbox[2] - l.bbox[0] < 60]


def test_chapter_title_under_the_head_row_is_not_a_running_head():
    """A running head, then a chapter title in larger type, then the text:
    the head row is the head; the title is a heading of the text."""
    ink = np.zeros((1400, 1100), np.uint8)
    ink[40:58, 400:700] = 255                  # running head
    ink[110:150, 420:680] = 255                # title, twice the letter height
    column(ink, 100, 1000, 200, 24)
    r = analyse(ink)
    roles = {s["role"] for s in r["paragraphs"] if s.get("role")}
    heads = [s for p in r["paragraphs"] if p.get("role") == "head" for s in p["segs"]]
    assert all(s["bbox"][1] < 100 for s in heads) and heads
    titles = [s for s in r["segments"] if 100 < s["bbox"][1] < 160]
    assert titles and titles[0]["role"] == "heading", roles


def test_portrait_image_is_one_page():
    from PIL import Image
    from preserved_translations import preprocess
    im = np.full((1600, 1100, 3), 255, np.uint8)
    im[100:1500, 100:500] = 0    # two columns of "text", a blank down the middle
    im[100:1500, 600:1000] = 0
    assert preprocess.find_gutter(Image.fromarray(im)) is None
