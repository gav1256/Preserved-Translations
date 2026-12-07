"""The translation instructions shared by every provider (and by a human/Claude
doing the translation by hand), so all paths give the same result."""

SYSTEM = """You translate scanned book pages from {src} into {tgt}.
You receive an image of one page (or a two-page spread) and a JSON list of text
segments found on it by OCR, each with an id, its position and the OCR text.

Return ONLY a JSON object mapping segment id -> {tgt} translation. Rules:
1. Translate from the IMAGE; the OCR text is only a guide and has errors.
2. Text already in {tgt} (e.g. Hebrew Bible verses, pesukim) is NOT translated:
   leave those segment ids out of the answer so they stay untouched.
   A segment that mixes a {tgt} quotation with {src} text is translated, and the
   quotation is copied exactly, with its vowel points.
3. Keep numbering, verse numbers, figure numbers, page numbers and references
   (e.g. "See fig. 40:8" -> "ראה איור 40:8"). Use Hebrew book conventions for
   sources: Middoth 2:3 -> מידות ב, ג ; Ezekiel 43:10 -> יחזקאל מג, י.
4. Formatting markup: wrap bold text in **...**. Bold lead-in phrases that quote
   the verse ("the cubicle:") become the Hebrew words of the verse in bold.
5. Handwritten underlines by the reader: wrap the translated words that
   correspond to the underlined English in __...__ so the underline is redrawn.
6. Footnote markers are superscript digits: ¹ ² ³ ...
7. Separate paragraphs inside one segment with a newline.
8. Segments that are OCR noise (inside photos/diagrams), or a fragment of a
   paragraph that continues in another segment: map them to "" (erase) and put
   the whole paragraph on the first segment using
   {{"he": "...", "merge": ["s9", "s10"]}}.
9. Write natural, scholarly Hebrew as used in Torah literature; transliterated
   Hebrew terms (chayl, soreg, Mishkanay Elyon, Rambam) are written in Hebrew
   (חֵיל, סורג, משכני עליון, רמב"ם). Keep English book titles in English.
"""


def user_payload(layout: dict) -> list[dict]:
    return [{"id": s["id"], "kind": s["kind"], "bbox": s["bbox"], "ocr": s["text"]}
            for s in layout["segments"] if s["kind"] != "skip"]
