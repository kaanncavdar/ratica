"""The window that corrects a translation, and what it does to the job and the book."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from conftest import write_pages  # noqa: E402
from ratica import gui, service  # noqa: E402
from ratica.corrections import CORRECTED, TO_CHECK, CorrectionsDialog, moves_differ  # noqa: E402
from ratica.extract import extract  # noqa: E402
from ratica.queue import JobStore  # noqa: E402

BISHOPS = "The bishop pair is strong after Nf3 in this open position."
KNIGHT = "The knight belongs in the centre of the board."
SAID = {BISHOPS: "O par de bispos é forte depois de Nf3 nesta posição aberta.",
        KNIGHT: "O cavalo fica no centro do tabuleiro."}


@pytest.fixture
def book(tmp_path, monkeypatch):
    """A translated book of three pages, the first and the last with the same text: (pdf, Book, job file)."""
    monkeypatch.setattr(service, "make_translator", lambda *a: lambda text: next(
        out for src, out in SAID.items() if src[:10] in text).replace("Nf3", "<keep>Nf3</keep>"))
    pdf = write_pages(tmp_path / "book.pdf", [[(t, "helv", 11, 90)] for t in (BISHOPS, KNIGHT, BISHOPS)])
    service.translate_pdf(pdf, "pt", server_url="http://x", ocr=False)
    return pdf, extract(pdf), tmp_path / "book.pt.ratica" / "job.sqlite"


@pytest.fixture
def no_translation(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the book was translated again")
    monkeypatch.setattr(service, "Engine", refuse)
    monkeypatch.setattr(service, "make_translator", refuse)


def _dialog(qtbot, book):
    d = CorrectionsDialog(book[1], book[2])
    qtbot.addWidget(d)
    return d


def _texts(d):
    return [r.block.text for r in d.model.shown]


def _pdf_text(path):
    import pymupdf
    with pymupdf.open(path) as doc:
        return [" ".join(page.get_text().split()) for page in doc]


def test_each_text_is_listed_once_beside_its_translation(qtbot, book):
    d = _dialog(qtbot, book)
    assert _texts(d) == [BISHOPS, KNIGHT]
    assert d.original.toPlainText() == BISHOPS and d.editor.toPlainText() == SAID[BISHOPS]
    assert "in 2 places" in d.note.text()
    assert not d.previous_button.isEnabled() and not d.undo_button.isEnabled()
    d.next_button.click()
    assert d.original.toPlainText() == KNIGHT and d.page.page_shown[0] == 2
    assert not d.next_button.isEnabled()


def test_a_correction_is_saved_on_leaving_the_text_for_every_place_it_is_in(qtbot, book):
    d = _dialog(qtbot, book)
    d.editor.setPlainText("A dupla de bispos é forte\ndepois de Nf3.")
    d.go(1)
    store = JobStore(book[2])
    assert sorted(store.translations().values()) == ["A dupla de bispos é forte depois de Nf3."] * 2 + [SAID[KNIGHT]]
    assert len(store.reviewed()) == 2
    assert d.model.index(0, 3).data() == "corrected"


@pytest.mark.parametrize("leave", ["close", "reject"])
def test_closing_the_window_saves_the_text_being_corrected(qtbot, book, leave):
    d = _dialog(qtbot, book)
    d.show()
    d.editor.setPlainText("Corrigido, Nf3.")
    getattr(d, leave)()
    assert d.changed and not d.write_asked
    assert "Corrigido, Nf3." in JobStore(book[2]).translations().values()


def test_a_text_looked_at_or_emptied_is_not_a_correction(qtbot, book):
    d = _dialog(qtbot, book)
    d.editor.setPlainText("  ")
    assert "not saved" in d.note.text()
    d.go(1)
    d.go(-1)
    assert d.editor.toPlainText() == SAID[BISHOPS]
    d.reject()
    assert not d.changed and not JobStore(book[2]).reviewed()


def test_undo_drops_what_was_typed_then_the_saved_correction(qtbot, book):
    d = _dialog(qtbot, book)
    d.editor.setPlainText("Primeira, Nf3.")
    d.go(1)
    d.go(-1)
    d.editor.setPlainText("Segunda, Nf3.")
    d.undo_button.click()
    assert d.editor.toPlainText() == "Primeira, Nf3."
    d.undo_button.click()
    assert d.editor.toPlainText() == SAID[BISHOPS] and not d.undo_button.isEnabled()
    store = JobStore(book[2])
    assert not store.reviewed() and list(store.translations().values()).count(SAID[BISHOPS]) == 2


def test_a_move_lost_in_a_correction_is_pointed_out(qtbot, book):
    assert moves_differ(BISHOPS, "Forte depois de Cf3.") and not moves_differ(BISHOPS, "Forte depois de Nf3.")
    d = _dialog(qtbot, book)
    d.editor.setPlainText("O par de bispos é forte depois de Cf3.")
    assert "missing" in d.note.text()
    d.filter.setCurrentIndex(d.filter.findData(TO_CHECK))
    assert _texts(d) == [BISHOPS] and d.model.index(0, 3).data() == "moves differ"


def test_the_search_and_the_filter_narrow_the_list_and_keep_the_place(qtbot, book):
    d = _dialog(qtbot, book)
    d.go(1)
    d.search.setText("CAVALO")  # in the translation, in any case
    assert _texts(d) == [KNIGHT] and d.row.block.text == KNIGHT
    d.search.setText("")
    assert len(_texts(d)) == 2 and d.table.currentIndex().row() == 1
    d.filter.setCurrentIndex(d.filter.findData(CORRECTED))
    assert _texts(d) == [] and not d.editor.isEnabled() and "No text" in d.note.text()
    d.filter.setCurrentIndex(0)
    assert d.editor.isEnabled() and d.editor.toPlainText()


def test_a_text_left_in_the_original_is_to_check_and_says_why(qtbot, book):
    store = JobStore(book[2])
    block = next(b for b in book[1].blocks if b.text == KNIGHT)
    store.save([block.id], KNIGHT, "kept_source", "the engine refused the text")
    d = _dialog(qtbot, book)
    d.filter.setCurrentIndex(d.filter.findData(TO_CHECK))
    assert _texts(d) == [KNIGHT] and "the engine refused the text" in d.note.text()


def test_the_book_is_written_again_without_translating(book, no_translation, monkeypatch):
    """Nothing is asked of the engine, not even when the settings are no longer those of the translation."""
    pdf, read, db = book
    store = JobStore(db)
    store.correct(next(b.id for b in read.blocks if b.text == KNIGHT), "O cavalo pertence ao centro.")
    result = service.write_book(pdf, "pt", read, source="es")
    assert result["finished"] and all(result[k].exists() for k in ("pdf", "epub", "pairs", "report"))
    pages = _pdf_text(result["pdf"])
    assert "O cavalo pertence ao centro." in pages[1] and "O par de bispos" in pages[0]
    assert ",en,pt,1" in result["pairs"].read_text(encoding="utf-8-sig")  # the language it was translated from


def test_a_book_half_translated_is_not_written(book):
    pdf, read, db = book
    store = JobStore(db)
    store.redo_where("cavalo")
    with pytest.raises(ValueError, match="not translated to its end"):
        service.write_book(pdf, "pt", read)


def test_a_correction_cannot_be_undone_to_the_words_of_other_settings(book):
    _, read, db = book
    store = JobStore(db)
    block = next(b.id for b in read.blocks if b.text == KNIGHT)
    store.correct(block, "Corrigido.")
    assert store.can_restore(block)
    store.load(read, made_with={"model": "another.gguf", "source": "en"})
    store.load(read, made_with={"model": "a third.gguf"})
    assert store.translations()[block] == "Corrigido." and not store.can_restore(block)


def test_from_the_main_window_a_correction_reaches_the_pdf(qtbot, book, no_translation, monkeypatch):
    monkeypatch.setattr(gui.QSettings, "setValue", lambda *a: None)
    w = gui.MainWindow(server_url="http://127.0.0.1:1")
    qtbot.addWidget(w)
    assert not w.correct_button.isEnabled()
    with qtbot.waitSignal(w.book_opened, timeout=20000):
        w.open_pdf(book[0])
    w.set_target("fr")
    assert not w.correct_button.isEnabled()  # not translated to French
    w.set_target("pt")
    w.correct_button.click()
    w.corrections.go(1)
    w.corrections.editor.setPlainText("O cavalo pertence ao centro.")
    with qtbot.waitSignal(w.job_done, timeout=20000):
        w.corrections.write_button.click()
    assert "O cavalo pertence ao centro." in _pdf_text(w.result["pdf"])[1]
    assert w.open_pdf_button.isEnabled() and w.correct_button.isEnabled()


def test_a_correction_of_an_unfinished_book_waits_for_its_translation(qtbot, book, monkeypatch):
    JobStore(book[2]).redo_where("cavalo")
    w = gui.MainWindow(server_url="http://127.0.0.1:1")
    qtbot.addWidget(w)
    with qtbot.waitSignal(w.book_opened, timeout=20000):
        w.open_pdf(book[0])
    w.set_target("pt")
    w.correct_button.click()
    d = w.corrections
    assert _texts(d) == [BISHOPS] and not d.write_button.isVisibleTo(d)
    d.editor.setPlainText("Corrigido, Nf3.")
    d.close_button.click()
    assert "when its translation is finished" in w.status.text()


def test_a_correction_of_before_the_book_was_read_again_is_offered(qtbot, book):
    """The book was read again and one text reads otherwise: what the reader had made of it is a click away."""
    store = JobStore(book[2])
    was = KNIGHT.replace("centre", "cenfre")
    store.db.execute("INSERT INTO corrected (hash, src, out, page) VALUES ('h', ?, 'O cavalo quer o centro.', 2)", (was,))
    store.db.commit()
    store.close()
    d = _dialog(qtbot, book)
    assert d.earlier_button.isHidden()  # the other text has none
    d.filter.setCurrentIndex(d.filter.findData(TO_CHECK))
    assert _texts(d) == [KNIGHT] and not d.earlier_button.isHidden() and d.row.label == "corrected before"
    d.earlier_button.click()
    assert d.editor.toPlainText() == "O cavalo quer o centro." and d.earlier_button.isHidden()
    d.save()
    assert d.row.corrected and JobStore(book[2]).entries()[d.row.block.id][1] == "O cavalo quer o centro."


def test_an_earlier_correction_that_fits_no_text_can_still_be_seen(qtbot, book):
    from PySide6.QtWidgets import QPlainTextEdit
    assert _dialog(qtbot, book).homeless == []
    store = JobStore(book[2])
    store.db.execute("INSERT INTO corrected (hash, src, out, page) VALUES ('h', 'Gone.', 'Sumiu.', 2)")
    store.db.commit()
    store.close()
    d = _dialog(qtbot, book)
    assert d.homeless == [("Gone.", "Sumiu.", 2)]
    d.show_homeless()
    assert "Page 2\nGone.\n→ Sumiu." in d.homeless_window.findChild(QPlainTextEdit).toPlainText()
