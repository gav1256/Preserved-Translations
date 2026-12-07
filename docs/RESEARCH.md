# Reading any book accurately: research notes

Goal: read photographed or scanned books in any layout (spreads, columns,
verses, footnotes, margin notes, handwriting, pictures, Hebrew and mixed
scripts), translate them, and keep the page as it was. This file surveys the
methods for each stage, says what this repository adopts, and records what
was measured on the sample book (*The Messianic Temple*, 122 phone photos of
two-page spreads).

## How accuracy was measured

`tools/eval_ocr.py` compares the extractor's output with hand-checked
reference text: every English word of two spreads, and every Hebrew word of
the verses on one of them. (The reference text is the book's own text, so it
is kept with the scans in the project folder, not in this public
repository; the tool takes any manifest of pages and reference files.)

* **English word F1**: bag-of-words precision/recall over the segments the
  pipeline will translate. A missed word usually means English that would
  be left on the page untranslated; an extra word is an OCR misreading.
* **Hebrew word F1**: the same for the kept Hebrew segments (pesukim), with
  vowel points ignored. These are left untouched when translating English
  to Hebrew, but their text matters when the source book is Hebrew.

| Spread | Measure | Extractor 1 (old) | Extractor 2 (new) |
|---|---|---|---|
| pp. 34-35 (curved page, pencil numbers) | English word F1 | 0.960 | **0.981** |
| pp. 56-57 (verses, figures, captions) | English word F1 | 0.972 | **0.978** |
| pp. 56-57 | Hebrew verse word F1 | 0.54 | **0.95** |

In error terms, English OCR errors fall by about half on the curved spread
(4.0% to 1.9%) and Hebrew verse errors from 46% to 5%.

Whole sample book (122 photos, no reference text, so proxy measures):

| Measure | Extractor 1 | Extractor 2 |
|---|---|---|
| English words read as dictionary words | 97.30% | 97.58% |
| Hebrew words read in kept segments | 2,041 | 8,292 |
| Full-width lines left unread (`skip`) | 479 | 235 |
| Photos turned the same way | | 122 of 122 |
| Spreads split at the fold | | 112 (the rest are single pages and front matter) |
| Pages straightened (curl over 0.25 letter heights) | | 170 of 234 |

What each change contributed, on the same pages (English word F1, pp. 34-35 /
pp. 56-57; Hebrew F1 for the last row):

| Change | Result |
|---|---|
| Old extractor | 0.960 / 0.973 |
| + lighting normalisation only | 0.957 / 0.972 (no gain by itself) |
| + per-page OCR of spreads only | 0.947 / 0.976 (no gain by itself) |
| + dewarp each page, then OCR it | 0.970 / 0.978 |
| + dewarp + lighting normalisation | 0.980 / 0.979 |
| Hebrew verses: tesseract `eng+heb` on the page | 0.54 |
| Hebrew verses: re-read with `heb` only | 0.70 |
| Hebrew verses: re-read with `heb`, vowel points removed | 0.87 |

The remaining English errors are mostly the book's italic font, whose `h`
looks like `b` (`Abrabam`, `Torab`). They do not reach the translation,
because the translator reads the page image and uses OCR text only as a
guide, but they show the limit of tesseract on unusual fonts (see VLM OCR
below).

## Stage by stage

### 1. Page geometry: orientation, spreads, curl

Phone photos of open books are rotated, cover two pages, and curve towards
the spine, so lines bend; OCR then splits or drops the bent lines.

* **Orientation**: tesseract OSD (`--psm 0`) with a second check for
  upside-down pages, then a projection-profile deskew. Already in place.
* **Spread splitting**: find the fold as the emptiest column in the middle
  third of the photo, with text on both sides. Adopted (`find_gutter`).
  Learned alternative: BookNet (2026) rectifies both pages of a spread
  together with cross-page attention [1].
* **Dewarping**, three families:
  * *Text-line models*: fit a smooth surface to the bend of detected text
    lines and remap. Matt Zucker's `page_dewarp` uses a cubic-sheet 3-D model
    [2] [3]. It works on text pages, but returns a cropped, black-and-white
    page, so it loses pictures, colour and margin notes. **Adopted** in a
    light form (`preprocess.dewarp`): a robust polynomial displacement
    surface fitted to the text-line curves of each page, applied to the
    colour image without cropping. CPU only, about 5 s a page, no model to
    download, and skipped on flat pages.
  * *Learned grid models*: UVDoc predicts a coarse 2-D/3-D grid and is small
    enough for CPU, with weights on GitHub [4] [5]; DocTr, DocGeoNet and
    newer models (DvD, a diffusion model [6]; axis-aligned dewarping [7];
    TADoc [8]) score better on the DocUNet benchmark. Worth adding as an
    optional backend for strongly curled or folded pages, where the text-line
    model has too little straight text to fit (title pages, picture pages).
  * Commercial scanners (and good practice when photographing) avoid most of
    the problem: flatten the book under glass, shoot straight down.

Extractor 2 builds on the page-structure step adapted from the `rh` scan
reader (spine and column gutters, roles, type size): it runs that step on
each page of a spread separately, after dewarping.

### 2. Layout: what is text, picture, caption, footnote, margin note

* **Tesseract page segmentation** (in use): good on plain columns, weak on
  text over pictures, captions beside figures and mixed-direction lines.
* **DocLayout-YOLO** [9] [10]: fast YOLO detector trained on diverse
  synthetic documents; classes include title, plain text, figure, caption,
  table, formula, footnote. A study on historical documents found
  YOLO-family and transformer detectors each win on different layouts [11].
  Recommended next step: use its boxes as the segment regions, and OCR
  inside them.
* **Surya** [12]: layout, reading order, line detection and OCR in one
  package; code Apache-2.0, weights free for personal use and small
  companies only; needs a running model server for the newest version.
* **PP-DocLayout / PaddleOCR-VL** [13]: layout model plus a 0.9B VLM;
  currently tops OmniDocBench (92.9) ahead of MinerU2.5 (90.7), dots.ocr
  (88.4) and Gemini 2.5 Pro (88.0). Hebrew support is not documented.
* **MinerU, Marker, Docling, olmOCR** [14]: full PDF-to-Markdown
  converters. Good for born-digital PDFs and reading text out, but they
  throw away the page geometry this project must keep, so they are
  references, not replacements.
* **Mixed-script lines** (a Hebrew word inside an English heading): adopted
  a word-level rule, so a line is translated when it has confident real
  English words, and kept when the "English" is Hebrew misread as Latin.

### 3. Text recognition

* **Tesseract** `eng+heb` (in use). Known weak spots, all seen on the sample:
  pointed Hebrew (nikud, cantillation), italic fonts, curved lines.
  * Pointed verses: tesseract's Hebrew model is trained on unpointed text.
    Removing the small marks before OCR (adopted, `strip_points`) raised
    Hebrew word F1 from 0.54 to 0.87.
  * `tessdata_best` models are more accurate than the packaged `fast`
    ones; `--tessdata-dir` lets the pipeline use them, or any other model.
  * **DictaRashi** (Dicta, 2026) [15]: a tesseract model for Rashi script,
    0.86% CER against about 34% for stock tesseract Hebrew and better than
    the frontier LLMs tested. Free for non-commercial use. It plugs straight
    in with `--tessdata-dir` and `--langs eng+heb+<model>`, and is the right
    choice for Torah books with Rashi-script commentary.
* **Kraken / eScriptorium**: trainable line recognisers with right-to-left
  support; the route for manuscripts and handwriting, where a few dozen
  corrected pages train a model for one hand.
* **VLM OCR** (Claude, GPT, Gemini, Qwen-VL, olmOCR, GOT-OCR, dots.ocr,
  PaddleOCR-VL): reads fonts, italics, footnotes and handwriting far better
  than tesseract, but gives no reliable word positions. This pipeline
  already uses the best of both: tesseract finds *where* each segment is, and
  the vision model reads and translates the segment *from the image*, so OCR
  misreadings (like the italic `b` for `h`) do not reach the translation.

### 4. Handwriting and reader's marks

* Coloured pen and highlighter: separated by colour and put back on top of
  the new text (already in place in `render.py`).
* Pencil notes in the margin: OCR marks them as short, low-confidence words;
  the extractor trims them from text lines so they are not erased.
* Learned option for harder cases: a handwriting class in the layout model
  (DocLayout-YOLO can be fine-tuned with a few hundred boxes), or Kraken's
  line segmenter, which separates handwritten from printed lines.

### 5. Erasing and re-typesetting

* Current: OpenCV inpainting of the paper behind the erased text. Fine for
  plain paper.
* **LaMa** (big-lama) [16]: learned inpainting that holds up at high
  resolution; the choice when text sits on photos, gradients or coloured
  banners (like the chapter headers in the sample). Needs PyTorch and a
  200 MB model.

## Practical notes

* Tesseract's OpenMP threads thrash when several pages are OCR'd at once: a
  page took over 20 minutes instead of 10 seconds. The extractor now sets
  `OMP_THREAD_LIMIT=1` (the documented fix) unless it is already set.
* Cost: extractor 2 takes about 20-40 s a spread on one CPU core (dewarping
  about 5 s a page), against 10-20 s for extractor 1.

## What to adopt next, in order

1. A layout detector (DocLayout-YOLO) for regions, keeping tesseract for word
   boxes inside them: fixes captions, text over pictures and footnotes.
2. LaMa inpainting for text over pictures and banners.
3. UVDoc as a second dewarper for pages with little text or strong folds.
4. DictaRashi or Kraken models when a book has Rashi script or handwriting.

## References

1. BookNet: Dual-Page Book Image Rectification via Cross-Page Attention. https://arxiv.org/html/2601.21938v1
2. M. Zucker, Page dewarping (2016). https://mzucker.github.io/2016/08/15/page-dewarping
3. page-dewarp (maintained Python package). https://github.com/lmmx/page-dewarp
4. UVDoc: Neural Grid-based Document Unwarping. https://arxiv.org/abs/2302.02887v2
5. UVDoc code and weights. https://github.com/tanguymagne/UVDoc
6. DvD: generative document dewarping via coordinates-based diffusion. https://arxiv.org/html/2505.21975v2
7. Axis-Aligned Document Dewarping. https://arxiv.org/html/2507.15000v2
8. TADoc: Robust Time-Aware Document Image Dewarping. https://arxiv.org/html/2508.06988v1
9. DocLayout-YOLO. https://arxiv.org/html/2410.12628v1
10. DocLayout-YOLO paper page. https://huggingface.co/papers/2410.12628
11. From Codicology to Code: transformer and YOLO detectors for historical layout. https://arxiv.org/pdf/2506.20326
12. Surya (OCR, layout, reading order). https://github.com/datalab-to/surya
13. PaddleOCR-VL. https://arxiv.org/pdf/2510.14528
14. MinerU2.5. https://arxiv.org/pdf/2509.22186
15. DictaRashi: a state-of-the-art OCR model for Rashi script. https://arxiv.org/pdf/2611.29760
16. LaMa: Resolution-robust large mask inpainting with Fourier convolutions. https://github.com/advimman/lama
