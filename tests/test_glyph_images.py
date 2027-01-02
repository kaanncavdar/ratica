import pymupdf
import pytest

from ratica import glyph_images as gi
from ratica.extract import extract
from ratica.layout import write_layout_pdf


def _drawn(text, font="symbol2", size=60):
    """``text`` drawn by a font other than the ones Ratica compares with: gray, dark ink on white."""
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=120)
    page.insert_font(fontname="F", fontbuffer=pymupdf.Font(font).buffer)
    page.insert_text((20, 90), text, fontname="F", fontsize=size)
    return page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY, clip=pymupdf.Rect(10, 20, 110, 110))


def _ink(pix):
    return gi._Shape(pix.width, pix.height, [1 - v / 255 for row in gi._rows(pix) for v in row])


@pytest.mark.parametrize("drawn, read", [("♔", "♔"), ("♕", "♕"), ("♖", "♖"), ("♗", "♗"), ("♘", "♘"), ("♙", "♙"),
                                         ("♚", "♔"), ("♞", "♘"), ("♝", "♗")])
def test_a_figurine_is_read_from_its_shape_outlined_or_solid(drawn, read):
    assert gi.read_shape(_ink(_drawn(drawn)))[0] == read


def _bars(rows):
    """A small blurred sign, the way a book's JPEG pictures of them look: one string per row."""
    return gi._Shape(len(rows[0]), len(rows), [" .:-=+*#%@".index(c) / 9 for row in rows for c in row])


def test_evaluation_signs_are_read_from_their_bars_even_small_and_blurred():
    plus_over_two_bars = ["    =%.     ", "    =%-.    ", "++++#@@#++++", "++++*%#*++++", "    -*=:    ",
                          "    -#=:    ", "            ", "@@@@@@@@@@@@", "++++++++++++", "            ",
                          "@@@@@@@@@@@@"]
    assert gi.read_shape(_bars(plus_over_two_bars))[0] == "⩲"
    bar_over_plus = ["@@@@@@@@@@@", "           ", "     @     ", "     @     ", "@@@@@@@@@@@", "     @     ",
                     "     @     "]
    assert gi.read_shape(_bars(bar_over_plus))[0] == "∓"
    pale_cross_over_bar = ["     *:     ", "     *:     ", "::::::#+::::", "     *:     ", "     *:     ",
                           "            ", ".@@@@@@@@@@:"]  # Kasparov draws the cross of "±" in gray
    assert gi.read_shape(_bars(pale_cross_over_bar))[0] == "±"


def test_a_shape_like_no_character_stays_a_picture():
    infinity_over_equals = ["  @@@   @@@  ", " @   @ @   @ ", "  @@@   @@@  ", "             ", "@@@@@@@@@@@@@",
                            "             ", "@@@@@@@@@@@@@"]
    assert gi.read_shape(_bars(infinity_over_equals)) is None


def test_a_blank_picture_a_dot_or_a_rule_is_no_character():
    assert gi.read_shape(gi._Shape(6, 6, [0.0] * 36)) is None
    assert gi.read_shape(_bars(["@@@", "@@@", "@@@"])) is None
    assert gi.read_shape(_bars(["  @  "] * 8)) is None
    cross_over_a_stem = ["   @   "] * 3 + ["@@@@@@@"] + ["   @   "] * 3 + ["       "] + ["   @   "] * 3
    assert gi.read_shape(_bars(cross_over_a_stem)) is None


def test_a_sign_whose_bars_and_outline_disagree_stays_a_picture():
    ink = _ink(_drawn("±", "math"))
    bars = [y for y in range(ink.h) if sum(ink.at(x, y) > gi.INK for x in range(ink.w)) > 20]
    for x in range(ink.w):  # a gap through the minus: its bars now read "⩲", its outline still "±"
        ink.ink[bars[-2] * ink.w + x] = 0.0
    assert gi.read_shape(ink) is None


def _picture_of(text, height=19):
    """A black 2 x 2 picture shown through a mask of the figurine, as The Real Paul Morphy draws them."""
    pix = _drawn(text)
    mask = pymupdf.Pixmap(pix)
    mask.invert_irect(mask.irect)  # white where the ink is
    black = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 2, 2), False)
    black.clear_with(0)
    return black.tobytes("png"), mask.tobytes("png"), pix.width / pix.height * height


def _line_with_pictures(path, pieces, gap=0.0):
    """One line of moves whose figurines are pictures: ("12...", "♘", "f7 13.", "♖", "g1"); ``gap`` points
    of room on each side of a picture."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    x, y = 72.0, 100.0
    for k, piece in enumerate(pieces):
        if k % 2:
            image, mask, width = _picture_of(piece, 12)
            x += gap
            page.insert_image(pymupdf.Rect(x, y - 10, x + width, y + 2), stream=image, mask=mask)
            x += width + gap
        elif piece:
            page.insert_text((x, y), piece, fontname="tibo", fontsize=12)
            x += pymupdf.get_text_length(piece, fontname="tibo", fontsize=12)
    page.insert_text((72, 140), "Black wins a pawn and the game, because the knight cannot get back in time.",
                     fontname="tiro", fontsize=12)
    doc.save(path)
    return path


def test_a_figurine_drawn_as_a_picture_goes_back_into_its_move(tmp_path):
    pdf = _line_with_pictures(tmp_path / "m.pdf", ["12...", "♘", "f7 13.", "♖", "g1 ", "♔", "h8"])
    texts = [b.text for b in extract(pdf).blocks]
    assert "12...♘f7 13.♖g1 ♔h8" in texts


def test_a_figurine_that_opens_its_line_goes_before_the_move(tmp_path):
    pdf = _line_with_pictures(tmp_path / "o.pdf", ["", "♘", "f3 is the move"])
    assert "♘f3 is the move" in [b.text for b in extract(pdf).blocks]


def test_room_around_a_picture_reads_as_word_spaces(tmp_path):
    pdf = _line_with_pictures(tmp_path / "w.pdf", ["15.e4", "♗", "and White wins"], gap=5)
    assert "15.e4 ♗ and White wins" in [b.text for b in extract(pdf).blocks]


def test_a_picture_with_no_text_beside_it_stays_a_picture(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    image, mask, width = _picture_of("♘", 12)
    page.insert_image(pymupdf.Rect(300, 300, 300 + width, 312), stream=image, mask=mask)
    page.insert_text((72, 140), "Black wins a pawn.", fontname="tiro", fontsize=12)
    content = page.get_text("dict")
    glyphs = gi.glyphs_in(content)
    assert [g.text for g in glyphs] == ["♘"]
    assert gi.put_in_lines(content, glyphs) == 0
    assert [b["type"] for b in content["blocks"]] == [1, 0]


def _text_block(*lines):
    """A block of ``page.get_text("dict")``: one span per line, (text, x0, y0, x1)."""
    spans = [{"text": t, "size": 12.0, "bbox": (x0, y0, x1, y0 + 12), "origin": (x0, y0 + 10)}
             for t, x0, y0, x1 in lines]
    return {"type": 0, "bbox": gi._lines_box([{"bbox": s["bbox"]} for s in spans]),
            "lines": [{"bbox": s["bbox"], "spans": [s]} for s in spans]}


def test_a_picture_joins_its_line_across_two_columns_of_text():
    left = _text_block(("12...", 72, 90, 100), ("and", 72, 104, 90))
    right = _text_block(("f7 13.", 112, 90, 140), ("wins", 112, 104, 140))
    picture = pymupdf.Rect(100, 90, 112, 102)
    content = {"blocks": [left, {"type": 1, "bbox": tuple(picture)}, right]}
    assert gi.put_in_lines(content, [gi.Glyph(picture, "♘", picture)]) == 1
    assert content["blocks"] == [left, right]
    assert ["".join(s["text"] for s in line["spans"]) for line in left["lines"]] == ["12...♘f7 13.", "and"]
    assert [line["spans"][0]["text"] for line in right["lines"]] == ["wins"]
    assert right["bbox"] == (112, 104, 140, 116)


def test_the_picture_leaves_the_line_the_translation_rewrites(tmp_path):
    pdf = tmp_path / "s.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    sentence = "After 15.♘e3"
    page.insert_font(fontname="F", fontbuffer=pymupdf.Font("symbol2").buffer)
    page.insert_text((72, 100), "After 15.", fontname="tiro", fontsize=12)
    x = 72 + pymupdf.get_text_length("After 15.", fontname="tiro", fontsize=12)
    page.insert_text((x, 100), "♘", fontname="F", fontsize=12)
    x += pymupdf.Font("symbol2").text_length("♘", fontsize=12)
    page.insert_text((x, 100), "e3", fontname="tiro", fontsize=12)
    x += pymupdf.get_text_length("e3", fontname="tiro", fontsize=12)
    image, mask, width = _picture_of("♗", 12)  # any piece the picture test reads; stands for a sign
    page.insert_image(pymupdf.Rect(x, 90, x + width, 102), stream=image, mask=mask)
    page.insert_text((x + width, 100), " White is better on the queenside.", fontname="tiro", fontsize=12)
    doc.save(pdf)
    book = extract(pdf)
    block = book.blocks[0]
    assert block.text == f"{sentence}♗ White is better on the queenside."
    out = write_layout_pdf(book, {block.id: f"Depois de {sentence}♗ as brancas estão melhor na ala da dama."},
                           tmp_path / "o.pdf")
    assert pymupdf.open(out)[0].get_images() == []


def test_a_line_left_as_it_is_keeps_its_picture(tmp_path):
    pdf = _line_with_pictures(tmp_path / "k.pdf", ["12...", "♘", "f7 13.", "♖", "g1"])
    book = extract(pdf)
    prose = next(b for b in book.blocks if b.text.startswith("Black"))
    out = write_layout_pdf(book, {prose.id: "As pretas ganham um peão e a partida."}, tmp_path / "o.pdf")
    assert len(pymupdf.open(out)[0].get_image_info()) == 2


def test_a_figurine_drawn_as_a_stencil_is_read():
    """A one-bit stencil paints where it is 1: read as a picture it is the negative of the figurine."""
    pix = _drawn("♘")
    stencil = pymupdf.Pixmap(pix)
    stencil.invert_irect(stencil.irect)
    block = {"image": stencil.tobytes("png"), "mask": None, "colorspace": 0}
    known = {}
    assert gi._reading(block, known)[0] == "♘"
    assert gi._reading({**block, "image": pix.tobytes("png"), "colorspace": 1}, known)[0] == "♘"


def test_a_big_picture_is_refused_before_it_is_unpacked(monkeypatch):
    import pymupdf
    from ratica import glyph_images
    big = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 2400, 1600), False)
    big.clear_with(0)
    monkeypatch.setattr(glyph_images, "_rows", lambda pix: pytest.fail("unpacked"))
    assert glyph_images._picture_ink(big.tobytes("png"), None) is None
