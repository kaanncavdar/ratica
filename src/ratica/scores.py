"""Games printed in columns: each row a move's number, White's move and Black's, often in two blocks side by side.

Old books set a game so ("23. Kg2—h1   f7—f6" beside "29. Lb2×f6   Te8—e7"). In a scan's text layer each move is then a
line of its own, and the two blocks are mixed. A score is known by its numbers, one more in each row down the same margin,
and by the space that parts White's moves from Black's all the way down. Its rows are put together again, number, White and Black, each block
of moves whole, the left one first. Nothing is read here: a number that was misread stays as it is.
"""
import re
from itertools import pairwise
from typing import NamedTuple

ENOUGH = 3  # rows whose numbers follow each other, at least
MOST_MISREAD = 3  # rows in a run whose number may be misread
EDGE = 0.9  # font sizes: "9." starts this much to the right of "10." at most
WHITE_WIDTH = 2  # font sizes: Black's move starts at least this far from the number
LEADING = (0.6, 2.2)  # font sizes from a row to the next
SHARE = 0.6  # of the rows, at least, have a square and a move of Black where the others have it
CELL = 0.4  # font sizes: the space between White's moves and Black's, at least
BLACK_WIDTH = 5  # font sizes: set flush right, a short move of Black starts this much after a long one at most
GUTTER = 1.5  # font sizes: the space between a column and the text beside it
NO_BLACK = 5  # font sizes from the margin to where such a space is looked for when Black's moves were not read
OTHER = 0.3  # of the rows, at most, hold a word or another number: those of prose and of variations do
ENDING, ENDING_WORDS = 2, 6  # rows that tell how the game ended, and words in each, at most: no prose
DIGITS = str.maketrans("ıIlOo", "11100")
NUMBER = re.compile(r"[(\[]?([1-9ıIl][\dıIlOo]{0,2})(?=[.,:;\-\s]|$)")
SQUARE = re.compile(r"[a-h]\s?[1-8ıIlszS]|[0Oo]\s?[-–—]\s?[0Oo]")
WORD = re.compile(r"[^\W\d_]{4,}")
WHITE = re.compile(SQUARE.pattern + r"|\.\s?\.")  # White's move, or the dots in its place
ANOTHER = re.compile(r"(?<![\w.])\d{1,3}\s?\.")
NO_WHITE_MOVE = re.compile(r"^(\d{1,3})\s?\.[\s.…]*(?:\.\s?\.|…)[\s.…]*(?=\S)")  # "34. ......  Kg8—h8"


class _Number(NamedTuple):
    value: int
    x: float
    y: float
    size: float


class _Column(NamedTuple):
    """A run of numbered rows: the margin they start at, where the first and the last stand, and from one to the next."""
    x: float
    top: float
    bottom: float
    pitch: float
    first: int
    size: float


def _middle(box) -> float:
    return (box[1] + box[3]) / 2


def _numbers(spans: list[dict]) -> list[_Number]:
    found = []
    for s in spans:
        m = NUMBER.match(s["text"])
        if m:
            size = s["bbox"][3] - s["bbox"][1]
            found.append(_Number(int(m[1].translate(DIGITS)), s["bbox"][0], _middle(s["bbox"]), size))
    return sorted(found, key=lambda n: n.y)


def _follows(a: _Number, b: _Number) -> bool:
    """``b`` numbers a row under ``a``, as far down as the numbers between them take."""
    rows = b.value - a.value
    return (1 <= rows <= MOST_MISREAD + 1 and abs(b.x - a.x) <= EDGE * a.size
            and LEADING[0] * a.size <= (b.y - a.y) / rows <= LEADING[1] * a.size)


def _columns(numbers: list[_Number]) -> list[_Column]:
    """The longest runs of numbers that follow each other, none in two of them."""
    out, left = [], list(numbers)
    while True:
        best: list[list[_Number]] = []
        for i, n in enumerate(left):
            before = [best[j] for j in range(i) if _follows(left[j], n)]
            best.append([*max(before, key=len, default=[]), n])
        run = max(best, key=len, default=[])
        if len(run) < ENOUGH:
            return sorted(out, key=lambda c: c.x)
        pitch = (run[-1].y - run[0].y) / (run[-1].value - run[0].value)
        out.append(_Column(min(n.x for n in run), run[0].y, run[-1].y, pitch, run[0].value, run[0].size))
        left = [n for n in left if n not in run]


def _groups(columns: list[_Column]) -> list[list[_Column]]:
    """The columns that stand side by side, left to right."""
    groups: list[list[_Column]] = []
    for c in columns:
        beside = next((g for g in groups if c.x > g[-1].x + 2 * WHITE_WIDTH * c.size
                       and min(c.bottom, max(o.bottom for o in g)) >= max(c.top, min(o.top for o in g))), None)
        if beside is None:
            groups.append([c])
        else:
            beside.append(c)
    return groups


def _rows(spans: list[dict], pitch: float) -> list[list[dict]]:
    """``spans`` in rows, top to bottom, each from left to right."""
    rows: list[list[dict]] = []
    for s in sorted(spans, key=lambda s: _middle(s["bbox"])):
        if rows and _middle(s["bbox"]) - _middle(rows[-1][0]["bbox"]) <= pitch / 2:
            rows[-1].append(s)
        else:
            rows.append([s])
    return [sorted(row, key=lambda s: s["bbox"][0]) for row in rows]


def _parted(row: list[dict], x: float, size: float) -> bool:
    """White's move ends before ``x``, with a space after it, and Black's starts at ``x`` or a little further on."""
    before = [s for s in row if s["bbox"][0] < x]
    after = next((s["bbox"][0] for s in row if s["bbox"][0] >= x), None)
    return (after is not None and after - x <= BLACK_WIDTH * size
            and bool(before) and max(s["bbox"][2] for s in before) <= x - CELL * size
            and bool(WHITE.search("".join(s["text"] for s in before))))


def _black_edge(rows: list[list[dict]], column: _Column) -> float | None:
    """Where Black's moves start, be they set flush left or right; None when no space parts them from White's."""
    starts = sorted({s["bbox"][0] for row in rows for s in row if s["bbox"][0] >= column.x + WHITE_WIDTH * column.size})
    support = {x: sum(_parted(row, x, column.size) for row in rows) for x in starts}
    if not support or max(support.values()) < max(ENOUGH, SHARE * len(rows)):
        return None
    return max(support, key=support.get)


def _cut(row: list[dict], edge: float, size: float) -> list[dict]:
    """``row`` up to the space between its column and what is printed beside it."""
    for k, (before, s) in enumerate(pairwise(row), start=1):
        x = s["bbox"][0]
        past = before["bbox"][0] >= edge - size or x > edge + BLACK_WIDTH * size
        if past and x > edge and x - before["bbox"][2] >= GUTTER * size:
            return row[:k]
    return row


def _holds_moves(rows: list[list[dict]]) -> bool:
    """The rows are moves, one numbered pair in each: not the lines of a paragraph that opens with a number."""
    texts = ["".join(s["text"] for s in row) for row in rows]
    moves = sum(bool(SQUARE.search(text)) for text in texts)
    other = sum(bool(WORD.search(text) or ANOTHER.search(text, 3)) for text in texts)
    return moves >= max(ENOUGH, SHARE * len(rows)) and other <= OTHER * len(rows)


def _edge_row(spans: list[dict], column: _Column, y: float, black: float) -> bool:
    """A row of the score stands at ``y``, its number misread: it starts at the margin and has a move of Black's."""
    row = sorted((s for s in spans if abs(_middle(s["bbox"]) - y) <= 0.3 * column.pitch), key=lambda s: s["bbox"][0])
    row = _cut(row, black, column.size)
    return (bool(row) and abs(row[0]["bbox"][0] - column.x) <= EDGE * column.size and _parted(row, black, column.size)
            and not any(WORD.search(s["text"]) for s in row if s["bbox"][0] < black))


def _tells_the_end(row: list[dict]) -> bool:
    """"Black resigns.": a few words and no move."""
    text = "".join(s["text"] for s in row)
    return not re.search(r"[a-h][1-8]", text) and len(text.split()) <= ENDING_WORDS


def _within(spans: list[dict], top: float, bottom: float, pitch: float) -> list[dict]:
    return [s for s in spans if top - pitch / 2 < _middle(s["bbox"]) < bottom + pitch / 2]


def _score(spans: list[dict], group: list[_Column]) -> list[list[list[dict]]]:
    """The rows of each column of a group that is a score; none when it is not one. One column with Black's moves is
    enough: beside it, Tesseract may have left out those of the other."""
    lefts = [c.x - c.size / 2 for c in group]
    found, whole = [], False
    for c, left, right in zip(group, lefts, [*lefts[1:], float("inf")]):
        side = [s for s in spans if left <= s["bbox"][0] < right]
        rows = _rows(_within(side, c.top, c.bottom, c.pitch), c.pitch)
        black = _black_edge(rows, c)
        edge = c.x + NO_BLACK * c.size if black is None else black
        if not _holds_moves([_cut(row, edge, c.size) for row in rows]):
            continue
        whole = whole or black is not None
        first, last, number = c.top, c.bottom, c.first
        while black is not None and number > 1 and _edge_row(side, c, first - c.pitch, black):
            first, number = first - c.pitch, number - 1
        while black is not None and _edge_row(side, c, last + c.pitch, black):
            last += c.pitch
        found.append((c, side, edge, first, last))
    if not whole:
        return []
    bottom = max(last for *_, last in found)
    columns = []
    for c, side, edge, first, last in found:
        rows = _rows(_within(side, first, last, c.pitch), c.pitch)
        under = [s for s in side if last + c.pitch / 2 <= _middle(s["bbox"]) < bottom + c.pitch / 2]
        ending = _rows(under, c.pitch)  # printed beside the other column's last rows
        if len(ending) <= ENDING and all(map(_tells_the_end, ending)):
            rows += ending
        columns.append([_cut(row, edge, c.size) for row in rows])
    return columns


def _line(row: list[dict], like: dict) -> dict:
    spans = [{**s, "text": s["text"].replace("ı", "1")} for s in row]  # the 1 of old-style figures, a small "I"
    for s in spans[:-1]:
        s["text"] = s["text"].rstrip() + " "
    text = "".join(s["text"] for s in spans)
    if m := NO_WHITE_MOVE.match(text):  # the dots stand for White's move: the number is Black's
        spans = [{**spans[0], "text": f"{m[1]}...{text[m.end():]}"}]
    return {**like, "bbox": _union(row), "spans": spans}


def _union(items: list[dict]) -> tuple[float, float, float, float]:
    boxes = [i["bbox"] for i in items]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def put_together(content: dict) -> int:
    """The scores of a scanned page (``content``, as ``page.get_text("dict")`` gives it) set in rows again, each column
    a block of its own, marked ``score``. Returns how many columns were found."""
    spans = [s for b in content["blocks"] for l in b.get("lines", ()) for s in l["spans"] if s["text"].strip()]
    found = 0
    for group in _groups(_columns(_numbers(spans))):
        columns = _score(spans, group)
        if columns:
            _set(content, columns)
            found += len(columns)
            taken = {id(s) for rows in columns for row in rows for s in row}
            spans = [s for s in spans if id(s) not in taken]
    return found


def _set(content: dict, columns: list[list[list[dict]]]) -> None:
    """``columns`` taken out of the blocks they were in, which are cut in two there, and put in as blocks."""
    taken = {id(s) for rows in columns for row in rows for s in row}
    top = min(s["bbox"][1] for rows in columns for row in rows for s in row)
    like, out, at = None, [], 0
    for b in content["blocks"]:
        if not any(id(s) in taken for l in b.get("lines", ()) for s in l["spans"]):
            out.append(b)
            if "lines" in b and _middle(b["bbox"]) < top:  # not a picture: the page's own covers it all
                at = len(out)
            continue
        above, below = [], []
        for l in b["lines"]:
            like = like or {k: v for k, v in l.items() if k not in ("spans", "bbox")}
            kept = [s for s in l["spans"] if id(s) not in taken]
            if any(s["text"].strip() for s in kept):
                (above if _middle(l["bbox"]) < top else below).append({**l, "spans": kept, "bbox": _union(kept)})
        if above:
            out.append({**b, "lines": above, "bbox": _union(above)})
            at = len(out)
        if below:
            out.append({**b, "lines": below, "bbox": _union(below)})
    blocks = []
    for rows in columns:
        lines = [_line(row, like) for row in rows]
        blocks.append({"type": 0, "number": 0, "bbox": _union(lines), "lines": lines, "score": True})
    content["blocks"] = [*out[:at], *blocks, *out[at:]]
