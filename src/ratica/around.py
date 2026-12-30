"""Text that runs around a picture: a photo set into the paragraph, with lines beside it and lines below.

The translation used to be written in one box over all of the paragraph's lines, across the photo. Here the box is cut
into the bands the picture leaves free, and the text flows from one to the next."""
import html
import io
import re
import statistics

import pymupdf

AIR = 4.0  # points kept free between the text and a picture
MIN_BAND = 5.5  # a band narrower than this many letters' height holds no text
SCALES = [1 - 0.03 * i for i in range(17)]


def pictures_on(page) -> list[pymupdf.Rect]:
    """The pictures set into the page; one that covers most of it is its background."""
    found = [pymupdf.Rect(i["bbox"]) & page.rect for i in page.get_image_info()]
    return [r for r in found if r.width > 20 and r.height > 20 and r.get_area() < 0.6 * page.rect.get_area()]


def beside(part, rect: pymupdf.Rect, pictures: list[pymupdf.Rect]) -> list[pymupdf.Rect]:
    """The pictures ``rect`` covers and the book's own lines keep clear of (a watermark lies under them)."""
    own = [pymupdf.Rect(b) for b in part.boxes] or [pymupdf.Rect(part.rect)]

    def crossed(a, b, share):
        c = a & b
        return not c.is_empty and c.width > 3 and c.height > share * min(a.height, b.height)

    return [p for p in pictures if crossed(p, rect, 0.0) and (p & rect).height > 0.4 * part.size
            and not any(crossed(b, p, 0.3) for b in own)]


def bands(rect: pymupdf.Rect, pictures: list[pymupdf.Rect], size: float, line: float) -> list[pymupdf.Rect]:
    """``rect`` cut at the edges of the pictures: in each band, the widest room beside them."""
    holes = [p + (-AIR, -AIR / 2, AIR, AIR) for p in pictures]
    cuts = sorted({rect.y0, rect.y1, *(y for h in holes for y in (h.y0, h.y1) if rect.y0 < y < rect.y1)})
    out: list[pymupdf.Rect] = []
    for y0, y1 in zip(cuts, cuts[1:]):
        x0, x1 = _widest_room(rect, [h for h in holes if h.y0 < y1 - 0.01 and h.y1 > y0 + 0.01])
        if x1 - x0 < MIN_BAND * size:
            continue
        if out and max(abs(out[-1].x0 - x0), abs(out[-1].x1 - x1), abs(out[-1].y1 - y0)) < 0.5:
            out[-1].y1 = y1
        else:
            out.append(pymupdf.Rect(x0, y0, x1, y1))
    return [b for b in out if b.height >= 0.95 * line]


def _widest_room(rect: pymupdf.Rect, holes: list[pymupdf.Rect]) -> tuple[float, float]:
    x, free = rect.x0, []
    for h in sorted(holes, key=lambda h: h.x0):
        free.append((x, h.x0))
        x = max(x, h.x1)
    return max([*free, (x, rect.x1)], key=lambda f: f[1] - f[0])


def line_step(part) -> float:
    """The spacing of the lines, whatever gap a picture between two of them makes."""
    ys = sorted({round(b[1], 1) for b in part.boxes})
    steps = [b - a for a, b in zip(ys, ys[1:]) if b - a > 0.7 * part.size]
    return min(max(statistics.median(steps) if steps else 1.2 * part.size, 1.05 * part.size), 1.6 * part.size)


def css_beside(css: str, part, rooms, scale: float) -> str:
    """The style of a text that flows through ``rooms``."""
    css = "body { margin: 0; padding: 0; } " + css
    css = re.sub(r"line-height: [\d.]+px", f"line-height: {line_step(part) * scale:.2f}px", css)
    if rooms and rooms[0].x0 > part.rect[0] + 1:  # what looked like an indent was the picture's width
        css = re.sub(r"text-indent: [-\d.]+px", "text-indent: 0px", css)
    if rooms and min(r.width for r in rooms) < 16 * part.size:
        css = css.replace("text-align: justify", "text-align: left")
    return css


def flow(body: str, css: str, rooms: list[pymupdf.Rect], archive, page_rect: pymupdf.Rect) -> bytes | None:
    """A page with the text run through ``rooms``; None when it does not fit in them."""
    story = pymupdf.Story(html=body, user_css=css, archive=archive)
    out = io.BytesIO()
    writer = pymupdf.DocumentWriter(out)
    device = writer.begin_page(page_rect)
    more = 1
    for room in rooms:
        more, _ = story.place(room)
        story.draw(device)
        if not more:
            break
    writer.end_page()
    writer.close()
    if more:
        return None
    want = len("".join(html.unescape(re.sub(r"<[^>]+>", "", body)).split()))
    with pymupdf.open("pdf", out.getvalue()) as doc:
        got = len("".join(doc[0].get_text().split()))
    return out.getvalue() if got >= 0.98 * want else None


def fit(body: str, css_for, part, rects: list[pymupdf.Rect], pictures, archive,
        page_rect: pymupdf.Rect) -> tuple[float, list[pymupdf.Rect]]:
    """The largest scale at which the text fits around the pictures, in the first of ``rects`` that takes it."""
    for scale in SCALES:
        for rect in rects:
            rooms = bands(rect, pictures, part.size, line_step(part) * scale)
            if rooms and flow(body, css_beside(css_for(scale), part, rooms, scale), rooms, archive, page_rect):
                return scale, rooms
    return 0.0, []


def own_lines(part) -> list[pymupdf.Rect]:
    """The part's lines as places for text: runs of whole lines as one, for a paragraph with other text between its
    lines, whose box is not all its own."""
    runs: list[pymupdf.Rect] = []
    for b in (pymupdf.Rect(b) for b in part.boxes):
        last = runs[-1] if runs else None
        if last and abs(last.x0 - b.x0) < 4 and b.x1 <= last.x1 + 4 and -2 < b.y0 - last.y1 < 0.7 * part.size:
            last.y1 = b.y1
        elif last and abs(last.y0 - b.y0) < 2 and abs(last.y1 - b.y1) < 2 and 0 <= b.x0 - last.x1 < part.size:
            last.x1 = b.x1
        else:
            runs.append(b)
    return [r + (0, 0, 1, 1) for r in runs if r.width > MIN_BAND * part.size]


def fit_lines(body: str, css_for, part, archive, page_rect: pymupdf.Rect,
              floor: float) -> tuple[float, list[pymupdf.Rect]]:
    """The largest scale at which the text fits in the part's own lines."""
    rooms = own_lines(part)
    for scale in SCALES:
        if scale < floor or not rooms:
            break
        if flow(body, css_beside(css_for(scale), part, rooms, scale), rooms, archive, page_rect):
            return scale, rooms
    return 0.0, []
