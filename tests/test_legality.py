"""Moves that cannot be played where they stand, and what the correction window shows of them."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ratica import corrections, legality  # noqa: E402
from ratica.corrections import SUSPECT, CorrectionsDialog, Row, suggest  # noqa: E402
from ratica.docmodel import Block, Book  # noqa: E402
from ratica.legality import suspects  # noqa: E402
from ratica.queue import JobStore  # noqa: E402

GAME = "1.e4 e5 2.♘f3 ♘c6 3.♗b5 a6 4.♗a4 ♘f6 5.0-0 ♗e7 6.♖e1 b5 7.♗b3 d6 8.c3 0-0"


def _book(*texts, scanned=True):
    blocks = [t if isinstance(t, Block) else Block(f"b{n}", "paragraph", t, 1) for n, t in enumerate(texts)]
    return Book("book.pdf", "Book", blocks, scanned_pages={1} if scanned else set())


def _found(*texts, source="en"):
    return [(s.read, s.better) for s in suspects(_book(*texts), source)]


def test_a_game_that_can_be_played_has_no_suspect():
    assert _found(GAME) == []
    assert _found("1.e4 e5 2.♘f3 (2.f4 exf4 3.♗c4 ♕h4+ 4.♔f1) 2...♘c6 3.♗b5 a6 4.♗a4 ♘f6 5.0-0") == []


@pytest.mark.parametrize("right, wrong", [("♗b5", "♗h5"), ("♗a4", "♘a4"), ("♖e1", "♖e4"), ("♗e7", "2e7")])
def test_a_misread_move_is_found_with_the_one_that_fits(right, wrong):
    book = _book(GAME.replace(right, wrong))
    [s] = suspects(book)
    assert (s.read, s.better) == (wrong, right) and book.blocks[0].text[s.start:s.end] == wrong


def test_the_letters_are_those_of_the_book():
    game = "1.e4 e5 2.Cf3 Cc6 3.Bb5 a6 4.Ba4 Cf6 5.O-O Be7 6.Te1 b5 7.Bb3 d6 8.c3 O-O"
    assert _found(game, source="pt") == []
    assert _found(game.replace("Bb5", "Bh5"), source="pt") == [("Bh5", "Bb5")]


def test_moves_written_with_the_square_they_start_from_are_followed():
    game = ("1. e2-e4 e7-e5 2. Ng1-f3 Nb8-c6 3. Bf1-b5 a7-a6 4. Bb5-a4 Ng8-f6 5. 0-0 Bf8-e7 6. Rf1-e1 b7-b5 "
            "7. Ba4-b3 d7-d6 8. c2-c3 0-0 9. h2-h3 Nc6-a5 10. Bb3-c2 c7-c5 11. d2-d4 Qd8-c7")
    assert legality._suspects(_book(game), "en") == ([], 22)
    assert _found(game.replace("Ba4-b3", "Ba4-b8")) == [("Ba4-b8", "Ba4-b3")]
    assert _found(game.replace("h2-h3", "h2-b3")) == [("h2-b3", "h2-h3")]


def test_a_move_is_left_alone_when_nothing_after_it_confirms():
    assert _found("1.e4 e5 2.♘f3 ♘c6 3.♗h5 and White is better.") == []


def test_a_move_whose_position_is_unknown_is_left_alone():
    assert _found("After 23.♗h5 ♖xe4 24.♕d7 ♖e1 White loses.") == []


def test_a_diagram_gives_the_position():
    diagram = Block("d", "image", "", 1, fen="r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R")
    line = "3.♗b5 a6 4.♗a4 ♘f6 5.0-0 ♗e7 6.♖e1 b5 7.♗b3 d6 8.c3"
    assert _found(diagram, line) == []
    assert _found(diagram, line.replace("♗b5", "♗h5")) == [("♗h5", "♗b5")]


def test_a_digital_book_is_not_looked_at():
    assert suspects(_book(GAME.replace("♗b5", "♗h5"), scanned=False)) == []


def test_a_book_read_in_the_wrong_language_accuses_nothing(monkeypatch):
    monkeypatch.setattr(legality, "TOO_MANY", 0.0)
    games = [GAME.replace(r, w) for r, w in (("♗b5", "♗h5"), ("♗a4", "♘a4"), ("♖e1", "♖e4"), ("♗e7", "2e7"))]
    assert _found(*games) == []


# --- the window ---------------------------------------------------------------------------------------------------
PROSE = "The main line goes 1.e4 e5 2.♘f3 ♘c6 3.♗h5 a6 4.♗a4 ♘f6 5.0-0 ♗e7 6.♖e1 b5 and is sound."
OUT = PROSE.replace("The main line goes", "A linha principal é").replace("and is sound", "e é sólida")
MOVES = GAME.replace("♖e1", "♖e4")


def test_a_suspect_is_changed_in_its_own_place():
    text = "3.♗h5 and later ♗h5"
    s = legality.Suspect("b", 2, 5, "♗h5", "♗b5")
    row = Row(Block("b", "paragraph", text, 1), "3.♗h5 e depois ♗h5", "done", "", suspects=[s])
    assert suggest(row, row.out) == (s, "3.♗b5 e depois ♗h5")
    assert not row.differs("3.♗b5 e depois ♗h5") and row.differs("3.♗b5 e depois")
    assert row.suspect and not row.suspects_in("3.♗b5 e depois ♗h5")


@pytest.fixture
def dialog(qtbot, tmp_path, monkeypatch):
    import pymupdf
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(tmp_path / "book.pdf")
    book = _book("A plain text of the book.", PROSE, MOVES)
    book.source = str(tmp_path / "book.pdf")
    store = JobStore(tmp_path / "job.sqlite")
    store.load(book)
    for b, out in zip(book.blocks, ("Um texto simples do livro.", OUT, MOVES)):
        store.save([b.id], out, "done", "")
    store.close()
    monkeypatch.setattr(corrections._Finder, "start", lambda *a: None)  # the test says when they are found
    d = CorrectionsDialog(book, tmp_path / "job.sqlite")
    qtbot.addWidget(d)
    return d


def _show_suspects(d):
    d.filter.setCurrentIndex(d.filter.findData(SUSPECT))


def test_the_suspects_are_listed_and_the_suggestion_put_with_a_click(dialog):
    d = dialog
    assert len(d.model.shown) == 2  # the moves alone are not listed …
    d._on_found(corrections.find_suspects(d.book, "en"))
    assert "(2)" in d.filter.itemText(d.filter.findData(SUSPECT))
    _show_suspects(d)
    assert [r.block.text for r in d.model.shown] == [PROSE, MOVES]  # … until one of them is suspect
    assert "♗h5 cannot be played" in d.note.text() and d.model.index(0, 3).data() == "suspect move"
    assert d.suggestion_button.text() == "Put ♗b5 for ♗h5"
    d.suggestion_button.click()
    assert d.editor.toPlainText() == OUT.replace("♗h5", "♗b5")
    assert "⚠" not in d.note.text() and d.suggestion_button.isHidden()
    d.go(1)
    assert d.model.index(0, 3).data() == "corrected"
    d.suggestion_button.click()
    d.refilter()
    assert d.model.shown == [] and GAME in d.store.translations().values()


def test_what_is_being_typed_stays_when_the_suspects_arrive(dialog):
    d = dialog
    d.go(1)
    d.editor.setPlainText("Pela metade")
    d._on_found(corrections.find_suspects(d.book, "en"))
    assert d.editor.toPlainText() == "Pela metade" and not d.store.reviewed()


def test_a_search_that_failed_or_ends_after_closing_does_no_harm(dialog):
    d = dialog
    _show_suspects(d)
    d._on_found(None)
    assert "not checked" in d.filter.currentText() and d.model.shown == []
    d.reject()
    d._on_found([])


def test_the_search_runs_in_the_background_and_leaves_the_book_as_it_was(qtbot, monkeypatch):
    def read(book):
        book.blocks[0].fen = "8/8/8/8/8/8/8/8"
    monkeypatch.setattr(corrections.diagram_ocr, "read_book", read)
    book = _book(Block("d", "image", "", 1), MOVES)
    finder = corrections._Finder()
    with qtbot.waitSignal(finder.found, timeout=20000) as got:
        finder.start(book, "en")
    assert [s.better for s in got.args[0]] == ["♖e1"] and not book.blocks[0].fen
