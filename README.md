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
   paragraphs** from the ink itself (`sefer_ocr/flow.py`): it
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
   * **Requests in chunks**: a page goes out as a few whole paragraphs per
     request (3,500 source characters for shiurim, 6,000 otherwise, 2,500 for
     local models; `--chunk-chars` or Settings → Text per request). A
     paragraph longer than that is sent in parts cut at sentence ends and
     joined again. The glossary, the book profile, the established terms
     already glossed and the paragraphs just translated go with every
     request, so the book reads as one. A reply that is cut off or not JSON
     is asked again in halves; paragraphs left out are asked again once.
   * **Translation type** (`--style`, in the app next to "into"):
     `general` (any language pair) or `shiurim`: shiurim, sichos and
     Chassidic seforim in Hebrew with Yiddish into fluent, publishable Torah
     English (fidelity rules and house style in
     `preserved_translations/styles/shiurim.py`).
   * **Book glossaries** (`--glossary amshinov`, in the app beside the type):
     fixed names and spellings for one circle of books. Built in: Amshinov.
     Add your own as `glossaries/<name>.json` in the app's settings folder
     (`{"label", "description", "rules": [...], "terms": [{"source",
     "target"}]}`).
   * **Second passes** (optional, API back-ends; `--edit-pass`,
     `--audit-pass`, or Settings): an editor request that corrects each
     draft against the original, and a checker request whose minimal
     corrections are applied and whose doubts go to `work/audit/`.
   * `work/book.json`: what the book is (title, author, genre, subject,
     period, style). Written once from the opening pages if it is missing;
     edit it, or pass `--book-notes "..."`. It is sent with every request so
     that a word with two meanings is read the way this book means it.
     Its `"conventions"` are the choices that must be the same on every
     page of one book; a new book in Hebrew letters going into English
     starts with the defaults (first choice of each), and you can change any
     of them before translating, or write a sentence of your own instead:
     `"divine_name"`: `hashem` (Hashem, G-d for אלהים, never God / the Lord),
     `g-d`, `god`; `"names"` (people): `hebrew` (Moshe, Yitzchak) or `english`
     (Moses, Isaac); `"places"`: `english` (Israel, Egypt) or `hebrew` (Eretz
     Yisrael, Mitzrayim), and when a book has no `"places"` they go the way
     of its `"names"`; `"terms"`: `hebrew` (mitzvah, Shabbat, teshuvah) or `english`
     (commandment, Sabbath, repentance); `"pronunciation"`: `sephardi`
     (Shabbat) or `ashkenazi` (Shabbos); `"references"`: `as_source` (only
     the references the book prints) or `add_in_brackets` (a reference the
     translator supplies goes in [square brackets]); `"supplied_words"`:
     `brackets` (a word English needs that the source leaves unsaid goes in
     [square brackets]) or `plain` (no brackets: a reader's edition; still
     nothing is added that the source does not say). In the app these are
     the book's **Names and terms…** button. The `shiurim` type has
     its own house style for these (Hashem, Ashkenazi forms). A paragraph
     that breaks a listed choice ("God", "Moses") is asked for once more and
     then listed in `work/audit/flags.json`, like the other free checks.
   * `work/glossary.json`: how the book's recurring terms, names and titles
     are translated. The model adds terms as it meets them; a rendering once
     chosen is kept, and you can edit it. The terms that occur in a request
     are sent with it, so a term is translated the same way throughout.
     After each page the uses are counted without a model
     (`work/audit/terms.json`: paragraphs that have the term, and how many
     have its rendering); another rendering the model proposes later is
     noted on the entry (`variants`), and `terms.conflicts(book)` lists the
     terms to look at. `terms.change_term(book, source, target)` corrects a
     term: the old rendering is replaced where it stands as written, and
     `terms.retranslate(book, source, provider=...)` asks again only for
     the paragraphs that still lack it. In the app this is **Book → Word
     list…**: each line shows *Kept* (3 of 5) and *Also written*; a word to
     look at is marked, with what a change would take (replaced at once in
     N paragraphs, M to translate again). Save puts a changed wording in
     place and offers to translate only the paragraphs left.
   * `work/notes.json`: the book's note markers and the notes they call.
     A raised marker the page reader found is sent to the model as `[^x]`
     (`[^יב]`, `[^3]`) and the number a note opens with as `[^x]:`; each has
     to come back once, in order. A translation that loses one is asked for
     again; one that still lacks it gets the marker put back near its place
     and is listed in `work/audit/flags.json`. Each marker is linked to its
     note, also when the note is at the foot of the next page or was read
     into the main text. The translation files keep the tokens; the pages
     show a raised number, and the flowing edition makes footnotes of them.
3. **render**: erases the English (inpainting the paper), typesets the Hebrew
   right-to-left in the same box (Frank Ruehl CLM, justified, bidi-correct
   numbers and English names), redraws underlines, and puts coloured ink back
   on top.

Everything is kept in a work folder (`pages/`, `layout/`, `translations/`,
`out/`), so a page can be fixed by editing its `translations/*.json` and
rendering again.

## Desktop app

`python -m preserved_translations app` opens a Mac/Windows/Linux app with a book
library: import a book package from the Sefer Scanner iPhone app, a PDF, or
page images (select several images and they become one book, in filename
order: page2 before page10). "Import folder…" takes one book's folder, or a
folder of book folders such as `VFlat_Scans\<book name>\`, which adds each
sub-folder as its own book named after it; dropping several folders on the
window does the same. Then read, translate and render with one click. It translates with an API key
(Claude, OpenAI, Grok, Gemini, OpenRouter), a local model (Ollama, LM Studio),
or your Claude/ChatGPT desktop app through MCP. Only the extracted text is
sent to a model, never the page image. See [docs/DESKTOP.md](docs/DESKTOP.md)
and [docs/BOOK-PACKAGE.md](docs/BOOK-PACKAGE.md).

After reading, the app lists **pages to rescan** (sefer_ocr's `rescan` check),
each named by its upload image number and file and by the book's printed page:
pages missing by the printed page numbers (with where they go), pages out of
place or sent twice, and photos that read badly (blurred, glare, shadow, text
cut off at the edge). Buttons replace a photo, add the missing pages (photos
or a vFlat PDF), move or remove an image, or skip the request when the book
is no longer at hand; only the pages changed are read again. The printed page
number of each photo is read first, page by page with a progress line and
Stop (a book of 600 pages: a minute or two the first time); the numbers are
kept by the photo, so the next check, also after fixes on the pages, takes
seconds: each page's measures (sharpness, glare, cut edges) are kept by its
photo and lines too, and only the pages that changed are measured again
(600 pages: about 3 seconds). Photos read
sideways or upside down are turned and read again by themselves. An
**unclear spot** on a page that otherwise reads well is shown as a crop, to
type out or replace with a clear close-up photo. Optional, off by default
(Settings, OCR tab): an AI model (Claude Opus by default) tries to read
each unclear spot first. Only the small crop of the spot is sent, never a
page; what it cannot read is still shown to you. The MCP server has
`pages_to_rescan`, `replace_page` and `add_pages` too.

The list is a table under the book's title: **Page number**, **Image** (its
number and file) and **Reason**. Drop new photos on the drop zone above it:
each photo's printed page number is read and the photo goes to its row (in
place of a page to retake, among the missing pages); the rows filled get a
✓, and photos that can't be matched are listed, to drop on their row. A photo
dropped on a row is checked against that row's page number first. A page
whose number could not be read (a title page, a number cut off at the foot)
is a row of its own, marked *assumed*: the page is shown, and you can type
its number or drop a new photo.

**Unclear spots are settled before you are asked.** Each one's crop is read
again by other readers, in the order set on the Settings OCR tab: Dicta's
free OCR (Hebrew), Google Vision (with a key), our own OCR close up (enlarged,
each Hebrew model), then the AI model you connected, if you turned that on. A
reading of the same line with clearly more real words than OCR's, or one two
readers agree on, is used (`fixed_by: "auto: …"`); only the rest are left in
the table, with the readings offered as suggestions to pick from
(`work/rescan/suggestions.json`). Only the crop of a spot is ever sent. On
Pninei Simcha our own close-up reading alone settled 40 of 76 spots.

**The AI model may not correct the print.** A vision model tends to write the
likely word where the page has an abbreviation, a rare, Aramaic or Yiddish
word, or a misprint, and the word it writes is a real word, so the word list
cannot tell. Its reading is therefore used by itself only when the readers
that only read (Dicta, Google, our OCR close up) bear it out: one of them read
the same line, and every word of the AI's reading was read the same, letter
for letter, by one of them or by the page's own OCR. It also counts as the
second reader for another reader's text only when it read just the same
words. Anything else it reads is a suggestion for you to pick or correct. The
prompt tells it to copy the print as it is, spelling, abbreviations, geresh
and gershayim included.

**Single unclear words.** A paragraph that reads well can still hold one
doubtful word. These are listed after the unclear spots (the least sure 200
of the book at a time): the stretch of the line is shown with the word boxed;
type the word as printed, or press *It is right*. Only that word changes
(`word_fixes` on the line; noted in `work/rescan/history.jsonl` and put back
if the page is read again). A word that is right as read keeps the page's
translation.
Before you are asked, each word is read again by other readers (the
second line reader on this computer, our OCR close up, then the web readers
chosen in Settings; of a word only its stretch of the line is sent). A word
is settled without you when a reader that is not an AI model read the same
letters and the word list knows the word; it is changed only to a known word
in place of an unknown one. An AI model's word is only ever a suggestion
unless such a reader read the same. What is left shows the readings (*Use
"…"*). After you answer one word, the other unclear words OCR read the same
way can take the same answer (*Fix 4 more like this*). A word OCR read the
same in several places is one row of the table ("6 places"): *Look at the 6
places…* shows each cut from its page with the word boxed and a tick; untick
any that differs and give one answer for the rest (a bracket or comma beside
the word stays as it is in each place). In **Learn**, the
page's unclear words are boxed in red on the page itself: click one to mark
it right, take a reader's reading, or type it; for a word read the same
elsewhere, *Look at the N places of this word…* opens the same window.

**Your answers are the measure (Book → Readers' record…).** Each word or spot
you answer is kept with what every reader read there. From that the app
counts, for this book, how often each reader was right ("Second reader right
96% in this book") and how often each rule that settles a word without asking
was right. *Check 10 of them* shows ten settled words in their line: say
*Right* or type the word. A rule with two wrong answers and under 90% right
is no longer used in this book; a rule that is not used yet (a sure reader's
word the word list does not know) starts being used once it would have been
right on 20 of your answers with at most one wrong. On unclear spots the
second reader on this computer is tried first, and counts as the reader that
bears out an AI model's reading.
The check also takes settled headings and spots (whole boxes), shown cut from
the page. Books printed alike can share their record: give them the same
*Series* name in that window. A new book of the series then starts from what
the others showed, with twice the usual number of answers, and only until its
own answers say otherwise.

**Quote marks, all through the book.** After the unclear words, the second
reader reads every line of the pages not yet translated (a few seconds a
page). Where it read the same letters, is sure, and differs only in a quote
mark, its mark is taken: a `'` or `"` OCR missed or mistook. A mark is never
taken away. On 7 Pninei Simcha pages: 25 marks, all as printed.
A word this book writes with a mark nearly always (`עמ'`, `רש"י`: its own
spelling, counted over the book) that stands without one gets the mark where
the second reader read it at all; otherwise it is listed with the unclear
words, the book's spelling as the suggestion. When you say such a word is right
as read in two places (and gave it the mark in none: `מאז`, "since", beside
the book's `מא"ז`), it is not offered again in this book; *Book → Readers'
record* lists these words and can bring the offers back.

**Running heads.** A head is the same few words on many pages, and OCR often
misreads its display type (on the 607 pages of one book it read the title
right on about half). The second reader reads each head; where the two
differ, its reading is taken when all its words are words the book's heads
share, and OCR's are not (or the word list knows its word better and OCR read
that word in a head elsewhere too). Noted and checkable like any settled spot.
Heads of pages already translated are mended too: the page keeps its
translation, and the head's own is taken from the same head translated
elsewhere in the book (no model is asked).

**A head read two ways: asked once.** Some misreadings no reader can settle,
because OCR makes them page after page (`שעד` for `שער`: on one book 151
pages against 134). Where a head has two readings one letter apart, each on
many pages and mixed through the book, the table asks *Which is printed?* and
shows a head of each cut from its page. One answer mends every page (four
answers mended 240 heads of that book), and is kept for pages read later.
*Both are printed* changes nothing and is not asked again. Pages already
translated keep their translation: only the head changes, and where the same
head, read right, is translated elsewhere in the book, that translation is
put in without asking any model.

Rarer misreadings of the same word come with the question: a word that stands
in the head word's place, is a letter or two from it (`שכוחה`, `שממחה` beside
`שמחה`), is rare beside it, mixed among its pages, and unknown to the word
list (or far rarer in it) is shown under the readings with a tick. The ticked
ones get the same answer; take the tick off where another word is printed (it
is then not offered again). A head word with such readings and no twin is
asked about too: *Is it the same word?*

**A head in pieces: asked once.** Where a head most pages have whole stands in
two boxes side by side on some pages (`פניני` and `שמחה`), or only a part of
it was read where the head stands on the pages around (`שמחה` alone), the
table asks *Is it printed whole?* and shows each way it was read, boxed on a
page, with a tick. One answer joins the boxes into one with the whole head
(or gives the part the whole text) on every ticked page, and is kept for
pages read later. Translated pages keep their translation. On that book: 21
answers in all mended the heads of 285 pages; `פניני שמחה` went from 292
pages to 435. A box of one sign that spans much of the place where the head
stands on the pages around, on a page without that head (`שׁ` for `פניני
שמחה`), is asked about here as the head misread, not offered for dropping.

**Two heads in one box, and boxes of one sign.** When the questions above are
answered, two smaller ones follow, each asked once. *Split it in two?* shows
the boxes that read two heads of the book as one line (the part's head and the
book's name, side by side); on "yes" each becomes two boxes, cut where the
space between the two stands on a page near by. *Drop these boxes?* shows the
boxes among the heads that read one sign or letter (`₪`, `א`, a dot) on pages
that have a whole head: ornaments and specks read as print, which would be
drawn and translated like a head. Each sign has a tick and pictures of its
places; take the tick off where the sign is printed (a dash in a heading). A
digit or letter is offered only on a page whose page number has a box of its
own, so no page number is lost. A dash standing between two pieces of a head
or heading is not offered: it is printed, and is joined with them. Both
answers are kept for pages read later. *Book → Readers' record* lists the
dropped boxes (*Look at them…*): each is shown cut from its page, and a ticked
one is put back where it stood and not dropped again. A tick per sign, *Never
drop this sign*, keeps that sign on the pages read later.

**Undo an answer.** After every answer on the heads a line above the messages
offers **Undo**, and the head questions' row has **Undo the last answer**: every
page the answer changed (and what was settled after the last question) is put
back as it was, with the answers before it, and the question is asked again.
The last 5 answers can be taken back, the last first, while nothing has
changed those pages since (chat: `answer_head_twin` with `undo`). On Pninei
Simcha each of the 23 answers came back exactly, and so did the last 5 in a
row.

**After the last question.** When no question on the heads is left, a head
that is a letter or two from a head the book has all through, standing in its
place, is mended without asking on every page, and a dash between two pieces
of a head is joined with them into one line. Each is listed under *Book →
Readers' record → Check 10 of them*; a joined line has *Wrong: split it
back*, which puts the boxes back as they were and never joins them there
again (chat: `check_settled_word` with `split_back`).

**Find the page pictures (Book menu).** A book whose pages were read but whose
pictures are not here (a backup made without pictures) gets them back from a
folder of its photos: each page takes the photo whose ink lies where the
page's lines are (a photo of another crop or size is cut and scaled to fit,
one taken sideways is turned). A title page with no line read, or a contents
page of dot leaders, takes the one photo near its place of its very size,
when the folder is the very photos the pages were read from. On Pninei
Simcha all 591 pages that have a photo got the right one and none a wrong
one; the 16 left have no photo. A backup brought in without pictures with a
folder of photos beside it offers the search at once; the chat has
`find_page_pictures`.

**Pages read after your answers.** Once you have answered for a book's heads,
a head on a page read later that is a letter or two from a head the book has
all through, standing in that head's place, is mended without asking; so is a
new misreading of a head word you already answered for. Never a word the word
list knows (`שמחים` beside `שמחה`), never a head that comes back on several
pages. Each is listed under *Book → Readers' record → Check 10 of them*,
and the rule is turned off for the book if your checks show it wrong.

**Update this book (Book menu).** A book read by an older version gets the
newer repairs without any page being read again: quote marks of abbreviations
read as a hyphen (`כמ־ש`), note numbers joined to their notes, notes moved to
the footnotes, the paragraphs that run on to the next page. You see what would
change first, then *Update* or *Not now*; a small copy is kept. It is offered
once, under the book's title. Translated pages: a paragraph whose words
changed keeps its translation and is listed under *Paragraphs to look at*
(*Translate N again* does only those); a page whose paragraphs themselves
changed is translated again, its earlier translation kept. Chat apps:
`update_book`.

**The language, from the pages themselves.** Once a book is read, the reader
says what it is written in from all its text (`work/language.json`) and what
each paragraph is in (`lang`). A paragraph in another language than the book
(a stretch of Aramaic or Yiddish in a Hebrew book) goes to the translator
with `"lang"`, so its words are read in that language. When the whole book
reads as something else than it is set to, a book left on *Auto* follows its
pages if that needs no other OCR models (Hebrew / Aramaic and Hebrew);
otherwise the window offers it (*Use Yiddish* / *Keep Hebrew*), and says when
that means reading the pages again.

**One answer for every copy of a misreading.** When you type or pick the text
of an unclear spot and OCR read other spots letter for letter the same way, in
type of the same size (a section title or a line printed on many pages), the
app asks whether to put the text there too (`fixed_by: "typed, as on p012
s3"`). Every settled spot is noted in `work/rescan/history.jsonl` (when,
where, what OCR read, the text, how). If the page is later read again (the
reader tuned to the book reads each page a second time) or a pass over the
whole book rebuilds the box from its lines, the next check of the pages puts
the text back, as long as the photo is still the one the fix was made on; a
page photographed again is read afresh.

**The same page twice.** An exact copy of a photo already in the book (the
same picture saved again) is left out at import and when adding pages. Another
photo of a page already in the book is read, then used as a second reading:
a misread word is replaced by the same word from the other photo when that
one is a real word, the clearer photo stays as the page, and the other is
not counted as a page (it is kept in `work/retakes/`). Facing pages a scanner
app saved the wrong way round (299, 298, 301, 300...) are put back in order
by their page numbers.

**Learn** (once a book has translated pages) opens a reading view of the
original page as printed. Tap a word, or drag across a phrase, and a side
panel shows what it means there, the book's glossary entries for it, and the
paragraph's translation with the matching words marked. Word and phrase
explanations come from the translator back-end you chose (text only: the
selection, its paragraph and that paragraph's translation) and are kept in
`work/learn/`. A **Text** view shows the page's paragraphs in a book face for
selecting text.

**Find** (the search box in the main window, and in the Learn window) looks
for a word or phrase in the book's OCR text, on every page, and opens the page
with it marked; it works in both views and for books that are read but not
yet translated. Vowel points, punctuation and case are ignored, and a Hebrew
word is found with its prefixes (ו, ה, ב, ל ...).

**Ask your books…** (under the book list) is a chat about what your books
say, like NotebookLM over your own scans: "where does he speak about
bitachon?", "what is the halacha of a candle on Shabbos in this sefer?",
"sum up chapter 3". Pick all books or one. The pages are searched on this
computer (every paragraph's own words and its translation, so an English
question finds Hebrew pages; a Hebrew word is found with or without its
prefixes, and the AI first turns the question into search words in the
book's language). Only the question and the passages found go to the AI you
connected in Settings, as text (never page images), and it answers from them
alone, citing each point as [1], [2]: each number opens its page in Learn.
Follow-up questions keep the conversation; chats are kept in
`<library>/_ask/`. It needs a connected AI (an API key or a local model);
with Claude or ChatGPT's desktop app, the `search_books` and `page_text` chat
tools do the same with your subscription. Command line:
`python -m preserved_translations ask "question" [--book ID] [--search-only]`.

**Website** makes a folder of web pages for reading every book in a browser,
on a computer or a phone: original, translated, side-by-side and text views,
with Learn and Find. It needs no server, sends nothing anywhere and stays on
your computer unless you put it online (`python -m preserved_translations
website`). See [docs/WEBSITE.md](docs/WEBSITE.md).

## Setup

**The Daflingo download** (from [daflingo.com](https://daflingo.com) or the
newest release here) comes in four builds: `Daflingo-windows-x64.zip`,
`Daflingo-windows-arm64.zip`, `Daflingo-mac-arm64.zip` (Apple silicon) and
`Daflingo-mac-intel.zip` (Mac builds need macOS 15+ and are not signed yet;
`packaging/mac/START_HERE.txt` says how to open them the first time).

**Windows:** unzip and double-click `INSTALL.bat` (`packaging/windows/`). It copies the app to
`%LOCALAPPDATA%\Daflingo\app`, adds Desktop and Start-menu icons, installs
Tesseract with Hebrew if missing (winget), and asks for a Claude and/or OpenAI
key, stored in the Windows Credential Manager through `pt-mcp.exe set-key
<backend>` (key read from stdin). Releases are built by the "Desktop app"
workflow when a `v*` tag is pushed.

**From source:**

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
again after adding answers. A page with many paragraphs has several
requests: `<page>.txt`, then `<page>~2.txt` and so on (`work/requests/next.json`
names the one awaited). Pages already in `work/translations/` are kept.

Steps can be run one at a time: `extract`, `translate`, `render`.

The PDFs (`--pdf`, with or without `--facing`) are page pictures with the
text under them as an invisible layer, so they can be searched and copied
from: the translation as it was set, line by line, and in the facing edition
the text read from each original page. Vowel points are left out of the layer
(a pointed word is found by its letters). Known limit: in Chrome and Edge, a
right-to-left book's facing PDF finds single English words but not English
phrases (their reader turns left-to-right lines round in a document marked
right-to-left); Hebrew phrases are found there, and readers built on MuPDF
(SumatraPDF) or Poppler find both. Acrobat has not been checked.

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
models (for example `tessdata_best`) to use with `--langs`.

Rashi script: for Hebrew books (`--source Hebrew`), commentary columns
(Rashi, Tosafot, margin notes) are read again with Dicta's
[DictaRashi](https://github.com/Dicta-Israel-Center-for-Text-Analysis/dicta_ocr)
model, which is downloaded once (3 MB) into the user cache folder and runs on
the CPU. It is licensed CC BY-NC 4.0: free for non-commercial use, and Dicta
gives free commercial licences to small businesses on request. `--rashi all`
reads every Hebrew line with it, `--rashi off` turns it off.

**From flow pages.** `rebuild -o work --facing book-facing.pdf` (in the app:
Book → *Make facing edition*; in a chat app: `make_outputs` kind
`facing_flow`) makes the facing edition the other way round: the original
stays as photographed and the translation beside it is set as running text
at a reading size (11 pt, the flowing edition's type, footnotes at the foot
of the page). The run starts anew at each printed page. A translation longer
than its page goes on over further pages; the original is repeated beside
each one, with a thin line in the margin at the lines that page translates
(a footnote at the foot of the page marks its own lines). The page size
follows the shape of the photographed pages, so both pages of an opening
match, and the original pages carry their OCR text, so the PDF can be
searched in both languages.

### Clean rebuild, and the flowing edition of a translation

```bash
python -m preserved_translations rebuild -o work/                      # the book's own text on clean pages
python -m preserved_translations rebuild -o work/ --text translation   # the translation
```

`rebuild` sets the book again from its OCR (a vector PDF with the fonts inside, an editable Word file) in the
printed page's layout. A translation is longer than its source (English runs about 1.8 times the Hebrew), so
set in the same boxes it can come out at 4-8 pt; `work/clean/translation/fit.json` says how each page fared.
When the usual page is under 8 pt, or more than a tenth of the pages are, `rebuild` also writes the **flowing
edition** and gives that as its result (`flow.pdf`, `flow.docx`, `flow-report.json` beside `book.pdf`):

- the translation at 11 pt (notes 9.5 pt) on 6x9 in pages with its own page breaks (`--trim` for another size);
- headings, paragraph order, and a paragraph cut by a page turn joined again;
- `[p. 17]` in the margin on the line where each printed page starts, the same in the running head, so a
  reader can find the source page;
- the notes and commentaries of a printed page after that page's main text, under a rule, each under its label
  (a Talmud page: the central text, then each commentary);
- in Word: Title and Heading styles (the outline), `PT Flow ...` styles, a running head and a page number.
- a note whose marker is known (`work/notes.json`) is a footnote at the foot of the page its marker falls on:
  linked both ways in the PDF, a real footnote in Word. Notes with no known marker stay under their page's label.
- a **Glossary** as the last page, in the PDF and in Word, when the translation explained words in brackets
  ("an asmachta (a scriptural support)": the word list keeps each one, `terms.glossary(book)`): the word, the
  word in the book, what it means and the printed page where it is explained, in alphabetical order. A word
  is explained once in the book: a later request is told to write it bare, and a gloss that comes back anyway
  in the same words is taken out by the program (`glosses.strip_repeated`).

`--flow` writes only the flowing edition, `--keep-layout` only the printed page's layout. The app's "Rebuild
pages" follows the same rule (the translated files it puts beside the book are the flowing ones when the pages
came out too tight).

## Accuracy

The extract step (OCR, dewarping, reading order, columns, paragraphs, Rashi
script) is its own package, **sefer-ocr**, developed in
[gav1256/sefer-scanner](https://github.com/gav1256/sefer-scanner) and
installed by `requirements.txt`. Its `docs/RESEARCH.md` surveys the methods
for each stage and the measured results, `tools/eval_ocr.py` scores the
extractor against hand-checked reference text, and `tools/layout_corpus/`
scores it on a 68-page generated sefer corpus. To work on both at once:
`pip install -e ../sefer-scanner`.
