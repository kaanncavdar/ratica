"""Changing a word in the whole translation at once."""
import pytest

from ratica import gui, service
from ratica.corrections import Row
from ratica.docmodel import Block
from ratica.queue import JobStore
from ratica.replacing import changes
from test_corrections import BISHOPS, KNIGHT, SAID, _dialog, book, no_translation  # noqa: F401


def rows(*pairs):
    return [Row(Block(str(n), "paragraph", src, 1), out, "done", "") for n, (src, out) in enumerate(pairs)]


def new_texts(found):
    return [c.new for c in found[0]]


def test_a_word_is_replaced_whole_with_the_capitals_it_had():
    texts = rows(("a", "Peões suspensos e peões suspensos."), ("b", "PEÕES SUSPENSOS"), ("c", "Peões suspensosx"))
    found = changes(texts, "peões suspensos", "peões pendentes")
    assert new_texts(found) == ["Peões pendentes e peões pendentes.", "PEÕES PENDENTES"]
    assert [c.places for c in found[0]] == [2, 1]
    assert len(changes(texts, "peões suspensos", "x", whole_words=False)[0]) == 3
    assert new_texts(changes(texts, "Peões", "Os peões", match_case=True)) == [
        "Os peões suspensos e peões suspensos.", "Os peões suspensosx"]


def test_a_word_found_as_it_was_typed_becomes_what_was_typed_for_it():
    texts = rows(("a", "O GM joga."), ("b", "o cavaleiro, o Cavaleiro e o CAVALEIRO"))
    assert new_texts(changes(texts, "GM", "grande mestre")) == ["O grande mestre joga."]
    assert new_texts(changes(texts, "Cavaleiro", "Cavalo")) == ["o cavalo, o Cavalo e o CAVALO"]
    assert new_texts(changes(texts, "cavaleiro", "GM")) == ["o GM, o GM e o GM"]
    assert new_texts(changes(rows(("a", "A torre")), "a", "uma")) == ["Uma torre"]  # one letter is no title


def test_a_text_that_would_lose_a_move_is_left_as_it_is():
    found, kept = changes(rows(("After Nf3 he won.", "Depois de Nf3 ele venceu.")), "Nf3", "Cf3")
    assert (found, kept) == ([], 1)


def test_signs_are_no_pattern_and_nothing_to_find_changes_nothing():
    assert new_texts(changes(rows(("a", "Que (bom)!")), "(bom)", r"\1")) == [r"Que \1!"]
    assert changes(rows(("a", "Que bom")), " ", "x") == ([], 0)


def test_the_window_replaces_in_the_whole_book_and_undoes_it(qtbot, book):  # noqa: F811
    d = _dialog(qtbot, book)
    d.editor.setPlainText("A dupla de bispos é forte depois de Nf3 no centro.")  # a correction of the reader's own
    d.open_replace()
    r = d.replacing
    r.find.setText("centro")
    r.new.setText("meio")
    assert not r.replace_button.isEnabled()  # looked for once the typing pauses
    qtbot.waitUntil(r.replace_button.isEnabled)
    assert "2 places in 2 texts" in r.count.text()
    r.replace_button.click()
    assert d.editor.toPlainText().endswith("no meio.") and d.model.rows[1].out == "O cavalo fica no meio do tabuleiro."
    assert all(row.corrected for row in d.model.rows) and d.changed
    r.undo_button.click()
    assert d.editor.toPlainText().endswith("no centro.") and d.model.rows[0].corrected
    assert d.model.rows[1].out == SAID[KNIGHT] and not d.model.rows[1].corrected


def test_a_replacement_is_undone_text_by_text_too(qtbot, book):  # noqa: F811
    d = _dialog(qtbot, book)
    d.open_replace()
    d.replacing.find.setText("bispos")
    d.replacing.new.setText("alfis")
    qtbot.waitUntil(d.replacing.replace_button.isEnabled)
    d.replacing.replace_button.click()
    d.replacing.reject()
    assert "alfis" in d.editor.toPlainText()
    d.undo_button.click()
    assert d.editor.toPlainText() == SAID[BISHOPS]


def test_each_replacement_is_undone_in_turn(qtbot, book):  # noqa: F811
    d = _dialog(qtbot, book)
    d.open_replace()
    r = d.replacing
    for find, new in (("bispos", "alfis"), ("cavalo", "salto")):
        r.find.setText(find)
        r.new.setText(new)
        qtbot.waitUntil(r.replace_button.isEnabled)
        r.replace_button.click()
    r.undo_button.click()
    assert d.model.rows[1].out == SAID[KNIGHT] and "alfis" in d.model.rows[0].out
    r.undo_button.click()
    assert d.model.rows[0].out == SAID[BISHOPS] and not r.undo_button.isEnabled()


def test_the_steps_after_the_translation_are_told(book, no_translation):  # noqa: F811
    told = []
    service.write_book(book[0], "pt", book[1], on_stage=lambda *a: told.append(a))
    assert told == [("pdf", 0, 0), ("pdf", 1, 3), ("pdf", 2, 3), ("pdf", 3, 3), ("epub", 0, 0)]


def test_a_file_cut_half_way_leaves_the_one_of_before(book, no_translation, monkeypatch):  # noqa: F811
    pdf = book[0].with_name("book.pt.pdf")
    before = pdf.read_bytes()

    def cut(book_, translations, path, *a, **k):
        path.write_bytes(b"%PDF-1.7 half")
        raise OSError("disk full")
    monkeypatch.setattr(service, "write_layout_pdf", cut)
    with pytest.raises(service.OutputNotWritten, match=r"book\.pt\.pdf \(disk full"):
        service.write_book(book[0], "pt", book[1])
    assert pdf.read_bytes() == before and not list(pdf.parent.glob("*.writing*"))


def test_the_window_says_what_goes_on_when_all_is_translated(qtbot, monkeypatch):
    monkeypatch.setattr(gui, "load_settings", lambda: None)
    w = gui.MainWindow(server_url="http://x")
    qtbot.addWidget(w)
    w._on_making("styles", 3, 12)
    assert w.status.text().endswith("3 of 12") and w.progress.maximum() == 12
    w._on_making("epub", 0, 0)
    assert w.status.text() == "Writing the EPUB…" and w.progress.maximum() == 0  # moving
    w._still_bar(True)
    assert w.progress.value() == w.progress.maximum() == 1


def test_a_book_corrected_at_once_is_kept_when_translated_again(book):  # noqa: F811
    _, read, db = book
    store = JobStore(db)
    ids = {b.text: b.id for b in read.blocks}
    store.correct_all({ids[KNIGHT]: "Mudado."})
    store.load(read)
    assert store.translations()[ids[KNIGHT]] == "Mudado."
