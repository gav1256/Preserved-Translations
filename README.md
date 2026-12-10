# Preserved Translations

Translate photographed or scanned books into another language (built for
English → Hebrew) **while keeping each page as it was**: photos, diagrams,
Hebrew verses, page layout and the reader's handwritten marks stay in place,
and only the English text is replaced, Google-Lens style, by a typeset
right-to-left translation.

## How it works

1. **extract**: renders every PDF page, turns it upright (tesseract OSD),
   straightens small tilts, finds the fold of a two-page spread, straightens
   lines that curve towards the spine (dewarping), evens out the lighting for
   OCR, and runs OCR (tesseract `eng+heb`) on each page of the spread to find
   each text segment. Segments are classed `text` (translate), `keep`
   (already Hebrew, e.g. pesukim) or `skip` (noise in photos). Kept Hebrew is
   read again in Hebrew only with the vowel points removed, which tesseract
   reads far better. `--extractor 1` gives the original extractor, whose
   segment ids match translations made before this change.
2. **translate**: sends the page image plus the segment list to a vision LLM,
   which returns a translation per segment (with `**bold**`, `__underline__`
   for the reader's pen underlines, superscript footnote markers, and merges
   of OCR fragments). The rules are in `preserved_translations/prompt.py`.
3. **render**: erases the English (inpainting the paper), typesets the Hebrew
   right-to-left in the same box (Frank Ruehl CLM, justified, bidi-correct
   numbers and English names), redraws underlines, and puts coloured ink back
   on top.

Everything is kept in a work folder (`pages/`, `layout/`, `translations/`,
`out/`), so a page can be fixed by editing its `translations/*.json` and
rendering again.

## Setup

```
sudo apt install tesseract-ocr tesseract-ocr-heb culmus   # OCR + Hebrew fonts
pip install -r requirements.txt
```

## Use

```
# needs an API key: `ant auth login`, or export ANTHROPIC_API_KEY=...
python -m preserved_translations run "book part 1.pdf" "book part 2.pdf" -o work/ --pdf book-he.pdf
```

`--provider openai` (with `OPENAI_API_KEY`) is the alternative; `--provider
manual` skips the API and renders whatever is in `work/translations/`.

Steps can be run one at a time: `extract`, `translate`, `render`.

### Facing-page bilingual edition

```
python -m preserved_translations render -o work/ --facing --pdf book-bilingual.pdf
```

Like ArtScroll siddurim and Gemaras: each photographed spread is cut at its
fold into single book pages, and every page is followed by its translated
twin, which is the same page with the text replaced in place. So both sides
of an opening have the same margins, headings, pictures and handwriting, and
each translated paragraph sits on the same lines as its source. The book
comes out about twice as long.

For a Hebrew book, the original is on the right of each opening and the
English on the left; for an English book, the original is on the left. The
direction is taken from the source text (`--book-dir rtl|ltr` overrides it),
and the PDF asks viewers to show two-page openings in that direction.
`--spreads` writes one image per opening instead, both pages side by side,
which every viewer shows correctly. If a fold is detected in the wrong place,
put `"_options": {"fold": x}` in that page's translation file (`0` for a photo
of a single page).

Translations into a left-to-right language (Hebrew to English) are set left
to right in a Latin serif, ragged right, with quoted Hebrew read right to
left inside the line; `--direction rtl|ltr` overrides the automatic choice.

Other models: `--tessdata-dir DIR` points tesseract at a folder of extra
models (for example `tessdata_best`, or Dicta's Rashi-script model) to use
with `--langs`.

## Accuracy

`docs/RESEARCH.md` surveys the methods for each stage (dewarping, layout,
Hebrew OCR, vision-model OCR, inpainting), what this repository adopts, and
the measured results. `tools/eval_ocr.py manifest.json` scores the extractor
against hand-checked reference text for any pages you supply.
