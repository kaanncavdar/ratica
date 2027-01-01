"""Titles told by more than the size of their letters."""
import pymupdf
import pytest

from ratica.docmodel import Block, Book, Part
from ratica.extract import extract
from ratica.render import _chapters
from ratica.titles import MINOR, mark

PROSE = "The player who controls the open file has the better chances in the ending. " * 4


def _block(n, text, y, size=10.0, page=1, kind="paragraph", x=50, width=None, **style):
    rect = (x, y, x + (width or min(5 * len(text), 300)), y + size * 1.2)
    return Block(f"b{n}", kind, text, page, parts=[Part(page, rect, size=size, **style)])


def _marked(*blocks, toc=(), **book):
    """{text: level} of the headings found among ``blocks``, set over pages of prose."""
    prose = [_block(f"p{i}", PROSE, 500 + 40 * i) for i in range(4)]
    mark(Book("x.pdf", "x", [*blocks, *prose], **book), toc)
    assert all(b.kind == "paragraph" for b in prose)
    return {b.text: b.level for b in blocks if b.kind == "heading"}


def test_a_short_text_in_bold_on_its_own_is_a_title():
    assert _marked(_block(0, "What we are hoping for", 50, bold=True), _block(1, "In the middle", 80, centred=True),
                   _block(2, "Plain words", 110)) == {"What we are hoping for": MINOR}


@pytest.mark.parametrize("text", [
    "White resigned here.", "14.Nxe6 is a flexible option", "jogar com as torres", "www.example.com", "W",
    "Diagram 12", "This remark is set in bold but goes on and on for far too many words to be one"])
def test_bold_remarks_moves_and_captions_are_no_titles(text):
    assert _marked(_block(0, text, 50, bold=True)) == {}


def test_a_label_in_bold_beside_its_text_is_no_title():
    assert _marked(_block(0, "Monday", 50, bold=True, width=40), _block(1, "The library opened", 50, x=100)) == {}


def test_bold_tells_nothing_in_a_book_set_in_bold():
    prose = [_block(f"q{i}", PROSE, 100 + 40 * i, bold=True) for i in range(5)]
    assert _marked(_block(0, "Good moves", 50, bold=True), *prose) == {}


def test_larger_titles_go_below_those_told_by_size_and_above_the_others():
    big = _block(0, "The Dutch Defence", 40, size=20, kind="heading")
    big.level = 1
    assert _marked(big, _block(1, "The Stonewall", 80, size=13, bold=True), _block(2, "Move order", 110, size=11.5,
                   centred=True), _block(3, "Attack", 140, bold=True)) == {
        "The Dutch Defence": 1, "The Stonewall": 2, "Move order": 3, "Attack": MINOR}


def test_a_bookmark_names_a_title_whatever_its_style():
    trees, order = _block(0, "Rook endings", 50), _block(1, "Queen endings", 80)
    assert _marked(trees, order, toc=[[1, "Chapter 2: Rook Endings", 1], [1, "Queen endings", 7]]) == {
        "Rook endings": MINOR}


def test_the_title_of_a_box_is_its_first_text_in_bold():
    box = (40, 40, 400, 100)
    texts = [_block(0, "Game 20", 44, frame=box), _block(1, "Rossolimo – Van Scheltinga", 60, frame=box, bold=True),
             _block(2, "Beverwijk 1953", 76, frame=box)]
    assert _marked(*texts) == {"Rossolimo – Van Scheltinga": MINOR}
    assert _marked(_block(0, "The Open File", 44, frame=box)) == {"The Open File": MINOR}


def test_a_box_of_prose_or_a_scheme_of_boxes_has_no_title_by_its_frame():
    box = (40, 40, 400, 200)
    assert _marked(_block(0, "Remember", 44, frame=box), _block(1, PROSE, 60, frame=box)) == {}
    assert _marked(*(_block(i, f"Step {i} of it", 50 * i, frame=(40, 50 * i, 300, 50 * i + 20))
                     for i in range(1, 6))) == {}


def test_lines_of_contents_and_scanned_pages_are_left_alone():
    entries = [_block(i, f"Chapter of rooks {10 * i}", 30 * i, bold=True) for i in range(1, 6)]
    assert _marked(*entries) == {}
    assert _marked(_block(0, "Move order", 50, page=2, bold=True), scanned_pages={2}) == {}


def test_a_title_on_a_band_and_chapters_in_letters_of_the_text_are_read_from_a_pdf(tmp_path):
    doc = pymupdf.open()
    for n, name in enumerate(("Rooks", "Bishops"), start=1):
        page = doc.new_page(width=420, height=600)
        page.insert_textbox((50, 66, 370, 90), f"Chapter {n}", fontsize=12, fontname="hebo", align=1)
        page.insert_textbox((50, 90, 370, 114), f"{name} at work", fontsize=12, fontname="hebo", align=1)
        page.insert_textbox((50, 125, 370, 215), PROSE, fontsize=10)
        page.draw_rect((110, 220, 310, 244), fill=(0.1, 0.2, 0.5), color=None)
        page.insert_textbox((110, 225, 310, 242), "Game of the day", fontsize=10, align=1, color=(1, 1, 1))
        page.insert_textbox((50, 260, 370, 360), PROSE, fontsize=10)
    doc.save(tmp_path / "in.pdf")
    book = extract(tmp_path / "in.pdf")
    assert {b.text for b in book.blocks if b.kind == "heading" and b.level == MINOR} == {"Game of the day"}
    # the two lines of a chapter's title open one chapter
    assert [c["title"] for c in _chapters(book, {}, None)] == ["Chapter 1 Rooks at work", "Chapter 2 Bishops at work"]


def test_reading_the_bookmarks_leaves_the_pdf_free(tmp_path):
    """Windows keeps a file open in a document locked: the book could not be saved again."""
    path = tmp_path / "in.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "Rook endings", fontsize=11)
    doc.set_toc([[1, "Rook endings", 1]])
    doc.save(path)
    assert [b.kind for b in extract(path).blocks] == ["heading"]
    path.unlink()


def test_the_text_in_bold_that_opens_a_box_of_prose_is_its_title():
    box = (40, 40, 400, 200)
    assert _marked(_block(0, "Remember", 44, frame=box, bold=True), _block(1, PROSE, 60, frame=box)) == {
        "Remember": MINOR}
