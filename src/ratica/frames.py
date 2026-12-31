"""The shapes a book sets a text in: a title on a coloured band, a remark in a box, a word in a circle.

A page draws them as vector art. ``frames_on`` tells rectangles (also with rounded corners, or made of four loose
lines), circles and ellipses from everything else drawn there: the squares of a board, the cells of a table, the marks
of a chart. ``mark`` gives each text the smallest frame around it, and tells whether it stands in the frame's middle,
so its translation is written about the same middle (see ``layout``)."""
from collections import Counter
from dataclasses import dataclass

import numpy as np
import pymupdf

from .docmodel import Block, Part

MIN_SIDE = 10.0  # points: anything lower or narrower holds no line of text
MAX_SHARE = 0.5  # of the page: a larger shape is the page's own background or border
EDGE = 1.5  # points: ends of lines, and sides of cells, this close meet
RULE = 1.5  # points: a filled rectangle this thin is a line
ROUND = 0.06  # how far the points of an ellipse may be off it, as a share of its radius
CORNER = 0.2  # of the shorter side: the corners of a rounded box are cut no deeper than this
MAX_RULES = 200  # a page with more lines than this in one direction is a drawing, not boxes made of lines
MAX_OUTLINE = 40  # lines and curves: an outline of more is a drawing (a chess piece)
MAX_BOXES = 1500  # … and so is one with more rectangles than this
ACROSS = 0.8  # of a box's side: a line inside it this long makes it a table
STICKS_OUT = 0.2  # font sizes: a line's box may be a little taller than the band it is printed on
MIDDLE = 0.5  # font sizes: how far a text's middle may be from its frame's
LINES_MIDDLE = 0.3  # … and the middles of its lines from each other
MARGIN = 0.5  # font sizes: a centred text leaves at least this much at either side


@dataclass(frozen=True)
class Frame:
    rect: tuple[float, float, float, float]
    round: bool = False  # a circle or an ellipse


def frames_on(page) -> list[Frame]:
    """The frames drawn on the page that may hold a text."""
    boxes, rounds, across, upright = [], [], [], []
    for d in page.get_drawings():
        items, rect = d["items"], pymupdf.Rect(d["rect"])
        if max(rect.width, rect.height) < MIN_SIDE:
            continue
        across += _rules(items, 0)
        upright += _rules(items, 1)
        if min(rect.width, rect.height) < MIN_SIDE:
            continue
        rects = [pymupdf.Rect(i[1]) for i in items if i[0] == "re"]
        if rects:  # several in one drawing: each is a box of its own
            boxes += [r for r in rects if min(r.width, r.height) >= MIN_SIDE]
        elif len(items) > MAX_OUTLINE:
            continue
        elif any(i[0] == "c" for i in items):
            points = _points(items)
            if _is_ellipse(points, rect):
                rounds.append(rect)
            elif _hugs(points, rect):
                boxes.append(rect)
        elif _hugs(_points(items), rect):  # an outline of straight lines, or a "quad"
            boxes.append(rect)
    if max(len(across), len(upright)) <= MAX_RULES:
        boxes += _boxes_of_rules(across, upright)
    else:
        across, upright = [], []
    boxes = _without_cells(_distinct(boxes)) if len(boxes) <= MAX_BOXES else []
    limit = MAX_SHARE * page.rect.get_area()
    return ([Frame(tuple(r)) for r in boxes if r.get_area() <= limit and not _ruled(r, across, upright)]
            + [Frame(tuple(r), True) for r in _distinct(rounds) if r.get_area() <= limit])


def _rules(items, way: int) -> list[tuple[float, float, float]]:
    """The straight lines of a drawing that lie across (``way`` 0) or upright (1): (place, start, end)."""
    out = []
    for i in items:
        if i[0] == "l":
            a, b = i[1], i[2]
        elif i[0] == "re" and min(i[1].width, i[1].height) <= RULE:
            r, x, y = i[1], (i[1].x0 + i[1].x1) / 2, (i[1].y0 + i[1].y1) / 2
            a, b = ((r.x0, y), (r.x1, y)) if r.width > r.height else ((x, r.y0), (x, r.y1))
        else:
            continue
        if abs(a[1 - way] - b[1 - way]) <= 0.3 and abs(a[way] - b[way]) >= MIN_SIDE:
            out.append(((a[1 - way] + b[1 - way]) / 2, min(a[way], b[way]), max(a[way], b[way])))
    return out


def _points(items) -> list[tuple[float, float]]:
    """Points along an outline: quarters of each of its lines and curves."""
    out = []
    for i in items:
        if i[0] == "qu":
            corners = [i[1].ul, i[1].ur, i[1].lr, i[1].ll]
            sides = [(a, a, b, b) for a, b in zip(corners, corners[1:] + corners[:1], strict=True)]
        elif i[0] == "l":
            sides = [(i[1], i[1], i[2], i[2])]
        elif i[0] == "c":
            sides = [i[1:5]]
        else:
            continue
        for p, q, r, s in sides:
            for t in (0, 0.25, 0.5, 0.75, 1):
                u = 1 - t
                out.append(tuple(u ** 3 * p[k] + 3 * u * u * t * q[k] + 3 * u * t * t * r[k] + t ** 3 * s[k]
                                 for k in (0, 1)))
    return out


def _is_ellipse(points, rect: pymupdf.Rect) -> bool:
    """Every point on the ellipse that fills ``rect``, all the way around."""
    cx, cy, a, b = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2, rect.width / 2, rect.height / 2
    placed = [((x - cx) / a, (y - cy) / b) for x, y in points]
    return (all(abs((x * x + y * y) ** 0.5 - 1) <= ROUND for x, y in placed)
            and len({(x > 0, y > 0) for x, y in placed if min(abs(x), abs(y)) > 0.1}) == 4)


def _hugs(points, rect: pymupdf.Rect) -> bool:
    """Every point near a side of ``rect``, and points along all four: a box, its corners rounded or not."""
    reach = CORNER * min(rect.width, rect.height)
    sides = set()
    for x, y in points:
        off = (x - rect.x0, y - rect.y0, rect.x1 - x, rect.y1 - y)
        if min(off) > reach:
            return False
        along = ((y - rect.y0) / rect.height, (x - rect.x0) / rect.width)
        sides |= {k for k in range(4) if off[k] <= 0.5 and 0.2 < along[k % 2] < 0.8}
    return len(sides) == 4


def _boxes_of_rules(across, upright) -> list[pymupdf.Rect]:
    """The rectangles four lines make, their ends meeting at the corners."""
    def same(a, b):
        return abs(a[1] - b[1]) <= EDGE and abs(a[2] - b[2]) <= EDGE

    out = []
    across = sorted(across)
    for i, top in enumerate(across):
        for foot in across[i + 1:]:
            if foot[0] - top[0] < MIN_SIDE or not same(top, foot):
                continue
            sides = [u[0] for u in upright if abs(u[1] - top[0]) <= EDGE and abs(u[2] - foot[0]) <= EDGE]
            if all(any(abs(x - end) <= EDGE for x in sides) for end in top[1:]):
                out.append(pymupdf.Rect(top[1], top[0], top[2], foot[0]))
    return out


def _distinct(rects) -> list[pymupdf.Rect]:
    """Each shape once: a box is often drawn twice, its background and its outline."""
    if not rects:
        return []
    sides = np.array([tuple(r) for r in rects])
    same = (np.abs(sides[:, None] - sides[None]) <= EDGE).all(axis=2)
    return [r for i, r in enumerate(rects) if not same[i, :i].any()]


def _without_cells(boxes: list[pymupdf.Rect]) -> list[pymupdf.Rect]:
    """``boxes`` but for the cells of a table and the squares of a board: those with another as tall right beside
    them, or in a stack of three (the rows of a table). A title's band right over its box is a stack of two."""
    if not boxes:
        return []
    x0, y0, x1, y1 = np.array([tuple(r) for r in boxes]).T

    def meet(a, b):
        return np.abs(a[:, None] - b[None]) <= EDGE

    beside = meet(x1, x0) & meet(y0, y0) & meet(y1, y1)
    under = meet(y1, y0) & meet(x0, x0) & meet(x1, x1)
    cells = beside.any(axis=0) | beside.any(axis=1)
    middle = under.any(axis=0) & under.any(axis=1)  # one over it and one under it: a stack of three
    cells |= middle | under[middle].any(axis=0) | under[:, middle].any(axis=1)
    return [r for r, cell in zip(boxes, cells, strict=True) if not cell]


def _ruled(box: pymupdf.Rect, across, upright) -> bool:
    """Lines inside the box divide it from side to side: it is a table. One line across may part a box's title from
    its text; one upright parts two cells."""
    def dividing(rules, way):
        lo, hi, start, end = box[1 - way], box[3 - way], box[way], box[way + 2]
        return {round(at) for at, a, b in rules
                if lo + EDGE < at < hi - EDGE and min(b, end) - max(a, start) >= ACROSS * (end - start)}

    return len(dividing(across, 0)) >= 2 or bool(dividing(upright, 1))


# --- the texts in them --------------------------------------------------------------------------------------------

def mark(doc, blocks: list[Block], skip=frozenset()) -> None:
    """Give each translatable text its frame (``Part.frame``), and mark the ones centred in it; pages in ``skip``
    aside."""
    pages: dict[int, list[tuple[Block, Part]]] = {}
    for b in blocks:
        if b.translatable and b.kind != "picture":
            for p in b.parts:
                if p.page not in skip and p.fill is None and p.leader is None:
                    pages.setdefault(p.page, []).append((b, p))
    for pno, texts in pages.items():
        frames = frames_on(doc[pno - 1])
        if not frames:
            continue
        for _, p in texts:
            p.frame, p.frame_round = _around(p, frames)
        starts = Counter((p.frame, round(p.rect[0])) for _, p in texts if p.frame)
        for b, p in texts:
            if p.frame and b.kind != "item" and _in_middle(p, starts):
                p.centred, p.indent = True, 0.0


def _around(part: Part, frames: list[Frame]) -> tuple[tuple | None, bool]:
    """The smallest frame that holds ``part``, and whether it is round."""
    air = STICKS_OUT * part.size
    text = pymupdf.Rect(part.rect)
    inside = [f for f in frames if (pymupdf.Rect(f.rect) + (-1, -air, 1, air)).contains(text)]
    if not inside:
        return None, False
    best = min(inside, key=lambda f: pymupdf.Rect(f.rect).get_area())
    return best.rect, best.round


def _in_middle(part: Part, starts: Counter) -> bool:
    """Whether the book centres the text in its frame. Lines that all start at one place are set from the left,
    and so is a line that starts where another text of the frame does."""
    boxes = part.boxes or [part.rect]
    x0, x1 = part.frame[0], part.frame[2]
    middles = [(b[0] + b[2]) / 2 for b in boxes]
    if (max(middles) - min(middles) > LINES_MIDDLE * part.size
            or abs(sum(middles) / len(middles) - (x0 + x1) / 2) > MIDDLE * part.size
            or min(min(b[0] for b in boxes) - x0, x1 - max(b[2] for b in boxes)) < MARGIN * part.size):
        return False
    lefts = [b[0] for b in boxes]
    if len(boxes) > 1:
        return max(lefts) - min(lefts) > MIDDLE * part.size
    return starts[(part.frame, round(part.rect[0]))] < 2
