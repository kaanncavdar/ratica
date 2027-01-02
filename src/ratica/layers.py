"""The text layer a scan came with: whether its moves are whole, what of its prose another reading keeps, and how it is
taken off a copy of the page to put a better one in its place."""
import re
from collections import Counter

import numpy as np
import pymupdf

from . import notation, scanned

WORD = re.compile(r"(?<!\w)[^\W\d_]{4,}(?!\w)")
KNOWN_PAGES = 3  # a word is one of the book's when it is on this many of its pages: what OCR garbles is not
MOST_LOST = 0.03  # of the book's words on a page, this share may be missing from another reading of it …
FEW_LOST = 2  # … or this many: a word parted at the end of a line is lost to one reading or to the other
INK, CHECK_DPI = 128, 100
MOST_CHANGED = 0.0005  # of the page's ink, when its text layer is taken off: none of it is to be seen
DASHES = re.compile(r"\s*[-–—−]\s*(?=[a-h][1-8])")


def layered_pages(doc, pages=None) -> list[int]:
    """The scanned pages (0-based), of ``pages`` if given, with a text layer none of which is seen: another may take its
    place."""
    return [i for i in (range(len(doc)) if pages is None else pages) if scanned.has_text(doc[i])
            and scanned.invisible_share(doc[i]) == 1.0 and _pictured(doc[i])]


def _pictured(page) -> bool:
    """Pictures cover the page as a scan's do (``scanned.picture_cover``, which is slower: it looks each one up)."""
    covered = set()
    for info in page.get_image_info():
        covered.update(scanned.grid_cells(page, pymupdf.Rect(info["bbox"])))
    return len(covered) >= scanned.SCAN_COVER * scanned.COVER_GRID ** 2


def piece_moves(text: str, lang: str = "en") -> int:
    """How many whole moves of a piece, or moves in long notation, ``text`` has, in figurines or ``lang``'s letters."""
    pieces = [*notation.PIECE_LETTERS.get(lang, notation.PIECE_LETTERS["en"]), *notation.FIGURINES]
    piece = f"(?:{'|'.join(map(re.escape, pieces))})"
    text = DASHES.sub("-", text)
    square = "[a-h][1-8]"
    return len(re.findall(rf"(?<!\w){piece}?{square}[-:x×]{square}(?!\w)"
                          rf"|(?<!\w){piece}[a-h]?[1-8]?[x:×]?{square}(?!\w|-{square})", text))


def words(text: str) -> Counter:
    return Counter(w.lower() for w in WORD.findall(text) if not set(w.lower()) <= set("abcdefgh"))  # no coordinates


def book_words(doc, pages: list[int]) -> set[str]:
    """The words of the book, as its own text layer has them."""
    on = Counter(w for i in pages for w in set(words(doc[i].get_text())))
    return {w for w, n in on.items() if n >= KNOWN_PAGES}


def keeps_prose(before: str, after: str, known: set[str]) -> bool:
    """The reading ``after`` has the book's words that ``before`` has, but for a few."""
    had = Counter({w: n for w, n in words(before).items() if w in known})
    return (had - words(after)).total() <= max(FEW_LOST, MOST_LOST * had.total())


def take_off(doc, i: int) -> bool:
    """Take the text layer off page ``i``; False, and the page as it was, when it would not come off without a trace."""
    with pymupdf.open() as trial:
        trial.insert_pdf(doc, from_page=i, to_page=i)
        before = _ink(trial[0])
        _erase(trial[0])
        after = _ink(trial[0])
        if scanned.has_text(trial[0]) or (before != after).sum() > MOST_CHANGED * before.sum():
            return False
    _erase(doc[i])
    return True


def _erase(page):
    page.add_redact_annot((page.rect * page.derotation_matrix).normalize(), fill=False, cross_out=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                          text=pymupdf.PDF_REDACT_TEXT_REMOVE)


def _ink(page) -> np.ndarray:
    pix = page.get_pixmap(dpi=CHECK_DPI, colorspace=pymupdf.csGRAY)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width] < INK
