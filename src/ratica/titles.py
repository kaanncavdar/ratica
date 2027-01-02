"""Titles the size of their letters alone does not tell.

``extract`` makes a heading of what is set much larger than the text. Many books set their titles in bold at the size of
the text or little above it, on a band of colour ("Game 20" / "Rossolimo – Van Scheltinga"), or name them in the PDF's
bookmarks. ``mark`` finds those among the paragraphs, by several signs together:

- the page's bookmark says the same;
- letters a little larger than the text, in bold or centred;
- all in bold at the size of the text, short, on lines of their own, with no moves and no end of a sentence;
- short texts alone on a band or in a box: the first in bold among them, or else the first; or the text in bold that
  opens a box of prose.

The titles told by size keep their levels. Those larger than the text go below them, and may open chapters of the
EPUB; the others go to ``MINOR``, too deep to open one.
"""
import re
from collections import Counter

import pymupdf

from . import notation
from .docmodel import Block, Book

LARGER = 1.12  # of the text's size: larger letters, in bold or centred, are a title's
MINOR = 5  # level of a title at the size of the text: below those that open chapters (``render.TITLE_LEVELS``)
MAX_LETTERS = 90
MAX_WORDS = 12
MAX_LINES = 3
BOLD_BOOK = 0.3  # of the letters in bold: bold is then how the book is set, not what tells a title
FRAME_TEXTS = 5  # a band holds a title in a few short texts; more is a box of prose or a table
FRAMES = 3  # boxes with text on a page: more are a scheme or a form
ENTRIES = 4  # short texts that end in a page number: a page with this many is a list of contents
BESIDE = 3.0  # font sizes: a text this close beside another, on its line, is a label of it

_STARTS = re.compile(r"[\"'“‘«(¿¡*]*(?:[^\W\d_]|\d)")
_PAGE_NUMBER = re.compile(r"\s\d{1,3}$")
_CAPTION = re.compile(r"(?:diagram(?:a|ma|me|m)?|fig(?:ure|ura|\.)?|abb(?:ildung|\.)?)\s*(?:№\s*)?\d", re.I)
_ADDRESS = re.compile(r"@|www\.|https?:|©|\bISBN\b", re.I)


def mark(book: Book, toc) -> None:
    """Make headings of the paragraphs of ``book`` that are titles. ``toc``: the PDF's bookmarks, as ``get_toc``
    gives them."""
    skip = book.scanned_pages | book.contents_pages  # the letters of a scan's OCR layer have no style to go by
    pages: dict[int, list[Block]] = {}
    for b in book.blocks:
        if b.parts and b.translatable and b.kind != "picture" and b.page not in skip:
            pages.setdefault(b.page, []).append(b)
    text = [b for blocks in pages.values() for b in blocks if b.kind in ("paragraph", "item")]
    body = _body_size(text)
    if not body:
        return
    named = _bookmarks(toc)
    bold_tells = sum(len(b.text) for b in text if b.parts[0].bold) <= BOLD_BOOK * sum(len(b.text) for b in text)
    large, minor = [], []
    for pno, blocks in pages.items():
        short = [b for b in blocks if b.kind == "paragraph" and _short(b)]
        listed = sum(bool(_PAGE_NUMBER.search(b.text)) and not b.parts[0].frame for b in blocks) >= ENTRIES
        framed = _framed_titles(blocks)
        for b in short:
            p, larger = b.parts[0], b.parts[0].size >= LARGER * body
            if _key(b.text) in named.get(pno, ()):
                (large if larger else minor).append(b)
            elif (listed and _PAGE_NUMBER.search(b.text) and not p.frame) or not _worded(b) or _labels(b, blocks):
                continue
            elif larger and (p.bold or p.centred):
                large.append(b)
            elif id(b) in framed or (p.bold and bold_tells and not p.frame and _stands_alone(b)):
                minor.append(b)
    _set_levels(book.blocks, large, minor)


def _body_size(text: list[Block]) -> float:
    sizes = Counter()
    for b in text:
        sizes[b.parts[0].size] += len(b.text)
    return sizes.most_common(1)[0][0] if sizes else 0.0


def _key(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def _bookmarks(toc) -> dict[int, set[str]]:
    """What the bookmarks to each page say; of "Chapter 2: Trees", its halves too, as pages set them apart."""
    named: dict[int, set[str]] = {}
    for _, title, page, *_ in toc:
        halves = re.split(r"\s*(?::|\s[–—-]\s)\s*", title, maxsplit=1)
        named.setdefault(page, set()).update(k for t in (title, *halves) if len(k := _key(t)) >= 3)
    return named


def _short(b: Block) -> bool:
    return (len(b.parts) == 1 and b.parts[0].lines <= MAX_LINES and len(b.text) <= MAX_LETTERS
            and len(b.text.split()) <= MAX_WORDS)


def _worded(b: Block) -> bool:
    """The text could be a title: it starts as one, has a word, and is no address, caption nor line of moves."""
    return bool(_STARTS.match(b.text) and not b.text.lstrip("\"'“‘«(¿¡*")[:1].islower()
                and re.search(r"[^\W\d_]{3}", b.text) and not _ADDRESS.search(b.text) and not _CAPTION.match(b.text)
                and not notation.is_notation_only(b.text))


def _stands_alone(b: Block) -> bool:
    """A text in bold at the size of the text is a title, not a remark or the moves of the game."""
    return not re.search(r"[.,;]\W*$", b.text) and not notation.spans(b.text)


def _labels(b: Block, blocks: list[Block]) -> bool:
    """The text opens the line of another ("Monday  The library opened…"), or stands in a row of a table."""
    r, size = pymupdf.Rect(b.parts[0].rect), b.parts[0].size
    for o in blocks:
        if o is b:
            continue
        for p in o.parts:
            line = pymupdf.Rect((p.boxes or [p.rect])[0])
            if p.page == b.page and min(r.y1, line.y1) - max(r.y0, line.y0) > 0.5 * min(r.height, line.height) and (
                    -1 <= line.x0 - r.x1 < BESIDE * size or -1 <= r.x0 - line.x1 < BESIDE * size):
                return True
    return False


def _framed_titles(blocks: list[Block]) -> set[int]:
    """The id() of the title in each box of the page: of a few short texts, the first in bold or else the first; over
    prose, a first text in bold."""
    held: dict[tuple, list[Block]] = {}
    for b in blocks:
        if b.parts[0].frame:
            held.setdefault(b.parts[0].frame, []).append(b)
    if len(held) > FRAMES:
        return set()
    titles = (_framed_title(texts) for texts in held.values() if not any(b.kind == "heading" for b in texts))
    return {id(b) for b in titles if b is not None}


def _framed_title(texts: list[Block]) -> Block | None:
    if len(texts) <= FRAME_TEXTS and all(_short(b) for b in texts):
        moves = all(notation.spans(b.text) for b in texts)
        return None if moves else next((b for b in texts if b.parts[0].bold), texts[0])
    first = texts[0]
    return first if first.parts[0].bold and _short(first) and _stands_alone(first) else None


def _set_levels(blocks: list[Block], large: list[Block], minor: list[Block]) -> None:
    """The larger titles go below those told by their size, the largest first, and above ``MINOR``."""
    top = max((b.level for b in blocks if b.kind == "heading" and b.level < MINOR), default=0)
    sizes = sorted({round(b.parts[0].size) for b in large}, reverse=True)
    for b in large:
        b.kind, b.level = "heading", min(top + 1 + sizes.index(round(b.parts[0].size)), MINOR)
    for b in minor:
        b.kind, b.level = "heading", MINOR
