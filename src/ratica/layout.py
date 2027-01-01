"""Write the translation into the original PDF, keeping its layout.

Each page is planned before anything changes:

1. For every translated block, find the room it may use: its own box, grown right to its
   column edge and down into free space, never touching other text, images, lines or
   filled shapes, and never leaving a coloured box it sits in. A paragraph with a photo set
   into it flows around the photo (see ``around``).
2. Measure how much the translation must shrink to fit (as little as possible).
3. Give paragraphs of the same style on a page one common size, so the page looks even.
4. A translation that would need to shrink below MIN_SCALE is not written: that block keeps
   its original text instead of overlapping anything, on all of its pages.

Only then is the original text of the planned blocks removed (images and drawings stay) and
the translations are written with a matching font, size, line spacing and colour. Blocks
that are not translated, such as code and formulas, are never touched.
"""
import html
import re
import unicodedata
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

import pymupdf

from . import around, figurines, glyph_images, sideways, styles
from .htmltext import CSS as MOVE_CSS, STYLE_CSS, color_css, text_html
from .docmodel import UNSPACED, Block, Book, Part
from .pdfsave import save_compact

MIN_SCALE = 0.6  # below this the text would be too small to read: keep the original instead
LABEL_MIN_SCALE = 0.5  # a short label (table or chart) may get a little smaller than that
ONE_LINE_SCALE = 0.85  # a one-line text shrinks down to this before it may wrap onto more lines
ENTRY_SCALE_FLOOR = 0.9  # the same for the one-line titles of a column of a table of contents …
ENTRY_SHARE = 0.25  # … when this share of them must shrink: one long title alone does not make the others small
MIN_DOTS = 3  # dots kept between a title and its page number, however long the translated title
EVEN_SCALE_FLOOR = 0.82  # paragraphs on a page are made equally small down to this size, not further
INSET = 0.8  # points; keeps the removal from touching neighbouring text
# A line's box stops at its last letter, but books end lines with a blank and zero-width marks that would stay
# beside the translation: the erasing goes this far past the box (in font sizes), short of text that stays.
TRAIL = 0.35
GAP = 2.0  # points kept free around other content
FRAME_AIR = 0.4  # font sizes kept free between a text and the side of the box or circle it is centred in
FRAME_ONE_LINE = 0.95  # in a box, a one-line text shrinks only down to this before it wraps, if it then fits better
X_HEIGHT = 0.35  # font sizes: the middle of a line's letters above its baseline
# Some fonts claim far taller lines than their letters (a figurine font, 2 sizes; one of a magazine, 6): their
# boxes reach over the lines above and below. A line taller than TALL font sizes counts from ABOVE to BELOW its
# baseline only.
TALL, ABOVE, BELOW = 1.5, 1.0, 0.35
MEASURES, SHORTER = 8, 0.5  # tries, and points taken off the box each time, when MuPDF leaves out lines (_fit)
BODY_KINDS = {"paragraph", "item"}


# Where a line may be broken: after a word, or after any character of a script without spaces, but not before the
# signs that close or after those that open.
_BREAKABLE = re.compile(rf"[「『（《“]*(?:[{UNSPACED}]|[^\s{UNSPACED}、。，．！？：；）」』》”]+)?[、。，．！？：；）」』》”]*\s*")


def split_for_parts(text: str, parts: list[Part]) -> list[str]:
    """Split a translation over the boxes a paragraph originally spanned, in proportion to their length."""
    if len(parts) <= 1:
        return [text]
    words = [w for w in _BREAKABLE.findall(" ".join(text.split())) if w]
    total = sum(max(p.chars, 1) for p in parts)
    pieces, start, seen = [], 0, 0
    for p in parts[:-1]:
        seen += max(p.chars, 1)
        end = max(start + 1, min(len(words) - 1, round(len(words) * seen / total)))
        pieces.append("".join(words[start:end]).strip())
        start = end
    pieces.append("".join(words[start:]).strip())
    return pieces


def _leading(part: Part) -> float:
    """The original line spacing: from the first line to the last, or else from the box height and line count
    (which comes out tighter: the last line's box ends at the foot of its letters, short of a line's spacing)."""
    if part.lines > 1 and len(part.boxes) == part.lines:
        leading = (part.boxes[-1][1] - part.boxes[0][1]) / (part.lines - 1)
    elif part.lines > 1:
        leading = (part.rect[3] - part.rect[1]) / part.lines
    else:
        leading = part.size * 1.2
    return min(max(leading, part.size * 1.05), part.size * 1.6)


def _css(part: Part, block: Block, scale: float = 1.0, align: str = "") -> str:
    rgb = f"#{part.color:06x}"
    family = "Times" if part.serif else "sans-serif"  # Times sets ~9% narrower than the default serif
    if not align:
        justify = block.kind == "paragraph" and part.lines >= 3 and part.justified
        align = "center" if part.centred else "justify" if justify else "left"
    return (f"{figurines.CSS} {MOVE_CSS} {STYLE_CSS} * {{ font-family: {family}; font-size: {part.size * scale:.2f}px; "
            f"line-height: {_leading(part) * scale:.2f}px; color: {rgb}; "
            f"font-weight: {'bold' if part.bold else 'normal'}; font-style: {'italic' if part.italic else 'normal'}; "
            f"text-indent: {part.indent:.2f}px; text-align: {align}; margin: 0; padding: 0; }} {color_css(part.runs)}")


_scratch = pymupdf.open()
SCRATCH_OBJECTS = 3000  # each text measured there embeds its fonts again: past this many objects it starts afresh


@contextmanager
def _scratch_page(width: float, height: float):
    """A throwaway page to measure a text on. The throwaway document only grows (a page deleted leaves its fonts
    behind), and MuPDF gets slower with it: a 2170-page book wrote each page slower than the one before."""
    global _scratch
    if _scratch.xref_length() > SCRATCH_OBJECTS:
        _scratch.close()
        _scratch = pymupdf.open()
    page = _scratch.new_page(width=width, height=height)
    try:
        yield page
    finally:
        _scratch.delete_page(-1)
_fonts = pymupdf.Archive()
_fonts.add(figurines.font_bytes(), figurines.FONT_FILE)


def _chars(text: str) -> int:
    """Letters and signs, not spaces; the PDF's text has its ligatures ("ﬁ") taken apart again."""
    return len("".join(unicodedata.normalize("NFKC", text).split()))


def _read_back(body: str, css: str) -> int:
    """The letters of the text that are read back when it has all the room it needs: fewer than were written for a
    shaped script (Hindi) or characters that draw nothing (a soft hyphen, a zero-width space)."""
    with _scratch_page(2010, 2010) as page:
        page.insert_htmlbox(pymupdf.Rect(0, 0, 2000, 2000), body, css=css, archive=_fonts)
        return _chars(page.get_text())


def _fit(body: str, css: str, rect: pymupdf.Rect) -> tuple[float, pymupdf.Rect]:
    """How much the text must shrink to fit ``rect`` (1.0 = not at all, 0.0 = it does not fit), and the box to
    write it in.

    Measured by writing on a throwaway page with the very call used for the real page; Story.fit_scale
    over-estimates the height of short texts. Now and then MuPDF reports a fit and leaves out the last lines (a
    box about one line and 1 pt tall): every letter is checked, and the box is made a little shorter until all
    of them are written.
    """
    want = _chars(html.unescape(re.sub(r"<[^>]+>", "", body)))
    readable = None  # measured only for a text that seems cut off
    rect = pymupdf.Rect(rect)
    for _ in range(MEASURES):
        if rect.is_empty or rect.height < 1:
            break
        with _scratch_page(rect.x1 + 10, rect.y1 + 10) as page:
            spare, scale = page.insert_htmlbox(rect, body, css=css, scale_low=0, archive=_fonts)
            written = _chars(page.get_text())
        if spare < 0:
            break
        if written < want and readable is None:
            readable = _read_back(body, css)
            want = min(want, readable)
        if written >= want:
            return scale, rect
        rect.y1 -= SHORTER
    return 0.0, rect


def _needed_scale(body: str, css: str, rect: pymupdf.Rect) -> float:
    """How much the text must shrink to fit ``rect`` (1.0 = not at all)."""
    return _fit(body, css, rect)[0]


_baselines: dict[str, float] = {}


def _baseline_offset(css: str) -> float:
    """How far below the top of its box ``insert_htmlbox`` puts the first baseline with this style."""
    if css not in _baselines:
        with _scratch_page(400, 200) as page:
            page.insert_htmlbox(pymupdf.Rect(0, 0, 400, 200), "Hg", css=css, archive=_fonts)
            spans = [s for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]]
            _baselines[css] = spans[0]["origin"][1] if spans else 0.0
    return _baselines[css]


# --- where text may go ------------------------------------------------------------------------------------------

@dataclass
class Ink:
    """A run of letters on the page: the box the PDF gives it, and the one its letters need (see ``TALL``)."""
    claimed: pymupdf.Rect
    box: pymupdf.Rect
    baseline: float


def _ink(span) -> Ink:
    claimed, base, size = pymupdf.Rect(span["bbox"]), span["origin"][1], span["size"]
    box = pymupdf.Rect(claimed)
    if claimed.height > TALL * size and claimed.y0 < base <= claimed.y1:
        box.y0, box.y1 = max(claimed.y0, base - ABOVE * size), min(claimed.y1, base + BELOW * size)
    return Ink(claimed, box, base)


def _page_ink(page) -> list[Ink]:
    """The runs of letters of the page's horizontal lines."""
    return [_ink(s) for b in page.get_text("dict")["blocks"] for line in b.get("lines", [])
            if abs(line["dir"][1]) < 0.01 for s in line["spans"] if s["text"].strip()]


def _true_lines(part: Part, inks: list[Ink], others: list[pymupdf.Rect] = ()) -> Part:
    """``part`` with the boxes its letters need, when its font claims taller ones. Lines that were taken for one
    because their boxes cover one another are told apart again by their baselines. ``others``: the line boxes of
    the page's other texts; a tall box may hold a whole line of those (the title above it)."""
    if part.fill is not None or not part.boxes:
        return part
    rows: list[list] = []  # [baseline, box]
    tall = False
    for b in part.boxes:
        own = _inks_in(pymupdf.Rect(b) + (-0.5, -0.5, 0.5, 0.5), inks, others)
        if not own:
            return part
        tall = tall or any(i.box != i.claimed for i in own)
        for i in own:
            _add_to_row(rows, pymupdf.Rect(max(i.box.x0, b[0]), i.box.y0, min(i.box.x1, b[2]), i.box.y1), i.baseline,
                        part.size)
    if not tall:
        return part
    return _with_rows(part, rows)


def _inks_in(box: pymupdf.Rect, inks: list[Ink], others) -> list[Ink]:
    """The runs of ``inks`` inside the line box ``box``, but for those inside a whole line of ``others``."""
    return [i for i in inks if i.claimed.y0 >= box.y0 and i.claimed.y1 <= box.y1
            and i.claimed.x0 < box.x1 and i.claimed.x1 > box.x0 and not _in_line_of(i, box, others)]


def _in_line_of(i: Ink, box: pymupdf.Rect, others) -> bool:
    """Whether ``i`` lies inside one of the line boxes ``others`` that are shorter than ``box``."""
    return any(o.height < box.height - 2 and o.y0 - 0.5 <= i.claimed.y0 and i.claimed.y1 <= o.y1 + 0.5
               and o.x0 - 0.5 <= i.claimed.x0 < o.x1 for o in others)


def _add_to_row(rows: list[list], piece: pymupdf.Rect, baseline: float, size: float) -> None:
    """Put ``piece`` in the row [baseline, box] of ``rows`` its ``baseline`` belongs to, or in a new one."""
    row = next((r for r in rows if abs(r[0] - baseline) < 0.5 * size), None)
    if row is None:
        rows.append([baseline, piece])
    else:
        row[1] |= piece


def _with_rows(part: Part, rows: list[list]) -> Part:
    """``part`` with a line for each row [baseline, box] of ``rows``."""
    rows.sort(key=lambda r: r[0])
    y0, y1 = min(r[1].y0 for r in rows), max(r[1].y1 for r in rows)
    return replace(part, rect=(part.rect[0], round(y0, 2), part.rect[2], round(y1, 2)), lines=len(rows),
                   boxes=[tuple(round(v, 2) for v in r[1]) for r in rows], ascent=round(rows[0][0] - y0, 2))


@dataclass
class Obstacles:
    lines: list[pymupdf.Rect]  # text lines and images
    shapes: list[pymupdf.Rect]  # vector drawings: rules, table borders, chart marks, filled boxes


def obstacles_on(page) -> Obstacles:
    """Everything on the page, read before anything is removed."""
    lines = []
    for b in page.get_text("dict")["blocks"]:
        if b["type"] == 1:
            lines.append(pymupdf.Rect(b["bbox"]))
        else:
            lines += [box for box in map(_text_line_box, b["lines"]) if box is not None]
    shapes = [pymupdf.Rect(d["rect"]) for d in page.get_drawings()]
    return Obstacles(lines, shapes)


def _text_line_box(line) -> pymupdf.Rect | None:
    """The box of a line of text, as tall as its letters need when it is horizontal; None for a line of blanks."""
    written = [s for s in line["spans"] if s["text"].strip()]
    if not written:
        return None
    box = pymupdf.Rect(line["bbox"])
    if abs(line["dir"][1]) < 0.01:
        inks = [_ink(s).box for s in written]
        box.y0, box.y1 = min(i.y0 for i in inks), max(i.y1 for i in inks)
    return box


def room_to_the_left(rect: pymupdf.Rect, obs: Obstacles, page_rect: pymupdf.Rect) -> pymupdf.Rect | None:
    """For a one-line label set tight against something on its right ("Contents ■ xv"): the box it may
    take by growing to the left, up to the nearest content on its row. None when it is not such a label."""
    row = _on_row(rect, obs)
    size = rect.height
    if rect.x0 < page_rect.x0 + page_rect.width / 2 or not any(0 <= o.x0 - rect.x1 < 1.5 * size for o in row):
        return None
    left = max([page_rect.x0 + 36, *(o.x1 + GAP for o in row if o.x1 <= rect.x0 + 1)])
    return pymupdf.Rect(min(left, rect.x0), rect.y0, rect.x1, rect.y1) if left < rect.x0 - 1 else None


def _on_row(rect: pymupdf.Rect, obs: Obstacles) -> list[pymupdf.Rect]:
    """What stands on the row of ``rect``, but for what lies mostly inside it."""
    return [o for o in obs.lines + obs.shapes if o.y1 > rect.y0 + 1 and o.y0 < rect.y1 - 1
            and (o & rect).get_area() < 0.5 * max(o.get_area(), 1)]


def room_for(rect: pymupdf.Rect, obs: Obstacles, page_rect: pymupdf.Rect, lines: int = 2,
             grow_down: bool = True, centred: bool = False) -> pymupdf.Rect:
    """The largest box that starts at ``rect`` and grows right to its column edge, then down into empty
    space, without touching any other content or leaving a box it sits in. A single line may grow right
    into any free space, so it stays one line. A centred text grows as far to the left as to the right, so
    it keeps its middle."""
    limit = _room_limit(rect, obs, page_rect)
    others = _in_the_way(rect, obs)
    line_h = rect.height / max(lines, 1)
    right = _right_end(rect, obs, others, limit, lines, line_h)
    left = rect.x0
    if centred:
        left, right = _about_middle(rect, others, limit, right)
    # Down: until the next thing that shares any horizontal space, or the bottom margin.
    bottom = limit.y1
    for o in others:  # in tightly set text the box of the next line starts well above the foot of this one's
        if o.y0 >= rect.y1 - 0.5 * line_h and o.x1 > left and o.x0 < right:
            bottom = min(bottom, o.y0 - GAP)
    bottom = max(bottom, rect.y1) if grow_down else rect.y1
    return pymupdf.Rect(left, rect.y0, right, bottom)


def _room_limit(rect: pymupdf.Rect, obs: Obstacles, page_rect: pymupdf.Rect) -> pymupdf.Rect:
    """The page within its margins, or the box ``rect`` sits in."""
    page_area = page_rect.get_area()
    # Shapes that contain the text are its background (a coloured box): stay inside the smallest one.
    containers = [s for s in obs.shapes if s.contains(rect) and s.get_area() < 0.9 * page_area]
    limit = pymupdf.Rect(page_rect.x0 + min(rect.x0, 36), page_rect.y0, page_rect.x1 - min(rect.x0, 36),
                         page_rect.y1 - 36)
    if containers:
        limit &= min(containers, key=lambda s: s.get_area()) + (0, 0, -GAP, -GAP)
    return limit


def _in_the_way(rect: pymupdf.Rect, obs: Obstacles) -> list[pymupdf.Rect]:
    """The content ``rect`` may not grow into: not its own lines, nor its background."""
    others = [o for o in obs.lines if (o & rect).get_area() < 0.5 * max(o.get_area(), 1)]
    others += [s for s in obs.shapes if not s.contains(rect) and not (s & rect).get_area() >= 0.5 * rect.get_area()]
    return others


def _right_end(rect: pymupdf.Rect, obs: Obstacles, others, limit: pymupdf.Rect, lines: int, line_h: float) -> float:
    """How far right ``rect`` may grow."""
    # Right: the column edge is the widest line of similar size that starts where this block starts.
    right = limit.x1 if lines == 1 else _column_edge(rect, obs, line_h)
    right = min(right, limit.x1)
    for o in others:  # never run into something beside us
        if o.y1 > rect.y0 + 1 and o.y0 < rect.y1 - 1 and o.x0 >= rect.x1 - 1:
            right = min(right, o.x0 - GAP)
    return max(right, rect.x1)


def _column_edge(rect: pymupdf.Rect, obs: Obstacles, line_h: float) -> float:
    return max([rect.x1, *(o.x1 for o in obs.lines if abs(o.x0 - rect.x0) < 30
                           and 0.7 * line_h <= o.height <= 1.4 * line_h)])


def _about_middle(rect: pymupdf.Rect, others, limit: pymupdf.Rect, right: float) -> tuple[float, float]:
    """(left, right) of a centred text that may grow up to ``right``: as far to the left, about its middle."""
    left = limit.x0
    for o in others:  # nor into something before us
        if o.y1 > rect.y0 + 1 and o.y0 < rect.y1 - 1 and o.x1 <= rect.x0 + 1:
            left = max(left, o.x1 + GAP)
    middle = (rect.x0 + rect.x1) / 2
    half = max(min(middle - left, right - middle), rect.width / 2)
    return middle - half, middle + half


# --- planning and writing ---------------------------------------------------------------------------------------

@dataclass
class Placement:
    part: Part
    block: Block
    body: str
    rect: pymupdf.Rect
    scale: float
    align: str = ""
    given: Part | None = None  # the part as the caller gave it; ``part`` may be a moved copy (``_inline_labels``)
    joined: tuple = ()  # the parts written with it as one text (``_join_flowing``), as the caller gave them
    framed: bool = False  # placed about its own middle in its box or circle (``_plan_framed``): its size is settled
    rooms: tuple = ()  # the places the text flows through, one after the other, instead of ``rect`` (``around``)


def _to_line_end(box: pymupdf.Rect, size: float, stays: list[pymupdf.Rect]) -> pymupdf.Rect:
    x1 = box.x1 + TRAIL * size
    for u in stays:  # text further along the same line
        if u.y0 < box.y1 - 2 and u.y1 > box.y0 + 2 and u.x0 >= box.x1 - 0.5:
            x1 = min(x1, u.x0 - 0.1)
    return pymupdf.Rect(box.x0, box.y0, max(box.x1, x1), box.y1)


def _same_line(a: pymupdf.Rect, b: pymupdf.Rect) -> bool:
    """Do the two boxes lie over one another, and not only touch as the lines of tightly set text do?"""
    return (a.y0 < (b.y0 + b.y1) / 2 < a.y1 or b.y0 < (a.y0 + a.y1) / 2 < b.y1) and a.x0 < b.x1 and b.x0 < a.x1


def _clear_of(box: pymupdf.Rect, stays: list[pymupdf.Rect]) -> pymupdf.Rect:
    """What to erase of a line's box: not the strip it shares with a line above or below that stays, whose letters
    would go as well. Every letter of its own line reaches into the rest."""
    y0, y1, middle = box.y0, box.y1, (box.y0 + box.y1) / 2
    for u in stays:
        if u.x0 < box.x1 and box.x0 < u.x1 and u.y0 < y1 and u.y1 > y0 and not _same_line(box, u):
            if u.y0 > middle:
                y1 = min(y1, u.y0)
            elif u.y1 < middle:
                y0 = max(y0, u.y1)
    return pymupdf.Rect(box.x0, y0, box.x1, y1)


def _boxes(part: Part) -> list[pymupdf.Rect]:
    return [pymupdf.Rect(b) for b in part.boxes] or [pymupdf.Rect(part.rect)]


def _text_width(body: str, part: Part, block: Block) -> float:
    """The width of ``body`` (HTML) on one line at full size, as it is written: in whatever font has its script."""
    with _scratch_page(4010, 210) as page:
        page.insert_htmlbox(pymupdf.Rect(0, 0, 4000, 200), body, css=_css(part, block, align="left"), archive=_fonts)
        words = page.get_text("words")
    return max((w[2] for w in words), default=0) - min((w[0] for w in words), default=0)


def _inline_labels(items):
    """Pair a one-line label with the text that starts beside it on the same line and wraps under it
    ("Monday  The library opened…"). The label is written at full size, and the text's first line starts
    after the translated label, however long it got. Returns {label item index: rect} and new items."""
    labels, items = {}, list(items)
    for i, (lab, lab_text, lab_block) in enumerate(items):
        j = _beside(items, i, lab) if lab.lines == 1 else None
        if j is None:
            continue
        par, par_text, par_block = items[j]
        labels[i], par = _moved_over(lab, _text_width(text_html(lab_text, "", lab.runs), lab, lab_block) + 1, par)
        items[j] = (par, par_text, par_block)
    return labels, items


def _beside(items, i: int, lab: Part) -> int | None:
    """Which of ``items`` starts on the line of ``lab`` (the ``i``-th), right after it; None if none does."""
    for j, (par, _, _) in enumerate(items):
        first = _boxes(par)[0]
        if (j == i or par.page != lab.page or par.frame != lab.frame or abs(first.y0 - lab.rect[1]) > 3
                or not (lab.rect[2] <= first.x0 + 2 and first.x0 - lab.rect[2] < 4 * par.size)):
            continue
        return j
    return None


def _moved_over(lab: Part, width: float, par: Part) -> tuple[pymupdf.Rect, Part]:
    """The box of the label ``lab`` at full size (``width``), and ``par``, the text beside it, starting after it."""
    first = _boxes(par)[0]
    gap = max(first.x0 - lab.rect[2], 0.3 * par.size)
    label = pymupdf.Rect(lab.rect[0], lab.rect[1], lab.rect[0] + width, lab.rect[3] + 2)
    start = lab.rect[0] + width + gap  # where the text's first line may begin now
    if par.indent > 0 and par.rect[0] <= lab.rect[0] + 2:  # it wraps back under the label
        par = replace(par, indent=round(max(par.indent, start - par.rect[0]), 2))
    elif start > par.rect[0]:  # beside the label only: move the whole box over
        par = replace(par, rect=(round(start, 2), *par.rect[1:]))
    return label, par


ENDS_SENTENCE = re.compile(r"[.:;!?\]\)»”\"]\s*$")


def _flows_on(a: Part, b: Part, a_text: str, label: bool = False, stays=()) -> str:
    """How ``b`` goes on from ``a`` as one text: "line" when it starts on ``a``'s last line, right after it (the
    moves in bold after a comment, "… es completamente ganadora. 26...Txe1"); "next" when ``a`` stops mid-sentence
    and ``b`` starts the line below at its margin (a title in two lines, "El sacrificio" / "Axh6"); "" when not.
    Written apart, each takes its whole box: the translation of the one runs over the other. ``label``: ``a`` is a
    whole text of one line, which may be a label with its text beside it (``_inline_labels``). ``stays``: the
    boxes of the text that is not rewritten; one between them or inside one ("… largo.] 9.0-0 [Generalmente …")
    parts them."""
    if _never_one(a, b):
        return ""
    if _stays_inside(a, b, stays):
        return ""  # text that stays inside one: the two written as one would have to make room around it
    last, first = _boxes(a)[-1], _boxes(b)[0]
    # Beside the lines, within the two (the column beside them is another text).
    left, right = min(a.rect[0], b.rect[0]), max(a.rect[2], b.rect[2])
    after = _stays_after(stays, last, right)
    if not label and _right_after(last, first, a.size):
        return _line_unless_parted(after, first)
    if after or _stays_before(stays, first, left):
        return ""
    return "next" if _wraps_onto(a, b, a_text, label, right) else ""


def _never_one(a: Part, b: Part) -> bool:
    """Whether ``a`` and ``b`` are two texts wherever they stand: on two pages, in pictures, rows of contents,
    centred, in two boxes (or one in a box and one out of it), or in sizes far apart."""
    return bool(a.page != b.page or a.fill is not None or b.fill is not None or a.leader or b.leader or a.centred
                or b.centred or a.frame != b.frame or abs(a.size - b.size) > 0.15 * max(a.size, b.size))


def _stays_inside(a: Part, b: Part, stays) -> bool:
    return any(_inside(u, a) or _inside(u, b, head=False) for u in stays)


def _line_unless_parted(after: list[pymupdf.Rect], first: pymupdf.Rect) -> str:
    """"line", unless a box of ``after`` (text that stays after the last line) stands before ``first``."""
    return "" if any(u.x0 < first.x0 for u in after) else "line"


def _stays_after(stays, last: pymupdf.Rect, right: float) -> list[pymupdf.Rect]:
    """The boxes of ``stays`` on the line ``last``, after its end and before ``right``."""
    return [u for u in stays if _on_line(u, last) and last.x1 - 1 <= u.x0 < right]


def _stays_before(stays, first: pymupdf.Rect, left: float) -> list[pymupdf.Rect]:
    """The boxes of ``stays`` on the line ``first``, after ``left`` and before its start."""
    return [u for u in stays if _on_line(u, first) and left < u.x1 <= first.x0 + 1]


def _right_after(last: pymupdf.Rect, first: pymupdf.Rect, size: float) -> bool:
    """Whether the line ``first`` starts on the line ``last``, a little after its end."""
    return (_same_line(last, pymupdf.Rect(first.x0 - 3 * size, first.y0, first.x1, first.y1))
            and last.x1 - 1 <= first.x0 < last.x1 + 3 * size)


def _wraps_onto(a: Part, b: Part, a_text: str, label: bool, right: float) -> bool:
    """Whether ``a`` (with ``a_text``) goes on in ``b``, on the line below (see ``_flows_on``)."""
    last, first, size = _boxes(a)[-1], _boxes(b)[0], a.size
    # A line of one text over the next (cells of a table, one under the other) is no line that wraps on: that one
    # is wide, and the line it wraps onto starts with what did not fit, in the same style, at the margin or under
    # the words after a label ("Título: El sacrificio" / "Axh6"). The box of a line in a tall font reaches into the
    # next: lines go by their tops.
    wraps = last.width > 3 * first.width if label else last.x1 > right - 4 * size
    return (wraps and (a.bold, a.italic) == (b.bold, b.italic) and not ENDS_SENTENCE.search(a_text)
            and 0.7 * size <= first.y0 - last.y0 < 1.9 * size
            and -1.5 * size < first.x0 - a.rect[0] < max(1.5 * size, 0.25 * last.width))


def _inside(u: pymupdf.Rect, part: Part, head: bool = True) -> bool:
    """Does ``u`` lie among the lines of ``part``: in its box, not after its last line, nor before its first if it
    is the ``head`` of the joined text? The joined text is written from the left of its box: what stands before
    the first line of a piece that follows would be written over."""
    if (u & pymupdf.Rect(part.rect)).get_area() <= 0.5 * u.get_area():
        return False
    first, last = _boxes(part)[0], _boxes(part)[-1]
    return not ((head and _on_line(u, first) and u.x1 <= first.x0 + 1) or (_on_line(u, last) and u.x0 >= last.x1 - 1))


def _on_line(u: pymupdf.Rect, box: pymupdf.Rect) -> bool:
    """Is ``u`` on the line of ``box``, wherever along it?"""
    return _same_line(u, pymupdf.Rect(min(u.x0, box.x0), box.y0, max(u.x1, box.x1), box.y1))


def _styled(body: str, a: Part, b: Part) -> str:
    """``b``'s text as it looks, inside a text set in ``a``'s style."""
    if b.bold != a.bold:
        body = f'<span class="{"sb" if b.bold else "sn"}">{body}</span>'
    if b.italic != a.italic:
        body = f'<span class="{"si" if b.italic else "sr"}">{body}</span>'
    return body


def _join_flowing(items, stays=()) -> tuple[list, list[tuple], dict[int, str]]:
    """Join the pieces of a page that are one text in the book into one, written together in their boxes: the
    comment and the moves that go on from it on its last line, a title and the line it wraps onto. Returns the new
    items, the parts joined into each (as given) and the HTML of each joined text."""
    out, joined, bodies = [], [], {}
    for part, text, block in items:
        if out and _joined_to_last(out, joined, bodies, items, (part, text), stays):
            continue
        out.append((part, text, block))
        joined.append((part,))
    return out, joined, bodies


def _joined_to_last(out: list, joined: list, bodies: dict, items, piece: tuple, stays) -> bool:
    """Join ``piece`` (part, text) to the last text of ``out`` when it goes on from it (``_join_flowing``); whether
    it did."""
    part, text = piece
    a, a_text, a_block = out[-1]
    how = _flows_on(a, part, a_text, a.lines == 1 and len(a_block.parts) == 1 and len(joined[-1]) == 1,
                    _others_in_the_way(items, (*joined[-1], part), stays))
    if not how:
        return False
    lead = a.lead if a_block.parts and joined[-1][0] is a_block.parts[0] else ""
    head = bodies.get(len(out) - 1) or text_html(a_text, lead, a.runs)
    bodies[len(out) - 1] = f"{head} {_styled(text_html(text, "", part.runs), a, part)}"
    merged = replace(a, rect=tuple(pymupdf.Rect(a.rect) | pymupdf.Rect(part.rect)),
                     boxes=[*_boxes(a), *_boxes(part)], chars=a.chars + part.chars,
                     lines=a.lines + part.lines - (how == "line"), runs=[*a.runs, *part.runs])
    out[-1] = (merged, f"{a_text} {text}", a_block)
    joined[-1] = (*joined[-1], part)
    return True


def _others_in_the_way(items, members: tuple, stays) -> list[pymupdf.Rect]:
    """The boxes of ``stays`` and of the pieces of ``items`` that are not ``members`` of the joined text."""
    # The other pieces of the page are in the way as the text that stays is: one inside the two would cut the place
    # of the joined text short.
    group = {id(p) for p in members}
    return [*stays, *(box for p, _, _ in items if id(p) not in group for box in _boxes(p))]


def _own_box(part: Part) -> pymupdf.Rect:
    """The box the text had, as tall as its lines at their spacing. The box of a single line ends at the foot of
    its letters, short of the line spacing the translation is set with: the text would shrink to fit only that."""
    box = pymupdf.Rect(part.rect) + (0, 0, 1, 2)  # a little air below: line heights differ between fonts
    box.y1 = max(box.y1, part.rect[1] + part.lines * _leading(part) + 1)
    return box


def _own_area(part: Part, others: list[pymupdf.Rect], shapes: list[pymupdf.Rect]) -> pymupdf.Rect:
    """The part's box without the text of ``others`` (their line boxes) in it. A wide first line (the date centred
    over two columns) or a short last one (the number of the next entry) makes the box cover what stands beside or
    below the rest."""
    area = pymupdf.Rect(part.rect)
    if part.lines < 2 or len(part.boxes) < 2:
        return area
    own = _boxes(part)
    for o in others:
        if _stands_in(o, area, own, part.size):
            _cut_short(area, o, own, shapes, part.size)
    return area


def _stands_in(o: pymupdf.Rect, area: pymupdf.Rect, own: list[pymupdf.Rect], size: float) -> bool:
    """Whether the line ``o`` stands in ``area`` across more than a letter, and not on one of the lines ``own``."""
    middle = (o.y0 + o.y1) / 2
    if not (area.y0 < middle < area.y1 and min(o.x1, area.x1) - max(o.x0, area.x0) > size):
        return False
    return not any(b.y0 < middle < b.y1 and b.x0 < o.x1 and o.x0 < b.x1 for b in own)


def _cut_short(area: pymupdf.Rect, o: pymupdf.Rect, own: list[pymupdf.Rect], shapes: list[pymupdf.Rect],
               size: float) -> None:
    """Make ``area`` end before ``o``: at its left when most of the lines ``own`` end before it, else above it."""
    if sum(b.x1 <= o.x0 + 1 for b in own) >= 0.6 * len(own) and o.x0 > area.x0 + 0.3 * area.width:
        area.x1 = min(area.x1, min([o.x0, *_rules_before(o, area, own, shapes)]) - GAP)
    elif o.y0 > own[0].y0 + 0.5 * size:
        area.y1 = min(area.y1, max(o.y0 - GAP, own[0].y1))


def _rules_before(o: pymupdf.Rect, area: pymupdf.Rect, own: list[pymupdf.Rect], shapes: list[pymupdf.Rect]) -> list:
    """Where the upright rules of ``shapes`` between ``area``'s left and ``o`` stand, past the lines before ``o``."""
    return [r.x0 for r in shapes if r.width < 3 and r.y0 < o.y1 and r.y1 > o.y0 and
            area.x0 < r.x0 < o.x0 and all(b.x1 <= r.x0 + 1 for b in own if b.x1 <= o.x0 + 1)]


def _min_scale(block: Block) -> float:
    return LABEL_MIN_SCALE if len(block.text.split()) <= 3 else MIN_SCALE


def _plan_picture(part: Part, block: Block, body: str) -> Placement:
    """Text read inside a picture: it may take the plain background beside it, on its own lines (``Part.room``);
    the picture goes on above and below them."""
    room, own = pymupdf.Rect(part.room), _own_box(part)
    rect = pymupdf.Rect(room.x0 if part.centred else part.rect[0], own.y0, room.x1, own.y1)
    if part.centred:  # it keeps its middle
        middle = (part.rect[0] + part.rect[2]) / 2
        half = min(middle - room.x0, room.x1 - middle)
        rect.x0, rect.x1 = middle - half, middle + half
    css = _css(part, block)
    need = _needed_scale(body, css, rect)
    if part.lines == 1:  # one line stays one line: no second line runs into the picture below
        width = _text_width(body, part, block)
        need = min(need, (rect.width - 2) / width if width else 1.0)
    return Placement(part, block, body, rect, min(need, 1.0))


def _patch(p: Placement, box: pymupdf.Rect) -> list[pymupdf.Rect]:
    """The background put over a picture's words: each original line with the margin of plain background
    around it (its box, see ``picturetext``), and the room the translation is written in."""
    patches = list(_boxes(p.part))
    written = pymupdf.Rect(box.x0, p.part.rect[1], box.x1, p.part.rect[3]) & pymupdf.Rect(p.part.room)
    if not written.is_empty:
        patches.append(written)
    return patches


def _right_limit(part: Part) -> float | None:
    """Where a cell of a row must end: before the next cell, or before the last dots of the row of dots that leads
    to its page number."""
    limits = [part.limit - GAP] if part.limit is not None else []
    if part.leader is not None:
        limits.append(part.leader.x1 - MIN_DOTS * part.leader.pitch)
    return max(min(limits), part.rect[2]) if limits else None


def _underlines(page, parts: list[Part]) -> dict[int, pymupdf.Rect]:
    """The line drawn under a one-line text, from its first letter to its last (a link's), by the part's id."""
    flat = [(pymupdf.Rect(d["rect"]), d) for d in page.get_drawings() if abs(d["rect"][3] - d["rect"][1]) <= 1.5]
    found = {}
    for part in parts:
        line = _underline(part, flat)
        if line is not None:
            found[id(part)] = line
    return found


def _underline(part: Part, flat: list[tuple]) -> tuple | None:
    """(box, colour) of the first of the ``flat`` drawings that underlines ``part``, or None."""
    x0, y0, x1, y1 = part.rect
    base = y0 + part.ascent if part.ascent else y1
    for r, d in flat:
        if abs(r.x0 - x0) < 2 and abs(r.x1 - x1) < 2 and base - 0.5 <= r.y0 <= y1 + 2:
            return r, d.get("fill") or d.get("color") or (0, 0, 0)
    return None


def _written(body: str, css: str, rect: pymupdf.Rect) -> list[tuple[float, float]]:
    """(right end, baseline) of each line the text takes when it is written in ``rect``."""
    with _scratch_page(rect.x1 + 10, rect.y1 + 10) as page:
        page.insert_htmlbox(rect, body, css=css, scale_low=0, archive=_fonts)
        ends: list[list[float]] = []
        for b in page.get_text("dict")["blocks"]:
            for line in b.get("lines", []):
                for s in line["spans"]:
                    if not s["text"].strip():
                        continue
                    for e in ends:
                        if abs(e[1] - s["origin"][1]) < 2:
                            e[0] = max(e[0], s["bbox"][2])
                            break
                    else:
                        ends.append([s["bbox"][2], s["origin"][1]])
        return [tuple(e) for e in ends]


def _dots_from(part: Part, ends: list[tuple[float, float]]) -> float:
    """Where the row of dots may start: past the end of the translated title on the dots' line."""
    beside = [x for x, y in ends if abs(y - part.leader.baseline) < 0.6 * part.size]
    return (max(beside) if beside else part.boxes[-1][0] if part.boxes else part.rect[0]) + 0.25 * part.size


def _new_dots(part: Part, start: float) -> list[float]:
    """The row of dots from ``start`` to the last of the book's, in its step. It is set anew as a whole: new dots
    before those of the book left a hole where the two met."""
    out, x = [], part.leader.dots[-1]
    while x >= start:
        out.append(x)
        x -= part.leader.pitch
    return out[::-1]


def _plan_page(page, items: list[tuple[Part, str, Block]], stays: list[pymupdf.Rect] = (),
               entries: bool = False) -> list[Placement]:
    """``stays``: the boxes of the text that is not rewritten. One line of the PDF may hold a translated text and
    moves that stay ("4. Re8! (rodeo) 4. … Ra7 5. Re7!"): the page's line is one obstacle, these are finer.
    ``entries``: a page of contents or an index, whose titles are set in one size."""
    obs = _page_obstacles(page, items, stays)
    # The titles of a page of contents keep to their column, whatever stands before them.
    items, joined, bodies = (items, [(p,) for p, _, _ in items], {}) if entries else _join_flowing(items, stays)
    labels, items = ({}, items) if entries else _inline_labels(items)
    plans = [_plan_item(page, obs, items, i, labels, stays, entries, bodies.get(i)) for i in range(len(items))]
    for plan, (part, *rest) in zip(plans, joined, strict=True):
        plan.given, plan.joined = part, tuple(rest)
    if entries:
        _even_entries(plans)
    _even_paragraphs(plans, labels, entries)
    return [p for p in plans if p.scale >= _min_scale(p.block)]


def _page_obstacles(page, items, stays):
    obs = obstacles_on(page)
    obs.lines += stays
    # Its row of dots gives way to a longer title, and may be one line of the page with it or apart.
    dots = [pymupdf.Rect(p.leader.x0, p.rect[1], p.leader.x1, p.rect[3]) for p, _, _ in items if p.leader]
    obs.lines = [o for o in obs.lines if not any((o & d).get_area() > 0.6 * o.get_area() for d in dots)]
    return obs


def _plan_item(page, obs, items, i: int, labels: dict, stays, entries: bool, body: str | None = None) -> Placement:
    """``body``: the HTML of a text joined from several pieces (``_join_flowing``)."""
    part, text, block = items[i]
    body = body or text_html(text, part.lead if block.parts and part is block.parts[0] else "", part.runs)
    if part.fill is not None:
        return _plan_picture(part, block, body)
    if i in labels:  # written whole on its line; the text beside it moves over
        return Placement(part, block, body, labels[i], 1.0)
    return _plan_text(page, obs, part, block, body, _others(items, i, stays), entries)


def _others(items, i: int, stays) -> list[pymupdf.Rect]:
    """The boxes of the page's other texts, which the ``i``-th must not cover (pictures' texts are covered)."""
    return [*stays, *(box for k, (p, _, _) in enumerate(items) if k != i and p.fill is None for box in _boxes(p))]


def _plan_text(page, obs, part: Part, block: Block, body: str, others, entries: bool) -> Placement:
    if part.frame and part.centred and _alone_in_frame(part, obs, others):
        framed = _plan_framed(part, block, body)
        if framed:
            return framed
    area = _own_area(part, others, obs.shapes)
    cut = area != pymupdf.Rect(part.rect)
    own = area + (0, 0, 1, 2) if cut else _own_box(part)
    limit = _right_limit(part) if part.leader is not None or entries else None
    need, rect = _grown(page, obs, part, body, _css(part, block), own, area, cut, limit)
    left = _grown_left(page, obs, part, block, body, own, need)
    if left:
        return Placement(part, block, body, left[1], left[0], "right")
    if part.lines > 1:
        wide = _ends_in_time(room_for(area, obs, page.rect, part.lines, centred=part.centred) | own, own, limit)
        flowing = _flowing(page, part, block, body, rect, [own, wide], need)
        if flowing:
            return flowing
    return Placement(part, block, body, rect, need, "")


def _alone_in_frame(part: Part, obs: Obstacles, others) -> bool:
    """Whether nothing else is written or pictured in the text's box or circle."""
    own, frame = _boxes(part), pymupdf.Rect(part.frame)
    return not any((o & frame).get_area() > 0.2 * o.get_area() and not any((o & b).get_area() > 0.5 * min(
        o.get_area(), b.get_area()) for b in own) for o in [*obs.lines, *others] if not o.is_empty)


def _plan_framed(part: Part, block: Block, body: str) -> Placement | None:
    """A text centred alone in a box or circle: written about its own middle, at the largest size that fits there. It
    wraps rather than shrink. None when the frame is too small for it."""
    css, middle = _css(part, block), _line_middle(part)
    need, room = 0.0, None
    for rect in _frame_rooms(part, middle):
        scale = _needed_scale(body, css, rect)
        if scale > need + 0.005:
            need, room = scale, rect
        if need >= 0.999:
            break
    if room is None or need < _min_scale(block):
        return None
    if part.lines == 1:
        wide = _frame_room(part, middle, _leading(part))
        line = min(1.0, (wide.width - 1) / max(_text_width(body, part, block), 1)) if wide else 0.0
        if line >= min(FRAME_ONE_LINE, need):
            need, room = line, wide
    css = _css(part, block, need)
    tall = pymupdf.Rect(room.x0, 0, room.x1, part.frame[3] - part.frame[1] + 2 * part.size)
    baselines = [y for _, y in _written(body, css, tall)]
    if not baselines:
        return None
    first = middle + X_HEIGHT * part.size * need - (max(baselines) - min(baselines)) / 2
    top = first - (part.ascent or _baseline_offset(css))  # ``_places`` puts the first baseline ``ascent`` below it
    return Placement(part, block, body, pymupdf.Rect(room.x0, top, room.x1, top + tall.height), need, framed=True)


def _line_middle(part: Part) -> float:
    """The height of the middle of the text's lines: halfway from the first line's letters to the last one's."""
    boxes = _boxes(part)
    first = part.rect[1] + (part.ascent or part.size)
    return first + (boxes[-1].y0 - boxes[0].y0) / 2 - X_HEIGHT * part.size


def _frame_rooms(part: Part, middle: float) -> list[pymupdf.Rect]:
    """The rooms for a text about ``middle`` in its frame: all of a box; in a circle, from low and wide to high and
    narrow."""
    height, step = part.frame[3] - part.frame[1], _leading(part)
    if not part.frame_round:
        half = min(middle - part.frame[1], part.frame[3] - middle)
        heights = [max(2 * (half - GAP / 2), step)]
    else:
        heights = [step * n / 2 for n in range(2, int(2 * height / step) + 1)]
    return [room for h in heights if (room := _frame_room(part, middle, h))]


def _frame_room(part: Part, middle: float, height: float) -> pymupdf.Rect | None:
    """The widest room ``height`` tall about ``middle`` in the text's frame, about the text's own middle."""
    x0, y0, x1, y1 = part.frame
    air = FRAME_AIR * part.size
    if part.frame_round:  # as wide as the circle where the room's corners meet it
        off = (abs(middle - (y0 + y1) / 2) + height / 2) / ((y1 - y0) / 2)
        if off >= 1:
            return None
        cut = (x1 - x0) / 2 * (1 - (1 - off * off) ** 0.5)
        x0, x1 = x0 + cut, x1 - cut
    centre = (part.rect[0] + part.rect[2]) / 2
    half = min(centre - x0, x1 - centre) - air
    return pymupdf.Rect(centre - half, middle - height / 2, centre + half, middle + height / 2) if half > air else None


def _flowing(page, part: Part, block: Block, body: str, rect, boxes: list, need: float) -> Placement | None:
    """The text run around the pictures set into the paragraph; or, when its box is too small for it because other
    text stands between its lines, through those lines. None: it is written in its box as usual."""
    pictures = around.pictures_on(page)

    def css_for(scale):
        return _css(part, block, scale)

    scale, rooms = 0.0, []
    if around.beside(part, rect, pictures):
        cleared = around.beside(part, boxes[0] | boxes[1], pictures)
        scale, rooms = around.fit(body, css_for, part, boxes, cleared, _fonts, page.rect)
    if not rooms and need < _min_scale(block):
        scale, rooms = around.fit_lines(body, css_for, part, _fonts, page.rect, _min_scale(block))
    return Placement(part, block, body, rect, scale, rooms=tuple(rooms)) if rooms else None


def _ends_in_time(box: pymupdf.Rect, own: pymupdf.Rect, limit: float | None) -> pymupdf.Rect:
    """``box``, ending before ``limit`` (the dots of an entry of contents), though not before ``own`` does."""
    return box if limit is None else pymupdf.Rect(box.x0, box.y0, max(own.x1, min(box.x1, limit)), box.y1)


def _grown(page, obs, part: Part, body: str, css: str, own, area, cut: bool, limit) -> tuple[float, pymupdf.Rect]:
    """(scale, box) of a text: in its own box, or grown into the free space around it when too long."""
    need, rect = _needed_scale(body, css, own), own
    if need < 0.999 and part.lines == 1:  # a single line: rather stay one line, a little smaller
        room = room_for(pymupdf.Rect(part.rect), obs, page.rect, 1, grow_down=False, centred=part.centred) | own
        room = _ends_in_time(room, own, limit)
        need, rect = max((need, rect), (_needed_scale(body, css, room), room), key=lambda c: c[0])
        if part.frame and need < FRAME_ONE_LINE:  # the free space of its box is there to be used
            room = room_for(area, obs, page.rect, 1, centred=part.centred) | own
            need, rect = max((need, rect), (_needed_scale(body, css, room), room), key=lambda c: c[0])
    if need < (ONE_LINE_SCALE if part.lines == 1 else 0.999):  # too long: use free space around it first
        lines = max(round(area.height / _leading(part)), 1) if cut else part.lines
        room = room_for(area, obs, page.rect, lines, centred=part.centred) | own
        room = _ends_in_time(room, own, limit)
        need, rect = _needed_scale(body, css, room), room
    return need, rect


def _grown_left(page, obs, part: Part, block: Block, body: str, own, need: float):
    """(scale, box) of a right-aligned label grown to the left instead, when that gives it more room."""
    if need >= 0.999 or part.lines != 1 or part.centred or part.leader is not None:
        return None
    left = room_to_the_left(pymupdf.Rect(part.rect), obs, page.rect)
    if left is None:
        return None
    left |= own
    left_need = _needed_scale(body, _css(part, block, align="right"), left)
    return (left_need, left) if left_need > need else None


def _even(members, even: float):
    for p in members:
        p.scale = min(p.scale, even)


def _even_entries(plans):
    """The titles of a page of contents in one size, when most of them must shrink."""
    titles = defaultdict(list)
    for p in plans:
        if p.part.lines == 1 and p.part.fill is None and p.scale >= MIN_SCALE:
            titles[(round(p.part.size, 1), p.part.serif, p.part.bold, round(p.part.rect[0] / 3))].append(p)
    for members in titles.values():
        if sum(p.scale < 0.97 for p in members) >= ENTRY_SHARE * len(members):
            _even(members, max(ENTRY_SCALE_FLOOR, min(p.scale for p in members)))


def _body_groups(plans, labels, entries: bool) -> dict:
    """The paragraphs of the page by style; a line of a list or of a page of contents, and a label, stay apart."""
    groups = defaultdict(list)
    for i, p in enumerate(plans):
        if p.framed:
            continue
        apart = p.part.lines == 1 and (p.block.kind != "paragraph" or i in labels or entries)
        if p.block.kind in BODY_KINDS and p.scale >= MIN_SCALE and not apart:
            groups[(round(p.part.size, 1), p.part.serif, p.part.bold)].append(p)
    return groups


def _even_paragraphs(plans, labels, entries: bool):
    """One size for all paragraphs of the same style on the page (down to EVEN_SCALE_FLOOR). A one-line paragraph
    takes the same size but does not set it; the lines of a list stay as they are."""
    for members in _body_groups(plans, labels, entries).values():
        paragraphs = [p.scale for p in members if p.part.lines >= 2]
        if paragraphs:
            _even(members, max(EVEN_SCALE_FLOOR, min(paragraphs)))


# Why a translated block stays in the source language on the rewritten page (the EPUB has its translation).
OVERLAPS = "sobrepõe um texto que fica como está"
TOO_SMALL = "não cabe no lugar sem ficar pequena demais"


def _base_font(serif: bool, bold: bool) -> str:
    return ("tibo" if bold else "tiro") if serif else ("hebo" if bold else "helv")


def _characters(page) -> list[tuple]:
    """(character, x, baseline, middle, span) of everything on the page."""
    return [(c["c"], *c["origin"], (c["bbox"][0] + c["bbox"][2]) / 2, s) for b in page.get_text("rawdict")["blocks"]
            for l in b.get("lines", []) for s in l["spans"] for c in s["chars"] if not c["c"].isspace()]


def _put_back(page, before: list[tuple], erased: list[pymupdf.Rect]) -> None:
    """Write again what went with the line above or below: in a font that claims several lines' height for its
    letters, erasing one entry takes letters of its neighbours ("107" was left as "07")."""
    if not before:
        return
    left = defaultdict(list)
    for c, x, y, _, _ in _characters(page):
        left[c].append((x, y))
    for c, x, y, middle, s in before:
        if not _still_there(left[c], x, y) and not _erased(erased, middle, y, s["size"]):
            _write_letter(page, c, x, y, s)


def _still_there(places: list[tuple], x: float, y: float) -> bool:
    return any(abs(x - a) < 1 and abs(y - b) < 1 for a, b in places)


def _erased(erased: list[pymupdf.Rect], middle: float, y: float, size: float) -> bool:
    """Whether the letter whose middle is at ``middle``, on the baseline ``y``, lies in one of the ``erased`` boxes."""
    return any(r.x0 - 1 <= middle <= r.x1 + 1 and r.y0 <= y - 0.2 * size <= r.y1 for r in erased)


def _write_letter(page, c: str, x: float, y: float, s: dict) -> None:
    """Write ``c`` at (``x``, ``y``) in the base font nearest to the span ``s``'s, if that has it."""
    font = pymupdf.Font(_base_font(bool(s["flags"] & 4), bool(s["flags"] & 16)))
    if font.has_glyph(ord(c)):
        writer = pymupdf.TextWriter(page.rect, color=tuple(((s["color"] >> n) & 255) / 255 for n in (16, 8, 0)))
        writer.append((x, y), c, font=font, fontsize=s["size"])
        writer.write_text(page)


def _glyphs(page) -> list[tuple]:
    """(character, x, baseline, box, size) of the page's letters, with the box the PDF claims for each."""
    return [(c["c"], *c["origin"], pymupdf.Rect(c["bbox"]), s["size"]) for b in page.get_text("rawdict")["blocks"]
            for l in b.get("lines", []) for s in l["spans"] for c in s["chars"] if c["c"].strip()]


SPANS_LINES = 2.0  # font sizes: a letter whose box is taller than this claims the lines above and below it


def _codes_are_glyphs(doc, xref: int) -> bool:
    """Whether the codes of the Type0 font ``xref`` are its glyph numbers (no CIDToGIDMap, or /Identity)."""
    kind, value = doc.xref_get_key(xref, "DescendantFonts")
    if kind == "xref" and doc.xref_object(int(value.split()[0])).lstrip().startswith("["):
        value = doc.xref_object(int(value.split()[0]))
    found = re.findall(r"(\d+) 0 R", value)
    if not found:
        return False
    kind, value = doc.xref_get_key(int(found[0]), "CIDToGIDMap")
    return kind == "null" or value == "/Identity"


def _glyph_codes(page) -> dict[str, list[tuple]]:
    """character -> (x, baseline, font xref, code, size, colour) of the letters that can be written again exactly
    as they were: in a font with two-byte codes that are its glyph numbers (Identity-H), the font of most PDFs that
    embed a subset. A second font of the same name with one-byte WinAnsi codes cannot have set a letter WinAnsi
    has no code for ("⇆")."""
    fonts = defaultdict(list)
    for xref, _, kind, name, _, encoding in page.get_fonts():
        fonts[_font_key(name)].append((xref, kind, encoding))
    doc, codes = page.parent, defaultdict(list)
    for span in page.get_texttrace():
        font = _code_font(doc, span, fonts)
        if font is None:
            continue
        xref, ansi = font
        for c, gid, origin, _ in span["chars"]:
            if gid >= 0 and chr(c).strip() and (not ansi or not _in_win_ansi(chr(c))):
                codes[chr(c)].append((*origin, xref, gid, span["size"], span["color"]))
    return codes


def _code_font(doc, span: dict, fonts: dict[str, list[tuple]]) -> tuple[int, list] | None:
    """The xref of the font whose codes are the glyph numbers of the horizontal ``span``, and the WinAnsi fonts of
    its name (``fonts``: (xref, kind, encoding) by ``_font_key``); None when its letters cannot be written again."""
    if span["dir"] != (1.0, 0.0) or span["wmode"]:
        return None
    found = fonts.get(_font_key(span["font"]), [])
    wide, ansi = _identity_fonts(doc, found), _win_ansi_fonts(doc, found)
    if len(wide) != 1 or len(wide) + len(ansi) != len(found):
        return None
    return wide[0][0], ansi


def _identity_fonts(doc, found: list[tuple]) -> list[tuple]:
    return [f for f in found if f[1:] == ("Type0", "Identity-H") and _codes_are_glyphs(doc, f[0])]


def _win_ansi_fonts(doc, found: list[tuple]) -> list[tuple]:
    return [f for f in found if f[1:] == ("TrueType", "WinAnsiEncoding")
            and doc.xref_get_key(f[0], "Encoding") == ("name", "/WinAnsiEncoding")]


def _font_key(name: str) -> str:
    """A font's name without its subset tag and spelling ("ABCDEF+Noto Sans Regular", "NotoSans-Regular")."""
    return re.sub(r"[\s_,-]", "", name.split("+", 1)[-1]).lower()


def _in_win_ansi(c: str) -> bool:
    try:
        c.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return True


def _write_again(page, letters: list[tuple]) -> None:
    """Write again, in their own font and place, letters an erasing took with it: ``letters`` are (font xref, code,
    size, colour, x, baseline)."""
    if not letters:
        return
    doc, back = page.parent, ~page.transformation_matrix
    page.wrap_contents()
    ops = []
    for xref, code, size, colour, x, y in letters:
        name = f"RaticaF{xref}"
        doc.xref_set_key(page.xref, f"Resources/Font/{name}", f"{xref} 0 R")
        at = pymupdf.Point(x, y) * back
        paint = {1: "g", 3: "rg", 4: "k"}.get(len(colour), "rg")
        ops.append(f"BT /{name} {size:g} Tf {' '.join(f'{v:g}' for v in colour)} {paint} "
                   f"1 0 0 1 {at.x:g} {at.y:g} Tm <{code:04x}> Tj ET")
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, ("q\n" + "\n".join(ops) + "\nQ\n").encode())
    contents = page.get_contents() + [xref]
    doc.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{x} 0 R" for x in contents) + "]")


def _spare_neighbours(doc, page, redacted: list[pymupdf.Rect],
                      erased: list[pymupdf.Rect]) -> tuple[list[pymupdf.Rect], set[int], list[tuple]]:
    """The boxes to erase, cut back where erasing would take a letter of another line: a font that claims more
    than a line's height for its letters (a chess figurine) reaches into the line above, and the removal takes
    every letter its box touches. Tried on a copy of the page. Also the boxes (by their place in ``redacted``)
    that, cut back, no longer take all of their own line: in text set so tightly the two cannot be told apart.
    A letter that claims several lines (a sign of a mathematics font, "∓", 5 lines high) goes with any erasing
    across its column, however thin: it is written again after the erasing (the letters returned for
    ``_write_again``), where its font allows."""
    erasing = _Erasing(doc, page)
    gone = first = erasing.taken(redacted)
    if not gone:
        return redacted, set(), []
    boxes = [pymupdf.Rect(r) for r in redacted]
    gone = _cut_until_spared(erasing, boxes, gone, erased)
    taken = {(c, round(x), round(y)) for c, x, y, _, _ in gone}
    stuck = _stuck(erased, first, taken)
    taken_again = [v for k, v in erasing.again.items() if k in taken]
    return [r for r in boxes if not r.is_empty], stuck, taken_again


def _stuck(erased: list[pymupdf.Rect], first: list[tuple], taken: set[tuple]) -> set[int]:
    """Which ``erased`` boxes no longer take all of their own letters: of those the first try took (``first``), the
    ones not among those still ``taken``."""
    return {i for i, e in enumerate(erased) for c, x, y, box, size in first
            if _own_letter((box.x0 + box.x1) / 2, y, size, e) and (c, round(x), round(y)) not in taken}


def _own_letter(x: float, y: float, size: float, r: pymupdf.Rect) -> bool:
    """Whether the letter whose middle is at ``x``, on the baseline ``y``, is one of the line box ``r``."""
    return r.x0 - 1 <= x <= r.x1 + 1 and r.y0 <= y - 0.2 * size <= r.y1


@dataclass
class _Erasing:
    """Erasing tried on copies of a page (``_spare_neighbours``). ``before``: the letters of the page, as the first
    copy read them; ``codes``: those that can be written again (``_glyph_codes``), read when first needed;
    ``again``: those of them that an erasing took, to be written again."""
    doc: pymupdf.Document
    page: pymupdf.Page
    before: list = field(default_factory=list)
    codes: dict | None = None
    again: dict = field(default_factory=dict)

    def taken(self, boxes: list[pymupdf.Rect]) -> list[tuple]:
        """The letters erasing ``boxes`` takes."""
        with pymupdf.open() as doc_copy:
            doc_copy.insert_pdf(self.doc, from_page=self.page.number, to_page=self.page.number, annots=False,
                                links=False)
            copy = doc_copy[0]
            if not self.before:  # read once, on the copy: where its letters are is what the removal is checked against
                self.before.extend(_glyphs(copy))
            for box in boxes:
                if not box.is_empty:
                    copy.add_redact_annot(box, fill=False)
            copy.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
            after = {(c, round(x), round(y)) for c, x, y, _, _ in _glyphs(copy)}
        return [g for g in self.before if (g[0], round(g[1]), round(g[2])) not in after]

    def written_again(self, c: str, x: float, y: float) -> bool:
        """Whether the letter ``c`` at (``x``, ``y``) can be written again by its code; if so, it will be."""
        if self.codes is None:
            self.codes = _glyph_codes(self.page)
        code = next((k[2:] for k in self.codes[c] if abs(k[0] - x) < 0.5 and abs(k[1] - y) < 0.5), None)
        if code:
            self.again[(c, round(x), round(y))] = (*code, x, y)
            return True
        return False


def _cut_until_spared(erasing: _Erasing, boxes: list[pymupdf.Rect], gone: list[tuple],
                      erased: list[pymupdf.Rect]) -> list[tuple]:
    """Cut ``boxes`` back, four times at most, until erasing them takes no letter of another line that cannot be
    written again; returns the letters they still take."""
    for _ in range(4):
        lost = _lost(erasing, gone, erased)
        if not lost:
            break
        _cut_back(boxes, lost)
        gone = erasing.taken(boxes)
    return gone


def _lost(erasing: _Erasing, gone: list[tuple], erased: list[pymupdf.Rect]) -> list[tuple]:
    """(baseline, box, size) of the letters of ``gone`` that belong to no ``erased`` line and cannot be written
    again."""
    lost = []
    for c, x, y, box, size in gone:
        if any(_own_letter((box.x0 + box.x1) / 2, y, size, e) for e in erased):
            continue
        if box.height > SPANS_LINES * size and erasing.written_again(c, x, y):
            continue
        lost.append((y, box, size))
    return lost


def _cut_back(boxes: list[pymupdf.Rect], lost: list[tuple]) -> None:
    """Cut ``boxes`` back off the ``lost`` letters (baseline, box, size) of the lines below and above."""
    for y, box, size in lost:
        for r in boxes:
            if not r.intersects(box):
                continue
            if y - 0.2 * size > r.y1:  # a letter of the line below
                r.y1 = min(r.y1, box.y0 + 1)
            elif y - 0.2 * size < r.y0:  # of the line above
                r.y0 = max(r.y0, box.y1 - 1)


def _write_dots(page, row, starts: list[float]) -> None:
    starts = _not_there(page, row, starts)
    if not starts:
        return
    writer = pymupdf.TextWriter(page.rect, color=tuple(((row.color >> s) & 255) / 255 for s in (16, 8, 0)))
    font = pymupdf.Font(_base_font(row.serif, row.bold))
    for x in starts:
        writer.append((x, row.baseline), row.char, font=font, fontsize=row.size)
    writer.write_text(page)


def _not_there(page, row, starts: list[float]) -> list[float]:
    """The ``starts`` of the dots of ``row`` that the page does not have already."""
    # A dot without a width in the PDF cannot be erased: it is one of the row.
    kept = [x for c, x, y, _, _ in _characters(page) if c == row.char and abs(y - row.baseline) < 1]
    return [x for x in starts if not any(abs(x - k) < 0.4 * row.pitch for k in kept)]


def _sign_pictures(page, erased: list[pymupdf.Rect], known: dict) -> list[tuple[bool, pymupdf.Rect]]:
    """The figurines and signs drawn as pictures inside the lines being rewritten (see ``glyph_images``): the
    text read them as characters, so the translation carries them, and the pictures must go. Each with
    whether no other picture lies under it."""
    glyphs = [g for g in glyph_images.glyphs_in(page.get_text("dict"), known)
              if any(box.contains(g.rect.tl + (g.rect.br - g.rect.tl) / 2) for box in erased)]
    if not glyphs:
        return []
    others = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
    found = []
    for g in glyphs:
        inner = g.picture + (1, 1, -1, -1)  # touching its neighbour's edge is not lying under it
        found.append((sum(1 for o in others if o.intersects(inner)) <= 1, inner))
    return found


def _letters(page) -> set[tuple[str, int, int]]:
    return {(c["c"], round(c["origin"][0]), round(c["origin"][1])) for b in page.get_text("rawdict")["blocks"]
            for line in b.get("lines", []) for s in line["spans"] for c in s["chars"] if c["c"].strip()}


def _erasing_moves_text(doc, page, boxes: list[pymupdf.Rect]) -> bool:
    """Would erasing ``boxes`` move other letters of the page? Tried on a copy of it. In lines set with the '
    operator ("next line, then this text") MuPDF loses count of the line spacing, and the source text it should have
    erased turns up over something else."""
    with pymupdf.open() as trial:
        trial.insert_pdf(doc, from_page=page.number, to_page=page.number, annots=False, links=False)
        copy = trial[0]
        before = _letters(copy)
        for box in boxes:
            copy.add_redact_annot(box, fill=False)
        copy.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        near = ((0, 0), (0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1))
        moved = sum(not any((c, x + i, y + j) in before for i, j in near) for c, x, y in _letters(copy))
    return moved > 2


# What sets or uses the line spacing (TL) in a page's content; pictures written out in it and strings are passed over.
_N = rb"([-+]?[\d.]+)\s+"
SPACING = re.compile(rb"\bBI\b.*?\bEI\b|(?P<text>\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>)(?P<next>\s*')?"
                     rb"|(?<![\w.+/*-])(?:" + _N + rb"TL|" + _N + _N + rb"TD|(?P<star>T\*)|(?P<state>[qQ]))(?![^\s\[(</])",
                     re.DOTALL)


def _without_line_spacing(content: bytes) -> bytes:
    """Go to each next line by a plain move (Td), which MuPDF follows well, with no use of the line spacing."""
    return SPACING.sub(_LineSpacing().plain, content)


@dataclass
class _LineSpacing:
    """The line spacing as a page's content sets it (``_without_line_spacing``), and as each q saved it."""
    spacing: float = 0.0
    saved: list = field(default_factory=list)

    def down(self) -> bytes:
        # With no spacing it only goes back to where the line began: MuPDF drops such a move when it is exactly 0.
        return b"0 %.5f Td" % (-self.spacing or 0.001)

    def plain(self, m) -> bytes:
        """What the match ``m`` of ``SPACING`` becomes."""
        if m["text"] is not None:
            return b" %b %b Tj" % (self.down(), m["text"]) if m["next"] else m[0]
        if m["star"]:
            return self.down()
        if m["state"] == b"q":
            self.saved.append(self.spacing)
        elif m["state"] == b"Q":
            self.spacing = self.saved.pop() if self.saved else self.spacing
        elif m[3] is not None:  # … TL
            self.spacing = float(m[3])
            return b""
        elif m[4] is not None:  # … … TD
            self.spacing = -float(m[5])
            return b"%b %b Td" % (m[4], m[5])
        return m[0]


def _link_key(link: dict) -> tuple:
    return (link["kind"], tuple(round(v, 1) for v in link["from"]), link.get("page"), link.get("uri"),
            link.get("name"), link.get("file"))


def _put_back_links(page, links: list[dict]):
    """The links the erasing took away, back where they were: the translation stands where the text was."""
    left = {_link_key(link) for link in page.get_links()}
    for link in links:
        if _link_key(link) not in left:
            page.insert_link({k: v for k, v in link.items() if k not in ("xref", "id")})


# A numbered title: "Chapter 1: The passed pawn", "Part II – Dynamics", "Flash Cards 64-74", "2.1 Rook endings".
_NUMBERED = re.compile(r"(?P<label>(?:[^\W\d_]+ ){0,3})(?P<number>\d+(?:[.-]\d+)*|[IVXLC]+\b)"
                       r"(?:(?P<mark>\s*[:.–—-]?\s+)(?P<name>\S.*))?")


def _title_key(text: str) -> str:
    """The words of a title: the outline punctuates and capitalises it its own way."""
    return " ".join(re.findall(r"[^\W_]+|[♔-♟]", text.casefold()))


class _Titles:
    """The translations of the book's titles, for its outline. Where the outline has "Chapter 1: The passed pawn", the
    page may have "Chapter 1" over "The passed pawn", or "Chapter 1 The passed pawn" in the contents."""

    def __init__(self, pairs: list[tuple[str, str]]):
        self.exact, self.names, self.labels = {}, {}, {}
        for text, translation in pairs:
            text, translation = " ".join(text.split()), " ".join(translation.split())
            if text == translation:
                continue
            self.exact[text] = translation
            self.names.setdefault(_title_key(text), translation)
            of, to = _NUMBERED.fullmatch(text), _NUMBERED.fullmatch(translation)
            if of and to and of["number"] == to["number"]:
                self._learn_parts(of, to)

    def _learn_parts(self, of: re.Match, to: re.Match) -> None:
        """The label ("Chapter") and the name of a numbered title."""
        if of["label"] and to["label"] and of["label"] != to["label"]:
            label = to["label"].strip()
            # the capitals of a heading ("CHAPTER 1") give way to a label written as the outline writes it
            self.labels.setdefault((_title_key(of["label"]), label.isupper()), label)
        if of["name"] and to["name"] and of["name"] != to["name"]:
            self.names.setdefault(_title_key(of["name"]), to["name"])

    def _label(self, label: str) -> str | None:
        key = _title_key(label)
        found = self.labels.get((key, False)) or self.labels.get((key, True)) or self.names.get(key)
        return found.capitalize() if found and found.isupper() and not label.isupper() else found

    def _name(self, name: str) -> str | None:
        """A name's translation; that of one set on two lines of the page is in two blocks."""
        words = _title_key(name).split()
        if found := self.names.get(" ".join(words)):
            return found
        for cut in range(len(words) - 1, 0, -1):
            first, second = self.names.get(" ".join(words[:cut])), self.names.get(" ".join(words[cut:]))
            if first and second:
                return f"{first} {second}"
        return None

    def translate(self, title: str) -> str | None:
        """``None`` for a title the pages do not have whole: half of it translated would be worse."""
        title = " ".join(title.split())
        if title in self.exact:
            return self.exact[title]
        if m := _NUMBERED.fullmatch(title):
            label = self._label(m["label"]) if m["label"] else ""
            name = self._name(m["name"]) if m["name"] else ""
            if label is not None and name is not None and (label or name):
                return f"{label} {m['number']}{m['mark'] or ''}{name}".strip()
        return self.names.get(_title_key(title))


def _translate_outline(doc, book: Book, translations: dict[str, str]):
    """The book's outline (the bookmarks beside its pages) with the titles its translated blocks have, translated.
    A title that is no block's text (one the outline words its own way) stays as it is, and so does where each
    entry goes: ``set_toc`` cannot write back every destination ``get_toc`` reads."""
    toc = doc.get_toc(simple=False)
    titles = _Titles([(b.text, translations[b.id]) for b in book.blocks
                      if toc and b.translatable and translations.get(b.id) is not None])
    for _, title, _, place in toc:
        translated = titles.translate(title)
        if translated and translated != title:
            doc.xref_set_key(place["xref"], "Title", pymupdf.get_pdf_str(translated))


def write_layout_pdf(book: Book, translations: dict[str, str], path, unplaced: dict[str, str] | None = None,
                     runs: dict[str, list] | None = None, on_page=None) -> Path:
    """``unplaced``, when given, receives the translated blocks the page keeps in the source language, with the
    reason (``OVERLAPS``, ``TOO_SMALL``). ``runs``: the styled phrases of the translations (``styles.of_book``).
    ``on_page(done, total)`` is told of the pages done; planning them all comes first and counts as half the work."""
    path = Path(path)
    unplaced = {} if unplaced is None else unplaced
    doc = pymupdf.open(book.source)
    as_printed = sideways.turn(doc, book.sideways)
    writer = _Writer(doc, book, translations, unplaced, runs or {})
    known = {}
    items = writer.items()
    steps = 0

    def step():
        nonlocal steps
        steps += 1
        if on_page and steps % 2 == 0:
            on_page(steps // 2, len(items))

    for pno, settled in writer.settle_all(items, step).items():
        writer.write_page(pno, settled, known)
        step()
    sideways.turn_back(doc, as_printed)
    _translate_outline(doc, book, translations)
    doc.set_metadata({**doc.metadata, "producer": "Ratica"})
    save_compact(doc, path)
    doc.close()
    return path


def _boxes_by_page(book: Book) -> dict[int, list[tuple[Part, pymupdf.Rect]]]:
    """(part, box of one of its lines) of each page."""
    boxes = defaultdict(list)
    for b in book.blocks:
        for p in b.parts:
            boxes[p.page] += [(p, box) for box in _boxes(p)]
    return boxes


@dataclass
class _Settled:
    """A page's plan whose erasing takes no neighbour's letters."""
    items: list
    plans: list
    places: dict
    under: dict
    ends: dict
    erased: list
    redacted: list
    again: list
    dots: list


class _Writer:
    """The book's pages written over with the translation. Everything that stays as it is (formulas, code,
    untranslated text) must not be erased by accident."""

    def __init__(self, doc, book: Book, translations: dict[str, str], unplaced: dict[str, str], runs: dict):
        self.runs = runs
        self.doc, self.book, self.translations, self.unplaced = doc, book, translations, unplaced
        self.inks: dict[int, list[Ink]] = {}
        self.boxes = _boxes_by_page(book)
        kept = [p for b in book.blocks if b.parts and not self.translated(b) for p in b.parts]
        self.untouched: dict[int, list[pymupdf.Rect]] = defaultdict(list)
        for p in kept:
            self.untouched[p.page].extend(_boxes(p))
        self.stays: dict[int, list[pymupdf.Rect]] = defaultdict(list)  # ``untouched``, by the boxes their letters need
        for p in kept:
            self.stays[p.page].extend(_boxes(self.true_lines(p)))

    def translated(self, b):
        out = self.translations.get(b.id)
        return b.translatable and b.parts and out and out != b.text

    def true_lines(self, part):
        if part.page not in self.inks:
            self.inks[part.page] = _page_ink(self.doc[part.page - 1])
        if all(i.box == i.claimed for i in self.inks[part.page]):
            return part
        return _true_lines(part, self.inks[part.page], [box for p, box in self.boxes[part.page] if p is not part])

    def overlaps_untouched(self, b) -> bool:
        # Boxes of neighbouring lines touch by a point or two; only a real overlap counts.
        shrink = (0, 2, 0, -2)
        return any(_same_line(box, u) and ((box + shrink) & (u + shrink)).get_area() > 1
                   for p in b.parts for box in _boxes(self.true_lines(p)) for u in self.stays[p.page])

    def items(self) -> dict[int, list]:
        """(part, its piece of the translation, block) of each page; a block over text that stays is left out."""
        per_page: dict[int, list] = defaultdict(list)
        for b in self.book.blocks:
            if not self.translated(b):
                continue
            if self.overlaps_untouched(b):
                self.unplaced[b.id] = OVERLAPS
                continue
            pieces = _pieces(b, self.translations[b.id], self.runs.get(b.id, []))
            b = replace(b, parts=[replace(self.true_lines(p), runs=runs)
                                  for p, (_, runs) in zip(b.parts, pieces, strict=True)])
            for part, (piece, _) in zip(b.parts, pieces, strict=True):
                per_page[part.page].append((part, piece, b))
        return per_page

    def settle(self, pno: int, items: list) -> _Settled:
        """Plan the page again until every line it erases can go without a neighbour's letters: a block with a
        line that cannot keeps its original text."""
        doc, page, plain_moves = self.doc, self.doc[pno - 1], False
        while True:
            plans = _plan_page(page, items, self.stays[pno], pno in self.book.contents_pages)
            places = _places(plans)
            under = _underlined(page, plans)
            ends = _ends(plans, places, under)
            erased, redacted, owners, dots = _erasures(plans, ends, self.untouched[pno])
            if not plain_moves and _erasing_moves_text(doc, page, redacted):
                _plain_moves(doc, page)
                plain_moves = True
            redacted, stuck, again = _spare_neighbours(doc, page, redacted, erased)
            stuck = {owners[i] for i in stuck}
            if not stuck:
                return _Settled(items, plans, places, under, ends, erased, redacted, again, dots)
            for i in stuck:
                self.unplaced[i] = OVERLAPS
            items = [item for item in items if item[2].id not in stuck]

    def settle_all(self, pages: dict[int, list], step) -> dict[int, _Settled]:
        """Every page settled before any is written: a block that one of its places cannot take keeps its original
        text in all of them, or its paragraph would be half translated, and the rest of it lost. ``step()`` is
        called after each page."""
        settled = {}
        for pno, items in pages.items():
            settled[pno] = self.settle(pno, list(items))
            step()
        places = defaultdict(set)  # the pages of each block that is written in more than one place
        for b in self.book.blocks:
            if len(b.parts) > 1:
                places[b.id] = {p.page for p in b.parts}
        check = list(settled)
        while check:
            s = settled[check.pop()]
            for i in {b.id for _, _, b in _left_out(s)} & places.keys():
                self.unplaced.setdefault(i, TOO_SMALL)
            # A page planned again without a block may leave out another one: it is checked again.
            for pno in {pno for i in places.keys() & self.unplaced.keys() for pno in places[i] & settled.keys()}:
                items = [item for item in settled[pno].items if item[2].id not in self.unplaced]
                if len(items) < len(settled[pno].items):
                    settled[pno] = self.settle(pno, items)
                    check.append(pno)
        return settled

    def write_page(self, pno: int, s: _Settled, known: dict):
        page = self.doc[pno - 1]
        for _, _, b in _left_out(s):
            self.unplaced.setdefault(b.id, TOO_SMALL)
        pictures = _sign_pictures(page, s.erased, known)
        before = _characters(page) if pno in self.book.contents_pages else []
        links = page.get_links()  # erasing the text takes away the links over it
        _erase(page, s.redacted)
        _write_again(page, s.again)
        _put_back(page, before, s.erased)
        _remove_pictures(page, pictures)
        _remove_underlines(page, s.under)
        _put_back_links(page, links)
        _draw_underlines(page, s)
        for row, starts in s.dots:
            _write_dots(page, row, starts)
        _write_texts(page, s)


def _left_out(s: _Settled) -> list:
    """The items of a settled page that its plan has no place for."""
    placed = {id(part) for p in s.plans for part in (p.given, *p.joined)}
    return [item for item in s.items if id(item[0]) not in placed]


def _pieces(b: Block, translation: str, runs=()) -> list[tuple[str, list]]:
    """For each part, its piece of the translation and the styled ``runs`` in it; an item's marker goes before the
    first piece when its box has it."""
    out, at = [], 0
    for i, (part, piece) in enumerate(zip(b.parts, split_for_parts(translation, b.parts), strict=True)):
        inside, at = styles.of_piece(runs, translation, piece, at)
        if b.kind == "item" and i == 0 and part.marker_in_box:
            shift = len(b.marker) + 1
            piece = f"{b.marker} {piece}"
            inside = [replace(r, start=r.start + shift, end=r.end + shift) for r in inside]
        out.append((piece, inside))
    return out


def _places(plans) -> dict:
    """(css, box) each plan is written with."""
    places = {}
    for p in plans:
        css = _css(p.part, p.block, p.scale, p.align)
        if p.rooms:
            places[id(p)] = around.css_beside(css, p.part, p.rooms, p.scale), p.rect
            continue
        # Put the first line on the original baseline (fonts differ in how high they sit in their box).
        dy = p.part.ascent - _baseline_offset(css) if p.part.ascent else 0.0
        places[id(p)] = css, _fit(p.body, css, p.rect + (0, dy, 0, dy))[1]
    return places


def _underlined(page, plans) -> dict:
    """The underlines of the page under one-line texts that are written over (not over a picture)."""
    return _underlines(page, [p.part for p in plans if p.part.lines == 1 and p.part.fill is None])


def _ends(plans, places, under) -> dict:
    """Where the written lines end, for the plans whose dots or underline must reach that far."""
    return {id(p): _written(p.body, *places[id(p)]) for p in plans if p.part.leader or id(p.part) in under}


def _leader_boxes(part: Part, end) -> tuple:
    """(the dots written anew, the box redacted, the box erased) of an entry of contents."""
    row, start = part.leader, _dots_from(part, end)
    # A dot may have no width in the PDF: the last one is taken by the place it fills.
    redact = pymupdf.Rect(row.x0, row.baseline - 0.3 * row.size, row.dots[-1] + 0.2 * row.size,
                          row.baseline + 0.1 * row.size)
    erase = pymupdf.Rect(row.x0 - 1, row.baseline - row.size, row.dots[-1] + 0.2 * row.size,
                         row.baseline + 0.3 * row.size)
    return (row, _new_dots(part, start)), redact, erase


def _erased_line(box: pymupdf.Rect, part: Part, untouched) -> pymupdf.Rect:
    box = _to_line_end(box, part.size, untouched)
    if part.leader is not None and box.y0 < part.leader.baseline <= box.y1:  # the line of the dots
        box.x1 = min(box.x1, max(part.leader.x0 - 0.2, box.x0 + 1))
    return _clear_of(box + (0, INSET, 0, -INSET), untouched)


def _erasures(plans, ends, untouched) -> tuple[list, list, list, list]:
    """(erased boxes, redacted boxes, the block of each, rows of dots written anew) of the page's plans."""
    erased, redacted, owners, dots = [], [], [], []
    for p in plans:
        if p.part.fill is not None:  # pixels of a picture: covered, not erased
            continue
        if p.part.leader is not None:
            row, redact, erase = _leader_boxes(p.part, ends[id(p)])
            dots.append(row)
            redacted.append(redact)
            erased.append(erase)
            owners.append(p.block.id)
        for box in _boxes(p.part):  # line by line: a label the text wraps under stays
            box = _erased_line(box, p.part, untouched)
            redacted.append(box)
            erased.append(box + (0, -INSET, 0, INSET))
            owners.append(p.block.id)
    return erased, redacted, owners, dots


def _plain_moves(doc, page):
    """The page's content as one stream, its strings and numbers written in one way."""
    page.clean_contents(sanitize=False)
    xref = page.get_contents()[0]
    doc.update_stream(xref, _without_line_spacing(doc.xref_stream(xref)))


def _erase(page, redacted):
    for box in redacted:
        page.add_redact_annot(box, fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)


def _remove_pictures(page, pictures):
    """A picture with nothing else under it goes; over another picture (a page drawn as one), only its pixels do."""
    if not pictures:
        return
    for alone, rect in pictures:
        page.add_redact_annot(rect, fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE if all(a for a, _ in pictures)
                          else pymupdf.PDF_REDACT_IMAGE_PIXELS,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_NONE)


def _remove_underlines(page, under):
    if not under:
        return
    for rect, _ in under.values():
        page.add_redact_annot(rect + (-1, -0.3, 1, 0.3), fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, text=pymupdf.PDF_REDACT_TEXT_NONE,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED)


def _draw_underlines(page, s: _Settled):
    """The underlines again, as long as the translation."""
    for p in s.plans:
        if id(p.part) in s.under and s.ends[id(p)]:
            (rect, colour), x1 = s.under[id(p.part)], max(x for x, _ in s.ends[id(p)])
            page.draw_rect(pymupdf.Rect(rect.x0, rect.y0, x1, rect.y1), color=None, fill=colour, width=0)


def _write_texts(page, s: _Settled):
    for p in s.plans:
        css, box = s.places[id(p)]
        flowed = around.flow(p.body, css, p.rooms, _fonts, page.rect) if p.rooms else None
        if flowed:
            with pymupdf.open("pdf", flowed) as text:
                page.show_pdf_page(page.rect, text, 0)
            continue
        if p.part.fill is not None:
            fill = tuple(((p.part.fill >> sh) & 255) / 255 for sh in (16, 8, 0))
            for patch in _patch(p, box):
                page.draw_rect(patch, color=None, fill=fill, width=0)
        page.insert_htmlbox(box, p.body, css=css, scale_low=0, archive=_fonts)
