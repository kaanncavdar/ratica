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
change.

Why Tesseract and not ChessVisionOFF's own text reader: on the scanned books measured, Tesseract read the prose
better and twice as fast, and it needs no model of its own nor torch.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pymupdf

from . import diagram_ocr, glyph_ocr, paths, scanned
from .detect import detect_language

DPI = 300
BOARD_INK = 230  # at the finding resolution a board's hatched squares are a light grey, lighter than INK
BOARD_FIND_DPI = 50  # finer than scanned.FIND_DPI: a heading set close above a board stays apart from it
BOARD_DPI = 100
BOARD_CONTRAST = 0.03  # a board's squares alternate; prose in a dense block does not (its contrast is 0)
MIN_PAGES = 2  # a picture over a page or two (a cover, a photograph) does not make the book a scan …
MIN_SHARE = 0.1  # … nor pictures over less than this share of its pages
SAMPLE_PAGES = 3  # pages read first, to tell the book's language and what its pieces are printed with
VERSION = 9  # of the copy: a new version reads the books again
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


def unread_pages(doc) -> list[int]:
    """The scanned pages (0-based) that have no text at all, when they make the book a scan: none for a book
    with a scanned cover or a photograph over a page or two."""
    pages = [i for i, page in enumerate(doc) if scanned.is_scanned(page) and not scanned.has_text(page)]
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
    counted as ink) in which an 8 x 8 grid of alternating squares stands."""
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


def _page_image(page, boards, path: Path) -> None:
    """The page drawn in grey at DPI, its diagrams painted white, saved as PNG."""
    pix = page.get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY)
    to_pixels = pymupdf.Matrix(DPI / 72, DPI / 72)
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
        words = " ".join(w.text for hocr, _ in sample for w in glyph_ocr._hocr_words(hocr))
        given = TESSERACT_LANGS.get(detect_language(words) or "en")
    lang = given if given in installed else english
    return glyph_ocr.Print(glyph_ocr.family(sample, glyphs) if glyphs is not None else "", lang)


def cache_path(pdf: Path) -> Path:
    """Where the copy of ``pdf`` with a text layer is kept: under its own name, in a folder named after the
    file's place, size and time of change, and the glyph model's (a model put in later reads the book again)."""
    pdf = Path(pdf).resolve()
    st = pdf.stat()
    model = ",".join(f"{f.stat().st_size}:{f.stat().st_mtime_ns}" for f in glyph_ocr.model_paths() if f.is_file())
    key = hashlib.sha1(f"{pdf}|{st.st_size}|{st.st_mtime_ns}|{VERSION}|{model}".encode()).hexdigest()[:16]
    return paths.data_dir() / "ocr" / key / pdf.name


def reading(doc) -> dict | None:
    """What Ratica wrote into a copy it read (``{"lingua": "spa", "lidas": [pages], "paginas": {...}}``), or
    None for any other PDF."""
    try:
        if scanned.RATICA_DIAGRAMS not in doc.embfile_names():
            return None
        return json.loads(doc.embfile_get(scanned.RATICA_DIAGRAMS))
    except (ValueError, RuntimeError):
        return None


def _cached_language(path: Path) -> str | None:
    try:
        with pymupdf.open(path) as doc:
            return (reading(doc) or {}).get("lingua")
    except (RuntimeError, ValueError):
        return None


def searchable(pdf, source: str | None = None, on_progress=None, should_stop=None, exe=None) -> Path | None:
    """Read the scanned pages of ``pdf`` that have no text with Tesseract, and write the copy with their text
    layer (see ``cache_path``). Returns its path; None when there is nothing to read, Tesseract is missing or
    ``should_stop`` said so."""
    pdf = Path(pdf)
    exe = exe or find_tesseract()
    if exe is None:
        return None
    installed = installed_languages(exe)
    if not installed:
        return None
    with pymupdf.open(pdf) as doc:
        pages = unread_pages(doc)
        if not pages:
            return None
        glyphs = glyph_ocr.load()
        book = survey(exe, doc, pages, installed, source, glyphs)
        read = _read_pages(exe, doc, pages, book, glyphs, on_progress, should_stop)
        if read is None:
            return None
        layers, boards, glyphs, figurines = read
        _lay_over(doc, pages, layers)
        info = {"unidade": "pt", "ocr": "tesseract", "lingua": book.lang, "familia": book.family, "lidas": pages, "figurinhas": figurines,
                "glifos": glyphs, "paginas": _boxes(pages, boards)}
        return _saved_copy(doc, pdf, info)


def _lay_over(doc, pages: list[int], layers: dict[int, bytes]) -> None:
    """Tesseract's text laid over each page it read."""
    for i in pages:
        page = doc[i]
        with pymupdf.open("pdf", layers[i]) as layer:
            page.show_pdf_page(page.rect, layer, 0, overlay=True)


def _boxes(pages: list[int], boards: dict[int, list[pymupdf.Rect]]) -> dict[str, list[dict]]:
    return {str(i): [{"bbox": [round(v, 2) for v in r]} for r in boards[i]] for i in pages}


def _read_pages(exe, doc, pages: list[int], book: glyph_ocr.Print, glyphs, on_progress, should_stop) -> tuple | None:
    """Tesseract's text-only page of each page (index -> PDF bytes), the diagrams hidden from it on each, whether
    the glyph model put the figurines right and how many words it changed; None when ``should_stop`` said so."""
    figurines = 0
    boards = {}
    layers = {}
    workers = max(1, min(len(pages), (os.cpu_count() or 2) // 2))
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(workers) as pool:
        futures = {}
        for i in pages:  # pymupdf draws the pages here, one at a time; Tesseract reads them side by side
            if _stopped(pool, should_stop):
                return None
            boards[i] = board_regions(doc[i])
            _page_image(doc[i], boards[i], Path(tmp) / f"p{i}.png")
            futures[i] = pool.submit(_tesseract_page, exe, tmp, book.lang, i)
        for n, i in enumerate(pages, start=1):
            if _stopped(pool, should_stop):
                return None
            layers[i], hocr = futures[i].result()
            if glyphs is not None:  # the figurines Tesseract cannot read, from ChessVisionOFF's glyph model
                layers[i], changed = glyph_ocr.fix_figurines(layers[i], hocr, _png_gray(Path(tmp) / f"p{i}.png"),
                                                             glyphs, book)
                figurines += changed
            if on_progress:
                on_progress(n, len(pages))
    return layers, boards, glyphs is not None, figurines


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
          "hocr"])
    return base.with_suffix(".pdf").read_bytes(), base.with_suffix(".hocr").read_text(encoding="utf-8")


def _saved_copy(doc, pdf: Path, info: dict) -> Path:
    """``doc`` saved as the copy of ``pdf`` (``cache_path``), with what Ratica read in it (``info``)."""
    if scanned.RATICA_DIAGRAMS in doc.embfile_names():
        doc.embfile_del(scanned.RATICA_DIAGRAMS)
    doc.embfile_add(scanned.RATICA_DIAGRAMS, json.dumps(info).encode("utf-8"))
    out = cache_path(pdf)
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_suffix(".part")
    doc.save(part, garbage=3, deflate=True)
    part.replace(out)
    return out


def pending(pdf) -> int:
    """How many pages of ``pdf`` ``readable`` would read now: scanned pages with no text, when Tesseract is
    installed and they were not read before."""
    pdf = Path(pdf)
    if cache_path(pdf).exists() or find_tesseract() is None:
        return 0
    with pymupdf.open(pdf) as doc:
        return len(unread_pages(doc))


def left_unread(pdf, text_pdf) -> bool:
    """True when ``readable`` gave back ``pdf`` itself although Tesseract could read some of its pages: it was
    stopped before it had read them."""
    pdf = Path(pdf)
    if Path(text_pdf) != pdf or find_tesseract() is None:
        return False
    with pymupdf.open(pdf) as doc:
        return bool(unread_pages(doc))


def readable(pdf, source: str | None = None, on_progress=None, should_stop=None) -> Path:
    """The PDF to translate: the copy of ``pdf`` whose scanned pages Tesseract read (made now, or kept from
    before), or ``pdf`` itself when it has no such pages or Tesseract is not installed. A ``source`` language
    other than the one the copy was read in reads the pages again, unless Tesseract has no data for it: it would
    read them in English again."""
    pdf = Path(pdf)
    cached = cache_path(pdf)
    if cached.exists():
        want = TESSERACT_LANGS.get(source) if source and source != "auto" else None
        if want is None or _cached_language(cached) in (want, None):
            return cached
        exe = find_tesseract()
        if exe is None or want not in installed_languages(exe):
            return cached
    return searchable(pdf, source, on_progress, should_stop) or pdf
