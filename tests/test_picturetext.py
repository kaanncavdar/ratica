"""Titles drawn as pictures: read with Tesseract, translated, and written back over the picture in place."""
import numpy as np
import pymupdf
import pytest

from ratica import picturetext, render, textocr
from ratica.docmodel import Block, Book, Part
from ratica.extract import extract
from ratica.layout import write_layout_pdf
from ratica.queue import JobStore, translate_book

needs_tesseract = pytest.mark.skipif(textocr.find_tesseract() is None, reason="Tesseract is not installed")
BODY = ("The next four chapters in this book are all grouped into a family of topics. What all these chapters "
        "have in common is that the material imbalances can be categorized as fair trades.")


def _title_picture(busy: bool = False, rule_at: float = 115) -> bytes:
    """A chapter title page drawn as one picture: two lines of big bold letters, a rule between them, and a
    drawing below. ``busy``: the second line stands on a checkered pattern."""
    art = pymupdf.open()
    page = art.new_page(width=550, height=500)
    page.insert_text((60, 90), "Chapter 2", fontname="tibo", fontsize=48)
    page.draw_line((60, rule_at), (300, rule_at), width=1.5)
    if busy:
        for i in range(0, 550, 14):
            page.draw_rect(pymupdf.Rect(i, 140, i + 7, 200), color=None, fill=(0.4, 0.4, 0.4))
    page.insert_text((60, 185), "Bishop against Knight", fontname="tibo", fontsize=44)
    for i in range(8):  # the drawing
        page.draw_rect(pymupdf.Rect(100 + 40 * i, 260 + 20 * (i % 2), 130 + 40 * i, 460), color=None, fill=(0, 0, 0))
    return page.get_pixmap(dpi=200).tobytes("png")


def _book(tmp_path, busy=False, rule_at=115):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_image(pymupdf.Rect(30, 40, 580, 540), stream=_title_picture(busy, rule_at))
    page.insert_textbox(pymupdf.Rect(72, 600, 540, 700), BODY, fontname="tiro", fontsize=11)
    path = tmp_path / "book.pdf"
    doc.save(path)
    return path


@needs_tesseract
def test_a_title_drawn_as_a_picture_is_read_line_by_line(tmp_path, monkeypatch):
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    book = extract(_book(tmp_path))
    found = [b for b in book.blocks if b.kind == "picture"]
    assert [b.text for b in found] == ["Chapter 2", "Bishop against Knight"]
    part = found[1].parts[0]
    assert part.fill == 0xFFFFFF and part.color < 0x202020
    assert 40 < part.size < 60  # 44 pt letters, drawn at 550/550 scale
    # it may grow over the plain background to its right, not over the picture's edge
    assert part.room[0] <= part.rect[0] and part.rect[2] < part.room[2] <= 581
    assert not book.scanned  # a picture title does not make the book a scan
    assert [b.kind for b in book.blocks].index("picture") < [b.kind for b in book.blocks].index("paragraph")


def test_a_cover_whose_title_is_read_is_not_said_to_be_a_scan(tmp_path, monkeypatch):
    """The cover of "50 Mistakes" is a picture over the whole page: with its title read, the book, kept in its layout,
    was said to be typeset anew."""
    doc = pymupdf.open()
    cover = doc.new_page(width=612, height=792)
    cover.insert_image(cover.rect, stream=_title_picture(), keep_proportion=False)
    doc.new_page(width=612, height=792).insert_textbox(pymupdf.Rect(72, 100, 540, 300), BODY, fontname="tiro", fontsize=11)
    doc.save(tmp_path / "book.pdf")
    title = Block("t", "picture", "Bishop against Knight", 1)
    monkeypatch.setattr(picturetext, "find", lambda doc, blocks: [title, *blocks])
    book = extract(tmp_path / "book.pdf")
    assert book.scanned_pages == {1} and title in book.blocks
    assert not book.scanned
    assert not [w for w in book.warnings if "scan" in w]


@needs_tesseract
def test_a_picture_tesseract_failed_to_read_is_read_again_next_time(tmp_path, monkeypatch):
    """Tesseract stopped with an error on a picture (out of memory, say): the picture was kept as one with no text
    in it, and never read again."""
    import subprocess
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    real = subprocess.run

    def failing(args, **k):  # only the reading of the picture fails
        if "tsv" in args:
            return subprocess.CompletedProcess(args, 1, b"", b"Error: out of memory")
        return real(args, **k)

    monkeypatch.setattr(picturetext.subprocess, "run", failing)
    assert not [b for b in extract(_book(tmp_path)).blocks if b.kind == "picture"]
    monkeypatch.setattr(picturetext.subprocess, "run", real)
    assert [b.text for b in extract(_book(tmp_path)).blocks if b.kind == "picture"] == ["Chapter 2",
                                                                                         "Bishop against Knight"]


@needs_tesseract
def test_words_on_a_busy_background_are_left_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    texts = [b.text for b in extract(_book(tmp_path, busy=True)).blocks if b.kind == "picture"]
    assert texts == ["Chapter 2"]  # no patch could hide the second line


def test_reading_pictures_can_be_turned_off(tmp_path):
    assert not any(b.kind == "picture" for b in extract(_book(tmp_path), picture_text=False).blocks)


@needs_tesseract
def test_the_translation_is_written_over_the_picture(tmp_path, monkeypatch):
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    book = extract(_book(tmp_path))
    translations = {b.id: {"Chapter 2": "Capítulo 2", "Bishop against Knight": "Bispo contra Cavalo"}.get(b.text, b.text)
                    for b in book.blocks if b.translatable}
    unplaced = {}
    out = write_layout_pdf(book, translations, tmp_path / "book.pt.pdf", unplaced)
    assert not unplaced
    page = pymupdf.open(out)[0]
    text = " ".join(page.get_text().split())
    assert "Capítulo 2" in text and "Bispo contra Cavalo" in text
    # The English words are gone from the picture: Tesseract reads only the translation there.
    pix = page.get_pixmap(dpi=200, clip=pymupdf.Rect(30, 40, 580, 300))
    png = tmp_path / "out.png"
    pix.save(png)
    read = " ".join(" ".join(line.words) for line in picturetext._read(textocr.find_tesseract(), png, "eng"))
    assert "Chapter" not in read and "Knight" not in read and "Cavalo" in read


def test_a_picture_title_is_only_in_the_page_layout():
    block = Block("t1", "picture", "Chapter 2", 1, parts=[Part(1, (0, 0, 10, 10), fill=0xFFFFFF, room=(0, 0, 50, 10))])
    # its page is a picture over the whole page, as a scan is; the text of the book is on another
    book = Book("x.pdf", "x", [block, Block("b1", "paragraph", "Text.", 2)], scanned_pages={1})
    assert block.translatable
    assert [b.id for b in render._reflowable(book)] == ["b1"]
    assert not book.scanned


def test_a_picture_title_goes_without_the_page_as_context(tmp_path):
    """Told a label must fit a small space, the model shortens "Chapter 1" to "Cap. 1"; a picture title has
    room."""
    seen = {}

    def translate(text, context=None):
        seen[text] = context
        return text.upper()
    translate.accepts_context = True
    blocks = [Block("t0", "picture", "Chapter 1", 1, parts=[Part(1, (0, 0, 10, 10), size=40, fill=0xFFFFFF,
                                                                  room=(0, 0, 50, 10))]),
              Block("b1", "paragraph", BODY, 1, parts=[Part(1, (0, 20, 10, 30), size=11)]),
              Block("b2", "heading", "Preliminaries", 1, parts=[Part(1, (0, 40, 10, 50), size=20)])]
    translate_book(Book("x.pdf", "x", blocks), JobStore(tmp_path / "job.sqlite"), translate)
    assert seen["Chapter 1"] is None and seen["Preliminaries"] is not None


@needs_tesseract
def test_a_rule_close_under_a_title_is_not_covered(tmp_path, monkeypatch):
    """A thin rule is a fraction of a percent of the margin around the words: the patch stops short of it."""
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    book = extract(_book(tmp_path, rule_at=104))
    translations = {b.id: {"Chapter 2": "Capítulo 2"}.get(b.text, b.text) for b in book.blocks if b.translatable}
    assert "Chapter 2" in [b.text for b in book.blocks if b.kind == "picture"]
    page = pymupdf.open(write_layout_pdf(book, translations, tmp_path / "book.pt.pdf"))[0]
    # the rule runs from x 90 to 330 on the page, at y 144; the translation ends well before 330
    pix = page.get_pixmap(dpi=144, clip=pymupdf.Rect(300, 141, 320, 147), colorspace=pymupdf.csGRAY)
    assert min(pix.samples) < 100  # still drawn


@needs_tesseract
def test_the_pages_own_text_over_a_picture_is_not_read_again(tmp_path, monkeypatch):
    """It is a block of the page already: read from the picture too, it was translated and written twice."""
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_image(pymupdf.Rect(30, 40, 580, 540), stream=_title_picture())
    page.insert_text((90, 520), "Printed over the picture", fontname="tibo", fontsize=20)
    page.insert_textbox(pymupdf.Rect(72, 600, 540, 700), BODY, fontname="tiro", fontsize=11)
    doc.save(tmp_path / "book.pdf")
    book = extract(tmp_path / "book.pdf")
    assert [b.text for b in book.blocks if b.kind == "picture"] == ["Chapter 2", "Bishop against Knight"]
    assert sum("Printed over" in b.text for b in book.blocks) == 1


def test_pictures_are_rendered_one_at_a_time_while_tesseract_reads_in_parallel(tmp_path, monkeypatch):
    """PyMuPDF is not thread-safe: rendering pictures of one document on several threads crashed a 2170-page book
    (0xC0000005 in get_pixmap). Only Tesseract, a process of its own, runs in parallel."""
    import threading
    import time
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    doc = pymupdf.open()
    for i in range(6):  # pictures that differ: an identical one would be read from the cache
        doc.new_page(width=612, height=792).insert_image(pymupdf.Rect(30, 40, 580, 540),
                                                         stream=_title_picture(rule_at=110 + 3 * i))
    doc.save(tmp_path / "many.pdf")
    doc = pymupdf.open(tmp_path / "many.pdf")
    busy = {"pdf": 0, "ocr": 0}
    most = {"pdf": 0, "ocr": 0}
    guard, together = threading.Lock(), threading.Barrier(2)  # a reading waits for another one to run beside it

    def counted(kind, f):
        def g(*a, **k):
            with guard:
                busy[kind] += 1
                most[kind] = max(most[kind], busy[kind])
            try:
                if kind == "ocr":
                    together.wait(timeout=20)
                    return []
                time.sleep(0.02)
                return f(*a, **k)
            finally:
                with guard:
                    busy[kind] -= 1
        return g
    monkeypatch.setattr(pymupdf.Page, "get_pixmap", counted("pdf", pymupdf.Page.get_pixmap))
    monkeypatch.setattr(picturetext, "_read", counted("ocr", None))
    monkeypatch.setattr(textocr, "find_tesseract", lambda: "tesseract")
    monkeypatch.setattr(textocr, "installed_languages", lambda exe: {"eng"})
    picturetext.find(doc, [], source="en")
    assert most["pdf"] == 1
    assert most["ocr"] > 1


def test_without_tesseract_the_blocks_are_as_they_were(tmp_path, monkeypatch):
    monkeypatch.setattr(textocr, "find_tesseract", lambda: None)
    blocks = [Block("b1", "paragraph", BODY, 1)]
    assert picturetext.find(pymupdf.open(_book(tmp_path)), blocks) == blocks


def _one_line_title(at_edge=False, rule=False):
    """A picture's pixels with one line of words, drawn as a block of ink, and the line as Tesseract boxed it."""
    rgb = np.full((200, 400, 3), 255, np.uint8)
    x0 = 0 if at_edge else 50
    rgb[62:98, x0 + 2:348] = 0
    if rule:
        rgb[101, 40:360] = 0  # a rule just under the words
    return rgb, picturetext.Line(["Bishop", "against", "Knight"], (x0, 60, 350, 100), 90.0, (1, 1))


@pytest.mark.parametrize("at_edge, rule, written", [(False, False, True), (True, False, False), (False, True, False)])
def test_words_are_written_over_only_with_a_clean_plain_margin_around_them(at_edge, rule, written):
    """Words touching the picture's edge may go on beyond it; a rule just under them would be covered."""
    rgb, line = _one_line_title(at_edge, rule)
    found = picturetext._paragraphs([line], rgb, pymupdf.Rect(0, 0, 96, 48), 1, True, True)
    assert [text for text, _ in found] == (["Bishop against Knight"] if written else [])


def test_a_reading_left_half_written_is_read_again(tmp_path, monkeypatch):
    """Ratica closed while it saved a reading: every later translation of the book stopped with an error."""
    import threading
    reader = picturetext._PictureReader(None, "tesseract", "eng", True, True, threading.Lock())
    line = picturetext.Line([], (0, 0, 9, 9), 90.0, (1, 1, 1))
    monkeypatch.setattr(picturetext, "_read", lambda exe, png, lang: [line])
    cached = tmp_path / "ocr" / "x.json"
    cached.parent.mkdir()
    cached.write_text('[{"words": [', encoding="utf-8")
    assert reader._lines(cached, b"") == [line]
    monkeypatch.setattr(picturetext, "_read", lambda *a: pytest.fail("read again"))
    assert reader._lines(cached, b"") == [line]  # whole now
    assert [p.name for p in cached.parent.iterdir()] == ["x.json"]
