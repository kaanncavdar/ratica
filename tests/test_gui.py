import os
import threading
from dataclasses import replace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ratica import gui, service  # noqa: E402
from ratica.service import Settings  # noqa: E402

READY = Settings(backend="cuda", server="s", model="m", slots=2, words_per_second=10.0, llama_build="b11211")


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr(gui, "load_settings", lambda: READY)
    monkeypatch.setattr(Settings, "is_current", lambda self: True)


def _open(qtbot, w, path):
    """Open a book in the window and wait until it is read (in the background)."""
    with qtbot.waitSignal(w.book_opened, timeout=20000):
        w.open_pdf(path)


def test_a_book_is_read_without_freezing_the_window(qtbot, ready, book_pdf, monkeypatch):
    """A big book took the window's thread for its whole reading (52 s for one of 816 pages): the window froze."""
    import time
    from ratica.extract import extract
    let_go = threading.Event()

    def slow_extract(pdf, **k):
        let_go.wait(5)
        return extract(pdf, **k)

    monkeypatch.setattr(gui, "extract", slow_extract)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    t0 = time.monotonic()
    with qtbot.waitSignal(w.book_opened, timeout=20000):
        w.open_pdf(book_pdf)
        assert time.monotonic() - t0 < 2
        assert w.book is None and "Reading" in w.book_info.text() and not w.start_button.isEnabled()
        let_go.set()
    assert "3 pages" in w.book_info.text() and w.start_button.isEnabled()


def test_a_book_opened_in_the_window_is_not_read_again_to_translate_it(qtbot, ready, book_pdf, fake_llama,
                                                                         monkeypatch):
    from ratica.extract import extract
    url, _ = fake_llama
    reads = []

    def counted(pdf, **k):
        reads.append(pdf)
        return extract(pdf, **k)

    monkeypatch.setattr(gui, "extract", counted)
    monkeypatch.setattr(service, "extract", counted)
    w = gui.MainWindow(server_url=url)
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    w.set_target("tr")
    with qtbot.waitSignal(w.job_done, timeout=20000):
        w.start_button.click()
    assert (book_pdf.parent / "book.tr.pdf").exists()
    assert len(reads) == 1


def test_setup_panel_shows_when_not_ready(qtbot, monkeypatch):
    monkeypatch.setattr(gui, "load_settings", lambda: None)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    assert w.setup_box.isVisibleTo(w)
    assert not w.start_button.isEnabled()


def test_choosing_a_pdf_shows_its_size_and_an_estimate(qtbot, ready, book_pdf):
    w = gui.MainWindow()
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    assert "3 pages" in w.book_info.text()
    assert "min" in w.estimate.text()
    assert w.start_button.isEnabled()


def test_translation_runs_to_the_end(qtbot, ready, book_pdf, fake_llama, tmp_path):
    url, _ = fake_llama
    w = gui.MainWindow(server_url=url)
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    w.set_target("tr")
    with qtbot.waitSignal(w.job_done, timeout=20000):
        w.start_button.click()
    assert w.open_pdf_button.isEnabled()
    assert (book_pdf.parent / "book.tr.pdf").exists()
    assert w.start_button.text() == "Translate again"


def test_pause_keeps_work_and_offers_resume(qtbot, ready, book_pdf, fake_llama):
    url, _ = fake_llama
    w = gui.MainWindow(server_url=url)
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    w.set_target("tr")
    w.pause_requested = True  # pause before the first paragraph is sent
    with qtbot.waitSignal(w.job_done, timeout=20000):
        w.start()
    assert w.start_button.text() == "Resume"
    assert not (book_pdf.parent / "book.tr.pdf").exists()


def test_going_through_the_languages_leaves_no_folders_beside_the_book(qtbot, ready, book_pdf):
    """Each language picked from the list made an empty "book.<lang>.ratica" folder next to the PDF."""
    w = gui.MainWindow()
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    for lang in ("tr", "de", "fr", "pt"):
        w.set_target(lang)
    assert not list(book_pdf.parent.glob("*.ratica"))


def test_a_one_page_book_says_page(qtbot, ready, tmp_path):
    from conftest import write_pages
    pdf = write_pages(tmp_path / "one.pdf", [[("A single page of text.", "helv", 11, 90)]])
    w = gui.MainWindow()
    qtbot.addWidget(w)
    _open(qtbot, w, pdf)
    assert w.book_info.text().startswith("1 page ·")


GERMAN = ("Das Programm liest das Buch und schreibt die Übersetzung in die Seiten, die der Leser sieht. "
          "Es ist nicht schwer, und die Seiten bleiben, wie sie sind.")


def test_the_book_language_is_detected_and_used(qtbot, ready, tmp_path, fake_llama):
    from conftest import write_pages
    url, seen = fake_llama
    pdf = write_pages(tmp_path / "buch.pdf", [[(GERMAN, "helv", 11, 90)]])
    w = gui.MainWindow(server_url=url)
    qtbot.addWidget(w)
    _open(qtbot, w, pdf)
    assert w.source() == "de"
    w.set_target("en")
    with qtbot.waitSignal(w.job_done, timeout=20000):
        w.start_button.click()
    system = seen[0][1]["messages"][0]["content"]
    assert "from German to English" in system


def test_the_same_language_on_both_sides_cannot_start(qtbot, ready, book_pdf):
    w = gui.MainWindow()
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    assert w.source() == "en"
    w.set_target("en")
    assert not w.start_button.isEnabled()
    assert "different" in w.estimate.text()


def test_downloaded_files_can_be_removed_from_the_window(qtbot, ready, monkeypatch):
    removed = []
    monkeypatch.setattr(gui, "downloads_size", lambda: 5_400_000_000)
    monkeypatch.setattr(gui, "remove_downloads", lambda: removed.append(True) or [])
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *a, **k: gui.QMessageBox.StandardButton.Yes)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    assert "5.4 GB" in w.storage.text()
    monkeypatch.setattr(gui, "load_settings", lambda: None)
    w.remove_downloads()
    assert removed and w.setup_box.isVisibleTo(w)


def test_downloads_in_use_by_another_window_are_told(qtbot, ready, monkeypatch, tmp_path):
    said = []
    monkeypatch.setattr(gui, "downloads_size", lambda: 5_400_000_000)
    monkeypatch.setattr(gui, "remove_downloads", lambda: [tmp_path / "model.gguf"])
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *a, **k: gui.QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda parent, title, text: said.append(text))
    w = gui.MainWindow()
    qtbot.addWidget(w)
    w.remove_downloads()
    assert "in use" in said[0]


def test_the_time_of_a_book_to_be_made_anew_is_the_whole_one(qtbot, ready, book_pdf, fake_llama):
    """Another source language has the whole book translated again: the window said "less than a minute"."""
    w = gui.MainWindow(server_url=fake_llama[0])
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    w.set_target("tr")
    with qtbot.waitSignal(w.job_done, timeout=20000):
        w.start_button.click()
    w.settings = replace(READY, words_per_second=0.05)
    w._refresh()
    done = w.estimate.text()
    w.set_source("de")
    assert w.start_button.text() == "Translate" and w.estimate.text() != done
    assert w.correct_button.isEnabled()  # what there is can still be read and corrected
    w.set_source("en")
    assert w.start_button.text() == "Translate again" and w.estimate.text() == done


def test_setup_shows_each_download_and_the_speed_test(qtbot, monkeypatch):
    steps = [threading.Event() for _ in range(3)]

    def prepare(on_progress, log):
        on_progress("model", 2**30, 4 * 2**30)
        steps[0].wait(10)
        on_progress("speed test", 0, 1)
        steps[1].wait(10)
        log("Checking the graphics card")
        steps[2].wait(10)
        return READY

    monkeypatch.setattr(gui, "load_settings", lambda: None)
    monkeypatch.setattr(gui, "prepare", prepare)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    w.setup_button.click()
    qtbot.waitUntil(lambda: "Downloading the model: 1.00 of 4.00 GB" in w.setup_status.text(), timeout=5000)
    assert w.setup_progress.value() == 250 and not w.setup_button.isEnabled()
    steps[0].set()
    qtbot.waitUntil(lambda: "Measuring this computer's speed" in w.setup_status.text(), timeout=5000)
    assert w.setup_progress.maximum() == 0  # busy: no amount to show
    steps[1].set()
    qtbot.waitUntil(lambda: w.setup_status.text() == "Checking the graphics card", timeout=5000)
    with qtbot.waitSignal(w.job_done, timeout=5000):
        steps[2].set()


def _dragged(*paths):
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    enter = QDragEnterEvent(QPointF(5, 5).toPoint(), Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)
    drop = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton,
                      Qt.KeyboardModifier.NoModifier)
    enter.held = drop.held = data  # the events do not own it: without a reference Python frees it under Qt
    return enter, drop


def test_a_book_or_a_list_of_names_can_be_dropped_on_the_window(qtbot, ready, book_pdf, tmp_path):
    names = tmp_path / "nomes.txt"
    names.write_text("Dvoretsky\nYusupov\n", encoding="utf-8")
    w = gui.MainWindow()
    qtbot.addWidget(w)
    enter, drop = _dragged(tmp_path / "setup.exe")
    w.dragEnterEvent(enter)
    assert not enter.isAccepted()
    enter, drop = _dragged(names)
    w.dragEnterEvent(enter)
    assert enter.isAccepted()
    w.dropEvent(drop)
    assert w.keep_file == names and "2 names" in w.keep_file_info.text()
    enter, drop = _dragged(book_pdf)
    with qtbot.waitSignal(w.book_opened, timeout=20000):
        w.dropEvent(drop)
    assert w.book is not None and w.pdf == book_pdf


def test_the_list_of_names_is_chosen_from_where_the_last_one_was(qtbot, ready, tmp_path, monkeypatch):
    first, second = tmp_path / "a" / "nomes.txt", tmp_path / "b" / "outros.csv"
    for path in (first, second):
        path.parent.mkdir()
        path.write_text("Tal\n", encoding="utf-8")
    asked = []
    answers = iter([str(first), str(second), ""])
    monkeypatch.setattr(gui.QFileDialog, "getOpenFileName",
                        lambda parent, title, start, filter: asked.append(start) or (next(answers), filter))
    w = gui.MainWindow()
    qtbot.addWidget(w)
    for _ in range(3):
        w.choose_keep_file()
    assert asked[1:] == [str(first.parent), str(second.parent)]
    assert w.keep_file == second  # choosing nothing keeps the list


def test_setup_can_be_run_again_after_its_downloads_are_removed(qtbot, monkeypatch):
    """Set up, then delete the downloads: the setup panel came back with its button greyed out for good."""
    settings = [None]
    monkeypatch.setattr(gui, "load_settings", lambda: settings[0])
    monkeypatch.setattr(Settings, "is_current", lambda self: True)
    monkeypatch.setattr(gui, "prepare", lambda **k: READY)
    monkeypatch.setattr(gui, "downloads_size", lambda: 5_400_000_000)
    monkeypatch.setattr(gui, "remove_downloads", lambda: [])
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *a, **k: gui.QMessageBox.StandardButton.Yes)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    with qtbot.waitSignal(w.job_done, timeout=10000):
        w.setup_button.click()
    assert not w.setup_box.isVisibleTo(w)
    w.remove_downloads()
    assert w.setup_box.isVisibleTo(w)
    assert w.setup_button.isEnabled()


@pytest.mark.parametrize("kind", ["damaged", "with a password"])
def test_a_pdf_that_cannot_be_read_says_so(qtbot, ready, tmp_path, monkeypatch, kind):
    """A damaged PDF, or one with a password, raised an error before the window could say anything."""
    import pymupdf
    path = tmp_path / "bad.pdf"
    if kind == "damaged":
        path.write_bytes(b"%PDF-1.7 this is not a PDF")
    else:
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "Secret text of the book.")
        doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    warned = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda parent, title, text: warned.append(text))
    w = gui.MainWindow()
    qtbot.addWidget(w)
    _open(qtbot, w, path)
    assert warned and "cannot be read" in warned[0]
    assert ("password" in warned[0]) == (kind == "with a password")
    assert w.book is None
    assert not w.start_button.isEnabled()


def _chess_pdf(path):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(pymupdf.Rect(60, 80, 530, 400),
                        "After 1.e4 e5 2.Nf3 Nc6 3.Bb5 a6 4.Ba4 Nf6 5.O-O Be7 6.Re1 b5 7.Bb3 d6 White keeps "
                        "a small edge, and the bishop on b3 eyes the f7 pawn for a long time to come.",
                        fontname="tiro", fontsize=11)
    doc.save(path)
    return path


def test_a_chess_book_offers_the_notation_and_passes_it_on(qtbot, ready, tmp_path, monkeypatch):
    seen = {}

    def fake_translate(pdf, lang, settings, **kw):
        seen.update(kw)
        (tmp_path / "chess.pt.ratica").mkdir()
        made = {kind: tmp_path / f"chess.pt{suffix}" for kind, suffix in service.OUTPUTS.items()}
        for file in made.values():
            file.touch()
        return {"finished": True, "seconds": 1, **made}

    monkeypatch.setattr(gui, "translate_pdf", fake_translate)
    monkeypatch.setattr(gui.QSettings, "setValue", lambda *a: None)
    w = gui.MainWindow(server_url="http://127.0.0.1:1")
    qtbot.addWidget(w)
    _open(qtbot, w, _chess_pdf(tmp_path / "chess.pdf"))
    assert w.notation.isVisibleTo(w) and "chess book" in w.book_info.text()
    w.set_target("pt")
    w.set_notation("figurine")
    with qtbot.waitSignal(w.job_done, timeout=10000):
        w.start_button.click()
    assert seen["notation_style"] == "figurine"
    assert w.open_review_button.isEnabled()


def test_a_chess_book_offers_the_diagram_fonts_found_and_passes_the_choice_on(qtbot, ready, tmp_path, monkeypatch):
    seen = {}

    def fake_translate(pdf, lang, settings, **kw):
        seen.update(kw)
        return {"finished": True, "pdf": tmp_path / "x.pdf", "epub": tmp_path / "x.epub", "seconds": 1,
                "report": tmp_path / "x.review.html"}

    monkeypatch.setattr(gui, "translate_pdf", fake_translate)
    monkeypatch.setattr(gui.QSettings, "setValue", lambda *a: None)
    monkeypatch.setattr(gui.boardfonts, "installed", lambda: {"Chess Merida": tmp_path / "m.ttf"})
    w = gui.MainWindow(server_url="http://127.0.0.1:1")
    qtbot.addWidget(w)
    _open(qtbot, w, _chess_pdf(tmp_path / "chess.pdf"))
    assert w.diagrams.isVisibleTo(w) and w.diagrams.count() == 2
    w.set_target("pt")
    w.set_diagrams("Chess Merida")
    w.set_diagram_style("single", False)
    w.pdf_kind.setCurrentIndex(w.pdf_kind.findData("reflow"))
    with qtbot.waitSignal(w.job_done, timeout=10000):
        w.start_button.click()
    assert seen["diagram_font"] == "Chess Merida" and seen["reflow_pdf"] is True
    assert seen["diagram_frame"] == "single" and seen["diagram_coordinates"] is False


def test_the_frames_and_coordinates_a_diagram_font_lacks_are_greyed_out(qtbot, ready, tmp_path, monkeypatch):
    fonts = {"Chess Full": {"double": True, "single": True}, "Chess Bare": {"double": False}}
    monkeypatch.setattr(gui.boardfonts, "installed", lambda: {name: tmp_path / name for name in fonts})
    monkeypatch.setattr(gui.boardfonts, "find", lambda name: gui.boardfonts.BoardFont(name, b"", fonts[name]))
    w = gui.MainWindow(server_url="http://127.0.0.1:1")
    qtbot.addWidget(w)
    _open(qtbot, w, _chess_pdf(tmp_path / "chess.pdf"))
    assert w.frame.isVisibleTo(w) and w.coordinates.isVisibleTo(w)
    assert not w.frame.isEnabled() and not w.coordinates.isEnabled()  # the diagrams stay pictures
    w.set_diagrams("Chess Full")
    w.set_diagram_style("single", True)
    assert w.diagram_frame() == "single" and w.diagram_coordinates()
    w.set_diagram_style("none", True)
    assert not w.coordinates.isEnabled() and not w.diagram_coordinates()  # no frame, no coordinates
    w.set_diagram_style("single", True)
    w.set_diagrams("Chess Bare")
    single = w.frame.findData("single")
    assert not w.frame.model().item(single).isEnabled() and w.diagram_frame() == "double"
    assert not w.coordinates.isEnabled() and not w.diagram_coordinates()


def test_a_book_without_chess_has_no_notation_choice(qtbot, ready, book_pdf):
    w = gui.MainWindow()
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    assert not w.notation.isVisibleTo(w) and not w.diagrams.isVisibleTo(w)
    assert w.notation_style() == "original" and w.diagram_font() == ""


def test_a_pdf_without_text_says_so_and_its_warnings_show(qtbot, ready, tmp_path, monkeypatch):
    import pymupdf
    monkeypatch.setattr(gui.textocr, "find_tesseract", lambda: None)  # nothing to read the scan with
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 595, 842), False)
    pix.set_rect(pix.irect, (250, 250, 250))
    page.insert_image(page.rect, pixmap=pix)
    doc.save(tmp_path / "scan.pdf")
    w = gui.MainWindow()
    qtbot.addWidget(w)
    _open(qtbot, w, tmp_path / "scan.pdf")
    assert not w.start_button.isEnabled()
    assert "no text to translate" in w.estimate.text()
    assert "⚠" in w.book_info.text()  # the scan's warning: give it a text layer first


def test_a_scan_is_read_in_the_background_then_opened(qtbot, ready, book_pdf, tmp_path, monkeypatch):
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(book_pdf.read_bytes())
    calls = []
    let_go = threading.Event()

    def readable(pdf, source=None, on_progress=None, should_stop=None, **k):
        if on_progress:  # the reading itself, in the worker thread
            let_go.wait(5)
            calls.append(pdf)
            on_progress(1, 3)
            read[0] = True
        return book_pdf if read[0] else pdf

    read = [False]
    monkeypatch.setattr(gui.textocr, "pending", lambda pdf, used="": 0 if read[0] else 3)
    monkeypatch.setattr(gui.textocr, "readable", readable)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    w.open_pdf(scan)
    qtbot.waitUntil(lambda: "Tesseract" in w.book_info.text(), timeout=5000)
    assert "Tesseract" in w.book_info.text() and "3 pages" in w.book_info.text()
    assert not w.start_button.isEnabled()
    let_go.set()
    qtbot.waitUntil(lambda: w.book is not None, timeout=5000)
    assert calls == [scan] and w.pdf == scan  # the translation is still named after the scan
    assert "3 pages" in w.book_info.text() and w.start_button.isEnabled()


def test_a_list_file_adds_its_names_to_the_typed_ones(qtbot, ready, book_pdf, tmp_path, monkeypatch):
    names = tmp_path / "nomes.csv"
    names.write_text("Nome\nDvoretsky\nYusupov\nTal\nKarpov\n", encoding="utf-8")
    seen = {}

    def fake_translate(pdf, lang, settings, **kw):
        seen["keep"] = kw["keep_terms"]
        return {"finished": False}  # as if paused

    monkeypatch.setattr(gui, "translate_pdf", fake_translate)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    assert not w.keep_file_info.isVisibleTo(w)
    w.keep.setText("Tal, Zugzwang")
    assert w.set_keep_file(names)
    assert w.keep_file_info.isVisibleTo(w) and w.keep_file_remove.isVisibleTo(w)
    assert "4 names" in w.keep_file_info.text() and "nomes.csv" in w.keep_file_info.text()
    assert w.keep_terms() == ["Tal", "Zugzwang", "Dvoretsky", "Yusupov", "Karpov"]
    names.write_text("Smyslov\n", encoding="utf-8")  # the file is read again when the translation starts
    _open(qtbot, w, book_pdf)
    w.set_target("tr")
    with qtbot.waitSignal(w.job_done, timeout=5000):
        w.start()
    assert seen["keep"] == ["Tal", "Zugzwang", "Smyslov"]
    w.keep_file_remove.click()
    assert w.keep_file is None and not w.keep_file_info.isVisibleTo(w)
    assert w.keep_terms() == ["Tal", "Zugzwang"]


def test_an_unreadable_list_file_is_refused(qtbot, ready, tmp_path, monkeypatch):
    warnings = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *a: warnings.append(a[2]))
    bad = tmp_path / "nomes.json"
    bad.write_text("[1,", encoding="utf-8")
    w = gui.MainWindow()
    qtbot.addWidget(w)
    assert not w.set_keep_file(bad)
    assert w.keep_file is None and "not valid JSON" in warnings[0]
    empty = tmp_path / "vazio.txt"
    empty.write_text("# nothing yet\n", encoding="utf-8")
    assert not w.set_keep_file(empty)
    assert "no names" in warnings[1]


def test_a_scan_opened_after_a_pause_is_still_read_to_its_end(qtbot, ready, book_pdf, tmp_path, monkeypatch):
    """The pause of the last translation stopped the reading of the next scan at its first page: the rest was read
    while the book "opened", with no progress shown."""
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(book_pdf.read_bytes())
    stopped = []

    def readable(pdf, source=None, on_progress=None, should_stop=None, **k):
        if on_progress:
            stopped.append(should_stop())
        return book_pdf

    monkeypatch.setattr(gui.textocr, "pending", lambda pdf, used="": 3)
    monkeypatch.setattr(gui.textocr, "readable", readable)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    w.pause_button.click()
    _open(qtbot, w, scan)
    assert stopped == [False]


def test_the_speed_learned_from_a_book_counts_for_the_next_one(qtbot, monkeypatch, book_pdf, fake_llama):
    from dataclasses import replace
    url, _ = fake_llama
    saved = [replace(READY, words_per_second=1.0)]
    monkeypatch.setattr(gui, "load_settings", lambda: saved[0])
    monkeypatch.setattr(Settings, "is_current", lambda self: True)

    def translate(*a, **k):
        saved[0] = replace(READY, real_words_per_second=0.01)  # as ``service._learn`` saves it
        return {"finished": True, "pdf": None, "epub": None, "report": None, "pairs": None, "seconds": 60.0}

    monkeypatch.setattr(gui, "translate_pdf", translate)
    w = gui.MainWindow(server_url=url)
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    w.set_target("tr")
    assert "hours" not in w.estimate.text()
    with qtbot.waitSignal(w.job_done, timeout=20000):
        w.start_button.click()
    assert "hours" in w.estimate.text()


def test_a_setup_that_fails_stops_showing_progress(qtbot, monkeypatch):
    def prepare(on_progress, log):
        on_progress("speed test", 0, 1)
        raise RuntimeError("no engine could start")

    warned = []
    monkeypatch.setattr(gui, "load_settings", lambda: None)
    monkeypatch.setattr(gui, "prepare", prepare)
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda parent, title, text: warned.append(text))
    w = gui.MainWindow()
    qtbot.addWidget(w)
    with qtbot.waitSignal(w.job_done, timeout=5000):
        w.setup_button.click()
    assert "no engine could start" in warned[0] and "no engine could start" in w.setup_status.text()
    assert w.setup_button.isEnabled() and not w.setup_progress.isVisibleTo(w)


def test_the_downloads_cannot_be_deleted_while_setup_writes_them(qtbot, monkeypatch):
    go_on = threading.Event()
    monkeypatch.setattr(gui, "load_settings", lambda: None)
    monkeypatch.setattr(gui, "downloads_size", lambda: 2_000_000_000)  # what an earlier, stopped setup left
    monkeypatch.setattr(gui, "prepare", lambda **k: go_on.wait(10) and READY)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    assert "delete" in w.storage.text()
    with qtbot.waitSignal(w.job_done, timeout=10000):
        w.setup_button.click()
        assert w.storage.text() == ""
        go_on.set()
    assert "delete" in w.storage.text()


def test_closing_the_window_while_translating_shows_no_error(qtbot, ready, book_pdf, monkeypatch, tmp_path):
    """Closing stops the engine; the translation then "failed", and said so in a message over the closed window."""
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    engine_stopped, warned = threading.Event(), []

    def translate(*a, **k):
        engine_stopped.wait(10)
        raise ConnectionError("the engine is gone")

    monkeypatch.setattr(gui, "translate_pdf", translate)
    monkeypatch.setattr(gui.lifeline, "stop_all", engine_stopped.set)
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda parent, title, text: warned.append(text))
    w = gui.MainWindow()
    qtbot.addWidget(w)
    w.show()
    _open(qtbot, w, book_pdf)
    w.set_target("tr")
    w.start_button.click()
    w.close()
    qtbot.waitUntil(lambda: (tmp_path / "home" / "logs" / "last-error.txt").exists(), timeout=5000)
    qtbot.wait(100)
    assert warned == []


def test_another_book_does_not_keep_the_last_one_s_result(qtbot, ready, book_pdf, fake_llama):
    url, _ = fake_llama
    w = gui.MainWindow(server_url=url)
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    w.set_target("tr")
    with qtbot.waitSignal(w.job_done, timeout=20000):
        w.start_button.click()
    assert "Done" in w.status.text()
    _open(qtbot, w, book_pdf)
    assert w.status.text() == "" and not w.progress.isVisibleTo(w)


def test_a_scan_that_cannot_be_read_is_no_longer_being_read(qtbot, ready, book_pdf, monkeypatch, tmp_path):
    def readable(pdf, source=None, on_progress=None, should_stop=None, **k):
        raise RuntimeError("Tesseract stopped")

    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    warned = []
    monkeypatch.setattr(gui.textocr, "pending", lambda pdf, used="": 3)
    monkeypatch.setattr(gui.textocr, "readable", readable)
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda parent, title, text: warned.append(text))
    w = gui.MainWindow()
    qtbot.addWidget(w)
    with qtbot.waitSignal(w.job_done, timeout=5000):
        w.open_pdf(book_pdf)
    assert "Tesseract stopped" in warned[0] and "reading" not in w.book_info.text()


def test_a_book_translated_before_can_be_opened_and_a_language_without_translation_not(qtbot, ready, book_pdf,
                                                                                       fake_llama):
    w = gui.MainWindow(server_url=fake_llama[0])
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    w.set_target("tr")
    assert not w.open_pdf_button.isEnabled()
    with qtbot.waitSignal(w.job_done, timeout=20000):
        w.start_button.click()
    again = gui.MainWindow(server_url=fake_llama[0])
    qtbot.addWidget(again)
    _open(qtbot, again, book_pdf)
    again.set_target("tr")
    buttons = (again.open_pdf_button, again.open_epub_button, again.open_review_button)
    assert all(b.isEnabled() for b in buttons) and again.result["pdf"].name == "book.tr.pdf"
    again.set_target("de")
    assert not any(b.isEnabled() for b in buttons)


def test_no_other_pdf_is_chosen_while_one_is_being_read(qtbot, ready, book_pdf):
    """The button opened the file picker, and the PDF picked was then passed over in silence."""
    w = gui.MainWindow()
    qtbot.addWidget(w)
    with qtbot.waitSignal(w.book_opened, timeout=20000):
        w.open_pdf(book_pdf)
        assert not w.choose_button.isEnabled()
    assert w.choose_button.isEnabled()


def test_the_warning_of_two_equal_languages_goes_when_they_differ(qtbot, book_pdf, monkeypatch):
    monkeypatch.setattr(gui, "load_settings", lambda: None)  # before the first setup: no estimate to show instead
    w = gui.MainWindow()
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    w.set_target(w.source())
    assert "different" in w.estimate.text()
    w.set_target("tr")
    assert w.estimate.text() == ""


def test_what_was_made_has_a_row_of_buttons_of_its_own(qtbot, ready):
    """All the buttons in one row did not fit the window as it opens: "Translate again" was cut short."""
    w = gui.MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitUntil(lambda: w.start_button.y() > 0)
    assert w.correct_button.geometry().center().y() == pytest.approx(w.start_button.geometry().center().y(), abs=2)
    assert w.open_pdf_button.y() >= w.start_button.geometry().bottom()


def _reading_stands_in(monkeypatch, scan, copy):
    """A scan whose reading stops half way when asked to, and is whole the next time."""
    state = {"read": False, "asked": []}

    def readable(pdf, source=None, on_progress=None, should_stop=None, used="", again=False, **k):
        if on_progress:
            state["asked"].append(again)
            for n in range(1, 200):
                on_progress(n, 200)
                if should_stop():
                    return pdf
                time.sleep(0.01)
                if len(state["asked"]) > 1:
                    break
            state["read"] = True
        return copy if state["read"] else pdf

    import time
    monkeypatch.setattr(gui.textocr, "pending", lambda pdf, used="": 0 if state["read"] else 200)
    monkeypatch.setattr(gui.textocr, "incomplete", lambda pdf, source=None: not state["read"])
    monkeypatch.setattr(gui.textocr, "readable", readable)
    return state


def test_the_reading_of_a_scan_is_paused_and_gone_on_with(qtbot, ready, book_pdf, tmp_path, monkeypatch):
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(book_pdf.read_bytes())
    state = _reading_stands_in(monkeypatch, scan, book_pdf)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    w.open_pdf(scan)
    qtbot.waitUntil(lambda: w.pause_button.isVisibleTo(w) and "of 200" in w.status.text(), timeout=5000)
    with qtbot.waitSignal(w.job_done, timeout=5000):
        w.pause_button.click()
        assert "pages in progress" in w.status.text()
    assert not w.busy and w.book is None and not w.pause_button.isVisibleTo(w)
    assert "Paused" in w.book_info.text() and "Go on reading" in w.book_info.text()
    with qtbot.waitSignal(w.book_opened, timeout=20000):
        w.book_info.linkActivated.emit("go on")
    assert w.book is not None and state["asked"] == [False, False] and not w.pause_button.isVisibleTo(w)


@pytest.mark.parametrize("wanted", [True, False])
def test_a_garbled_scan_is_read_again_only_when_the_reader_says_so(qtbot, ready, book_pdf, monkeypatch, wanted):
    chosen, asked = [], []
    monkeypatch.setattr(gui.reread, "may_be_garbled", lambda *a: True)
    monkeypatch.setattr(gui.reread, "trial", lambda *a: gui.reread.Trial(True, "", "en", "figurine", 0, 90, 200, 1200))
    monkeypatch.setattr(gui.reread, "choose", lambda pdf, again, trial: chosen.append(again))

    def answer(box):
        asked.append(box.text())
        next(b for b in box.buttons() if b.text() == ("Read again" if wanted else "Use it as it is")).click()

    monkeypatch.setattr(gui.QMessageBox, "exec", answer)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    assert "look garbled" in w.book_info.text() and w.start_button.isEnabled()  # nothing is asked by itself
    read = []
    monkeypatch.setattr(w, "read_scan", lambda pages, again: read.append((pages, again)))
    w.book_info.linkActivated.emit("reread")
    qtbot.waitUntil(lambda: bool(chosen), timeout=5000)
    assert chosen == [wanted] and read == ([(200, True)] if wanted else [])
    assert "about 20 min" in asked[0] and "paused" in asked[0]


@pytest.mark.parametrize("missing, says", [("tesseract", "Tesseract is missing"), ("glyphs", "glyph model is missing"),
                                           ("language", "German")])
def test_what_is_missing_to_read_a_scan_again_is_said(qtbot, ready, missing, says):
    w = gui.MainWindow()
    qtbot.addWidget(w)
    text, button = w._reading_question(gui.reread.Trial(missing=missing, lang="de"))
    assert "garbled" in text and says in text and button == "How to install"


def test_the_copies_no_translation_uses_are_shown_and_deleted(qtbot, ready, monkeypatch):
    size, asked = [3_200_000_000], []
    monkeypatch.setattr(gui, "copies_size", lambda but=None: size[0])
    monkeypatch.setattr(gui, "remove_copies", lambda but=None: size.__setitem__(0, 0))
    monkeypatch.setattr(gui.QMessageBox, "question",
                        lambda parent, title, text: asked.append(text) or gui.QMessageBox.StandardButton.Yes)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    assert "Copies of scanned books no translation uses: 3.2 GB" in w.storage.text()
    w.storage.linkActivated.emit("copies")
    assert "3.2 GB" in asked[0] and "Copies" not in w.storage.text()


def test_a_reading_again_that_fails_leaves_the_book_as_it_was_shown(qtbot, ready, book_pdf, monkeypatch, tmp_path):
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *a: None)
    w = gui.MainWindow()
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    shown, left = w.book_info.text(), []

    def readable(pdf, *a, **k):
        raise RuntimeError("Tesseract stopped")

    monkeypatch.setattr(gui, "read_anew", lambda *a: left.append(a))
    monkeypatch.setattr(gui.textocr, "readable", readable)
    with qtbot.waitSignal(w.job_done, timeout=5000):
        w.read_again()
    assert w.book_info.text() == shown and w.start_button.isEnabled() and left == []
    monkeypatch.setattr(gui.textocr, "readable", lambda *a, **k: book_pdf)
    with qtbot.waitSignal(w.book_opened, timeout=20000):
        w.read_again()
    assert left == [(book_pdf, book_pdf.parent, w.target())]  # its translation goes on from the new copy


def test_a_language_translated_from_another_copy_opens_that_copy(qtbot, ready, book_pdf, tmp_path, monkeypatch):
    w = gui.MainWindow()
    qtbot.addWidget(w)
    _open(qtbot, w, book_pdf)
    w.set_target("tr")
    other = tmp_path / "other.pdf"
    other.write_bytes(book_pdf.read_bytes())
    w.book.scanned_pages = {1}
    monkeypatch.setattr(w, "_done_ids", lambda: {"b0"})
    monkeypatch.setattr(gui, "copy_used", lambda pdf, out, lang: "other" if lang == "de" else gui.copies.THE_PDF)
    ready_ = lambda pdf, used="": other if used == "other" else book_pdf  # noqa: E731
    monkeypatch.setattr(gui.textocr, "ready", ready_)
    monkeypatch.setattr(gui.textocr, "readable", lambda pdf, used="", **k: ready_(pdf, used))
    with qtbot.waitSignal(w.book_opened, timeout=20000):
        w.set_target("de")
    assert w.book.source == str(other) and not w.busy
