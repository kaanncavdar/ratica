<p align="center">
  <img src="src/ratica/assets/icon.png" width="120" alt="Ratica icon">
</p>

<h1 align="center">Ratica</h1>
<p align="center"><b>Offline AI PDF translator that keeps the original page layout</b></p>

<p align="center">
  Translate PDF books on your own computer.<br>
  Free, open source and private: no cloud, no account, no API key. Windows · macOS · Linux.
</p>

<p align="center">
  <a href="https://ratica.kaancavdar.com"><b>Website</b></a> ·
  <a href="https://github.com/kaanncavdar/ratica/releases/latest"><b>Download</b></a> ·
  <a href="docs/media/ratica-intro.mp4">Watch the 30-second intro</a> ·
  <a href="#use">How to use</a> ·
  <a href="docs/ARCHITECTURE.md">How it works</a>
</p>

<p align="center">
  <img src="docs/images/demo.gif" width="720" alt="A book page in English turning into the same page in Turkish">
</p>

Ratica is an offline **PDF book translator**. It reads a PDF, translates it paragraph by paragraph with a local AI model ([Gemma](https://ai.google.dev/gemma) running on [llama.cpp](https://github.com/ggml-org/llama.cpp)), and writes the translation back into the original pages: headings, lists, tables of contents, figures, colours and formulas stay where they were. You also get an EPUB for e-readers. Your book never leaves your machine.

> **Status: beta.** Ratica works end to end, but it is young: expect rough edges and please [report them](https://github.com/kaanncavdar/ratica/issues).

![An original page and Ratica's Turkish translation side by side](docs/images/before-after.png)

## Why Ratica?

Most PDF translators are cloud services: you upload your document, wait, and often get back plain text that
has lost its layout. Ratica is a **local PDF translator** instead. It runs entirely on your own computer with a
local AI model, so it works offline and your files stay private.

- **Layout-preserving PDF translation:** the translated book looks like the original, page by page.
- **Private by design:** no cloud, no account, no API key, no file uploads.
- **Made for long documents:** books, textbooks, manuals and technical documents of hundreds of pages;
  you can pause and resume.
- **PDF and EPUB output:** read the translation as the original pages or on an e-reader.
- **Free and open source** on Windows, macOS and Linux.

Translate between English, Turkish, Spanish, German, French, Japanese, Chinese and 20+ other languages, in
any direction. Ratica recognises the language of the book by itself.

## Install

Download the file for your system from **[Releases](https://github.com/kaanncavdar/ratica/releases)**:

| System | File | Notes |
|---|---|---|
| Windows 10/11 | `Ratica-…-Windows-Setup.exe` | Run it. The installer is not code-signed yet, so Windows may show *"Windows protected your PC"*: click **More info → Run anyway**. |
| macOS (Apple Silicon) | `Ratica-…-macOS-AppleSilicon.dmg` | Open the disk image, drag **Ratica** onto **Applications** and open it from there. The app is signed and notarized by Apple. |
| Linux (x64) | `Ratica-…-Linux-x64.tar.gz` | Unpack and run `Ratica/Ratica`. |

On first start Ratica downloads its translation engine and AI model (about 5–6 GB, once) and measures your computer's speed. After that it works offline.

### Run from source

Download or clone this repository, then double-click **`start.bat`** (Windows) or **`start.command`** (macOS), or run `./start.sh` (Linux). The script installs [uv](https://docs.astral.sh/uv/) if needed, then Ratica's packages, then opens the app.

## Use

1. Choose a PDF or drop it on the window.
2. Pick the language to translate to. The book's own language is recognised for you; change it if needed.
3. Press **Translate**. You can pause and resume at any time; progress is saved.
   Want to try it first? Use the one-page [sample book](docs/demo/sample-book.pdf).
4. The translated `book.<language>.pdf` (same layout as the original) and `book.<language>.epub` are saved next to the original.

There is also a command line:

```
ratica translate book.pdf --to de        # translate (sets itself up on first use)
ratica translate book.pdf --to ja --keep "Kubernetes,Linus Torvalds"
ratica translate book.pdf --to fr --reflow   # typeset a new PDF instead of keeping the layout
ratica translate *.pdf --to pt           # several books, one after another; one that fails does not stop the rest
ratica check book.pdf                    # pages, language, scanned pages and estimated time, without translating
ratica ocr scan.pdf                      # read a scanned book: writes scan.ocr.pdf, with its text
ratica ocr scan.pdf --pages 10-20 --text # only the text of some pages: scan.p10-20.ocr.txt
ratica languages                         # the languages and their codes
ratica setup                             # download and measure speed now
ratica doctor                            # what is installed and what is missing
ratica info                              # hardware and settings, for bug reports
ratica clean                             # delete the downloaded engine and model
```

Ctrl+C pauses a translation: the paragraphs under way are saved, and the same command goes on from there. In scripts,
the files written are printed on stdout and everything else goes to stderr; `--json` (for `translate`, `check` and
`ocr`) prints what came of each book instead, `--quiet` leaves only warnings and errors, and `--verbose` adds details.
The exit code is 0 when all is done, 1 when something failed, 2 when what was asked cannot be done and 130 when stopped.

![How Ratica translates a book](docs/images/pipeline.svg)

## Features

- Translates text-based PDF books (textbooks, manuals, papers, novels) **in any direction between 23 languages**:
  Azerbaijani, Bulgarian, Chinese (Simplified), Czech, Dutch, English, French, German, Greek, Hindi, Indonesian,
  Italian, Japanese, Korean, Polish, Portuguese, Romanian, Russian, Spanish, Swedish, Turkish, Ukrainian and
  Vietnamese.
- **Recognises the book's language** by itself; you only choose the language to translate to.
- **Keeps the original layout**: every page stays where it was, with its images, tables, charts, colours and page numbers. Each paragraph is translated in its own box, in a matching serif or sans-serif font; longer translations use free space next to them before the text gets smaller.
- Leaves code, formulas and URLs exactly as they are.
- Also writes an **EPUB**, which reflows nicely on phones and e-readers.
- Resumes where it stopped if the computer sleeps or the app closes.
- Shows a time estimate before starting.
- Sets itself up: it detects your hardware, downloads the right engine and model once, and measures your computer's speed.
- Leaves room for your other work: it never fills the GPU memory and runs at low priority.

## Chess books

This fork translates chess books without touching a single move.

- **Moves are never sent to be changed.** Every piece of notation is kept as it is, and the model's output is
  checked against it: short algebraic with the piece letters of any language or figurines (`Nf3`, `Cf3`, `♘f3`),
  long algebraic (`e2-e4`), castling, promotion, annotation and evaluation signs (`!?`, `±`, `⩲`), results and old
  descriptive notation (`P-K4`, `Kt-KB3`, `QxP ch`). A paragraph that is only moves is not sent to the model at all.
- **Chess fonts are read**: figurine fonts (ChessBase, Quality Chess, SkakNew and others), diagram fonts and the
  evaluation signs of ChessBase, Informator (Figgeorg) and New in Chess fonts. A ChessBase font the PDF does not
  name (a converted book's Type3 fonts, or a text font left with nothing but the signs) is known by what it sets:
  its codes, right after the moves (`8.Ne5²` reads `8.♘e5⩲`). Diagrams stay on the page, and become pictures in
  the EPUB.
- **Bold, italic and colour inside a paragraph** are kept: the moves of the game in bold, the title of a book in
  italic, a coloured link.
- **Pages on their side**, such as wide tables, are translated where they lie.
- **The main line stays in bold**, labels such as "Answer:" keep their style, figurines are set tight against
  the move number, and what the book centres (a diagram's caption, a study's source) stays centred.
- **Chess terms** come from a glossary (`src/ratica/assets/glossary/`): English → Portuguese and Spanish →
  Portuguese, with the book's own words ("rodeo", "tablas") and the names of the openings ("Gambito de Rey" →
  "Gambito do Rei"); a book in another language gets the English list, whose terms name the meaning. In
  Portuguese, prepositions are joined with their articles after translation ("de as brancas" → "das brancas").
- **Notation in the output** is as in the book by default; `--notation letters` writes the target language's
  letters (`Nf3` → `Cf3` in Portuguese, `Кf3` in Russian) and `--notation figurine` writes figurines (`♘f3`). The conversion is done
  without the model. In the app, the same choice is the *Chess moves* row, shown when the book has moves or
  diagrams; the window also shows what was noticed about the PDF (scanned pages, an OCR text layer) and, after the
  translation, opens the review.
- **Diagrams in a chess font**: `--diagram-font merida` sets the diagrams in the EPUB and in the newly typeset PDF
  (`--reflow`) as text in that diagram font instead of pictures: about 300 bytes a diagram instead of 30–70 KB, and
  sharp at any size. Ratica uses the diagram fonts installed on the computer (Chess Merida, Leipzig, Cases, Kingdom
  and the others of Marroquin's layout; `ratica fonts` lists them) or a font file given by path; it does not ship
  them. It works for the diagrams the book itself sets in a font (Chess Merida, SkakNew, New In Chess layouts),
  whose position is read square by square and kept only when every square has its board color. A diagram that is a
  picture in the book (or cut out of a scanned page) is read with the piece classifier of
  [ChessVisionOFF](https://github.com/DarcioAlberico/ChessVisionOFF_Puro), when its model file is installed: copy
  `models/piece_classifier.pt` from ChessVisionOFF into Ratica's data folder, under `models/`
  (`%LOCALAPPDATA%\Ratica\models` on Windows); Ratica does not ship it. Ratica runs it with numpy alone, reads
  each board twice at two scales, and keeps a position only when both readings agree, every square is read with at
  least 99% certainty and the position is possible; any other board stays a picture. So does a board seen from
  black's side and, in a book that prints some so, one without pawns of both colours: nothing tells which way
  round it is. `ratica doctor` says whether the model is installed. In the app, these are the *Diagrams* and *PDF* rows.
- **Scanned books**: a scan with no text layer is read by Ratica itself with
  [Tesseract](https://github.com/tesseract-ocr/tesseract), the free OCR program, when it is installed (on Windows,
  the UB Mannheim installer, with the data of the book's language; elsewhere the `tesseract-ocr` package, or name
  the program in `RATICA_TESSERACT`). The pages are read once, in the book's language (told from a few pages read
  first, or `--source`), with the diagrams hidden from the OCR; the copy with the text layer is kept in Ratica's data
  folder, under `ocr/`, and used again. The reading can be paused, and goes on from the page it stopped at; a page that
  cannot be read is left out and can be tried again. `--no-ocr` leaves the scan as it is; `ratica doctor` says whether
  Tesseract was found. A translation stays with the copy it was made from: when a later version of Ratica reads scans
  better, the window offers to read the pages again (`--reread`), and the corrections of texts that then read otherwise
  are offered in *Correct text…*. The window also shows how much room the copies no translation uses take, and deletes
  them. A scan can also come with a text layer already made, for example by
  [ChessVisionOFF](https://github.com/DarcioAlberico/ChessVisionOFF_Puro)
  (`cvoff-texto-pesquisavel book.pdf --piso 0`). Either way Ratica takes the diagrams from the page picture and
  writes an EPUB and a new PDF (never over the scanned image). The translation is only as good as the OCR: prose is
  read almost without error, chess notation less well. Tesseract has no figurines (it reads ♕ as "W", ♖ and ♗ as
  "2"); with ChessVisionOFF's glyph model (`char_classifier.pt` and `char_meta.json`, put in the same `models`
  folder) Ratica looks again at every word with a digit, and at the short words where Tesseract wrote a letter
  for a square's digit ("Rxfl", "bS.") or was itself unsure ("bho" for ♔h6), and writes the figurines and the
  move it is sure of (in measured books, a few in a hundred notation characters stay wrong instead of about
  half). A move Tesseract split after its number ("13.8 xa8", the ♕ read as a digit or left out) is read as one
  word. It also writes the evaluation signs that Tesseract has no letter for (⩲, ±, ∞, □…) after a move, when the
  model is sure of them, tells by their shape the ones the model confuses ("=", □, the zugzwang ring ⨀, the
  compensation sign drawn as "=" over "∞", the brackets of "[17.♗e5!?]") and writes a check's dagger as †, and
  puts back the "!?" that Tesseract misreads: in 12 measured books, 186 of 194 evaluation signs come out right, and
  none is added where the book has none. Figurines are only written in books printed with them: in a book printed with
  letters, or in Cyrillic, the piece stays a letter.
  In a last test on 8 pages of real scans kept apart until then, one from each of 8 books, 897 of 936 moves (95.8%)
  and 50 of 68 evaluation signs came out right, with the glyph model; the worst book had 26 of its 35 moves right.
  Games that old books print in numbered columns, two side by side, are put back in the order they are read in.
  `ratica doctor` says whether the model is there. Ratica does not ship the glyph model, and there is nowhere to
  download it from yet: without it a scan is read by Tesseract alone, its figurines as letters or digits.
- **Scans with garbled moves**: most OCR programs know no figurines, and leave scans whose text has hardly a whole move.
  The window points such a book out and, if you ask, reads three pages again to compare; only when that reads many more
  moves does it offer to read the book again (`--reread` does the same; `--no-reread` goes back to the scan's own text).
  Your PDF is never changed. In a book that Acrobat set again in type cut from the scan (*ClearScan*), only the moves
  are taken from the new reading: the prose, the sizes and the places stay as they are in the PDF.
- **Your own glossary**: *Glossary → Edit…* in the app says how a term is to be translated in all your books
  ("outpost" → "casa forte"), typed or read from a table (.csv, .xlsx, .ods). Your terms come before the ones Ratica
  brings. Translating a book again then redoes only the texts that have the terms you changed. The command line uses
  the same glossary (`glossary/en-pt.csv` in Ratica's data folder).
- **Correcting the translation**: *Correct text…* in the app shows each text beside its original, with its place on
  the page. Search it, or list only what is to check (texts left in the original, corrections that lost a move);
  what you write is saved as you go and stays when the book is translated again. *Write the book again* makes the
  PDF and the EPUB with your corrections in a moment, without the AI model. *Replace…* changes a word or a phrase in
  the whole translation at once, with the capitals each place had, and can be undone; no move is changed.
- **Suspect moves**: in a scanned book, *Correct text…* also lists the moves that cannot be played where they stand
  while one spelled almost like them can, and the moves after it too: "♗h5 cannot be played here; ♗b5 can". One click
  puts the suggestion in; nothing changes by itself. In 192 pages of 12 books, printed badly on purpose and read with
  Tesseract, 76 of the 81 moves it pointed out were misread and 67 of the suggestions were right. It is an aid, not a
  proofreader: it found about one misread move in nine.
- **Review**: next to the translation, `book.<language>.review.html` lists what stayed in the original and why
  (also a translation that the page in the original layout could not take; the EPUB has it), the book's fonts and
  how they were read, and shows each page with a box on every block.

```
ratica translate book.pdf --to pt                       # moves as in the book
ratica translate book.pdf --to pt --notation figurine   # moves with figurines
ratica translate book.pdf --to pt --reflow --diagram-font merida   # small EPUB and PDF, diagrams in Chess Merida
ratica fonts                                            # the chess diagram fonts found on this computer
```

## How fast is it?

On an entry-level gaming GPU with 6 GB of memory, a 200-page book takes about **30–45 minutes**. Faster GPUs finish sooner because they translate more paragraphs at once. Without a GPU, translation works but takes many hours.

## Requirements

| Hardware | Support |
|---|---|
| NVIDIA GPU with 6 GB or more | ✅ Recommended (CUDA) |
| Apple Silicon Mac (M1 or newer) | ✅ Supported (Metal) |
| AMD or Intel GPU | 🧪 Should work (Vulkan), not yet tested — reports welcome |
| No GPU | ⚠️ Works, but slow |

Windows 10/11, macOS 12 or newer, and Linux. About 6 GB of free disk space for the engine and the model.

![How Ratica picks an engine](docs/images/backends.svg)

## The AI model

Ratica uses **[Gemma-4-E4B-it](https://huggingface.co/google/gemma-4-E4B-it)** (Apache 2.0) through [llama.cpp](https://github.com/ggml-org/llama.cpp). It was chosen after comparing several current open models on translation quality, protection of code and URLs, speed and memory use. The benchmark scripts are in [`bench/`](bench/), so anyone can run the comparison on their own hardware.

## Uninstall

The engine and the AI model (5–6 GB) are kept outside the app, in Ratica's data folder. To free that space
while keeping the app, click **delete** next to *Downloaded engine and model* at the bottom of the window, or run `ratica clean`.

- **Windows:** uninstall Ratica from *Settings → Apps*. The uninstaller asks whether to delete the downloaded
  engine and model too.
- **macOS:** delete the downloaded files in the app first (or remove `~/Library/Application Support/Ratica`),
  then move Ratica from Applications to the Trash.
- **Linux:** delete the `Ratica` folder and `~/.local/share/ratica`.

Translated books and their saved progress (`book.<language>.ratica` folders) stay next to your PDFs; delete
them like any other file.

## Privacy

Everything runs locally. Ratica only goes online to download the engine and the model on first launch. It never uploads your files or text.

## Known limitations

- Scanned PDFs (pages that are images) are read with Tesseract, which must be installed (see *Chess books*); the
  moves in them are read less surely than the prose, the figurines and evaluation signs only with ChessVisionOFF's
  glyph model, which still misses some rare signs (∆, ↑, and signs drawn in a way it does not know).
- Text inside images stays in the original language, except the titles a digital book draws as pictures ("Chapter 2"
  over a drawing): Tesseract reads them and the translation is written over the picture.
- Formulas are kept exactly as they are, so a sentence that is part of a formula stays in the original language.
- A label on its side (an axis of a chart) stays in the original language, and so does a running head set upright on
  a page whose text lies on its side.
- An italic, bold or coloured phrase whose words cannot be told in the translation is written like the text around
  it. The EPUB and the re-typeset PDF keep bold and italic, not colours.
- If a translation cannot fit its place on the page at a readable size, that text keeps the original.
- The app window is in English, or in Portuguese on a computer set to it.

## Roadmap

| v1 (now) | v2 |
|---|---|
| Text PDFs → PDF + EPUB, scans read with Tesseract | Better OCR of chess notation |
| Code, URL, formula and name protection | Translated diagram labels |
| Resumable, parallel translation | Splitting large tables |
| Automatic hardware setup, glossary of chess terms | Side-by-side preview |
| Simple desktop app (English, Portuguese), titles drawn as pictures translated | App window in more languages |

Right-to-left scripts and comics (text inside speech bubbles) are ideas for later, not promises.

Read the design in **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

## Contributing

Ratica is built in the open and help is welcome, especially:

- **Hardware reports** from AMD, Intel and Apple GPUs: speed, memory use, anything that breaks.
- **Translation quality feedback** in any language.
- Bug reports and pull requests.

## Acknowledgements

[llama.cpp](https://github.com/ggml-org/llama.cpp) · [Gemma](https://ai.google.dev/gemma) · [PyMuPDF](https://github.com/pymupdf/PyMuPDF) · [Noto fonts](https://fonts.google.com/noto) · [FLORES-200](https://github.com/facebookresearch/flores) · [Tesseract](https://github.com/tesseract-ocr/tesseract) · [ChessVisionOFF](https://github.com/DarcioAlberico/ChessVisionOFF_Puro) · [python-chess](https://github.com/niklasf/python-chess) · [PySide6](https://doc.qt.io/qtforpython-6/)

## License

[AGPL-3.0](LICENSE). Ratica is free and open source. Anyone may use, study and change it; modified versions must stay open source too.
