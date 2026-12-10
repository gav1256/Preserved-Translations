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

## Desktop app

`python -m preserved_translations app` opens a Mac/Windows app with a book
library: import a book package from the Sefer Scanner iPhone app (or a PDF),
then read, translate and render with one click. It translates with an API key
(Claude, OpenAI, Grok, Gemini, OpenRouter), a local model (Ollama, LM Studio),
or your Claude/ChatGPT desktop app through MCP. Only the extracted text is
sent to a model, never the page image. See [docs/DESKTOP.md](docs/DESKTOP.md)
and [docs/BOOK-PACKAGE.md](docs/BOOK-PACKAGE.md).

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

Other models: `--tessdata-dir DIR` points tesseract at a folder of extra
models (for example `tessdata_best`, or Dicta's Rashi-script model) to use
with `--langs`.

## Accuracy

`docs/RESEARCH.md` surveys the methods for each stage (dewarping, layout,
Hebrew OCR, vision-model OCR, inpainting), what this repository adopts, and
the measured results. `tools/eval_ocr.py manifest.json` scores the extractor
against hand-checked reference text for any pages you supply.
