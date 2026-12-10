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
   reads far better.
   Extractor 3 (the default) then works out the **reading order and the
   paragraphs** from the ink itself (`preserved_translations/flow.py`): it
   finds the text lines and columns, tells a column gutter from a word space,
   groups text by type size into streams (main text, notes; for a Talmud page
   the central text, the commentary columns on either side and the margin
   notes), orders the blocks of each stream in the book's direction (right to
   left for Hebrew), and finds paragraph breaks from short last lines,
   indents, extra space, centred lines and, in Hebrew, the closing `:`. A
   paragraph whose last line is full and has no closing stop is marked as
   running on, and is joined to the first paragraph of the matching stream
   on the next page (`work/flow.json`). `--extractor 2` is the extractor
   before this, and `--extractor 1` the original, whose segment ids match
   translations made with it.
2. **translate**: sends **text only**, never the page images: whole
   paragraphs in reading order, a paragraph that runs over a page joined into
   one, with the book's profile, its glossary, the last few translated
   paragraphs and the text that comes next. The model returns one translation
   per paragraph (with `**bold**`, `__underline__` for the reader's pen
   underlines, and superscript footnote markers), and new recurring terms.
   The translation of a paragraph is then shared back out over the boxes it
   was set in, by their room, on both pages. The rules are in
   `preserved_translations/prompt.py`.
   * `work/book.json`: what the book is (title, author, genre, subject,
     period, style). Written once from the opening pages if it is missing;
     edit it, or pass `--book-notes "..."`. It is sent with every request so
     that a word with two meanings is read the way this book means it.
   * `work/glossary.json`: how the book's recurring terms, names and titles
     are translated. The model adds terms as it meets them; a rendering once
     chosen is kept, and you can edit it. The terms that occur in a request
     are sent with it, so a term is translated the same way throughout.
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

`--source` and `--target` name the languages (default English into Hebrew;
a Hebrew book is read right to left: `--source Hebrew --target English`).

`--provider openai` (with `OPENAI_API_KEY`) is the alternative. `--provider
manual` needs no API: it writes each page's request to `work/requests/` and
waits for an answer in `work/answers/<page>.json` (`{"translations": {...},
"terms": [...]}`), so any chat model can be used by hand; run `translate`
again after adding answers. Pages already in `work/translations/` are kept.

Steps can be run one at a time: `extract`, `translate`, `render`.

Other models: `--tessdata-dir DIR` points tesseract at a folder of extra
models (for example `tessdata_best`, or Dicta's Rashi-script model) to use
with `--langs`.

## Accuracy

`docs/RESEARCH.md` surveys the methods for each stage (dewarping, layout,
Hebrew OCR, vision-model OCR, inpainting), what this repository adopts, and
the measured results. `tools/eval_ocr.py manifest.json` scores the extractor
against hand-checked reference text for any pages you supply.
