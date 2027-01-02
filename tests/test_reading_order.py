"""Reading order of digital pages in two columns, and running heads of chapters."""
import pymupdf

from ratica.extract import extract

LEFT_TOP = "The first column opens the page with a paragraph that has several words in it."
LEFT_END = "This paragraph runs to the foot of the first column and goes on in the"
RIGHT_TOP = "second column, where the sentence ends."
RIGHT_END = "The second column has its own last paragraph as well."


def test_two_columns_are_read_one_after_the_other_and_a_paragraph_flows_across(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    # Written right column first, as some programs place them: the PDF's order is not the reading order.
    page.insert_textbox(pymupdf.Rect(320, 80, 540, 130), RIGHT_TOP, fontname="tiro", fontsize=10)
    page.insert_textbox(pymupdf.Rect(320, 400, 540, 450), RIGHT_END, fontname="tiro", fontsize=10)
    page.insert_textbox(pymupdf.Rect(50, 80, 270, 130), LEFT_TOP, fontname="tiro", fontsize=10)
    page.insert_textbox(pymupdf.Rect(50, 700, 270, 760), LEFT_END, fontname="tiro", fontsize=10)
    doc.save(tmp_path / "cols.pdf")
    texts = [b.text for b in extract(tmp_path / "cols.pdf").blocks if b.translatable]
    assert texts == [LEFT_TOP, f"{LEFT_END} {RIGHT_TOP}", RIGHT_END]


def test_a_label_beside_its_text_is_no_column(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for y, label, text in ((100, "Monday", "The library opened a new reading room."),
                           (140, "Friday", "A short event in the hall downstairs.")):
        page.insert_text((60, y), label, fontname="hebo", fontsize=10)
        page.insert_text((330, y), text, fontname="tiro", fontsize=10)
    doc.save(tmp_path / "labels.pdf")
    texts = [b.text for b in extract(tmp_path / "labels.pdf").blocks if b.translatable]
    assert texts.index("Monday") < texts.index("The library opened a new reading room.") < texts.index("Friday")


def _book_with_heads(path, heads):
    """A 12-page book; ``heads`` maps a page (1-based) to the running head at its top."""
    doc = pymupdf.open()
    for pno in range(1, 13):
        page = doc.new_page(width=595, height=842)
        if pno in heads:
            page.insert_text((60, 40), heads[pno], fontname="tiro", fontsize=9)
        page.insert_textbox(pymupdf.Rect(60, 200, 530, 300), f"Body text of page {pno} with enough words in it.",
                            fontname="tiro", fontsize=11)
        page.insert_text((290, 820), str(pno), fontname="tiro", fontsize=9)
    doc.save(path)
    return path


def test_a_chapter_running_head_and_a_one_off_head_in_the_same_place_are_headers(tmp_path):
    heads = {3: "Chapter 2 - Pawns", 5: "Chapter 2 - Pawns", 7: "Chapter 2 - Pawns", 11: "Chapter 3 - Kings"}
    book = extract(_book_with_heads(tmp_path / "heads.pdf", heads))
    kinds = {b.text: b.kind for b in book.blocks}
    assert kinds["Chapter 2 - Pawns"] == "header"
    assert kinds["Chapter 3 - Kings"] == "header"  # once only, but where the others sit, in their size


def test_a_margin_line_that_repeats_without_a_word_is_no_header(tmp_path):
    heads = {3: "12. Qf5!", 5: "13. Qf5!", 7: "14. Qf5!"}
    book = extract(_book_with_heads(tmp_path / "moves.pdf", heads))
    assert all(b.kind != "header" for b in book.blocks if "Qf5" in b.text)


def _l(text, x0, x1, font="Times-Roman"):
    return {"text": text, "bbox": (x0, 0, x1, 10), "spans": [{"text": text, "font": font, "flags": 0, "size": 10}]}


def test_lines_set_apart_in_other_styles_are_blocks_of_their_own():
    from ratica.extract import _split_styles
    box = [_l("Game 25", 410, 449, "Times-Italic"), _l("Semi-Slav Defence", 393, 467),
           _l("Vladimir Kramnik – Jaan Ehlvest", 358, 501, "Times-Bold")]
    assert [[l["text"] for l in p] for p in _split_styles(box)] == [["Game 25"], ["Semi-Slav Defence"],
                                                                    ["Vladimir Kramnik – Jaan Ehlvest"]]


def test_a_bold_line_inside_running_text_stays_in_its_paragraph():
    from ratica.extract import _split_styles
    para = [_l("The first line of the paragraph reaches the right", 50, 300),
            _l("WHOLE LINE IN BOLD THAT ALSO REACHES THE RIGHT", 50, 300, "Times-Bold"),
            _l("and the paragraph ends here.", 50, 180)]
    assert len(_split_styles(para)) == 1


def test_a_line_that_ends_in_a_move_number_goes_on_in_the_next():
    from ratica.extract import _split_styles
    solution = [_l("2. ... Kf7 3. Rf8+ Kg6 7. R:d7 h2 8.", 73, 539, "Times-Bold"), _l("Rg7+ and Win.", 259, 353)]
    assert len(_split_styles(solution)) == 1


def test_two_centred_lines_of_a_heading_part_even_at_the_same_width():
    from ratica.extract import _split_styles
    heading = [_l("Julian Hodgson – Dragan Paunovic", 91, 243, "Times-Bold"),
               _l("London vs Belgrade, Telex match 1976", 88, 246)]
    assert len(_split_styles(heading)) == 1  # without the page's measure nothing tells them from a paragraph
    assert len(_split_styles(heading, measure=228)) == 2
    prose = [_l("A whole line of the paragraph in bold that is wide", 50, 278, "Times-Bold"),
             _l("and the plain line under it, as wide as the column", 50, 278)]
    assert len(_split_styles(prose, measure=228)) == 1


def _cell(text, x0, x1, y=0, size=10.5, font="Joanna"):
    span = {"text": text, "font": font, "flags": 0, "size": size, "color": 0, "bbox": (x0, y, x1, y + 13)}
    return {"text": text, "bbox": (x0, y, x1, y + 13), "spans": [span]}


def test_a_justified_line_stored_word_by_word_is_one_line_of_prose():
    """Sakaev: "Another   tempting   possibility" spread over the measure, each word a line of its own in the
    PDF. As cells of a table, the paragraph was written in three pieces and did not fit."""
    from ratica.extract import _cells, _justified_words, _rows
    words = [_cell("Another ", 62, 105), _cell("tempting ", 121, 168), _cell("possibility ", 184, 236)]
    lines = [*words, _cell("was 13...0-0. Then, 14.Bg5 (White ", 62, 236, 13),
             _cell("is promised nothing by either ", 62, 236, 26)]
    rows = _rows(lines)
    cells = [_cells(r) for r in rows]
    assert len(cells[0]) == 3 and _justified_words(cells[0], rows[0], rows, cells)
    assert not _justified_words(cells[1], rows[1], rows, cells)  # one cell: nothing to join


def test_cells_of_a_table_stay_cells():
    from ratica.extract import _cells, _justified_words, _rows
    # unequal gaps: columns, not words spread over a line
    lines = [_cell("Opening ", 62, 105), _cell("Games ", 160, 190), _cell("Score ", 210, 240),
             _cell("The table lists the openings of the book ", 62, 240, 13)]
    rows = _rows(lines)
    cells = [_cells(r) for r in rows]
    assert len(cells[0]) == 3 and not _justified_words(cells[0], rows[0], rows, cells)
    # no line of the block has the row's measure
    rows = _rows(lines[:3] + [_cell("A shorter line ", 62, 180, 13)])
    cells = [_cells(r) for r in rows]
    assert not _justified_words(cells[0], rows[0], rows, cells)


def test_a_heading_in_large_type_over_a_smaller_line_is_cut_from_it():
    """150 Endgame Studies: "№ 28" at 30 points over "Niva, July 1911" at 15. As one block, the translation
    was written at 30 points and did not fit."""
    from ratica.extract import _split_styles
    heading = [_cell("№ 28", 273, 339, 149, 30), _cell("Niva, July 1911", 258, 354, 182, 15)]
    assert [[l["text"] for l in p] for p in _split_styles(heading)] == [["№ 28"], ["Niva, July 1911"]]
    # a smaller line that starts in lower case goes on with the text above it
    assert len(_split_styles([_cell("The King's Gambit", 62, 236, 0, 14), _cell("and its ideas", 62, 150, 16, 10)])) == 1
    # a drop capital does not make its line large
    drop = _cell("A", 62, 80, 0, 30)
    drop["spans"].append({**drop["spans"][0], "text": "nother tempting possibility was", "size": 10.5})
    drop["text"] = "Another tempting possibility was"
    assert len(_split_styles([drop, _cell("13...0-0. Then, 14.Bg5 is played", 62, 236, 13)])) == 1


def _part(*boxes, size=10.0, justified=True):
    from ratica.docmodel import Part
    return Part(page=1, rect=(0, 0, 0, 0), size=size, lines=len(boxes), justified=justified,
                boxes=[(x0, 0, x1, 10) for x0, x1 in boxes])


COLUMN = [(72, 540)] * 3 + [(84, 540)] * 2  # lines of prose, two of them indented by 12 points


def test_a_caption_centred_under_its_column_is_centred():
    from ratica.extract import _centred
    assert _centred(_part((260, 352)), COLUMN, [])  # "White to move", middle 306 like the column's
    assert not _centred(_part((72, 200)), COLUMN, [])  # a short line from the left edge
    assert not _centred(_part((84, 520)), COLUMN, [])  # starts where paragraphs are indented
    assert not _centred(_part((300, 520)), COLUMN, [])  # inset, but its middle is not the column's


def test_lines_ragged_at_both_ends_around_one_middle_are_centred():
    from ratica.extract import _centred
    assert _centred(_part((84, 528), (291, 321)), [], [])  # "1. Rc8 Q:c8 … Nb6+" / "and Win."
    # an indented first line over a full one: their middles are apart by half the indent
    assert not _centred(_part((94, 512), (72, 519), size=15), [], [])
    # a justified paragraph whose short last line happens to sit in the middle stays justified
    assert not _centred(_part((72, 540), (72, 540), (250, 362)), [], [])
    assert _centred(_part((72, 540), (100, 512), (250, 362), justified=False), [], [])


def test_a_page_without_prose_takes_the_column_of_the_books_pages_on_its_side():
    """150 Endgame Studies: a page holds "№ 28", "Niva, July 1911" and "White to move and Win." only."""
    from ratica.extract import _centred
    assert not _centred(_part((258, 354), size=15), [], [])
    assert _centred(_part((258, 354), size=15), [], COLUMN)


def test_a_line_of_the_paragraphs_measure_cut_only_where_the_style_changes_is_prose():
    """Manual de finales: "… oposición a distancia.  Es bastante sencillo y consiste …" in bold, roman and bold,
    the word space after the full stop widened by the justification. As cells, the paragraph came out in three
    pieces, one of them starting mid-line, and did not fit."""
    from ratica.extract import _cells, _justified_words, _rows
    lines = [_cell("oposición a distancia. ", 77, 224, 0, 15, "Liberation-Bold"),
             _cell("Es bastante sencillo y ", 233, 379, 0, 15),
             _cell("consiste en usar una", 388, 534, 0, 15, "Liberation-Bold"),
             _cell("maniobra de rodeo para convertir la oposición", 77, 533.3, 17, 15, "Liberation-Bold")]
    rows = _rows(lines)
    cells = [_cells(r) for r in rows]
    assert len(cells[0]) == 2 and _justified_words(cells[0], rows[0], rows, cells)
    # a label set far from its text stays a cell of its own
    lines = [_cell("Rook endings ", 77, 160, 0, 15, "Liberation-Bold"), _cell("are the most common ones", 200, 534, 0, 15),
             _cell("maniobra de rodeo para convertir la oposición", 77, 533.3, 17, 15)]
    rows = _rows(lines)
    cells = [_cells(r) for r in rows]
    assert len(cells[0]) == 2 and not _justified_words(cells[0], rows[0], rows, cells)


def test_a_small_first_line_indent_starts_a_paragraph():
    """No estudies aperturas: paragraphs indented by 0.7 of the font size, set without space between them."""
    from ratica.extract import _split_indents
    lines = [_cell("Este gambito se da en la apertura italiana tras", 82.5, 539, 0, 15),
             _cell("3.Ac4 Cd4!?", 72, 149, 17, 15),
             _cell("La idea de las negras es muy simple: tentar a", 82.5, 540, 34, 15),
             _cell("que permite la trampa táctica …Dg5 con amenazas", 72, 539, 51, 15)]
    assert [len(p) for p in _split_indents(lines)] == [2, 2]


def test_a_list_marker_drawn_as_a_shape_starts_an_item():
    """Manual de finales draws "■" as a filled square before each item. The second item ("Tampoco sirve…") was
    read as the first one's last line, and its marker stayed alone on the page."""
    import pymupdf

    from ratica.extract import _split_items
    lines = [_cell("Las negras ganarían la oposición después de 2. Rg2? Rg4", 107, 533, 0, 15),
             _cell("+.", 107, 119, 17, 15),
             _cell("Tampoco sirve 2. Rh2? Rg4 3. f5 R×f5! 4. Rg3 Rg5–+.", 107, 439, 34, 15)]
    dots = [pymupdf.Rect(93, 4.8, 97.5, 9.2), pymupdf.Rect(93, 38.8, 97.5, 43.2)]
    items = _split_items(lines, dots)
    assert [(m, [l["text"] for l in seg]) for m, seg in items] == [
        ("•", [lines[0]["text"], "+."]), ("•", [lines[2]["text"]])]
    assert all(seg[0]["own_marker"] for _, seg in items)  # the drawn marker stays on the page as it is
    assert len(_split_items(lines)) == 1
    # a shape far from the line, or beside another line, marks nothing
    assert len(_split_items(lines, [pymupdf.Rect(40, 38.8, 44.5, 43.2), pymupdf.Rect(93, 60, 97.5, 64)])) == 1


def test_items_with_drawn_markers_are_read_from_the_page(tmp_path):
    import pymupdf

    from ratica.extract import extract
    doc = pymupdf.open()
    page = doc.new_page()
    for y, text in ((100, "The first item of the list, which is long enough"), (115, "and goes on here."),
                    (130, "The second item of the list.")):
        page.insert_text((107, y), text, fontname="tiro", fontsize=11)
    for y in (96, 126):
        page.draw_rect(pymupdf.Rect(93, y - 2.2, 97.5, y + 2.2), color=None, fill=(0, 0, 0))
    doc.save(tmp_path / "dots.pdf")
    items = [b for b in extract(tmp_path / "dots.pdf").blocks if b.kind == "item"]
    assert [b.text for b in items] == ["The first item of the list, which is long enough and goes on here.",
                                      "The second item of the list."]
    assert not any(p.marker_in_box for b in items for p in b.parts)


def test_a_list_item_goes_on_on_the_next_page():
    """No estudies aperturas: "… Con iniciativa y poco" at the foot of a page, "reloj, quien …" at the top of the
    next. Read as an item and a paragraph, the item stopped mid-sentence."""
    from ratica.docmodel import Block, Part
    from ratica.extract import _merge
    part = Part(page=36, rect=(0, 0, 1, 1), size=12)
    item = Block("b1", "item", "La presión de tiempo favorece a quien ataca. Con iniciativa y poco", 36, marker="•",
                 parts=[part])
    rest = Block("b2", "paragraph", "reloj, quien tiene que defender se ahoga más fácilmente.", 37,
                 parts=[Part(page=37, rect=(0, 0, 1, 1), size=12)])
    merged = _merge([item, rest])
    assert len(merged) == 1 and merged[0].kind == "item" and merged[0].text.endswith("poco reloj, quien tiene que "
                                                                                     "defender se ahoga más fácilmente.")
    # a finished item does not take the paragraph after it
    done = Block("b3", "item", "Son partidas más divertidas.", 36, marker="•", parts=[part])
    assert len(_merge([done, rest])) == 2


def test_a_dash_that_wraps_to_the_start_of_a_line_is_no_list_marker():
    """Lakdawala: "… swapping a good knight for a bad bishop / – this is, psychologically, virtually …". Read as a
    list item, the rest of the sentence was set apart from its start."""
    from ratica.extract import _split_items
    lines = [_cell("swapping a good knight for a bad bishop", 344, 581), _cell("– this is, psychologically, virtually", 344, 545, 19),
             _cell("impossible for a human.", 344, 500, 38)]
    assert [m for m, _ in _split_items(lines)] == [""]
    # a list with that dash goes on, even without full stops
    listed = [_cell("The pieces:", 62, 150), _cell("– the king", 62, 120, 13), _cell("– the queen", 62, 125, 26)]
    assert [m for m, _ in _split_items(listed)] == ["", "–", "–"]
    after_colon = [_cell("Two ideas:", 62, 150), _cell("– a pawn break", 62, 140, 13)]
    assert [m for m, _ in _split_items(after_colon)] == ["", "–"]


def test_a_subtitle_set_apart_under_a_title_ending_in_a_colon_is_cut_from_it():
    """No estudies aperturas: "… da igual tu nivel de juego:" in bold, then, a little further down,
    "El Gambito Schilling-Kostić." in italics. The colon kept them together and the subtitle was set in bold."""
    from ratica.extract import _split_styles
    def line(text, x1, y, font):
        cell = _cell(text, 72, x1, y, 15, font)
        cell["spans"][0]["flags"] = 20 if "Bold" in font else 6
        cell["bbox"] = (72, y, x1, y + 15)
        return cell
    title = [line("Gambitos para divertirte que deberías jugar muy pocas veces en tu vida,", 539.7, 523.4, "Serif-Bold"),
             line("son tan malos que da igual tu nivel de juego:", 355.6, 540.6, "Serif-Bold")]
    subtitle = line("El Gambito Schilling-Kostić.", 245.6, 563.1, "Serif-Italic")
    assert [len(p) for p in _split_styles([*title, subtitle])] == [2, 1]
    # right under it, the colon still leads on: "Answer:" over the answer in another style
    close = line("El Gambito Schilling-Kostić.", 245.6, 557.8, "Serif-Italic")
    assert len(_split_styles([*title, close])) == 1


def test_pictures_stay_where_they_were_and_a_heading_across_the_columns_parts_two_bands(tmp_path):
    from conftest import png_bytes
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(pymupdf.Rect(250, 40, 345, 70), stream=png_bytes(95, 30))  # before any text
    page.insert_textbox(pymupdf.Rect(320, 400, 540, 450), "The right column goes on below.", fontname="tiro",
                        fontsize=10)
    page.insert_textbox(pymupdf.Rect(50, 80, 270, 130), LEFT_TOP, fontname="tiro", fontsize=10)
    page.insert_textbox(pymupdf.Rect(320, 80, 540, 130), RIGHT_END, fontname="tiro", fontsize=10)
    page.insert_image(pymupdf.Rect(60, 140, 160, 200), stream=png_bytes(100, 60))  # under the left column's text
    page.insert_textbox(pymupdf.Rect(50, 300, 540, 330), "A Heading Across Both Columns Of The Page",
                        fontname="tiro", fontsize=14)
    page.insert_textbox(pymupdf.Rect(50, 400, 270, 450), "The left column goes on below.", fontname="tiro",
                        fontsize=10)
    doc.save(tmp_path / "bands.pdf")
    blocks = extract(tmp_path / "bands.pdf").blocks
    assert [b.width if b.kind == "image" else b.text for b in blocks] == [
        95, LEFT_TOP, 100, RIGHT_END, "A Heading Across Both Columns Of The Page", "The left column goes on below.",
        "The right column goes on below."]


def test_a_narrow_column_across_the_middle_of_the_page_keeps_its_order(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    texts = [f"Paragraph {n} of a narrow column that stands in the middle of the page." for n in range(3)]
    for n, text in enumerate(texts):
        page.insert_textbox(pymupdf.Rect(150, 100 + 60 * n, 450, 140 + 60 * n), text, fontname="tiro", fontsize=10)
    doc.save(tmp_path / "narrow.pdf")
    assert [b.text for b in extract(tmp_path / "narrow.pdf").blocks] == texts


def test_a_line_without_text_is_no_row():
    from ratica.extract import _rows
    (row,) = _rows([{"text": "", "bbox": (62, 0, 100, 13), "spans": []}, _cell("Opening ", 62, 105)])
    assert row["text"] == "Opening"


def test_a_picture_stands_in_its_own_column(tmp_path):
    """A picture followed whichever text was printed at its height, often the other column's."""
    from conftest import png_bytes
    text = "The knight goes to the square in front of the pawn and White keeps a small advantage in the endgame."
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for x, y, name in ((50, 80, "One"), (50, 300, "Two"), (50, 470, "Three"), (320, 80, "Four"), (320, 560, "Five")):
        page.insert_textbox((x, y, x + 220, y + 120), f"{name}. {text}", fontname="tiro", fontsize=10)
    page.insert_image((360, 400, 500, 540), stream=png_bytes(300, 300))
    doc.save(tmp_path / "b.pdf")
    assert [b.text.split(".")[0] or b.kind for b in extract(tmp_path / "b.pdf").blocks] == \
        ["One", "Two", "Three", "Four", "image", "Five"]
