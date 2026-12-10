# Layout corpus: many sefer pages with exact ground truth

Wikimedia scans could not be fetched from the build machine, so this
generates sefer pages from Sefaria text instead and scores extractor 3 on
them. Nothing from a book is kept in the repo: texts are fetched when
`synth.py` runs and cached in `~/.cache/sefaria-texts`.

* `synth.py OUT` sets 68 pages in 17 books, right to left and justified, the
  way sefarim are printed: one-column prose with chapter headings and
  footnotes (Mesilat Yesharim), two columns with siman headings and seif
  letters (Kitzur Shulchan Aruch), Vilna-style Talmud pages (Gemara in the
  middle, Rashi and Tosafot in Rashi script round it, column titles, the
  daf at the corner), and Chumash with Rashi in two columns below. Running
  heads come in pieces with the page number (digits or Hebrew letters) at
  the outer corner. Each page is then made about as clean as a vFlat scan
  (a hair of skew, soft focus, noise, paper tone, uneven light, JPEG).
  `pNNN.gt.json` has every printed line: text, box, stream, paragraph
  (ids run across columns and pages) and role.
* `eval_layout.py SYNTH WORK` scores lines found, lines read across a
  gutter, stream assignment, reading order, paragraph breaks, paragraphs
  joined over a column and over a page, head and heading roles, the
  running head's word order, page numbers, and OCR error rate.

## Results (all 68 pages)

| | first run | after this round's fixes |
|---|---|---|
| lines found | 97.6% | 97.7% |
| lines read across a column gutter | 3.4% | 1.2% |
| lines in the right stream | 87.6% | 96.1% |
| reading order | 96.6% | 98.3% |
| paragraph break F1 | 85.9 | 90.9 |
| paragraph joined over a column break | 21% | 50% |
| false headings (lines) | 152 | 52 |
| running head words in reading order | 76.5% | 97.1% |
| OCR character errors, square / Rashi script | 1.4% / 15.5% | 1.3% / 10.7% |

Still weak: paragraphs carried over a column or a page break (page links
25% recall), headings in two-column pages, short commentary lines taken
for headings on Chumash pages, and page numbers OCR drops (a lone digit).
