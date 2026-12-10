"""vFlat-style PDFs with their own OCR text layer."""
import json

import pymupdf

from preserved_translations import jobs
from preserved_translations.library import Library
from preserved_translations.textlayer import logical_order, merge_line, plausible, reconcile

from .conftest import TEXT, make_page, needs_tesseract


def test_plausible_words():
    assert plausible("Temple") > plausible("Ternp1e")
    assert plausible("שלום") > plausible("םולש")  # final letter at the start = reversed
    assert plausible("ירושלים") > plausible("ירושלימ")
    assert plausible("שלוםabc") < 0.5


def test_visual_hebrew_back_to_reading_order():
    assert logical_order("םולש") == "שלום"
    assert logical_order("ןהכה 12 ק\"רפ") == "פר\"ק 12 הכהן"


def test_merge_keeps_better_word_each_side():
    # our OCR misread one English word on an unsure line: the text layer fixes it
    text, n = merge_line("The Ternp1e courtyard was surrounded", 70, "The Temple courtyard was surrounded")
    assert text == "The Temple courtyard was surrounded" and n == 1
    # the text layer reversed a Hebrew word: ours stays
    text, n = merge_line("the word שלום here", 90, "the word םולש here")
    assert text == "the word שלום here" and n == 0
    # same letters, but the text layer kept the vowel points: take them
    text, _ = merge_line("בראשית ברא", 90, "בְּרֵאשִׁית ברא")
    assert text.startswith("בְּרֵאשִׁית")


def test_reconcile_page_and_reversed_lines():
    layout = {"segments": [
        {"id": "s1", "kind": "text", "text": "The Ternp1e courtyard had gates",
         "lines": [{"text": "The Ternp1e courtyard had gates", "conf": 70}]},
        {"id": "s2", "kind": "keep", "text": "פסוק", "lines": [{"text": "פסוק", "conf": 90}]},
    ]}
    st = reconcile(layout, ["unrelated header line", "The Temple courtyard had gates"])
    s1 = layout["segments"][0]
    assert s1["text"] == "The Temple courtyard had gates"
    assert s1["text_ocr"].startswith("The Ternp1e") and st["words_changed"] == 1
    assert "text_ocr" not in layout["segments"][1] and layout["text_layer"]["matched"] == 1


def _pdf_with_text_layer(tmp_path, wrong_word=None):
    """A scanned-looking page with an invisible OCR text layer, like vFlat writes."""
    img = tmp_path / "scan.png"
    make_page(img, 1)
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, filename=str(img))
    y = 260 * 842 / 1754
    for _ in range(3):
        for line in TEXT:
            t = line.replace("courtyard", wrong_word) if wrong_word else line
            page.insert_text((72, y), t, fontsize=12, render_mode=3)  # 3 = invisible
            y += 52 * 842 / 1754
        y += 40 * 842 / 1754
    pdf = tmp_path / "vFlat_book.pdf"
    doc.save(pdf)
    return pdf


@needs_tesseract
def test_vflat_pdf_import_compares_text_layer(tmp_path):
    pdf = _pdf_with_text_layer(tmp_path, wrong_word="c0urtyard")
    lib = Library(tmp_path / "lib")
    b = lib.import_path(pdf)
    assert b.info["input"] == "pdf" and b.info["text_layer"] is True
    jobs.extract_book(b)
    lay = json.loads(next((b.work / "layout").glob("*.json")).read_text())
    assert lay["text_layer"]["matched"] >= 3
    texts = " ".join(s["text"] for s in lay["segments"] if s["kind"] == "text")
    assert "courtyard" in texts and "c0urtyard" not in texts  # the layer's mistake was not taken


def test_vflat_zip_of_images_in_subfolder(tmp_path):
    import zipfile
    d = tmp_path / "export" / "My Book"
    d.mkdir(parents=True)
    for i in (2, 10, 1):
        make_page(d / f"vFlat_{i}.jpg", i)
    zp = tmp_path / "vflat.zip"
    with zipfile.ZipFile(zp, "w") as z:
        for p in d.iterdir():
            z.write(p, f"My Book/{p.name}")
    b = Library(tmp_path / "lib").import_path(zp)
    assert b.title == "My Book" and len(b.inputs()) == 3
    assert not b.info["pages_are_single"]
