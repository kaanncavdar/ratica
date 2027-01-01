"""Write the translated book as a reflowed PDF and as an EPUB.

Both are built from the same HTML per block. The PDF embeds Noto Sans for text and
Cascadia Mono for code (both SIL Open Font License), so every Latin, Cyrillic and Greek
letter renders, and only the glyphs that are used end up in the file.
"""
import hashlib
import html
from collections import defaultdict
from itertools import groupby
from pathlib import Path

import pymupdf
from ebooklib import epub

from . import boardfonts, figurines
from .htmltext import CSS as MOVE_CSS, in_book_style, text_html
from .docmodel import ONLY_IN_PAGE_LAYOUT, Block, Book
from .pdfsave import rewrite_compact

PAGE = pymupdf.Rect(0, 0, 504, 684)  # 7 x 9.5 inches, a common technical-book trim
MARGIN = 54
FONTS = {"body.ttf": "notos", "body-bold.ttf": "notosbo", "body-italic.ttf": "notosit", "mono.ttf": "cascadia"}

CSS = """
@font-face { font-family: body; src: url(body.ttf); }
@font-face { font-family: body; font-weight: bold; src: url(body-bold.ttf); }
@font-face { font-family: body; font-style: italic; src: url(body-italic.ttf); }
@font-face { font-family: mono; src: url(mono.ttf); }
body { font-family: body; font-size: 10.5pt; line-height: 1.45; }
h1 { font-size: 18pt; margin: 0 0 12pt 0; }
h2 { font-size: 14pt; margin: 14pt 0 8pt 0; }
h3, h4, h5, h6 { font-size: 11.5pt; margin: 12pt 0 6pt 0; }
p { margin: 0 0 7pt 0; }
p.item { margin: 0 0 4pt 16pt; text-indent: -12pt; }
.centre { text-align: center; }
div.box { margin: 8pt 0 10pt 0; padding: 6pt 9pt; }
div.band { padding: 3pt 6pt; margin: 0 0 5pt 0; }
p.item.centre { margin-left: 0; text-indent: 0; }
pre { font-family: mono; font-size: 8.5pt; line-height: 1.3; background-color: #f3f4f6; padding: 6pt; margin: 0 0 8pt 0;
      white-space: pre-wrap; }
"""


CONTENT_WIDTH = PAGE.width - 2 * MARGIN


BOARD_FAMILY = "board"


def _board_css(font, url_dir: str = "") -> str:
    return (f"@font-face {{ font-family: {BOARD_FAMILY}; src: url({url_dir}{font.file_name}); }}\n"
            f"p.board {{ font-family: {BOARD_FAMILY}; line-height: 1; white-space: pre; text-align: center; "
            f"margin: 4pt 0 10pt 0; text-indent: 0; }}\n"
            "p.board-label { font-weight: bold; text-align: center; margin: 8pt 0 0 0; text-indent: 0; }\n")


def _as_board(block, font) -> bool:
    """A diagram drawn in the diagram font ``font`` rather than as its picture: one set in a font, or a picture of
    a board whose position was read (``diagram_ocr``)."""
    return font is not None and block.kind in ("diagram", "image") and bool(block.fen)


def _board_html(block, font, size: str) -> str:
    """The board (and the label above it) as one ``div``."""
    rows = "<br/>".join(html.escape(row, quote=False) for row in font.rows(block.fen))
    label = f'<p class="board-label">{html.escape(block.board_label)}</p>' if block.board_label else ""
    return (f'<div id="board-{block.id}">{label}<p class="board" id="rows-{block.id}" style="font-size: {size}" '
            f'role="img" aria-label="{block.fen}">{rows}</p></div>')


def _board_lines(font) -> int:
    """How many characters a board in ``font`` is across, and lines down: the 8 ranks, plus the frame's edges."""
    return 8 if font.frame == boardfonts.NO_FRAME else 10


def _board_points(block, font) -> float:
    """The font size of a board as wide as the book prints it (at most the text width)."""
    return round(min(block.width or CONTENT_WIDTH, CONTENT_WIDTH) / _board_lines(font), 1)


def _board_size(block, font, unit: str) -> str:
    points = _board_points(block, font)
    return f"{points:.1f}pt" if unit == "pt" else f"{points / 10.5:.2f}em"


def _image_name(block) -> str:
    """The same picture (an ornament over each chapter) is one file, whatever the blocks that show it."""
    return f"{hashlib.sha1(block.image).hexdigest()[:16]}.{block.image_ext or 'png'}"


def _is_picture(block) -> bool:
    """An image, or a chess diagram drawn as a picture of itself."""
    return block.kind == "image" or (block.kind == "diagram" and bool(block.image))


def _block_html(block, text: str, image_dir: str = "", board=None, unit: str = "pt", runs=()) -> str:
    if _as_board(block, board):
        return _board_html(block, board, _board_size(block, board, unit))
    if _is_picture(block):
        width = min(block.width or CONTENT_WIDTH, CONTENT_WIDTH)
        return f'<p><img src="{image_dir}{_image_name(block)}" width="{width:.0f}" alt=""/></p>'
    return _text_block_html(block, text, runs)


def _in_boxes(pieces) -> str:
    """The HTML of ``pieces``, (block, its html) in order: what the book sets in one box is in one here."""
    out = []
    for box, inside in groupby(pieces, key=lambda p: p[0].box):
        body = "".join(piece if box is None or b.band is None else _band(b.band, piece) for b, piece in inside)
        out.append(body if box is None else f'<div class="box" style="{_box_style(box)}">{body}</div>')
    return "".join(out)


def _box_style(box) -> str:
    # The text's colour goes with the background's: a reader's dark page would set white letters on a pale box.
    colours = [f"background-color: #{box.fill:06x}; color: #{box.color:06x}"] if box.fill is not None else []
    if box.stroke is not None:
        colours.append(f"border: 1px solid #{box.stroke:06x}")
    return "; ".join(colours)


def _band(band: tuple[int, int], body: str) -> str:
    return f'<div class="band" style="background-color: #{band[0]:06x}; color: #{band[1]:06x}">{body}</div>'


def _centred(block) -> bool:
    """True when the book centres every line of ``block``."""
    return bool(block.parts) and all(p.centred for p in block.parts)


def _text_block_html(block, text: str, runs=()) -> str:
    """A block of text (``text``, its translation, with its styled ``runs``) as the element of its kind."""
    t = text_html(text, block.parts[0].lead if block.parts else "", runs, in_book_style)
    centred = _centred(block)  # as the book sets it
    if block.kind == "heading":
        n = min(max(block.level, 1), 6)
        return f'<h{n} class="centre">{t}</h{n}>' if centred else f"<h{n}>{t}</h{n}>"
    if block.kind == "code":
        return f"<pre>{t}</pre>"
    if block.kind == "item":
        return f'<p class="item{" centre" if centred else ""}">{html.escape(block.marker)} {t}</p>'
    return f'<p class="centre">{t}</p>' if centred else f"<p>{t}</p>"


def _reflowable(book: Book, board=None):
    """Blocks that belong in a reflowed book: not running headers or text inside figures; a diagram as its
    picture, or in the diagram font ``board`` when its position is known."""
    return [b for b in book.blocks if b.kind not in ONLY_IN_PAGE_LAYOUT or _is_picture(b) or _as_board(b, board)]


def _used(book: Book, board):
    """``board`` if some diagram of the book is drawn in it, else None: a font nobody uses stays out of the file."""
    return board if board is not None and any(_as_board(b, board) for b in book.blocks) else None


def _pictures(book: Book, board=None) -> dict[str, Block]:
    """The pictures that go into the reflowed book, by file name: of each, a block that shows it."""
    return {_image_name(b): b for b in book.blocks if _is_picture(b) and not _as_board(b, board)}


def _text(block, translations) -> str:
    return translations.get(block.id, block.text)


def _runs(blocks, translations, board, styled):
    """The book's HTML in the order it is set: (html, whole), where a whole run is one board (and its label),
    which must not be cut by the end of a page, and the others are the text between two boards."""
    runs, text = [], []
    for b in blocks:
        if _as_board(b, board):
            if text:
                runs.append((_in_boxes(text), False))
                text = []
            runs.append((_block_html(b, _text(b, translations), board=board), True))
        else:
            text.append((b, _block_html(b, _text(b, translations), board=board, runs=styled.get(b.id, ()))))
    if text:
        runs.append((_in_boxes(text), False))
    return runs


def _lay_out(runs, lang: str, css: str, archive, path: Path):
    """Typeset ``runs`` (see ``_runs``) into ``path``, one under the other, and return the headings met (level,
    text, page). MuPDF cuts any paragraph at the end of a page, a board's ranks too: so each board is laid out
    on its own, and one that does not fit in what is left of the page starts the next page. Mending the cut
    boards afterwards does not work in a long book: each board moved down moves every page after it."""
    pages = _Pages(path)
    pages.new_page()
    for body, whole in runs:
        story = pymupdf.Story(html=f"<html lang='{lang}'><body>{body}</body></html>", user_css=css,
                              archive=archive)
        more, filled = pages.place(story)
        if more and whole and pages.top > pages.area.y0:  # the board does not fit under the text: next page
            story.reset()
            pages.new_page()
            more, filled = pages.place(story)
        pages.draw(story, filled)
        while more:  # text, or a board taller than a whole page
            pages.new_page()
            more, filled = pages.place(story)
            pages.draw(story, filled)
    pages.close()
    return pages.headings


class _Pages:
    """The pages ``_lay_out`` fills: the page being filled, how far down it is filled, and the headings met."""

    def __init__(self, path: Path):
        self.headings = []
        self.area = PAGE + (MARGIN, MARGIN, -MARGIN, -MARGIN)
        self.writer = pymupdf.DocumentWriter(str(path))
        self.page, self.device, self.top = 0, None, self.area.y0

    def new_page(self):
        if self.device is not None:
            self.writer.end_page()
        self.page += 1
        self.device = self.writer.begin_page(PAGE)
        self.top = self.area.y0

    def place(self, story):
        """Place what is left of ``story`` under what the page holds; return (more to place, the area filled)."""
        if self.area.y1 - self.top < 1:
            self.new_page()
        more, filled = story.place(pymupdf.Rect(self.area.x0, self.top, self.area.x1, self.area.y1))
        return more, pymupdf.Rect(filled)

    def draw(self, story, filled):
        headings = self.headings  # MuPDF takes a callback of one argument, not a method
        story.element_positions(lambda pos: _record_heading(headings, pos), {"page_num": self.page})
        story.draw(self.device)
        if not filled.is_empty:
            self.top = filled.y1

    def close(self):
        self.writer.end_page()
        self.writer.close()


def _record_heading(headings: list, pos):
    """Add the heading MuPDF placed at ``pos`` to ``headings`` (level, text, page)."""
    if pos.heading and pos.open_close & 1 and pos.text:
        headings.append((pos.heading, " ".join(pos.text.split()), pos.page_num))


def write_pdf(book: Book, translations: dict[str, str], path, lang: str, board=None, runs=None) -> Path:
    """The reflowed PDF. ``board`` (a ``boardfonts.BoardFont``) sets the diagrams whose position is known in
    that diagram font instead of as pictures."""
    path, board = Path(path), _used(book, board)
    archive = pymupdf.Archive()
    for fname, font in FONTS.items():
        archive.add(pymupdf.Font(font).buffer, fname)
    archive.add(figurines.font_bytes(), figurines.FONT_FILE)
    css = CSS + figurines.CSS + MOVE_CSS
    if board is not None:
        archive.add(board.data, board.file_name)
        css += _board_css(board)
    for name, b in _pictures(book, board).items():
        archive.add(b.image, name)
    headings = _lay_out(_runs(_reflowable(book, board), translations, board, runs or {}), lang, css, archive, path)

    # Bookmarks: levels must start at 1 and never skip a level.
    toc, prev = [], 0
    for level, text, page in headings:
        level = min(level, prev + 1)
        toc.append([level, text, page])
        prev = level
    doc = pymupdf.open(path)
    doc.set_toc(toc)
    doc.set_metadata({"title": book.title, "author": book.author, "producer": "Ratica"})
    rewrite_compact(doc, path)
    return path


def write_epub(book: Book, translations: dict[str, str], path, lang: str, board=None, runs=None) -> Path:
    """The EPUB. ``board`` (a ``boardfonts.BoardFont``) sets the diagrams whose position is known in that
    diagram font, embedded once, instead of as pictures."""
    path, board = Path(path), _used(book, board)
    ebook = epub.EpubBook()
    ebook.set_identifier(f"ratica-{Path(book.source).stem}-{lang}")
    ebook.set_title(book.title)
    ebook.set_language(lang)
    if book.author:
        ebook.add_author(book.author)
    chapters = _chapters(book, translations, board)

    style = epub.EpubItem(uid="style", file_name="style/book.css", media_type="text/css",
                          content="pre { white-space: pre-wrap; font-family: monospace; } "
                                  "h4, h5, h6 { font-size: 1.05em; } "
                                  "div.box { margin: 1em 0; padding: 0.5em 0.8em; } "
                                  "div.band { margin: 0 0 0.5em 0; padding: 0.2em 0.5em; } "
                                  ".centre { text-align: center; } p.item.centre { margin-left: 0; text-indent: 0; } "
                                  + MOVE_CSS + " "
                                  + figurines.CSS.replace("url(", "url(../fonts/")
                                  + (_board_css(board, "../fonts/") if board is not None else ""))
    ebook.add_item(style)
    if board is not None:
        ebook.add_item(epub.EpubItem(uid="board-font", file_name=f"fonts/{board.file_name}",
                                     media_type="font/ttf", content=board.data))
    ebook.add_item(epub.EpubItem(uid="figurines", file_name=f"fonts/{figurines.FONT_FILE}",
                                 media_type="font/otf", content=figurines.font_bytes()))
    for name, b in _pictures(book, board).items():
        ext = b.image_ext or "png"
        ebook.add_item(epub.EpubImage(uid=f"img-{b.id}", file_name=f"images/{name}",
                                      media_type=f"image/{'jpeg' if ext in ('jpg', 'jpeg') else ext}",
                                      content=b.image))
    items = []
    for n, ch in enumerate(chapters, start=1):
        item = epub.EpubHtml(title=ch["title"] or book.title, file_name=f"chap_{n:03d}.xhtml", lang=lang)
        item.content = _in_boxes([(b, _block_html(b, _text(b, translations), image_dir="images/", board=board,
                                                  unit="em", runs=(runs or {}).get(b.id, ()))) for b in ch["blocks"]])
        item.add_item(style)
        ebook.add_item(item)
        items.append(item)

    ebook.toc = items
    ebook.add_item(epub.EpubNcx())
    ebook.add_item(epub.EpubNav())
    ebook.spine = ["nav", *items]
    epub.write_epub(str(path), ebook, {"raise_exceptions": True})  # else a file in use is passed over in silence
    return path


TITLE_LEVELS = 4  # the title, the subtitle and the author of a title page, and then the chapters; the sizes an OCR
# layer gives go on to level 80, and its lines "abcdefgh" under each board are no chapters


def _chapters(book: Book, translations: dict[str, str], board) -> list[dict]:
    """The EPUB's chapters ({"title", "blocks"}): one per heading of the first level that has several (a
    title page set larger than the chapters is a level of its own) or of one above it; anything before the first
    heading opens the book. A title set as several headings one under the other ("Chapter 1" / "Detecting the threat")
    opens one chapter."""
    blocks = list(_reflowable(book, board))
    cut = _chapter_level(blocks)
    chapters, current = [], None
    for b in blocks:
        top = b.kind == "heading" and b.level <= cut
        goes_on = top and current is not None and _title_goes_on(current["blocks"], b, cut)
        if goes_on:
            current["title"] += f" {_text(b, translations)}"
        elif current is None or (top and current["blocks"]):
            current = {"title": None, "blocks": []}
            chapters.append(current)
        if top and current["title"] is None:
            current["title"] = _text(b, translations)
        current["blocks"].append(b)
    return chapters


def _title_goes_on(blocks: list[Block], b: Block, cut: int) -> bool:
    """``b`` stands right under the headings that open the chapter of ``blocks``, on their page."""
    return bool(blocks) and all(o.kind == "heading" and o.level <= cut and o.page == b.page for o in blocks)


def _chapter_level(blocks: list[Block]) -> int:
    titles = defaultdict(set)
    for b in blocks:
        if b.kind == "heading" and b.level <= TITLE_LEVELS:
            titles[b.level].add(b.text)
    return min((level for level, texts in titles.items() if len(texts) > 1), default=1)
