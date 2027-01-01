"""The shapes a book sets a text in: a title on a coloured band, a remark in a box, a word in a circle.

A page draws them as vector art. ``frames_on`` tells rectangles (also with rounded corners, or made of four loose
lines), circles and ellipses from everything else drawn there: the squares of a board, the cells of a table, the marks
of a chart. ``place`` gives each text the smallest frame around it, and each block the box it is read with: a remark
beside a column is no part of the column's text. ``centre`` tells which texts stand in their frame's middle, so the
translation is written about the same middle (see ``layout``)."""
from collections import Counter
from dataclasses import dataclass

import numpy as np
import pymupdf

from .docmodel import Block, Box, Part

MIN_SIDE = 10.0  # points: anything lower or narrower holds no line of text
MAX_SHARE = 0.5  # of the page: a larger shape is the page's own background or border
EDGE = 1.5  # points: ends of lines, and sides of cells, this close meet
CELL_SPACING = 4.0  # points between the cells of a table drawn one by one, at most
TABLE = 0.7  # of a box filled by the cells in it: it is the outline of a table, or of a board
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
PAPER = 0.97  # a colour this light in all its parts is the paper's
ONE_BOX = 0.8  # of the smaller of two frames in the other: they are one box (a strip in it, its shadow)
CONTRAST = 0.35  # of black to white: a background closer to its text is a shadow under what is seen, not its colour
MARGIN = 0.5  # font sizes: a centred text leaves at least this much at either side


@dataclass(frozen=True)
class Frame:
    rect: tuple[float, float, float, float]
    round: bool = False  # a circle or an ellipse
    fill: int | None = None  # colours, 0xRRGGBB; None when it has none, or the white of the paper
    stroke: int | None = None


def frames_on(page) -> list[Frame]:
    """The frames drawn on the page that may hold a text."""
    boxes, rounds, across, upright = [], [], [], []
    drawings = page.get_drawings()
    for d in drawings:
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
    return ([Frame(tuple(r), False, *_look(r, drawings)) for r in boxes
             if r.get_area() <= limit and not _ruled(r, across, upright)]
            + [Frame(tuple(r), True, *_look(r, drawings)) for r in _distinct(rounds) if r.get_area() <= limit])


def _look(box: pymupdf.Rect, drawings) -> tuple[int | None, int | None]:
    """The colours of the background and of the outline drawn for ``box``: in one drawing, in two, or line by line."""
    fill = stroke = side = None
    for d in drawings:
        rect = pymupdf.Rect(d["rect"])
        if not all(box[k] - EDGE <= rect[k] for k in (0, 1)) or not all(rect[k] <= box[k] + EDGE for k in (2, 3)):
            continue
        painted, drawn = _colour(d.get("fill")), _colour(d.get("color"))
        if all(abs(rect[k] - box[k]) <= EDGE for k in range(4)):
            fill = painted if d.get("fill") is not None else fill
            stroke = drawn if drawn is not None else stroke
        elif rect.height <= RULE and rect.width >= ACROSS * box.width and min(
                abs(rect.y0 - box.y0), abs(rect.y1 - box.y1)) <= EDGE:
            side = drawn if drawn is not None else painted
    return fill, stroke if stroke is not None else side


def _colour(rgb) -> int | None:
    if rgb is None or min(rgb) >= PAPER:
        return None
    r, g, b = (round(255 * min(max(c, 0), 1)) for c in rgb)
    return r << 16 | g << 8 | b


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
    """``boxes`` but for the cells of a table, the squares of a board and the outline around them. Cells have another
    as tall right beside them, or in a stack of three (the rows of a table). A title's band right over its box is a
    stack of two."""
    if not boxes:
        return []
    x0, y0, x1, y1 = np.array([tuple(r) for r in boxes]).T

    def meet(a, b):
        return np.abs(a[:, None] - b[None]) <= EDGE

    gap = x0[None] - x1[:, None]
    beside = (gap >= -EDGE) & (gap <= CELL_SPACING) & meet(y0, y0) & meet(y1, y1)
    under = meet(y1, y0) & meet(x0, x0) & meet(x1, x1)
    cells = beside.any(axis=0) | beside.any(axis=1)
    middle = under.any(axis=0) & under.any(axis=1)  # one over it and one under it: a stack of three
    cells |= middle | under[middle].any(axis=0) | under[:, middle].any(axis=1)
    inside = (cells[:, None] & (x0[:, None] >= x0[None] - EDGE) & (y0[:, None] >= y0[None] - EDGE)
              & (x1[:, None] <= x1[None] + EDGE) & (y1[:, None] <= y1[None] + EDGE))
    area = (x1 - x0) * (y1 - y0)
    tables = (inside * area[:, None]).sum(axis=0) >= TABLE * area
    return [r for r, no in zip(boxes, cells | tables, strict=True) if not no]


def _ruled(box: pymupdf.Rect, across, upright) -> bool:
    """Lines inside the box divide it from side to side: it is a table. One line across may part a box's title from
    its text; one upright parts two cells."""
    def dividing(rules, way):
        lo, hi, start, end = box[1 - way], box[3 - way], box[way], box[way + 2]
        return {round(at) for at, a, b in rules
                if lo + EDGE < at < hi - EDGE and min(b, end) - max(a, start) >= ACROSS * (end - start)}

    return len(dividing(across, 0)) >= 2 or bool(dividing(upright, 1))


# --- the texts in them --------------------------------------------------------------------------------------------

def place(doc, blocks: list[Block], skip=frozenset()) -> None:
    """Give each translatable text its frame (``Part.frame``), and each block its box (``Block.box``); pages in
    ``skip`` aside. Before the blocks are put in order and joined: each has one part."""
    pages: dict[int, list[Block]] = {}
    for b in blocks:
        if b.page not in skip and (b.parts or b.place):
            pages.setdefault(b.page, []).append(b)
    for pno, found in pages.items():
        texts = [b for b in found if b.translatable and b.kind != "picture" and b.parts[0].leader is None]
        frames = frames_on(doc[pno - 1]) if texts else []
        if not frames:
            continue
        own = {}
        for b in texts:
            frame = _around(b.parts[0], frames)
            if frame:
                own[id(b)] = frame
                b.parts[0].frame, b.parts[0].frame_round = frame.rect, frame.round
        for group in _groups([f for f in frames if f.fill is not None or f.stroke is not None]):
            _box(pno, group, found, own)


def _groups(frames: list[Frame]) -> list[list[Frame]]:
    """The frames that make up one box: a title's strip in it or right over it, its shadow."""
    groups: list[list[Frame]] = []
    for f in frames:
        joined = [g for g in groups if any(_one_box(f, o) for o in g)]
        groups = [g for g in groups if not any(g is j for j in joined)] + [[f, *(o for g in joined for o in g)]]
    return groups


def _one_box(a: Frame, b: Frame) -> bool:
    r, o = pymupdf.Rect(a.rect), pymupdf.Rect(b.rect)
    if (r & o).get_area() >= ONE_BOX * min(r.get_area(), o.get_area()):
        return True
    return (abs(r.x0 - o.x0) <= EDGE and abs(r.x1 - o.x1) <= EDGE
            and min(abs(r.y1 - o.y0), abs(o.y1 - r.y0)) <= EDGE)


def _box(pno: int, group: list[Frame], blocks: list[Block], own: dict[int, Frame]) -> None:
    """Give the blocks inside ``group``, the frames of one box, that box; it looks as the frame most of its texts are
    in, and a text in another has a band of its own."""
    held = Counter(own[id(b)] for b in blocks if own.get(id(b)) in group)
    if not held:
        return
    area = pymupdf.Rect(group[0].rect)
    for f in group[1:]:
        area |= pymupdf.Rect(f.rect)
    # Of two frames with as many texts, a title's strip and its box, the box is the larger.
    main = max(held, key=lambda f: (held[f], pymupdf.Rect(f.rect).get_area()))
    first = next(b for b in blocks if own.get(id(b)) == main)
    colour = first.parts[0].color
    fill = main.fill if _readable(colour, main.fill) else None
    stroke = main.stroke if main.stroke is not None or fill is not None else main.fill
    box = Box(pno, tuple(round(v, 2) for v in area), fill, stroke, colour)
    for b in blocks:
        frame = own.get(id(b))
        if frame in group or _lies_in(b, area):
            b.box = box
            if frame in group and frame.fill != main.fill and _readable(b.parts[0].color, frame.fill):
                b.band = frame.fill, b.parts[0].color


def _readable(colour: int, fill: int | None) -> bool:
    """Whether a text in ``colour`` is seen on ``fill``; False for no background."""
    def light(c):
        return (0.299 * (c >> 16) + 0.587 * (c >> 8 & 255) + 0.114 * (c & 255)) / 255

    return fill is not None and abs(light(colour) - light(fill)) >= CONTRAST


def _lies_in(b: Block, area: pymupdf.Rect) -> bool:
    r = pymupdf.Rect(b.parts[0].rect if b.parts else b.place)
    return not r.is_empty and (r & area).get_area() >= 0.9 * r.get_area()


def centre(blocks: list[Block]) -> None:
    """Mark the texts the book centres in their frame."""
    texts = [(b, p) for b in blocks for p in b.parts if p.frame]
    starts = Counter((p.page, p.frame, round(p.rect[0])) for _, p in texts)
    for b, p in texts:
        if b.kind != "item" and _in_middle(p, starts):
            p.centred, p.indent = True, 0.0


def _around(part: Part, frames: list[Frame]) -> Frame | None:
    """The smallest frame that holds ``part``."""
    air = STICKS_OUT * part.size
    text = pymupdf.Rect(part.rect)
    inside = [f for f in frames if (pymupdf.Rect(f.rect) + (-1, -air, 1, air)).contains(text)]
    return min(inside, key=lambda f: pymupdf.Rect(f.rect).get_area()) if inside else None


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
    return starts[(part.page, part.frame, round(part.rect[0]))] < 2
