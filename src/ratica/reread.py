"""Scans that came with a text layer whose moves are garbled: a trial on a few pages tells whether reading the book again
is worth it, and the reader decides.

Most OCR programs know no figurines: in the books printed with them, hardly a move of the text layer is whole, and Ratica
reads ten times as many. In the books printed with letters the layer they came with is as good or better, and stays. So
nothing is read again unless the trial shows the first case; which of the two a book is cannot be told from its layer.
"""
import os
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

import pymupdf

from . import copies, glyph_ocr, layers, textocr
from .detect import detect_language

FEW_MOVES = 8  # whole moves of pieces a page: a layer with fewer of them may be garbled
TIMES_MORE = 5  # the trial has to read this many times the moves of the layer …
LEAST_MOVES = 5  # … and this many a page
TRIAL_PAGES = 3
SQUARE, SQUARES = re.compile(r"[a-h][1-8]"), 3  # a chess book names this many squares a page, however garbled
FULL_PAGE = 300  # characters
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


def _tried(doc, pages: list[int]) -> list[int]:
    """A few full pages, from the middle of the book."""
    middle = pages[len(pages) // 4:3 * len(pages) // 4 + 1]
    full = [i for i in middle if len(doc[i].get_text()) > FULL_PAGE] or middle
    step = max(1, len(full) // TRIAL_PAGES)
    return full[step // 2::step][:TRIAL_PAGES]


def _language(doc, pages: list[int], source: str | None) -> str:
    if source and source != "auto":
        return source
    return detect_language(" ".join(doc[i].get_text() for i in pages)) or "en"


def may_be_garbled(text_pdf, scanned_pages, source: str | None = None) -> bool:
    """The PDF is a scan whose text layer has hardly a whole move of a piece: worth a trial, if it is a chess book.
    ``scanned_pages`` are those ``extract`` found (1-based)."""
    if not scanned_pages or copies.key_of(text_pdf) != copies.THE_PDF:  # no scan, or read by Ratica already
        return False
    with pymupdf.open(text_pdf) as doc:
        tried = layers.layered_pages(doc, _tried(doc, [p - 1 for p in sorted(scanned_pages)]))
        if not tried:
            return False
        lang = _language(doc, tried, source)
        texts = [doc[i].get_text() for i in tried]
        squares = sum(len(SQUARE.findall(t)) for t in texts)
        return squares >= SQUARES * len(tried) and sum(
            layers.piece_moves(t, lang) for t in texts) < FEW_MOVES * len(tried)


def trial(pdf, source: str | None = None) -> Trial:
    """Read a few pages of the scan again, and compare the whole moves with those of its own layer."""
    exe = textocr.find_tesseract()
    if exe is None:
        return Trial(missing=TESSERACT)
    with pymupdf.open(pdf) as doc:
        layered = layers.layered_pages(doc)
        if not layered:
            return Trial()
        glyphs = glyph_ocr.load()
        if glyphs is None:
            return Trial(missing=GLYPHS)
        tried = _tried(doc, layered)
        lang = _language(doc, tried, source)
        data = textocr.TESSERACT_LANGS.get(lang)
        if data not in textocr.installed_languages(exe):
            return Trial(missing=LANGUAGE, lang=lang)
        before = sum(layers.piece_moves(doc[i].get_text(), lang) for i in tried)
        pages = len({*layered, *textocr.unread_pages(doc)})
        texts, family, seconds = _read(exe, doc, tried, data, glyphs)
    after = sum(layers.piece_moves(t, lang) for t in texts)
    better = family == "figurine" and after >= TIMES_MORE * before and after >= LEAST_MOVES * len(tried)
    return Trial(better, "", lang, family, before, after, pages, seconds * pages)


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
