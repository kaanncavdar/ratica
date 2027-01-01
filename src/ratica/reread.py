"""Scans that came with a text layer whose moves are garbled: a trial on a few pages tells whether reading the book again
is worth it, and the reader decides.

Most OCR programs know no figurines: in the books printed with them, hardly a move of the text layer is whole, and Ratica
reads ten times as many. In the books printed with letters the layer they came with is as good or better, and stays. So
nothing is read again unless the trial shows the first case; which of the two a book is cannot be told from its layer.
The same goes for the books Acrobat set anew in type of its own (``retyped``), whose layout stays.
"""
import os
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

import pymupdf

from . import copies, glyph_ocr, layers, retyped, textocr
from .detect import detect_language

FEW_MOVES = 8  # whole moves of pieces a page: a layer with fewer of them may be garbled
TIMES_MORE = 5  # the trial has to read this many times the moves of the layer …
LEAST_MOVES = 5  # … and this many a page
TRIAL_PAGES = 3
SQUARE, SQUARES = re.compile(r"[a-h][1-8]"), 3  # a chess book names this many squares a page, however garbled
FULL_PAGE = 300  # characters
LETTERS = re.compile(r"(?<!\w)[^\W\d_]{2,}(?!\w)")
ROUND = 4  # pages before and after each one tried, to tell the language
LOOKED_AT = 30  # pages looked through for each of those tried
TESSERACT, GLYPHS, LANGUAGE = "tesseract", "glyphs", "language"  # what may be missing to read a book again


class Trial(NamedTuple):
    """What came of reading a few pages again. ``missing``: what there is to install first, nothing was read."""
    better: bool = False
    missing: str = ""
    lang: str = "en"
    family: str = ""
    before: int = 0  # whole moves in the layer, on the pages tried
    after: int = 0
    pages: int = 0  # the book's pages that would be read
    seconds: float = 0  # … and about how long that takes
    in_place: bool = False  # the book keeps its pages, and only the moves of its text change


def _tried(doc, pages: list[int]) -> list[int]:
    """A few full pages with squares named on them, apart from each other, from the middle of the book."""
    middle = pages[len(pages) // 4:3 * len(pages) // 4 + 1]
    step = -(-len(middle) // TRIAL_PAGES)
    parts = [middle[n:n + step] for n in range(0, len(middle), step or 1)]
    return [next((i for i in part[:LOOKED_AT] if _full(doc[i].get_text())), part[len(part) // 2]) for part in parts]


def _full(text: str) -> bool:
    return len(text) > FULL_PAGE and SQUARE.search(text) is not None


def _language(doc, pages: list[int], source: str | None) -> str:
    """The language given, or told from the pages round those tried: moves and diagrams say nothing of it."""
    if source and source != "auto":
        return source
    some = sorted({i + n for i in pages for n in range(-ROUND, ROUND + 1) if 0 <= i + n < len(doc)})
    return detect_language(" ".join(w for i in some for w in LETTERS.findall(doc[i].get_text()))) or "en"


def _ocr_pages(doc, scanned_pages) -> list[int]:
    """The pages (0-based) whose text an OCR program may have written: ``scanned_pages`` (1-based), and those set in
    fonts cut from a scan."""
    return sorted({*(p - 1 for p in scanned_pages or ()), *retyped.pages(doc)})


def may_be_garbled(text_pdf, scanned_pages, source: str | None = None) -> bool:
    """The PDF is a scan whose text layer has hardly a whole move of a piece: worth a trial, if it is a chess book.
    ``scanned_pages`` are those ``extract`` found (1-based)."""
    if copies.key_of(text_pdf) != copies.THE_PDF:  # read by Ratica already
        return False
    with pymupdf.open(text_pdf) as doc:
        pages = _ocr_pages(doc, scanned_pages)
        tried = textocr.replaceable(doc, _tried(doc, pages)) if pages else []
        if not tried:
            return False
        lang = _language(doc, tried, source)
        texts = [doc[i].get_text() for i in tried]
        squares = sum(len(SQUARE.findall(t)) for t in texts)
        return squares >= SQUARES * len(tried) and sum(
            layers.piece_moves(t, lang) for t in texts) < FEW_MOVES * len(tried)


def trial(pdf, source: str | None = None, scanned_pages=None) -> Trial:
    """Read a few pages of the scan again, and compare the whole moves with those of its own layer. ``scanned_pages``
    (1-based), when the caller knows them, saves looking for them."""
    exe = textocr.find_tesseract()
    if exe is None:
        return Trial(missing=TESSERACT)
    with pymupdf.open(pdf) as doc:
        typed = retyped.pages(doc)
        pages = [p - 1 for p in sorted(scanned_pages)] if scanned_pages and not typed else sorted(
            {*textocr.replaceable(doc), *textocr.unread_pages(doc)})
        tried = textocr.replaceable(doc, _tried(doc, pages))
        if not tried:
            return Trial()
        glyphs = glyph_ocr.load()
        if glyphs is None:
            return Trial(missing=GLYPHS)
        lang = _language(doc, tried, source)
        data = textocr.TESSERACT_LANGS.get(lang)
        if data not in textocr.installed_languages(exe):
            return Trial(missing=LANGUAGE, lang=lang)
        before = sum(layers.piece_moves(doc[i].get_text(), lang) for i in tried)
        in_place = typed == pages
        texts, family, seconds = _read(exe, doc, tried, data, glyphs)
    after = sum(layers.piece_moves(t, lang) for t in texts)
    better = family == "figurine" and after >= TIMES_MORE * before and after >= LEAST_MOVES * len(tried)
    return Trial(better, "", lang, family, before, after, len(pages), seconds * len(pages), in_place)


def _read(exe, doc, pages: list[int], data: str, glyphs) -> tuple[list[str], str, float]:
    """The pages' new text, what their pieces are printed with, and the seconds a page takes in a whole book, where
    Tesseract reads several side by side."""
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(TRIAL_PAGES) as pool:
        start = time.monotonic()
        for i in pages:
            textocr._page_image(doc[i], textocr.board_regions(doc[i]), Path(tmp) / f"p{i}.png")
        here, start = time.monotonic() - start, time.monotonic()
        read = list(pool.map(lambda i: textocr._tesseract_page(exe, tmp, data, i), pages))
        tesseract, start = time.monotonic() - start, time.monotonic()
        grays = [textocr._png_gray(Path(tmp) / f"p{i}.png").copy() for i in pages]
        family = glyph_ocr.family([(hocr, gray) for (_, hocr), gray in zip(read, grays)], glyphs)
        texts = []
        for (layer, hocr), gray in zip(read, grays):
            layer, _ = glyph_ocr.fix_figurines(layer, hocr, gray, glyphs, glyph_ocr.Print(family, data))
            with pymupdf.open("pdf", layer) as page:
                texts.append(page[0].get_text())
        here += time.monotonic() - start
    workers = max(1, (os.cpu_count() or 2) // 2)
    return texts, family, max(here / len(pages), tesseract / workers)


def choose(pdf, again: bool, made: Trial | None = None):
    """Keep the reader's choice: the scan's own layer replaced from now on, or left as it is."""
    pdf = Path(pdf)
    why = made._asdict() if made else {}
    copies.decide(textocr.cache_path(pdf).parent, pdf, copies.REREAD if again else copies.KEEP, trial=why)


def chosen(pdf) -> str:
    return textocr.decision(Path(pdf))
