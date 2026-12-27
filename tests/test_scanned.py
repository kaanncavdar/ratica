import json

import pymupdf

from ratica import scanned
from ratica.extract import extract

LEFT = ["Black has plenty of options, while White", "intends to open the e-file against the",
        "black king. If that is to happen, Black", "may as well pocket the pawn."]
RIGHT = ["The second column starts here and it", "goes on with more words about the",
         "position, until the column is over."]


def _board(page, x, y, size=160):
    sq = size / 8
    page.draw_rect(pymupdf.Rect(x, y, x + size, y + size), color=(0, 0, 0), width=1.5)
    for r in range(8):
        for c in range(8):
            if (r + c) % 2:
                page.draw_rect(pymupdf.Rect(x + c * sq, y + r * sq, x + (c + 1) * sq, y + (r + 1) * sq),
                               color=None, fill=(0.55, 0.55, 0.55))


def _lines():
    """(x, y, text) of every printed line: two columns, a new paragraph indented in the left one."""
    out = [(50 + (15 if i == 0 else 0), 100 + 14 * i, t) for i, t in enumerate(LEFT)]
    out += [(320, 100 + 14 * i, t) for i, t in enumerate(RIGHT)]
    return out


def _scan(tmp_path, layer=True, producer="ChessVisionOFF", diagrams=None):
    """A scanned book page: the printed page as a picture, and its lines laid over it, invisible."""
    printed = pymupdf.open()
    page = printed.new_page(width=595, height=842)
    for x, y, text in _lines():
        page.insert_text((x, y), text, fontname="tiro", fontsize=10)
    _board(page, 60, 300)
    picture = page.get_pixmap(dpi=100)

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, pixmap=picture)
    if layer:
        for x, y, text in _lines():  # one line at a time, as OCR programs write them
            page.insert_text((x, y), text, fontname="helv", fontsize=9.5, render_mode=3)
    doc.set_metadata({"producer": producer})
    if diagrams is not None:  # what ChessVisionOFF's detector found, as it embeds it
        doc.embfile_add(scanned.CHESSVISIONOFF_DIAGRAMS, diagrams.encode() if isinstance(diagrams, str) else
                        json.dumps({"esquema": 1, "unidade": "pt", "paginas": diagrams}).encode())
    doc.save(tmp_path / "scan.pdf")
    return tmp_path / "scan.pdf"


def test_a_scan_with_an_ocr_layer_is_read_as_a_scan(tmp_path):
    doc = pymupdf.open(_scan(tmp_path))
    assert scanned.is_scanned(doc[0])
    digital = pymupdf.open()
    digital.new_page().insert_text((72, 100), "Plain text.", fontname="helv")
    assert not scanned.is_scanned(digital[0])


def _covered(tmp_path, mask=False, half=False):
    """The same scanned page, its text written in plain ink first and the picture laid over it."""
    source = pymupdf.open(_scan(tmp_path, layer=False))
    picture = source[0].get_pixmap(dpi=100, alpha=mask)
    if mask:  # a picture one sees through: a watermark over a digital page
        picture.set_alpha(bytes([40]) * (picture.width * picture.height))
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for x, y, text in _lines():
        page.insert_text((x, y), text, fontname="tiro", fontsize=10)
    page.insert_image(pymupdf.Rect(0, 130, 595, 842) if half else page.rect, pixmap=picture, keep_proportion=False)
    doc.save(tmp_path / "covered.pdf")
    return tmp_path / "covered.pdf"


def test_text_under_the_page_picture_is_a_scan_s_layer_though_it_is_not_marked_invisible(tmp_path):
    book = extract(_covered(tmp_path))
    assert book.scanned and book.scanned_pages == {1}  # written in place it would come out over the printed words
    assert [b.text for b in book.blocks if b.translatable] == [" ".join(LEFT), " ".join(RIGHT)]


def test_text_seen_through_or_beside_the_picture_over_it_is_not_a_scan_s_layer(tmp_path):
    assert not scanned.is_scanned(pymupdf.open(_covered(tmp_path, mask=True))[0])
    assert not scanned.is_scanned(pymupdf.open(_covered(tmp_path, half=True))[0])


def test_scan_lines_become_paragraphs_in_column_order(tmp_path):
    book = extract(_scan(tmp_path))
    texts = [b.text for b in book.blocks if b.translatable]
    assert texts == [" ".join(LEFT), " ".join(RIGHT)]
    assert book.scanned and book.scanned_pages == {1}
    assert any("typeset anew" in w for w in book.warnings) and any("ChessVisionOFF" in w for w in book.warnings)


def test_the_page_picture_is_dropped_and_the_diagram_is_cut_out(tmp_path):
    book = extract(_scan(tmp_path))
    images = [b for b in book.blocks if b.kind == "image"]
    assert len(images) == 1
    picture = pymupdf.Pixmap(images[0].image)
    assert 0.8 < picture.width / picture.height < 1.25  # the board, not the page
    assert 150 <= images[0].width <= 175
    order = [b.kind for b in book.blocks]
    assert order.index("image") == 1  # under the left column's paragraph, before the right column


def test_diagram_regions_finds_the_board_and_not_the_text(tmp_path):
    page = pymupdf.open(_scan(tmp_path, layer=False))[0]
    (board,) = scanned.diagram_regions(page)
    assert abs(board.x0 - 60) < 6 and abs(board.y0 - 300) < 6 and abs(board.width - 160) < 10


def test_a_scan_without_text_says_what_to_do(tmp_path):
    book = extract(_scan(tmp_path, layer=False, producer="scanner"))
    assert not any(b.translatable for b in book.blocks)
    assert any("cvoff-texto-pesquisavel" in w for w in book.warnings)


def test_scanned_pages_without_a_layer_stay_out(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    layered = pymupdf.open(_scan(tmp_path / "a"))
    layered.insert_pdf(pymupdf.open(_scan(tmp_path / "b", layer=False)))
    layered.save(tmp_path / "both.pdf")
    book = extract(tmp_path / "both.pdf")
    assert {b.page for b in book.blocks if b.kind == "image"} == {1}  # no diagram from the page without text
    assert any("left out" in w for w in book.warnings)


def test_the_diagrams_chessvisionoff_found_come_first(tmp_path):
    box = [55.0, 295.0, 225.0, 465.0]  # a little larger than the board, as its detector draws it
    book = extract(_scan(tmp_path, diagrams={"0": [{"bbox": box, "confianca": 0.97}]}))
    (image,) = [b for b in book.blocks if b.kind == "image"]
    assert image.width == 170
    assert scanned.annotated_diagrams(pymupdf.open(book.source)) == {1: [pymupdf.Rect(box)]}


def test_a_page_chessvisionoff_read_without_diagrams_gets_none(tmp_path):
    book = extract(_scan(tmp_path, diagrams={"0": []}))
    assert not [b for b in book.blocks if b.kind == "image"]  # its detector looked: Ratica's does not guess


def test_a_damaged_diagram_file_falls_back_to_ratica_s_detector(tmp_path):
    book = extract(_scan(tmp_path, diagrams="{not json"))
    assert len([b for b in book.blocks if b.kind == "image"]) == 1


def test_a_diagram_above_its_column_comes_before_it_and_one_beside_no_text_after_the_page(tmp_path):
    top, aside = [50.0, 20.0, 150.0, 80.0], [272.0, 600.0, 312.0, 640.0]  # over the left column, between both
    book = extract(_scan(tmp_path, diagrams={"0": [{"bbox": top}, {"bbox": aside}]}))
    assert [b.width if b.kind == "image" else b.text for b in book.blocks] == [100, " ".join(LEFT), " ".join(RIGHT), 40]


def test_boxes_in_another_unit_than_points_fall_back_to_ratica_s_detector(tmp_path):
    pdf = _scan(tmp_path, diagrams=json.dumps({"unidade": "px", "paginas": {"0": []}}))
    assert scanned.annotated_diagrams(pymupdf.open(pdf)) == {}
    assert len([b for b in extract(pdf).blocks if b.kind == "image"]) == 1
