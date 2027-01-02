import re
import struct
import zipfile

import pymupdf
import pytest

from ratica import boardfonts, chessfonts, positions
from ratica.docmodel import Block, Book, Part
from ratica.extract import extract
from ratica.render import write_epub, write_pdf

# A board in Marroquin's layout, rank 8 first; Courier plays the diagram font (every glyph as wide as a square).
BOARD = ["t+v+lV*T", "+oWm+oOo", "o+*+oM*+", "+bO*N*+*", "*+*+*B*+", "+*N*+*+*", "pPp+qPpP", "R*+r+*K*"]
FEN = "r1b1kb1r/1pqn1ppp/p3pn2/1Bp1N3/5B2/2N5/PPP1QPPP/R2R2K1"


def _board_page(rows, files="abcdefgh", size=14):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for i, row in enumerate(rows):
        page.insert_text((72, 150 + size * i), row, fontname="cour", fontsize=size)
        page.insert_text((60, 150 + size * i), str(8 - i), fontname="helv", fontsize=8)
    width = pymupdf.get_text_length("x", fontname="cour", fontsize=size)
    for k, letter in enumerate(files):
        page.insert_text((72 + width * (k + 0.3), 150 + size * 8), letter, fontname="helv", fontsize=8)
    return doc, page


def test_the_position_of_a_board_set_in_a_font_is_read_square_by_square():
    _, page = _board_page(BOARD)
    assert positions.read(page, pymupdf.Rect(50, 130, 200, 270)) == (FEN, "")


def test_a_puzzle_number_above_the_board_stays_with_it():
    _, page = _board_page(BOARD)
    page.insert_text((100, 128), "1327", fontname="hebo", fontsize=12)
    assert positions.read(page, pymupdf.Rect(50, 112, 200, 270)) == (FEN, "1327")


def test_a_board_seen_from_blacks_side_is_turned_round():
    _, page = _board_page(BOARD, files="hgfedcba")
    flipped = positions.read(page, pymupdf.Rect(50, 130, 200, 270)).placement
    assert flipped == "/".join(rank[::-1] for rank in FEN.split("/")[::-1])


@pytest.mark.parametrize("rows", [
    # SkakNew (CT-Art): K Q R B N P on light squares, J L S A M O on dark ones; 0 and Z are empty
    ["0Z0lnZkZ", "Z0Z0Spop", "0Z0Z0Z0Z", "Z0ZrZ0L0", "0Z0A0Z0Z", "Z0Z0Z0Z0", "0Z0Z0Z0Z", "Z0Z0Z0Z0"],
])
def test_other_diagram_font_layouts_are_read_too(rows):
    _, page = _board_page(rows)
    assert positions.read(page, pymupdf.Rect(50, 130, 200, 270)).placement == "3qn1k1/4Rppp/8/3r2Q1/3B4/8/8/8"


def test_a_position_read_from_new_in_chess_letters():
    rows = ["TsLdMlSt", "jJjJjJjJ", "._._._._", "_._._._.", "._._._._", "_._._._.", "IiIiIiIi", "rNbQkBnR"]
    _, page = _board_page(rows)
    start = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"
    assert positions.read(page, pymupdf.Rect(50, 130, 200, 270)).placement == start


def test_a_board_that_does_not_read_true_keeps_its_picture():
    wrong_colors = ["+t+vl*VT"] + BOARD[1:]  # a rook on a dark square written as on a light one
    _, page = _board_page(wrong_colors)
    assert positions.read(page, pymupdf.Rect(50, 130, 200, 270)) is None
    marked = BOARD[:3] + ["+bO*N*+x"] + BOARD[4:]  # a mark on a square that is not a piece nor empty
    _, page = _board_page(marked)
    assert positions.read(page, pymupdf.Rect(50, 130, 200, 270)) is None


@pytest.mark.parametrize("rows", [
    BOARD[:1] + ["LoWm+oOo"] + BOARD[2:],  # two black kings
    BOARD[:7] + ["RpPr+*K*"],  # a white pawn on the first rank
])
def test_a_position_that_cannot_be_is_not_read(rows):
    _, page = _board_page(rows)
    assert positions.read(page, pymupdf.Rect(50, 130, 200, 270)) is None


def test_squares_that_are_no_grid_are_not_read():
    _, page = _board_page(["*+" * 32], size=8)  # 64 squares in one row
    assert positions.read(page, pymupdf.Rect(50, 130, 500, 170)) is None
    width = pymupdf.get_text_length("x", fontname="cour", fontsize=14)
    _, page = _board_page(BOARD)
    page.insert_text((72 + width, 150), "*", fontname="cour", fontsize=14)  # over the dark square b8
    assert positions.read(page, pymupdf.Rect(50, 130, 200, 270)) is None
    _, page = _board_page(["t+v+lV T"] + BOARD[1:])  # g8 left out, and b8 set twice: still 64 characters
    page.insert_text((72 + width, 150), "+", fontname="cour", fontsize=14)
    assert positions.read(page, pymupdf.Rect(50, 130, 200, 270)) is None


def test_the_rows_of_a_position_in_a_diagram_font():
    squares = [r.replace("*", " ") for r in BOARD]
    assert boardfonts.rows(FEN, coordinates=False) == ['!""""""""#', *(f"${r}%" for r in squares), "/(((((((()"]
    assert boardfonts.rows(FEN, False, "single") == ["1222222223", *(f"4{r}5" for r in squares), "7888888889"]
    assert boardfonts.rows(FEN, True, "none") == squares  # no frame: the squares alone, and no coordinates


@pytest.mark.parametrize("frame, ranks, files", [("double", "àáâãäåæç", "èéêëìíîï"),
                                                 ("single", "ÀÁÂÃÄÅÆÇ", "ÈÉÊËÌÍÎÏ")])
def test_the_coordinates_belong_to_the_frame_they_are_drawn_in(frame, ranks, files):
    """The coordinates carry their frame's line: the single ones in a double frame gave a thin line on the left
    and at the bottom, and a thick one at the top and on the right."""
    edge = boardfonts.FRAMES[frame]
    lines = boardfonts.rows(FEN, frame=frame)
    assert lines[0] == edge.top[0] + edge.top[1] * 8 + edge.top[2]
    assert "".join(line[0] for line in lines[1:9]) == ranks[::-1]
    assert {line[-1] for line in lines[1:9]} == {edge.sides[1]}
    assert lines[-1] == edge.bottom[0] + files + edge.bottom[2]


def test_a_diagram_font_must_draw_the_whole_board(tmp_path):
    courier = tmp_path / "courier.otf"
    courier.write_bytes(pymupdf.Font("cour").buffer)
    font = boardfonts.load(courier)
    assert font is not None and font.coordinates and font.frame == "double"
    assert font.frames == {"double": True, "single": True, "none": False}
    dingbats = tmp_path / "dingbats.otf"
    dingbats.write_bytes(pymupdf.Font("zadb").buffer)
    assert boardfonts.load(dingbats) is None
    assert boardfonts.find(str(courier)).data == font.data


def test_an_installed_symbol_font_answers_for_plain_letters():
    merida = boardfonts.installed().get("Chess Merida")
    if merida is None:
        pytest.skip("Chess Merida is not installed here")
    raw = pymupdf.Font(fontbuffer=merida.read_bytes())
    fixed = pymupdf.Font(fontbuffer=boardfonts.unicode_font(merida.read_bytes()))
    assert not raw.has_glyph(ord("p")) and fixed.has_glyph(ord("p")) and fixed.has_glyph(0xC8)


def _symbol_font(segments):
    """The table directory and a symbol cmap (3, 0) of format 4, all a font needs for ``unicode_font``:
    ``segments`` are (first code, last code, delta, range offset)."""
    n = len(segments)
    sub = struct.pack(">7H", 4, 16 + 8 * n, 0, 2 * n, 0, 0, 0) + struct.pack(f">{n}H", *(s[1] for s in segments))
    sub += struct.pack(">H", 0) + b"".join(struct.pack(f">{n}H", *(s[k] for s in segments)) for k in (0, 2, 3))
    cmap = struct.pack(">HHHHI", 0, 1, 3, 0, 12) + sub
    return struct.pack(">IHHHH", 0x10000, 1, 16, 0, 0) + b"cmap" + struct.pack(">III", 0, 28, len(cmap)) + cmap


def _cmap(data):
    """(encoding, [(first, last, delta)]) of the font of ``_symbol_font``."""
    start, n = 40, struct.unpack(">H", data[46:48])[0] // 2
    ends = struct.unpack(f">{n}H", data[start + 14:start + 14 + 2 * n])
    starts, deltas = (struct.unpack(f">{n}H", data[start + 16 + 2 * n * k:start + 16 + 2 * n * (k + 1)]) for k in (1, 2))
    return struct.unpack(">H", data[34:36])[0], list(zip(starts, ends, deltas))


def test_a_symbol_font_answers_for_plain_codes_with_the_same_glyphs():
    data = _symbol_font([(0xF020, 0xF07F, (1 - 0xF020) & 0xFFFF, 0), (0xFFFF, 0xFFFF, 1, 0)])
    encoding, segments = _cmap(boardfonts.unicode_font(data))
    assert encoding == 1 and segments == [(0x20, 0x7F, (1 - 0x20) & 0xFFFF), (0xFFFF, 0xFFFF, 1)]


def test_a_symbol_font_with_plain_codes_too_stays_as_it_is():
    data = _symbol_font([(0x20, 0x7F, 1, 0), (0xF020, 0xF07F, 1, 0), (0xFFFF, 0xFFFF, 1, 0)])
    assert boardfonts.unicode_font(data) == data


def test_a_style_the_font_does_not_draw_falls_back(tmp_path):
    font = boardfonts.BoardFont("Plain", b"", {"double": False})  # neither the single frame nor coordinates
    assert (font.frame, font.coordinates) == ("double", False)
    assert (font.styled("single").frame, font.styled("single").coordinates) == ("double", False)
    assert font.styled("none").rows(FEN) == boardfonts.rows(FEN, frame="none")
    full = _font(tmp_path)
    assert [(f.frame, f.coordinates) for f in (full.styled("single"), full.styled("single", False),
                                                full.styled("none"))] == [("single", True), ("single", False),
                                                                          ("none", False)]


def test_every_installed_font_draws_each_frame_it_offers():
    if not boardfonts.installed():
        pytest.skip("no diagram font installed here")
    for name, path in boardfonts.installed().items():
        font = boardfonts.load(path)
        glyphs = pymupdf.Font(fontbuffer=font.data)
        for style, coordinates in font.frames.items():
            used = "".join(boardfonts.rows(FEN, coordinates, style))
            assert all(glyphs.has_glyph(ord(c)) for c in set(used) - {" "}), (name, style)


def _font(tmp_path):
    path = tmp_path / "courier.otf"
    path.write_bytes(pymupdf.Font("cour").buffer)
    return boardfonts.load(path)


def _book_with_a_diagram(tmp_path):
    png = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 200, 200), False)
    png.set_rect(png.irect, (255,))
    diagram = Block("b2", "diagram", "\n".join(BOARD), 1, image=png.tobytes("png"), image_ext="png", width=180,
                    fen=FEN, board_label="1327", parts=[Part(1, (72, 150, 252, 330))])
    blocks = [Block("b1", "paragraph", "White to move.", 1, parts=[Part(1, (72, 100, 400, 120))]), diagram,
              Block("b3", "paragraph", "Black resigned.", 1, parts=[Part(1, (72, 340, 400, 360))])]
    return Book(str(tmp_path / "b.pdf"), "Book", blocks)


def test_the_epub_draws_a_known_position_in_the_diagram_font(tmp_path):
    book, font = _book_with_a_diagram(tmp_path), _font(tmp_path)
    out = write_epub(book, {}, tmp_path / "b.epub", "pt", board=font)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        chapters = "".join(z.read(n).decode("utf-8") for n in names if n.endswith(".xhtml"))
    assert not any(n.endswith(".png") for n in names)  # no picture of the board
    assert any(n.endswith(font.file_name) for n in names)  # the font, once
    assert 'class="board"' in chapters and "çt+v+lV T%" in chapters  # double frame, double coordinates
    single = write_epub(book, {}, tmp_path / "s.epub", "pt", board=font.styled("single", False))
    with zipfile.ZipFile(single) as z:
        chapters = "".join(z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".xhtml"))
    assert "1222222223" in chapters and "4t+v+lV T5" in chapters and "7888888889" in chapters
    assert '<p class="board-label">1327</p>' in chapters
    pictures = write_epub(book, {}, tmp_path / "p.epub", "pt")
    with zipfile.ZipFile(pictures) as z:
        assert any(n.endswith(".png") for n in z.namelist())
    book.blocks[1].fen = ""  # no position read: the font would be dead weight
    unknown = write_epub(book, {}, tmp_path / "u.epub", "pt", board=font)
    with zipfile.ZipFile(unknown) as z:
        assert not any(n.endswith(font.file_name) for n in z.namelist())
        assert any(n.endswith(".png") for n in z.namelist())


def test_the_reflowed_pdf_draws_a_known_position_in_the_diagram_font(tmp_path):
    book, font = _book_with_a_diagram(tmp_path), _font(tmp_path)
    page = pymupdf.open(write_pdf(book, {}, tmp_path / "b.pdf", "pt", board=font))[0]
    assert page.get_images() == []
    rows = [line for line in page.get_text().splitlines() if re.fullmatch(r"\S.{8}\S", line)]
    assert any("t+v+lV T" in r for r in rows) and any("R +r+ K " in r for r in rows)


def test_a_board_without_a_frame_keeps_its_squares_in_place(tmp_path):
    book, font = _book_with_a_diagram(tmp_path), _font(tmp_path).styled("none")
    page = pymupdf.open(write_pdf(book, {}, tmp_path / "b.pdf", "pt", board=font))[0]
    lines = [line for block in page.get_text("rawdict")["blocks"] for line in block.get("lines", [])
             if line["spans"] and "Mono" in line["spans"][0]["font"]]  # Courier, embedded as Nimbus Mono
    rows = ["".join(c["c"] for span in line["spans"] for c in span["chars"]) for line in lines]
    assert rows == [r.replace("*", " ") for r in BOARD]  # eight ranks of eight squares, nothing round them
    starts = {round(line["spans"][0]["chars"][0]["bbox"][0]) for line in lines}
    assert len(starts) == 1  # a rank that opens on a light square (a space) is not shifted left


def test_extraction_gives_a_diagram_its_position(tmp_path, monkeypatch):
    monkeypatch.setattr(chessfonts, "DIAGRAM_NAME", re.compile("courier"))
    doc, page = _board_page(BOARD)
    page.insert_textbox(pymupdf.Rect(72, 290, 520, 320), "The attack breaks through.", fontname="helv", fontsize=11)
    doc.save(tmp_path / "d.pdf")
    board = next(b for b in extract(tmp_path / "d.pdf").blocks if b.kind == "diagram")
    assert board.fen == FEN and board.image


@pytest.mark.parametrize("before", range(16, 24))
def test_a_board_is_never_cut_by_the_end_of_a_page(tmp_path, before):
    book, font = _book_with_a_diagram(tmp_path), _font(tmp_path)
    filler = [Block(f"f{i}", "paragraph", f"Line {i} of the game.", 1, parts=[Part(1, (72, 100, 400, 120))])
              for i in range(before)]
    book.blocks[:1] = filler
    doc = pymupdf.open(write_pdf(book, {}, tmp_path / "b.pdf", "pt", board=font))
    pages = [n for n, page in enumerate(doc) for line in page.get_text().splitlines()
             if re.fullmatch(r"\S.{8}\S", line)]
    assert len(pages) == 10 and len(set(pages)) == 1


def test_no_board_of_a_long_book_is_cut_by_the_end_of_a_page(tmp_path):
    # Moving one cut board to the next page moves everything after it: a book with many boards has to be laid
    # out so that a board never starts where it does not fit, not mended afterwards a few times.
    book, font = _book_with_a_diagram(tmp_path), _font(tmp_path)
    diagram = book.blocks[1]
    blocks = []
    for n in range(60):
        blocks += [Block(f"f{n}.{i}", "paragraph", f"Line {i} of game {n}.", 1, parts=[Part(1, (72, 100, 400, 120))])
                   for i in range(3 + n * 7 % 11)]
        blocks.append(Block(f"d{n}", "diagram", diagram.text, 1, image=diagram.image, image_ext="png", width=180,
                            fen=FEN, board_label=str(n), parts=diagram.parts))
    book.blocks = blocks
    doc = pymupdf.open(write_pdf(book, {}, tmp_path / "b.pdf", "pt", board=font))
    rows = [(n, line) for n, page in enumerate(doc) for line in page.get_text().splitlines()
            if re.fullmatch(r"\S.{8}\S", line)]
    assert len(rows) == 600
    for k in range(60):  # ten rows each, all on one page
        assert len({n for n, _ in rows[10 * k:10 * k + 10]}) == 1, f"board {k} is cut"
