"""The position of a diagram that the book sets in a diagram font, read from the characters on the page.

A board in a diagram font is 64 characters, one per square, and each character says both what stands on the
square and the square's color. Three layouts cover the books measured (17 books, pages 30-60):

* Marroquin's (Chess Merida and the fonts made after it; also books whose font has no telling name):
  white ``pnbrqk`` on a light square and ``PNBRQK`` on a dark one, black ``omvtwl`` / ``OMVTWL``,
  empty ``*`` / ``+``.
* SkakNew's (CT-Art): white ``KQRBNP`` / ``JLSAMO``, black ``kqrbnp`` / ``jlsamo``, empty ``0`` / ``Z``.
* New In Chess's (Sakaev): white ``RNBQKI``, black ``TSLDMJ`` (German letters), capital on a light square,
  small on a dark one; empty ``.`` / ``_``.

The characters of each font in the diagram's box are put on an 8 x 8 grid by where they stand. A reading is
kept only when all 64 squares are there in one layout, every square has the color of its place on the board,
no side has two kings and no pawn stands on the first or last rank (some puzzle books leave a king out). A wrong
reading would show the reader another position, so anything else keeps the diagram's picture.
"""

from typing import NamedTuple

import pymupdf

def _table(white_light: str, white_dark: str, black_light: str, black_dark: str, empty: str) -> dict:
    """char -> (FEN letter, or "" for an empty square; whether the square is dark)."""
    out = {}
    for fen_letters, light, dark in (("PNBRQK", white_light, white_dark), ("pnbrqk", black_light, black_dark)):
        for letter, a, b in zip(fen_letters, light, dark, strict=True):
            out[a], out[b] = (letter, False), (letter, True)
    out[empty[0]], out[empty[1]] = ("", False), ("", True)
    return out


LAYOUTS = {  # the letters in the order P N B R Q K
    "marroquin": _table("pnbrqk", "PNBRQK", "omvtwl", "OMVTWL", "*+"),
    "skak": _table("PNBRQK", "OMASLJ", "pnbrqk", "omaslj", "0Z"),
    "nic": _table("INBRQK", "inbrqk", "JSLTDM", "jsltdm", "._"),
}

ALIGN = 0.3  # a character's centre may be this far (in squares) from its place on the grid
FILES = "abcdefgh"


def _grid(chars, table) -> list[list[str | None]] | None:
    """The 8 x 8 squares (rank 8 first) of ``chars`` [(cx, cy, c)], or None if they are not one whole board."""
    xs, ys = [x for x, _, _ in chars], [y for _, y, _ in chars]
    width, height = max(xs) - min(xs), max(ys) - min(ys)
    if width <= 0 or height <= 0:
        return None
    grid = _placed(chars, min(xs), min(ys), width / 7, height / 7)
    return grid if grid is not None and _true_board(grid, table) else None


def _placed(chars, x0: float, y0: float, pitch_x: float, pitch_y: float) -> list[list[str | None]] | None:
    """``chars`` put on the 8 x 8 grid whose first square's centre is at (``x0``, ``y0``), or None if one stands
    off the grid or on a square another character takes."""
    grid: list[list[str | None]] = [[None] * 8 for _ in range(8)]
    for x, y, c in chars:
        fx, fy = (x - x0) / pitch_x, (y - y0) / pitch_y
        col, row = round(fx), round(fy)
        if abs(fx - col) > ALIGN or abs(fy - row) > ALIGN:
            return None
        if grid[row][col] is not None and grid[row][col] != c:
            return None  # two different characters on one square
        grid[row][col] = c
    return grid


def _true_board(grid, table) -> bool:
    """Whether every square of ``grid`` is there, with the colour of its place on the board."""
    if any(c is None for line in grid for c in line):
        return False
    for row in range(8):
        for col in range(8):
            _, dark = table[grid[row][col]]
            if dark != ((col + 8 - row) % 2 == 1):  # the rank is 8 - row; a1 is dark
                return False
    return True


def _rank(line: list[str]) -> str:
    """One rank of a FEN placement from its letters ("" for an empty square): the empty squares counted."""
    text, run = "", 0
    for letter in line:
        if letter:
            text += (str(run) if run else "") + letter
            run = 0
        else:
            run += 1
    return text + (str(run) if run else "")


def _can_be(placement: str, letters) -> bool:
    """No side has two kings, and no pawn stands on the first or last rank."""
    every = "".join(letters[0] + letters[7])
    return not (placement.count("K") > 1 or placement.count("k") > 1 or "P" in every or "p" in every)


def _placement(grid, table, flipped: bool) -> str | None:
    letters = [[table[c][0] for c in line] for line in grid]
    if flipped:
        letters = [line[::-1] for line in letters[::-1]]
    placement = "/".join(_rank(line) for line in letters)
    return placement if _can_be(placement, letters) else None


def _flipped(spans_chars) -> bool:
    """Whether the file letters along the board run from h to a: the diagram is seen from Black's side."""
    letters = sorted((x, c) for x, _, c in spans_chars if c in FILES)
    seen = [c for _, c in letters]
    return len(seen) >= 4 and seen == sorted(seen, reverse=True) and seen != sorted(seen)


class Reading(NamedTuple):
    placement: str  # the board as the first field of a FEN
    label: str  # text printed above the squares inside the diagram (a puzzle's number), "" if none


def _label(spans, top: float) -> str:
    """The text of ``spans`` [(font, rect, text)] that stands above the squares (their top at ``top``)."""
    lines: dict[float, list] = {}
    for _, box, text in spans:
        if box.y1 <= top + 1 and text.strip():
            lines.setdefault(round(box.y0), []).append((box.x0, text.strip()))
    return " / ".join(" ".join(t for _, t in sorted(parts)) for _, parts in sorted(lines.items()))


def _spans_and_chars(page: pymupdf.Page, rect: pymupdf.Rect) -> tuple[list, dict[str, list]]:
    """The spans in ``rect`` [(font, rect, text)], and the characters of each font [(cx, cy, c)]."""
    by_font: dict[str, list] = {}
    spans = []
    for block in page.get_text("rawdict", clip=rect)["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                spans.append((span["font"], pymupdf.Rect(span["bbox"]), "".join(c["c"] for c in span["chars"])))
                for ch in span["chars"]:
                    box = pymupdf.Rect(ch["bbox"])
                    by_font.setdefault(span["font"], []).append(((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2,
                                                                 ch["c"]))
    return spans, by_font


def _board(squares, table, others) -> str | None:
    """The placement of ``squares`` in the layout ``table``; ``others``, the characters of the other fonts."""
    grid = _grid(squares, table)
    return grid and _placement(grid, table, _flipped(others))


def _labelled(placement: str, squares, spans, font: str) -> Reading:
    ys = [y for _, y, _ in squares]
    top = min(ys) - (max(ys) - min(ys)) / 14  # half a square above the centres of rank 8
    return Reading(placement, _label([sp for sp in spans if sp[0] != font], top))


def _font_reading(font: str, chars, by_font: dict[str, list], spans) -> Reading | None:
    """The board ``font`` sets with ``chars``, in the first layout that reads it."""
    others = [c for f, cs in by_font.items() if f != font for c in cs]
    for table in LAYOUTS.values():
        squares = [c for c in chars if c[2] in table]
        if len(squares) < 64:
            continue
        placement = _board(squares, table, others)
        if placement:
            return _labelled(placement, squares, spans, font)
    return None


def read(page: pymupdf.Page, rect: pymupdf.Rect) -> Reading | None:
    """The diagram in ``rect``: its board and its label, or None when the board cannot be read for sure."""
    spans, by_font = _spans_and_chars(page, rect)
    for font, chars in by_font.items():
        reading = _font_reading(font, chars, by_font, spans)
        if reading is not None:
            return reading
    return None
