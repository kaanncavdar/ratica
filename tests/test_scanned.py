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


def test_a_page_scanned_in_strips_is_a_scan(tmp_path):
    """Some scanners store a page as several pictures: none covered the page, and the translation was printed over the
    picture's words."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    grey = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 60, 20), False)
    grey.clear_with(230)
    for k in range(4):
        page.insert_image((0, k * 210.5, 595, (k + 1) * 210.5), pixmap=grey, keep_proportion=False)
    page.insert_textbox((72, 80, 520, 180), "White keeps the better game after the exchange of the queens.",
                        render_mode=3)
    doc.save(tmp_path / "strips.pdf")
    book = extract(tmp_path / "strips.pdf")
    assert book.scanned_pages == {1}
    assert [b.kind for b in book.blocks] == ["paragraph"]  # the strips are the page, not pictures of the book


def _scanned_page(doc, boards, texts):
    picture = pymupdf.open()
    drawn = picture.new_page(width=595, height=842)
    for x, y in boards:
        _board(drawn, x, y)
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=drawn.get_pixmap(dpi=100).tobytes("png"))
    for y, text in texts:
        page.insert_textbox((72, y, 520, y + 90), text, render_mode=3)


def test_two_diagrams_after_one_text_keep_their_order(tmp_path):
    doc = pymupdf.open()
    _scanned_page(doc, [(200, 200), (200, 420)], [(80, "White wins in both of these positions."),
                                                  (640, "The second one is by far the harder.")])
    doc.save(tmp_path / "two.pdf")
    ids = [b.id for b in extract(tmp_path / "two.pdf").blocks if b.kind == "image"]
    assert ids == ["s00001d0", "s00001d1"]


def test_a_diagram_on_a_page_with_only_the_end_of_a_paragraph_stays(tmp_path):
    doc = pymupdf.open()
    _scanned_page(doc, [], [(600, "The paragraph begins on this page and it goes on over to the")])
    _scanned_page(doc, [(200, 300)], [(80, "next page where White wins the game in the diagram.")])
    doc.save(tmp_path / "tail.pdf")
    book = extract(tmp_path / "tail.pdf")
    assert [(b.kind, b.page) for b in book.blocks] == [("paragraph", 1), ("image", 2)]
    assert not any("no text layer" in w for w in book.warnings)


def _page_with_a_picture_apart(doc, board):
    """A page some scanners make: its words in one picture, a diagram in another over it."""
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=pymupdf.open().new_page(width=595, height=842).get_pixmap().tobytes("png"))
    drawn = pymupdf.open().new_page(width=180, height=180)
    if board:
        _board(drawn, 10, 10)
    else:
        drawn.draw_rect((10, 60, 170, 90), color=None, fill=(0.93, 0.93, 0.93))
    page.insert_image((200, 200, 380, 380), stream=drawn.get_pixmap(dpi=150).tobytes("png"))
    page.insert_textbox((72, 80, 520, 180), "White keeps the better game after the exchange of the queens.",
                        render_mode=3)


def test_a_picture_apart_from_the_scanned_page_is_in_the_book_once(tmp_path):
    """The board is cut out of the page as its diagram, so its own picture would show it again; a picture that is no
    diagram, or a board the detector does not see, has only its own."""
    doc = pymupdf.open()
    _page_with_a_picture_apart(doc, board=True)
    _page_with_a_picture_apart(doc, board=False)
    doc.save(tmp_path / "apart.pdf")
    pictures = [(b.page, b.id[0]) for b in extract(tmp_path / "apart.pdf").blocks if b.kind == "image"]
    assert pictures == [(1, "s"), (2, "b")]


def test_the_cover_of_many_small_pictures(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=400)
    grey = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 8, 8), False)
    grey.clear_with(200)
    assert scanned.picture_cover(page) == 0
    for k in range(4):  # the left half, and twice over in part
        page.insert_image((0, 100 * k, 200, 100 * k + 100), pixmap=grey, keep_proportion=False)
    page.insert_image((-50, -50, 100, 100), pixmap=grey)
    assert scanned.picture_cover(page) == 0.5
