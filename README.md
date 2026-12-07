# Preserved Translations

Translate photographed or scanned books into another language (built for
English → Hebrew) **while keeping each page as it was**: photos, diagrams,
Hebrew verses, page layout and the reader's handwritten marks stay in place,
and only the English text is replaced, Google-Lens style, by a typeset
right-to-left translation.

## How it works

1. **extract**: renders every PDF page, turns it upright (tesseract OSD),
   straightens small tilts, and runs OCR (tesseract `eng+heb`) to find each
   text segment. Segments are classed `text` (translate), `keep` (already
   Hebrew, e.g. pesukim) or `skip` (noise in photos).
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
