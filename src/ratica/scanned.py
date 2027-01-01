"""Scanned books: pages that are a picture, with the text an OCR program read laid over it, invisible,
or under it, in plain ink.

Ratica does not read scans itself. A scanned chess book is first given a text layer by an OCR program —
ChessVisionOFF (``cvoff-texto-pesquisavel livro.pdf --piso 0``), ocrmypdf, Acrobat… — and that PDF is
translated. Such a book cannot be rewritten in its own layout: the words are pixels of the picture, and
erasing the invisible text leaves them where they are, under the translation. So it is always typeset anew
(the EPUB and the reflowed PDF), and its diagrams, which are pixels too, are cut out of the page picture.

Where the diagrams are: ChessVisionOFF's detector already found them when it read the pages, and writes their
boxes into the PDF it makes (``annotated_diagrams``). Ratica uses those, and looks for diagrams itself
(``diagram_regions``, a simpler detector) only on the pages that have none.
"""
import json
from collections import deque
from itertools import product
from typing import NamedTuple

import pymupdf

from . import pictures

SCAN_COVER = 0.6  # pictures over this share of the page make it a scanned page …
COVER_GRID = 20  # points looked at across and down the page, to tell how much of it is covered
INVISIBLE_SHARE = 0.9  # … when nearly all its text is invisible (or it has none)
SLACK = (-2, -2, 2, 2)  # points: a line's box may stick out of the picture that covers it
CHESSVISIONOFF = "ChessVisionOFF"  # the start of the producer of every PDF ChessVisionOFF writes
CHESSVISIONOFF_DIAGRAMS = "chessvisionoff-diagramas.json"  # the file in the PDF with its diagram boxes
RATICA_DIAGRAMS = "ratica-diagrams.json"  # the same, in the copy Ratica gives a text layer (see ``textocr``)

# Diagrams on a scanned page: a dense, nearly square patch of ink that is not text.
FIND_DPI = 30
INK = 200  # grey level under which a pixel is ink (a hatched square, at this size, is a light grey)
GAP = 3  # pixels: patches this close are one (a board drawn as squares and pieces)
REACH = 2  # pixels (at FIND_DPI): ink this close is one patch (a board's hatching, its frame, the pieces)
BOARD_MIN_WIDTH = 0.18  # of the page width
BOARD_ASPECT = (0.75, 1.33)
BOARD_FILL = 0.45  # share of ink in the patch's box
BLANK_ROWS = 0.1  # text has blank rows between its lines, a board hardly any
CROP_DPI = 200


def picture_cover(page) -> float:
    """The share of the page under pictures, together: some scanners store a page in strips."""
    if page.rect.is_empty:
        return 0.0
    covered = set()
    for img in page.get_images(full=True):
        for r in page.get_image_rects(img[0]):
            covered.update(grid_cells(page, r))
    return len(covered) / COVER_GRID ** 2


def grid_cells(page, r: pymupdf.Rect) -> product:
    """The points of the page's grid (``COVER_GRID`` across and down) that the box covers."""
    return product(_grid_points(r.x0, r.x1, page.rect.width), _grid_points(r.y0, r.y1, page.rect.height))


def _grid_points(start: float, end: float, length: float) -> range:
    """Which of the ``COVER_GRID`` points along ``length`` are between ``start`` and ``end``."""
    first, last = (round(v / length * COVER_GRID) for v in (start, end))
    return range(max(first, 0), min(last, COVER_GRID))


def _cover(page) -> tuple[int, pymupdf.Rect]:
    """The last opaque picture drawn over ``SCAN_COVER`` of the page: its place in the drawing order and its box;
    (-1, an empty box) when there is none. What was drawn before it, inside the box, is not seen."""
    drawn = [(n, r) for n, (kind, r) in enumerate(page.get_bboxlog()) if kind in ("fill-image", "fill-imgmask")]
    pictures_drawn = page.get_image_info()
    cover = (-1, pymupdf.Rect())
    if len(drawn) != len(pictures_drawn):  # not told apart: none is known to be opaque
        return cover
    for (n, r), info in zip(drawn, pictures_drawn, strict=True):
        if not info["has-mask"] and abs(pymupdf.Rect(r) & page.rect) >= SCAN_COVER * abs(page.rect):
            cover = (n, pymupdf.Rect(r))
    return cover


def _unseen(span: dict, cover: tuple[int, pymupdf.Rect]) -> bool:
    """The span is drawn invisible (text render mode 3), or in plain ink under the page's picture."""
    return span.get("type") == 3 or (span["seqno"] < cover[0] and pymupdf.Rect(span["bbox"]) in cover[1] + SLACK)


def invisible_share(page) -> float:
    """The share of the page's characters that are not seen, 1.0 when it has none."""
    total = invisible = 0
    cover = _cover(page)
    for span in page.get_texttrace():
        n = len(span.get("chars", ()))
        total += n
        invisible += n * _unseen(span, cover)
    return invisible / total if total else 1.0


def is_scanned(page) -> bool:
    return picture_cover(page) >= SCAN_COVER and invisible_share(page) >= INVISIBLE_SHARE


def has_text(page) -> bool:
    return bool(page.get_text("text").strip())


def annotated_diagrams(doc) -> dict[int, list[pymupdf.Rect]]:
    """The diagrams ChessVisionOFF found, by page (1-based): the boxes it embeds in the searchable PDF, as
    ``{"unidade": "pt", "paginas": {"<0-based page>": [{"bbox": [x0, y0, x1, y1], ...}]}}``. A page it read
    and found no diagram on is there with no box; a page it did not read is not there."""
    try:
        data = _embedded_diagrams(doc)
        if data is None or data.get("unidade", "pt") != "pt":
            return {}
        return _boxes_by_page(doc, data)
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return {}  # a damaged or foreign file: look for the diagrams as without it


def _embedded_diagrams(doc):
    """What the PDF's file of diagram boxes holds (ChessVisionOFF's, or Ratica's), or None when it has none."""
    name = next((n for n in (CHESSVISIONOFF_DIAGRAMS, RATICA_DIAGRAMS) if n in doc.embfile_names()), None)
    return None if name is None else json.loads(doc.embfile_get(name))


def _boxes_by_page(doc, data: dict) -> dict[int, list[pymupdf.Rect]]:
    out = {}
    for key, boxes in data.get("paginas", {}).items():
        pno = int(key) + 1
        if 1 <= pno <= doc.page_count:
            page = doc[pno - 1].rect
            out[pno] = [r for r in (pymupdf.Rect(b["bbox"]) & page for b in boxes) if not r.is_empty]
    return out


class _Ink(NamedTuple):
    ink: bytearray  # 1 for each pixel of ink, row by row
    w: int
    h: int
    sx: float  # pixels a point, across and down
    sy: float


def diagram_regions(page, text_rects=(), ink_level: int = INK, dpi: int = FIND_DPI) -> list[pymupdf.Rect]:
    """Boxes of the diagrams printed on a scanned page: patches of ink that are dense, nearly square and
    large, once the lines of the text layer (``text_rects``) are wiped out. Pixels darker than ``ink_level``
    are ink; the page is looked at drawn at ``dpi``."""
    ink = _page_ink(page, text_rects, ink_level, dpi)
    found = _patches(ink)
    # A board whose frame is too thin to show at this resolution falls apart in patches: join the close ones.
    while _merge_two(found):
        pass
    return _boards(ink, found)


def _page_ink(page, text_rects, ink_level: int, dpi: int) -> _Ink:
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    w, h = pix.width, pix.height
    sx, sy = w / page.rect.width, h / page.rect.height
    data = pix.samples
    ink = bytearray(1 if v < ink_level else 0 for v in data[: w * h]) if pix.n == 1 else bytearray(w * h)
    for r in text_rects:
        x0, y0 = max(0, int(r.x0 * sx) - 1), max(0, int(r.y0 * sy) - 1)
        x1, y1 = min(w, int(r.x1 * sx) + 2), min(h, int(r.y1 * sy) + 2)
        for y in range(y0, y1):
            ink[y * w + x0:y * w + x1] = bytes(x1 - x0)
    return _Ink(ink, w, h, sx, sy)


def _patches(page_ink: _Ink) -> list[list[int]]:
    """Each patch of ink, pixels ``REACH`` apart at most: [x0, y0, x1, y1, how many pixels]."""
    ink, w, h = page_ink.ink, page_ink.w, page_ink.h
    seen = bytearray(w * h)
    found = []
    for start in range(w * h):
        if not ink[start] or seen[start]:
            continue
        found.append(_patch_at(start, ink, seen, w, h))
    return found


def _patch_at(start: int, ink: bytearray, seen: bytearray, w: int, h: int) -> list[int]:
    """The patch of ink pixel ``start`` is in, its pixels marked in ``seen``."""
    seen[start] = 1
    queue = deque([start])
    x0 = x1 = start % w
    y0 = y1 = start // w
    count = 0
    while queue:
        i = queue.popleft()
        count += 1
        x, y = i % w, i // w
        x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
        for ny in range(max(0, y - REACH), min(h, y + REACH + 1)):
            row = ny * w
            for nx in range(max(0, x - REACH), min(w, x + REACH + 1)):
                j = row + nx
                if ink[j] and not seen[j]:
                    seen[j] = 1
                    queue.append(j)
    return [x0, y0, x1, y1, count]


def _merge_two(found: list[list[int]]) -> bool:
    """Join the first two patches of ``found`` that lie ``GAP`` apart at most; False when no two do."""
    for a in range(len(found)):
        for b in range(a + 1, len(found)):
            p, q = found[a], found[b]
            if (p[0] - GAP <= q[2] and q[0] - GAP <= p[2] and p[1] - GAP <= q[3] and q[1] - GAP <= p[3]):
                found[a] = [min(p[0], q[0]), min(p[1], q[1]), max(p[2], q[2]), max(p[3], q[3]), p[4] + q[4]]
                del found[b]
                return True
    return False


def _boards(page_ink: _Ink, found: list[list[int]]) -> list[pymupdf.Rect]:
    """The patches large, nearly square and dense enough to be boards, in points."""
    ink, w = page_ink.ink, page_ink.w
    boards = []
    for x0, y0, x1, y1, count in found:
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        if not (bw >= BOARD_MIN_WIDTH * w and BOARD_ASPECT[0] <= bw / bh <= BOARD_ASPECT[1]):
            continue
        rows = [sum(ink[y * w + x0:y * w + x1 + 1]) for y in range(y0, y1 + 1)]
        blank = sum(r < 0.05 * bw for r in rows) / bh
        if sum(rows) >= BOARD_FILL * bw * bh and blank <= BLANK_ROWS:
            boards.append(pymupdf.Rect(x0 / page_ink.sx, y0 / page_ink.sy, (x1 + 1) / page_ink.sx,
                                       (y1 + 1) / page_ink.sy))
    return boards


def crop(page, rect) -> bytes:
    """The picture of ``rect`` of the page, as PNG."""
    return pictures.png(page, (rect + (-2, -2, 2, 2)) & page.rect, CROP_DPI)
