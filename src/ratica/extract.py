"""Read a text-based PDF into a Book: headings, paragraphs, list items, code, formulas and images,
in reading order.

Running headers, footers and page numbers are dropped. Monospaced text becomes a code block,
text set in math/symbol fonts becomes a formula and a board set in a chess diagram font becomes a
diagram; none of them is translated. Figurines and evaluation signs of chess fonts are read as Unicode
(see ``chessfonts``). Every block
remembers where it sits on the page and how it looks, so the translation can be written back
into the original layout.
"""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import cache, partial
from itertools import pairwise
from pathlib import Path
from statistics import median

import pymupdf

from . import (chessfonts, contents, frames, glyph_images, layers, notation, pictures, picturetext, positions, retyped, scanned,
               scores, sideways, styles)
from . import textocr, titles
from .docmodel import LABEL, Block, Book, Part

MARGIN = 0.08  # top/bottom share of the page where running headers and footers live
HEADING_RATIO = 1.3  # font size relative to body text that makes a heading
MIN_IMAGE = 24  # points; smaller images are icons or decoration
FORMULA_SHARE = 0.3  # a block with this share of math-font characters is a formula
# PyMuPDF span flags
ITALIC, SERIF, MONO, BOLD = 2, 4, 8, 16
# Not the text fonts of the same families (Euclid, STIX Two Text).
MATH_FONT = re.compile(r"symbol|math|cmsy|cmmi|cmex|msam|msbm|mt ?extra|euclid ?(?:extra|fraktur)|"
                       r"stix ?(?:size|nonuni|variant|integral)|mathpi|mtsy|mtmi|wasy", re.I)
# Control codes, private-use code points and replacement characters: glyphs a font maps to no real character.
UNMAPPED = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f-�]")
# Latin-1 characters that math fonts commonly (mis)map their "=" and parentheses to.
MISENCODED_MATH = re.compile("[¼½¾ðÞþÐ]")
SCRIPT_RATIO = 0.8  # a span this much smaller than its line, on a shifted baseline, is a sub- or superscript
FORMULA_SCRIPTS = 2  # short blocks with this many sub/superscripts are formulas
FORMULA_MAX_CHARS = 300
FRAGMENT_MAX_CHARS = 60  # short pieces right above/below a formula (numerators, denominators) belong to it
DIAGRAM_SHARE = 0.5  # a block with this share of characters in chess diagram fonts is a diagram


SANS_NAME = re.compile(r"sans|arial|helvet|avenir|frutiger|myriad|calibri|verdana|tahoma|segoe|roboto|lato|"
                       r"inter\b|open ?sans|futura|gill|univers|franklin|trebuchet|dejavu ?sans|source ?sans|"
                       r"fira|ubuntu|montserrat|poppins|ibm ?plex ?sans|gothic|aptos|corbel|candara|bahnschrift|grandview|"
                       r"seaford|tenorite|nunito|raleway|source ?han ?sans|noto ?sans|manrope|work ?sans", re.I)
SERIF_NAME = re.compile(r"serif|times|roman|garamond|georgia|minion|palatino|caslon|cambria|baskerville|bodoni|"
                        r"book ?antiqua|century|charter|charis|utopia|libertin|lucida ?bright|cmr\d|lmroman|"
                        r"nimbus ?rom|stix|sabon|plantin|janson|bembo|constantia", re.I)
BOLD_NAME = re.compile(r"bold|black|heavy|semibold|demi|extrabold|ultra|\.B$|\.BI$", re.I)
ITALIC_NAME = re.compile(r"italic|oblique|\.I$|\.BI$", re.I)
SUBSET = re.compile(r"^[A-Z]{6}\+")  # "ABCDEF+" marks an embedded subset of a font


def _base_name(font: str) -> str:
    return SUBSET.sub("", font)


def _shape(font: str, shapes: dict | None):
    """(serif, bold) measured from the glyphs, for fonts whose name is meaningless ("AdvOT3b30f6db")."""
    if not shapes:
        return None
    name = _base_name(font)
    return shapes.get(name) or shapes.get(re.sub(r"\+\d+$", "", name))  # "+20": an extra encoding of a font


def looks_serif(font: str, flags: int, shapes: dict | None = None) -> bool:
    """PDF serif flags are often wrong; the font's name, then its glyph shapes, are better hints."""
    name = _base_name(font)
    if SANS_NAME.search(name):
        return False
    if SERIF_NAME.search(name):
        return True
    shape = _shape(font, shapes)
    return shape[0] if shape else bool(flags & SERIF)


def looks_bold(font: str, flags: int, shapes: dict | None = None) -> bool:
    shape = _shape(font, shapes)
    return bool(BOLD_NAME.search(_base_name(font))) or bool(flags & BOLD) or bool(shape and shape[1])


def looks_italic(font: str, flags: int) -> bool:
    return bool(ITALIC_NAME.search(_base_name(font))) or bool(flags & ITALIC)


SERIF_FOOT = 1.3  # a stem this much wider at its foot than in its middle ends in a serif
BOLD_STEM = 0.15  # stem width relative to the letter's height, above which a font is bold


def _glyph_shape(buffer: bytes):
    """(serif, bold) from how an "l", "I" or "i" of the font is drawn, or None if it has none of them."""
    try:
        font = pymupdf.Font(fontbuffer=buffer)
    except (RuntimeError, ValueError):
        return None
    for ch in "lIi":
        if not font.has_glyph(ord(ch)):
            continue
        doc = pymupdf.open()
        page = doc.new_page(width=200, height=200)
        try:
            page.insert_font(fontname="F", fontbuffer=buffer)
            page.insert_text((50, 150), ch, fontname="F", fontsize=120)
        except (RuntimeError, ValueError):
            return None
        shape = _stem_shape(page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY))
        if shape:
            return shape
    return None


def _stem_shape(pix):
    """(serif, bold) of the "l" drawn in ``pix``: a foot wider than the stem is a serif, a thick stem bold. Ink
    is what is darker than halfway between the paper and the darkest pixel, so a gray running head counts."""
    darkest, paper = min(pix.samples), max(pix.samples)
    if paper - darkest < 64:
        return None
    widths = _ink_widths(pix, (darkest + paper) // 2)
    rows = [y for y, w in enumerate(widths) if w]
    if len(rows) < 20:
        return None
    top, bottom = rows[0], rows[-1]
    middle = widths[top + (bottom - top) * 6 // 10]
    if not middle:
        return None
    return widths[bottom - 2] >= SERIF_FOOT * middle, middle / (bottom - top) >= BOLD_STEM


def _ink_widths(pix, cut: int) -> list[int]:
    """For each row of ``pix``, the width from its first pixel darker than ``cut`` to its last (0 for none)."""
    widths = []
    for y in range(pix.height):
        row = pix.samples[y * pix.stride: y * pix.stride + pix.width]
        ink = [x for x, v in enumerate(row) if v < cut]
        widths.append(ink[-1] - ink[0] + 1 if ink else 0)
    return widths


TYPE3_DPI = 900  # an "l" of a text size is then some 100 pixels high
TYPE3_TRIES = 3  # pages to look at for a font's "l"


def type3_shapes(doc, page_dicts) -> dict[str, tuple[bool, bool]]:
    """(serif, bold) for the Type3 fonts of ``doc``, which have no font file to draw an "l" with: the "l" is
    cut out of a page where the font sets one (LeMoir sets its main line in a bold Type3 font, its text in a
    regular one, and names neither)."""
    pages = _type3_pages(page_dicts)
    shapes = {}
    for pno in sorted({p for on in pages.values() for p in on}):
        wanted = {f for f, on in pages.items() if pno in on and f not in shapes}
        if wanted:
            _cut_type3_shapes(doc[pno], wanted, shapes)
    return _shapes_beside(page_dicts, shapes)


def _page_lines(content):
    """The lines of a ``page.get_text("dict")`` (or "rawdict"), block by block."""
    return (l for b in content["blocks"] for l in b.get("lines", []))


def _page_spans(content):
    return (sp for l in _page_lines(content) for sp in l["spans"])


def _type3_pages(page_dicts) -> dict[str, list[int]]:
    """The first pages (0-based, at most ``TYPE3_TRIES``) on which each Type3 font sets an "l" or an "I"."""
    pages: dict[str, list[int]] = {}
    for pno, d in enumerate(page_dicts):
        for sp in _page_spans(d):
            font = sp["font"]
            if font.startswith("Type3") and ("l" in sp["text"] or "I" in sp["text"]):
                on = pages.setdefault(font, [])
                if len(on) < TYPE3_TRIES and pno not in on:
                    on.append(pno)
    return pages


def _cut_type3_shapes(page, wanted: set[str], shapes: dict) -> None:
    """Add to ``shapes`` the shape of each ``wanted`` font that ``page`` draws an "l" or an "I" of."""
    for sp in _page_spans(page.get_text("rawdict")):
        if sp["font"] in wanted and sp["font"] not in shapes:
            shape = _type3_letter_shape(page, sp)
            if shape:
                shapes[sp["font"]] = shape


def _type3_letter_shape(page, sp):
    """The shape of the first "l" or "I" of the span that has one, cut out of the page."""
    for c in sp["chars"]:
        if c["c"] in "lI":
            pix = page.get_pixmap(clip=pymupdf.Rect(c["bbox"]), dpi=TYPE3_DPI, colorspace=pymupdf.csGRAY)
            shape = _stem_shape(pix)
            if shape:
                return shape
    return None


def _shapes_beside(page_dicts, shapes: dict) -> dict:
    """``shapes`` and a shape for each Type3 font with no "l" of its own. Such a font sets a few glyphs inside
    another font's text: ligatures ("Th" of "Chapter Three", "fi") or piece letters. It takes the shape of the
    font it sits beside most often."""
    shapes = dict(shapes)
    beside: dict[str, Counter] = {}
    for d in page_dicts:
        for l in _page_lines(d):
            _count_neighbours(l["spans"], shapes, beside)
    for font, near in beside.items():
        shapes[font] = shapes[near.most_common(1)[0][0]]
    return shapes


def _count_neighbours(spans, shapes: dict, beside: dict[str, Counter]) -> None:
    """Count in ``beside`` the characters of the fonts with a shape next to each Type3 font without one."""
    for i, sp in enumerate(spans):
        if not sp["font"].startswith("Type3") or sp["font"] in shapes:
            continue
        for j in (i - 1, i + 1):
            if 0 <= j < len(spans) and spans[j]["font"] in shapes:
                beside.setdefault(sp["font"], Counter())[spans[j]["font"]] += len(spans[j]["text"])


def font_shapes(doc) -> dict[str, tuple[bool, bool]]:
    """(serif, bold) for every embedded font of ``doc``, judged by the shape of its letters."""
    shapes, seen = {}, set()
    for pno in range(len(doc)):
        for xref, _, _, basefont, *_ in doc.get_page_fonts(pno):
            name = _base_name(basefont)
            if name in seen:
                continue
            seen.add(name)
            try:
                buffer = doc.extract_font(xref)[3]
            except (RuntimeError, ValueError):
                continue
            shape = _glyph_shape(buffer) if buffer else None
            if shape:
                shapes[name] = shape
    return shapes


def has_unmapped_chars(text: str) -> bool:
    """True when the PDF's font maps glyphs to no real character: re-typesetting it would show boxes."""
    return bool(UNMAPPED.search(text))


def _is_mono(span) -> bool:
    name = span["font"].lower()
    return bool(span["flags"] & MONO) or "cour" in name or bool(re.search("mono(?!type)", name))  # Monotype Corsiva


WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")
BROKEN = re.compile(r"(\S*)-$")


def _drawn_by_annotations(page) -> list[tuple[pymupdf.Rect, str]]:
    """The text the page's annotations and form fields draw over it ("Registrado a: …" in a field at the foot of
    each page), with their boxes."""
    if not page.first_annot and not page.first_widget:
        return []
    drawn = [(a.rect, a.get_text()) for a in page.annots()]
    drawn += [(w.rect, str(w.field_value or "")) for w in page.widgets()]
    return [(pymupdf.Rect(r), " ".join(t.split())) for r, t in drawn if t.strip()]


def drop_annotation_text(page, content: dict) -> None:
    """Take out of ``content`` (a ``page.get_text("dict")``) the lines an annotation or a form field draws: they
    are not in the page's text, so nothing can erase them, and their translation would be written over them. They
    stay as they are, as text the translation keeps clear of."""
    drawn = _drawn_by_annotations(page)
    if not drawn:
        return
    for b in content["blocks"]:
        if b["type"] == 0:
            b["lines"] = [line for line in b["lines"] if not _by_annotation(line, drawn)]
    content["blocks"] = [b for b in content["blocks"] if b["type"] != 0 or b["lines"]]


def _by_annotation(line: dict, drawn: list[tuple[pymupdf.Rect, str]]) -> bool:
    """The line is text that one of the ``drawn`` annotations draws over the page."""
    text = " ".join("".join(s["text"] for s in line["spans"]).split())
    x0, y0, x1, y1 = line["bbox"]
    middle = pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)
    return bool(text) and any(middle in r + (-2, -2, 2, 2) and text in t for r, t in drawn)


def book_words(page_dicts) -> Counter:
    """How often the book writes each word (in lower case): compounds with their hyphen ("pawn-up"), and each
    of their pieces as a word too ("self" of "self-confidence"). A word broken at the end of a line counts in
    neither of its pieces."""
    words = Counter()
    for content in page_dicts:
        for b in content["blocks"]:
            _count_words(b, words)
    return words


def _count_words(block: dict, words: Counter) -> None:
    """Count in ``words`` the words of the block's lines."""
    broken = False
    for line in block.get("lines", []):
        found, broken = _whole_words("".join(s["text"] for s in line["spans"]).strip(), broken)
        words.update(w.lower() for w in found)
        words.update(p.lower() for w in found if "-" in w for p in w.split("-"))


def _whole_words(text: str, broken: bool) -> tuple[list[str], bool]:
    """The words of a line but the rest of the one the line above broke (``broken``) and the one it breaks
    itself, and whether it breaks one."""
    found = WORD.findall(text)
    if broken and found and text.startswith(found[0]):
        found = found[1:]
    broken = text.endswith("-") and bool(found) and text[:-1].endswith(found[-1])
    return (found[:-1] if broken else found), broken


def _keeps_hyphen(left: str, right: str, words: Counter | None) -> bool:
    """Whether the hyphen at the end of ``left`` belongs to the text ("c4-pawn", "b2-b3", "h-pawn", "pawn-up")
    rather than to a word broken in two ("posi-tion"). Moves, squares and files keep it: a word is never broken
    after a digit, a symbol or a single letter. For the rest the book's own words decide: the hyphen stays
    when the book writes the word with it, or both pieces are words of the book and the whole is not."""
    a = (BROKEN.search(left).group(1) if BROKEN.search(left) else "").lstrip("‘“\"'([")
    b = re.match(r"\S*", right).group(0)
    b = re.sub(r"[^\w]+$", "", b)
    if not a or not b or not a.isalpha() or len(a) == 1 or not b.isalpha():
        return bool(a)
    if words is None:
        return False
    return _book_keeps_hyphen(a.lower(), b.lower(), words)


def _book_keeps_hyphen(a: str, b: str, words: Counter) -> bool:
    """The book's own words decide whether the hyphen between the words ``a`` and ``b`` stays."""
    if words[f"{a}-{b}"] > words[a + b]:
        return True
    if words[a + b]:
        return False
    # An adverb is a whole word ("properly-educated"); a broken word rarely ends in "ly" ("ear-ly").
    return (words[a] > 0 and words[b] > 0) or (len(a) > 4 and a.endswith("ly") and words[b] > 0)


CASTLING_BROKEN = re.compile(r"(?<!\S)(?:\d+\.(?:\.\.)?)?[O0](?:[-–—−][O0])?[-–—−]$")  # "12.0-0-" ends a line …
CASTLING_REST = re.compile(r"[O0](?:[-–—−][O0])?(?![\w–—−-])")  # … and the "0" or "0-0" that ends it on the next


FIGURINES = "♔♕♖♗♘♙♚♛♜♝♞♟"


def _capital_after_hyphen(left: str, right: str) -> bool:
    """``right`` starts with a capital or a figurine after the hyphen that ends a word of ``left``."""
    return (len(left) > 1 and not left[-2].isspace() and bool(right)
            and (right[0].isupper() or right[0] in FIGURINES))


def _hyphen_before_capital(left: str, right: str) -> bool:
    """The hyphen belongs before a capital or a figurine ("Caro-Kann", "Le,Q-Bortnyk,O", "Nd1-Ne3"), unless both
    pieces are capitals: a heading broken in the middle of a word ("INTRO-DUCTION")."""
    if not _capital_after_hyphen(left, right):
        return False
    a, b = BROKEN.search(left).group(1), re.match(r"\S*", right).group(0)
    return not (a.isalpha() and a.isupper() and b.isalpha() and b.isupper())


def join_broken(left: str, right: str, words: Counter | None = None) -> str:
    """``left``, which ends in "-", and the text that continues it on the next line."""
    if _hyphen_before_capital(left, right) or _keeps_hyphen(left, right, words):
        return left + right
    return left[:-1] + right


def _join_lines(lines: list[str], words: Counter | None = None) -> str:
    text = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        line = " ".join(line.split())  # runs of blanks used for positioning become one space
        if CASTLING_BROKEN.search(text) and CASTLING_REST.match(line):
            text += line
        elif text.endswith("-") and (line[:1].islower() or _capital_after_hyphen(text, line)):
            text = join_broken(text, line, words)  # a word hyphenated at the line end, or a compound
        else:
            text = f"{text} {line}" if text else line
    return text


# A word the PDF's text layer splits in two ("Lon don", "ap proach", "Cam eron", "pie zas"): the model read the
# halves as two words. Two neighbours are one word when the book writes them together at least twice, one half is
# rare on its own and neither is a common word of its own ("to ward", "a long", "may be", "of ten"). Only words in
# the Latin script: Persian writes some words in two pieces on purpose.
SPLIT_PAIR = re.compile(r"(?=(?<![\w'’-])([A-Za-zÀ-ÖØ-öø-ÿ]+) ([A-Za-zÀ-ÖØ-öø-ÿ]+)(?![\w'’-]))")
SPLIT_WHOLE, SPLIT_RARE = 2, 2
SPLIT_COMMON = frozenset("""a an the to of in on at by as is it its be may so no not or and but if for with from out up
over under back ten long way one time more less how ever where what when every my your our him her them there here
after before can any some all into onto off own per via am are was were has had do did does go his she he we you they
this that these those then than too very well also just only even still yet once al de el la lo los las en con por
para sin se si sí un una del que y o e u le les du des et au ne il est ce ces mon ton son ma ta sa sur pas plus der
die das und ist im zu den dem ein eine mit von auf nicht sich auch es""".split())


def _one_word(a: str, b: str, words: Counter) -> bool:
    low_a, low_b = a.lower(), b.lower()
    if low_a in SPLIT_COMMON or low_b in SPLIT_COMMON or (b[:1].isupper() and not a.isupper()):
        return False  # a capital after a small letter starts a word of its own
    whole = words[low_a + low_b]
    return (whole >= SPLIT_WHOLE and min(words[low_a], words[low_b]) <= SPLIT_RARE
            and whole > words[low_a] + words[low_b] - SPLIT_RARE)


def rejoin_split_words(text: str, words: Counter) -> str:
    """``text`` with the words its PDF split in two made whole again."""
    cuts = [m.start(2) - 1 for m in SPLIT_PAIR.finditer(text) if _one_word(m.group(1), m.group(2), words)]
    for cut in reversed(cuts):
        text = text[:cut] + text[cut + 1:]
    return text


def _rejoin_split_words(blocks: list[Block], words: Counter) -> None:
    for b in blocks:
        if b.translatable and b.kind in ("paragraph", "heading", "item"):
            b.text = rejoin_split_words(b.text, words)


def _find_runs(blocks: list[Block]) -> None:
    """The styled runs of the texts to translate, now that these are final."""
    for b in blocks:
        if b.translatable:
            b.runs = styles.runs_of(b)
        for p in b.parts:
            p.pieces = []


BULLETS = "•◦▪‣∙*–■□●○◆►-"
DASHES = "–-"
ITEM = re.compile(r"^\s*([•◦▪‣∙*–■□●○◆►-]|[a-z]\.|\d{1,2}\s?\.)\s+")


DOT_SIZE = (1.5, 8.0)  # points: a list marker drawn as a filled shape ("■", "●") is this big
DOT_GAP = 1.5  # font sizes: at most this far before the line it marks


def drawn_dots(page) -> list[pymupdf.Rect]:
    """Small filled shapes, roughly as wide as high: list markers some books draw instead of typing them."""
    low, high = DOT_SIZE
    return [d["rect"] for d in page.get_drawings() if d.get("fill") is not None
            and low <= d["rect"].width <= high and low <= d["rect"].height <= high
            and 0.5 <= d["rect"].width / d["rect"].height <= 2]


def _dot_before(line: dict, dots) -> bool:
    x0, y0, _, y1 = line["bbox"]
    size = line["spans"][0]["size"] if line["spans"] else 10.0
    return any(d.x1 <= x0 and x0 - d.x1 < DOT_GAP * size and y0 < (d.y0 + d.y1) / 2 < y1 for d in dots)


def _split_items(lines: list[dict], dots=()):
    """Split a block's lines into (marker, lines) segments at bullet or enumerator line starts, or at a marker
    drawn as a shape before the line (``dots``; Manual de finales draws "■" as a filled square).

    A marker drawn as a span of its own, or as a shape, is left out of the item's spans, so the item's box
    starts at its text and the original marker stays on the page untouched."""
    segments = [["", []]]
    for i, line in enumerate(lines):
        item = _item_start(lines, i, dots)
        if item is not None:
            segments.append(item)
        else:
            segments[-1][1].append(line)
    return [(marker, seg) for marker, seg in segments if any(l["text"].strip() for l in seg)]


def _item_start(lines: list[dict], i: int, dots) -> list | None:
    """[marker, [line]] when line ``i`` starts a list item, else None."""
    line = lines[i]
    if dots and not ITEM.match(line["text"]) and _dot_before(line, dots):
        return ["•", [{**line, "own_marker": True}]]
    m = _item_marker(lines, i)
    return _marked_item(line, m) if m else None


def _item_marker(lines: list[dict], i: int):
    """The match of the marker that starts line ``i`` as a list item, or None."""
    m = ITEM.match(lines[i]["text"])
    # "36. place" right after a line that did not end its sentence is a wrapped line, not item 36; so is a dash
    # ("… for a bad bishop / – this is, psychologically, …"), unless the block already lists with that dash.
    open_sentence = i and not re.search(r"[.:!?)]\s*$", lines[i - 1]["text"])
    listed = {e.group(1) for l in lines[:i] if (e := ITEM.match(l["text"]))}
    if m and open_sentence and (m.group(1)[0].isdigit() or (m.group(1) in DASHES and m.group(1) not in listed)):
        return None
    return m


def _marked_item(line: dict, m) -> list:
    """[marker, [line]]: the line of an item without its marker."""
    marker = m.group(1).replace(" ", "")
    spans = line["spans"]
    own = len(spans) > 1 and spans[0]["text"].strip() == marker
    # Without its marker the line starts at its text: the first line's indent is measured from there, or
    # the translation is written over the marker ("24. ♘f3 d4!" in Kalinichenko's Fischer).
    bbox = (spans[1]["bbox"][0], *line["bbox"][1:]) if own else line["bbox"]
    return [marker, [{**line, "text": line["text"][m.end():], "spans": spans[1:] if own else spans,
                      "bbox": bbox, "own_marker": own}]]


def _split_disjoint(lines: list[dict]) -> list[list[dict]]:
    """Lines that do not overlap side to side (a number at the right edge, a label at the left) are not
    one paragraph."""
    groups = [[lines[0]]] if lines else []
    for prev, line in zip(lines, lines[1:]):
        if line["bbox"][0] > prev["bbox"][2] or line["bbox"][2] < prev["bbox"][0]:
            groups.append([])
        groups[-1].append(line)
    return groups


def _split_indents(lines: list[dict]) -> list[list[dict]]:
    """Split a block at first-line indents: books often set paragraphs without space between them."""
    if len(lines) < 3:
        return [lines]
    left = min(l["bbox"][0] for l in lines)
    right = max(l["bbox"][2] for l in lines)
    size = lines[0]["spans"][0]["size"]
    pieces = [[lines[0]]]
    for i in range(1, len(lines)):
        if _indent_starts(lines, i, left, right, size):
            pieces.append([])
        pieces[-1].append(lines[i])
    return pieces


def _indent_starts(lines: list[dict], i: int, left: float, right: float, size: float) -> bool:
    """Line ``i`` is indented, the one after it is not and the one before it ends short: a paragraph starts."""
    line, prev = lines[i], lines[i - 1]
    nxt = lines[i + 1] if i + 1 < len(lines) else None
    return (line["bbox"][0] > left + INDENT * size and nxt is not None and nxt["bbox"][0] < left + 0.3 * size
            and prev["bbox"][2] < right - size)


def _runs(lines: list[dict], key) -> list[list[dict]]:
    """Split ``lines`` where ``key(line)`` changes."""
    marks = [key(l) for l in lines]
    if len(set(marks)) < 2:
        return [lines]
    pieces = [[lines[0]]]
    for prev, cur, line in zip(marks, marks[1:], lines[1:]):
        if cur != prev:
            pieces.append([])
        pieces[-1].append(line)
    return pieces


_PIECES = set("♔♕♖♗♘♙♚♛♜♝♞♟")


SPACED = 1.6  # of the page's usual step from a baseline to the next: an empty line stands between the two


def _leading(content) -> float | None:
    """The page's usual step from one baseline to the next, in font sizes (1.2 in most books, 2.4 double spaced)."""
    steps = Counter()
    for b in content["blocks"]:
        lines = [l for l in b.get("lines", []) if l["spans"]]
        for a, c in pairwise(lines):
            size = max(s["size"] for s in a["spans"] + c["spans"])
            step = (c["spans"][0]["origin"][1] - a["spans"][-1]["origin"][1]) / size if size else 0
            if 0.8 < step < 3:
                steps[round(step, 1)] += 1
    return steps.most_common(1)[0][0] if steps else None


def _split_spaced(lines: list[dict], leading: float | None) -> list[list[dict]]:
    """Cut where an empty line stands between two lines: some PDFs keep all the paragraphs of a column in one
    block, an empty line between each and the next ("Not a good line in our opinion." / "A) 8... ♘g4?! …")."""
    if not leading:
        return [lines]
    pieces = [lines[:1]]
    for prev, line in pairwise(lines):
        step = line["spans"][0]["origin"][1] - prev["spans"][-1]["origin"][1]
        if step > SPACED * leading * max(s["size"] for s in prev["spans"] + line["spans"]):
            pieces.append([])
        pieces[-1].append(line)
    return pieces


def _piece_only(span) -> bool:
    text = span["text"].strip()
    return bool(text) and set(text) <= _PIECES


def _styled_spans(line) -> list[dict]:
    """The spans of ``line`` that show its style: a figurine font has no bold nor italic, so the piece of a bold
    move ("12. ♗e2") says nothing of it."""
    spans = [s for s in line["spans"] if s["text"].strip()]
    return [s for s in spans if not _piece_only(s)] or spans


def _split_move_lines(lines: list[dict], shapes=None) -> list[list[dict]]:
    """Cut out the lines that hold only moves in bold: chess books print the game's own moves so, on a line of
    their own between the comments ("16.♘g6!" and then "A strong move."). Joined to the comment they would be
    re-typeset in its plain font; on their own they are notation and stay on the page as they are."""
    def bold_moves(line):
        spans = _styled_spans(line)
        return (bool(spans) and all(looks_bold(s["font"], s["flags"], shapes) for s in spans)
                and notation.is_notation_only(line["text"]))
    return _runs(lines, bold_moves)


_GOES_ON = re.compile(r"(?:\b\d{1,3}\s*\.(?:\s*\.\.\.|…)?|[,;:\-–])\s*$")


def _split_styles(lines: list[dict], shapes=None, measure: float = 0) -> list[list[dict]]:
    """Cut between lines of different styles (all bold, all italic) where the lines are set apart, as in a
    game's heading ("*Game 25*" / "Semi-Slav Defence" / "**Vladimir Kramnik – Jaan Ehlvest**"): the line
    before ends short, or the line starts away from the left edge. Joined, they would be re-typeset in one
    style; a bold line inside running text reaches the right edge and starts at the left one, and stays in its
    paragraph. ``measure`` is the page's usual line width: two lines centred on each other and both clearly
    narrower than it are a heading's lines too, even of the same width ("**Julian Hodgson – Dragan Paunovic**" /
    "London vs Belgrade, Telex match 1976")."""
    if len(lines) < 2:
        return [lines]
    left = min(l["bbox"][0] for l in lines)
    right = max(l["bbox"][2] for l in lines)
    spacing = min(b["bbox"][1] - a["bbox"][3] for a, b in pairwise(lines))  # between the block's lines
    pieces = [[lines[0]]]
    for prev, line in pairwise(lines):
        if _starts_styled_text(prev, line, shapes, measure, (left, right, spacing)):
            pieces.append([])
        pieces[-1].append(line)
    return pieces


def _line_style(line, shapes=None) -> tuple[bool, bool]:
    """(bold, italic): whether all the spans that show the line's style have it."""
    spans = _styled_spans(line)
    return (bool(spans) and all(looks_bold(s["font"], s["flags"], shapes) for s in spans),
            bool(spans) and all(looks_italic(s["font"], s["flags"]) for s in spans))


def _starts_styled_text(prev: dict, line: dict, shapes, measure: float, frame: tuple) -> bool:
    """Whether ``line`` starts a text of its own after ``prev``; ``frame`` is (left, right, spacing) of the
    block's lines."""
    left, right, spacing = frame
    size = line["spans"][0]["size"]
    apart = prev["bbox"][2] < right - size or line["bbox"][0] > left + size or _centred_heading(prev, line,
                                                                                                measure, size)
    goes_on = _goes_on(prev, line, spacing, size)
    return (_line_style(prev, shapes) != _line_style(line, shapes) and apart and not goes_on) or _size_step(prev, line)


def _goes_on(prev: dict, line: dict, spacing: float, size: float) -> bool:
    # A line that ends in a move number ("… 8.") or mid-phrase goes on in the next one ("Rg7+ and Win."). A colon
    # does not hold on to a line in capitals set further down: "… da igual tu nivel de juego:" (bold) over
    # "*El Gambito Schilling-Kostić.*" is a title and its subtitle.
    goes_on = bool(_GOES_ON.search(prev["text"])) or line["text"].lstrip()[:1].islower()
    if goes_on and prev["text"].rstrip().endswith(":") and line["text"].lstrip()[:1].isupper():
        goes_on = line["bbox"][1] - prev["bbox"][3] < spacing + SET_APART * size
    return goes_on


SET_APART = 0.25  # font sizes of extra space between two lines: a new text starts
SIZE_STEP = 1.25  # lines whose sizes differ this much are different texts ("№ 28" over "Niva, July 1911")


def _line_size(line) -> float:
    """The size most of the line's characters have (a drop capital or a superscript does not count)."""
    sizes = Counter()
    for s in line["spans"]:
        sizes[round(s["size"], 1)] += len(s["text"].strip())
    return sizes.most_common(1)[0][0] if sizes else 0.0


def _size_step(prev: dict, line: dict) -> bool:
    """A heading in large type over a smaller line: written in one size, the smaller line would get the large
    one. A line that starts in lower case goes on with the text above it, whatever its size."""
    a, b = _line_size(prev), _line_size(line)
    return bool(a and b) and max(a, b) >= SIZE_STEP * min(a, b) and not line["text"].lstrip()[:1].islower()


CENTRED = 0.3  # font sizes: lines whose middles are this close sit on one middle
COLUMN_MIDDLE = 0.5  # font sizes: a caption is centred on its diagram, a little off its column's middle
PROSE_LINE_WORDS = 5
SAME_MIDDLE_LINES = 3  # lines of prose around a text that tell where its column's middle is


def _mark_centred(blocks: list[Block], page_dicts, listed=frozenset()) -> None:
    """Mark the parts the book centres, so the translation is centred on the same middle. A centred text
    starts away from its column's left edge, ends away from its right one and has its middle on the
    column's; the column is that of the page's lines of prose around it, or of the book's on pages of the
    same side when the page has few (a page of studies: "№ 28" / "Niva, July 1911" / "White to move")."""
    prose = {pno: _prose_lines(d) for pno, d in enumerate(page_dicts, start=1)}
    side: dict[int, list] = {0: [], 1: []}
    for pno, lines in prose.items():
        side[pno % 2] += lines
    for b in blocks:
        for p in b.parts:
            if _is_centred(p, prose, side, page_dicts, listed):
                p.centred, p.indent = True, 0.0


def _prose_lines(content) -> list[tuple]:
    """(x0, x1) of the page's lines of prose."""
    return [(l["bbox"][0], l["bbox"][2]) for b in content["blocks"] if b["type"] == 0 for l in b["lines"]
            if len("".join(s["text"] for s in l["spans"]).split()) >= PROSE_LINE_WORDS]


def _is_centred(p: Part, prose: dict, side: dict, page_dicts, listed) -> bool:
    return bool(p.boxes and (_centred(p, prose.get(p.page, []), side[p.page % 2])
                             or (p.page in listed and _centred_over_entries(p, page_dicts[p.page - 1]))))


def _centred(part: Part, page_lines, book_lines) -> bool:
    boxes, size = part.boxes, part.size
    middles = [(x0 + x1) / 2 for x0, _, x1, _ in boxes]
    if max(middles) - min(middles) >= CENTRED * size:
        return False
    widths = [x1 - x0 for x0, _, x1, _ in boxes]
    if len(boxes) >= 2 and max(widths) - min(widths) > 2 * size and not (len(boxes) >= 3 and part.justified):
        return True  # ragged at both ends around one middle
    middle = sum(middles) / len(middles)
    around = _prose_around(middle, page_lines, book_lines)
    return around is not None and _centred_in_column(boxes, size, middle, around)


def _prose_around(middle: float, page_lines, book_lines) -> list[tuple] | None:
    """The lines of prose that ``middle`` falls in, those of the page or else those of the book, or None when
    neither has enough of them."""
    for lines in (page_lines, book_lines):
        around = [(a, z) for a, z in lines if a < middle < z]
        if len(around) >= SAME_MIDDLE_LINES:
            return around
    return None


def _centred_in_column(boxes: list, size: float, middle: float, around: list[tuple]) -> bool:
    """The boxes start and end away from the edges of the column of ``around``, their middle on its middle."""
    left, right = median(a for a, _ in around), median(z for _, z in around)
    x0, x1 = min(b[0] for b in boxes), max(b[2] for b in boxes)
    if sum(abs(a - x0) < 1 for a, _ in around) >= 2:  # it starts where the column's paragraphs are indented
        return False
    return x0 > left + size and x1 < right - size and abs(middle - (left + right) / 2) < COLUMN_MIDDLE * size


def _centred_over_entries(part: Part, content) -> bool:
    """The same on a page of contents, which has no prose to tell its column: a line whose middle is that of the
    page or of its lines together, and that starts well inside them, where no other line does."""
    if part.leader or part.limit is not None:
        return False
    x0, x1 = min(b[0] for b in part.boxes), max(b[2] for b in part.boxes)
    lines = _other_lines(content, part, x0, x1)
    if len(lines) < SAME_MIDDLE_LINES or sum(abs(a - x0) < 2 for a, _ in lines) >= 2:
        return False
    return _well_inside(lines, x0, x1, part.size, content)


def _other_lines(content, part: Part, x0: float, x1: float) -> list[tuple]:
    """(x0, x1) of the page's lines with text, but the part's own."""
    return [(l["bbox"][0], l["bbox"][2]) for l in _page_lines(content)
            if any(s["text"].strip() for s in l["spans"]) and not _on_line_of(l, part, x0, x1)]


def _on_line_of(line: dict, part: Part, x0: float, x1: float) -> bool:
    """The line is the part's own: it overlaps the part side to side, at the top of one of its lines."""
    return (line["bbox"][0] < x1 and line["bbox"][2] > x0
            and any(abs(line["bbox"][1] - box[1]) < 2 for box in part.boxes))


def _well_inside(lines: list[tuple], x0: float, x1: float, size: float, content) -> bool:
    """The text from ``x0`` to ``x1`` starts and ends well inside ``lines``, its middle on theirs or the page's."""
    left, right, middle = min(a for a, _ in lines), max(z for _, z in lines), (x0 + x1) / 2
    middles = ((left + right) / 2, content["width"] / 2)
    return (x0 > left + 2 * size and x1 < right - 2 * size
            and any(abs(middle - m) < COLUMN_MIDDLE * size for m in middles))


HEADING_MEASURE = 0.8  # a line narrower than this share of the page's usual line is short


def _centred_heading(a: dict, b: dict, measure: float, size: float) -> bool:
    if not measure:
        return False
    widths = [l["bbox"][2] - l["bbox"][0] for l in (a, b)]
    centres = [(l["bbox"][0] + l["bbox"][2]) / 2 for l in (a, b)]
    return max(widths) < HEADING_MEASURE * measure and abs(centres[0] - centres[1]) < size / 2


def _measure(content) -> float:
    """The page's usual line width: that of its lines of prose (five words or more), the widest fifth left out
    so a line across both columns does not count."""
    widths = sorted(l["bbox"][2] - l["bbox"][0] for b in content["blocks"] if b["type"] == 0 for l in b["lines"]
                    if len("".join(s["text"] for s in l["spans"]).split()) >= 5)
    return widths[int(len(widths) * 0.8) - 1] if len(widths) >= 5 else 0.0


BOARD_TEXT_CHARS = 20  # text lines of at least this many characters in a board's block are not part of it


def _text_by_board(lines: list[dict]) -> bool:
    """A block that holds a board and lines of text too (Sakaev: "26.c5! axb4 27.cxd6 c5 / Even worse is
    27...cxd6…" in the board's block): the text is read as text, not kept with the board as a diagram."""
    text = " ".join(l["text"] for l in lines if l["spans"] and _diagram_share(l["spans"]) < DIAGRAM_SHARE)
    return len(text.strip()) >= BOARD_TEXT_CHARS and bool(re.search(r"[^\W\d_]{3,}", text))


def _split_board_lines(lines: list[dict]) -> list[list[dict]]:
    """Cut a board's last row from the coordinates under it ("a b c d e f g h") when they share a block."""
    return _runs(lines, lambda l: _diagram_share(l["spans"]) >= DIAGRAM_SHARE)


STYLE_SHARE = 0.8  # bold or italic only when nearly all of a text has it (not for an emphasised word)


def _style(spans, page: int, rect, text: str, lines: int, shapes=None) -> Part:
    """The look of the text that makes up most of the characters."""
    weight, bold, italic = Counter(), 0, 0
    largest = max(s["size"] for s in spans)
    spans = [s for s in spans if s["size"] >= SCRIPT_RATIO * largest] or spans  # sub/superscripts do not count
    for s in spans:
        font, flags, n = s["font"], s["flags"], len(s["text"].strip())
        weight[(round(s["size"], 1), looks_serif(font, flags, shapes), s["color"])] += n
        bold += n * looks_bold(font, flags, shapes)
        italic += n * looks_italic(font, flags)
    (size, serif, color), _ = weight.most_common(1)[0]
    total = max(sum(weight.values()), 1)
    is_bold, is_italic = bold >= STYLE_SHARE * total, italic >= STYLE_SHARE * total
    return Part(page=page, rect=tuple(round(v, 2) for v in rect), size=size, serif=serif,
                bold=is_bold, italic=is_italic, color=color, chars=len(text), lines=lines,
                lead=_lead_style(spans, text, is_bold, is_italic, shapes))


def _style_pieces(spans, shapes=None) -> list[tuple]:
    """(text, bold, italic, colour) of the pieces of ``spans``, neighbours of one look as one (``styles.runs_of``)."""
    pieces = []
    for s in spans:
        look = looks_bold(s["font"], s["flags"], shapes), looks_italic(s["font"], s["flags"]), s["color"]
        if pieces and pieces[-1][1:] == look:
            pieces[-1] = (pieces[-1][0] + s["text"], *look)
        else:
            pieces.append((s["text"], *look))
    return pieces


def _lead_style(spans, text: str, bold: bool, italic: bool, shapes=None) -> str:
    """The style of the label that opens ``text`` ("Answer:" in bold before a plain text), where the rest of
    the text does not have it: "b", "i", "bi" or ""."""
    label = LABEL.match(text)
    if not label:
        return ""
    head = _label_spans(spans, len(label.group().strip()))
    if head is None:  # the label's span runs on into the text: it has the text's style
        return ""
    lead = "b" if not bold and all(looks_bold(s["font"], s["flags"], shapes) for s in head) else ""
    return lead + ("i" if not italic and all(looks_italic(s["font"], s["flags"]) for s in head) else "")


def _label_spans(spans, want: int) -> list[dict] | None:
    """The spans that set the ``want`` characters of a label, or None when the last of them sets more."""
    got, head = 0, []
    for s in spans:
        if s["text"].strip():
            head.append(s)
            got += len(s["text"].strip())
            if got >= want:
                break
    return head if got == want else None


BLANK = 0.28  # width of a blank, in font sizes (blanks are much narrower than letters)


def _line_box(line) -> pymupdf.Rect:
    box = _ink_rect(line["spans"][0])
    for s in line["spans"][1:]:
        box |= _ink_rect(s)
    return box


def _ink_rect(span) -> pymupdf.Rect:
    """The span's box without leading/trailing blanks."""
    text = span["text"]
    x0, y0, x1, y1 = span["bbox"]
    n = max(len(text), 1)
    lead, trail = len(text) - len(text.lstrip()), len(text) - len(text.rstrip())
    w = x1 - x0
    blank = min(BLANK * span["size"], w / n)
    return pymupdf.Rect(x0 + blank * lead, y0, x1 - blank * trail, y1)


NOTE_MARK = re.compile(r"(?:\d{1,3}|[*†‡§]+)[.,;:)]?")
ORDINAL = re.compile(r"st|nd|rd|th|[ºª]")
NOTE_WORDS = 2


def _is_reference(span, main, worded: bool) -> bool:
    """A raised span that is no exponent: a note's number in a text with words (``worded``), or the "th" of 13th."""
    text = span["text"].strip()
    return span["origin"][1] < main["origin"][1] and bool(
        ORDINAL.fullmatch(text) or worded and NOTE_MARK.fullmatch(text))


def _script_spans(lines) -> int:
    """Count sub- and superscripts: spans clearly smaller than their line and off its baseline."""
    count = 0
    worded = sum(len(PROSE_WORD.findall(s["text"])) for l in lines for s in l["spans"]) >= NOTE_WORDS
    for line in lines:
        spans = line["spans"]
        if len(spans) < 2:
            continue
        main = max(spans, key=lambda s: (s["size"], len(s["text"].strip())))
        for s in spans:
            if s["size"] <= SCRIPT_RATIO * main["size"] and abs(s["origin"][1] - main["origin"][1]) > 1:
                count += not _is_reference(s, main, worded)
    return count


def _font(span) -> str:
    return _base_name(span["font"])


def _is_letter(c: str) -> bool:
    """A letter or digit of a text: ASCII ("A.1": numbers are text too) or any alphabet past Latin-1 (Cyrillic,
    Greek, "ş"). Not the Latin-1 letters a math font maps its glyphs to (``ð Þ`` for parentheses): counted, a
    Russian book's whole text was taken for mathematics and left untranslated."""
    return c.isalnum() and (c.isascii() or ord(c) > 0xFF)


def symbolic_fonts(spans) -> set[str]:
    """Fonts that set mathematics: named like one, or mostly symbols rather than letters.

    Such fonts often map their glyphs to wrong characters (``¼`` for "=", ``ð Þ`` for parentheses),
    so text set in them can never be re-typeset safely. ``spans`` is (font name, text) pairs.
    """
    letters, total = Counter(), Counter()
    for font, text in spans:
        font = _base_name(font)
        chars = [c for c in text if not c.isspace()]
        total[font] += len(chars)
        letters[font] += sum(_is_letter(c) for c in chars)
    return {f for f in total if MATH_FONT.search(f) or (total[f] and letters[f] < 0.5 * total[f])}


SCAN_TILT = 0.09  # the sine of about 5°: an OCR layer follows the page as it lay on the scanner


def _is_vertical(line, tilt: float = 0.01) -> bool:
    dx, dy = line["dir"]
    return dx < 0 or abs(dy) > tilt


LABEL_GAP = 1.5  # a gap wider than this many font sizes separates cells of a row (table, contents, label)
STYLE_GAP = 0.45  # a narrower gap is enough when the style changes too ("xiv ■ Contents", "Monday  The…")
WORD_GAP = 0.15  # spans further apart than this many font sizes have a space between them
INDENT = 0.6  # a first line indented this many font sizes starts a new paragraph
# Text with nothing to translate: symbols, numbers, page references ("A-12", "R-1"), roman page numbers.
NO_WORDS = re.compile(r"^[\W\d_]*$|^[ivxlc]{1,7}$|^[A-Z]{1,2}[-.]\d+(\.\d+)*$")


def _looks(span):
    return _font(span), round(span["size"], 1), span["color"]


def _span_text(spans) -> str:
    text, prev = "", None
    for s in spans:
        if (prev is not None and not text.endswith(" ") and not s["text"].startswith(" ")
                and _ink_rect(s).x0 - _ink_rect(prev).x1 > WORD_GAP * prev["size"]):
            text += " "
        text += s["text"]
        prev = s
    return text


def _rows(lines: list[dict]) -> list[dict]:
    """Group PyMuPDF lines that share a baseline into visual rows (tables and contents pages often
    store every cell as a line of its own)."""
    return [_row(g) for g in _baseline_groups(lines)]


def _baseline_groups(lines: list[dict]) -> list[list[dict]]:
    """The lines with spans, each in the group of the first of the last three groups it shares a baseline with."""
    groups = []
    for line in lines:
        if not line["spans"]:
            continue
        group = next((g for g in groups[-3:] if _same_baseline(g[0], line)), None)
        if group is None:
            groups.append([line])
        else:
            group.append(line)
    return groups


def _same_baseline(a: dict, b: dict) -> bool:
    """The two lines overlap over more than half the height of the shorter one."""
    y0, y1 = b["bbox"][1], b["bbox"][3]
    gy0, gy1 = a["bbox"][1], a["bbox"][3]
    return min(y1, gy1) - max(y0, gy0) > 0.5 * min(y1 - y0, gy1 - gy0)


def _row(group: list[dict]) -> dict:
    """The lines of ``group`` as one row, left to right."""
    group.sort(key=lambda l: l["bbox"][0])
    bbox = pymupdf.Rect(group[0]["bbox"])
    for l in group[1:]:
        bbox |= l["bbox"]
    return {"text": " ".join(l["text"].strip() for l in group), "bbox": tuple(bbox),
            "spans": [s for l in group for s in l["spans"]]}


def _cells(row: dict, columns=()) -> list[dict]:
    """Split a row at wide gaps into cells; a row without such gaps is one cell. A narrower gap is enough where one
    of the page's ``columns`` starts."""
    spans = row["spans"]
    runs = [[spans[0]]]
    for s in spans[1:]:
        if _starts_cell(s, runs, columns):
            runs.append([])
        runs[-1].append(s)
    if len(runs) == 1:
        return [row]
    return [_run_cell(run, after) for run, after in zip(runs, [*runs[1:], None])]


def _starts_cell(s: dict, runs: list[list[dict]], columns) -> bool:
    """Whether span ``s`` starts a cell of its own after the spans of ``runs``."""
    last = runs[-1][-1]
    gap = _ink_rect(s).x0 - _ink_rect(last).x1
    if last.get("leader") or _at_column(s, last, gap, columns):
        return True
    bullet = len(runs) == 1 and len(runs[0]) == 1 and last["text"].strip() in BULLETS  # a list item
    return not bullet and (gap > LABEL_GAP * last["size"] or _new_style_cell(s, last, runs[-1], gap))


def _at_column(s: dict, last: dict, gap: float, columns) -> bool:
    return gap > STYLE_GAP * last["size"] and any(abs(_ink_rect(s).x0 - x) < 1.5 for x in columns)


def _new_style_cell(s: dict, last: dict, run: list[dict], gap: float) -> bool:
    """A narrower gap where the style changes, or between words and a number, parts two cells too."""
    # A bold subject ("OUR SCHOOL, moved up…") is part of the sentence, not a label of its own.
    sentence_goes_on = last["text"].rstrip()[-1:] in ",;:" or s["text"].lstrip()[:1].islower()
    # A number set apart from words is a cell of its own ("Units.   1.258   1.397").
    number_edge = bool(NO_WORDS.match(_span_text(run).strip())) != bool(NO_WORDS.match(s["text"].strip()))
    # A piece belongs to its move ("13. ♕xc3"): in a justified line the space before it is widened, and its
    # figurine font is no change of style.
    piece = _piece_only(s) or _piece_only(last)
    return (gap > STYLE_GAP * last["size"] and not piece and (number_edge or _looks(s) != _looks(last))
            and not sentence_goes_on)


def _run_cell(run: list[dict], after: list[dict] | None) -> dict:
    """The cell of the spans of ``run``; its text may reach up to the cell ``after`` it."""
    bbox = _ink_rect(run[0])
    for s in run[1:]:
        bbox |= _ink_rect(s)
    return {"text": _span_text(run), "bbox": tuple(bbox), "spans": run,
            "limit": _ink_rect(after[0]).x0 if after else None}


JUSTIFIED_GAP = 4.0  # a justified line spreads its words at most this many font sizes apart
SAME_EDGE = 2.0  # points: lines that start and end this close to each other have the same measure


def _justified_words(cells: list[dict], row: dict, rows: list[dict], all_cells: list[list[dict]]) -> bool:
    """A justified line of a paragraph that a PDF stores word by word, the words spread wide ("Another   tempting
    possibility" over the paragraph's measure): one line of prose, not cells of a table. Its words look alike
    and stand equally far apart, or it was cut only where the style changes, at a word space the justification
    widened ("… a distancia.  Es bastante sencillo y  consiste …", bold, roman, bold); and the line has the
    measure of a line of the paragraph that is one cell."""
    if (len(cells) < 2 or any(NO_WORDS.match(c["text"].strip()) for c in cells)
            or _diagram_share(row["spans"]) >= DIAGRAM_SHARE):
        return False
    if _spread_as_cells(cells):
        return False
    return _measure_of_a_line(row, rows, all_cells)


def _spread_as_cells(cells: list[dict]) -> bool:
    """The gaps between the cells are too wide, or too unequal, for the spaces of a justified line."""
    first = cells[0]["spans"][0]
    gaps = [b["bbox"][0] - a["bbox"][2] for a, b in pairwise(cells)]
    if any(_looks(c["spans"][0]) != _looks(first) for c in cells):
        return max(gaps) > LABEL_GAP * first["size"]
    return max(gaps) > JUSTIFIED_GAP * first["size"] or max(gaps) - min(gaps) > 0.15 * first["size"]


def _measure_of_a_line(row: dict, rows: list[dict], all_cells: list[list[dict]]) -> bool:
    """Another row of the block, of one cell, starts and ends where ``row`` does."""
    x0, x1 = row["bbox"][0], row["bbox"][2]
    return any(other is not row and len(c) == 1 and abs(other["bbox"][0] - x0) < SAME_EDGE
               and abs(other["bbox"][2] - x1) < SAME_EDGE for other, c in zip(rows, all_cells))


def _wraps_into(seg: list[dict], cell: dict, cells: list[dict], row_x0: float | None = None) -> bool:
    """True when ``cell`` is the rest of ``seg`` wrapped onto the next row: same style, the same left edge
    (or, after an inline label like "Monday  The library…", the left edge of the label's row), and its
    first word would not have fitted on the line above."""
    last = seg[-1]
    x = cell["bbox"][0]
    aligned = abs(seg[0]["bbox"][0] - x) < 3 or (row_x0 is not None and abs(row_x0 - x) < 3)
    if not aligned or _looks(last["spans"][-1]) != _looks(cell["spans"][0]):
        return False
    starts = [seg[0]["bbox"][0], x]
    edge = max(c["bbox"][2] for c in cells if any(abs(c["bbox"][0] - x0) < 3 for x0 in starts))
    word = (cell["text"].split() or [""])[0]
    return last["bbox"][2] + len(word) * 0.45 * cell["spans"][0]["size"] > edge - 1


def _cell_segments(rows: list[list[dict]], page_cells: list[dict] | None = None) -> list[list[dict]]:
    """Blocks laid out as rows of cells: every cell is its own piece of text, except that a cell that
    wraps the text of the cell above it (a long title) continues it. Only a row's single cell, or a cell
    that does not start in the first column, can continue."""
    everything = [c for cells in rows for c in cells] + (page_cells or [])  # column edges span blocks
    segments, columns = [], []
    for cells in rows:
        target = _wrap_target(cells, columns, everything)
        if target is not None:
            target.append(cells[0])
            if len(cells) == 1:
                continue
            cells = cells[1:]
        columns = _open_cells(cells, [(x0, seg) for x0, seg in columns if seg is target], segments)
    return segments


def _wrap_target(cells: list[dict], columns: list[tuple], everything: list[dict]) -> list[dict] | None:
    """The segment of the row above that the row's first cell wraps into, or None. ``columns`` is (x0, segment)
    of the cells open above."""
    first = cells[0]
    row_x0 = columns[0][0] if columns else None
    last_seg = columns[-1][1] if columns else None
    return next((seg for k, (x0, seg) in enumerate(columns)
                 if (len(cells) == 1 or k > 0)
                 and _wraps_into(seg, first, everything, row_x0 if seg is last_seg and k > 0 else None)), None)


def _open_cells(cells: list[dict], columns: list[tuple], segments: list[list[dict]]) -> list[tuple]:
    """Start a segment for each of ``cells``: ``columns`` with them, left to right."""
    for cell in cells:
        segments.append([cell])
        columns.append((cell["bbox"][0], segments[-1]))
    columns.sort(key=lambda c: c[0])
    return columns


def _entry_segments(rows: list[list[dict]], page_lines: list[tuple], gap: float | None = None) -> list[list[dict]]:
    """The rows of a table of contents or an index: every cell is a text of its own, and a title that did not fit
    on its line takes the cell below it. Only the last cell of the row above can be such a title: one with a page
    number after it is whole."""
    segments, above = [], []
    for cells in rows:
        row = []
        for i, cell in enumerate(cells):
            seg = above[-1] if above else None
            if seg is not None and _title_goes_on(seg, cell, i, above, page_lines, gap):
                seg.append(cell)
                row.append(seg)
                above = []
                continue
            segments.append([cell])
            row.append(segments[-1])
        above = row
    return segments


def _title_goes_on(seg: list[dict], cell: dict, i: int, above: list, page_lines: list[tuple],
                   gap: float | None) -> bool:
    """``cell``, the ``i``-th of its row, is the rest of the title ``seg``, the last cell of the row ``above``."""
    x0 = cell["bbox"][0]
    return bool(not NO_WORDS.match(cell["text"].strip()) and not NO_WORDS.match(seg[-1]["text"].strip())
                and (abs(seg[0]["bbox"][0] - x0) < 3 or (i == 0 and len(above) == 1))
                and contents.goes_on(seg[-1], cell, contents.column_edge(page_lines, seg[0]["bbox"][0]), gap)
                and (i > 0 or not contents.has_label(cell, page_lines)))


GLYPH_GRID = 24
GLYPH_CANDIDATES = "×−±≤≥÷→←↑↓∞≈≠·•°µ′″–—≡∑∏√∂∆=+<>/()[]%*"
GLYPH_MATCH = 0.5  # similarity needed to trust a recognised symbol (1.0 = identical)
PROSE_WORDS = 12  # a recognised symbol makes text translatable only inside a sentence at least this long


def _ink_grid(pix):
    """The inked pixels, cropped and scaled into a square grid (keeping proportions), and the aspect ratio."""
    w, h, stride, data = pix.width, pix.height, pix.stride, pix.samples
    pts = [(x, y) for y in range(h) for x in range(w) if data[y * stride + x] < 128]
    if not pts:
        return None
    return _square_grid(pts)


def _square_grid(pts: list[tuple[int, int]]):
    """``pts`` cropped and scaled into the square grid, and their aspect ratio."""
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    bw, bh = x1 - x0 + 1, y1 - y0 + 1
    side = max(bw, bh)
    ox, oy = (side - bw) / 2, (side - bh) / 2
    return {(int((x - x0 + ox) * GLYPH_GRID / side), int((y - y0 + oy) * GLYPH_GRID / side)) for x, y in pts}, bw / bh


_candidate_grids = {}


def _candidates():
    if not _candidate_grids:
        doc = pymupdf.open()
        for ch in GLYPH_CANDIDATES:
            page = doc.new_page(width=100, height=100)
            page.insert_text((20, 75), ch, fontname="tiro", fontsize=60)
            grid = _ink_grid(page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY))
            if grid:
                _candidate_grids[ch] = grid
    return _candidate_grids


def _similarity(a, b) -> float:
    (ga, ra), (gb, rb) = a, b
    return len(ga & gb) / max(len(ga | gb), 1) * min(ra, rb) / max(ra, rb)


_identified = {}


def identify_glyph(page, span) -> str | None:
    """Recognise a symbol whose font maps it to no real character (a "×" stored as "\x01") by comparing
    its drawn shape with common symbols. Returns None when no symbol is a clear match."""
    key = (_font(span), span["text"])
    if key not in _identified:
        pix = page.get_pixmap(clip=pymupdf.Rect(span["bbox"]), dpi=600, colorspace=pymupdf.csGRAY)
        grid = _ink_grid(pix)
        found = None
        if grid:
            ranked = sorted(((_similarity(grid, g), ch) for ch, g in _candidates().items()), reverse=True)
            (best, ch), (second, _) = ranked[0], ranked[1]
            if best >= GLYPH_MATCH and best >= 2 * second:
                found = ch
        if not grid:  # nothing drawn here (yet): do not remember, another page may show it
            return None
        _identified[key] = found
    return _identified[key]


def drop_accents(spans: list[dict]) -> list[dict]:
    """Remove accents that a PDF draws as glyphs of their own over a letter ("Jos" + "´" + "e"):
    they are not characters of the text, and in symbol fonts they look like mathematics."""
    return [s for i, s in enumerate(spans) if not _accent_over_letter(spans, i)]


def _accent_over_letter(spans: list[dict], i: int) -> bool:
    """Span ``i`` is a single mark drawn over at least half of a letter's span beside it."""
    s = spans[i]
    mark = s["text"].strip()
    if not (len(mark) == 1 and not mark.isalnum() and not s.get("glyph")):
        return False
    x0, x1 = s["bbox"][0], s["bbox"][2]
    width = max(x1 - x0, 0.1)
    over = [min(x1, n["bbox"][2]) - max(x0, n["bbox"][0]) for n in (spans[i - 1:i] + spans[i + 1:i + 2])
            if any(c.isalpha() for c in n["text"])]
    return bool(over) and max(over) >= 0.5 * width


def _recognise(page, span, symbolic):
    """A single unreadable symbol inside text gets its real character back when its shape is recognised."""
    text = span["text"].strip()
    if len(text) == 1 and _font(span) in symbolic and (UNMAPPED.search(text) or MISENCODED_MATH.search(text)):
        ch = identify_glyph(page, span)
        if ch:
            return {**span, "text": span["text"].replace(text, ch), "recognised": True}
    return span


LONE_GLYPH = re.compile(rf"^\s*({UNMAPPED.pattern})(\s|$)")
PROSE_WORD = re.compile(r"[^\W\d_]{3,}")


def _read_bullets(lines: list[dict]) -> None:
    """A list bullet from a symbol font (Symbol's U+F0B7, Wingdings' U+F0FC, a stray U+0083) maps to no real
    character. Read at the start of a line, before words, as "•": otherwise its block is taken for a formula and
    the list it marks is never translated. The bullet may be a line of its own, beside its item's text."""
    if not any(PROSE_WORD.search(l["text"]) for l in lines):
        return
    for line in lines:
        bullet = _bullet_span(line)
        if bullet is not None:
            line["spans"][0] = bullet
            line["text"] = bullet["text"] + "".join(s["text"] for s in line["spans"][1:])


def _bullet_span(line: dict) -> dict | None:
    """The line's first span with its unmapped glyph read as "•", or None when it starts with no bullet."""
    first = line["spans"][0] if line["spans"] else None
    if first is None or not (m := LONE_GLYPH.match(first["text"])):
        return None
    rest = first["text"][m.end():] + "".join(s["text"] for s in line["spans"][1:])
    if rest.strip() and not PROSE_WORD.search(rest):  # "\uf0b7 = x": a symbol in an equation, not a bullet
        return None
    # A bullet set as a span of its own ("\uf0b7", then "Utilización…") is spaced from its text, as a typed
    # "• " is: the line then starts a list item.
    mark = "• " if not first["text"][m.end(1):] and rest[:1].strip() else "•"
    bullet = {**first, "text": first["text"][:m.start(1)] + mark + first["text"][m.end(1):], "bullet": True}
    bullet.pop("recognised", None)
    return bullet


FRACTION_BAR = re.compile(r"^[-–—_─]{4,}$")  # some PDFs draw a fraction bar as a row of dashes


def _has_fraction_bar(rows: list[dict]) -> bool:
    """True when a row of dashes sits between two rows of text: a fraction."""
    return any(FRACTION_BAR.match(r["text"].replace(" ", "")) for r in rows[1:-1])


def _page_cells(content) -> list[dict]:
    """Every cell of every row on a page (to know how far each column reaches)."""
    cells = []
    for b in content["blocks"]:
        if b["type"] == 0:
            lines = [{"text": "".join(s["text"] for s in l["spans"]), "bbox": l["bbox"],
                      "spans": [s for s in l["spans"] if s["text"].strip()]} for l in b["lines"]]
            cells += [c for r in _rows(lines) for c in _cells(r)]
    return cells


def _diagram_share(spans) -> float:
    """The share of characters set in a chess diagram font."""
    chars = sum(len(s["text"].strip()) for s in spans)
    board = sum(len(s["text"].strip()) for s in spans if chessfonts.is_diagram_font(_font(s)))
    return board / chars if chars else 0.0


def _even_sizes(spans: list[dict]) -> None:
    """An OCR layer sizes each word to its own ink (Tesseract sets "1." smaller than "DxPj?"), which reads as a
    change of style in the middle of a line: give the whole line one size, its characters' median."""
    sizes = sorted(s["size"] for s in spans for ch in s["text"] if not ch.isspace())
    if sizes:
        for s in spans:
            s["size"] = sizes[len(sizes) // 2]


@dataclass
class _Page:
    """A page as its blocks are read: its number, what is drawn on it, and what is measured on it once."""
    number: int
    page: object
    content: dict
    scanned: bool
    listed: bool  # a page of contents or of an index
    dots: list
    chars: object  # its characters, read only when asked for
    lines: list  # its lines, on a listed page
    columns: list
    entry_gap: float | None
    _cells: list | None = field(default=None, repr=False)
    _spacing: tuple | None = field(default=None, repr=False)

    @classmethod
    def read(cls, number, page, content, scans, listed) -> "_Page":
        is_listed = number in listed
        lines = contents.line_boxes(content) if is_listed else []
        return cls(number, page, content, number in scans, is_listed, drawn_dots(page),
                   cache(partial(contents.page_chars, page)), lines, contents.column_starts(lines),
                   contents.entry_gap(content) if is_listed else None)

    def cells(self) -> list[dict]:
        if self._cells is None:
            self._cells = _page_cells(self.content)
        return self._cells

    def spacing(self) -> tuple:
        """(measure, leading) of the page's text."""
        if self._spacing is None:
            self._spacing = (_measure(self.content), _leading(self.content))
        return self._spacing


def _raw_blocks(doc, page_dicts, symbolic: set[str], shapes=None, figurines=(), scans=frozenset(),
                words: Counter | None = None, chessbase=(), listed=frozenset()):
    """Yield one dict per text segment or image, with its text, style and position."""
    for pno, (page, content) in enumerate(zip(doc, page_dicts), start=1):
        at = _Page.read(pno, page, content, scans, listed)
        for b in content["blocks"]:
            if b["type"] == 1:
                yield from _image_entry(b, at)
            elif b["type"] == 0:
                yield from _text_entries(b, at, symbolic, shapes, figurines, chessbase, words)


PICTURE_DPI = 200
CROPPED = 0.95  # of its width or height: a picture that shows less is cropped
STRIP = 0.9  # of the page's width or height: some scanners store a page in strips


def _picture(b, at: _Page) -> tuple[bytes, str]:
    """The picture as the page shows it: the file's own, unless it is transparent, turned, mirrored or cropped on the
    page, or of a kind e-readers do not show (JPEG 2000); then drawn from the page."""
    turn = pymupdf.Matrix(b["transform"]) * at.page.rotation_matrix
    upright = turn.a > 0 and turn.d > 0 and max(abs(turn.b), abs(turn.c)) < 0.01 * min(turn.a, turn.d)
    x0, y0, x1, y1 = pymupdf.Rect(b["bbox"]) * at.page.rotation_matrix
    whole = x1 - x0 >= CROPPED * turn.a and y1 - y0 >= CROPPED * turn.d
    if upright and whole and not b.get("mask") and b["ext"] in ("png", "jpeg", "jpg", "gif"):
        return b["image"], b["ext"]
    return pictures.png(at.page, pymupdf.Rect(b["bbox"]) * at.page.rotation_matrix, PICTURE_DPI), "png"


def _across(page, width: float, height: float) -> bool:
    """A picture of this size is the scanned page, or a strip from side to side of it."""
    return (width * height >= scanned.SCAN_COVER * abs(page)
            or width >= STRIP * page.width or height >= STRIP * page.height)


def _image_entry(b, at: _Page):
    x0, y0, x1, y1 = b["bbox"]
    if at.scanned and _across(at.page.rect, x1 - x0, y1 - y0):
        return  # the scanned page itself, or a strip of it: its diagrams are cut out of it later
    if x1 - x0 >= MIN_IMAGE and y1 - y0 >= MIN_IMAGE:
        image, ext = _picture(b, at)
        yield {"image": image, "place": (x0, y0, x1, y1), "ext": ext, "width": x1 - x0, "page": at.number,
               "in_margin": False, "mono": False, "formula": False, "diagram": False, "figure": False, "mark": False,
               "text": "", "size": 0,
               "keep": [], "marker": "", "part": None}


def _text_entries(b, at: _Page, symbolic, shapes, figurines, chessbase, words):
    lines = _block_lines(b, at, symbolic, figurines, chessbase)
    spans = _spans(lines)
    if not spans:
        return
    base = _base_entry(b, at, spans)
    if b.get("score"):  # a game set in columns: its rows are one text (``scores``)
        entry = _segment_entry(lines, "", base, [], at, symbolic, shapes, words)
        entry["part"].score = True
        yield entry
        return
    chars = _chars(spans)
    math_spans = _math_spans(spans, symbolic)
    whole = _board_entry(b, at, lines, spans, base, shapes, chars, _chars(math_spans))
    if whole:
        yield whole
        return
    rows = _rows(lines)
    whole = _formula_entry(b, at, lines, spans, rows, base, shapes, chars, math_spans)
    if whole:
        yield whole
        return
    keep = [] if base["mono"] or at.scanned else _mono_texts(spans)
    for marker, seg in _segments(rows, at, shapes):
        yield _segment_entry(seg, marker, base, keep, at, symbolic, shapes, words)


def _spans(lines) -> list[dict]:
    return [s for l in lines for s in l["spans"]]


def _math_spans(spans, symbolic) -> list[dict]:
    """The spans in a font of symbols that are no recognised sign and no bullet. Diagram fonts are not
    mathematics: a board in the same block as prose is cut out later."""
    return [s for s in spans if _font(s) in symbolic and not s.get("recognised") and not s.get("bullet")
            and not chessfonts.is_diagram_font(_font(s))]


def _mono_texts(spans) -> list[str]:
    """The texts set in a fixed-pitch font, kept as they are inside a translated paragraph (code)."""
    return [s["text"].strip() for s in spans if _is_mono(s)]


def _block_line(l, at: _Page, symbolic, figurines, chessbase) -> dict:
    line_spans = [_recognise(at.page, sp, symbolic)
                  for sp in chessfonts.decode_line(drop_accents(l["spans"]), figurines, chessbase)]
    if at.scanned:
        _even_sizes(line_spans)
    return {"text": "".join(s["text"] for s in line_spans), "bbox": l["bbox"],
            "spans": [s for s in line_spans if s["text"].strip()]}


def _block_lines(b, at: _Page, symbolic, figurines, chessbase) -> list[dict]:
    lines = [_block_line(l, at, symbolic, figurines, chessbase) for l in b["lines"]]
    if at.listed:
        contents.split_leaders(lines, at.chars)
    lines = [l for l in lines if l["spans"]] or lines
    _read_bullets(lines)
    return lines


def _chars(spans) -> int:
    return sum(len(s["text"].strip()) for s in spans)


def _base_entry(b, at: _Page, spans) -> dict:
    y0, y1 = b["bbox"][1], b["bbox"][3]
    height = at.page.rect.height
    # An OCR layer's font (Tesseract's GlyphLessFont is fixed pitch) says nothing of the printed type.
    return {"mono": not at.scanned and all(_is_mono(s) for s in spans), "page": at.number,
            "in_margin": y1 < height * MARGIN or y0 > height * (1 - MARGIN),
            "figure": any(_is_vertical(l, SCAN_TILT if at.scanned else 0.01) for l in b["lines"]), "diagram": False}


def _whole_entry(b, at: _Page, lines, spans, base, shapes, diagram: bool, formula: bool) -> dict:
    """The block as one entry, its lines as they are."""
    text = "\n".join(l["text"].rstrip() for l in lines if l["text"].strip())
    part = _style(spans, at.number, b["bbox"], text, len(lines), shapes)
    return {**base, "diagram": diagram, "text": text, "keep": [], "marker": "", "mark": False,
            "formula": formula, "size": part.size, "part": part}


def _board_entry(b, at: _Page, lines, spans, base, shapes, chars: int, math_chars: int) -> dict | None:
    """A block that is a board. It is neither translated nor a formula: text next to it is a caption, not a
    numerator."""
    if _diagram_share(spans) >= DIAGRAM_SHARE and not _text_by_board(lines):
        return _whole_entry(b, at, lines, spans, base, shapes, diagram=True, formula=False)
    if math_chars >= FORMULA_SHARE * chars and chessfonts.looks_like_board(" ".join(l["text"] for l in lines)):
        return _whole_entry(b, at, lines, spans, base, shapes, diagram=True, formula=False)
    return None


def _formula_entry(b, at: _Page, lines, spans, rows, base, shapes, chars: int, math_spans) -> dict | None:
    """A block kept as it is: code (``mono``), vertical text, or an equation."""
    if (base["mono"] or base["figure"] or _misencoded(lines, spans, math_spans)
            or _chars(math_spans) >= FORMULA_SHARE * chars or _set_as_formula(lines, rows, chars, at.listed)):
        return _whole_entry(b, at, lines, spans, base, shapes, diagram=False,
                            formula=not base["mono"] and not base["figure"])
    return None


def _misencoded(lines, spans, math_spans) -> bool:
    if any(MISENCODED_MATH.search(s["text"]) or UNMAPPED.search(s["text"]) for s in math_spans):
        return True
    # A recognised symbol in a short text: an equation, keep it as it is.
    return any(s.get("recognised") for s in spans) and sum(len(l["text"].split()) for l in lines) < PROSE_WORDS


def _set_as_formula(lines, rows, chars: int, listed: bool) -> bool:
    """A short block with sub- and superscripts, or over and under a fraction bar. Not on a page of contents:
    "The Attack with Other 3rd Moves"."""
    if listed or chars >= FORMULA_MAX_CHARS:
        return False
    return _script_spans(lines) >= FORMULA_SCRIPTS or (
        len(rows) >= 3 and _has_fraction_bar(sorted(rows, key=lambda r: r["bbox"][1])))


def _segments(rows, at: _Page, shapes) -> list[tuple[str, list[dict]]]:
    """(marker, lines) of each piece the block is cut into: entries of contents, cells of a table, paragraphs."""
    cells = _row_cells(rows, at)
    if at.listed and not contents.is_prose(rows, contents.column_edge(at.lines, rows[0]["bbox"][0]), at.entry_gap):
        return [("", seg) for seg in _entry_segments(cells, at.lines, at.entry_gap)]
    if any(len(c) > 1 for c in cells):
        return [("", seg) for seg in _cell_segments(cells, at.cells())]
    return _text_segments([c[0] for c in cells], at, shapes)


def _row_cells(rows, at: _Page) -> list[list[dict]]:
    """The cells of each row; a justified line whose wide spaces only look like columns is one cell."""
    cells = [_cells(r, at.columns) for r in rows]
    return [[r] if _justified_words(c, r, rows, cells) else c for c, r in zip(cells, rows)]


def _pieces(seg, marker: str, at: _Page, shapes) -> list[list[dict]]:
    """A paragraph cut where a wider space, a line of moves, a change of style or (unnumbered) an indent
    starts another."""
    measure, leading = at.spacing()
    return [piece for spaced in _split_spaced(seg, leading)
            for moves in _split_move_lines(spaced, shapes)
            for styled in _split_styles(moves, shapes, measure)
            for piece in (_split_indents(styled) if not marker else [styled])]


def _text_segments(lines, at: _Page, shapes) -> list[tuple[str, list[dict]]]:
    segments = []
    for whole in _split_board_lines(lines):
        for group in _split_disjoint(whole):
            for marker, seg in _split_items(group, at.dots):
                pieces = _pieces(seg, marker, at, shapes)
                # The marker is the first piece's: a heading cut from the text under it ("12. ♗e2"
                # over "12. ♖g1 ♗b7 …") does not number that text again.
                segments += [(marker if k == 0 else "", piece) for k, piece in enumerate(pieces)]
    return segments


def _segment_entry(seg, marker: str, base, keep, at: _Page, symbolic, shapes, words) -> dict:
    text = _join_lines([l["text"] for l in seg], words)
    seg_spans = _spans(seg)
    rect = _ink_rect(seg_spans[0])
    for s in seg_spans[1:]:
        rect |= _ink_rect(s)
    part = _style(seg_spans, at.number, rect, text, len(seg), shapes)
    if _diagram_share(seg_spans) >= DIAGRAM_SHARE:  # a board set in the same block as the prose
        return {**base, "diagram": True, "text": "\n".join(l["text"].rstrip() for l in seg),
                "keep": [], "marker": "", "mark": False, "formula": False, "size": part.size, "part": part}
    _place(part, seg, seg_spans, rect)
    if not at.scanned:  # the look of a scan's text layer says nothing of the printed type
        part.pieces = _style_pieces(seg_spans, shapes)
    return {**base, "text": text, "marker": marker, "keep": [k for k in keep if k in text],
            "formula": _segment_formula(seg, seg_spans, text, symbolic, at.listed), "mark": _is_mark(text, marker),
            "size": part.size, "part": part}


def _place(part: Part, seg, seg_spans, rect):
    """Where the segment's lines stand: its indent, its boxes, its dots to a page number, its first baseline."""
    part.indent = round(max(0.0, seg[0]["bbox"][0] - min(l["bbox"][0] for l in seg)), 2)
    part.marker_in_box = not seg[0].get("own_marker")
    part.boxes = [tuple(round(v, 2) for v in _line_box(l)) for l in seg if l["spans"]]
    part.leader = seg[-1]["spans"][-1].get("leader")
    part.limit = seg[0].get("limit") if len(seg) == 1 else None
    part.ascent = round(seg_spans[0]["origin"][1] - rect.y0, 2)
    if len(seg) >= 3:
        rights = [l["bbox"][2] for l in seg[:-1]]
        part.justified = max(rights) - min(rights) < 0.5 * part.size


def _segment_formula(seg, seg_spans, text: str, symbolic, listed: bool) -> bool:
    if has_unmapped_chars(text):
        return True
    if any(_font(s) in symbolic and not s.get("recognised") and MISENCODED_MATH.search(s["text"])
           for s in seg_spans):
        return True
    # A short text with sub- or superscripts ("Power" + "dynamic") is part of an equation.
    return not listed and _script_spans(seg) > 0 and len(text.split()) < PROSE_WORDS


def _is_mark(text: str, marker: str) -> bool:
    return not marker and bool(NO_WORDS.match(text) or chessfonts.BOARD_AXIS.match(text))


CHAPTER_HEAD_PAGES = 3  # a margin text on this many pages …
CHAPTER_HEAD_SHARE = 0.35  # … and on this share of the pages from its first to its last: a chapter's running head
HEAD_WORD = re.compile(r"[^\W\d_]{3,}")


def _furniture_keys(raw, pages: int) -> set[str]:
    """Texts in the page margins that repeat (digits normalized): on many pages of the book (the book's title,
    "Page #"), or on every other page of a stretch of it (the chapter's title, over the chapter's left or
    right pages). A repeated move at the top of a page ("#. Q f#!") has no word and is not one."""
    if pages < 2:
        return set()
    seen: dict[str, set[int]] = {}
    for r in raw:
        if r["in_margin"]:
            seen.setdefault(re.sub(r"\d+", "#", r["text"]), set()).add(r["page"])
    keys = set()
    for k, on in seen.items():
        if len(on) >= max(2, pages // 2):
            keys.add(k)
        elif (len(on) >= CHAPTER_HEAD_PAGES and HEAD_WORD.search(k)
              and len(on) >= CHAPTER_HEAD_SHARE * (max(on) - min(on) + 1)):
            keys.add(k)
    return keys


HEAD_PLACE = 1.5  # points: a margin line this close to where running heads sit, in their size, is one


def _same_place_as_heads(raw):
    """A running head that shows once (the chapter of two pages) is not repeated, but it sits where the
    others do, in their size: mark it a header too."""
    places = _head_places(raw)
    for r in raw:
        if r["in_margin"] and not r["header"] and r.get("part") and HEAD_WORD.search(r["text"]):
            y, size = _head_place(r)
            r["header"] = any((y + d, size) in places for d in (-1, 0, 1))


def _head_place(r: dict) -> tuple[int, float]:
    """(top in steps of ``HEAD_PLACE``, size) of a text."""
    return round(r["part"].rect[1] / HEAD_PLACE), round(r["size"], 1)


def _head_places(raw) -> set[tuple[int, float]]:
    """The places where the running heads with words sit, on ``CHAPTER_HEAD_PAGES`` pages or more."""
    places = Counter()
    for r in raw:
        if r["header"] and r.get("part") and HEAD_WORD.search(r["text"]):
            places[_head_place(r)] += 1
    return {k for k, n in places.items() if n >= CHAPTER_HEAD_PAGES}


PAGE_LABEL = re.compile(r"^(\d+)\s|\s(\d+)$|^(\d+)$")  # a page number at the start or end of a short margin line
PAGE_LABEL_PAGES = 3  # a page number keeps its distance to the page's place in the file over this many pages


def _label_numbers(r) -> list[int]:
    text = r.get("text") or ""
    if not r["in_margin"] or len(text) >= 80:
        return []
    return [int(g) for m in PAGE_LABEL.findall(text) for g in m if g]


def _page_offsets(raw, pages: int) -> set[int]:
    """Printed page number minus the page's place in the file, for the margin lines that start or end in a number.
    The page numbers keep one offset over many pages; a game's number ("Game 16") or the year of a tournament at
    the top of a page does not."""
    on: dict[int, set[int]] = {}
    for r in raw:
        for n in _label_numbers(r):
            on.setdefault(n - r["page"], set()).add(r["page"])
    return {k for k, v in on.items() if len(v) >= min(PAGE_LABEL_PAGES, pages)}


def _is_furniture(r, furniture, offsets) -> bool:
    if not r["in_margin"]:
        return False
    text = r["text"]
    if re.sub(r"\d+", "#", text) in furniture or text.isdigit():
        return True
    return any(n - r["page"] in offsets for n in _label_numbers(r))


def _continues(prev: Block, cur: Block, scans=frozenset()) -> bool:
    """True when ``cur`` is the rest of a paragraph, or of a list item, that ``prev`` left unfinished (on the next
    page, or in the next column). On scanned pages the sizes only come near: OCR sizes each line to its ink."""
    if _beside_score(prev, cur):
        return False
    if not (prev.kind in ("paragraph", "item") and cur.kind == "paragraph" and prev.parts and cur.parts):
        return False
    a, b = prev.parts[-1], cur.parts[0]
    if (prev.box is None) != (cur.box is None) or (a.page == b.page and prev.box != cur.box):
        return False
    return bool(not re.search(r"[.!?:;\"”')\]]$", prev.text) and cur.text[:1].islower() and _same_size(a, b, scans)
                and (a.serif, a.bold, a.italic) == (b.serif, b.bold, b.italic))


CELL_GAP = 2.0  # font sizes between the cells of a row


def _next_cell(before: list[Block], cur: Block) -> bool:
    """``cur`` is the next cell of a table, not the rest of the text ``before`` it: it stands apart in the row of the
    last block, or opens a row under the block that opened that one."""
    if not cur.parts:
        return False
    if _in_row(before[-1], cur):
        return True
    if len(before) < 2 or not _in_row(before[-2], before[-1]):
        return False
    opened, new = before[-2].parts[0], cur.parts[0]
    return abs(opened.rect[0] - new.rect[0]) <= 1 and new.page == opened.page and new.rect[1] >= opened.rect[1]


def _in_row(left: Block, right: Block) -> bool:
    """Both are one line, side by side with a cell's gap between them."""
    if [p.lines for p in left.parts] != [1] or not right.parts or left.page != right.page:
        return False
    a, b = pymupdf.Rect(left.parts[0].rect), pymupdf.Rect(right.parts[0].rect)
    beside = min(a.y1, b.y1) - max(a.y0, b.y0) > 0.5 * min(a.height, b.height)
    return beside and b.x0 - a.x1 >= CELL_GAP * left.parts[0].size


def _same_size(a: Part, b: Part, scans) -> bool:
    """Both parts have one size; on scanned pages, sizes that come near."""
    return a.size == b.size or (a.page in scans and b.page in scans
                                and abs(a.size - b.size) <= OCR_SIZE * max(a.size, b.size))


def _absorb_fragments(blocks: list[Block], listed=frozenset()):
    """Short text pieces within a line's height above or below a formula (numerators, denominators,
    labels of a fraction) are part of that formula and must not be translated on their own."""
    for _ in range(2):  # a second pass catches stacked fractions
        formulas = _formula_rects(blocks, listed)
        for b in blocks:
            if _may_be_fragment(b) and _beside_formula(b, formulas.get(b.page, ())):
                b.kind, b.level = "formula", 0


def _formula_rects(blocks: list[Block], listed) -> dict[int, list[pymupdf.Rect]]:
    """The boxes of the formulas that can have fragments, by page."""
    by_page: dict[int, list[pymupdf.Rect]] = {}
    for b in blocks:  # a lone glyph (a dingbat beside a game's heading) is no fraction to have numerators
        if b.kind == "formula" and b.parts and len(b.text.strip()) > 1 and b.page not in listed:
            by_page.setdefault(b.page, []).append(pymupdf.Rect(b.parts[0].rect))
    return by_page


def _may_be_fragment(b: Block) -> bool:
    return b.kind in ("paragraph", "heading") and bool(b.parts) and len(b.text) <= FRAGMENT_MAX_CHARS


def _beside_formula(b: Block, formulas) -> bool:
    """The middle of ``b`` is within a line's height above or below one of ``formulas`` (boxes on its page)."""
    r = pymupdf.Rect(b.parts[0].rect)
    mid = (r.y0 + r.y1) / 2
    return any(f.y0 - max(f.height, 8) <= mid <= f.y1 + max(f.height, 8) for f in formulas)


DROP_CAP_SIZE = 2.0  # a drop capital is at least this many times the size of the text it opens


def _join_drop_caps(blocks: list[Block], words: Counter | None = None):
    """A chapter that opens with a drop capital ("Г" beside "ениальный шахматист…"): the letter goes back in
    front of its paragraph, which it belongs to, and so does its room: written over, the paragraph takes it.
    Sent apart, the model read "ениальный" as "enigmático" and "Г" as "G.". The paragraph is the one whose first
    line starts beside the letter, in a far smaller type, with a lower-case letter. The letter joins the word that
    follows unless that is a word the book writes on its own and the two together are not ("В партиях")."""
    words = words or Counter()
    for cap in [b for b in blocks if _could_be_drop_cap(b)]:
        para = _drop_cap_paragraph(cap, blocks)
        if para is not None:
            _put_in_front(cap, para, words)
            blocks[:] = [b for b in blocks if b is not cap]


def _could_be_drop_cap(cap: Block) -> bool:
    text = cap.text.strip()
    return bool(cap.translatable and cap.parts and len(text) == 1 and text.isalpha() and text.isupper())


def _drop_cap_paragraph(cap: Block, blocks: list[Block]) -> Block | None:
    """The paragraph whose first line starts beside the letter, or None."""
    c = pymupdf.Rect(cap.parts[0].rect)
    near = [b for b in blocks if _beside_drop_cap(b, cap, c)]
    return min(near, key=lambda b: abs(b.parts[0].rect[1] - c.y0)) if near else None


def _beside_drop_cap(b: Block, cap: Block, c: pymupdf.Rect) -> bool:
    return bool(b is not cap and b.page == cap.page and b.kind == "paragraph" and b.parts
                and b.text[:1].islower() and b.parts[0].size * DROP_CAP_SIZE <= cap.parts[0].size
                and abs(b.parts[0].rect[1] - c.y0) <= c.height / 2
                and c.x0 - 2 <= b.parts[0].rect[0] <= c.x1 + c.width < b.parts[0].rect[2])


def _put_in_front(cap: Block, para: Block, words: Counter) -> None:
    """The letter goes in front of its paragraph, joined to the word that follows or not."""
    text = cap.text.strip()
    first = WORD.match(para.text)
    word = first.group().lower() if first else ""
    joined = not word or words[text.lower() + word] > 0 or words[word] <= 1
    para.text = text + ("" if joined else " ") + para.text
    for part in para.parts:
        if part.page == cap.page:
            _take_room(part, cap.parts[0])


def _take_room(part: Part, cap: Part) -> None:
    """The lines of ``part`` beside the drop capital ``cap`` start where the letter does."""
    left, top, _, bottom = cap.rect
    if cap.ascent:
        bottom = top + cap.ascent  # the baseline: what the letter's font claims under it is the next line's
    boxes = [(left, *b[1:]) if b[0] > left and top < (b[1] + b[3]) / 2 < bottom else b for b in part.boxes]
    if boxes != part.boxes:
        part.boxes, part.indent = boxes, 0.0
        part.rect = (min(left, part.rect[0]), *part.rect[1:])


def _merge(blocks: list[Block], words: Counter | None = None, scans=frozenset()) -> list[Block]:
    out = []
    for b in blocks:
        # The running head of the next page sits between the halves of a paragraph the page cut, but only in the
        # page's layout: it does not end the paragraph. Nor does a box set between them.
        last = len(out)
        while last and (out[last - 1].kind == "header" or (b.box is None and out[last - 1].box is not None)):
            last -= 1
        if last and _continues(out[last - 1], b, scans) and not _next_cell(out[max(last - 2, 0):last], b):
            _join_to(out[last - 1], b, words)
        else:
            out.append(b)
    return out


def _join_to(prev: Block, b: Block, words: Counter | None) -> None:
    """``b``, the rest of ``prev``, joined to it."""
    prev.text = join_broken(prev.text, b.text, words) if prev.text.endswith("-") else f"{prev.text} {b.text}"
    prev.keep += b.keep
    prev.parts += b.parts


OCR_LINE_GAP = 0.9  # line heights: OCR lines this close under each other are one paragraph …
OCR_INDENT = 0.8  # … unless the next one is indented this much (line heights): a new paragraph starts
OCR_SIZE = 0.15  # OCR sizes of the same type differ by up to this share


GUTTER_MIN = 6  # points of empty width between two columns
WIDE_LINE = 0.6  # of the page width: such a line spans the columns
GUTTER_CROSSINGS = 0.05  # share of a page's lines that may cross its gutter (headings, running heads)
COLUMN_MIN = 0.2  # of the page width: narrower, the text beside a gutter is a label column, not a page column


def _column_order(blocks: list[Block], widths: dict[int, float]) -> list[Block]:
    """Put the blocks of a page of two columns in reading order. The PDF's order often runs across the
    columns: an OCR layer writes every line as a block of its own, top to bottom, and typesetting programs
    write the blocks as they were placed (a diagram, then the column beside it). The gutter is the widest
    empty strip in the middle of the page; blocks that cross it (a heading, a wide paragraph) separate bands,
    and each band is read column by column. A page with no gutter keeps its order."""
    out, i = [], 0
    while i < len(blocks):
        pno = blocks[i].page
        j = i
        while j < len(blocks) and blocks[j].page == pno:
            j += 1
        page_blocks = blocks[i:j]
        out += _read_columns(page_blocks, widths.get(pno, 0))
        i = j
    return out


def _boxes_whole(blocks: list[Block]) -> tuple[list[Block], dict[int, list[Block]]]:
    """The page's blocks with one in the place of all those of a box, and what each of those stands for (by its id()):
    a remark beside a column is read whole, not line by line with the column. It is as large as what the box holds:
    the box's outline and shadow may reach into the gutter."""
    held: dict = {}
    for b in blocks:
        if b.box is not None:
            held.setdefault(b.box, []).append(b)
    stands = {box: Block(id=inside[0].id, kind="box", text="", page=box.page, parts=[Part(box.page, _around(inside))])
              for box, inside in held.items()}
    units = [stands[box] if box is not None else b for b, box in ((b, b.box) for b in blocks)]
    units = list({id(u): u for u in units}.values())  # each box once, where its first text is
    return units, {id(stands[box]): _top_down(inside) for box, inside in held.items()}


def _place_on_page(b: Block) -> tuple:
    return b.parts[0].rect if b.parts else b.place


def _around(blocks: list[Block]) -> tuple:
    rects = [_place_on_page(b) for b in blocks]
    return (*(min(r[k] for r in rects) for k in (0, 1)), *(max(r[k] for r in rects) for k in (2, 3)))


def _top_down(blocks: list[Block]) -> list[Block]:
    """The blocks of a box from top to bottom (a title's strip may be written after the text under it), unless some
    stand side by side."""
    placed = sorted(blocks, key=lambda b: _place_on_page(b)[1])
    rects = [_place_on_page(b) for b in placed]
    # Boxes of lines set tight reach a little into each other.
    beside = any(b[1] < a[3] - 0.5 * min(a[3] - a[1], b[3] - b[1]) for a, b in pairwise(rects))
    return blocks if beside else placed


def _read_columns(blocks: list[Block], width: float) -> list[Block]:
    """The page's blocks in reading order, each box whole."""
    rects = [pymupdf.Rect(b.parts[0].rect) for b in blocks if b.parts]
    gutter = _gutter(rects, width) if width and len(rects) >= 2 else None
    units, held = _boxes_whole(blocks)
    if gutter is not None:
        rect = {id(b): pymupdf.Rect(b.parts[0].rect) for b in units if b.parts}
        rect |= {id(b): pymupdf.Rect(b.place) for b in units if b.place}  # pictures: they do not tell the columns
        units = _in_bands(units, rect, gutter)
    return [b for u in units for b in held.get(id(u), [u])]


def _gutter(rects: list[pymupdf.Rect], width: float) -> float | None:
    """The middle of the empty strip between the page's two columns, or None when the page has no two columns."""
    covered = _coverage(rects, width)
    # A centred heading or a running head may cross the gutter: a few lines over it still leave it a gutter.
    allowed = max(1, round(GUTTER_CROSSINGS * len(rects)))
    best = _widest_gap(covered, allowed, width)
    if best[1] - best[0] < GUTTER_MIN:
        return None
    gutter = (best[0] + best[1]) / 2
    if not _two_columns(rects, gutter, width):
        return None  # "Monday | The library opened…": labels beside their text, read row by row
    return gutter


def _coverage(rects: list[pymupdf.Rect], width: float) -> list[int]:
    """How many blocks narrower than a line across the page cover each point of its width."""
    covered = [0] * (int(width) + 1)
    for r in rects:
        if r.width < WIDE_LINE * width:
            for x in range(max(0, int(r.x0)), min(len(covered), int(r.x1) + 1)):
                covered[x] += 1
    return covered


def _widest_gap(covered: list[int], allowed: int, width: float) -> tuple[int, int]:
    """(start, end) of the widest strip in the middle of the page that at most ``allowed`` blocks cover."""
    best, run, start = (0, 0), 0, 0
    for x in range(int(0.3 * width), int(0.7 * width)):
        if covered[x] > allowed:
            run = 0
            continue
        if run == 0:
            start = x
        run += 1
        if run > best[1] - best[0]:
            best = (start, start + run)
    return best


def _reach(rects: list[pymupdf.Rect]) -> float:
    return max(r.x1 for r in rects) - min(r.x0 for r in rects)


def _two_columns(rects: list[pymupdf.Rect], gutter: float, width: float) -> bool:
    """Blocks on both sides of ``gutter``, each side wide enough to be a column of the page."""
    left = [r for r in rects if r.x1 <= gutter]
    right = [r for r in rects if r.x0 >= gutter]
    return bool(left and right) and min(_reach(left), _reach(right)) >= COLUMN_MIN * width


def _in_bands(blocks: list[Block], rect: dict, gutter: float) -> list[Block]:
    """The blocks read band by band, each band column by column."""
    first, follows = _unplaced(blocks, rect)
    placed = sorted((b for b in blocks if id(b) in rect), key=lambda b: rect[id(b)].y0)
    out = _by_band(placed, rect, gutter)
    return first + [x for b in out for x in [b, *follows.get(id(b), [])]]


def _unplaced(blocks: list[Block], rect: dict) -> tuple[list[Block], dict]:
    """A block with no place on the page (in ``rect``) stays right after the block it followed: the ones before
    any block with a place, and the ones that follow each block (by its id)."""
    first, follows, lead = [], {}, None
    for b in blocks:
        if id(b) in rect:
            lead = b
        elif lead is None:
            first.append(b)
        else:
            follows.setdefault(id(lead), []).append(b)
    return first, follows


def _by_band(placed: list[Block], rect: dict, gutter: float) -> list[Block]:
    """``placed`` (top to bottom) cut into bands by the blocks across the columns, each band column by column."""
    out, band = [], []
    for b in placed:
        r = rect[id(b)]
        if r.x0 < gutter < r.x1:  # across the columns
            out += _column_by_column(band, rect, gutter)
            band = []
            out.append(b)
        else:
            band.append(b)
    return out + _column_by_column(band, rect, gutter)


def _column_by_column(band: list[Block], rect: dict, gutter: float) -> list[Block]:
    return sorted(band, key=lambda b: (rect[id(b)].x0 >= gutter, rect[id(b)].y0))


def _ocr_paragraphs(blocks: list[Block], scans: set[int], words: Counter | None = None) -> list[Block]:
    """Join the lines of a scan's OCR layer into paragraphs. OCR programs write each line on its own, in a
    size fitted to its box, so the usual joining (same font, same size) never happens. Lines are joined by
    where they sit instead; a line of moves alone stays apart, as notation."""
    out = []
    for b in blocks:
        prev = out[-1] if out else None
        if prev and _ocr_goes_on(prev, b, scans):
            _join_to(prev, b, words)
            continue
        out.append(b)
    return out


def _beside_score(prev: Block, b: Block) -> bool:
    """One of the two is a game printed in columns."""
    return any(part.score for block in (prev, b) for part in block.parts)


def _ocr_goes_on(prev: Block, b: Block, scans: set[int]) -> bool:
    """``b`` holds the next line of the paragraph ``prev``, on the same scanned page, and neither is a line of
    moves alone."""
    if _beside_score(prev, b):
        return False
    if not (b.page in scans and prev.page == b.page and prev.kind == b.kind == "paragraph"
            and prev.parts and b.parts and not notation.is_notation_only(prev.text)
            and not notation.is_notation_only(b.text)):
        return False
    return _next_ocr_line(prev, b)


def _next_ocr_line(prev: Block, b: Block) -> bool:
    """``b`` starts right under ``prev``, side by side with it and not indented."""
    # Its last line and this one's first: Tesseract's layer holds a whole paragraph in one block.
    last, first = prev.parts[-1], b.parts[0]
    a = pymupdf.Rect(last.boxes[-1] if last.boxes else last.rect)
    c = pymupdf.Rect(first.boxes[0] if first.boxes else first.rect)
    left = min(pymupdf.Rect(p.rect).x0 for p in prev.parts)
    height = max(a.height, 1)
    return (-0.3 * height <= c.y0 - a.y1 <= OCR_LINE_GAP * height and c.x0 < a.x1 and c.x1 > a.x0
            and c.x0 <= left + OCR_INDENT * height)


def _scan_diagrams(doc, blocks: list[Block], scans: set[int]) -> list[Block]:
    """The diagrams of scanned pages, cut out of the page picture and put in reading order: right after the
    last block above it in its column (or before the first one below it). Where they are comes from
    ChessVisionOFF's detector when the PDF carries its boxes, else from ``scanned.diagram_regions``."""
    if not scans:
        return blocks
    annotated = scanned.annotated_diagrams(doc)
    by_page: dict[int, list[int]] = {}
    for i, b in enumerate(blocks):
        for pno in _pages_of(b):
            by_page.setdefault(pno, []).append(i)
    inserts: list[tuple[int, Block]] = []
    for pno in sorted(scans):
        inserts += _page_scan_diagrams(doc, blocks, by_page, pno, annotated)
    out = list(blocks)
    for at, block in reversed(sorted(inserts, key=lambda t: t[0])):  # of two at one place, the last goes in first
        out.insert(at, block)
    cut = [block for _, block in inserts]
    return [b for b in out if b in cut or not any(_shows(d, b) for d in cut)]


def _shows(diagram: Block, picture: Block) -> bool:
    """The middle of ``picture`` is in ``diagram``, cut out of the same page: the board would be there twice."""
    if picture.kind != "image" or picture.page != diagram.page:
        return False
    x0, y0, x1, y1 = picture.place
    return pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2) in pymupdf.Rect(diagram.place)


def _page_scan_diagrams(doc, blocks: list[Block], by_page: dict[int, list[int]], pno: int,
                        annotated: dict) -> list[tuple[int, Block]]:
    """(place in ``blocks``, image block) of each diagram of the scanned page ``pno``."""
    page = doc[pno - 1]
    lines = [pymupdf.Rect(p.rect) for i in by_page.get(pno, []) for p in blocks[i].parts if p.page == pno]
    regions = annotated[pno] if pno in annotated else scanned.diagram_regions(page, lines)
    return [(_diagram_place(blocks, by_page, pno, rect),
             Block(id=f"s{pno:05d}d{k}", kind="image", text="", page=pno, image=scanned.crop(page, rect),
                   image_ext="png", width=round(rect.width), place=tuple(rect)))
            for k, rect in enumerate(regions)]


def _diagram_place(blocks: list[Block], by_page: dict[int, list[int]], pno: int, rect) -> int:
    """Where a diagram of page ``pno`` goes in ``blocks``: right after the last block above it in its column, or
    before the first one below it; with no block in its column, after the page's blocks."""
    column = _column_over([(i, p) for i in by_page.get(pno, []) for p in blocks[i].parts if p.page == pno], rect)
    above = [i for i, r in column if r.y0 < rect.y0]
    below = [i for i, r in column if r.y0 >= rect.y0]
    if above:
        return max(above) + 1
    if below:
        return min(below)
    return _after_page(blocks, by_page, pno)


def _column_over(parts: list[tuple[int, Part]], rect) -> list[tuple[int, pymupdf.Rect]]:
    """(index, box) of the ``parts`` of blocks (by their index) that stand over or under ``rect``, side to side."""
    column = [(i, pymupdf.Rect(p.rect)) for i, p in parts]
    return [(i, r) for i, r in column if r.x0 < rect.x1 and r.x1 > rect.x0]


def _after_page(blocks: list[Block], by_page: dict[int, list[int]], pno: int) -> int:
    """The place right after the blocks of page ``pno``, or before those of the next pages when it has none."""
    return (max(by_page[pno]) + 1 if by_page.get(pno) else
            next((i for i, b in enumerate(blocks) if b.page > pno), len(blocks)))


DIAGRAM_DPI = 200
DIAGRAM_REACH = 1.5  # font sizes: board rows and their coordinates within this distance are one diagram


def _picture_diagrams(doc, blocks: list[Block]) -> list[Block]:
    """Give each diagram a picture of itself, for the reflowed books: as text a board is rows of glyphs.

    The rows of a board (often blocks of their own, or even one block per square) and the coordinates along its
    edges become one picture and one block: the first of its rows in reading order takes the others in."""
    order = {id(b): n for n, b in enumerate(blocks)}
    taken: set[int] = set()
    for pno, found in _diagrams_by_page(blocks).items():
        for rect, members in _boards(found):
            taken |= _picture_board(doc, pno, rect, members, found, taken, order)
    return [b for b in blocks if id(b) not in taken]


def _diagrams_by_page(blocks: list[Block]) -> dict[int, list[Block]]:
    """The placed diagram and mark blocks of each page."""
    by_page: dict[int, list[Block]] = {}
    for b in blocks:
        if b.kind in ("diagram", "mark") and b.parts:
            by_page.setdefault(b.page, []).append(b)
    return by_page


def _boards(found: list[Block]) -> list[list]:
    """[rect, blocks] of each board: diagram blocks within reach of each other are one board."""
    boards = []
    for b in (b for b in found if b.kind == "diagram"):
        rect = pymupdf.Rect(b.parts[0].rect)
        reach = DIAGRAM_REACH * b.parts[0].size
        near = [g for g in boards if (g[0] + (-reach, -reach, reach, reach)).intersects(rect)]
        for g in near:
            boards.remove(g)
            rect |= g[0]
        boards.append([rect, [b] + [x for g in near for x in g[1]]])
    return boards


def _picture_board(doc, pno: int, rect, members: list[Block], found: list[Block], taken: set[int],
                   order: dict) -> set[int]:
    """Give the board's first block the picture of the board and its coordinates, and take the others in: the ids
    of the blocks it took."""
    reach = DIAGRAM_REACH * members[0].parts[0].size
    marks = _marks_around(found, rect, reach, taken)
    for m in marks:
        rect |= pymupdf.Rect(m.parts[0].rect)
    rect = (rect + (-3, -3, 3, 3)) & doc[pno - 1].rect
    first = min(members, key=lambda b: order[id(b)])
    _give_picture(first, doc, pno, rect)
    whole = sorted(members + marks, key=lambda b: order[id(b)])
    _take_in(first, whole)
    return {id(b) for b in whole if b is not first}


def _marks_around(found: list[Block], rect, reach: float, taken: set[int]) -> list[Block]:
    """The marks (coordinates along the board's edges) within reach of the board, not yet taken by another."""
    return [m for m in found if m.kind == "mark" and id(m) not in taken
            and (rect + (-reach, -reach, reach, reach)).contains(pymupdf.Rect(m.parts[0].rect))]


def _give_picture(first: Block, doc, pno: int, rect) -> None:
    first.image = pictures.png(doc[pno - 1], rect, DIAGRAM_DPI)
    reading = positions.read(doc[pno - 1], rect)
    if reading:
        first.fen, first.board_label = reading
    first.image_ext, first.width = "png", round(rect.width)


def _take_in(first: Block, whole: list[Block]) -> None:
    """``first`` holds the parts and the text of all the blocks of its board."""
    first.parts = [p for b in whole for p in b.parts]
    first.text = "\n".join(b.text for b in whole if b.text)


def extract(path, picture_text: bool = True) -> Book:
    """``picture_text``: read the text drawn inside pictures too (``picturetext``), with Tesseract."""
    path = Path(path)
    doc = pymupdf.open(path)
    page_dicts, turned, read_again = _page_dicts(doc)
    all_spans = _all_spans(page_dicts)
    figurines = chessfonts.lone_piece_fonts(all_spans)
    chessbase = chessfonts.chessbase_fonts(all_spans)
    scans = _scanned_pages(doc)
    for pno in scans:
        scores.put_together(page_dicts[pno - 1])
    listed = contents.contents_pages(page_dicts) - scans
    symbolic = _symbolic(page_dicts, listed, chessbase)
    shapes = {**font_shapes(doc), **type3_shapes(doc, page_dicts)}
    words = book_words(page_dicts)
    _tidy(doc, page_dicts, listed)
    raw = list(_raw_blocks(doc, page_dicts, symbolic, shapes, figurines, scans, words, chessbase, listed))
    raw = _without_page_dressing(raw, len(doc))
    blocks = _blocks(_with_headers(raw, len(doc)))
    blocks = _arranged(doc, blocks, page_dicts, scans, listed, words, picture_text)
    _rejoin_split_words(blocks, words)
    _find_runs(blocks)
    book = Book(source=str(path), title=_title(doc, blocks, path), author=_author(doc), blocks=blocks, scanned_pages=scans,
                contents_pages=listed, sideways=turned, retyped_pages=read_again)
    titles.mark(book, _bookmarks(path))
    meta = doc.metadata or {}
    book.warnings += [*_scan_warnings(blocks, scans), *_source_warnings(doc, blocks, meta),
                      *_ocr_warnings(doc, all_spans, meta)]
    return book


def _bookmarks(path: Path) -> list:
    """The PDF's bookmarks, read from a document of their own: reading them keeps the file open, and locked on
    Windows, until the document is closed."""
    with pymupdf.open(path) as doc:
        return doc.get_toc()


SOFT_HYPHEN = re.compile(r"(?<=[^\W\d_])\u00ad(?=[^\W\d_])")  # after a letter: chess fonts have a piece for its code
LAST_HYPHEN = re.compile(r"(?<=[^\W\d_])\u00ad(?=\s*$)")
NOT_DRAWN = re.compile("[\u200b\u2060\ufeff]")  # zero-width spaces


def _plain_hyphens(content):
    """Hyphens as "-", whatever character the font has for them, and no characters that draw nothing. The soft hyphen
    that ends a line is the one that is drawn: the word goes on in the next line."""
    for b in content["blocks"]:
        for line in b.get("lines", ()):
            for s in line["spans"]:
                s["text"] = re.sub(r"(?<=\w)\u2010", "-", NOT_DRAWN.sub("", SOFT_HYPHEN.sub("", s["text"])))
            for s in line["spans"][-1:]:
                s["text"] = LAST_HYPHEN.sub("-", s["text"])


DOUBLED = 0.15  # font sizes: a line drawn again this near makes it look bold, or casts a shadow


def _drop_doubled(content):
    """Leave out each line drawn a second time in (nearly) the same place."""
    seen: dict[str, list] = {}

    def again(line) -> bool:
        text = "".join(s["text"] for s in line["spans"]).strip()
        near = DOUBLED * max(s["size"] for s in line["spans"])
        boxes = seen.setdefault(text, [])
        doubled = len(text) > 1 and any(all(abs(p - q) <= near for p, q in zip(line["bbox"], box)) for box in boxes)
        boxes.append(line["bbox"])
        return doubled

    for b in content["blocks"]:
        if "lines" in b:
            b["lines"] = [l for l in b["lines"] if l["spans"] and not again(l)]
    content["blocks"] = [b for b in content["blocks"] if b.get("lines", True)]


def _page_dicts(doc) -> tuple[list[dict], dict[int, int], set[int]]:
    """What each page of ``doc`` holds, the pages found lying on their side, which are upright in ``doc`` from here on
    (``sideways``), and those whose moves were read again (``retyped``)."""
    page_dicts = [page.get_text("dict", sort=True) for page in doc]
    turned = sideways.found(page_dicts)
    sideways.turn(doc, turned)
    for pno in turned:
        page_dicts[pno - 1] = doc[pno - 1].get_text("dict", sort=True)
    words = {i: words for i, words in retyped.read_again(doc, textocr.reading(doc)).items() if i + 1 not in turned}
    for i, content in retyped.put_right(doc, words, layers.book_words(doc, list(words))).items():
        page_dicts[i] = content
    for page, content in zip(doc, page_dicts, strict=True):
        drop_annotation_text(page, content)
        _plain_hyphens(content)
        _drop_doubled(content)
    known = {}  # figurines and signs drawn as pictures inside the text become characters again
    for content in page_dicts:
        glyph_images.put_in_lines(content, glyph_images.glyphs_in(content, known))
    return page_dicts, turned, {i + 1 for i in words}


def _all_spans(page_dicts) -> list[tuple[str, str]]:
    """(font, text) of every span of the book."""
    return [(s["font"], s["text"]) for d in page_dicts for b in d["blocks"] for l in b.get("lines", [])
            for s in l["spans"]]


def _scanned_pages(doc) -> set[int]:
    return {pno for pno, page in enumerate(doc, start=1) if scanned.is_scanned(page)}


def _symbolic(page_dicts, listed, chessbase) -> set[str]:
    """The fonts of symbols (mathematics). Figurine fonts hold few letters, but they set chess notation."""
    letters = [pair for pno, d in enumerate(page_dicts, start=1)
               for pair in contents.spans_of(d, dots=pno not in listed)]
    return {f for f in symbolic_fonts(letters) if not chessfonts.is_figurine_font(f)} - {
        _base_name(f) for f in chessbase}


def _tidy(doc, page_dicts, listed):
    """Lines of a font drawn taller than it is, and the tabs of contents pages, made what they look like."""
    for content in page_dicts:
        contents.trim_tall_lines(content)
    for pno in listed:
        contents.drop_tabs(page_dicts[pno - 1], contents.page_chars(doc[pno - 1]))


DRESSING_SHARE = 0.1  # of the pages, and at least 3: a picture in the same place on so many is no illustration


def _without_page_dressing(raw: list[dict], pages: int) -> list[dict]:
    """``raw`` without the pictures of the page's design (a paper texture, a logo beside the page number): a book
    typeset anew had one of each before the text of every page."""
    seen = defaultdict(set)
    keys = [(hash(r["image"]), *map(round, r["place"])) if "image" in r else None for r in raw]
    for r, key in zip(raw, keys):
        seen[key].add(r["page"])
    enough = max(3, pages * DRESSING_SHARE)
    return [r for r, key in zip(raw, keys) if key is None or len(seen[key]) < enough]


def _with_headers(raw: list[dict], pages: int) -> list[dict]:
    """``raw`` with its running headers marked: they are translated in place. Bare page numbers are dropped."""
    furniture = _furniture_keys(raw, pages)
    offsets = _page_offsets(raw, pages)
    for r in raw:
        r["header"] = _is_furniture(r, furniture, offsets)
    _same_place_as_heads(raw)
    return [r for r in raw if not (r["header"] and not any(c.isalpha() for c in r["text"]))]


def _is_prose(r: dict) -> bool:
    """A text whose size says what the book's text and titles are set in: not that of a board in a diagram font."""
    return bool(r["text"]) and _kind(r, [])[0] in ("paragraph", "item")


def _body_size(raw: list[dict]) -> float:
    """The size most of the text is set in."""
    sizes = Counter()
    for r in raw:
        if _is_prose(r):
            sizes[r["size"]] += len(r["text"])
    return sizes.most_common(1)[0][0] if sizes else 0


def _heading_sizes(raw: list[dict]) -> list[float]:
    """The sizes, largest first, of text set larger than the body: level 1 is the largest. Those only letters
    standing alone have (drop capitals, the letters of an index) come after the titles'."""
    body = _body_size(raw)
    large = [r for r in raw if _is_prose(r) and r["size"] >= body * HEADING_RATIO]
    titles = {r["size"] for r in large if len(r["text"].strip()) > 1}
    return sorted(titles, reverse=True) + sorted({r["size"] for r in large} - titles, reverse=True)


KINDS = (("mono", "code"), ("figure", "figure"), ("diagram", "diagram"), ("formula", "formula"), ("mark", "mark"),
         ("header", "header"), ("marker", "item"))  # the first that holds decides


def _kind(r: dict, heading_sizes: list[float]) -> tuple[str, int]:
    for flag, kind in KINDS:
        if r[flag]:
            return kind, 0
    if r["size"] in heading_sizes and len(r["text"]) < 200 and not r["part"].score:
        return "heading", heading_sizes.index(r["size"]) + 1
    return "paragraph", 0


def _blocks(raw: list[dict]) -> list[Block]:
    heading_sizes = _heading_sizes(raw)
    blocks = []
    for n, r in enumerate(raw):
        if "image" in r:
            blocks.append(Block(id=f"b{n:05d}", kind="image", text="", page=r["page"], image=r["image"],
                                image_ext=r["ext"], width=round(r["width"]), place=r["place"]))
            continue
        kind, level = _kind(r, heading_sizes)
        blocks.append(Block(id=f"b{n:05d}", kind=kind, text=r["text"], page=r["page"], level=level,
                            keep=r["keep"], marker=r["marker"], parts=[r["part"]]))
    return blocks


def _pages_of(b: Block) -> set[int]:
    """The pages a block is on: a paragraph may go on over the next ones."""
    return {b.page} | {p.page for p in b.parts}


def _layered(blocks: list[Block], scans) -> set[int]:
    """The scanned pages with a text layer to translate."""
    return {pno for b in blocks if b.translatable for pno in _pages_of(b) if pno in scans}


def _arranged(doc, blocks, page_dicts, scans, listed, words, picture_text: bool) -> list[Block]:
    """The blocks in reading order, the halves of a paragraph joined, and the diagrams and titles drawn as
    pictures found."""
    _absorb_fragments(blocks, listed)
    frames.place(doc, blocks, listed | scans)
    blocks = _column_order(blocks, {pno: page.rect.width for pno, page in enumerate(doc, start=1)})
    blocks = _ocr_paragraphs(blocks, scans, words)
    blocks = _merge(blocks, words, scans)
    _join_drop_caps(blocks, words)
    _mark_centred(blocks, page_dicts, listed)
    frames.centre(blocks)
    blocks = _picture_diagrams(doc, blocks)
    # Only the pages that got a text layer are translated: a page without one stays out, diagrams and all.
    blocks = _scan_diagrams(doc, blocks, _layered(blocks, scans))
    # Titles drawn as pictures, on the pages written over in place (a book typeset anew keeps its pictures).
    if picture_text and not _layered(blocks, scans) and any(b.translatable for b in blocks):
        blocks = picturetext.find(doc, blocks)
    return blocks


_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


# What a program writes for the title of its own accord: "Microsoft Word - chapter1.doc", "Untitled", "book.indd".
_NO_TITLE = re.compile(r"^(microsoft word\b.*|untitled.*|.*\.(docx?|rtf|indd|qxp?d?|tex|dvi|ps|pdf|pmd|p65))$", re.I)


_NO_AUTHOR = re.compile(r"^(unknown|desconhecid[oa]|anonymous|admin(istrator|istrador)?|user|owner)$", re.I)


def _metadata(doc, key: str) -> str:
    return _CONTROL.sub("", (doc.metadata or {}).get(key) or "").strip()  # some are padded with NULs, no XML takes them


def _author(doc) -> str:
    author = _metadata(doc, "author")
    return "" if _NO_AUTHOR.match(author) else author


def _title(doc, blocks: list[Block], path: Path) -> str:
    title = _metadata(doc, "title")
    if _NO_TITLE.match(title):
        title = ""
    return title or next((b.text for b in blocks if b.kind == "heading"), path.stem)


def _scan_warnings(blocks: list[Block], scans) -> list[str]:
    # A title read in the picture of a cover does not make its page a scan to typeset anew (``Book.scanned``).
    layered = _layered([b for b in blocks if b.kind != "picture"], scans)
    out = []
    if layered:
        out.append(f"{len(layered)} pages are scans with an OCR text layer: the translation is typeset "
                   "anew (EPUB and a new PDF), because the scanned words cannot be erased")
    if layered and len(scans) > len(layered):
        out.append(f"{len(scans) - len(layered)} scanned pages have no text layer and are left out of the "
                   "translation")
    return out


def _source_warnings(doc, blocks: list[Block], meta: dict) -> list[str]:
    if (meta.get("producer") or "").startswith(scanned.CHESSVISIONOFF):
        return ["the text layer comes from ChessVisionOFF, which writes figurines as English letters "
                "(♘ as N): writing the moves as figurines (--notation figurine) puts them back"]
    if not any(b.translatable for b in blocks) and any(scanned.picture_cover(p) >= scanned.SCAN_COVER for p in doc):
        return ["this PDF is a scan with no text to translate: install Tesseract (the free OCR "
                "program) and Ratica reads its pages itself, or give it a text layer first, e.g. with "
                "ChessVisionOFF (cvoff-texto-pesquisavel book.pdf --piso 0), and translate that PDF"]
    return []


def _ocr_warnings(doc, all_spans, meta: dict) -> list[str]:
    read_here = textocr.reading(doc)
    if read_here:
        figurines = ("its figurines were read again with ChessVisionOFF's glyph model, but some moves may still "
                     "be wrong" if read_here.get("glifos") else
                     "chess notation read from a scan is often wrong (a figurine read as a letter, 1 as l: put "
                     "ChessVisionOFF's glyph model in Ratica's models folder to read the figurines)")
        return [f"the scanned pages were read here with Tesseract ({read_here.get('lingua')}): "
                f"{figurines}, and the translation keeps those errors"]
    ocr = chessfonts.ocr_layer({_base_name(f) for f, _ in all_spans},
                               " ".join(filter(None, (meta.get("producer"), meta.get("creator")))))
    if ocr:
        return [f"the text of this PDF comes from an OCR program ({ocr}): chess notation in it is "
                "often misread, and the translation keeps those errors"]
    return []
