# Reading website (DafLingo)

The reading website is called **DafLingo**. Read your scanned and translated books in a web browser, on a computer, tablet
or phone.

* Desktop app: **Website** (makes the site for every book in the library and
  opens it in your browser).
* Command line: `python -m preserved_translations website` (library), or
  `python -m preserved_translations website --work <work folder> --title "…"`
  for a single work folder. `-o <folder>` chooses where it is written
  (default: `<library>/_website`).

Make it again after reading, translating or rendering more pages; unchanged
pages are not redone.

## What it shows

* **Library page**: every book with its first page, page count and how much is
  translated. Books that have not been read yet are left out.
* **Reader**, per book:
  * **Original**: the page as scanned.
  * **Translation**: the translated page (made by "Make translated PDF").
  * **Side by side**: each book page beside its translation; a photographed
    spread is cut at the fold into its two pages, as in the facing edition.
    For a Hebrew book the original is on the right.
  * **Text**: each paragraph's text and its translation in two columns
    (good on a phone).
  * **Learn**: tap a word on the original page (or drag across words for a
    phrase; on a phone use "word ›") to see the paragraph's translation, the
    book's glossary terms in it, and the explanation of the word when one was
    looked up in the desktop app's Learn window.
  * **Find**: searches the book's text (vowel points, punctuation and case
    ignored; a Hebrew word is found with its prefixes; an abbreviation is found
    however its marks are typed: רש"י, רש״י or רשי) and jumps to each place.
  * Arrow keys and swiping turn pages (the other way round for Hebrew books);
    the page and view are in the address, so a link opens the same place.

The ☰ button opens **Contents**: the book's own table of contents where the
engine found one (each entry opens the page with that printed number), else
the headings in order, and a box to go to a printed page (`154`, `קנד`). The
printed page number is shown beside the page count. Where the engine
recognised a verse, the Text view and the Learn panel show a **source link**
to that verse on Sefaria; it is an ordinary link, opened only when tapped.

## Private by default

The website is a plain folder: it needs no server, makes no requests to
anything, and never calls an AI model while reading. It stays on your computer
until you copy it somewhere. Opening `index.html` from the folder works.

If you put it online, it holds the books' scans and text, so:

* Only share books you have the right to share.
* Prefer a host that can put a sign-in in front of the folder (for example
  Cloudflare Pages with Cloudflare Access, or a password-protected folder on
  your own web space). The pages ask search engines not to index them, but
  that is not a lock.

A hosted service with accounts and uploads may come later; it would use these
same reader pages.

## Folder layout

```
_website/
  index.html                  the library
  assets/                     reader.js, reader.css, library.css
  books/<book>/
    index.html                the reader
    book.js                   title, languages, pages, glossary
    search.js                 every page's words, for Find
    pages/<page>.js           word boxes, paragraphs, translations, saved glosses
    img/<page>.o.jpg          the scan; <page>.t.jpg the translated page
    cover.jpg
```

Data is in `.js` files (not `.json`) so the site also works when opened from
the disk, where browsers do not let a page read its own JSON files.
