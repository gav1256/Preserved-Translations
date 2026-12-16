# Desktop app (Mac and Windows)

A window around the pipeline: a library of books, one-click steps, and a
choice of who does the translating.

```
pip install -r requirements-desktop.txt
python -m preserved_translations app
```

Ready-made builds: the "Desktop app" GitHub Action builds four zips
(Actions → Desktop app → Run workflow, or push a `v*` tag for a release, where
they are attached to the GitHub Release):

| File | For |
|---|---|
| `PreservedTranslations-mac-arm64.zip` | Macs with Apple Silicon (M1 and later) |
| `PreservedTranslations-mac-intel.zip` | Intel Macs |
| `PreservedTranslations-windows-x64.zip` | ordinary Windows PCs |
| `PreservedTranslations-windows-arm64.zip` | ARM Windows laptops (Snapdragon) |

The Mac builds need a recent macOS (15 or newer: the OpenCV and Qt wheels they
are built from require it). The Intel-Mac and Windows-ARM64 builds use PyMuPDF
1.28.2, the last release with wheels for those machines; the Intel-Mac build
also uses cryptography 48.0.1 for the same reason.
The builds include the Hebrew font and the right-to-left text library. They are
not signed yet: on a Mac, right-click the app → Open the first time; on
Windows, "More info → Run anyway".

**Tesseract OCR must be installed separately** (the app tells you if it is
missing): Mac `brew install tesseract tesseract-lang`; Windows, the installer
from <https://github.com/UB-Mannheim/tesseract/wiki> with Hebrew ticked. If it
lives somewhere unusual, set its path in Settings → Folders.

**Running from source on Windows** (no git needed):
`powershell -ExecutionPolicy Bypass -File packaging\windows-source-update.ps1`
downloads this repo and sefer-scanner as zips, sets up `.venv`, and adds what
the packaged build bundles: FriBiDi (from MSYS2, copied to
`preserved_translations\lib\fribidi.dll`) and the Noto Serif Hebrew fonts (in
`preserved_translations\fonts\`). Run it again to update; it keeps both.

## Using it

1. **Import book…** (or drop files on the window): a Sefer Scanner `.zip`, a
   PDF, or page images. See [BOOK-PACKAGE.md](BOOK-PACKAGE.md).
2. **Read pages (OCR)**: our OCR and layout step finds every text block.
3. **Translate**: only the *text* goes to the model, never the page image:
   whole paragraphs in reading order, with what the book is, its glossary and
   the paragraphs around them (see the translate step in the README).
4. **Make translated PDF**: the translation is typeset back into each page.

**vFlat and other scanner apps.** Import a vFlat export as it comes: a PDF
(with or without its text layer), a set of JPG/PNG pages, or a zip of either
(sub-folders are fine; pages are ordered by name, so page 2 comes before page
10). We always run our own OCR, because it also decides where each text block
is for re-typesetting. When the PDF carries the app's own OCR text, each of
our lines is matched with the app's reading and, where they disagree on a
word, the more plausible one wins: Hebrew written backwards (visual order),
final letters in the middle of a word, mixed Latin/Hebrew or digits inside a
word all count against a reading; on lines our OCR was unsure of, the app's
English wins ties, while our Hebrew wins ties. Vowel points the app kept are
taken. The log says how many words were corrected, and each page's layout
keeps both original readings (`text_ocr`, `text_layer`) for checking.

5. **Website**: a folder of web pages for reading every book in a browser:
   original, translated and side-by-side pages, Learn and Find. It stays on
   this computer unless you put it online. See [WEBSITE.md](WEBSITE.md).

6. **Book menu**: *Back up this book* saves everything made for the book in
   one file (`<book>.daflingo.zip`): its settings, names and terms, word
   list, typed fixes, rescan history, translations, kept answers and Learn
   data; with the page pictures the file moves the book to another computer.
   *Bring back a backup* takes such a file in; a book already in the library
   is replaced only if you say so, and a small copy of it as it was is kept
   first. After reading or translating, a small copy (text files only) is
   kept automatically in `Documents/Preserved Translations/_backups/<book>/`
   (the last five). *Word list* shows how the book writes each name and
   term; change, add or remove a line and later pages follow it. A word the
   translation explained in brackets where it first stands ("an asmachta (a
   scriptural support)") is kept there with its explanation as the note, and
   is written without it from the next page on: once per book.
   From a terminal: `preserved_translations backup <book> [-o file] [--no-pictures]`
   and `preserved_translations restore <file> [--replace | --copy]`.

"Translate into" is per book (Hebrew books default to English). Each book's
files are in `Documents/Preserved Translations/<book>/`.

## Who translates (Settings → Translator)

| Choice | What you need | Notes |
|---|---|---|
| Claude (Anthropic API key) | key from console.anthropic.com | best Hebrew quality; pay per use |
| ChatGPT models (OpenAI API key) | key from platform.openai.com | pay per use |
| Grok (xAI API key) | key from console.x.ai | pay per use |
| Gemini, OpenRouter | their API key | OpenRouter: many models behind one key |
| Local model: Ollama / LM Studio | the program running with a model loaded | free and private; nothing leaves the computer. Small models translate Hebrew much worse; use the largest your computer runs |
| Other OpenAI-compatible server | its address | e.g. llama.cpp server, vLLM, a company gateway |
| Claude or ChatGPT desktop app (MCP) | your Claude or ChatGPT membership | see below |
| By hand | nothing | answer `work/requests/<page>.txt` in `work/answers/<page>.json` |

API keys are kept in the system keychain (Keychain on Mac, Credential
Manager on Windows), never in a settings file. "Test connection" lists the
models the server offers.

## Using a Claude, ChatGPT or Grok membership

A membership (Claude Pro/Max, ChatGPT Plus/Pro, SuperGrok) is not an API key,
and other apps can't simply borrow it:

* **Claude**: Anthropic's consumer terms forbid using a Claude Free/Pro/Max
  login in any other product (clarified February 2026). API keys are the
  allowed way for apps.
* **ChatGPT**: OpenAI's "Sign in with ChatGPT" lets Plus/Pro users spend their
  plan in other apps, but only in apps OpenAI has approved as partners
  (September 2026). This app is not one, so it can't offer that button.
* **Grok**: a SuperGrok or X Premium membership does not include the API;
  the xAI API is billed separately.

The allowed way is the other direction: **the chat app uses this translator
as a tool**, through MCP (Model Context Protocol). The Claude or ChatGPT
desktop app starts `preserved_translations mcp`, asks it for the text of the
next pages, translates the text itself under your membership, and sends each
page's translation back. Our app then renders the PDF.

* **Claude Desktop** (any plan): Settings → Claude / ChatGPT (MCP) → "Add
  Preserved Translations to Claude Desktop", restart Claude, then ask
  *"Translate the book <title> with Preserved Translations."*
* **ChatGPT desktop app**: add a STDIO MCP server with the command the app
  shows (Settings → MCP servers). OpenAI's pages differ on which plans allow
  custom MCP tools in chats; try it on yours.
* **Google Antigravity / Gemini CLI** (Google AI plan): add the server to
  `%USERPROFILE%\.gemini\config\mcp_config.json` (Antigravity) or
  `%USERPROFILE%\.gemini\settings.json` (Gemini CLI), then restart and ask
  *"Translate the book <title> with Preserved Translations."*
  ```json
  {"mcpServers": {"preserved-translations": {
    "command": "C:\\path\\to\\Preserved-Translations\\.venv\\Scripts\\python.exe",
    "args": ["-m", "preserved_translations", "mcp"]}}}
  ```
* **ChatGPT on the web, Grok connectors**: these only reach servers on the
  internet. `python -m preserved_translations mcp --http 8765` serves the same
  tools at a secret URL for a tunnel (e.g. Cloudflare Tunnel, or OpenAI's
  Secure MCP Tunnel); it leaves out the tool that imports files. For advanced
  users.

A membership has usage limits, so a long book may take several sessions; the
tool always continues from the first untranslated page.

## MCP tools

`list_books`, `import_book` (local only), `read_pages` (a batch of pages at
a time; call again until none is left), `get_next_page` (the same text
request an API model would get for the next page: instructions, book
profile, glossary, context, paragraphs), `save_page` (the JSON answer;
checked, then taken in by the translate step), `render_book`.

What the app's windows do, from the chat: `names_and_terms` /
`set_names_and_terms`, `word_list` / `set_word`, `paragraphs_to_look_at` /
`paragraph_is_fine` / `translate_page_again`, `pages_to_rescan`,
`book_overview` (where a book stands, in one call), `unclear_spots` / `set_spot_text` / `fix_unclear_word` (text only; no picture leaves the
computer; a word read the same in several places is one `word_groups` entry, settled by one
`fix_unclear_word` call with `places`), `head_twins` / `answer_head_twin` (running heads read two ways,
misread or in pieces: one answer mends every page), `set_book` (language, type, script, notes), `make_outputs`
(translated PDF, facing edition, facing edition from flow pages, clean rebuilt pages, flowing edition,
website), `backup_book` and `restore_backup` (local only). The steps are
also offered as a prompt, `translate_a_book`.
