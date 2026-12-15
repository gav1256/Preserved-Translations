# Tools

## eval_rebuild.py: a score for the clean rebuild

Measures what `preserved_translations rebuild` makes (page models, the PDF and its text layer, the Word
file) against synthetic pages whose truth is exact. Use it before and after a change to `rebuild/`.

1. Make the pages once, from the Sefer Scanner repository (texts come from Sefaria and are cached outside
   any repository; fonts: culmus and Noto Rashi Hebrew):

       python tools/layout_corpus/synth.py /tmp/syn

   That writes `/tmp/syn/<book>/pNNN.jpg` and `pNNN.gt.json` for 19 books in four families: prose, two
   columns, a Talmud page, Chumash with Rashi.

2. Read, rebuild and score (needs `sefer_ocr` and tesseract; about a minute a book):

       python tools/eval_rebuild.py run --syn /tmp/syn --out /tmp/rb-eval/before --translation

   `--books a,b` or `--books all` chooses the books (default: one of each family), `--pages N` the pages of
   each (default 3), `--fresh` reads the pages again. `--translation` also sets a made-up English
   translation 1.8 times as long and reports the type size it came out at, and scores the flowing edition
   (`rebuild --flow`). The table has one column per
   book; `OUT/summary.json` and `OUT/<book>.json` hold everything.

3. One work folder that is already rebuilt:

       python tools/eval_rebuild.py score --work WORK --gt /tmp/syn/<book>

Keep OUT outside the repository: no page image or book text belongs in it.

What the main numbers mean (1.0 is best unless said):

| number | meaning |
|---|---|
| `ocr_cer` | error of the text the rebuild was given (not the rebuild's fault) |
| `role_acc` | page model: head, page number, heading, body told apart |
| `pdf_line_recall`, `pdf_iou`, `x_extent_err` | lines of the PDF found where the printed lines are |
| `size_ratio_med`, `size_within_10pct` | type size against the printed size (1.0 = same) |
| `font_family_acc`, `bold_acc` | square, Rashi or pointed face, and weight, as printed |
| `pdf_cer`, `rebuild_cer_vs_ocr` | error of the PDF's text layer (0 is best); the part the rebuild added |
| `copy_order_lis`, `phrase_search_hit` | copy order within a stream; a two-word search finds its line |
| `ink_ratio`, `density_corr` | blackness and placement of the rendered page against the scan |
| docx `para_order_lis`, `sect_bidi`, `page_start`, `page_fmt`, `rashi_face` | the Word file: order, direction, page numbering, Rashi face |
| pdf `title`, `lang`, `r2l`, `page_labels` | the PDF's catalog |
| translation `dominant_pt`, `under_8pt` | size most of the translated text is set in; share under 8 pt |
| flow `body_pt`, `min_pt`, `under_8pt`, `flow_pages` | the flowing edition of the translation: its sizes and page count |
| flow `text_cer`, `paragraphs_found`, `order_lis` | its PDF text against the translation it was given (0 / 1 / 1 is best): all there, in order |
| flow `spans_outside_block`, `lines_set_smaller` | text outside the text block; lines that had to be set smaller (0 is best) |
| flow `source_marks`, `search_hit` | printed-page notes in the margin (one per printed page); a three-word phrase is found |
| flow `docx_word_f1`, `docx_headings` | the flowing Word file: its words against the translation; paragraphs in Title/Heading styles |

Known limits: `baseline_err_em` is biased (truth boxes include descenders); a running head in pieces
comes back from the PDF as one line, which costs `pdf_line_recall`; the synthetic pages have no frames,
drop caps, contents pages or footnote markers.

## eval_translation.py: a score for the translation

Passages that have a published English translation go through the app's own translate path
(`translate.translate()`: the same prompt, translation type, glossary, chunking, retries and free check)
with the provider you choose, and what comes back is scored. Use it before and after a change to
`prompt.py`, `styles/`, `translate.py` or the choice of model.

The repository holds no text: `tools/translation_eval/refs.json` names the passages (Sefaria refs in
seven genres: Chumash with Rashi, Mishnah, Gemara, Midrash, halacha, mussar and Chassidut, responsa),
`manifest.json` records the version, licence, size and a hash of each. Texts, translations and the
judge's answers are kept in `~/.cache/preserved-translations/translation-eval` (`--cache`).

1. Fetch the passages once (166 of them; only versions under a free licence: public domain, CC0,
   CC-BY, CC-BY-SA, CC-BY-NC; the first Sefaria segments of each ref, 150 to 1500 Hebrew letters):

       python tools/eval_translation.py fetch

   **Tuning set and held-out set.** `refs.json` "tune" names the passages a prompt may be tuned on
   (their errors read, rules written from them): the 65 of round 10. Every other passage (101) is
   held out, and `run` scores **the held-out ones by default**, in the order `refs.json` has them, so
   `--per-genre 4` is the head of `--per-genre 8`. `--split tune` scores the tuning set, `--split all`
   both, with a line for each; a run with no held-out passage says so. Report the held-out line.
   Add new passages at the end of a genre (held out); do not read the judge's findings on held-out
   passages when writing a rule. `fetch` also writes `fingerprints.json` (hashes of word triples of
   the published translations, no text), and a test checks every example sentence of the prompts
   against it: an example that shares half its word triples with one passage was taken from it.
   `python tools/eval_translation.py leaks` checks the same against the texts in the cache and
   every kept translation of a model (where an example copied out of a judged run would show).
   One example is known to be from a passage and is listed in the test with the reason (the lead words
   of the first Rashi in rule 3; both passages that have them are in the tuning set).

2. Translate, score, and have a model judge (the key of the provider in the environment, as for the app):

       python tools/eval_translation.py run --provider gemini --model gemini-pro-latest \
           --per-genre 5 --judge --jobs 5 --max-requests 40 --max-judge-requests 40 --out /tmp/tr-eval/base

   `--style shiurim`, `--glossary PACK`, `--chunk-chars N`, `--edit-pass`, `--audit-pass` are the app's
   own switches; `--convention divine_name=g-d --convention names=english` sets the book's conventions
   (the default is what the app gives a new book). `--noise 0.03` sends the text as a scan might be read (no vowel points, 3% of the letters
   swapped for a look-alike, lost, or a word broken); `--strip-points` only takes the points off.
   `--markers` plants note markers in every passage the way the page reader marks them (a raised numeral
   about every 22 words) and reports how they come back: in the translation as sent, put back by the
   program, in order, how far from their place, at the end of a clause where they closed one.
   `--lang-hints` gives the Gemara passages the paragraph language the page reader finds (`lang: Aramaic`).
   `--profile model` lets the app ask for the book profile itself (one more request per passage; the
   default gives title and genre from Sefaria). A translation is kept per configuration and passage
   and a judge's answer per request, so a second run costs only what changed; `--fresh` asks again.
   `--skip N` leaves out the first N passages of each genre of the chosen set and takes the next ones.
   With the Claude key (`--provider anthropic --judge-provider anthropic --judge-model claude-sonnet-5-5`)
   the run ends with a line of tokens and cost per model, also added to `CACHE/spend.jsonl`; the judge's
   requests stand on their own line ("claude-sonnet-5-5 (judge)"), so the cost of translating is read apart.
   A judge is kinder to translations made by its own model (round 11: Sonnet found 17 errors in Sonnet's
   translations and 19 in Opus's; Opus found 24 and 11 in the same ones): when two models are compared,
   judge both with a model that made neither, or with both and report both.
   Each passage's row has `check_found`: what the free check found on any answer (the reason for a
   second request, which is otherwise lost when the second answer passes).
   `OUT/summary.json` has numbers and refs only; `OUT/results.json` also holds the texts and the
   judge's error list: keep OUT outside the repository.

3. Does the judge see errors? Plant one known error in each translation of a judged run (a sentence
   dropped, a number changed, a ruling or negation flipped) and count what it finds:

       python tools/eval_translation.py calibrate --from /tmp/tr-eval/base --n 12

4. Two runs side by side: `python tools/eval_translation.py compare /tmp/tr-eval/base /tmp/tr-eval/new`
   When both folders have `results.json`, the free scores of both runs are worked out again with
   today's rules and the second run's conventions, over the passages both have, so an old run is
   measured the same way as the new one (the judge's numbers are the kept ones).

5. How far does the score move with nothing changed? Translate the same passages again with the same
   wording (`--take 2`, `--take 3`: kept beside the first) and set the runs side by side:

       python tools/eval_translation.py spread /tmp/tr-eval/take1 /tmp/tr-eval/take2 /tmp/tr-eval/take3 --write

   `--write` keeps the numbers (no text) in `translation_eval/spread.json`. Round 12, Opus, 24 held-out
   passages, judge Sonnet: 1, 4 and 10 judged errors (0, 1, 2 major) in three runs of one wording.

6. Is a change of wording better? Run the new wording with `--against OLD_OUT`. The tool says "better"
   only when both runs were translated afresh and within `--fresh-hours` (24) of each other, by one
   translator, under one judge, on the same held-out passages, with two different wordings, and the
   new run has fewer errors by more than two runs of one wording differ (`spread.json`, carried over to
   the number of passages). Otherwise it prints "no verdict on the change" with the reasons, or "not
   shown to be better", and ends with exit code 3. The old wording is run through today's tool with
   `--code-of REV` (the `preserved_translations` of that commit, unpacked under `CACHE/code/`):

       python tools/eval_translation.py run ... --code-of HEAD~1 --take 2 --out /tmp/tr-eval/old
       python tools/eval_translation.py run ... --take 2 --against /tmp/tr-eval/old --out /tmp/tr-eval/new

   (`--take 2` on both, so neither is an answer kept from another day.)

7. A judge that made neither translation. `run --from-run OUT --judge --judge-model M` translates
   nothing: it puts another judge over the translations a run kept. `agree` then counts the errors
   several judges report at the same place (same paragraph, quoted words in common):

       python tools/eval_translation.py agree OPUS-by-sonnet OPUS-by-opus OPUS-by-fable \
           --with SONNET-by-sonnet SONNET-by-opus SONNET-by-fable --need 2

   `calibrate` also writes `calibration-<judge>.json`; `agree --calibration A.json B.json` counts the
   planted errors every judge caught.

| number | meaning (1.0 or 100 is best unless said) |
|---|---|
| `det` | 0-100, mean of the free checks below that apply |
| `ids`, `len ok` | paragraphs that came back; paragraphs inside `check.py`'s length band |
| `len` | English letters per Hebrew letter (about 1.3 to 2.2 for a close translation) |
| `cites`, `ref nums` | bracketed source references kept; their chapter, verse and daf numbers found as digits |
| `nums`, `no heb` | digits of the source kept; paragraphs with no Hebrew letters left in the English |
| `gloss` | fixed glossary terms (type + packs) rendered as fixed |
| `consistency` | recurring names and terms (a probe list) written one way across the passages |
| `refs added` | references the translation gives that the source does not (count per passage, not scored) |
| `conv` | paragraphs that keep the book's conventions (`book.json` "conventions": no "God" in a book that writes Hashem, no "Moses" in one that writes Moshe); not scored |
| `lead` | paragraphs that do not open in Hebrew letters (lead words of a commentary translated); not scored |
| `garbled` | words that are not words, per passage: half in Hebrew letters, two run together, a small word twice (`check.garbled_words`); not scored |
| `chrF`, `chrF++` | closeness to the published translation: a trend line only (some published versions are elucidated and two to four times as long) |
| `mqm`, `err/1000w` | the judge: 100 less weighted errors per 100 source words; weighted errors per 1000 source words (minor 1, major 5, critical 10) |
| `overall` | mean of `det`, `mqm` (when judged) and `consistency` |

The judge sometimes lists a point and says in the same breath that it is no error; such entries are not
counted (`parse_errors`).

Known limits: each passage is its own little book, so `consistency` measures the prompt's conventions,
not the book glossary; a judge of the same model family as the translator is lenient with it (use
another family when you have its key); `ref nums` reads Hebrew numerals by rule and can miss.
