# Book package (from the Sefer Scanner iPhone app)

The iPhone app [Sefer Scanner](https://github.com/gav1256/sefer-scanner) owns
this format; its README ("The book package") is the reference. This is what
the desktop app and `python -m preserved_translations import` read.

A package is a `.zip` (shared from the phone by AirDrop, Files, email, Drive)
holding one folder:

```
<slug>/
  book.json                 manifest
  pages/<slug>_001.png ...  one flattened, single page per image, in reading order (300 DPI)
  <slug>.pdf                optional: the same pages as a PDF
```

`book.json`:

| key | meaning |
|---|---|
| `format` | `"sefer-book"` |
| `format_version` | `1`. A higher number is refused with "update the app". |
| `title`, `slug` | book title; folder/file name |
| `language` | language of the book: `"he"`, `"en"` (`"unknown"` reserved) |
| `reading_direction` | `"rtl"` or `"ltr"` |
| `pages` | `[{"page": 1, "file": "pages/<slug>_001.png"}, ...]`; `file` is left out in a PDF-only package |
| `pages_are_single` | `true`: pages are already split and flattened, so the translator does not split them at a fold or dewarp them again |
| `dpi`, `page_count`, `look`, `grayscale`, `made_by`, `exported` | information only |

Unknown keys are ignored. The importer also accepts a zip without the top
folder, JPEG pages, a PDF-only package, a plain PDF, or loose page images
(ordered by file name, also inside sub-folders, as vFlat exports them).
A PDF's own OCR text layer, if it has one, is compared with ours; see
[DESKTOP.md](DESKTOP.md). Zips that write outside their folder, contain links,
or unpack to more than 8 GB are refused.

On import the book gets its own folder in the library:
`book.json` (our record), `source/` (the package as it came) and `work/`
(the pipeline's work folder: `pages/`, `layout/`, `translations/`, `out/`).
