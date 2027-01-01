"""Scanned books with no text layer: their pages read with Tesseract, so that they can be translated.

A scan is a picture of each page. When nothing has read it yet (no OCR program gave it a text layer), Ratica
reads it itself with Tesseract, the free OCR program, if it is installed: each such page is drawn at 300 dpi,
its diagrams painted over (a board's squares read as letters would be translated as words), and read in the
book's language; Tesseract writes what it read as invisible text, which is laid over the page in a copy of the
PDF. That copy is what is translated, as any scan with an OCR text layer (see ``scanned``), and it carries the
boxes of the diagrams found, so they are cut out of the page as pictures (and read, when the piece model is
installed; see ``diagram_ocr``).

Tesseract reads printed prose almost without error; chess notation less well (a figurine is read as a letter or
a sign), so the warnings say so. The copy is kept in Ratica's data folder and used again while the PDF does not
change (see ``copies``). The pages are kept one by one as they are read: a reading that was stopped goes on from there.

A scan that came with a text layer whose moves are garbled can be read again the same way (see ``reread``): in the copy
the new layer takes the place of the old one. In a scan that Acrobat set anew in type of its own (``retyped``) the
letters seen are the text, which stays: the words read are kept in the copy, for ``extract`` to correct its moves with.

Why Tesseract and not ChessVisionOFF's own text reader: on the scanned books measured, Tesseract read the prose
better and twice as fast, and it needs no model of its own nor torch.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pymupdf

from . import copies, diagram_ocr, glyph_ocr, layers, retyped, scanned
from .detect import detect_language

DPI = 300
BOARD_INK = 230  # at the finding resolution a board's hatched squares are a light grey, lighter than INK
BOARD_FIND_DPI = 50  # finer than scanned.FIND_DPI: a heading set close above a board stays apart from it
BOARD_DPI = 100
BOARD_CONTRAST = 0.03  # a board's squares alternate; prose in a dense block does not (its contrast is 0)
MIN_PAGES = 2  # a picture over a page or two (a cover, a photograph) does not make the book a scan …
MIN_SHARE = 0.1  # … nor pictures over less than this share of its pages
SAMPLE_PAGES = 3  # pages read first, to tell the book's language and what its pieces are printed with
VERSION = 11  # of the copy: a new version reads the books again
LATIN_SURE = 70  # Tesseract's mean certainty (of 100) under which pages read in English may be in Cyrillic
MORE_SURE = 10  # … which they are when read in Russian it is surer by this much
MAX_PIXELS = 50_000_000  # a page drawn larger than this (an A2 sheet at DPI has 35 million) is drawn at a lower dpi
PAGE_SECONDS = 600  # Tesseract is stopped on a page that takes it longer
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Ratica's language codes and Tesseract's names for their trained data.
TESSERACT_LANGS = {
    "en": "eng", "es": "spa", "de": "deu", "fr": "fra", "it": "ita", "pt": "por", "nl": "nld", "pl": "pol",
    "ru": "rus", "uk": "ukr", "bg": "bul", "tr": "tur", "az": "aze", "cs": "ces", "ro": "ron", "sv": "swe",
    "id": "ind", "vi": "vie", "el": "ell", "hu": "hun", "da": "dan", "no": "nor", "fi": "fin", "ca": "cat",
    "zh": "chi_sim", "ja": "jpn", "ko": "kor", "hi": "hin", "ar": "ara", "fa": "fas", "he": "heb",
}


def find_tesseract() -> Path | None:
    """The Tesseract program: named by RATICA_TESSERACT or TESSERACT_CMD, on the PATH, or where its Windows
    installer puts it."""
    for name in ("RATICA_TESSERACT", "TESSERACT_CMD"):
        if os.environ.get(name) and Path(os.environ[name]).is_file():
            return Path(os.environ[name])
    found = shutil.which("tesseract")
    if found:
        return Path(found)
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                 os.environ.get("LOCALAPPDATA") and Path(os.environ["LOCALAPPDATA"]) / "Programs"):
        if base and (Path(base) / "Tesseract-OCR" / "tesseract.exe").is_file():
            return Path(base) / "Tesseract-OCR" / "tesseract.exe"
    return None


def _run(args: list, **kw) -> subprocess.CompletedProcess:
    env = dict(os.environ, OMP_THREAD_LIMIT="1")  # one thread each: the pages are read side by side
    return subprocess.run([str(a) for a in args], check=True, capture_output=True, env=env,
                          creationflags=NO_WINDOW, **kw)


def installed_languages(exe) -> set[str]:
    out = _run([exe, "--list-langs"]).stdout.decode("utf-8", "replace")
    return {line.strip() for line in out.splitlines()[1:] if line.strip() and " " not in line.strip()}


def textless_scans(doc) -> list[int]:
    """The scanned pages (0-based) that have no text at all, be they many or few."""
    return [i for i, page in enumerate(doc) if not scanned.has_text(page) and scanned.is_scanned(page)]


def unread_pages(doc) -> list[int]:
    """The scanned pages (0-based) that have no text at all, when they make the book a scan: none for a book
    with a scanned cover or a photograph over a page or two."""
    pages = textless_scans(doc)
    enough = len(pages) >= MIN_PAGES or len(pages) == doc.page_count
    return pages if enough and len(pages) >= MIN_SHARE * doc.page_count else []


FRAME_DPI = 72  # one pixel a point: a board's frame is a line a pixel or two thick
FRAME_INK = 200
FRAME_SQUARE = 0.06  # a frame's height and width differ by less than this share
FRAME_SIDE = 0.9  # its sides are drawn along this share of their length at least
FRAME_BLANK = 0.05  # a board has hardly a blank row inside its frame; a box of prose has many (14% and more)
PAPER_INK = 240  # … where even a light hatching counts as ink
PAPER_TINT = 12  # ink is this much darker than the paper at least
COORDINATE_REACH = 0.8  # squares: the coordinates printed beside a board stand this close to its frame
COORDINATE_FILES = 6  # of the 8 files (ranks): marks centred on this many of them are its coordinates
COORDINATE_ASTRAY = 2  # marks off the files' middles that coordinates may come with (specks)


def _gray(page, dpi: int, clip=None) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, clip=clip)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]


def _runs(line: np.ndarray, min_length: int = 1) -> list[tuple[int, int]]:
    """The runs of True in ``line``, as (start, end), at least ``min_length`` long."""
    d = np.diff(np.concatenate(([0], line.astype(np.int8), [0])))
    return [(int(s), int(e)) for s, e in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)) if e - s >= min_length]


def _coordinate_margin(strip: np.ndarray, square: float) -> int:
    """How far the coordinates printed along one side of a board reach (only the frame's line when there are
    none). ``strip`` is the ink beside that side, its rows going away from the frame and its columns along it:
    coordinates are small marks centred on the files (or ranks), one to a file, nothing longer than a square, in
    one band (what follows a blank row is not theirs: a caption). The frame's own line, however thick or blurred,
    or a shaded band the coordinates are printed on, is passed over first, and is part of the board."""
    line = 0
    while line < len(strip) and strip[line].mean() > 0.5:
        line += 1
    strip = _first_band(strip[line:])
    if not _coordinates(strip, square):
        return line
    return line + int(np.flatnonzero(strip.any(axis=1))[-1]) + 2


def _first_band(strip: np.ndarray) -> np.ndarray:
    marked = strip.any(axis=1)
    if marked.any():  # the band of marks only, not what is printed after a blank row (a caption)
        first = int(np.argmax(marked))
        blank = np.flatnonzero(~marked[first:])
        if len(blank):
            strip = strip[:first + int(blank[0])]
    return strip


def _coordinates(strip: np.ndarray, square: float) -> bool:
    """Whether the marks in ``strip`` are coordinates: one to a file on enough of them, few specks besides."""
    files, astray = set(), 0
    for start, end in _runs(strip.any(axis=0)):
        if end - start > COORDINATE_REACH * square:
            return False  # a word, a line: text, not coordinates
        k = (start + end) / 2 / square - 0.5
        if abs(k - round(k)) > 0.3:
            astray += 1
        elif round(k) in files:
            return False  # two marks on one file: the letters of a caption
        else:
            files.add(round(k))
    return len(files) >= COORDINATE_FILES and astray <= COORDINATE_ASTRAY


def framed_boards(page) -> list[pymupdf.Rect]:
    """Boards drawn in a square frame (two long lines, as far apart as they are long, joined by two more), with
    no blank row inside, together with the coordinates printed along their sides."""
    gray = _gray(page, FRAME_DPI)
    # Anything darker than the paper is ink here, on tinted paper too.
    ink, paper = gray < FRAME_INK, gray < min(PAPER_INK, float(np.median(gray)) - PAPER_TINT)
    boards = _outermost(_frames(ink, paper))
    to_page = ~pymupdf.Matrix(FRAME_DPI / 72, FRAME_DPI / 72)
    return [_with_coordinates(gray, board) * to_page for board in boards]


def _frames(ink: np.ndarray, paper: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Every square frame, its pixels (x0, y0, x1, y1), from each pair of long lines of ink that may be its top
    and bottom."""
    h, w = ink.shape
    lines = [(y, a, b) for y in range(h) for a, b in _runs(ink[y], int(scanned.BOARD_MIN_WIDTH * w))]
    found = []
    for i, (top, a0, a1) in enumerate(lines):
        for bottom, b0, b1 in lines[i + 1:]:
            if _is_frame(ink, paper, (top, a0, a1), (bottom, b0, b1)):
                found.append((a0, top, a1, bottom + 1))
    return found


def _is_frame(ink: np.ndarray, paper: np.ndarray, upper: tuple[int, int, int], lower: tuple[int, int, int]) -> bool:
    """Whether two lines (row, first and last column) are the top and bottom of a board's frame: as far apart as
    they are long, joined by two sides, with hardly a blank row inside."""
    (top, a0, a1), (bottom, b0, b1) = upper, lower
    side = a1 - a0
    if not (abs(a0 - b0) <= 3 and abs(a1 - b1) <= 3 and abs(bottom - top - side) <= FRAME_SQUARE * side):
        return False
    left = ink[top:bottom, max(0, a0 - 1):a0 + 3].any(axis=1).mean()
    right = ink[top:bottom, max(0, a1 - 3):a1 + 1].any(axis=1).mean()
    m = 2 + int(0.04 * side)  # past the frame, however thick
    inside = paper[top + m:bottom - m, a0 + m:a1 - m]
    return bool(left >= FRAME_SIDE and right >= FRAME_SIDE and inside.size and (
        inside.sum(axis=1) < 0.02 * inside.shape[1]).mean() <= FRAME_BLANK)


def _outermost(found: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    """The frames that are inside no other one."""
    boards = []
    for x0, y0, x1, y1 in sorted(found, key=lambda r: r[0] - r[2]):  # the outer frame of a doubled one
        if any(x0 < b[2] and b[0] < x1 and y0 < b[3] and b[1] < y1 for b in boards):
            continue
        boards.append((x0, y0, x1, y1))
    return boards


def _with_coordinates(gray: np.ndarray, board: tuple[int, int, int, int]) -> pymupdf.Rect:
    """The board's frame, in pixels, with the coordinates printed along its sides."""
    x0, y0, x1, y1 = board
    square, reach = (x1 - x0) / 8, int(COORDINATE_REACH * (x1 - x0) / 8)
    sides = [gray[max(0, y0 - reach):y0, x0:x1][::-1], gray[y1:y1 + reach, x0:x1],
             gray[y0:y1, max(0, x0 - reach):x0][:, ::-1].T, gray[y0:y1, x1:x1 + reach].T]
    # Ink is darker than the paper right around the board, which may be tinted (the page, or a box).
    level = min(PAPER_INK, float(np.median(np.concatenate([s.ravel() for s in sides]))) - PAPER_TINT)
    top, bottom, left, right = (_coordinate_margin(s < level, square) for s in sides)
    return pymupdf.Rect(x0 - left, y0 - top, x1 + right, y1 + bottom)


def board_regions(page) -> list[pymupdf.Rect]:
    """The diagrams on a scanned page with no text layer: boards in a square frame (``framed_boards``), and ink
    patches that are large, nearly square and dense (as ``scanned.diagram_regions`` finds them, light hatching
    counted as ink) in which an 8 x 8 grid of alternating squares stands. None is looked for on a page too large to
    be a book's."""
    if _dpi(page) < DPI:
        return []
    boxes = framed_boards(page)
    for rect in scanned.diagram_regions(page, ink_level=BOARD_INK, dpi=BOARD_FIND_DPI):
        if any(rect.intersects(b) for b in boxes):
            continue
        board = diagram_ocr.board(_gray(page, BOARD_DPI, rect).astype(np.float32) / 255)
        if board is not None and diagram_ocr.checker_contrast(board) >= BOARD_CONTRAST:
            boxes.append(rect)
    return boxes


def _png_gray(path: Path) -> np.ndarray:
    pix = pymupdf.Pixmap(str(path))
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]


def _dpi(page) -> int:
    """The resolution the page is drawn at to be read: DPI, or what keeps it within ``MAX_PIXELS``."""
    inches = abs(page.rect) / 72 ** 2
    return DPI if inches * DPI ** 2 <= MAX_PIXELS else max(1, int((MAX_PIXELS / inches) ** 0.5))


def _page_image(page, boards, path: Path) -> None:
    """The page drawn in grey at DPI (less for a huge one), its diagrams painted white, saved as PNG."""
    dpi = _dpi(page)
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    to_pixels = pymupdf.Matrix(dpi / 72, dpi / 72)
    for rect in boards:
        pix.set_rect((rect * to_pixels).irect & pix.irect, (255,))
    pix.save(path)


def _sample(pages: list[int]) -> list[int]:
    middle = pages[len(pages) // 3: 2 * len(pages) // 3 + 1] or pages
    step = max(1, len(middle) // SAMPLE_PAGES)
    return middle[::step][:SAMPLE_PAGES]


def _sampled(exe, doc, pages: list[int], lang: str) -> list[tuple[str, np.ndarray]]:
    """A few of ``pages`` read in ``lang``: each one's hOCR and its picture."""
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(SAMPLE_PAGES) as pool:
        some = _sample(pages)
        for i in some:
            _page_image(doc[i], board_regions(doc[i]), Path(tmp) / f"p{i}.png")
        read = list(pool.map(lambda i: _tesseract_page(exe, tmp, lang, i)[1], some))
        return [(hocr, _png_gray(Path(tmp) / f"p{i}.png").copy()) for i, hocr in zip(some, read)]


def _sureness(sample: list[tuple[str, np.ndarray]]) -> float:
    """How sure Tesseract was of the words of the pages (0 to 100), on average; 100 for pages without any."""
    sure = [w.sure for hocr, _ in sample for w in glyph_ocr._hocr_words(hocr)]
    return sum(sure) / len(sure) if sure else 100


def survey(exe, doc, pages: list[int], installed: set[str], source: str | None = None, glyphs=None
           ) -> glyph_ocr.Print:
    """What the book is printed with, from a few of its pages: Tesseract's language for it (the source language when
    it is given, else the one the pages read in English look like; English when its data is not installed) and, with
    the glyph model, whether its pieces are figurines or letters."""
    english = "eng" if "eng" in installed else sorted(installed)[0]
    given = TESSERACT_LANGS.get(source) if source and source != "auto" else None
    if source and source != "auto" and glyphs is None:  # nothing to learn from the pages
        return glyph_ocr.Print("", given if given in installed else english)
    sample = _sampled(exe, doc, pages, given if given in installed else english)
    if not source or source == "auto":
        if "rus" in installed and _sureness(sample) < LATIN_SURE:  # Cyrillic read in English looks like any language
            russian = _sampled(exe, doc, pages, "rus")
            if _sureness(russian) >= _sureness(sample) + MORE_SURE:
                sample = russian
        words = " ".join(w.text for hocr, _ in sample for w in glyph_ocr._hocr_words(hocr))
        given = TESSERACT_LANGS.get(detect_language(words) or "en")
    lang = given if given in installed else english
    return glyph_ocr.Print(glyph_ocr.family(sample, glyphs) if glyphs is not None else "", lang)


def replaceable(doc, pages=None) -> list[int]:
    """The scanned pages (0-based), of ``pages`` if given, whose text an OCR program wrote and another reading may take
    the place of (``layers``) or correct (``retyped``)."""
    return sorted({*layers.layered_pages(doc, pages), *retyped.pages(doc, pages)})


def cache_path(pdf: Path) -> Path:
    """Where the copy of ``pdf`` with a text layer is kept: under its own name, in a folder named after the
    file's place, size and time of change, and the glyph model's (a model put in later reads the book again)."""
    return copies.folder() / _key(Path(pdf).resolve(), VERSION) / Path(pdf).name


def _key(pdf: Path, version: int) -> str:
    st = pdf.stat()
    model = ",".join(f"{f.stat().st_size}:{f.stat().st_mtime_ns}" for f in glyph_ocr.model_paths() if f.is_file())
    return hashlib.sha1(f"{pdf}|{st.st_size}|{st.st_mtime_ns}|{version}|{model}".encode()).hexdigest()[:16]


def older_copy(pdf) -> Path | None:
    """The copy an earlier version of Ratica made of ``pdf``, the latest of them."""
    pdf = Path(pdf)
    places = (copies.folder() / _key(pdf.resolve(), v) for v in range(VERSION - 1, 0, -1))
    return next(filter(None, map(copies.copy_in, places)), None)


def decision(pdf: Path) -> str:
    """What the reader chose for a scan with a text layer of its own (``copies.decide``), in this version of Ratica or
    in an earlier one."""
    places = (copies.folder() / _key(pdf.resolve(), v) for v in range(VERSION - 1, 0, -1))
    return next(filter(None, map(copies.decision, (cache_path(pdf).parent, *places))), "")


def _reread(pdf: Path) -> bool:
    return decision(pdf) == copies.REREAD


def current_path(pdf: Path, source: str | None = None) -> Path:
    """Where the copy that this version makes of ``pdf`` is, or would be: one place for the pages with no text read, and
    another for those with a text layer read again too. Read in another language than ``source`` and used by a
    translation, it stays, and ``source`` has a place of its own."""
    path = cache_path(pdf)
    if _reread(pdf):
        path = path.parent.with_name(path.parent.name + "-r") / path.name
    want = _asked(source)
    if want and path.exists() and _read_of(path).get("lingua") != want and copies.in_use(path.parent):
        return path.parent.with_name(f"{path.parent.name}-{want}") / path.name
    return path


def reading(doc) -> dict | None:
    """What Ratica wrote into a copy it read (``{"lingua": "spa", "lidas": [pages], "paginas": {...}}``), or
    None for any other PDF."""
    try:
        if scanned.RATICA_DIAGRAMS not in doc.embfile_names():
            return None
        return json.loads(doc.embfile_get(scanned.RATICA_DIAGRAMS))
    except (ValueError, RuntimeError):
        return None


def _read_of(path: Path) -> dict:
    """What ``reading`` says of the copy at ``path``; {} when there is none."""
    try:
        with pymupdf.open(path) as doc:
            return reading(doc) or {}
    except (RuntimeError, ValueError, OSError):
        return {}


def searchable(pdf, source: str | None = None, on_progress=None, should_stop=None, exe=None,
               only: list[int] | None = None, out: Path | None = None) -> Path | None:
    """Read the scanned pages of ``pdf`` that have no text with Tesseract, and write the copy with their text
    layer (see ``cache_path``). Returns its path; None when there is nothing to read, Tesseract is missing or
    ``should_stop`` said so: the pages read until then are kept beside the copy's place, and the next call goes on
    from them. A page that cannot be read is left without text, and named in the copy (``failed_pages``).
    ``only`` (0-based pages) makes a copy of those pages alone, written to ``out`` in a folder of its own: it is not
    the book's, and is not kept for its translation; a text layer the pages have stays."""
    if (only is None) != (out is None):
        raise ValueError("a copy of some pages needs a place of its own")
    pdf = Path(pdf)
    exe = exe or find_tesseract()
    if exe is None:
        return None
    installed = installed_languages(exe)
    if not installed:
        return None
    with pymupdf.open(pdf) as doc:
        if only is not None:
            doc.select(only)
        again = only is None and _reread(pdf)
        layered = layers.layered_pages(doc) if again else []
        typed = retyped.pages(doc) if again else []
        pages = sorted({*(unread_pages(doc) if only is None else textless_scans(doc)), *layered, *typed})
        if not pages:
            return None
        glyphs = glyph_ocr.load()
        out = out or current_path(pdf, source)
        kept = _Kept(pdf, out.parent, source)
        book = kept.book() or survey(exe, doc, pages, installed, source, glyphs)
        failed = _read_pages(exe, doc, pages, book, glyphs, kept, on_progress, should_stop, frozenset(typed))
        if failed is None:
            return None
        read = [i for i in pages if i not in failed]
        boards, changed = _lay_over(doc, [i for i in read if i not in typed], kept, layers.book_words(doc, layered))
        words = {} if book.letters else {str(i): kept.words(i) for i in read if i in typed}
        info = {"unidade": "pt", "ocr": "tesseract", "lingua": book.lang, "familia": book.family, "lidas": read,
                "falharam": failed, "figurinhas": changed, "glifos": glyphs is not None, "paginas": boards,
                retyped.READ: words}
        _save_copy(doc, out, info)
    if not failed:
        kept.clear()
    return out


class _Kept:
    """The pages of a book read so far, in a folder of their own until the copy is whole: what the book is printed
    with, and of each page its text-only PDF, the boxes of its diagrams and how many words the glyph model changed.
    ``source`` is the language they are asked for in."""

    def __init__(self, pdf: Path, place: Path, source: str | None):
        self.pdf = pdf
        self.folder = place / f"{pdf.stem}.pages"
        self.asked = _asked(source)

    def book(self) -> glyph_ocr.Print | None:
        """What the pages kept were read as; None when there is none, or when they were read in another language than
        the one asked for now, and are dropped."""
        try:
            told = json.loads((self.folder / "book.json").read_text(encoding="utf-8"))
            book = glyph_ocr.Print(told["family"], told["lang"])
            before = told["asked"]
        except (OSError, ValueError, KeyError, TypeError):
            self.clear()
            return None
        if self.asked in (None, book.lang, before):
            return book
        self.clear()
        return None

    def start(self, book: glyph_ocr.Print):
        copies.begin(self.folder.parent, self.pdf)
        told = {"family": book.family, "lang": book.lang, "asked": self.asked}
        copies.write_whole(self.folder / "book.json", json.dumps(told).encode())

    def has(self, i: int) -> bool:
        return (self.folder / f"{i}.json").is_file() and (self.folder / f"{i}.pdf").is_file()

    def put(self, i: int, layer: bytes, boards: list[pymupdf.Rect], changed: int, words: list[list] = ()):
        copies.write_whole(self.folder / f"{i}.pdf", layer)
        boxes = [{"bbox": [round(v, 2) for v in r]} for r in boards]
        told = {"boxes": boxes, "changed": changed, "words": words}
        copies.write_whole(self.folder / f"{i}.json", json.dumps(told).encode())  # last: the page is whole

    def get(self, i: int) -> tuple[bytes, list[dict], int]:
        told = json.loads((self.folder / f"{i}.json").read_text(encoding="utf-8"))
        return (self.folder / f"{i}.pdf").read_bytes(), told["boxes"], told["changed"]

    def words(self, i: int) -> list[list]:
        """The words read on a page that keeps its text, with their places (``retyped.in_points``)."""
        return json.loads((self.folder / f"{i}.json").read_text(encoding="utf-8"))["words"]

    def clear(self):
        shutil.rmtree(self.folder, ignore_errors=True)


def _lay_over(doc, pages: list[int], kept: _Kept, known: set[str]) -> tuple[dict[str, list[dict]], int]:
    """Tesseract's text laid over each page it read; the diagrams' boxes by page, and how many words the glyph model
    changed in all. A page with a text layer of its own keeps it when the new one has lost some of its prose (the
    book's words, ``known``), or when it does not come off."""
    boxes, changed = {}, 0
    for i in pages:
        layer, boards, words = kept.get(i)
        page = doc[i]
        with pymupdf.open("pdf", layer) as text:
            if scanned.has_text(page):
                if not layers.keeps_prose(page.get_text(), text[0].get_text(), known) or not layers.take_off(doc, i):
                    continue
                page = doc[i]
            page.show_pdf_page(page.rect * page.derotation_matrix, text, 0, overlay=True, rotate=page.rotation)
        boxes[str(i)] = boards
        changed += words
    return boxes, changed


def _read_pages(exe, doc, pages: list[int], book: glyph_ocr.Print, glyphs, kept: _Kept, on_progress, should_stop,
                typed: frozenset[int] = frozenset()) -> list[int] | None:
    """Every page not in ``kept`` yet read into it, and the words of the ``typed`` ones, whose text stays. The pages that could not be read; None when ``should_stop`` said
    so. When none can be read, the first one's error is raised."""
    todo = [i for i in pages if not kept.has(i)]
    done, failed, error = len(pages) - len(todo), [], None
    workers = max(1, min(len(pages), (os.cpu_count() or 2) // 2))
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(workers) as pool:
        ahead, begun = iter(todo), deque()
        while True:
            # pymupdf draws the pages here, one at a time, a few ahead of Tesseract, which reads them side by side.
            while len(begun) < 2 * workers and (i := next(ahead, None)) is not None:
                if _stopped(pool, should_stop):
                    return None
                boards = board_regions(doc[i])
                _page_image(doc[i], boards, Path(tmp) / f"p{i}.png")
                begun.append((i, boards, pool.submit(_tesseract_page, exe, tmp, book.lang, i)))
            if not begun:
                break
            if _stopped(pool, should_stop):
                return None
            i, boards, page = begun.popleft()
            picture, changed, words = Path(tmp) / f"p{i}.png", 0, []
            try:
                layer, hocr = page.result()
                if i in typed and glyphs is not None:
                    gray = _png_gray(picture)
                    found, changed = glyph_ocr.words_as_read(hocr, gray, glyphs, book)
                    words = retyped.in_points(found, gray, doc[i])
                elif glyphs is not None:  # the figurines Tesseract cannot read, from ChessVisionOFF's glyph model
                    layer, changed = glyph_ocr.fix_figurines(layer, hocr, _png_gray(picture), glyphs, book)
            except (subprocess.SubprocessError, OSError, RuntimeError, ValueError, MemoryError) as e:
                failed.append(i)
                error = error or e
            else:
                if not kept.folder.is_dir():
                    kept.start(book)
                kept.put(i, layer, boards, changed, words)
            for file in Path(tmp).glob(f"p{i}.*"):
                file.unlink(missing_ok=True)
            done += 1
            if on_progress:
                on_progress(done, len(pages))
    if error and len(failed) == len(pages):
        raise error
    return failed


def _stopped(pool: ThreadPoolExecutor, should_stop) -> bool:
    """Whether the reading was asked to stop; the pages not begun yet are left out of ``pool`` then."""
    stop = bool(should_stop and should_stop())
    if stop:
        pool.shutdown(cancel_futures=True)
    return stop


def _tesseract_page(exe, tmp: str, lang: str, i: int) -> tuple[bytes, str]:
    """Tesseract's text-only PDF and hOCR of page ``i``, drawn in the folder ``tmp``."""
    base = Path(tmp) / f"p{i}"
    _run([exe, base.with_suffix(".png"), base, "-l", lang, "--dpi", DPI, "-c", "textonly_pdf=1", "pdf",
          "hocr"], timeout=PAGE_SECONDS)
    return base.with_suffix(".pdf").read_bytes(), base.with_suffix(".hocr").read_text(encoding="utf-8")


def _save_copy(doc, out: Path, info: dict):
    """``doc`` saved as the copy ``out``, with what Ratica read in it (``info``)."""
    if scanned.RATICA_DIAGRAMS in doc.embfile_names():
        doc.embfile_del(scanned.RATICA_DIAGRAMS)
    doc.embfile_add(scanned.RATICA_DIAGRAMS, json.dumps(info).encode("utf-8"))
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_suffix(".part")
    doc.save(part, garbage=3, deflate=True)
    part.replace(out)


def failed_pages(copy: Path) -> list[int]:
    """The pages (0-based) of the ``copy`` that could not be read when it was made."""
    return _read_of(copy).get("falharam", [])


def unread(copy: Path) -> list[int]:
    """The pages (0-based) of the book that could not be read when its ``copy`` was made."""
    return failed_pages(copy) if copies.key_of(copy) != copies.THE_PDF else []


def _asked(source: str | None) -> str | None:
    """Tesseract's name for the source language; None when it is to be told from the pages."""
    return TESSERACT_LANGS.get(source) if source and source != "auto" else None


def _ready(pdf: Path, source: str | None, used: str) -> Path | None:
    """What there is to translate ``pdf`` from without reading any page: the copy its translation was made from
    (``used``, a job's record of it), this version's, or one that another translation uses. A copy read in another
    language than ``source`` does not count, unless Tesseract has no data for it: it would read English again."""
    if used == copies.THE_PDF:
        with pymupdf.open(pdf) as doc:
            if not unread_pages(doc):
                return pdf
        used = ""
    place, current = copies.folder() / used, current_path(pdf, source)
    mine = copies.copy_in(place) if used else None
    if mine is not None and not copies.made_of(place, pdf) and mine != older_copy(pdf):
        mine = None  # another book was put at the PDF's place
    others = [c for c in copies.used_copies(pdf) if not (copies.is_reread(copies.key_of(c))
                                                         and decision(pdf) == copies.KEEP)]
    return next((c for c in (mine, current if current.exists() else None, *others)
                 if c is not None and _in_language(c, source)), None)


def _in_language(copy: Path, source: str | None) -> bool:
    want = _asked(source)
    if want is None or _read_of(copy).get("lingua") in (want, None):
        return True
    exe = find_tesseract()
    return exe is None or want not in installed_languages(exe)


def pending(pdf, used: str = "") -> int:
    """How many pages of ``pdf`` ``readable`` would read now: scanned pages with no text, when Tesseract is
    installed and they were not read before."""
    pdf = Path(pdf)
    if find_tesseract() is None or _ready(pdf, None, used) is not None:
        return 0
    with pymupdf.open(pdf) as doc:
        return len({*unread_pages(doc), *(replaceable(doc) if _reread(pdf) else ())})


def left_unread(pdf, text_pdf) -> bool:
    """True when ``readable`` gave back ``pdf`` itself although Tesseract could read some of its pages: it was
    stopped before it had read them."""
    pdf = Path(pdf)
    if Path(text_pdf) != pdf or find_tesseract() is None:
        return False
    with pymupdf.open(pdf) as doc:
        return bool(unread_pages(doc)) or _reread(pdf) and not current_path(pdf).exists()


def incomplete(pdf, source: str | None = None) -> bool:
    """The reading of the book's pages was stopped: some of them are kept, for a copy that is not made yet, or none."""
    current = current_path(Path(pdf), source)
    return not current.exists() or bool(unread(current))


def ready(pdf, used: str) -> Path | None:
    """What ``readable`` gives when no page has to be read for it; None when some have."""
    return _ready(Path(pdf), None, used)


def outdated(pdf, text_pdf) -> bool:
    """Reading the pages again would make another copy than ``text_pdf``: an earlier version made it, or some of its
    pages could not be read."""
    text_pdf = Path(text_pdf)
    if copies.key_of(text_pdf) == copies.THE_PDF or find_tesseract() is None:
        return False
    now, mine = current_path(Path(pdf)).parent.name, text_pdf.parent.name
    return mine not in (now, f"{now}-{_read_of(text_pdf).get('lingua')}") or bool(unread(text_pdf))


def readable(pdf, source: str | None = None, on_progress=None, should_stop=None, used: str = "",
             again: bool = False) -> Path:
    """The PDF to translate: the copy of ``pdf`` whose scanned pages Tesseract read (made now, or kept from
    before), or ``pdf`` itself when it has no such pages or Tesseract is not installed. ``used`` is the copy the
    book's translation was made from, as its job records it (see ``copies``): it goes on from that one, whatever version
    made it. ``again`` reads the book as this version does, and the pages that could not be read before."""
    pdf = Path(pdf)
    if again:
        current = current_path(pdf, source)
        ready = current if current.exists() and not unread(current) and _in_language(current, source) else None
    else:
        ready = _ready(pdf, source, used)
    return ready or searchable(pdf, source, on_progress, should_stop) or pdf
