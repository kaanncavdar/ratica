"""Pages whose text reads sideways: a wide table set across a tall page, or a page the PDF keeps lying down and
turns when it is shown.

The rest of the program reads and writes text from left to right. Such a page is turned upright in the open document
(``turn``), read and written over like any other, and turned back (``turn_back``) before the document is saved: its
boxes, links and bookmarks are then where they were, and it is shown as the book had it. A page with a label or two
on its side (an axis of a chart, a spine) stays as it is, and so do those labels.
"""
from collections import Counter

ENOUGH = 30  # letters: with fewer, sideways text is a label
# The turn, in degrees clockwise, that makes text of each direction (dx, dy; y grows down the page) read upright.
TURNS = {(0, -1): 90, (0, 1): 270, (-1, 0): 180}
BOXES = ("MediaBox", "CropBox", "Rotate")


def found(page_dicts) -> dict[int, int]:
    """{page number: its turn} of the pages, as ``get_text("dict")`` reads them, with most of their letters on their
    side (or upside down)."""
    return {pno: turn for pno, content in enumerate(page_dicts, start=1) if (turn := _turn_of(content))}


def _turn_of(content) -> int:
    letters = Counter()
    for b in content["blocks"]:
        for line in b.get("lines", ()):
            if not line.get("wmode"):  # Chinese or Japanese written from top to bottom is upright
                way = tuple(round(v) if abs(v - round(v)) < 0.01 else v for v in line["dir"])
                letters[way] += sum(c.isalpha() for s in line["spans"] for c in s["text"])
    way, most = max(letters.items(), key=lambda w: w[1], default=((1, 0), 0))
    return TURNS.get(way, 0) if most >= ENOUGH and most > letters.total() / 2 else 0


def turn(doc, turns: dict[int, int]) -> dict[int, dict[str, str]]:
    """Turn the pages upright in ``doc``; returns what ``turn_back`` needs."""
    before = {}
    for pno, degrees in turns.items():
        page = doc[pno - 1]
        before[pno] = {key: doc.xref_get_key(page.xref, key)[1] for key in BOXES}
        x0, y0, x1, y1 = _shown_box(page)
        across, down = (x1 - x0, y1 - y0) if degrees == 180 else (y1 - y0, x1 - x0)
        _set_matrix(doc, page, _upright(degrees, x0, y0, x1, y1))
        box = f"[0 0 {across:g} {down:g}]"
        _set_boxes(doc, page.xref, {"MediaBox": box, "CropBox": box, "Rotate": "0"})
        before[pno]["matrix"] = _back(degrees, x0, y0, x1, y1)
    return before


def turn_back(doc, before: dict[int, dict[str, str]]) -> None:
    """The pages turned upright as they were, with what was written on them since."""
    for pno, was in before.items():
        page = doc[pno - 1]
        _set_matrix(doc, page, was["matrix"])
        _set_boxes(doc, page.xref, {key: was[key] for key in BOXES})


def _shown_box(page) -> tuple[float, float, float, float]:
    """The part of the page that is shown, in the PDF's own coordinates (y grows up)."""
    crop, height = page.cropbox, page.mediabox.y1
    return crop.x0, height - crop.y1, crop.x1, height - crop.y0


def _upright(degrees: int, x0, y0, x1, y1) -> tuple:
    return {90: (0, -1, 1, 0, -y0, x1), 270: (0, 1, -1, 0, y1, -x0), 180: (-1, 0, 0, -1, x1, y1)}[degrees]


def _back(degrees: int, x0, y0, x1, y1) -> tuple:
    """The inverse of ``_upright``."""
    return {90: (0, 1, -1, 0, x1, y0), 270: (0, -1, 1, 0, x0, y1), 180: (-1, 0, 0, -1, x1, y1)}[degrees]


def _set_matrix(doc, page, matrix: tuple) -> None:
    """Draw all that the page has through ``matrix``. What is added to it later is not."""
    page.wrap_contents()  # contents that leave the drawing state changed would undo it
    content = b"q " + " ".join(f"{v:g}" for v in matrix).encode() + b" cm\n" + page.read_contents() + b"\nQ"
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, content)
    page.set_contents(xref)


def _set_boxes(doc, xref: int, boxes: dict[str, str]) -> None:
    for key, value in boxes.items():
        doc.xref_set_key(xref, key, value)
