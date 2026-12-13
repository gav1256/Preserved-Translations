"""One type size per role, and running heads as one phrase, on made-up pages
(no book text or images in the repo)."""
import copy
import json

import numpy as np
import pytest
from PIL import Image, ImageDraw

from preserved_translations import facing as F
from preserved_translations import render as R
from preserved_translations import sizes as S

try:
    R.font("regular", 20), R.lfont("regular", 20)
except FileNotFoundError:  # pragma: no cover
    pytest.skip("Hebrew/Latin fonts not installed", allow_module_level=True)

SENTENCE = "English words to set in this box, a sentence long. "


def seg(sid, box, n_lines=1, he="", role="", stream="0:0", height=None):
    """A segment of n_lines evenly spaced source lines filling box."""
    x0, y0, x1, y1 = box
    pitch = (y1 - y0) / n_lines
    h = height or int(pitch * 0.75)
    lines = [{"bbox": [x0, int(y0 + k * pitch), x1, int(y0 + k * pitch) + h], "text": "", "height": h,
              "body": 0.6 * h} for k in range(n_lines)]
    return {"id": sid, "kind": "text", "bbox": [x0, y0, x1, lines[-1]["bbox"][3]], "lines": lines,
            "text": "", "he": he, "role": role, "stream": stream, "para": "p" + sid}


def page(tmp_path, segs, size=(1200, 1600), name="p", **layout):
    """A white page with a thin dark bar in every source line (print is
    mostly paper); returns (image path, layout)."""
    im = Image.new("RGB", size, (255, 255, 255))
    d = ImageDraw.Draw(im)
    for sg in segs:
        for ln in sg["lines"]:
            x0, y0, x1, y1 = ln["bbox"]
            d.rectangle([x0, y0 + 0.4 * (y1 - y0), x1, y0 + 0.6 * (y1 - y0)], fill=(20, 20, 20))
    p = tmp_path / f"{name}.png"
    im.save(p)
    lay = {"image": p.name, "size": list(size), "segments": segs, "direction": "rtl",
           "streams": [{"id": "0:0", "level": 0, "label": "main text"},
                       {"id": "0:1", "level": 1, "label": "notes"}]}
    lay.update(layout)
    return p, lay


def head_pieces():
    """A Hebrew running head in three pieces (read from the right), the page
    number at the outer corner, and a paragraph below."""
    return [seg("h1", [800, 60, 920, 100], he="Avodat", role="head", stream="0:h", height=40),
            seg("h2", [540, 62, 660, 100], he="Haskamot", role="head", stream="0:h", height=38),
            seg("h3", [280, 60, 400, 100], he="Yisrael", role="head", stream="0:h", height=40),
            seg("n", [1040, 64, 1080, 100], he="164", role="head", stream="0:h", height=36),
            seg("b1", [150, 200, 1050, 600], 8, he=SENTENCE * 12)]


def test_page_numbers():
    for t in ("164", "2b", "[12]", "xiv", "XIV", "iv.", "**7**", "יז", "ב.", "ב:", "קכג", "טו", "ט\"ז", "[מ]"):
        assert S.is_page_number(t), t
    for t in ("Sukkah", "Chapter 2", "A", "I", "a", "2020-21", "civil", "ill", "lic", "Mill", "vix",
              "פרק", "כל", "יה", "ברכות", "שבת"):
        assert not S.is_page_number(t), t


def test_head_pieces_join_in_reading_order():
    lay = {"segments": head_pieces(), "direction": "rtl", "size": [1200, 1600]}
    segs = lay["segments"]
    rows = S.merge_heads(lay, segs)
    by = {s["id"]: s for s in segs}
    assert by["h1"]["he"] == "Avodat Haskamot Yisrael"  # right to left, as the source reads
    assert by["h2"]["he"] == by["h3"]["he"] == ""       # set once, in the first piece
    assert by["h1"]["bbox"][0] == 280 and by["h1"]["bbox"][2] == 920 and by["h1"]["align"] == "center"
    assert len(by["h1"]["lines"]) == 1
    assert by["n"]["he"] == "164" and by["n"]["bbox"][0] == 1040  # the page number keeps its corner
    assert [s["id"] for s in rows[0]["numbers"]] == ["n"]
    # a left-to-right source reads the other way
    ltr = {"segments": head_pieces(), "direction": "ltr", "size": [1200, 1600]}
    S.merge_heads(ltr, ltr["segments"])
    assert ltr["segments"][2]["he"] == "Yisrael Haskamot Avodat"


def test_head_rows_on_a_slant_and_a_title_row_below():
    """Pieces of one head step down across a skewed photo; a title further
    down the page is a row of its own."""
    segs = [seg("h1", [800, 60, 920, 100], he="one", role="head", height=40),
            seg("h2", [540, 85, 660, 125], he="two", role="head", height=40),
            seg("h3", [280, 110, 400, 150], he="three", role="head", height=40),
            seg("t", [450, 300, 750, 360], he="Title", role="head", height=60)]
    rows = S.head_rows({"segments": segs, "direction": "rtl", "size": [1200, 1600]})
    assert [[s["id"] for s in r["pieces"]] for r in rows] == [["h1", "h2", "h3"], ["t"]]


def test_margin_column_title_is_not_part_of_the_head():
    """A Gemara page: the name of a commentary over the narrow outer column
    stays there; the daf number stays put; the rest is one phrase."""
    segs = [seg("t", [1010, 70, 1090, 92], he="Rabbeinu Chananel", role="head", stream="0:h", height=22),
            seg("n", [930, 60, 965, 100], he="2b", role="head", stream="0:h", height=40),
            seg("h1", [560, 60, 800, 100], he="Sukkah", role="head", stream="0:h", height=40),
            seg("h2", [250, 60, 500, 100], he="Chapter One", role="head", stream="0:h", height=40),
            seg("b1", [250, 150, 900, 900], 15, he=SENTENCE * 20),
            seg("m1", [990, 150, 1110, 500], 14, he=SENTENCE * 3, stream="0:1"),
            seg("m2", [990, 520, 1110, 900], 14, he=SENTENCE * 3, stream="0:1")]
    lay = {"segments": segs, "direction": "rtl", "size": [1200, 1600],
           "streams": [{"id": "0:0", "level": 0, "paragraphs": ["pb1"]},
                       {"id": "0:1", "level": 1, "paragraphs": ["pm1", "pm2"]}]}
    assert F._passages(lay, (0, 1200))[1] == ["Sukkah Chapter One", "2b", "Rabbeinu Chananel"]
    rows = S.merge_heads(lay, segs)
    assert [s["id"] for s in rows[0]["pieces"]] == ["h1", "h2"]
    assert [s["id"] for s in rows[0]["titles"]] == ["t"] and [s["id"] for s in rows[0]["numbers"]] == ["n"]
    assert segs[2]["he"] == "Sukkah Chapter One" and segs[0]["he"] == "Rabbeinu Chananel"
    assert segs[0]["column_title"] == "0:1"
    # the same small piece over the wide main column would be part of the head
    wide = [copy.deepcopy(s) for s in head_pieces()]
    wide[1]["lines"][0]["height"] = 20
    rows = S.head_rows({"segments": wide, "direction": "rtl", "size": [1200, 1600]})
    assert not rows[0]["titles"] and len(rows[0]["pieces"]) == 3


def test_heading_given_word_by_word_is_joined():
    segs = [seg("a", [620, 300, 760, 340], he="**Parshat**", role="heading", height=40),
            seg("b", [450, 300, 600, 340], he="**Bereishit**", role="heading", height=40),
            # a heading over the other column, a gutter away, is left alone
            seg("c", [100, 300, 250, 340], he="**Other**", role="heading", height=40)]
    lay = {"segments": segs, "direction": "rtl", "size": [1200, 1600]}
    S.merge_heads(lay, segs)
    assert segs[0]["he"] == "**Parshat** **Bereishit**" and segs[1]["he"] == "" and segs[2]["he"] == "**Other**"


def test_one_size_per_role(tmp_path):
    """Paragraphs of the same body text whose translations run longer or
    shorter come out in one size; a few words in a roomy box are not set as
    display type, and a heading is at most a little larger than the body."""
    segs = [seg("h", [420, 80, 780, 150], he="**A Heading**", role="heading", height=64),
            seg("s1", [150, 200, 1050, 500], 6, he=SENTENCE * 6),
            seg("s2", [150, 540, 1050, 840], 6, he=SENTENCE * 9),
            seg("s3", [150, 880, 1050, 1180], 6, he=SENTENCE * 7),
            seg("s4", [450, 1220, 750, 1290], he="A short line", height=64),  # OCR made its box tall
            seg("s5", [150, 1330, 1050, 1430], 2, he=SENTENCE * 2)]
    p, lay = page(tmp_path, segs)
    out = tmp_path / "o.jpg"
    R.render_page(p, lay, out, ltr=True)
    fit = json.loads(out.with_suffix(".fit.json").read_text())
    alone = [fit[k]["alone"] for k in ("s1", "s2", "s3", "s4", "s5")]
    assert max(alone) > 1.5 * min(alone)  # set one by one, they would jump
    body = [fit[k]["size"] for k in ("s1", "s2", "s3", "s4", "s5")]
    assert len(set(body)) == 1
    assert body[0] <= fit["h"]["size"] <= S.HEADING_MAX * body[0] + 1
    # most of the text fitted at the role's size without help
    assert sum(a >= body[0] for a in alone) >= 4


@pytest.mark.skipif(not any(n in R.lfont("regular", 20).path for n in ("Liberation", "DejaVu")),
                    reason="the box sizes are tuned to Liberation/DejaVu metrics (Linux)")
def test_a_tight_paragraph_shrinks_by_a_bounded_amount(tmp_path):
    """One paragraph has far more to say than its box holds. With free paper
    below it keeps to the bounded size and runs on down the page; hemmed in
    by the next paragraph it has to go smaller, rather than be set over it."""
    segs = [seg("s1", [150, 100, 1050, 400], 6, he=SENTENCE * 7),
            seg("s2", [150, 440, 1050, 740], 6, he=SENTENCE * 7),
            seg("s3", [150, 780, 1050, 880], 2, he=SENTENCE * 4),
            seg("s4", [150, 910, 1050, 1210], 6, he=SENTENCE * 7)]
    sizes = {}
    for name, n in (("free", 3), ("hemmed", 4)):
        p, lay = page(tmp_path, copy.deepcopy(segs[:n]), name=name)
        out = tmp_path / f"{name}.jpg"
        R.render_page(p, lay, out, ltr=True)
        sizes[name] = json.loads(out.with_suffix(".fit.json").read_text())
        if name == "free":  # it ran on below its box
            ink = np.array(Image.open(out).convert("L")) < 120
            assert ink[900:1100, 150:1050].any()
    role = sizes["free"]["s1"]["size"]
    assert sizes["free"]["s2"]["size"] == role
    assert sizes["free"]["s3"]["alone"] < S.SHRINK * role  # on its own it would be much smaller
    assert sizes["free"]["s3"]["size"] == int(np.ceil(S.SHRINK * role))
    assert sizes["hemmed"]["s3"]["size"] < sizes["free"]["s3"]["size"]
    assert sizes["hemmed"]["s4"]["size"] == sizes["hemmed"]["s1"]["size"]


def test_notes_are_not_set_larger_than_the_main_text():
    segs = [seg("a", [100, 100, 700, 400], 6, he=SENTENCE * 8),
            seg("b", [100, 440, 700, 740], 6, he=SENTENCE * 8),
            seg("n", [800, 100, 1100, 400], 12, he=SENTENCE, stream="0:1")]
    lay = {"segments": segs, "streams": [{"id": "0:0", "level": 0}, {"id": "0:1", "level": 1}]}
    plan = S.role_targets(lay, segs, {"a": 30, "b": 32, "n": 44})
    assert plan["a"][0] == plan["b"][0] == 30 and plan["n"][0] == 30
    assert plan["a"][1] == 24  # may shrink to 0.8 of it, no further
    # a size given by hand in the translation file is left alone
    assert "b" not in S.role_targets(lay, segs, {"a": 30, "b": 32, "n": 44}, manual={"b"})


def test_book_wide_size():
    """A page whose text happens to fit much larger than on the book's other
    pages (for the same source letter height) is held to the book's size."""
    def lay_of(nat):
        segs = [seg("a", [100, 100, 700, 400], 6, he=SENTENCE * 8), seg("b", [100, 440, 700, 740], 6, he=SENTENCE * 8)]
        lay = {"segments": segs, "streams": [{"id": "0:0", "level": 0}]}
        return lay, segs, {"a": nat, "b": nat}
    pages = [lay_of(n) for n in (30, 30, 31, 40)]
    book = S.book_ratios([(lay, S.body_sizes(lay, segs, nat)) for lay, segs, nat in pages])
    got = [S.role_targets(lay, segs, nat, book=book)["a"][0] for lay, segs, nat in pages]
    assert got[:3] == [30, 30, 31] and 31 <= got[3] <= 34


def test_rendered_head_is_one_centred_line(tmp_path):
    p, lay = page(tmp_path, head_pieces())
    out = tmp_path / "o.jpg"
    R.render_page(p, lay, out, ltr=True)
    fit = json.loads(out.with_suffix(".fit.json").read_text())
    assert "h2" not in fit and "h3" not in fit  # set once, as part of the phrase
    assert fit["h1"]["size"] <= S.HEADING_MAX * fit["b1"]["size"] + 1
    assert fit["n"]["size"] <= fit["h1"]["size"]
    ink = np.array(Image.open(out).convert("L"))[40:120] < 120
    cols = np.where(ink[:, :1000].any(0))[0]
    assert abs((cols.min() + cols.max()) / 2 - 600) < 25  # centred over the head's span (280..920)
    assert cols.min() > 280 and cols.max() < 920
    rows = np.where(ink[:, :1000].any(1))[0]
    assert rows.max() - rows.min() < 1.3 * fit["h1"]["size"]  # one line
    assert ink[:, 1030:1100].any()  # the page number, at its corner


def test_hebrew_translation_is_set_as_before(tmp_path):
    """A right-to-left translation keeps the segment-by-segment render: no
    joined heads, no role sizes."""
    segs = [seg("h1", [280, 60, 400, 100], he="עבודת", role="head", stream="0:h", height=40),
            seg("h2", [540, 62, 660, 100], he="הסכמות", role="head", stream="0:h", height=38),
            seg("b1", [150, 200, 1050, 500], 6, he="מילים בעברית לסדר בתיבה הזאת, משפט שלם. " * 6),
            seg("b2", [150, 540, 1050, 840], 6, he="מילים בעברית לסדר בתיבה הזאת, משפט שלם. " * 9)]
    p, lay = page(tmp_path, segs, direction="ltr")
    assert R.measure_page(p, lay) == ({}, {})
    out = tmp_path / "o.jpg"
    R.render_page(p, lay, out)
    fit = json.loads(out.with_suffix(".fit.json").read_text())
    assert segs[0]["he"] == "עבודת" and segs[1]["he"] == "הסכמות" and "h2" in fit
    assert not any("role_size" in f for f in fit.values())
    assert fit["b1"]["size"] != fit["b2"]["size"]


def test_render_measures_the_book_first(tmp_path):
    """render() over a work folder: every page gets the role sizes, and the
    fit file says what each segment fitted at alone."""
    work = tmp_path / "work"
    for d in ("pages", "layout", "translations"):
        (work / d).mkdir(parents=True)
    for i in (1, 2):
        segs = [seg("s1", [150, 200, 1050, 500], 6), seg("s2", [150, 540, 1050, 840], 6)]
        p, lay = page(work / "pages", segs, name=f"p{i}")
        (work / "layout" / f"p{i}.json").write_text(json.dumps(lay))
        (work / "translations" / f"p{i}.json").write_text(json.dumps(
            {"s1": SENTENCE * 6, "s2": SENTENCE * (6 + 3 * i)}))
    R.render(work)
    for i in (1, 2):
        fit = json.loads((work / "out" / f"p{i}.fit.json").read_text())
        assert fit["s1"]["size"] == fit["s2"]["size"] == fit["s1"]["role_size"]
        assert fit["s1"]["alone"] > fit["s2"]["alone"]


def test_older_layouts_without_direction_gutter_or_head_streams():
    """Extractor 1 and 2 layouts: no "direction" (read from the source
    script), no "gutter" on a wide spread photo (its middle is the fold), and
    heads with no stream (still sized with the page's text)."""
    he = "אבג"
    segs = [seg("l1", [100, 60, 300, 100], he="Chapter", role="head", stream=None, height=40),
            seg("l2", [350, 60, 550, 100], he="One", role="head", stream=None, height=40),
            seg("r1", [1300, 60, 1500, 100], he="Laws", role="head", stream=None, height=40),
            seg("r2", [1550, 60, 1750, 100], he="Prayer", role="head", stream=None, height=40)]
    for s in segs:
        s["text"] = he
    lay = {"segments": segs, "size": [2000, 1400]}
    rows = S.head_rows(lay)
    assert sorted([s["id"] for s in r["pieces"]] for r in rows) == [["l2", "l1"], ["r2", "r1"]]
    # one page, heads without a stream: sized from the body text
    body = seg("b", [150, 200, 1050, 600], 8, he=SENTENCE * 12, stream="0:0")
    head = seg("h", [400, 60, 800, 100], he="Running head", role="head", stream=None, height=40)
    lay = {"segments": [head, body], "size": [1200, 1600], "direction": "rtl"}
    plan = S.role_targets(lay, lay["segments"], {"h": 90, "b": 30})
    assert plan["h"][0] == int(S.HEADING_MAX * 30)


def test_hand_set_right_edge_and_uniform_pages_keep_their_size_rules(tmp_path, monkeypatch):
    """A one-line segment whose right edge was set by hand does not run on to
    its column's edge; a page with "uniform" notes is left to that option."""
    short = seg("s", [150, 640, 400, 680], he="Short line", stream="0:0")
    short["x1"] = 400
    segs = [seg("b1", [150, 200, 1050, 600], 8, he=SENTENCE * 6), short]
    img, lay = page(tmp_path, segs)
    seen = {}
    real = R.typeset

    def spy(im, sg, *a, **kw):
        seen[sg["id"]] = kw.get("widen_to")
        return real(im, sg, *a, **kw)

    monkeypatch.setattr(R, "typeset", spy)
    R.render_page(img, lay, tmp_path / "o.jpg", ltr=True)
    assert "s" in seen and seen["s"] is None
    segs = [seg("a", [150, 200, 1050, 400], 4, he=SENTENCE * 3), seg("b", [150, 500, 600, 700], 4,
                                                                    he=SENTENCE * 3, stream="0:1")]
    img, lay = page(tmp_path, segs, name="u", options={"uniform": True})
    rgb = np.array(Image.open(img).convert("RGB"))
    _, _, _, _, manual = R._prepare(lay, rgb, True)
    assert manual == {"a", "b"}
