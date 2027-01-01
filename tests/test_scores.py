"""Games printed in columns, on scanned pages."""
import pymupdf

from ratica import legality, scores
from ratica.extract import extract

LEFT = [("1.", "e2-e4", "e7-e5"), ("2.", "Ng1-f3", "Nb8-c6"), ("3.", "Bf1-b5", "a7-a6"), ("4.", "Bb5-a4", "Ng8-f6")]
RIGHT = [("5.", "0-0", "Bf8-e7"), ("6.", "Rf1-e1", "b7-b5"), ("7.", "Ba4-b3", "d7-d6")]


def _span(text, x, y, size=10.0):
    return {"text": text + " ", "bbox": (x, y, x + 0.5 * size * len(text), y + size), "size": size, "font": "ocr"}


def _content(*rows):
    """A page's blocks, each text of ``rows`` ((x, y, text), …) a line of its own, all of them in one block."""
    lines = [{"spans": [s], "bbox": s["bbox"], "dir": (1, 0), "wmode": 0} for s in (_span(t, x, y) for x, y, t in rows)]
    return {"blocks": [{"type": 0, "number": 0, "bbox": (0, 0, 400, 600), "lines": lines}]}


def _game(rows, x, y=100, black=90, leading=13):
    return [cell for i, (n, white, reply) in enumerate(rows) for cell in
            ((x, y + leading * i, n), (x + 20, y + leading * i, white), (x + black, y + leading * i, reply)) if cell[2]]


def _texts(content):
    return [" ".join("".join(s["text"] for s in l["spans"]).strip() for l in b["lines"])
            for b in content["blocks"] if b.get("score")]


def test_two_columns_are_read_one_after_the_other():
    content = _content(*_game(LEFT, 40), *_game(RIGHT, 230))
    assert scores.put_together(content) == 2
    assert _texts(content) == ["1. e2-e4 e7-e5 2. Ng1-f3 Nb8-c6 3. Bf1-b5 a7-a6 4. Bb5-a4 Ng8-f6",
                               "5. 0-0 Bf8-e7 6. Rf1-e1 b7-b5 7. Ba4-b3 d7-d6"]


def test_what_is_printed_over_and_under_stays_there():
    content = _content((40, 80, "White: Lasker."), *_game(LEFT, 40), (40, 170, "a) A well known line."))
    scores.put_together(content)
    assert [b.get("score", b["lines"][0]["spans"][0]["text"].strip()) for b in content["blocks"]] == [
        "White: Lasker.", True, "a) A well known line."]


def test_the_result_beside_the_last_row_ends_the_game():
    content = _content(*_game(LEFT, 40), *_game(RIGHT, 230), (230, 139, "Black resigns."))
    scores.put_together(content)
    assert _texts(content)[1].endswith("7. Ba4-b3 d7-d6 Black resigns.")


def test_a_number_misread_keeps_its_row_and_is_not_changed():
    rows = [("l.", *LEFT[0][1:]), LEFT[1], ("8.", *LEFT[2][1:]), LEFT[3], ("5.", "0-0", "Bf8-e7")]
    content = _content(*_game(rows, 40))
    scores.put_together(content)
    assert _texts(content) == ["l. e2-e4 e7-e5 2. Ng1-f3 Nb8-c6 8. Bf1-b5 a7-a6 4. Bb5-a4 Ng8-f6 5. 0-0 Bf8-e7"]


def test_dots_in_the_place_of_whites_move_make_the_number_blacks():
    content = _content(*_game([("4.", "......", "Ng8-f6"), *RIGHT], 40))
    scores.put_together(content)
    assert _texts(content)[0].startswith("4...Ng8-f6 5. 0-0 Bf8-e7")


def test_blacks_moves_may_be_set_flush_right():
    cells = [c for i, (n, white, black) in enumerate(LEFT) for c in
             ((40, 100 + 13 * i, n), (60, 100 + 13 * i, white), (170 - 5 * len(black), 100 + 13 * i, black))]
    content = _content(*cells)
    assert scores.put_together(content) == 1


def test_prose_beside_the_game_is_left_out():
    prose = [(200, 100 + 13 * i, t) for i, t in enumerate(("The bishop goes to b5 to", "press on the knight and",
                                                           "the centre, as Lopez did", "long before this game."))]
    content = _content(*_game(LEFT, 40), *prose)
    scores.put_together(content)
    assert "bishop" not in _texts(content)[0] and len(_texts(content)) == 1


def test_lists_and_paragraphs_are_no_game():
    for rows in ([(40, 100 + 13 * i, f"{i + 1}. The plan with Nf3 and the other one") for i in range(5)],
                 [(40, 100 + 13 * i, f"{i + 1}. Qh7") for i in range(5)],  # solutions: no move of Black's
                 _game([(f"{i}.", "Chapter", "page") for i in range(1, 6)], 40),
                 _game([(f"{2 * i}.", "Nf3 Nc6", f"{2 * i + 1}. d4") for i in range(1, 6)], 40)):
        content = _content(*rows)
        assert scores.put_together(content) == 0
        assert not _texts(content)


def _scan(path, cells):
    printed = pymupdf.open().new_page(width=420, height=600)
    doc = pymupdf.open()
    page = doc.new_page(width=420, height=600)
    page.insert_image(page.rect, pixmap=printed.get_pixmap(dpi=72))
    for x, y, text in cells:
        page.insert_text((x, y), text, fontname="helv", fontsize=10, render_mode=3)
    doc.save(path)
    return path


def test_a_scanned_game_is_one_text_apart_from_the_prose(tmp_path):
    cells = [*_game(LEFT, 40), *_game(RIGHT, 230), (40, 153, "a book move, played for centuries by the best.")]
    book = extract(_scan(tmp_path / "scan.pdf", cells), picture_text=False)
    assert [b.text for b in book.blocks if b.kind == "paragraph"] == [
        "1. e2-e4 e7-e5 2. Ng1-f3 Nb8-c6 3. Bf1-b5 a7-a6 4. Bb5-a4 Ng8-f6",
        "5. 0-0 Bf8-e7 6. Rf1-e1 b7-b5 7. Ba4-b3 d7-d6", "a book move, played for centuries by the best."]


def test_the_moves_can_be_followed_from_one_column_to_the_other(tmp_path):
    more = [("8.", "c2-c3", "0-0"), ("9.", "h2-h3", "Nc6-a5"), ("10.", "Bb3-c2", "c7-c5"), ("11.", "d2-d4", "Qd8-c7")]
    wrong = [*RIGHT[:2], ("7.", "Ba4-b8", "d7-d6"), *more]
    book = extract(_scan(tmp_path / "scan.pdf", [*_game(LEFT, 40), *_game(wrong, 230)]), picture_text=False)
    assert [(s.read, s.better) for s in legality.suspects(book)] == [("Ba4-b8", "Ba4-b3")]
