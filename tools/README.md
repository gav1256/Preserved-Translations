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
   translation 1.8 times as long and reports the type size it came out at. The table has one column per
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

Known limits: `baseline_err_em` is biased (truth boxes include descenders); a running head in pieces
comes back from the PDF as one line, which costs `pdf_line_recall`; the synthetic pages have no frames,
drop caps, contents pages or footnote markers.
