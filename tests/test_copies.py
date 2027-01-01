"""The copies of scanned books: read page by page, kept for the translations that use them, and read again when asked."""
import json
import os
import subprocess
from pathlib import Path

import pymupdf
import pytest

from ratica import copies, glyph_ocr, layers, reread, service, textocr
from ratica.corrections import earlier_correction, rows_of
from ratica.docmodel import Block, Book
from ratica.extract import extract
from ratica.queue import JobStore

WORDS = "The king walks over to the queenside and nothing can stop him there, says the annotator"


def _scan(path, pages=3, layer=None):
    """A scan: each page a picture of nothing in particular, with the invisible text ``layer(i)`` over it if given."""
    doc = pymupdf.open()
    for i in range(pages):
        pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 60, 80), False)
        pix.set_rect(pix.irect, (240,))
        pix.set_rect(pymupdf.IRect(5, 5, 30 + i, 9), (0,))  # each page its own
        page = doc.new_page(width=300, height=400)
        page.insert_image(page.rect, pixmap=pix)
        if layer:
            page.insert_textbox((20, 20, 280, 380), layer(i), fontsize=8, render_mode=3)
    doc.save(path)
    return path


class Reader:
    """Stands in for Tesseract: page i reads ``text(i)``; ``broken`` pages fail."""

    def __init__(self, text):
        self.text, self.read, self.broken = text, [], set()
        self.error = subprocess.TimeoutExpired("tesseract", 1)

    def page(self, exe, tmp, lang, i):
        self.read.append(i)
        if i in self.broken:
            raise self.error
        with pymupdf.open() as doc:
            doc.new_page(width=300, height=400).insert_textbox((20, 20, 280, 380), self.text(i), fontsize=8,
                                                               render_mode=3)
            return doc.tobytes(), ""


@pytest.fixture
def reader(tmp_path, monkeypatch):
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    made = Reader(lambda i: f"{WORDS}. This is page {i + 1}, and 12.2f1 is played.")
    monkeypatch.setattr(textocr, "find_tesseract", lambda: Path("tesseract"))
    monkeypatch.setattr(textocr, "installed_languages", lambda exe: {"eng", "spa"})
    monkeypatch.setattr(textocr, "_tesseract_page", made.page)
    monkeypatch.setattr(textocr.os, "cpu_count", lambda: 4)
    monkeypatch.setattr(glyph_ocr, "load", lambda: None)
    return made


def _pages(copy):
    with pymupdf.open(copy) as doc:
        return [page.get_text() for page in doc], textocr.reading(doc)["paginas"]


# --- reading stopped and gone on with --------------------------------------------------------------------------------
def test_a_reading_that_was_stopped_goes_on_with_the_pages_that_are_left(tmp_path, reader):
    pdf, done = _scan(tmp_path / "a.pdf", 12), []
    whole = _pages(textocr.readable(_scan(tmp_path / "whole.pdf", 12), "en"))
    reader.read.clear()
    stop = textocr.searchable(pdf, "en", lambda n, t: done.append(n), lambda: len(done) >= 5)
    assert stop is None and done[-1] == 5
    assert textocr.pending(pdf) == 12  # still to be read, from the sixth on
    reader.read.clear()
    copy = textocr.readable(pdf, "en", on_progress=lambda n, t: done.append(n))
    assert sorted(reader.read) == list(range(5, 12)) and done[5] == 6
    assert _pages(copy) == whole
    assert {f.name for f in copy.parent.iterdir()} == {copies.ABOUT, "a.pdf"}  # the pages kept are gone


def test_it_goes_on_in_the_language_it_was_begun_in(tmp_path, reader, monkeypatch):
    pdf, done = _scan(tmp_path / "a.pdf", 6), []
    textocr.searchable(pdf, "es", lambda n, t: done.append(n), lambda: len(done) >= 2)
    monkeypatch.setattr(textocr, "survey", lambda *a: pytest.fail("asked again"))
    assert textocr.reading(pymupdf.open(textocr.readable(pdf)))["lingua"] == "spa"


def test_another_language_begins_anew_but_not_one_there_is_no_data_for(tmp_path, reader):
    pdf, done = _scan(tmp_path / "a.pdf", 6), []
    textocr.searchable(pdf, "ru", lambda n, t: done.append(n), lambda: len(done) >= 2)  # no data: read in English
    reader.read.clear()
    textocr.searchable(pdf, "ru", lambda n, t: done.append(n), lambda: len(done) >= 4)
    assert 0 not in reader.read  # gone on with, though Russian was asked for and English is what was read
    reader.read.clear()
    textocr.readable(pdf, "es")
    assert sorted(reader.read) == list(range(6))


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("tesseract", 1), MemoryError()])
def test_a_page_that_cannot_be_read_does_not_stop_the_others_and_can_be_tried_again(tmp_path, reader, error):
    pdf = _scan(tmp_path / "a.pdf", 4)
    reader.error = error
    reader.broken = {2}
    copy = textocr.readable(pdf, "en")
    assert textocr.unread(copy) == [2] and textocr.outdated(pdf, copy)
    assert [bool(t.strip()) for t in _pages(copy)[0]] == [True, True, False, True]
    reader.read.clear()
    assert textocr.readable(pdf, "en") == copy and reader.read == []  # not at every opening
    reader.broken = set()
    again = textocr.readable(pdf, "en", again=True)
    assert again == copy and reader.read == [2] and textocr.unread(copy) == []
    assert not textocr.outdated(pdf, copy)


def test_when_no_page_can_be_read_the_reason_is_told(tmp_path, reader):
    reader.broken = {0, 1}
    with pytest.raises(subprocess.TimeoutExpired):
        textocr.readable(_scan(tmp_path / "a.pdf", 2), "en")


def test_a_huge_page_is_drawn_at_a_lower_resolution():
    with pymupdf.open() as doc:
        doc.new_page(width=595, height=842)
        doc.new_page(width=14400, height=14400)
        book, poster = doc[0], doc[1]
        assert textocr._dpi(book) == textocr.DPI
        assert (200 * textocr._dpi(poster)) ** 2 <= textocr.MAX_PIXELS and textocr.board_regions(poster) == []


def test_a_russian_scan_is_told_by_how_surely_it_is_read(tmp_path, reader, monkeypatch):
    def page(exe, tmp, lang, i):
        sure, word = (92, "ферзь") if lang == "rus" else (51, "ep3b")
        return b"", "<div class='ocr_page'>" + f"<span class='ocrx_word' id='w' title='bbox 0 0 9 9; x_wconf {sure}'>" \
            + word + "</span></div>"

    monkeypatch.setattr(textocr, "_tesseract_page", page)
    monkeypatch.setattr(textocr, "detect_language", lambda text: "ru" if "ф" in text else "pt")
    with pymupdf.open(_scan(tmp_path / "a.pdf", 3)) as doc:
        assert textocr.survey("x", doc, [0, 1, 2], {"eng", "rus", "por"}).lang == "rus"
        assert textocr.survey("x", doc, [0, 1, 2], {"eng", "por"}).lang == "por"


# --- a translation and the copy it was made from ---------------------------------------------------------------------
def _translate(pdf, **k):
    return service.translate_pdf(pdf, "pt", service.Settings("x", "", "", 1, 0, ""), server_url="http://x", **k)


@pytest.fixture
def translated(tmp_path, reader, monkeypatch):
    """A scan translated by version 8, one of its texts corrected, and Ratica now at version 9, which reads better."""
    monkeypatch.setattr(service, "make_translator", lambda *a: lambda text, **k: text.replace("king", "rei"))
    monkeypatch.setattr(textocr, "VERSION", 8)
    pdf = _scan(tmp_path / "book.pdf", 2)
    assert _translate(pdf)["finished"]
    job = tmp_path / "book.pt.ratica"
    store = JobStore(job / "job.sqlite")
    block = next(i for i, (src, *_) in store.entries().items() if "page 1" in src)
    store.correct(block, "O rei anda, e joga-se 12.♗f1.")
    store.close()
    monkeypatch.setattr(textocr, "VERSION", 9)
    reader.text = lambda i: f"{WORDS}. This is page {i + 1}, and 12.♗f1 is played.".replace("♗", "B")
    reader.read.clear()
    return pdf, job


def _without_record(job):
    """The job and its copy as Ratica left them before the copy was recorded."""
    store = JobStore(job / "job.sqlite")
    store.db.execute("DELETE FROM job WHERE key = 'copy'")
    store.db.commit()
    store.close()
    for about in copies.folder().glob(f"*/{copies.ABOUT}"):
        about.unlink()


@pytest.mark.parametrize("recorded", [True, False])
def test_a_translation_goes_on_from_the_copy_it_was_made_from(translated, reader, recorded):
    pdf, job = translated
    if not recorded:
        _without_record(job)
    used = service.copy_used(pdf, pdf.parent, "pt")
    assert textocr.pending(pdf, used) == 0
    book = extract(textocr.readable(pdf, used=used))
    store = JobStore(job / "job.sqlite")
    assert store.is_complete(book) and len(store.reviewed()) == 1
    store.close()
    assert _translate(pdf)["finished"] and reader.read == []
    store = JobStore(job / "job.sqlite")
    assert len(store.reviewed()) == 1 and store.copy_used() == copies.key_of(book.source)
    store.close()


def test_read_again_the_corrections_are_offered_for_the_texts_in_their_place(translated, reader):
    pdf, job = translated
    old = copies.folder() / service.copy_used(pdf, pdf.parent, "pt")
    assert textocr.outdated(pdf, copies.copy_in(old))
    copy = textocr.readable(pdf, "en", again=True)
    service.read_anew(pdf, pdf.parent, "pt")
    assert sorted(reader.read) == [0, 1] and copy.parent != old and old.is_dir()  # until the book is translated
    assert service.copy_used(pdf, pdf.parent, "pt") == ""
    assert _translate(pdf)["finished"]
    assert not old.exists()  # no translation uses it now
    store = JobStore(job / "job.sqlite")
    assert store.reviewed() == set()
    rows = {r.block.page: r for r in rows_of(extract(copy), store)}
    assert rows[1].earlier == "O rei anda, e joga-se 12.♗f1." and rows[1].to_check and rows[2].earlier == ""
    store.close()


def test_a_copy_another_translation_uses_stays(translated, reader, monkeypatch):
    pdf, job = translated
    old = copies.folder() / service.copy_used(pdf, pdf.parent, "pt")
    other = job.with_name("book.es.ratica")
    other.mkdir()
    (other / "job.sqlite").write_bytes(b"")
    copies.use(old.name, pdf, other)
    textocr.readable(pdf, "en", again=True)
    service.read_anew(pdf, pdf.parent, "pt")
    _translate(pdf)
    assert copies.copy_in(old) is not None and copies.in_use(old)


def test_another_book_put_in_the_pdf_s_place_is_read(translated, reader):
    pdf, _ = translated
    _scan(pdf, 3)
    assert textocr.pending(pdf, service.copy_used(pdf, pdf.parent, "pt")) == 3


def test_an_old_job_opens_with_its_corrections(tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "job.sqlite")
    db.executescript("CREATE TABLE blocks (id TEXT PRIMARY KEY, hash TEXT NOT NULL, src TEXT NOT NULL, translatable "
                     "INTEGER NOT NULL, out TEXT, status TEXT NOT NULL DEFAULT 'pending');"
                     "INSERT INTO blocks VALUES ('b0', 'h', 'The move 12.2f1 wins at once.', 1, 'Ganha.', 'reviewed');")
    db.close()
    store = JobStore(tmp_path / "job.sqlite")
    assert store.copy_used() is None and store.reviewed() == {"b0"}
    store.load(Book("x", "t", [Block("b0", "paragraph", "The move 12.Bf1 wins at once.", 7)]))
    assert store.kept_corrections() == [("The move 12.2f1 wins at once.", "Ganha.", 0)]


@pytest.mark.parametrize("page, text, found", [
    (3, "The move 12.Bf1 wins at once.", "x"), (4, "The move 12.Bf1 wins at once.", ""),
    (3, "Another text altogether is here.", ""),
])
def test_an_earlier_correction_is_found_by_its_page_and_its_text(page, text, found):
    kept = [("The move 12.2f1 wins at once.", "x", 3)]
    assert earlier_correction(Block("b", "paragraph", text, page), kept) == found


def test_only_copies_no_translation_uses_are_counted_and_deleted(translated, tmp_path, reader):
    pdf, _ = translated
    other = textocr.readable(_scan(tmp_path / "other.pdf", 2), "en")
    unsaid = copies.folder() / "0123"  # a copy of before copies said who uses them
    unsaid.mkdir()
    (unsaid / "c.pdf").write_bytes(b"12345")
    assert copies.unused() == [other.parent] and copies.unused(but=other) == []
    assert service.copies_size() > 0
    service.remove_copies()
    assert not other.exists() and (unsaid / "c.pdf").exists() and service.copies_size() == 0
    assert textocr.pending(pdf, service.copy_used(pdf, pdf.parent, "pt")) == 0


def test_a_job_on_a_disk_that_is_not_there_still_uses_its_copy(tmp_path, reader):
    copy = textocr.readable(_scan(tmp_path / "a.pdf", 2), "en")
    about = copies.read_json(copy.parent / copies.ABOUT)
    away = next(f"{d}:\\books\\a.pt.ratica" for d in "QXYZ" if not Path(f"{d}:\\").exists()) if os.name == "nt" else None
    if away is None:
        pytest.skip("drives are Windows'")
    (copy.parent / copies.ABOUT).write_text(json.dumps({**about, "pdf": away[:-9] + ".pdf", "jobs": [away]}), encoding="utf-8")
    assert copies.in_use(copy.parent)


# --- a text layer with garbled moves ---------------------------------------------------------------------------------
GARBLED = (WORDS + ". The line 1.e4 c5 2.li)f3 d6 3..ib5+ .id7 4. .txd7+ 'ii'xd7 5.0-0 lllc6 6.c3 lllf6 is played on page "
           "{0}. ") * 3
READ = (WORDS + ". The line 1.e4 c5 2.Nf3 d6 3.Bb5+ Bd7 4.Bxd7+ Qxd7 5.0-0 Nc6 6.c3 Nf6 is played on page {0}. ") * 3


@pytest.fixture
def garbled(tmp_path, reader, monkeypatch):
    monkeypatch.setattr(glyph_ocr, "load", lambda: "model")
    monkeypatch.setattr(glyph_ocr, "family", lambda pages, model: "figurine")
    monkeypatch.setattr(glyph_ocr, "fix_figurines", lambda layer, hocr, gray, model, book: (layer, 0))
    reader.text = lambda i: READ.format(i + 1)
    return _scan(tmp_path / "g.pdf", 5, lambda i: GARBLED.format(i + 1))


def test_whole_moves_are_counted_in_figurines_and_in_the_language_s_letters():
    assert layers.piece_moves("1.Nf3 ♘f6 2.Nbd2 exd5 e4 Qxh7+ R1e2") == 5
    assert layers.piece_moves("1.Sf3 Nf6 2.Dxh7", "de") == 2
    assert layers.piece_moves("1.Sg1—f3 e7 - e5", "de") == 2
    assert layers.piece_moves("2.li)f3 .ib5+ 'ii'xd7 iLf1") == 0


def test_a_scan_with_garbled_moves_is_read_again_when_chosen(garbled, reader):
    before = garbled.read_bytes()
    assert reread.may_be_garbled(garbled, {1, 2, 3, 4, 5}) and textocr.pending(garbled) == 0
    assert textocr.readable(garbled) == garbled  # never by itself
    trial = reread.trial(garbled)
    assert trial.better and trial.before == 0 and trial.after >= 15 and trial.pages == 5 and trial.seconds >= 0
    reread.choose(garbled, True, trial)
    assert textocr.pending(garbled) == 5 and textocr.left_unread(garbled, garbled)
    copy = textocr.readable(garbled, "en", again=True)
    texts, boxes = _pages(copy)
    assert all("Nf3" in t and "li)f3" not in t for t in texts) and len(boxes) == 5
    assert garbled.read_bytes() == before
    assert textocr.readable(garbled) == copy and not reread.may_be_garbled(copy, {1, 2, 3, 4, 5})
    reread.choose(garbled, False)
    assert textocr.readable(garbled) == garbled and textocr.pending(garbled) == 0


def test_the_choice_outlives_a_new_version(garbled, monkeypatch):
    reread.choose(garbled, True)
    monkeypatch.setattr(textocr, "VERSION", textocr.VERSION + 1)
    assert reread.chosen(garbled) == copies.REREAD and textocr.pending(garbled) == 5


def test_a_book_used_as_it_is_is_translated_from_the_same_text(garbled, monkeypatch):
    monkeypatch.setattr(service, "make_translator", lambda *a: lambda text, **k: text)
    reread.choose(garbled, False)
    book = extract(textocr.readable(garbled))
    monkeypatch.setattr(service, "extract", lambda pdf: pytest.fail("read again"))
    assert _translate(garbled, book=book)["finished"] and book.source == str(garbled)
    assert service.copy_used(garbled, garbled.parent, "pt") == copies.THE_PDF


@pytest.mark.parametrize("family, text", [("letters", READ), ("figurine", GARBLED)])
def test_a_trial_that_reads_no_better_leaves_the_layer(garbled, reader, monkeypatch, family, text):
    monkeypatch.setattr(glyph_ocr, "family", lambda pages, model: family)
    reader.text = lambda i: text.format(i + 1)
    assert not reread.trial(garbled).better


def test_a_scan_with_whole_moves_is_not_offered(tmp_path, reader):
    good = _scan(tmp_path / "good.pdf", 4, lambda i: READ.format(i + 1))
    prose = _scan(tmp_path / "prose.pdf", 4, lambda i: (WORDS + ". ") * 8)
    assert not reread.may_be_garbled(good, {1, 2, 3, 4}) and not reread.may_be_garbled(prose, {1, 2, 3, 4})


def test_what_is_missing_to_read_again_is_told(garbled, monkeypatch):
    monkeypatch.setattr(textocr, "installed_languages", lambda exe: {"spa"})
    assert reread.trial(garbled, "en").missing == reread.LANGUAGE
    monkeypatch.setattr(glyph_ocr, "load", lambda: None)
    assert reread.trial(garbled).missing == reread.GLYPHS
    monkeypatch.setattr(textocr, "find_tesseract", lambda: None)
    assert reread.trial(garbled).missing == reread.TESSERACT


def test_a_page_whose_prose_a_new_reading_loses_keeps_its_layer(garbled, reader):
    reader.text = lambda i: "2.Nf3 d6 3.Bb5+ and nothing else" if i == 1 else READ.format(i + 1)
    reread.choose(garbled, True)
    texts, boxes = _pages(textocr.readable(garbled, "en", again=True))
    assert "li)f3" in texts[1] and "Bb5" not in texts[1] and "1" not in boxes and "Nf3" in texts[2]


def test_text_that_is_seen_is_not_taken_off(tmp_path, garbled):
    with pymupdf.open(garbled) as doc:
        doc[0].insert_text((100, 300), "A stamp in plain sight", fontsize=20)
        assert layers.layered_pages(doc) == [1, 2, 3, 4]
        seen = doc[0].get_pixmap().samples
        assert not layers.take_off(doc, 0)
        assert doc[0].get_pixmap().samples == seen and "stamp" in doc[0].get_text()
        assert layers.take_off(doc, 1) and not doc[1].get_text().strip() and doc[1].get_images()


def test_the_command_line_reads_again_only_what_is_worth_it(garbled, reader, fake_llama, capsys, tmp_path):
    from ratica.cli import main
    url, _ = fake_llama
    args = ["translate", str(garbled), "--source", "en", "--to", "tr", "--server-url", url, "--out", str(tmp_path / "o")]
    assert main(args) == 0 and reader.read == []
    assert main([*args, "--reread"]) == 0
    assert "the book is read again" in capsys.readouterr().err
    assert service.copy_used(garbled, tmp_path / "o", "tr").endswith("-r")
    reader.read.clear()
    assert main(args) == 0 and reader.read == []  # from the copy it has now
    assert main([*args, "--no-reread"]) == 0
    assert service.copy_used(garbled, tmp_path / "o", "tr") == copies.THE_PDF


# --- what a review found ---------------------------------------------------------------------------------------------
def test_no_reread_changes_nothing_for_a_scan_without_a_text_layer(translated, reader, fake_llama):
    from ratica.cli import main
    pdf, job = translated
    used = service.copy_used(pdf, pdf.parent, "pt")
    assert main(["translate", str(pdf), "--source", "en", "--to", "pt", "--server-url", fake_llama[0], "--no-reread"]) == 0
    assert reader.read == [] and service.copy_used(pdf, pdf.parent, "pt") == used
    store = JobStore(job / "job.sqlite")
    assert len(store.reviewed()) == 1
    store.close()


def test_a_book_moved_with_its_translation_keeps_its_copy(translated, tmp_path, reader):
    pdf, job = translated
    copy = copies.copy_in(copies.folder() / service.copy_used(pdf, pdf.parent, "pt"))
    new = tmp_path / "shelf"
    new.mkdir()
    job.rename(new / job.name)
    assert copies.unused() == [copy.parent]  # the translation alone is gone: it was deleted
    moved = pdf.rename(new / pdf.name)
    assert copies.unused() == []  # its book too: they were moved
    assert textocr.pending(moved, service.copy_used(moved, new, "pt")) == 0
    _scan(pdf, 2)  # another book at the old place
    assert copies.unused() == [] and copy.exists()


def test_another_source_language_leaves_the_copy_a_translation_uses(translated, reader, monkeypatch):
    pdf, job = translated
    monkeypatch.setattr(textocr, "VERSION", 8)
    used = copies.copy_in(copies.folder() / service.copy_used(pdf, pdf.parent, "pt"))
    spanish = textocr.readable(pdf, "es")
    assert textocr.reading(pymupdf.open(spanish))["lingua"] == "spa" and spanish != used
    assert textocr.reading(pymupdf.open(used))["lingua"] == "eng"
    reader.read.clear()
    assert textocr.readable(pdf, "es") == spanish and reader.read == [] and not textocr.outdated(pdf, spanish)


def test_reread_reads_the_pages_with_no_text_of_a_mixed_book(tmp_path, reader, garbled, fake_llama, monkeypatch):
    from ratica.cli import main
    monkeypatch.setattr(glyph_ocr, "family", lambda pages, model: "letters")
    mixed = tmp_path / "mixed.pdf"
    with pymupdf.open(garbled) as doc, pymupdf.open(_scan(tmp_path / "blank.pdf", 3)) as blank:
        doc.insert_pdf(blank)
        doc.save(mixed)
    args = ["translate", str(mixed), "--source", "en", "--to", "tr", "--server-url", fake_llama[0]]
    version = textocr.VERSION
    monkeypatch.setattr(textocr, "VERSION", version - 1)
    assert main(args) == 0
    monkeypatch.setattr(textocr, "VERSION", version)
    old = service.copy_used(mixed, tmp_path, "tr")
    assert main([*args, "--reread"]) == 0
    now = service.copy_used(mixed, tmp_path, "tr")
    assert now != old and not copies.is_reread(now)
    with pymupdf.open(copies.copy_in(copies.folder() / now)) as doc:
        assert textocr.reading(doc)["lidas"] == [5, 6, 7] and "li)f3" in doc[0].get_text()


def test_a_reading_that_was_paused_is_not_deleted_with_the_copies(tmp_path, reader):
    done = []
    textocr.searchable(_scan(tmp_path / "a.pdf", 6), "en", lambda n, t: done.append(n), lambda: len(done) >= 2)
    assert copies.unused() == []


@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_the_text_is_laid_where_it_is_printed_on_a_turned_page(tmp_path, reader, turn):
    """The page is stored turned and shown upright: Tesseract reads it as shown, 300 x 400 points."""
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=300 if turn % 180 == 0 else 400, height=400 if turn % 180 == 0 else 300)
        pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 60, 80), False)
        pix.set_rect(pix.irect, (240,))
        page.insert_image(page.rect, pixmap=pix, keep_proportion=False)
        page.set_rotation(turn)
    doc.save(tmp_path / "t.pdf")
    read = pymupdf.open("pdf", reader.page("x", "", "eng", 0)[0])[0].get_text("words")
    with pymupdf.open(textocr.readable(tmp_path / "t.pdf", "en")) as copy:
        page = copy[0]
        laid = page.get_text("words")
        assert [w[4] for w in laid] == [w[4] for w in read]
        for w, r in zip(laid, read):
            box = (pymupdf.Rect(w[:4]) * page.rotation_matrix).normalize()
            assert max(abs(a - b) for a, b in zip(box, r[:4])) < 1.5
