import re

import pymupdf
import pytest

from ratica import chessfonts
from ratica.chessfonts import decode, is_diagram_font, is_figurine_font, looks_like_board, ocr_layer
from ratica.extract import extract


@pytest.mark.parametrize("font, text, expected", [
    ("SemFigNormal", "N", "♘"),
    ("ABCDEF+SemFigBold", "Q", "♕"),
    ("SemFigNormal", "²", "⩲"),  # ChessBase keeps ⩲ in the superscript two
    ("SemFigNormal", "©ƒ‚÷¹‰", "⯹↑→∞⌓⟳"),  # compensation, initiative, attack, unclear, better is, development
    ("SPTimeFig", "¤", "♘"),  # the SP fonts keep the pieces in ¢£¤¥¦ …
    ("FigurineCB TimeSP", "Black", "Black"),  # … and their letters are letters
    ("SkakNew-Figurine", "f", "⩲"),  # SkakNew's lowercase letters are signs …
    ("SkakNew-Figurine", "Nf3", "♘f3"),  # … except a file letter before a rank: a square
    ("NICJoannaNova-Book", "22.f4, the pawn", "22.f4+−, the pawn"),
    ("NICHelveticaUtf-8-Bold", "♔e8!䩱", "♔e8!⩱"),
    ("NICHelveticaCOMYBUtf-8", "30.♗xg5⩱", "30.♗xg5⩲"),  # NIC fonts print ⩲ at U+2A71 …
    ("NICJoannaNova-Book", "b6⩲", "b6⩱"),  # … and ⩱ at U+2A72
    ("NIC-Akzidenz-Medium", "3.Àf3 Àc6 8.Ãe3 ©b6 22.Õhg1 ®f7", "3.♘f3 ♘c6 8.♗e3 ♕b6 22.♖hg1 ♔f7"),  # NIC pieces
    ("NIC-JoannaA", "Af ter 2...d5 3.exd5 ©xd5 the", "Af ter 2...d5 3.exd5 ♕xd5 the"),  # … in the prose too
    ("NIC-JoannaA", "© 2016 New In Chess", "© 2016 New In Chess"),  # … but only before a square
    ("CAChess,Bold", "¤", "♘"),  # the Spanish magazines' figurines: ChessBase SP codes …
    ("CAChess", "¦xd5 £c ¥ ¢", "♖xd5 ♕c ♗ ♔"),
    ("CAChess", " °", " °"),  # … and only the pieces
    ("FigurineHlvHabs", "1.e4 g6 2.d4 ¥g7 3.¤c3", "1.e4 g6 2.d4 ♗g7 3.♘c3"),  # "Habs" fonts: SP codes …
    ("FigurineHlvHabsBold", "Pelikan, Ba", "Pelikan, Ba"),  # … and letters that are letters
    ("FigurineTmsHabsRoman", "Ì", "♘"),  # Everyman's sets each piece alone in its span …
    ("FigurineTmsHabsBold", "Ëxd4 Íf5", "♕xd4 ♗f5"),  # … or right before its square
    ("FigurineHlvHabs", "Índice Î", "Índice Î"),  # a capital of a word stays a letter
    ("FigurineHelvHabs", "¥", "♗"),
    ("DiagramHabsburg-Normal", "Ì", "Ì"),  # a board font, not a figurine one
    ("TimesNewRomanPSMT", "N", "N"),  # other fonts pass as they came
    ("FiggeorgNormal", "²³µ©„ƒ™", "⩲⩱∓⯹⇄↑□"),  # Informator's sign font keeps ChessBase's codes …
    ("FiggeorgBold", "!µ", "!∓"),
    ("FiggeorgNormal", "‹†ºª¼‡", "≤⊕⯼∟⯽⊞"),  # … and the signs of its key: worse is, time, doubled pawns, with…
    ("FiggeorgNormal", "!N", "!N"),  # … but its N is a novelty, not a knight
    ("FiggeorgNormal", "R", "R"),  # and its R "various moves"
])
def test_decode(font, text, expected):
    assert decode(font, text) == expected


def test_figgeorg_is_a_sign_font_not_a_diagram():
    assert is_figurine_font("FiggeorgNormal") and not is_diagram_font("FiggeorgNormal")


# Playing the Stonewall Dutch: ChessBase's figurines and signs in Type3 fonts with no name ("8.Ne5²"), some with
# pieces and signs, some with signs only.
STONEWALL = [("Times", "8."), ("Type3 (380 0 R)", "N"), ("Times", "e5"), ("Type3 (380 0 R)", "²"),
             ("Times", " is one good option. 11.e5? "), ("Type3 (380 0 R)", "N"), ("Times", "g4 13."),
             ("Type3 (380 0 R)", "N"), ("Times", "f4 "), ("Type3 (380 0 R)", "N"), ("Times", "h6"),
             ("Type3 (386 0 R)", "µ"), ("Times", " leaves White overextended. 16."), ("Type3 (380 0 R)", "Q"),
             ("Times", "f3"), ("Type3 (380 0 R)", "©"), ("Times", " and 9...0-0 10.a3 "), ("Type3 (380 0 R)", "R"),
             ("Times", "c8 11."), ("Type3 (380 0 R)", "R"), ("Times", "b1 "), ("Type3 (380 0 R)", "N"),
             ("Times", "h5"), ("Type3 (386 0 R)", "„"), ("Times", " Black has play. 18."), ("Type3 (380 0 R)", "Q"),
             ("Times", "xe3"), ("Type3 (386 0 R)", "ƒ"), ("Times", " and 21."), ("Type3 (380 0 R)", "N"),
             ("Times", "e4"), ("Type3 (380 0 R)", "÷")]


def test_unnamed_fonts_with_chessbase_codes_are_found():
    found = chessfonts.chessbase_fonts(STONEWALL)
    assert found == {"Type3 (380 0 R)", "Type3 (386 0 R)"}
    assert decode("Type3 (380 0 R)", "²", chessbase=found) == "⩲"
    assert decode("Type3 (380 0 R)", "N", chessbase=found) == "♘"
    assert decode("Type3 (386 0 R)", "µ", chessbase=found) == "∓"
    assert decode("Times", "e5", chessbase=found) == "e5"


def test_type3_fonts_with_a_sign_or_two_each_count_together():
    # One Type3 font per page or chapter (Stonewall, Jiganchine): one sign each, and the key to the symbols, where
    # no move comes before the sign.
    spans = [("Times", "16.Bb2 Ndf6"), ("Type3 (181 0 R)", "„"), ("Times", " 18.N3h2"), ("Type3 (137 0 R)", "²"),
             ("Times", " and 41.Qxb5"), ("Type3 (449 0 R)", "²"), ("Times", "Key to symbols used"),
             ("Type3 (56 0 R)", "²"), ("Times", "White is slightly better"), ("Type3 (56 0 R)", "©"),
             ("Times", "with compensation"), ("Times", "© 2018 by the author")]
    assert chessfonts.chessbase_fonts(spans) == {"Type3 (181 0 R)", "Type3 (137 0 R)", "Type3 (449 0 R)",
                                                 "Type3 (56 0 R)"}
    assert chessfonts.chessbase_fonts(spans[:4]) == set()  # two signs: too few to tell


def test_a_text_font_that_only_carries_the_signs_is_found():
    # The Portuguese Sakaev: its prose is in FreeSans, and Times sets nothing but ChessBase's sign codes.
    spans = [("FreeSans", "7.gxh5 Nh6 8. Nge2"), ("TimesNewRomanPSMT", "²"), ("FreeSans", ", Tischbierek-Weiss."),
             ("FreeSans", "Em 21. Rxf1, teria ocorrido 21... Nxc2"), ("TimesNewRomanPSMT", "µ"),
             ("FreeSans", ", com a vantagem. 23. Rad1"), ("TimesNewRomanPSMT", "ƒ"),
             ("FreeSans", ", com uma forte iniciativa. 19. Re3 "), ("TimesNewRomanPSMT", "‚"),
             ("FreeSans", " e o ataque. 6.Nd4 Bc5"), ("TimesNewRomanPSMT", "°"),  # a sign with no Unicode one
             ("FreeSans", ".")] * 5 + [("FreeSans", "21. Ne4 permitiria"), ("TimesNewRomanPSMT", "e4")]
    found = chessfonts.chessbase_fonts(spans)
    assert found == {"TimesNewRomanPSMT"}
    assert decode("TimesNewRomanPSMT", "²", chessbase=found) == "⩲"
    assert decode("TimesNewRomanPSMT", "e4", chessbase=found) == "e4"
    assert decode("TimesNewRomanPSMT", "°", chessbase=found) == "°"


@pytest.mark.parametrize("spans", [
    # © and µ in prose: a copyright line and a unit, in the font of the text
    [("Times", "© 2017 Quality Chess"), ("Times", "a grain of 5 µm"), ("Times", "11.e5 Ng4 12.Nf4²"),
     ("Times", "is the main line.")] * 3,
    # a font that sets only the copyright sign, before a year, not after a move
    [("Symbol", "©"), ("Times", " 2019 by the author. All rights reserved.")] * 5,
    # signs after a move, but in a font that sets text too
    [("Times", "13.Nf4"), ("Arial", "µ"), ("Arial", " Black is better and wins."),
     ("Times", "15.Ne4"), ("Arial", "²"), ("Arial", " White is a little better, see the next game.")] * 3,
    # too few to tell
    [("Type3 (9 0 R)", "8.Ne5"), ("Type3 (12 0 R)", "²")],
    # the ellipsis of Black's move numbers, set alone in a bold font after a move (Keres: "d2+ 8 …")
    [("Type3 (5 0 R)", "8.Rd2+"), ("Type3 (7 0 R)", "8 …"), ("Type3 (5 0 R)", "Kb3")] * 5,
])
def test_prose_with_the_same_characters_is_left_alone(spans):
    assert chessfonts.chessbase_fonts(spans) == set()


def test_font_kinds():
    assert is_figurine_font("SemFigNormal") and not is_diagram_font("SemFigNormal")
    assert is_diagram_font("Chess-Merida") and is_diagram_font("SkakNew-Diagram") and is_diagram_font("NICRoest")
    assert not is_diagram_font("TimesNewRomanPSMT") and not is_figurine_font("ArialMT")
    assert is_figurine_font("CAChess,Bold") and not is_diagram_font("CAChess")  # "chess" in a figurine font's name


def test_board_rows():
    assert looks_like_board("t+v+lV*T\n+oWm+oOo")
    assert looks_like_board("IiI_.iIi IiI_.iIi")  # NIC sets every row twice
    assert not looks_like_board("Black can try to defend with:")


@pytest.mark.parametrize("text, axis", [
    ("a b c d e f g h", True), ("d e f g h", True), ("8 7 6 5 4 3 2 1", True), ("a b", True),
    ("a bad move", False), ("1 9", False), ("e4", False),
])
def test_board_axis(text, axis):
    assert bool(chessfonts.BOARD_AXIS.match(text)) is axis


def test_ocr_layer():
    assert ocr_layer({"FD123"}, "") == "font FD123"
    assert ocr_layer({"Times"}, "ABBYY FineReader 15") == "producer finereader"
    assert ocr_layer({"Times", "SemFigNormal"}, "Adobe InDesign") is None


BOARD = ["t+v+lV*T", "+oWm+oOo", "o+*+oM*+", "+bO*N*+*", "*+*+*B*+", "+*N*+*+*", "pPp+qPpP", "R*+r+*K*"]


def test_board_is_a_diagram_and_its_caption_stays_text(tmp_path, monkeypatch):
    monkeypatch.setattr(chessfonts, "DIAGRAM_NAME", re.compile("times"))  # base-14 fonts only: Times plays the board
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(pymupdf.Rect(72, 100, 520, 130), "Black can try to defend with:", fontname="helv",
                        fontsize=11)
    for i, row in enumerate(BOARD):
        page.insert_text((72, 150 + 14 * i), row, fontname="tiro", fontsize=14)
    page.insert_textbox(pymupdf.Rect(72, 290, 520, 320), "The attack breaks through.", fontname="helv", fontsize=11)
    doc.save(tmp_path / "d.pdf")

    kinds = {b.text.split("\n")[0]: b.kind for b in extract(tmp_path / "d.pdf").blocks}
    assert kinds["Black can try to defend with:"] == "paragraph"
    assert kinds["The attack breaks through."] == "paragraph"
    assert {k for t, k in kinds.items() if t in BOARD} == {"diagram"}


def test_factory_ocr_pdf_gets_a_warning(tmp_path):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "Some text of a scanned book.", fontname="helv", fontsize=11)
    doc.set_metadata({"producer": "ABBYY FineReader 15"})
    doc.save(tmp_path / "s.pdf")
    warnings = extract(tmp_path / "s.pdf").warnings
    assert len(warnings) == 1 and "OCR" in warnings[0]


def test_a_font_with_only_lone_piece_letters_is_a_figurine_font():
    spans = [("Type3 (318 0 R)", "Q"), ("Type3 (318 0 R)", "K"), ("Type3 (318 0 R)", "N"),
             ("Type3 (118 0 R)", "Threatening mate on d8."), ("Type3 (118 0 R)", "Q"),  # a text font, too
             ("Type3 (9 0 R)", "B"), ("Type3 (9 0 R)", "R")]  # too few to tell
    assert chessfonts.lone_piece_fonts(spans) == {"Type3 (318 0 R)"}
    assert decode("Type3 (318 0 R)", "Q", {"Type3 (318 0 R)"}) == "♕"


def test_unnamed_figurine_font_is_read_as_figurines(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    helv, tiro = pymupdf.Font("helv"), pymupdf.Font("tiro")  # Times plays a figurine font with no telling name
    for i, (num, piece, square) in enumerate([("18.", "Q", "d6+ "), ("19.", "K", "e8 "), ("20.", "N", "f3 ")]):
        y = 100 + 14 * i
        tw.append((72, y), f"Then {num}", font=helv, fontsize=11)
        x = 72 + helv.text_length(f"Then {num}", 11)
        tw.append((x, y), piece, font=tiro, fontsize=11)
        tw.append((x + tiro.text_length(piece, 11), y), f"{square}wins at once.", font=helv, fontsize=11)
    tw.write_text(page)
    doc.save(tmp_path / "f.pdf")
    text = " ".join(b.text for b in extract(tmp_path / "f.pdf").blocks)
    assert "18.♕d6+" in text and "19.♔e8" in text and "20.♘f3" in text


def test_unnamed_chessbase_font_reads_its_signs(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    helv, tiro = pymupdf.Font("helv"), pymupdf.Font("tiro")  # Times plays a Type3 copy of SemFig
    lines = [("8.", "N", "e5", "²", " is one good option."), ("13.", "N", "h6", "µ", " leaves White overextended."),
             ("16.", "Q", "f3", "©", " with play for the pawn."), ("21.", "N", "e4", "÷", " is unclear.")]
    for i, (num, piece, square, sign, rest) in enumerate(lines):
        y, x = 100 + 14 * i, 72.0
        for text, font in ((f"Then {num}", helv), (piece, tiro), (square, helv), (sign, tiro), (rest, helv)):
            tw.append((x, y), text, font=font, fontsize=11)
            x += font.text_length(text, 11)
    tw.write_text(page)
    doc.save(tmp_path / "s.pdf")
    text = " ".join(b.text for b in extract(tmp_path / "s.pdf").blocks)
    assert "8.♘e5⩲ is" in text and "13.♘h6∓ leaves" in text and "16.♕f3⯹ with" in text and "21.♘e4∞ is" in text


def test_bold_moves_on_their_own_line_stay_apart_from_the_comment(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    tw.append((72, 100), "16.Ng6!", font=pymupdf.Font("hebo"), fontsize=11)
    tw.append((72, 114), "A strong move. Black was probably counting on", font=pymupdf.Font("helv"), fontsize=11)
    tw.append((72, 128), "another plan, but he missed a tactical nuance.", font=pymupdf.Font("helv"), fontsize=11)
    tw.write_text(page)
    doc.save(tmp_path / "m.pdf")
    texts = [b.text for b in extract(tmp_path / "m.pdf").blocks]
    assert texts[0] == "16.Ng6!" and texts[1].startswith("A strong move.")


def test_a_diagram_gets_one_picture_of_its_board_and_coordinates(tmp_path, monkeypatch):
    monkeypatch.setattr(chessfonts, "DIAGRAM_NAME", re.compile("times"))
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for i, row in enumerate(BOARD):  # one block per row, as some books set their boards
        page.insert_text((72, 150 + 14 * i), row, fontname="tiro", fontsize=14)
        page.insert_text((60, 150 + 14 * i), str(8 - i), fontname="helv", fontsize=8)
    page.insert_text((72, 270), "a b c d e f g h", fontname="helv", fontsize=8)
    page.insert_textbox(pymupdf.Rect(72, 290, 520, 320), "The attack breaks through.", fontname="helv", fontsize=11)
    doc.save(tmp_path / "d.pdf")

    blocks = extract(tmp_path / "d.pdf").blocks
    pictures = [b for b in blocks if b.image]
    assert len(pictures) == 1 and pictures[0].kind == "diagram" and pictures[0].image[:4] == b"\x89PNG"
    picture = pymupdf.Pixmap(pictures[0].image)
    assert picture.width > 70 * 200 / 72  # the whole board, at least
    assert picture.n == 1  # a black and white board is saved in gray: half the size in the EPUB


def test_a_diagram_with_color_keeps_its_color(tmp_path, monkeypatch):
    monkeypatch.setattr(chessfonts, "DIAGRAM_NAME", re.compile("times"))
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for i, row in enumerate(BOARD):
        page.insert_text((72, 150 + 14 * i), row, fontname="tiro", fontsize=14)
    page.draw_line((80, 240), (150, 160), color=(0.85, 0.1, 0.1), width=1.5)  # a red arrow over the board
    doc.save(tmp_path / "c.pdf")

    board = next(b for b in extract(tmp_path / "c.pdf").blocks if b.image)
    assert pymupdf.Pixmap(board.image).n == 3


def test_a_board_set_square_by_square_is_one_diagram():
    # Some books set every square as a text of its own: 64 blocks, with the coordinates along the edges.
    from ratica.docmodel import Block, Part
    from ratica.extract import _picture_diagrams
    doc = pymupdf.open()
    doc.new_page(width=595, height=842)
    blocks = [Block("p0", "paragraph", "White to move.", 1, parts=[Part(1, (72, 100, 300, 112), size=11)])]
    for i, row in enumerate(BOARD):
        for j, square in enumerate(row):
            x, y = 80 + 16 * j, 130 + 16 * i
            blocks.append(Block(f"s{i}{j}", "diagram", square, 1, parts=[Part(1, (x, y, x + 16, y + 16), size=16)]))
        rank = Part(1, (70, 134 + 16 * i, 76, 142 + 16 * i), size=8)
        blocks.append(Block(f"r{i}", "mark", str(8 - i), 1, parts=[rank]))
    blocks.append(Block("p1", "paragraph", "The attack breaks through.", 1,
                        parts=[Part(1, (72, 290, 300, 302), size=11)]))

    out = _picture_diagrams(doc, blocks)
    assert [b.id for b in out] == ["p0", "s00", "p1"]
    board = out[1]
    assert board.image[:4] == b"\x89PNG" and len(board.parts) == 64 + 8 and board.text.startswith("t\n+\n")



def test_text_in_the_block_of_a_board_is_read_as_text(tmp_path, monkeypatch):
    """Sakaev: the moves and the comment under a board were in the board's block, and all of it became the
    diagram, the comment untranslated."""
    monkeypatch.setattr(chessfonts, "DIAGRAM_NAME", re.compile("times"))
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for i, row in enumerate(BOARD):
        page.insert_text((72, 150 + 14 * i), row, fontname="tiro", fontsize=14)
    page.insert_text((72, 150 + 14 * 8), "26.c5! axb4 27.cxd6 c5", fontname="helv", fontsize=11)
    page.insert_text((72, 150 + 14 * 9), "Even worse is 27...cxd6", fontname="helv", fontsize=11)
    doc.save(tmp_path / "b.pdf")

    kinds = {b.text.split("\n")[0]: b.kind for b in extract(tmp_path / "b.pdf").blocks}
    assert {k for t, k in kinds.items() if t in BOARD} == {"diagram"}
    assert kinds["26.c5! axb4 27.cxd6 c5 Even worse is 27...cxd6"] == "paragraph"


def _span(font, text):
    return {"font": font, "text": text}


def test_chess_merida_in_the_text_of_a_russian_book_is_read_as_figurines():
    """Kalinichenko's "Bobby Fischer" (Eksmo, 2014): "17.♘e1 ♖ae8" came out "17. \\x02e1  ae8", the rook a space."""
    font, text = "HBJNGJ+Chess-Merida-Regular", "HBJMHM+JournalC"
    line = [_span(text, "17. "), _span(font, "\x02"), _span(text, "e1 "), _span(font, " "), _span(text, "ae8 "),
            _span(font, "\x04"), _span(text, "h5 "), _span(font, "\x03"), _span(text, "c4 "), _span(font, "!"),
            _span(text, "g7")]
    assert "".join(s["text"] for s in chessfonts.decode_line(line)) == "17. ♘e1 ♖ae8 ♕h5 ♗c4 ♔g7"


@pytest.mark.parametrize("font, parts, expected", [
    # A queen and a rook in "Two Rooks Save the Day" (2026), which came out "1.Ixa7+! Kxa7 2.Ga2+".
    ("ISChess", ["1.", "I", "xa7+! ", "K", "xa7 2.", "G", "a2+"], "1.♕xa7+! ♔xa7 2.♖a2+"),
    ("ISChess", ["6.", "E", "b5 ", "C", "gf6"], "6.♗b5 ♘gf6"),
    ("ISChess", ["38. ", "K", "е3 ", "C", ":a4"], "38. ♔e3 ♘:a4"),  # the file in Cyrillic, a capture with ":"
    ("Chess Alpha", ["16.f3 ", "h", "d7 17.", "b", "d2 ", "r", "ab1"], "16.f3 ♘d7 17.♗d2 ♖ab1"),
    # Black's pieces are the small letters: "135. Rd8 rd8 Rd8" came out "135. Td8 Td8".
    ("ABCDEF+DiagramTTFritz", ["135. ", "R", "d8 ", "r", "d8 ", "R", "d8"], "135. ♖d8 ♜d8 ♖d8"),
    ("DiagramTTFritz", ["198. ", "P", "g5 ", "q", "g5 ", "L", "g5"], "198. ♙g5 ♛g5 ♗g5"),
    ("DiagramTTFritz", ["the bishop is ", "L", ", the pawn "], "the bishop is L, the pawn "),  # the key of letters
])
def test_the_pieces_a_board_font_sets_in_the_text_are_read_as_figurines(font, parts, expected):
    line = [_span(font if len(p.strip()) == 1 else "TimesNewRoman", p) for p in parts]
    assert "".join(s["text"] for s in chessfonts.decode_line(line)) == expected


def test_a_row_of_a_board_in_those_fonts_stays_a_board():
    for font in ("ISChess", "Chess Alpha", "DiagramTTFritz"):
        board = [_span(font, "K"), _span(font, "a1"), _span(font, "rhbqkbhr")]
        assert chessfonts.decode_line(board) == board


def test_a_line_of_a_merida_board_is_not_read_as_figurines():
    board = [_span("Chess-Merida-Regular", "!\"\"\"\"\"\"\"\"#"), _span("Chess-Merida-Regular", " ")]
    assert chessfonts.decode_line(board) == board


@pytest.mark.parametrize("text, expected", [
    ("1. е4 с5 21. а3", "1. e4 c5 21. a3"),  # Cyrillic е, с, а
    ("23. ♘xе4 ♖xс5+", "23. ♘xe4 ♖xc5+"),
    ("с 5 ходами, село, ас2а", "с 5 ходами, село, ас2а"),  # words and a preposition stay as they are
    ("№ 4 Испанская партия (С87)", "№ 4 Испанская партия (C87)"),  # an ECO code in Cyrillic С
    ("25.♘хе7+ ♖хс8", "25.♘xe7+ ♖xc8"),  # the Cyrillic kha as the x of a capture
    ("27. bа bа 28. c5 dс", "27. ba ba 28. c5 dc"),  # pawn captures with a Cyrillic file
    ("её и се, ее", "её и се, ее"),  # Russian words of those letters are no captures
])
def test_squares_typed_in_cyrillic_letters_are_written_in_latin_ones(text, expected):
    assert chessfonts.latin_squares(text) == expected


def test_a_cyrillic_piece_with_a_cyrillic_file_is_a_move():
    from ratica.chessfonts import latin_squares
    assert latin_squares("Лс1 Крс2 Сс4") == "Лc1 Крc2 Сc4"
