"""Scans that an OCR program set anew in type of its own (Acrobat's ClearScan): the letters seen on the page are the
text itself, in fonts cut from the scan ("Fd708303"), so the page is no picture and its layout can be kept. What the
text says is another matter: a figurine is whatever letters the program took it for ("lt::lxd5" for ♘xd5).

Taking such text off would leave the page blank, so nothing is taken off. The pages are read again (``textocr``), the
words read are kept in Ratica's copy of the PDF with their places, and ``extract`` puts the moves, the numbers and the
signs of that reading where the page's own text has them garbled (``correct``). The prose stays the program's own, word
by word: only whole words change, never a part of one.

The fonts cut from the scan do not say that they are bold either, and one font may hold bold and regular letters: how
thick each word is drawn tells it (``_mark_bold``).
"""
import re
from collections import Counter, defaultdict

import numpy as np
import pymupdf

from . import chessfonts, layers, notation

READ = "relidas"  # in Ratica's copy: the words read again, by page (0-based)
MOST = 0.5  # of a page's letters, set in such fonts: the page is one of these
OVERLAP = 0.3  # of the narrower of two words: they are the same print, read twice
OFF_LINE = 0.5  # line heights: a word read this far from the middle of a line is not on it
SPECK = 0.7  # of the line's size: smaller type is no word of its own
BESIDE = 3  # line heights: a move the page's text lacks is put into the line that ends this near
WORD = re.compile(r"[^\W\d_]{2,}")
SPACES = " \u00a0"
NO_SPACES = str.maketrans("", "", SPACES + "\u00ad")
MOVES = ("move", "broken", "result", "placement")
# A move of a pawn, or a square, and what may come before it besides the number of the move, however that was read.
PAWN = re.compile(r"(?:[a-h][x:×])?([a-h][1-8])")
BEFORE_PAWN = re.compile(r"[(\[]?(?:[\dlIiOoSsB|]{1,3}(?=\s*[.•…]))?[\s.•…]*(?:[a-h]?[x:×])?")
PIECE = re.compile(rf"[{notation.FIGURINES}{notation.PIECES}]")
HALF_MOVE = re.compile(rf"(\S*[{notation.FIGURINES}])([x:×]?[a-h])\D\S*")
SQUARE_LAST = re.compile(r"([x:×]?[a-h])[1-8][^\w\s]*$")
NUMBER_FIRST = re.compile(r"\(?\d{1,3}\s?[.…]+\s?")  # "12." of "12.tt:lf3"
NOT_MOVE = re.compile(r"[\d\s(.…]*")  # the number of a move, and what is round it
CHECK_LAST = re.compile(r"([+#†‡])[!?.,;:)\]]*$")
SQUARE_END = re.compile(r"(?<=[a-h][1-8])([!?.,;:)\]]*)$")
ONLY_NUMBER = re.compile(r"[(\[]?\d{1,4}[.,:;)\]…]*|[.…]{2,}")  # "12." "1921)" "..."


def is_cut_from_scan(font: str) -> bool:
    return bool(chessfonts.is_clearscan_font(font))


def pages(doc, among=None) -> list[int]:
    """The pages (0-based), of ``among`` if given, most of whose letters are set in fonts cut from the scan, and seen."""
    return [i for i in (range(len(doc)) if among is None else among) if _is_retyped(doc[i])]


def has_cut_fonts(page) -> bool:
    return any(is_cut_from_scan(f[3].split("-")[0]) for f in page.get_fonts())


def _is_retyped(page) -> bool:
    if page.rotation or not has_cut_fonts(page):
        return False
    count = Counter()
    for span in page.get_texttrace():
        count[is_cut_from_scan(span["font"]) and span["type"] != 3] += len(span["chars"])
    return count[True] > MOST * count.total()


def in_points(words, picture, page) -> list[list]:
    """The ``words`` read on the page's ``picture`` (``glyph_ocr.words_as_read``) as they are kept in the copy: [x0, y0,
    x1, y1, word], in points of ``page``."""
    down, across = (size / pixels for size, pixels in zip((page.rect.height, page.rect.width), picture.shape))
    return [[round(x0 * across, 1), round(y0 * down, 1), round(x1 * across, 1), round(y1 * down, 1), word]
            for (x0, y0, x1, y1), word in words]


def read_again(doc, told: dict | None) -> dict[int, list[list]]:
    """The words read again in a copy, by page (0-based), from what it says of itself (``textocr.reading``)."""
    try:
        return {int(i): [[*map(float, word[:4]), str(word[4])] for word in words]
                for i, words in (told or {}).get(READ, {}).items() if words and 0 <= int(i) < len(doc)}
    except (AttributeError, IndexError, TypeError, ValueError):
        return {}  # a damaged or foreign file


def put_right(doc, read: dict[int, list[list]], known: set[str] = frozenset()) -> dict[int, dict]:
    """The pages of ``read`` (0-based, the words read again on each) as ``get_text("dict")`` gives them, with the moves of
    the new reading in place of what the page's own text has there, and the words printed in bold marked so. ``known`` are
    the book's words (``layers.book_words``), which stay."""
    contents = {}
    for i, words in read.items():
        contents[i] = content = doc[i].get_text("rawdict", sort=True)
        correct(content, words, known)
        _weigh(doc[i], content)  # the characters, which take much room, are let go of here
    _mark_bold(contents.values())
    return contents


def correct(content: dict, read: list[list], known: set[str] = frozenset()) -> None:
    """Put the moves of the words ``read`` again in place of what ``content`` (a page's ``get_text("rawdict")``) has
    there."""
    for block in content["blocks"]:
        if "lines" in block:
            block["lines"] = _whole_lines(block["lines"], read)
    lines = _lines(content)
    for line, words in _by_line(lines, read).items():
        _correct_line(lines[line], words, known)


def _lines(content: dict) -> list[dict]:
    return [line for b in content["blocks"] for line in b.get("lines", ())]


def _whole_lines(lines: list[dict], read: list[list]) -> list[dict]:
    """The lines of a block, those put together that one word read is printed across ("1" and "... 'it>h8" of
    "1...♔h8")."""
    out: list[dict] = []
    for line in lines:
        mate = next((m for m in out if _one_word_across(m, line, read)), None)
        if mate is None:
            out.append(line)
            continue
        mate["spans"] = sorted([*mate["spans"], *line["spans"]], key=lambda s: s["bbox"][0])
        mate["bbox"] = tuple(pymupdf.Rect(mate["bbox"]) | pymupdf.Rect(line["bbox"]))
    return out


def _one_word_across(a: dict, b: dict, read: list[list]) -> bool:
    if not (_level(a) and _level(b)) or abs(_middle(a["bbox"]) - _middle(b["bbox"])) > OFF_LINE * _height(a["bbox"]):
        return False
    (left, right) = sorted((a["bbox"], b["bbox"]))
    return any(_on_line(word, a["bbox"]) and word[0] < left[2] - 1 and word[2] > right[0] + 1
               and word[0] < right[0] and word[2] > left[2] for word in read)


def _level(line: dict) -> bool:
    return abs(line["dir"][0] - 1) < 0.01 and _height(line["bbox"]) > 0


def _middle(box) -> float:
    return (box[1] + box[3]) / 2


def _height(box) -> float:
    return box[3] - box[1]


def _on_line(word, box) -> bool:
    return abs(_middle(word) - _middle(box)) <= OFF_LINE * _height(box)


def _by_line(lines: list[dict], read: list[list]) -> dict[int, list[list]]:
    """The words read on each line (its index)."""
    found = defaultdict(list)
    for word in read:
        best = None
        for i, line in enumerate(lines):
            box = line["bbox"]
            if not _level(line) or not _on_line(word, box):
                continue
            apart = max(box[0] - word[2], word[0] - box[2])  # below 0 when they overlap, by how much
            if apart <= BESIDE * _height(box):
                place = max(apart, 0), abs(_middle(word) - _middle(box)), apart
                best = min(best or (place, i), (place, i))
        if best:
            found[best[1]].append(word)
    return found


def _correct_line(line: dict, read: list[list], known: set[str]) -> None:
    chars = [(c, n) for n, span in enumerate(line["spans"]) for c in span["chars"]]
    printed = _words(chars)
    read = sorted(read)
    for old, new in reversed(_same_print(chars, printed, read)):  # from the end: the places before stay
        text = " ".join(word[4] for word in new)
        if not old:
            if _is_move(text):
                _put_in(chars, printed, new, text)
        elif new:
            start, end = old[0][0], old[-1][1]
            was = "".join(c["c"] for c, _ in chars[start:end])
            better = _better(was, text, known)
            if better != was:
                span = _span_of(line, chars, start, end)
                box = pymupdf.Rect(chars[start][0]["bbox"]) | pymupdf.Rect(chars[end - 1][0]["bbox"])
                chars[start:end] = [({**chars[start][0], "c": better, "bbox": tuple(box)}, span)]
    _share_out(line, chars)


def _span_of(line: dict, chars, start: int, end: int) -> int:
    """The span whose type the word ``start:end`` is set in: the one that takes most of it, but for specks of other
    sizes, which the program took parts of a figurine, or its dots, for."""
    def most(some) -> int:
        taken = Counter()
        for c, n in some:
            taken[n] += _height(c["bbox"])  # not the count: a line may have more specks than letters
        return taken.most_common(1)[0][0]

    least = SPECK * line["spans"][most(chars)]["size"]
    return most([(c, n) for c, n in chars[start:end] if line["spans"][n]["size"] >= least] or chars[start:end])


def _words(chars: list[tuple[dict, int]]) -> list[tuple[int, int]]:
    """Where each word of the line starts and ends in ``chars``."""
    words, start = [], None
    for i, (c, _) in enumerate([*chars, ({"c": " "}, 0)]):
        if c["c"] in SPACES:  # not ``isspace``: a figurine may have a control code
            if start is not None:
                words.append((start, i))
            start = None
        elif start is None:
            start = i
    return words


def _same_print(chars, printed: list[tuple[int, int]], read: list[list]) -> list[tuple[list, list]]:
    """The words of the line and the words read, put together where they are the same print: (words of the line, words
    read) from left to right, either of them empty where the other has nothing."""
    ends = [(min(c["bbox"][0] for c, _ in chars[a:b]), max(c["bbox"][2] for c, _ in chars[a:b])) for a, b in printed]
    groups: list[tuple[set, set]] = []
    for n, word in enumerate(read):
        on = {i for i, (x0, x1) in enumerate(ends)
              if min(x1, word[2]) - max(x0, word[0]) > OVERLAP * min(x1 - x0, word[2] - word[0])}
        new = {n}
        if on:  # the groups never cross: each is put right by itself
            shared = next((g for g, (old, _) in enumerate(groups) if old and max(old) >= min(on)), len(groups))
            for old, others in groups[shared:]:
                on |= old
                new |= others
            del groups[shared:]
        groups.append((on, new))
    return [([printed[i] for i in range(min(on), max(on) + 1)] if on else [], [read[n] for n in sorted(new)])
            for on, new in groups]


def _is_move(text: str) -> bool:
    return any(kind in MOVES for kind, *_ in notation.tokens(text)) and notation.is_notation_only(text)


def _better(was: str, text: str, known: set[str]) -> str:
    """What the line says where its text has ``was`` and the new reading ``text``: the reading's moves, numbers and
    signs, and else the line's own."""
    if was.translate(NO_SPACES) == text.translate(NO_SPACES):  # the same but for its spaces: "1 92 1" is "1921"
        return text if notation.is_notation_only(text) or ONLY_NUMBER.fullmatch(text) else was
    if was.isdigit() and text.isdigit():
        return was  # two whole numbers: a digit too faint to be read is the likelier mistake
    had = Counter(w.lower() for w in layers.WORD.findall(was) if w.lower() in known)
    if had - Counter(w.lower() for w in layers.WORD.findall(text)):
        return was  # a word of the book would be lost
    if ONLY_NUMBER.fullmatch(text):
        return text if _number_like(was) else was
    if not any(kind in MOVES for kind, *_ in notation.tokens(text)):
        if not any(c in text for c in notation.FIGURINES):
            return was
        text = _with_square(was, text)
    if _piece_lost(was, text):
        return was  # seen to be garbled, which a pawn's move in its place would not be
    text = _with_ends(was, text)
    strange = {w.lower() for w in layers.WORD.findall(text)} - {w.lower() for w in layers.WORD.findall(was)}
    return was if strange else text


def _number_like(was: str) -> bool:
    """The line's text may be a number read badly: it is no move, no result and no word ("I", "a")."""
    if _is_move(was):
        return False
    return any(c.isdigit() for c in was) or not any(c.isalpha() and c not in "l" for c in was) and was != "l"


def _with_ends(was: str, text: str) -> str:
    """The reading's move with the number before it and the check after it that only the line's own text has."""
    number, check, last = NUMBER_FIRST.match(was), CHECK_LAST.search(was), SQUARE_END.search(text)
    if number and not any(c.isdigit() for c in NOT_MOVE.match(text)[0]):
        text = number[0] + text.lstrip("(.… ")
    if check and last:
        text = text[:len(text) - len(last[1])] + check[1] + last[1]
    return text


def _with_square(was: str, text: str) -> str:
    """The reading's piece with the square of the line's own text, when only the square's rank was misread in it
    ("♗xed;" for "i..xe4;" is ♗xe4)."""
    piece, square = HALF_MOVE.fullmatch(text), SQUARE_LAST.search(was)
    return piece[1] + square[0] if piece and square and piece[2] == square[1] else text


def _piece_lost(was: str, text: str) -> bool:
    """The reading has a pawn's move or a bare square where the line's text has something in the piece's place ("g5" for
    "tt:lg5", which is ♘g5)."""
    bare = PAWN.search(text)
    if not bare or PIECE.search(text):
        return False
    at = was.find(bare[1])
    return at > 0 and not BEFORE_PAWN.fullmatch(was[:at])


def _put_in(chars, printed: list[tuple[int, int]], new: list[list], text: str) -> None:
    """A move the line's text lacks, put between its words where it is printed."""
    if not chars:
        return
    x0, y0, x1, y1 = new[0][0], chars[0][0]["bbox"][1], new[-1][2], chars[0][0]["bbox"][3]
    after = next((a for a, _ in printed if chars[a][0]["bbox"][0] >= x0), None)
    if after is None:
        at, piece = len(chars), " " + text
    else:
        at, piece = after, text + " "
    near, span = chars[min(at, len(chars) - 1)]
    chars.insert(at, ({**near, "c": piece, "bbox": (x0, y0, x1, y1)}, span))


def _share_out(line: dict, chars: list[tuple[dict, int]]) -> None:
    """The line's characters given back to its spans, and the boxes of what grew."""
    spans = []
    for c, n in chars:
        span = line["spans"][n]
        if not spans or spans[-1][0] != n:
            spans.append((n, {**span, "chars": []}))
        spans[-1][1]["chars"].append(c)
    line["spans"] = [s for _, s in spans]
    for s in line["spans"]:
        box = pymupdf.Rect(s["bbox"]) if len(spans) == len({n for n, _ in spans}) else pymupdf.Rect()
        for c in s["chars"]:
            box |= pymupdf.Rect(c["bbox"])
        s["bbox"] = tuple(box)
        line["bbox"] = tuple(pymupdf.Rect(line["bbox"]) | box)


WEIGH_DPI = 300
WEIGH_LETTERS = 2  # a word with fewer letters, digits and figurines is not weighed …
SURE_LETTERS, VERY = 3, 0.1  # … and one with fewer than these is only sure this much further off
REGULAR = 20  # percentile of the book's words, from the thinnest, that is surely printed in its regular type
THIN, BOLD, THICK = 1.15, 1.2, 1.25  # times as thick: surely not bold below the first, surely bold above the last
LARGER = 1.3  # type this many times the size of the book's is a title's, whose strokes are thicker in proportion


def _weigh(page, content: dict) -> None:
    """Each span's text, in "pieces" (a word or what parts two, and how thick it is drawn, None when that is not known)
    in place of its characters."""
    pix = page.get_pixmap(dpi=WEIGH_DPI, colorspace=pymupdf.csGRAY)
    gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
    for line in _lines(content):
        for span in line["spans"]:
            chars, span["pieces"], at = span.pop("chars"), [], 0
            for start, end in [*_words([(c, 0) for c in chars]), (len(chars), len(chars))]:
                span["pieces"].append(("".join(c["c"] for c in chars[at:start]), None))
                word, at = "".join(c["c"] for c in chars[start:end]), end
                if word:
                    box = pymupdf.Rect()
                    for c in chars[start:end]:
                        box |= pymupdf.Rect(c["bbox"])
                    span["pieces"].append((word, _thickness(_cut(gray, box), word)))


def _cut(gray: np.ndarray, box) -> np.ndarray:
    """The ink (true) in the box, in points, of the page's picture."""
    x0, y0, x1, y1 = (max(0, int(v * WEIGH_DPI / 72)) for v in box)
    part = gray[y0:y1 + 1, x0:x1 + 1]
    if not part.size or int(part.max()) - int(part.min()) < 64 or np.median(part) < 128:  # nothing, or light on dark
        return np.zeros((0, 0), bool)
    return part < (int(part.min()) + int(part.max())) / 2  # a page may be printed in gray


def _type_size(line: dict) -> float:
    """The size most of the line is set in, as the PDF says it: how tall the line is drawn would not do, for a "g" or a
    figurine makes a short line taller than the others ("20...♗g6")."""
    sizes = Counter()
    for span in line["spans"]:
        sizes[span["size"]] += sum(len(text.strip()) for text, _ in span["pieces"])
    return sizes.most_common(1)[0][0] if sizes else 0


def _thickness(ink: np.ndarray, word: str) -> float | None:
    """How thick the strokes of a word are: its ink for the length of its outline. A figurine, which is solid in any
    type, is left out: it is the widest glyph of its move."""
    if not ink.size or _signs(word) < WEIGH_LETTERS:
        return None
    figurines = sum(c in notation.FIGURINES for c in word)
    if figurines:
        edges = np.flatnonzero(np.diff(np.pad(ink.any(axis=0).astype(np.int8), 1)))
        glyphs = sorted(zip(edges[::2], edges[1::2]), key=lambda g: g[0] - g[1])
        if len(glyphs) <= figurines:
            return None
        ink = ink.copy()
        for start, end in glyphs[:figurines]:
            ink[:, start:end] = False
    inked = np.pad(ink, 1).astype(np.int8)
    outline = np.count_nonzero(np.diff(inked, axis=0)) + np.count_nonzero(np.diff(inked, axis=1))
    return 2 * np.count_nonzero(ink) / outline if outline else None


def _mark_bold(contents) -> None:
    """The spans' text again, a span for each run of words of one weight, those in bold with its flag."""
    lines = [line for content in contents for line in _lines(content)]
    weighed = [(t, _type_size(line)) for line in lines for s in line["spans"] for _, t in s["pieces"] if t]
    thin = np.percentile([t for t, _ in weighed], REGULAR) if weighed else 1
    usual = np.median([size for _, size in weighed]) if weighed else 1
    for line in lines:
        size = _type_size(line) / usual
        scale = thin * (size if size > LARGER else 1)
        pieces = [(text, n, t and t / scale) for n, s in enumerate(line["spans"]) for text, t in s.pop("pieces") if text]
        spans: list[tuple[int, bool, dict]] = []
        for (text, n, _), bold in zip(pieces, _bold([(text, t) for text, _, t in pieces])):
            if not spans or spans[-1][:2] != (n, bold):
                span = line["spans"][n]
                spans.append((n, bold, {**span, "text": "", "flags": span["flags"] | pymupdf.TEXT_FONT_BOLD * bold}))
            spans[-1][2]["text"] += text
        line["spans"] = [s for *_, s in spans]


def _signs(word: str) -> int:
    return sum(c.isalnum() or c in notation.FIGURINES for c in word)


def _bold(pieces: list[tuple[str, float | None]]) -> list[bool]:
    """Which pieces of a line are bold, from how many times as thick as the regular type each is. One that is not weighed,
    or is between the two, is as the nearest sure one of the line."""
    sure = {}
    for i, (word, thick) in enumerate(pieces):
        more = VERY if _signs(word) < SURE_LETTERS else 0
        if thick and not THIN - more < thick < THICK + more:
            sure[i] = thick >= BOLD
    return [sure[min(sure, key=lambda j: (abs(i - j), j))] if sure else bool(thick and thick >= BOLD)
            for i, (_, thick) in enumerate(pieces)]
