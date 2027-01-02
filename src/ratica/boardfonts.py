"""Chess diagrams set in a diagram font (Chess Merida, Leipzig, Cases…) instead of pictures.

A diagram in a font is ten lines of text: a few hundred bytes, against 30 to 70 KB for its picture, and sharp
at any size. The fonts of Armando Marroquin's family (and those made after them) share one layout:

    white pieces   p n b r q k  on a light square,  P N B R Q K  on a dark one
    black pieces   o m v t w l  on a light square,  O M V T W L  on a dark one
    empty squares  space        light,              +            dark
    double frame   ! " #  top,  $ %  sides,  / ( )  bottom
                   with coordinates: à…ç (0xE0-0xE7) the left side with the ranks 1 to 8, è…ï (0xE8-0xEF) the bottom
    single frame   1 2 3  top,  4 5  sides,  7 8 9  bottom
                   with coordinates: À…Ç (0xC0-0xC7) the left side with the ranks 1 to 8, È…Ï (0xC8-0xCF) the bottom

Each set of coordinates carries the line of its own frame: the single ones beside a double frame give a board
with a thin line on two sides and a thick one on the other two. The frame (double, single or none) and the
coordinates are a choice; a font that lacks the characters of one of them does not offer it.

Ratica does not ship these fonts: it uses the ones installed on the computer, or a font file given by path,
after checking that the font draws every character of that layout. Most of them are old "symbol" fonts whose
characters sit at U+F020-F0FF; ``unicode_font`` gives a copy that answers for the plain ASCII codes too, so
PDF and EPUB readers find the glyphs.
"""

import os
import re
import struct
import sys
from functools import cache
from pathlib import Path

PIECE_CHARS = {"P": "p", "N": "n", "B": "b", "R": "r", "Q": "q", "K": "k",
               "p": "o", "n": "m", "b": "v", "r": "t", "q": "w", "k": "l"}  # FEN letter -> char on a light square
LIGHT, DARK = " ", "+"
SQUARES = "".join(PIECE_CHARS.values()) + "".join(PIECE_CHARS.values()).upper() + DARK


class Frame:
    """The characters of one frame: its edges and corners, and where its coordinates start ("1" and "a")."""

    def __init__(self, top: str, sides: str, bottom: str, ranks: int, files: int):
        self.top, self.sides, self.bottom, self.ranks, self.files = top, sides, bottom, ranks, files

    @property
    def edges(self) -> str:
        return self.top + self.sides + self.bottom

    @property
    def coordinates(self) -> str:
        return "".join(chr(c) for c in (*range(self.ranks, self.ranks + 8), *range(self.files, self.files + 8)))


FRAMES = {"double": Frame('!"#', "$%", "/()", 0xE0, 0xE8), "single": Frame("123", "45", "789", 0xC0, 0xC8)}
NO_FRAME = "none"
FRAME_STYLES = (*FRAMES, NO_FRAME)  # the first is the default

FONT_EXTENSIONS = (".ttf", ".otf")
NAME_HINT = re.compile(r"chess|merida|leipzig|cases|kingdom|condal|marroquin|magnetic|lucena|diagram", re.I)


def unicode_font(data: bytes) -> bytes:
    """``data`` (a TrueType font) with its symbol cmap (platform 3, encoding 0, characters at U+F020-F0FF)
    turned into a Unicode one for U+0020-00FF. A font that has a Unicode cmap already comes back as it is."""
    b = bytearray(data)
    try:
        cmap, found = _cmap_records(b)
    except (KeyError, struct.error):
        return data
    if any(pid == 3 and eid == 1 for pid, eid, _ in found):
        return data
    for i, (pid, eid, offset) in enumerate(found):
        start = cmap + offset
        if _is_symbol_format4(b, pid, eid, start) and _move_symbol_codes(b, start):
            struct.pack_into(">H", b, cmap + 4 + 8 * i + 2, 1)  # now a Unicode BMP cmap
    return bytes(b)


def _cmap_records(b: bytearray) -> tuple[int, list[tuple[int, int, int]]]:
    """Where the font ``b`` has its cmap table, and the (platform, encoding, offset) of each of its subtables."""
    count = struct.unpack(">H", b[4:6])[0]
    tables = {bytes(b[12 + 16 * i:16 + 16 * i]): struct.unpack(">I", b[20 + 16 * i:24 + 16 * i])[0]
              for i in range(count)}
    cmap = tables[b"cmap"]
    records = struct.unpack(">H", b[cmap + 2:cmap + 4])[0]
    return cmap, [struct.unpack(">HHI", b[cmap + 4 + 8 * i:cmap + 12 + 8 * i]) for i in range(records)]


def _is_symbol_format4(b: bytearray, pid: int, eid: int, start: int) -> bool:
    """Whether the subtable at ``start`` is a symbol one (platform 3, encoding 0) of format 4."""
    return pid == 3 and eid == 0 and struct.unpack(">H", b[start:start + 2])[0] == 4


def _move_symbol_codes(b: bytearray, start: int) -> bool:
    """The segments of the format 4 subtable at ``start`` moved (in place) from U+F020-F0FF to U+0020-00FF; False,
    and nothing moved, when they hold other codes too."""
    segments = struct.unpack(">H", b[start + 6:start + 8])[0] // 2
    ends, starts = start + 14, start + 16 + 2 * segments
    deltas, ranges = starts + 2 * segments, starts + 4 * segments
    bounds = [(struct.unpack(">H", b[starts + 2 * k:starts + 2 * k + 2])[0],
               struct.unpack(">H", b[ends + 2 * k:ends + 2 * k + 2])[0]) for k in range(segments)]
    if not all(0xF000 <= first and last <= 0xF0FF for first, last in bounds if first != 0xFFFF):
        return False  # not only symbol codes: moving them could break the order of the segments
    for k, (first, last) in enumerate(bounds):
        if first == 0xFFFF:
            continue
        struct.pack_into(">H", b, starts + 2 * k, first - 0xF000)
        struct.pack_into(">H", b, ends + 2 * k, last - 0xF000)
        if struct.unpack(">H", b[ranges + 2 * k:ranges + 2 * k + 2])[0] == 0:  # glyph = code + delta
            delta = struct.unpack(">H", b[deltas + 2 * k:deltas + 2 * k + 2])[0]
            struct.pack_into(">H", b, deltas + 2 * k, (delta + 0xF000) & 0xFFFF)
    return True


class BoardFont:
    """A diagram font ready to be embedded: its name, its bytes, the frames it draws (``frames``: style -> whether
    it draws that frame's coordinates too), and the frame and coordinates chosen for the diagrams."""

    def __init__(self, name: str, data: bytes, frames: dict[str, bool], frame: str = "", coordinates: bool = True):
        self.name, self.data, self.frames = name, data, dict(frames)
        self.frames[NO_FRAME] = False  # squares alone: coordinates come with a frame's line
        self.frame = frame if frame in self.frames else next(iter(self.frames))
        self.coordinates = coordinates and self.frames[self.frame]

    def styled(self, frame: str = "", coordinates: bool = True) -> "BoardFont":
        """The same font with the diagrams in ``frame`` (the font's first one when it does not draw that frame)
        and with their coordinates when asked for and the font draws them for that frame."""
        return BoardFont(self.name, self.data, self.frames, frame, coordinates)

    def rows(self, placement: str) -> list[str]:
        return rows(placement, self.coordinates, self.frame)

    @property
    def file_name(self) -> str:
        return "board-" + re.sub(r"[^a-z0-9]+", "-", self.name.lower()).strip("-") + ".ttf"


def load(path) -> BoardFont | None:
    """The font at ``path`` if it draws a whole board in the Marroquin layout, else None."""
    import pymupdf

    try:
        data = unicode_font(Path(path).read_bytes())
        font = pymupdf.Font(fontbuffer=data)
    except (OSError, RuntimeError, ValueError):
        return None
    if not all(_draws(font, c) for c in SQUARES.strip(LIGHT) + FRAMES["double"].edges):
        return None  # the double frame is the layout's own: a font without it is some other kind of font
    frames = {style: all(_draws(font, c) for c in f.coordinates)
              for style, f in FRAMES.items() if all(_draws(font, c) for c in f.edges)}
    name = re.sub(r"\s+Regular$", "", font.name).strip() or Path(path).stem
    return BoardFont(name, data, frames)


def _draws(font, c: str) -> bool:
    """Whether ``font`` has a visible glyph for ``c`` (some fonts map a code to a blank)."""
    if not font.has_glyph(ord(c)):
        return False
    box = font.glyph_bbox(ord(c))
    return box.width > 0.001 and box.height > 0.001


def font_dirs() -> list[Path]:
    """Where the computer keeps its fonts."""
    home = Path.home()
    if sys.platform == "win32":
        dirs = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
                Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local")) / "Microsoft/Windows/Fonts"]
    elif sys.platform == "darwin":
        dirs = [home / "Library/Fonts", Path("/Library/Fonts")]
    else:
        dirs = [home / ".fonts", home / ".local/share/fonts", Path("/usr/share/fonts"), Path("/usr/local/share/fonts")]
    return [d for d in dirs if d.is_dir()]


@cache
def installed() -> dict[str, Path]:
    """The diagram fonts installed on this computer, by name ("Chess Merida": path), sorted by name."""
    found = {}
    for folder in font_dirs():
        for path in folder.rglob("*"):
            if path.suffix.lower() in FONT_EXTENSIONS and NAME_HINT.search(path.stem):
                font = load(path)
                if font and font.name not in found:
                    found[font.name] = path
    return dict(sorted(found.items(), key=lambda kv: kv[0].lower()))


def find(choice: str) -> BoardFont | None:
    """The font chosen by name ("merida", "Chess Leipzig", case and the word "Chess" optional) or by path."""
    if not choice:
        return None
    if Path(choice).suffix.lower() in FONT_EXTENSIONS and Path(choice).is_file():
        return load(choice)
    wanted = re.sub(r"^chess\s*", "", choice.strip().lower())
    for name, path in installed().items():
        if re.sub(r"^chess\s*", "", name.lower()) == wanted:
            return load(path)
    return None


def rows(placement: str, coordinates: bool = True, frame: str = "double") -> list[str]:
    """The lines that draw the position ``placement`` (the first field of a FEN), White at the bottom: ten, the
    eight ranks between the top and bottom edges of ``frame`` ("double", "single"), or the eight ranks alone
    (``NO_FRAME``). The coordinates, along the left side and the bottom, belong to the same frame."""
    edge = FRAMES.get(frame)
    lines = [] if edge is None else [edge.top[0] + edge.top[1] * 8 + edge.top[2]]
    for i, rank_text in enumerate(placement.split("/")):
        rank = 8 - i
        line = _rank_squares(rank_text, rank)
        if edge is not None:
            line = (chr(edge.ranks + rank - 1) if coordinates else edge.sides[0]) + line + edge.sides[1]
        lines.append(line)
    if edge is not None:
        bottom = "".join(chr(edge.files + f) for f in range(8)) if coordinates else edge.bottom[1] * 8
        lines.append(edge.bottom[0] + bottom + edge.bottom[2])
    return lines


def _rank_squares(rank_text: str, rank: int) -> str:
    """The squares of the rank ``rank`` (1 to 8), ``rank_text`` its field of a FEN placement."""
    squares: list[str | None] = []
    for c in rank_text:
        squares += [None] * int(c) if c.isdigit() else [c]
    line = ""
    for file, piece in enumerate(squares):
        dark = (file + rank) % 2 == 1  # a1 is dark
        if piece is None:
            line += DARK if dark else LIGHT
        else:
            line += PIECE_CHARS[piece].upper() if dark else PIECE_CHARS[piece]
    return line
