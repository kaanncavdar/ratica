"""Texts set in boxes and circles: which shapes hold a text, and where its translation goes."""
import zipfile

import pymupdf
import pytest

from ratica import frames, render
from ratica.extract import extract
from ratica.layout import write_layout_pdf

PROSE = ("The player who controls the open file usually has the better chances in the ending, because the rook can "
         "enter the seventh rank and attack the pawns from the side.")


def _page(width=420, height=600):
    return pymupdf.open().new_page(width=width, height=height)


def _found(page):
    return [(tuple(round(v) for v in f.rect), f.round) for f in frames.frames_on(page)]


def _lines(page, *lines):
    for a, b in lines:
        page.draw_line(a, b)


def _four_lines(page, x0, y0, x1, y1):
    _lines(page, ((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0)))


def test_boxes_and_circles_are_found():
    page = _page()
    page.draw_rect((50, 40, 200, 70), fill=(0, 0, 0.5), color=None)
    page.draw_rect((50, 100, 200, 160), radius=0.2)
    page.draw_circle((300, 100), 30)
    page.draw_oval((230, 200, 390, 260))
    _four_lines(page, 50, 200, 200, 260)
    assert sorted(_found(page)) == [
        ((50, 40, 200, 70), False), ((50, 100, 200, 160), False), ((50, 200, 200, 260), False),
        ((230, 200, 390, 260), True), ((270, 70, 330, 130), True)]


def test_a_box_drawn_twice_is_one_and_a_title_band_over_its_box_is_kept():
    page = _page()
    page.draw_rect((50, 40, 200, 60), fill=(0, 0, 0.5), color=None)
    page.draw_rect((50, 60, 200, 160), fill=(0.9, 0.9, 0.9), color=None)
    page.draw_rect((50, 60, 200, 160))
    assert sorted(_found(page)) == [((50, 40, 200, 60), False), ((50, 60, 200, 160), False)]


def _board(page):
    for i in range(64):
        x, y = 50 + 20 * (i % 8), 50 + 20 * (i // 8)
        page.draw_rect((x, y, x + 20, y + 20), fill=(1, 1, 1) if (i + i // 8) % 2 else (0.6, 0.6, 0.6), color=None)


def _table_of_cells(page):
    for row in range(3):
        for x in (50, 150):
            page.draw_rect((x, 50 + 20 * row, x + 100, 70 + 20 * row))


def _table_of_lines(page):
    _four_lines(page, 50, 50, 250, 110)
    _lines(page, ((50, 70), (250, 70)), ((50, 90), (250, 90)), ((150, 50), (150, 110)))


def _shaded_rows(page):
    for y in (50, 70, 90):
        page.draw_rect((50, y, 250, y + 20), fill=(0.9, 0.9, 0.9), color=None)


def _other_shapes(page):
    page.draw_polyline([(100, 50), (150, 100), (50, 100), (100, 50)])  # a triangle
    page.draw_polyline([(250, 50), (300, 100), (250, 150), (200, 100), (250, 50)])  # a diamond
    page.draw_bezier((50, 200), (100, 150), (150, 250), (200, 200))
    page.draw_rect((0, 0, 420, 600), fill=(1, 1, 0.9), color=None)  # the page's background
    _lines(page, ((50, 300), (300, 300)), ((50, 330), (300, 330)))  # two rules, no sides


@pytest.mark.parametrize("draw", [_board, _table_of_cells, _table_of_lines, _shaded_rows, _other_shapes])
def test_boards_tables_and_other_drawings_are_no_frames(draw):
    page = _page()
    draw(page)
    assert _found(page) == []


def _translated(tmp_path, page, translations):
    """(the book, its page written over) with ``translations`` by the start of the source text."""
    page.parent.save(tmp_path / "in.pdf")
    book = extract(tmp_path / "in.pdf")
    texts = {b.id: new for b in book.blocks for old, new in translations.items() if b.text.startswith(old)}
    assert len(texts) == len(translations)
    unplaced = {}
    out = write_layout_pdf(book, texts, tmp_path / "out.pdf", unplaced)
    assert not unplaced
    return book, pymupdf.open(out)[0]


def _written(page, clip):
    """(origin, box, size) of each line in ``clip``."""
    return [(l["spans"][0]["origin"], pymupdf.Rect(l["bbox"]), l["spans"][0]["size"])
            for b in page.get_text("dict", clip=clip)["blocks"] for l in b.get("lines", [])
            if any(s["text"].strip() for s in l["spans"])]


def _text(page, clip):
    return " ".join(page.get_text(clip=clip).split())


def test_a_title_on_a_band_stays_in_its_middle_at_its_size(tmp_path):
    page, band = _page(), pymupdf.Rect(120, 40, 300, 66)
    page.draw_rect(band, fill=(0.1, 0.2, 0.5), color=None)
    page.insert_textbox((120, 45, 300, 64), "The Open File", fontsize=9, align=1, color=(1, 1, 1), fontname="hebo")
    page.insert_textbox((50, 90, 370, 150), PROSE, fontsize=9)
    (origin, _, _), = _written(page, band)
    _, out = _translated(tmp_path, page, {"The Open File": "A coluna aberta e o seu domínio"})
    (new, box, size), = _written(out, band)
    assert abs((box.x0 + box.x1) / 2 - 210) < 1 and size == pytest.approx(9, abs=0.1)
    assert new[1] == pytest.approx(origin[1], abs=0.5)  # one line stays on its baseline


def test_a_word_in_a_circle_wraps_about_the_middle_and_keeps_off_its_edge(tmp_path):
    page = _page()
    page.draw_circle((90, 330), 38)
    page.insert_textbox((52, 324, 128, 345), "Attack the king", fontsize=8, align=1)
    page.draw_circle((210, 330), 14)  # beside it, on its line: no cells of one row
    page.insert_textbox((196, 324, 224, 345), "Two", fontsize=8, align=1)
    clip = pymupdf.Rect(52, 292, 128, 368)
    (was, _, _), = _written(page, clip)
    long = "Ataque decisivo contra o rei adversário"
    _, out = _translated(tmp_path, page, {"Attack": long})
    lines = _written(out, clip)
    assert _text(out, clip) == long and len(lines) >= 2
    assert all(size == pytest.approx(8, abs=0.1) for _, _, size in lines)
    assert (lines[0][0][1] + lines[-1][0][1]) / 2 == pytest.approx(was[1], abs=1)
    for origin, box, size in lines:
        assert abs((box.x0 + box.x1) / 2 - 90) < 1
        for x in (box.x0, box.x1):
            for y in (origin[1] - 0.7 * size, origin[1]):
                assert (x - 90) ** 2 + (y - 330) ** 2 < 38 ** 2


def test_a_text_too_long_for_its_circle_shrinks_inside_it(tmp_path):
    page = _page()
    page.draw_circle((90, 330), 30)
    page.insert_textbox((60, 324, 120, 345), "The king", fontsize=9, align=1)
    _, out = _translated(tmp_path, page, {"The king": "O rei adversário fica totalmente sem defesa no centro"})
    lines = _written(out, (0, 250, 420, 420))
    assert lines and lines[0][2] < 9
    for origin, box, size in lines:
        assert max((x - 90) ** 2 + (y - 330) ** 2 for x in (box.x0, box.x1)
                   for y in (origin[1] - 0.7 * size, origin[1])) < 30 ** 2


def test_a_line_in_a_box_with_free_space_wraps_instead_of_shrinking(tmp_path):
    page = _page()
    _four_lines(page, 50, 400, 370, 450)
    page.insert_text((58, 416), "Exercise: find the best move for White and explain why it wins.", fontsize=9)
    _, out = _translated(tmp_path, page, {"Exercise": "Exercício: encontre o melhor lance para as brancas nesta "
                                                      "posição e explique por que ele ganha a partida"})
    lines = _written(out, (0, 390, 420, 460))
    assert len(lines) == 2 and all(size == pytest.approx(9, abs=0.1) for _, _, size in lines)
    assert all(50 < box.x0 and box.x1 < 370 and origin[1] < 450 for origin, box, _ in lines)
    assert lines[0][1].x0 == pytest.approx(58, abs=1)  # set from the left, as in the book


def test_a_title_over_the_text_of_its_box_keeps_its_place(tmp_path):
    page = _page()
    page.draw_rect((100, 150, 320, 270))
    page.insert_textbox((108, 156, 312, 172), "Remember", fontsize=9, fontname="hebo", align=1)
    page.insert_textbox((108, 176, 312, 266), PROSE, fontsize=9)
    book, out = _translated(tmp_path, page, {"Remember": "Lembre-se sempre disto"})
    title, prose = (next(b.parts[0] for b in book.blocks if b.text.startswith(t)) for t in ("Remember", "The player"))
    assert title.centred and not prose.centred and title.frame == prose.frame
    box, = out.search_for("Lembre-se sempre disto")
    assert abs((box.x0 + box.x1) / 2 - 210) < 1 and box.y1 < 176


def _box_beside_a_column(page):
    """A page of one column, a remark in a box beside it; the PDF writes the box's title, the column, its text."""
    page.insert_textbox((50, 60, 370, 120), PROSE, fontsize=9)
    page.draw_rect((230, 150, 370, 270), color=(0.8, 0, 0), fill=(0.9, 0.9, 1))
    page.insert_textbox((238, 156, 362, 172), "Remember", fontsize=9, fontname="hebo")
    page.insert_textbox((50, 150, 215, 270), "Left of it. " + PROSE, fontsize=9)
    page.insert_textbox((238, 176, 362, 266), "In the box. " + PROSE, fontsize=9)
    page.insert_textbox((50, 300, 370, 360), "Below it. " + PROSE, fontsize=9)
    return page


def _read(tmp_path, page):
    page.parent.save(tmp_path / "in.pdf")
    return extract(tmp_path / "in.pdf")


def test_a_box_beside_a_column_is_read_whole(tmp_path):
    book = _read(tmp_path, _box_beside_a_column(_page()))
    texts = [b.text for b in book.blocks]
    at = next(i for i, t in enumerate(texts) if t == "Remember")
    assert texts[at + 1].startswith("In the box.")
    assert [b.text[:9] for b in book.blocks if b.box] == ["Remember", "In the bo"]
    assert len({b.box for b in book.blocks if b.box}) == 1


def test_a_paragraph_goes_on_after_the_box_set_into_it(tmp_path):
    page = _page()
    page.insert_textbox((50, 60, 370, 85), "The rook enters the seventh rank and attacks the pawns there", fontsize=9)
    page.draw_rect((50, 100, 370, 140))
    page.insert_textbox((58, 106, 362, 136), "A remark in a box.", fontsize=9)
    page.insert_textbox((50, 160, 370, 185), "while the king comes to the centre.", fontsize=9)
    book = _read(tmp_path, page)
    assert [b.text for b in book.blocks] == [
        "The rook enters the seventh rank and attacks the pawns there while the king comes to the centre.",
        "A remark in a box."]


def test_a_box_is_never_the_rest_of_the_text_beside_it(tmp_path):
    page = _page()
    page.insert_textbox((50, 60, 370, 85), "The rook enters the seventh rank and attacks", fontsize=9)
    page.draw_rect((50, 100, 370, 140))
    page.insert_textbox((58, 106, 362, 136), "small words open this box.", fontsize=9)
    assert len(_read(tmp_path, page).blocks) == 2


def test_the_book_sets_a_box_again_with_its_colours_and_its_title_band(tmp_path):
    page = _page()
    page.draw_rect((50, 40, 370, 62), fill=(0, 0, 0.6), color=None)
    page.draw_rect((50, 62, 370, 200), fill=(0.8, 0.8, 1), color=(0, 0, 0.6))
    page.insert_textbox((58, 45, 362, 61), "Remember", fontsize=9, color=(1, 1, 1))
    page.insert_textbox((58, 70, 362, 120), PROSE, fontsize=9)
    page.insert_textbox((58, 125, 362, 180), "Second. " + PROSE, fontsize=9)
    page.insert_textbox((50, 230, 370, 290), "Outside. " + PROSE, fontsize=9)
    book = _read(tmp_path, page)
    html = render._in_boxes([(b, f"<p>{b.text[:7]}</p>") for b in book.blocks])
    assert html == ('<div class="box" style="background-color: #ccccff; color: #000000; border: 1px solid #000099">'
                    '<div class="band" style="background-color: #000099; color: #ffffff"><p>Remembe</p></div>'
                    '<p>The pla</p><p>Second.</p></div><p>Outside</p>')
    write = render.write_epub(book, {}, tmp_path / "out.epub", "pt")
    with zipfile.ZipFile(write) as z:
        chapter = next(z.read(n).decode() for n in z.namelist() if n.endswith("chap_001.xhtml"))
    assert chapter.count('class="box"') == 1 and chapter.count('class="band"') == 1
    out = pymupdf.open(render.write_pdf(book, {}, tmp_path / "out.pdf", "pt"))
    assert {"#000099", "#ccccff"} <= {f"#{frames._colour(d['fill']):06x}" for d in out[0].get_drawings() if d["fill"]}


def test_white_behind_a_text_is_no_box_to_read_apart(tmp_path):
    page = _page()
    page.draw_rect((50, 60, 370, 120), fill=(1, 1, 1), color=None)
    page.insert_textbox((58, 66, 362, 116), PROSE, fontsize=9)
    assert [b.box for b in _read(tmp_path, page).blocks] == [None]


def _spaced_cells(page):
    page.draw_rect((48, 48, 256, 114))
    for row in range(3):
        for x in (50, 153):
            page.draw_rect((x, 50 + 21 * row, x + 101, 69 + 21 * row))


def test_a_table_of_cells_set_apart_is_no_box_nor_is_its_outline():
    page = _page()
    _spaced_cells(page)
    assert _found(page) == []


def test_a_box_whose_outline_reaches_into_the_gutter_leaves_the_columns_in_order(tmp_path):
    page = _page()
    for x, name in ((214, "Right"), (50, "Left")):
        for i in range(3):
            page.insert_textbox((x, 60 + 150 * i, x + 156, 160 + 150 * i), f"{name} {i}. {PROSE}", fontsize=9)
    page.draw_rect((46, 164, 213, 200), fill=(0.9, 0.9, 0.9), color=None)
    page.insert_textbox((50, 165, 206, 182), "Game 20", fontsize=9, align=1)
    page.insert_textbox((50, 182, 206, 199), "Beverwijk 1953", fontsize=9, align=1)
    book = _read(tmp_path, page)
    assert [b.text[:7].strip(". ") for b in book.blocks] == [
        "Left 0", "Game 20", "Beverwi", "Left 1", "Left 2", "Right 0", "Right 1", "Right 2"]


def test_a_black_shadow_under_a_box_does_not_hide_its_text(tmp_path):
    page = _page()
    page.draw_rect((50, 60, 370, 120), fill=(0, 0, 0), color=None)
    page.draw_rect((50, 60, 370, 120), fill=(0, 0, 0), color=None)
    page.insert_textbox((58, 66, 362, 116), PROSE, fontsize=9)  # in black: a picture covers the shadow
    box, = {b.box for b in _read(tmp_path, page).blocks}
    assert (box.fill, box.stroke) == (None, 0)
