"""Format-independent book structure shared by extraction, translation and rendering."""
import hashlib
import re
from dataclasses import dataclass, field

from .contents import Leader

TRANSLATABLE = {"heading", "paragraph", "item", "header", "picture"}
ONLY_IN_PAGE_LAYOUT = {"header", "figure", "mark", "diagram", "picture"}  # running headers, figure text, page
# references, boards set in a chess diagram font (as text they are rows of glyphs) and text read inside a picture
# (the reflowed book keeps the picture)


# "Answer: Capture.", "8: 10.Nc3 and 11.Bf4 were calm…": a short label that opens a text. It is translated on
# its own (the model drops it) and keeps its own style when it is written back.
LABEL = re.compile(r"^(?:\d{1,3}|[^\W\d_][\w’'-]*(?: (?:[^\W\d_][\w’'-]*|\d{1,3}))?):\s+(?=\S)")


def text_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


UNSPACED = r"\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff"  # kana and Chinese characters, written without spaces
_UNSPACED = re.compile(f"[{UNSPACED}]")


def letters(text: str) -> int:
    """The length of ``text`` as an alphabet would write it: a Chinese or Japanese character is about four letters
    (measured: 204 Chinese characters are some 850 in Portuguese)."""
    return len(text) + 3 * len(_UNSPACED.findall(text))


def count_words(text: str) -> int:
    """The words of ``text``; two characters of a script written without spaces make about one (measured on
    Chinese and Japanese paragraphs put into English)."""
    characters = len(_UNSPACED.findall(text))
    if not characters:
        return len(text.split())
    return characters // 2 + len(re.findall(r"\w+", _UNSPACED.sub(" ", text)))


@dataclass
class Part:
    """Where (a piece of) a block sits in the source PDF, and how its text looks."""
    page: int  # 1-based
    rect: tuple[float, float, float, float]
    size: float = 10.0
    serif: bool = False
    bold: bool = False
    italic: bool = False
    color: int = 0  # sRGB as 0xRRGGBB
    chars: int = 0  # length of the source text in this part, to split the translation back
    lines: int = 1
    indent: float = 0  # first-line indent, in points
    ascent: float = 0  # distance from the box top to the first baseline, in points (0 = unknown)
    justified: bool = True  # lines end flush at the right (checked for paragraphs of 3+ lines)
    centred: bool = False  # the book centres its lines ("№ 28" / "Niva, July 1911")
    lead: str = ""  # "b", "i" or "bi": the label that opens the text (LABEL) is set in this style, the rest not
    boxes: list = field(default_factory=list)  # each line's ink box; the text is erased line by line
    marker_in_box: bool = True  # False when a list marker is drawn apart from the text and stays as it is
    # Text read inside a picture (kind "picture"): the background colour that covers its words, and the box of
    # plain background around them, which the translation may take.
    fill: int | None = None
    room: tuple | None = None
    leader: Leader | None = None  # the row of dots from the text to its page number (see ``contents``)
    limit: float | None = None  # where the next cell of its row starts: the translation ends before it
    frame: tuple | None = None  # the box or circle drawn around the text (see ``frames``)
    frame_round: bool = False  # … a circle or an ellipse
    score: bool = False  # a game printed in columns (see ``scores``), which is no part of the prose around it
    # (text, bold, italic, colour) of each piece of the text as it was read, until the block's ``runs`` are known.
    pieces: list = field(default_factory=list)
    runs: list = field(default_factory=list)  # the styled phrases of the translation written here (``layout``)


@dataclass(frozen=True)
class Box:
    """A box or band of the page whose texts are read together (see ``frames``). Colours are 0xRRGGBB."""
    page: int
    rect: tuple[float, float, float, float]
    fill: int | None = None
    stroke: int | None = None
    color: int = 0  # of its text


@dataclass
class Block:
    id: str
    kind: str  # "heading" | "paragraph" | "item" | "header" | "code" | "formula" | "diagram" | "figure" | "mark"
    # | "image" | "picture" (text read inside a picture, see picturetext)
    text: str
    page: int  # 1-based page number in the source PDF
    level: int = 0  # heading level, 1 = largest
    keep: list[str] = field(default_factory=list)  # inline code found in the text, never translated
    image: bytes | None = None  # encoded image for kind == "image", a picture of the board for "diagram"
    image_ext: str = ""  # "png", "jpeg", …
    width: float = 0  # image width on the source page, in points
    place: tuple | None = None  # kind == "image": its box on the page
    fen: str = ""  # kind == "diagram": the board as the first field of a FEN, when it could be read for sure
    board_label: str = ""  # kind == "diagram": text printed above its squares, part of the diagram ("1327")
    marker: str = ""  # list marker for kind == "item": "•", "a.", "3." …
    parts: list[Part] = field(default_factory=list)  # one per source box; several if merged across pages
    box: Box | None = None  # the box it is set in, with what else is in it
    band: tuple[int, int] | None = None  # (fill, text colour) of its own strip of that box, a title's
    runs: list = field(default_factory=list)  # the pieces of the text set in another style than the rest (``styles``)

    @property
    def translatable(self) -> bool:
        return self.kind in TRANSLATABLE

    @property
    def hash(self) -> str:
        return text_hash(self.text)


@dataclass
class Book:
    source: str
    title: str
    blocks: list[Block] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # things the reader should know before translating
    # Pages that are a scan with an invisible OCR text layer: never rewritten in place (see ``scanned``).
    scanned_pages: set[int] = field(default_factory=set)
    # Pages that keep their layout, whose moves come from a new reading of their picture (see ``retyped``).
    retyped_pages: set[int] = field(default_factory=set)
    contents_pages: set[int] = field(default_factory=set)  # tables of contents and indexes (see ``contents``)
    # {page: degrees} of the pages that lie on their side in the PDF: the boxes of their texts are those of the page
    # turned upright (see ``sideways``).
    sideways: dict[int, int] = field(default_factory=dict)
    author: str = ""

    @property
    def ocr_pages(self) -> set[int]:
        """The pages whose moves an OCR program read, which may be wrong."""
        return self.scanned_pages | self.retyped_pages

    @property
    def scanned(self) -> bool:
        """Some text to translate is on a scanned page: its words are pixels, which the translation cannot write
        over, so the book is typeset anew. A scanned page with nothing to translate (a cover, a photograph on a
        digital book) leaves the original layout alone."""
        return any(b.page in self.scanned_pages and b.translatable and b.kind != "picture" for b in self.blocks)
