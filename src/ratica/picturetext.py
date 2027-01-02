"""Text drawn inside a picture of a digital book: the chapter and part titles many books set as one image
("Chapter 2 / Bishop against Knight" over a drawing, "Family 1 / Balanced Imbalances" over a rule).

Tesseract reads the picture. Each paragraph it finds on a plain background becomes a block of kind "picture",
translated like any other text, and the rewritten page writes the translation over the picture in place: a patch
of the picture's own background colour covers the original words, and the translation is set in their size,
weight and colour. A line on a busy background (a photograph, a drawing around the words) is left alone, since no
patch could hide it; so is every line of a paragraph with such a line.

The reflowed PDF and the EPUB keep the picture as it is (the kind is only in the page layout).
"""
import csv
import hashlib
import io
import json
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pymupdf

from . import notation, paths, textocr
from .docmodel import Block, Part

VERSION = 1  # of the cached readings
DPI = 300
MIN_AREA = 0.08  # of the page: smaller pictures are icons, signs and figurines
# A board is about square and not much larger than this share of its page; a title picture is wide, or a page.
BOARD_RATIO, BOARD_AREA = (0.75, 1.33), 0.5
MIN_CONF = 70  # Tesseract's mean confidence in the words of a line
MIN_WORD_CONF = 40  # … and in each of them
RING = 0.12  # line heights around a line that must be plain background (rules drawn near a title are not)
PLAIN = 0.8  # share of the ring's pixels close to the background colour: a rule near the words is not a busy
# background, a photograph or a drawing all around them is
CLEAN = 0.999  # share of the margin a patch covers that is background: no rule or drawing goes under it
SLACK = 0.15  # line heights: Tesseract's box may cut a letter's edge this short ("1" in "Family 1"); ink
# further away is something else
TOLERANCE = 48  # how close, per channel
SAMPLE = 3000  # characters of the book's text, to tell its language


@dataclass
class Line:
    words: list[str]
    box: tuple[int, int, int, int]  # pixels
    conf: float
    key: tuple  # Tesseract's block and paragraph


def _candidates(page) -> list[pymupdf.Rect]:
    area = abs(page.rect)
    found = []
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page.rect
        if r.is_empty or abs(r) < MIN_AREA * area:
            continue
        if BOARD_RATIO[0] <= r.width / r.height <= BOARD_RATIO[1] and abs(r) < BOARD_AREA * area:
            continue  # a diagram
        if not any(abs(r & f) > 0.5 * abs(r) for f in found):
            found.append(r)
    return found


def _read(exe, png: Path, lang: str) -> list[Line] | None:
    """The lines Tesseract reads in the picture; None when it failed (and the picture was not read)."""
    run = subprocess.run([str(exe), str(png), "stdout", "-l", lang, "--psm", "3", "tsv"], capture_output=True,
                         creationflags=textocr.NO_WINDOW)
    if run.returncode != 0:
        return None
    lines = _tsv_lines(run.stdout.decode("utf-8", "replace"))
    return [_line(key, words) for key, words in sorted(lines.items())]


def _tsv_lines(tsv: str) -> dict[tuple, list[dict]]:
    """The words of Tesseract's TSV, line by line: (block, paragraph, line) -> its words."""
    lines: dict[tuple, list[dict]] = {}
    for w in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if w.get("level") == "5" and (w.get("text") or "").strip():
            key = (int(w["block_num"]), int(w["par_num"]), int(w["line_num"]))
            lines.setdefault(key, []).append(w)
    return lines


def _line(key: tuple, words: list[dict]) -> Line:
    confs = [float(w["conf"]) for w in words]
    conf = sum(confs) / len(confs) if min(confs) >= MIN_WORD_CONF else 0.0
    texts = [w["text"].strip() for w in words]
    # A number in a big title font reads as a letter ("Family l"): "l" is no word on its own.
    texts = [("1" if t == "l" and len(texts) > 1 else t) for t in texts]
    return Line(texts, _words_box(words), conf, key[:2])


def _words_box(words: list[dict]) -> tuple[int, int, int, int]:
    x0 = min(int(w["left"]) for w in words)
    y0 = min(int(w["top"]) for w in words)
    x1 = max(int(w["left"]) + int(w["width"]) for w in words)
    y1 = max(int(w["top"]) + int(w["height"]) for w in words)
    return x0, y0, x1, y1


def _is_text(line: Line) -> bool:
    text = " ".join(line.words)
    letters = sum(c.isalpha() for c in text)
    return (line.conf >= MIN_CONF and letters >= 3 and letters >= 0.6 * len(text.replace(" ", ""))
            and any(sum(c.isalpha() for c in w) >= 3 for w in line.words)
            and "abcdefgh" not in text.lower() and not notation.is_notation_only(text))


def _plain(rgb: np.ndarray, box, pad: int):
    """The background colour around ``box`` when it is mostly one plain colour, else None."""
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = box
    X0, Y0, X1, Y1 = max(x0 - pad, 0), max(y0 - pad, 0), min(x1 + pad, w), min(y1 + pad, h)
    if X0 == x0 or Y0 == y0 or X1 == x1 or Y1 == y1:
        return None  # the words touch the picture's edge: whatever is beyond it is not ours to cover
    outer = rgb[Y0:Y1, X0:X1].reshape(-1, 3).astype(int)
    inner = np.zeros((Y1 - Y0, X1 - X0), bool)
    inner[y0 - Y0:y1 - Y0, x0 - X0:x1 - X0] = True
    ring = outer[~inner.reshape(-1)]
    bg = np.median(ring, axis=0)
    if (np.abs(ring - bg).max(axis=1) <= TOLERANCE).mean() < PLAIN:
        return None
    return bg


def _ink_box(rgb: np.ndarray, box, bg) -> tuple[int, int, int, int]:
    """``box`` grown over the ink of its letters that Tesseract's box cut off, on every side."""
    reach = max(2, round(SLACK * (box[3] - box[1])))
    # Only as far as the ink runs on without a break: a rule or a drawing close by stays out.
    for _ in range(2):  # a letter cut at the side may also run past the top or foot
        start = tuple(box)
        box = _grown_across(rgb, bg, start, start, reach)
        box = _grown_tall(rgb, bg, box, start, reach)
    return box


def _grown_across(rgb: np.ndarray, bg, box, start, reach: int) -> tuple[int, int, int, int]:
    """``box`` grown left and right over ink, ``reach`` pixels past ``start`` at most."""
    w = rgb.shape[1]
    x0, y0, x1, y1 = box
    while x0 > 0 and start[0] - x0 < reach and _inky(rgb, bg, y0, y1, x0 - 1, x0):
        x0 -= 1
    while x1 < w and x1 - start[2] < reach and _inky(rgb, bg, y0, y1, x1, x1 + 1):
        x1 += 1
    return x0, y0, x1, y1


def _grown_tall(rgb: np.ndarray, bg, box, start, reach: int) -> tuple[int, int, int, int]:
    """``box`` grown up and down over ink, ``reach`` pixels past ``start`` at most: across the picture turned on
    its side."""
    y0, x0, y1, x1 = _grown_across(rgb.swapaxes(0, 1), bg, (box[1], box[0], box[3], box[2]),
                                   (start[1], start[0], start[3], start[2]), reach)
    return x0, y0, x1, y1


def _inky(rgb: np.ndarray, bg, y_lo: int, y_hi: int, x_lo: int, x_hi: int) -> bool:
    return bool((np.abs(rgb[y_lo:y_hi, x_lo:x_hi].astype(int) - bg).max(axis=2) > TOLERANCE).any())


def _clean_pad(rgb: np.ndarray, box, bg, most: int) -> int | None:
    """The widest margin, up to ``most`` pixels, all around ``box`` that holds nothing but background: what a
    patch over the words may cover. None when not even a thin one does."""
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = box
    for pad in range(most, 1, -1):
        X0, Y0, X1, Y1 = max(x0 - pad, 0), max(y0 - pad, 0), min(x1 + pad, w), min(y1 + pad, h)
        other = np.abs(rgb[Y0:Y1, X0:X1].astype(int) - bg).max(axis=2) > TOLERANCE
        other[y0 - Y0:y1 - Y0, x0 - X0:x1 - X0] = False  # the words themselves
        ring = other.size - (y1 - y0) * (x1 - x0)
        if other.sum() <= (1 - CLEAN) * ring:
            return pad
    return None


def _free(rgb: np.ndarray, box, bg) -> tuple[int, int]:
    """How far the plain background reaches left and right of ``box``, over the letters' own rows (rules drawn
    above and below a title may come close)."""
    w = rgb.shape[1]
    plain = (np.abs(rgb[box[1]:box[3]].astype(int) - bg).max(axis=2) <= TOLERANCE).all(axis=0)
    left = box[0]
    while left > 0 and plain[left - 1]:
        left -= 1
    right = box[2]
    while right < w and plain[right]:
        right += 1
    return left, right


def _colour(rgb: np.ndarray, box, bg) -> int:
    """The text's colour (0xRRGGBB): its inkiest pixels."""
    x0, y0, x1, y1 = box
    pixels = rgb[y0:y1, x0:x1].reshape(-1, 3).astype(float)
    far = np.abs(pixels - bg).max(axis=1)
    ink = pixels[far >= far.max() * 0.8] if far.max() > 0 else pixels
    r, g, b = (int(round(v)) for v in np.median(ink, axis=0))
    return (r << 16) | (g << 8) | b


def _paragraphs(lines: list[Line], rgb: np.ndarray, clip: pymupdf.Rect, page_no: int,
                serif: bool, bold: bool) -> list[tuple[str, Part]]:
    """The text and part of each paragraph whose every line is text on a plain background."""
    groups: dict[tuple, list[Line]] = {}
    for line in lines:
        groups.setdefault(line.key, []).append(line)
    parts = []
    for group in groups.values():
        found = _paragraph(group, rgb, clip, page_no, serif, bold)
        if found:
            parts.append(found)
    return parts


def _paragraph(group: list[Line], rgb: np.ndarray, clip: pymupdf.Rect, page_no: int,
               serif: bool, bold: bool) -> tuple[str, Part] | None:
    group = [l for l in group if " ".join(l.words).strip()]
    if not group or not all(_is_text(l) for l in group):
        return None
    cleared = _cleared(group, rgb)
    if cleared is None:
        return None
    return _part(*cleared, rgb, clip, page_no, serif, bold)


def _cleared(group: list[Line], rgb: np.ndarray) -> tuple[list[Line], np.ndarray, list[int]] | None:
    """The lines with their boxes grown over their ink, the background colour and the margin of plain background
    around each line; None when a line has no such background, or no clean margin."""
    heights = [l.box[3] - l.box[1] for l in group]
    pad = max(3, round(RING * max(heights)))
    bg = _background(rgb, group, pad)
    if bg is None:
        return None
    inked = [_ink_box(rgb, l.box, bg) for l in group]
    pads = [_clean_pad(rgb, box, bg, pad) for box in inked]
    if any(p is None for p in pads):
        return None
    return [Line(l.words, box, l.conf, l.key) for l, box in zip(group, inked)], bg, pads


def _background(rgb: np.ndarray, group: list[Line], pad: int):
    """The plain colour around the lines (``_plain``); None if a line has none."""
    backgrounds = [_plain(rgb, l.box, pad) for l in group]
    if any(bg is None for bg in backgrounds):
        return None
    return np.median(np.array(backgrounds), axis=0)


def _part(group: list[Line], bg, pads: list[int], rgb: np.ndarray, clip: pymupdf.Rect, page_no: int,
          serif: bool, bold: bool) -> tuple[str, Part]:
    """The paragraph's text, and its part on the page (the picture's ``clip``)."""
    scale = 72 / DPI
    colour = _colour(rgb, group[0].box, bg)
    size, ascent = _size(group, scale)
    boxes = [(clip.x0 + l.box[0] * scale, clip.y0 + l.box[1] * scale,
              clip.x0 + l.box[2] * scale, clip.y0 + l.box[3] * scale) for l in group]
    rect = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
    room = _room(rgb, group, bg, rect, clip, scale)
    part = Part(page=page_no, rect=_rounded(rect), size=size, serif=serif, bold=bold,
                color=colour, chars=sum(len("".join(l.words)) for l in group), lines=len(group),
                ascent=round(ascent, 2), justified=False, centred=_centred(rect, clip, scale, rgb.shape[1]),
                boxes=[_rounded(b) for b in _patches(boxes, pads, scale)],
                fill=_packed(bg), room=_rounded(room))
    return " ".join(" ".join(l.words) for l in group), part


def _size(group: list[Line], scale: float) -> tuple[float, float]:
    """The size of the letters, and the ascent of the first line, in points."""
    # The ink box runs from the top of the tallest letter to the foot of the lowest: about 0.7 of the size
    # without descenders, 0.92 with.
    sizes, ascents = [], []
    for l in group:
        text = " ".join(l.words)
        deep = any(c in "gjpqy,;" for c in text)
        h = (l.box[3] - l.box[1]) * scale
        size = h / (0.92 if deep else 0.70)
        sizes.append(size)
        ascents.append(h - (0.22 * size if deep else 0))
    return round(float(np.median(sizes)), 2), ascents[0]


def _patches(boxes: list[tuple], pads: list[int], scale: float) -> list[tuple]:
    # The part's line boxes are the patches: each line with the margin of plain background around it.
    return [(b[0] - q * scale, b[1] - q * scale, b[2] + q * scale, b[3] + q * scale) for b, q in zip(boxes, pads)]


def _room(rgb: np.ndarray, group: list[Line], bg, rect: tuple, clip: pymupdf.Rect, scale: float) -> tuple:
    """How far the lines may grow left and right over the plain background, on the page."""
    spans = [_free(rgb, l.box, bg) for l in group]
    room_px = (max(s[0] for s in spans), min(s[1] for s in spans))
    return clip.x0 + room_px[0] * scale, rect[1], clip.x0 + room_px[1] * scale, rect[3]


def _centred(rect: tuple, clip: pymupdf.Rect, scale: float, width: int) -> bool:
    """Whether the paragraph stands in the middle of the picture, ``width`` pixels wide."""
    middle = (rect[0] + rect[2]) / 2 - clip.x0
    return abs(middle / scale - width / 2) < 0.03 * width and (rect[0] - clip.x0) / scale > 0.15 * width


def _rounded(values) -> tuple:
    return tuple(round(v, 2) for v in values)


def _packed(bg) -> int:
    """The background colour as 0xRRGGBB."""
    r, g, b = (int(round(v)) for v in bg)
    return (r << 16) | (g << 8) | b


def _typed(page) -> list[pymupdf.Rect]:
    """The boxes of the page's own visible text."""
    return [pymupdf.Rect(t["bbox"]) for t in page.get_texttrace() if t["type"] != 3 and t["opacity"] > 0
            and any(chr(c[0]).strip() for c in t["chars"])]


def _over_typed(part: Part, typed: list[pymupdf.Rect]) -> bool:
    """Is a line of ``part`` the page's own text, printed over the picture? The pictures are read from the page as
    it looks: that text is a block already, and would be translated and written a second time."""
    for b in part.boxes:
        box = pymupdf.Rect(b)
        middle = (box.y0 + box.y1) / 2
        covered = sum(max(0.0, min(t.x1, box.x1) - max(t.x0, box.x0)) for t in typed if t.y0 < middle < t.y1)
        if covered > 0.3 * box.width:
            return True
    return False


def _cache(key: str) -> Path:
    return paths.data_dir() / "picturetext" / f"{key}.json"


def find(doc, blocks: list[Block], skip_pages=frozenset(), source: str | None = None) -> list[Block]:
    """``blocks`` with the text read inside the pictures of ``doc`` (pages in ``skip_pages`` aside) in reading
    order among them. Just ``blocks`` when Tesseract is missing."""
    candidates = _all_candidates(doc, skip_pages)
    if not candidates:
        return list(blocks)
    exe = textocr.find_tesseract()
    installed = textocr.installed_languages(exe) if exe else set()
    if not installed:
        return list(blocks)
    if source is None:
        source = _book_language(blocks)
    lang = _reading_language(source, installed)
    serif, bold = _heading_style(blocks)

    # PyMuPDF is not thread-safe: the pictures are rendered one at a time, Tesseract reads them in parallel.
    mupdf = threading.Lock()
    read = _PictureReader(doc, exe, lang, serif, bold, mupdf)

    with ThreadPoolExecutor(4) as pool:
        found = [found for parts in pool.map(read, candidates) for found in parts]
    return _placed(doc, blocks, found)


def _all_candidates(doc, skip_pages) -> list[tuple[int, pymupdf.Rect]]:
    return [(pno, rect) for pno, page in enumerate(doc, start=1) if pno not in skip_pages
            for rect in _candidates(page)]


def _book_language(blocks: list[Block]) -> str:
    sample = " ".join(b.text for b in blocks if b.translatable)[:SAMPLE]
    from .detect import detect_language
    return detect_language(sample) or "en"


def _reading_language(source: str, installed: set[str]) -> str:
    """Tesseract's language for the book's: English, or the first one installed, when it has not that one."""
    lang = textocr.TESSERACT_LANGS.get(source, "eng")
    return lang if lang in installed else "eng" if "eng" in installed else sorted(installed)[0]


def _heading_style(blocks: list[Block]) -> tuple[bool, bool]:
    """Serif and bold, for the letters in the pictures."""
    # The weight of letters in a picture is hard to tell from their pixels: titles are set like the book's
    # headings, bold and serif when it has none.
    heads = [p for b in blocks if b.kind == "heading" for p in b.parts]
    serif = sum(p.serif for p in heads) * 2 >= len(heads) if heads else True
    bold = sum(p.bold for p in heads) * 2 >= len(heads) if heads else True
    return serif, bold


@dataclass
class _PictureReader:
    """Reads one picture, (page number, rect), into its paragraphs; called on several threads at once."""
    doc: object
    exe: object
    lang: str
    serif: bool
    bold: bool
    mupdf: threading.Lock  # held while PyMuPDF renders

    def __call__(self, item) -> list[tuple[str, Part]]:
        pno, rect = item
        with self.mupdf:
            pix = self.doc[pno - 1].get_pixmap(dpi=DPI, clip=rect, colorspace=pymupdf.csRGB, alpha=False)
            samples, png_bytes = pix.samples, pix.tobytes("png")
        rgb = np.frombuffer(samples, np.uint8).reshape(pix.height, pix.width, 3)
        key = hashlib.sha1(samples + f"|{self.lang}|{VERSION}|{DPI}".encode()).hexdigest()[:20]
        lines = self._lines(_cache(key), png_bytes)
        if lines is None:  # not read: read it again the next time, rather than keep it as a picture of no text
            return []
        return _paragraphs(lines, rgb, rect, pno, self.serif, self.bold)

    def _lines(self, cached: Path, png_bytes: bytes) -> list[Line] | None:
        """The lines Tesseract reads in the picture, kept in ``cached``; None when it failed."""
        try:
            return [Line(l["words"], tuple(l["box"]), l["conf"], tuple(l["key"]))
                    for l in json.loads(cached.read_text(encoding="utf-8"))]
        except (OSError, ValueError):  # not read yet, or left half written
            pass
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "picture.png"
            png.write_bytes(png_bytes)
            lines = _read(self.exe, png, self.lang)
        if lines is not None:
            cached.parent.mkdir(parents=True, exist_ok=True)
            part = cached.with_suffix(f".{threading.get_ident()}.part")
            part.write_text(json.dumps([l.__dict__ for l in lines]), encoding="utf-8")
            try:
                part.replace(cached)
            except OSError:  # Windows: another thread is reading its copy of the same picture's lines
                part.unlink(missing_ok=True)
        return lines


def _placed(doc, blocks: list[Block], found: list[tuple[str, Part]]) -> list[Block]:
    """``blocks`` with a block for each paragraph found, unless it is the page's own text printed over the
    picture."""
    out = list(blocks)
    typed: dict[int, list[pymupdf.Rect]] = {}
    for k, (text, part) in enumerate(sorted(found, key=lambda t: (t[1].page, t[1].rect[1], t[1].rect[0]))):
        if part.page not in typed:
            typed[part.page] = _typed(doc[part.page - 1])
        if _over_typed(part, typed[part.page]):
            continue
        block = Block(id=f"t{part.page:05d}i{k}", kind="picture", text=text, page=part.page, parts=[part])
        out.insert(_place_of(out, part), block)
    return out


def _place_of(out: list[Block], part: Part) -> int:
    # After the picture's own place: the page's blocks above it, the rest after.
    return next((i for i, b in enumerate(out) if b.page > part.page or (
        b.page == part.page and b.parts and b.parts[0].rect[1] > part.rect[1])), len(out))
