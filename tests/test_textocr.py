import numpy as np
import pymupdf
import pytest

from ratica import glyph_ocr, scanned, textocr
from ratica.docmodel import Block, Part
from ratica.extract import _continues, _even_sizes, _ocr_paragraphs, extract

FIRST = ["The knight is the only piece that jumps over the", "others. It moves two squares straight ahead and",
         "then one square to the side, and so it always", "lands on a square of the other colour."]
SECOND = ["A new paragraph starts here, indented, and it", "says more about the pieces and the board."]


def _board(page, x, y, size=160):
    sq = size / 8
    page.draw_rect(pymupdf.Rect(x, y, x + size, y + size), color=(0, 0, 0), width=1.5)
    for r in range(8):
        for c in range(8):
            if (r + c) % 2:
                page.draw_rect(pymupdf.Rect(x + c * sq, y + r * sq, x + (c + 1) * sq, y + (r + 1) * sq),
                               color=None, fill=(0.55, 0.55, 0.55))
    for c, letter in enumerate("RNBQKBNR"):  # pieces Tesseract would read as letters, were the board not hidden
        page.insert_text((x + c * sq + 5, y + sq - 5), letter, fontname="hebo", fontsize=14)


def _printed_page() -> pymupdf.Pixmap:
    """A book page with two paragraphs (the second indented) and a diagram, drawn as a scanner sees it."""
    printed = pymupdf.open()
    page = printed.new_page(width=595, height=842)
    y = 100
    for paragraph in (FIRST, SECOND):
        for i, line in enumerate(paragraph):
            page.insert_text((60 + (20 if i == 0 else 0), y), line, fontname="tiro", fontsize=12)
            y += 16
    _board(page, 60, 300)
    return page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)


def _scanned_book(tmp_path, pages=1, digital=0, name="scan.pdf"):
    """``pages`` scanned pages with no text layer, then ``digital`` pages of plain text."""
    picture = _printed_page()
    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page(width=595, height=842)
        page.insert_image(page.rect, pixmap=picture)
    for _ in range(digital):
        doc.new_page(width=595, height=842).insert_text((72, 100), "Plain text on a page.", fontname="helv")
    doc.save(tmp_path / name)
    return tmp_path / name


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def _tesseract_with(lang):
    exe = textocr.find_tesseract()
    if exe is None or lang not in textocr.installed_languages(exe):
        pytest.skip(f"Tesseract with its {lang} data is not installed")
    return exe


def test_only_a_book_of_scans_is_read(tmp_path):
    assert textocr.unread_pages(pymupdf.open(_scanned_book(tmp_path, 1))) == [0]  # a one-page scan
    assert textocr.unread_pages(pymupdf.open(_scanned_book(tmp_path, 3, digital=2, name="b.pdf"))) == [0, 1, 2]
    # A scanned cover on a digital book is no reason to read the book.
    assert textocr.unread_pages(pymupdf.open(_scanned_book(tmp_path, 1, digital=30, name="c.pdf"))) == []


def test_board_regions_find_the_board_and_not_the_prose(tmp_path):
    page = pymupdf.open(_scanned_book(tmp_path))[0]
    (board,) = textocr.board_regions(page)
    assert abs(board.x0 - 60) < 6 and abs(board.y0 - 300) < 6 and abs(board.width - 160) < 10


def test_the_diagrams_are_hidden_from_tesseract(tmp_path):
    page = pymupdf.open(_scanned_book(tmp_path))[0]
    textocr._page_image(page, textocr.board_regions(page), tmp_path / "page.png")
    seen = pymupdf.Pixmap(tmp_path / "page.png")
    scale = textocr.DPI / 72

    def ink(x0, y0, x1, y1):
        return sum(seen.pixel(int(x * scale), int(y * scale))[0] < 128
                   for x in range(x0, x1, 2) for y in range(y0, y1, 2))

    assert ink(60, 300, 220, 460) == 0  # the board: white
    assert ink(60, 85, 400, 190) > 50  # the prose: as printed


def _framed_board_page(tmp_path, prose_box=False, caption=False, tint=None, band=False, files_caption=False,
                       boxed=False):
    """A board as modern books print it: a thick frame, the dark squares lightly hatched, files and ranks
    printed beside it, and prose right under it; or a square box of prose, framed the same way. ``caption``:
    no files below, but the moves that led to it printed close under the frame; ``tint``: paper of that grey;
    ``band``: the files printed on a grey band joined to the frame, and the moves under it; ``files_caption``:
    the files, and the moves close under them; ``boxed``: the board in a tinted box on white paper."""
    printed = pymupdf.open()
    page = printed.new_page(width=595, height=842)
    if tint is not None:
        page.draw_rect(page.rect, color=None, fill=(tint, tint, tint))
    x, y, size = 200, 100, 192
    if boxed:
        page.draw_rect(pymupdf.Rect(x - 40, y - 40, x + size + 40, y + size + 40), color=None,
                       fill=(0.9, 0.9, 0.9))
    sq = size / 8
    page.draw_rect(pymupdf.Rect(x, y, x + size, y + size), color=(0, 0, 0), width=4)
    if prose_box:
        for i in range(12):
            page.insert_text((x + 10, y + 20 + 14 * i), "Words in a framed box.", fontname="tiro", fontsize=11)
    else:
        for r in range(8):
            for c in range(8):
                if (r + c) % 2:
                    x0, y0 = x + c * sq, y + r * sq
                    for k in range(1, 16):  # hatching: thin light diagonal lines over the whole square
                        t = k * sq / 8
                        page.draw_line((x0 + max(0, t - sq), y0 + min(t, sq)), (x0 + min(t, sq), y0 + max(0, t - sq)),
                                       color=(0.75, 0.75, 0.75), width=0.4)
        if band:
            page.draw_rect(pymupdf.Rect(x, y + size, x + size, y + size + 14), color=None, fill=(0.6, 0.6, 0.6))
        for k in range(8):
            if band:
                page.insert_text((x + (k + 0.35) * sq, y + size + 11), "ABCDEFGH"[k], fontname="helv", fontsize=9,
                                 color=(1, 1, 1))
            elif not caption:
                page.insert_text((x + (k + 0.35) * sq, y + size + 13), "abcdefgh"[k], fontname="helv", fontsize=9)
            page.insert_text((x - 12, y + (k + 0.65) * sq), "87654321"[k], fontname="helv", fontsize=9)
        if caption or band or files_caption:  # its letters spaced out, as some books print them
            for i, ch in enumerate("25...Axg2+ 26.Dxg2"):
                page.insert_text((x + 4 + 9 * i, y + size + (13 if caption else 26 if band else 24)), ch,
                                 fontname="hebo", fontsize=9)
    page.insert_text((60, y + size + 40), "The prose goes on right under the diagram.", fontname="tiro", fontsize=11)
    picture = page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, pixmap=picture)
    name = tmp_path / f"framed{int(prose_box)}{int(caption)}{tint}{int(band)}{int(files_caption)}{int(boxed)}.pdf"
    doc.save(name)
    return pymupdf.open(name)[0]


def test_a_framed_board_is_found_with_its_coordinates(tmp_path):
    (board,) = textocr.board_regions(_framed_board_page(tmp_path))
    assert board.x0 < 200 - 8 and board.y1 > 100 + 192 + 8  # the ranks on the left, the files below
    assert abs(board.x1 - 394) < 4 and abs(board.y0 - 98) < 4  # nothing printed on the other two sides
    assert board.y1 < 100 + 192 + 28  # the prose under it is not hidden


def test_a_caption_close_under_a_board_is_not_taken_for_its_coordinates(tmp_path):
    (board,) = textocr.board_regions(_framed_board_page(tmp_path, caption=True))
    assert board.x0 < 200 - 8  # the ranks are still the board's
    assert board.y1 < 100 + 192 + 5  # the moves under it are read


def test_coordinates_printed_on_a_band_under_the_frame_are_the_boards(tmp_path):
    (board,) = textocr.board_regions(_framed_board_page(tmp_path, band=True))
    assert board.y1 > 100 + 192 + 12  # the band and its letters are hidden
    assert board.y1 < 100 + 192 + 18  # the moves under it are read


def test_coordinates_end_where_a_blank_row_parts_them_from_a_caption(tmp_path):
    (board,) = textocr.board_regions(_framed_board_page(tmp_path, files_caption=True))
    assert 100 + 192 + 8 < board.y1 < 100 + 192 + 17


def test_coordinates_are_found_in_a_tinted_box(tmp_path):
    (board,) = textocr.board_regions(_framed_board_page(tmp_path, boxed=True))
    assert board.x0 < 200 - 8 and board.y1 > 100 + 192 + 8
    assert abs(board.x1 - 394) < 4 and abs(board.y0 - 98) < 4


def test_coordinates_are_found_on_tinted_paper_too(tmp_path):
    (board,) = textocr.board_regions(_framed_board_page(tmp_path, tint=0.92))
    assert board.x0 < 200 - 8 and board.y1 > 100 + 192 + 8
    assert board.y1 < 100 + 192 + 28 and abs(board.x1 - 394) < 4


def test_a_framed_box_of_prose_is_not_a_board(tmp_path):
    assert textocr.board_regions(_framed_board_page(tmp_path, prose_box=True)) == []


def _beside_a_board(marks, square=10):
    """The ink beside one side of a board of ``square``-wide squares: the frame's line, then ``marks`` (first and
    last column) two rows deep."""
    strip = np.zeros((8, 8 * square), bool)
    strip[0] = True
    for a, b in marks:
        strip[2:4, a:b] = True
    return strip


def test_coordinates_are_small_marks_one_to_a_file():
    files = [(10 * k + 4, 10 * k + 7) for k in range(8)]
    assert textocr._coordinate_margin(_beside_a_board(files), 10) == 5  # the frame, a blank row, the marks, 2 more
    assert textocr._coordinate_margin(_beside_a_board(files[:5]), 10) == 1  # too few files: only the frame
    assert textocr._coordinate_margin(_beside_a_board([*files, (12, 22)]), 10) == 1  # a word longer than a square
    specks = [(19, 21), (39, 41), (59, 61)]  # off the files' middles
    assert textocr._coordinate_margin(_beside_a_board(files + specks[:2]), 10) == 5
    assert textocr._coordinate_margin(_beside_a_board(files + specks), 10) == 1

def test_a_paragraph_goes_on_over_the_page_in_a_scan_though_ocr_sized_it_otherwise():
    def block(page, text, size):
        return Block(id=f"p{page}", kind="paragraph", text=text, page=page,
                     parts=[Part(page=page, rect=(50, 100, 300, 140), size=size)])

    end, rest = block(1, "a sentence that the page", 13.1), block(2, "breaks in two.", 12.4)
    assert _continues(end, rest, scans={1, 2})
    assert not _continues(end, rest)  # in a digital book a size apart is another style
    assert not _continues(end, block(2, "breaks in two.", 9.0), scans={1, 2})  # a footnote, say


def test_a_line_read_by_ocr_has_one_size():
    spans = [{"text": "1. ", "size": 6.9}, {"text": "DxPj?, ", "size": 9.4}, {"text": "AxD; ", "size": 10.3}]
    _even_sizes(spans)
    assert {s["size"] for s in spans} == {9.4}


def test_a_paragraph_ocr_wrote_in_one_block_ends_where_the_next_one_is_indented():
    def paragraph(n, text, lines):  # Tesseract's layer: a whole paragraph in one block, its first line indented
        boxes = [(50 if i else 65, 100 + 14 * (n + i), 300, 110 + 14 * (n + i)) for i in range(lines)]
        rect = (50, boxes[0][1], 300, boxes[-1][3])
        return Block(id=f"b{n}", kind="paragraph", text=text, page=1,
                     parts=[Part(page=1, rect=rect, size=10, lines=lines, indent=15, boxes=boxes)])

    first, second = paragraph(0, "One paragraph of prose.", 3), paragraph(3, "Then another one.", 2)
    assert [b.text for b in _ocr_paragraphs([first, second], {1})] == [first.text, second.text]
    first, second = paragraph(0, "One paragraph of prose", 3), paragraph(3, "going on.", 2)
    second.parts[0].boxes[0] = (50, *second.parts[0].boxes[0][1:])  # not indented: the same paragraph
    assert [b.text for b in _ocr_paragraphs([first, second], {1})] == ["One paragraph of prose going on."]


def test_without_tesseract_the_book_is_left_as_it_is(tmp_path, home, monkeypatch):
    monkeypatch.setattr(textocr, "find_tesseract", lambda: None)
    pdf = _scanned_book(tmp_path)
    assert textocr.pending(pdf) == 0
    assert textocr.readable(pdf) == pdf
    book = extract(pdf)
    assert any("install Tesseract" in w for w in book.warnings)


def test_a_digital_book_is_not_copied(tmp_path, home):
    pdf = _scanned_book(tmp_path, 0, digital=3)
    assert textocr.readable(pdf) == pdf
    assert not (home / "ocr").exists()


def test_a_scanned_book_is_read_and_translated_from_the_copy(tmp_path, home, monkeypatch):
    _tesseract_with("eng")
    monkeypatch.setattr(glyph_ocr, "load", lambda: None)  # whatever models this computer has
    pdf = _scanned_book(tmp_path, 2)
    assert textocr.pending(pdf) == 2
    seen = []
    copy = textocr.readable(pdf, on_progress=lambda d, t: seen.append((d, t)))
    assert copy != pdf and copy.name == pdf.name and copy.is_relative_to(home)
    assert seen[-1] == (2, 2)
    doc = pymupdf.open(copy)
    assert all(scanned.is_scanned(p) and scanned.has_text(p) for p in doc)
    assert textocr.reading(doc)["lingua"] == "eng"

    book = extract(copy)
    paragraphs = [b for b in book.blocks if b.translatable]
    assert len(paragraphs) == 4  # two per page: the indent starts the second
    for got, want in zip(paragraphs[:2], (FIRST, SECOND)):
        words = " ".join(want).split()
        assert sum(w in got.text.split() for w in words) >= 0.9 * len(words)
    images = [b for b in book.blocks if b.kind == "image"]
    assert len(images) == 2  # the diagram of each page, cut out of the picture, and no letters read in it
    assert any("Tesseract (eng)" in w and "put ChessVisionOFF's glyph model" in w for w in book.warnings)

    # Read once: the copy is used again, Tesseract or not.
    monkeypatch.setattr(textocr, "find_tesseract", lambda: None)
    assert textocr.pending(pdf) == 0
    assert textocr.readable(pdf) == copy


def test_the_language_is_told_from_the_pages(tmp_path, home):
    exe = _tesseract_with("eng")
    pdf = _scanned_book(tmp_path)
    doc = pymupdf.open(pdf)
    installed = textocr.installed_languages(exe)
    assert textocr.survey(exe, doc, [0], installed).lang == "eng"
    assert textocr.survey(exe, doc, [0], installed, source="en").lang == "eng"
    assert textocr.survey(exe, doc, [0], {"eng"}, source="es").lang == "eng"  # no Spanish data: English


def test_what_the_pieces_are_printed_with_is_told_from_the_pages(tmp_path, home, monkeypatch):
    exe = _tesseract_with("eng")
    doc = pymupdf.open(_scanned_book(tmp_path, 2))
    seen = []
    monkeypatch.setattr(glyph_ocr, "family", lambda pages, model: seen.append((len(pages), model)) or "letters")
    told = textocr.survey(exe, doc, [0, 1], {"eng"}, "en", glyphs="model")
    assert told == ("letters", "eng") and seen == [(2, "model")]
    assert textocr.survey(exe, doc, [0, 1], {"eng"}, "en") == ("", "eng")  # no model to see them with


def test_another_source_language_reads_the_pages_again(tmp_path, home):
    _tesseract_with("spa")
    pdf = _scanned_book(tmp_path)
    copy = textocr.readable(pdf, "en")
    assert textocr.reading(pymupdf.open(copy))["lingua"] == "eng"
    assert textocr.readable(pdf, "auto") == copy
    copy = textocr.readable(pdf, "es")
    assert textocr.reading(pymupdf.open(copy))["lingua"] == "spa"


def test_a_source_language_tesseract_has_no_data_for_does_not_read_the_pages_again(tmp_path, home, monkeypatch):
    """Tesseract reads a language it has no data for in English: every opening read the whole book again, the same
    way, because the copy was in English and not in the language asked for."""
    exe = _tesseract_with("eng")
    without_spanish = textocr.installed_languages(exe) - {"spa"}
    monkeypatch.setattr(textocr, "installed_languages", lambda exe: without_spanish)
    pdf = _scanned_book(tmp_path)
    copy = textocr.readable(pdf, "es")
    assert textocr.reading(pymupdf.open(copy))["lingua"] == "eng"
    read = []
    monkeypatch.setattr(textocr, "searchable", lambda *a, **k: read.append(a))
    assert textocr.readable(pdf, "es") == copy
    assert read == []


def test_the_cli_reads_a_scan_and_translates_it(tmp_path, home, fake_llama, capsys):
    from ratica.cli import main
    _tesseract_with("eng")
    url, seen = fake_llama
    pdf = _scanned_book(tmp_path, 2)
    out = tmp_path / "out"
    assert main(["translate", str(pdf), "--to", "tr", "--server-url", url, "--out", str(out)]) == 0
    err = capsys.readouterr().err
    assert "Reading 2 scanned pages with Tesseract" in err and "Tesseract (eng)" in err
    assert (out / "scan.tr.epub").exists() and (out / "scan.tr.pdf").exists()  # named after the scan, not the copy
    asked = " ".join(m["content"] for _, body in seen for m in body["messages"])
    assert "knight" in asked and "RNBQKBNR" not in asked


def test_no_ocr_leaves_the_scan_unread(tmp_path, home, fake_llama, capsys):
    from ratica.cli import main
    url, _ = fake_llama
    pdf = _scanned_book(tmp_path, 2)
    assert main(["translate", str(pdf), "--to", "tr", "--server-url", url, "--no-ocr"]) == 2
    assert "no text to translate" in capsys.readouterr().err
    assert not (home / "ocr").exists()


def test_with_the_glyph_model_the_words_tesseract_read_are_put_right(tmp_path, home, monkeypatch):
    _tesseract_with("eng")
    seen = []

    monkeypatch.setattr(glyph_ocr, "family", lambda pages, model: "figurine")

    def fix(layer, hocr, gray, model, book):  # stands in for the network: "knight" is the word it reads otherwise
        seen.append((model, "knight" in hocr, gray.shape, book))
        old, new = ("knight ".encode("utf-16-be").hex().upper().encode(),
                    "KNIGHT ".encode("utf-16-be").hex().upper().encode())
        with pymupdf.open("pdf", layer) as doc:  # Tesseract's page stream is compressed
            (xref,) = doc[0].get_contents()
            stream = doc.xref_stream(xref)
            doc.update_stream(xref, stream.replace(old, new))
            return doc.tobytes(), stream.count(old)

    monkeypatch.setattr(glyph_ocr, "load", lambda: "model")
    monkeypatch.setattr(glyph_ocr, "fix_figurines", fix)
    copy = textocr.readable(_scanned_book(tmp_path))
    assert seen == [("model", True, (3509, 2480), ("figurine", "eng"))]  # the page Tesseract read, at its 300 dpi
    book = extract(copy)
    assert "KNIGHT" in " ".join(b.text for b in book.blocks)
    assert any("figurines were read again with ChessVisionOFF's glyph model" in w for w in book.warnings)
    info = textocr.reading(pymupdf.open(copy))
    assert info["glifos"] and info["figurinhas"] == 1 and info["familia"] == "figurine"


def test_a_glyph_model_put_in_later_reads_the_book_again(tmp_path, home):
    pdf = _scanned_book(tmp_path)
    before = textocr.cache_path(pdf)
    model, meta = glyph_ocr.model_paths()
    model.parent.mkdir(parents=True)
    model.write_bytes(b"weights")
    meta.write_text("{}", encoding="utf-8")
    assert textocr.cache_path(pdf) != before


def test_a_scanned_cover_keeps_the_original_layout_of_a_digital_book(tmp_path):
    # The cover is a picture with no text: nothing on it is rewritten, so the pages keep their layout.
    book = extract(_scanned_book(tmp_path, 1, digital=30, name="c.pdf"))
    assert book.scanned_pages == {1} and any(b.translatable for b in book.blocks)
    assert not book.scanned


def test_a_tesseract_without_language_data_reads_nothing(tmp_path, home, monkeypatch):
    monkeypatch.setattr(textocr, "installed_languages", lambda exe: set())
    assert textocr.searchable(_scanned_book(tmp_path), exe="tesseract") is None


def test_reading_the_pages_stops_when_asked(tmp_path, home, monkeypatch):
    monkeypatch.setattr(textocr, "installed_languages", lambda exe: {"eng"})
    monkeypatch.setattr(glyph_ocr, "load", lambda: None)
    assert textocr.searchable(_scanned_book(tmp_path, 2), "en", should_stop=lambda: True, exe="tesseract") is None
    assert not (home / "ocr").exists()


@pytest.mark.parametrize("why", ["stopped", "nothing to read"])
def test_the_pdf_is_closed_when_no_copy_of_it_is_written(tmp_path, home, monkeypatch, why):
    """Left open, Windows would not let the user move or delete the book."""
    monkeypatch.setattr(textocr, "installed_languages", lambda exe: {"eng"})
    monkeypatch.setattr(glyph_ocr, "load", lambda: None)
    if why == "nothing to read":
        monkeypatch.setattr(textocr, "unread_pages", lambda doc: [])
    opened, real = [], pymupdf.open
    monkeypatch.setattr(textocr.pymupdf, "open", lambda *a: opened.append(real(*a)) or opened[-1])
    pdf = _scanned_book(tmp_path, 2)
    opened.clear()
    assert textocr.searchable(pdf, "en", should_stop=lambda: True, exe="tesseract") is None
    assert [doc.is_closed for doc in opened] == [True]


def test_a_scan_that_carries_an_old_reading_gets_the_new_one(tmp_path, home, monkeypatch):
    _tesseract_with("eng")
    monkeypatch.setattr(glyph_ocr, "load", lambda: None)
    doc = pymupdf.open(_scanned_book(tmp_path))
    doc.embfile_add(scanned.RATICA_DIAGRAMS, b'{"lingua": "spa", "lidas": []}')
    doc.save(tmp_path / "old.pdf")
    copy = pymupdf.open(textocr.searchable(tmp_path / "old.pdf", "en"))
    assert copy.embfile_names() == [scanned.RATICA_DIAGRAMS]
    assert textocr.reading(copy)["lingua"] == "eng" and textocr.reading(copy)["lidas"] == [0]


def test_tesseract_is_looked_for_as_named_then_on_the_path_then_where_its_installer_puts_it(tmp_path, monkeypatch):
    named, installed = tmp_path / "mine.exe", tmp_path / "Programs" / "Tesseract-OCR" / "tesseract.exe"
    installed.parent.mkdir(parents=True)
    named.write_bytes(b""), installed.write_bytes(b"")
    for name in ("RATICA_TESSERACT", "TESSERACT_CMD", "ProgramFiles", "ProgramFiles(x86)"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(textocr.shutil, "which", lambda name: None)
    assert textocr.find_tesseract() == installed
    monkeypatch.setattr(textocr.shutil, "which", lambda name: str(tmp_path / "on-path" / "tesseract"))
    assert textocr.find_tesseract() == tmp_path / "on-path" / "tesseract"
    monkeypatch.setenv("TESSERACT_CMD", str(tmp_path / "missing.exe"))  # not there: not taken
    assert textocr.find_tesseract() == tmp_path / "on-path" / "tesseract"
    monkeypatch.setenv("TESSERACT_CMD", str(named))
    assert textocr.find_tesseract() == named
    monkeypatch.setattr(textocr.shutil, "which", lambda name: None)
    monkeypatch.delenv("TESSERACT_CMD")
    installed.unlink()
    assert textocr.find_tesseract() is None


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_the_diagrams_of_a_turned_page_are_hidden_where_they_are(tmp_path, turn):
    """The boxes were turned twice: the diagram was cut from another part of the page."""
    straight = _printed_page()
    picture = pymupdf.open("pdf", pymupdf.open("png", straight.tobytes("png")).convert_to_pdf())
    doc = pymupdf.open()
    size = (595, 842) if turn == 180 else (842, 595)
    page = doc.new_page(width=size[0], height=size[1])
    page.show_pdf_page(page.rect, picture, rotate=turn)  # stored turned, as the scanner left it
    page.set_rotation(turn)  # and shown upright
    upright = pymupdf.open(_scanned_book(tmp_path))[0]
    for p, name in ((upright, "a.png"), (page, "b.png")):
        textocr._page_image(p, textocr.board_regions(p), tmp_path / name)
    (box,), (turned,) = textocr.board_regions(upright), textocr.board_regions(page)
    assert max(abs(p - q) for p, q in zip(box, turned)) < 3
    a, b = (textocr._png_gray(tmp_path / n) for n in ("a.png", "b.png"))
    assert a.shape == b.shape and (abs(a.astype(int) - b.astype(int)) > 128).mean() < 0.005


def test_reading_the_pages_stops_while_tesseract_reads(tmp_path, home, monkeypatch):
    """Asked to stop after the pages were drawn, it went on until the last of them was read."""
    import time
    read = []

    def slow(exe, tmp, lang, i):
        time.sleep(0.05)
        read.append(i)
        return pymupdf.open("png", pymupdf.Pixmap(pymupdf.csGRAY, (0, 0, 9, 9)).tobytes()).convert_to_pdf(), ""
    monkeypatch.setattr(textocr, "installed_languages", lambda exe: {"eng"})
    monkeypatch.setattr(textocr, "_tesseract_page", slow)
    monkeypatch.setattr(textocr, "board_regions", lambda page: [])
    monkeypatch.setattr(textocr, "_page_image", lambda page, boards, path: None)  # drawn at once, read slowly
    monkeypatch.setattr(textocr.os, "cpu_count", lambda: 2)
    monkeypatch.setattr(glyph_ocr, "load", lambda: None)
    pages, done = 12, []
    out = textocr.searchable(_scanned_book(tmp_path, pages), "en", exe="tesseract",
                             on_progress=lambda n, total: done.append(n), should_stop=lambda: bool(done))
    assert out is None and len(done) == 1 and len(read) < pages
