import re
import zipfile

import pymupdf
import pytest
from conftest import font_copies, png_bytes

from ratica import render
from ratica.docmodel import Block, Book
from ratica.render import write_epub, write_pdf

BOOK = Book(source="x.pdf", title="Hash Tables", blocks=[
    Block("b0", "heading", "Chapter 1: Hash Tables", 1, level=1),
    Block("b1", "paragraph", "Hash tables store pairs.", 1),
    Block("b2", "code", "table = {}\ntable['a'] = 1", 1),
    Block("b3", "heading", "Chapter 2: Trees", 2, level=1),
    Block("b4", "paragraph", "Trees are hierarchical.", 2),
])
TR = {"b0": "Bölüm 1: Hash Tabloları", "b1": "Hash tabloları çiftleri saklar. Işık, ğ, İ.",
      "b2": "table = {}\ntable['a'] = 1", "b3": "Bölüm 2: Ağaçlar", "b4": "Ağaçlar hiyerarşiktir."}


def test_pdf_contains_translated_text_with_turkish_letters(tmp_path):
    out = write_pdf(BOOK, TR, tmp_path / "out.pdf", lang="tr")
    text = "".join(p.get_text() for p in pymupdf.open(out))
    assert "Hash tabloları çiftleri saklar. Işık, ğ, İ." in " ".join(text.split())
    assert "Ağaçlar hiyerarşiktir." in text


def test_pdf_keeps_code_in_a_monospaced_font(tmp_path):
    out = write_pdf(BOOK, TR, tmp_path / "out.pdf", lang="tr")
    spans = [s for p in pymupdf.open(out) for b in p.get_text("dict")["blocks"] if b["type"] == 0
             for l in b["lines"] for s in l["spans"]]
    code = [s for s in spans if "table['a']" in s["text"]]
    assert code and code[0]["flags"] & 8 or "mono" in code[0]["font"].lower()


def test_long_code_lines_wrap_inside_the_page(tmp_path):
    long = Block("c", "code", "print(" + ", ".join(f"value_{i}" for i in range(40)) + ")", 1)
    book = Book(source="x.pdf", title="t", blocks=[long])
    doc = pymupdf.open(write_pdf(book, {}, tmp_path / "out.pdf", lang="en"))
    page = doc[0]
    right = max(s["bbox"][2] for b in page.get_text("dict")["blocks"] if b["type"] == 0
                for l in b["lines"] for s in l["spans"])
    assert right <= page.rect.width - 40
    assert "value_39" in page.get_text()


IMG_BOOK = Book(source="x.pdf", title="t", blocks=[
    Block("b0", "paragraph", "Before.", 1),
    Block("b1", "image", "", 1, image=png_bytes(), image_ext="png", width=240),
    Block("b2", "paragraph", "After.", 1),
])


def test_pdf_includes_images(tmp_path):
    doc = pymupdf.open(write_pdf(IMG_BOOK, {}, tmp_path / "out.pdf", lang="en"))
    assert doc[0].get_images()


def test_epub_includes_images(tmp_path):
    out = write_epub(IMG_BOOK, {}, tmp_path / "out.epub", lang="en")
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        html = "".join(z.read(n).decode() for n in names if n.endswith(".xhtml") and "chap" in n)
    pictures = [n.rsplit("/", 1)[1] for n in names if "/images/" in n]
    assert len(pictures) == 1 and f'src="images/{pictures[0]}"' in html


ITEM_BOOK = Book(source="x.pdf", title="t", blocks=[
    Block("b0", "item", "three", 1, marker="a."), Block("b1", "item", "four", 1, marker="•")])


def test_list_items_keep_their_markers(tmp_path):
    tr = {"b0": "üç", "b1": "dört"}
    text = pymupdf.open(write_pdf(ITEM_BOOK, tr, tmp_path / "o.pdf", lang="tr"))[0].get_text()
    assert "a. üç" in " ".join(text.split())
    assert "• dört" in " ".join(text.split())
    with zipfile.ZipFile(write_epub(ITEM_BOOK, tr, tmp_path / "o.epub", lang="tr")) as z:
        html = "".join(z.read(n).decode() for n in z.namelist() if "chap" in n)
    assert "a. üç" in html


def test_running_headers_and_figure_labels_are_not_in_reflowed_output(tmp_path):
    book = Book(source="x.pdf", title="t", blocks=[
        Block("b0", "header", "1.1 Background 9", 1), Block("b1", "figure", "axis label", 1),
        Block("b2", "paragraph", "Body.", 1)])
    text = pymupdf.open(write_pdf(book, {}, tmp_path / "o.pdf", lang="en"))[0].get_text()
    assert "Background 9" not in text and "axis label" not in text and "Body." in text
    with zipfile.ZipFile(write_epub(book, {}, tmp_path / "o.epub", lang="en")) as z:
        html = "".join(z.read(n).decode() for n in z.namelist() if "chap" in n)
    assert "Background 9" not in html and "axis label" not in html


def test_pdf_has_a_bookmark_per_chapter(tmp_path):
    out = write_pdf(BOOK, TR, tmp_path / "out.pdf", lang="tr")
    assert [t[1] for t in pymupdf.open(out).get_toc()] == ["Bölüm 1: Hash Tabloları", "Bölüm 2: Ağaçlar"]


def test_epub_has_one_chapter_per_top_heading(tmp_path):
    out = write_epub(BOOK, TR, tmp_path / "out.epub", lang="tr")
    with zipfile.ZipFile(out) as z:
        chapters = [n for n in z.namelist() if n.endswith(".xhtml") and "chap" in n]
        html = "".join(z.read(n).decode("utf-8") for n in chapters)
    assert len(chapters) == 2
    assert "Ağaçlar hiyerarşiktir." in html
    assert "<pre>" in html


def test_epub_declares_the_target_language(tmp_path):
    out = write_epub(BOOK, TR, tmp_path / "out.epub", lang="tr")
    with zipfile.ZipFile(out) as z:
        opf = next(z.read(n).decode() for n in z.namelist() if n.endswith(".opf"))
    assert "<dc:language>tr</dc:language>" in opf


DIAGRAM_BOOK = Book(source="x.pdf", title="t", blocks=[
    Block("b0", "paragraph", "White to move.", 1),
    Block("b1", "diagram", "t+v+lV*T", 1, image=png_bytes(), image_ext="png", width=120),
    Block("b2", "diagram", "+oWm+oOo", 1),  # a row of the same board: in the picture already
    Block("b3", "mark", "a b c d e f g h", 1)])


def test_epub_shows_a_diagram_as_its_picture(tmp_path):
    out = write_epub(DIAGRAM_BOOK, {"b0": "As brancas jogam."}, tmp_path / "out.epub", lang="pt")
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        html = "".join(z.read(n).decode() for n in names if n.endswith(".xhtml") and "chap" in n)
    assert len([n for n in names if "/images/" in n]) == 1
    assert html.count("<img") == 1 and "+oWm" not in html and "a b c d" not in html


def test_a_text_the_book_centres_is_centred_in_the_epub():
    from ratica.docmodel import Part
    from ratica.render import _block_html
    caption = Block("b9", "paragraph", "White to move", 1, parts=[Part(page=1, rect=(0, 0, 1, 1), centred=True)])
    assert _block_html(caption, "Brancas jogam") == '<p class="centre">Brancas jogam</p>'
    assert _block_html(BOOK.blocks[1], "x") == "<p>x</p>"


def test_reflowed_pdf_embeds_only_the_letters_it_uses(tmp_path):
    out = write_pdf(BOOK, TR, tmp_path / "out.pdf", lang="tr")
    assert all(n == 1 for n in font_copies(out).values())
    assert out.stat().st_size < 150_000  # the whole fonts made it 1.4 MB
    assert len(pymupdf.open(out).get_toc()) == 2


def test_copies_of_a_font_are_merged_by_their_contents(tmp_path):
    """Every text box embeds its fonts again; the copies go without MuPDF's every-object-with-every-other merge,
    too slow for a big book."""
    from conftest import font_copies
    from ratica.pdfsave import save_compact
    doc = pymupdf.open()
    for i in range(60):
        page = doc.new_page() if i % 6 == 0 else doc[-1]
        page.insert_htmlbox(pymupdf.Rect(50, 50 + 100 * (i % 6), 300, 140 + 100 * (i % 6)),
                            f"<p>Caixa {i}: as brancas jogam e ganham.</p>", css="* {font-family: serif;}")
    save_compact(doc, tmp_path / "out.pdf")
    out = pymupdf.open(tmp_path / "out.pdf")
    assert all(n == 1 for n in font_copies(tmp_path / "out.pdf").values())
    assert "Caixa 59: as brancas jogam e ganham." in out[-1].get_text()


def test_the_text_after_a_board_that_fills_the_page_to_its_foot_opens_the_next_page(tmp_path):
    from ratica import boardfonts
    courier = tmp_path / "courier.otf"
    courier.write_bytes(pymupdf.Font("cour").buffer)
    fen = "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R"
    blocks = [Block(f"f{i}", "paragraph", f"Line {i} of the game.", 1) for i in range(10)]
    blocks += [Block("d", "diagram", "", 1, width=318, fen=fen), Block("a", "paragraph", "Black resigned.", 1)]
    doc = pymupdf.open(write_pdf(Book("x.pdf", "t", blocks), {}, tmp_path / "out.pdf", "en",
                                 board=boardfonts.load(courier)))
    assert len(doc) == 2
    assert "Line 9" in doc[0].get_text() and "Black resigned." not in doc[0].get_text()
    first = doc[1].get_text("blocks")[0]
    assert first[4].strip() == "Black resigned." and first[1] < 70  # at the top of the page


def test_an_epub_that_cannot_be_written_says_so(tmp_path):
    """The EPUB library passed over a file it could not write: an old one stayed, reported as the new."""
    (tmp_path / "out.epub").mkdir()  # in the way, as a file open in a reader is on Windows
    with pytest.raises(OSError):
        write_epub(BOOK, TR, tmp_path / "out.epub", lang="tr")


def _corners(image: bytes):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.Pixmap(image))
    return [pix.pixel(int(pix.width * x), int(pix.height * y)) for y in (.2, .8) for x in (.2, .8)]


@pytest.mark.parametrize("how", ["transparent", "upside down", "turned", "on a turned page", "plain"])
def test_a_picture_looks_as_it_does_on_the_page(tmp_path, how):
    """The picture was taken from the file as stored: without its transparency (black squares on black) and without
    the turn the page gives it."""
    from ratica.extract import extract
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 100), how == "transparent")
    pix.clear_with() if how == "transparent" else pix.clear_with(255)
    pix.set_rect(pymupdf.IRect(0, 0, 50, 50), (0, 0, 0, 255) if how == "transparent" else (0, 0, 0))
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox((72, 72, 400, 130), "The board below shows the position after the exchange.")
    page.insert_image((72, 200, 272, 400), stream=pix.tobytes("png"), rotate=90 if how == "turned" else 0)
    if how == "upside down":
        xref = page.get_contents()[-1]
        doc.update_stream(xref, re.sub(rb"200 0 0 200 72 (\S+) cm", lambda m: b"200 0 0 -200 72 %f cm"
                                       % (float(m[1]) + 200), doc.xref_stream(xref)))
    if how == "on a turned page":
        page.set_rotation(90)
    doc.save(tmp_path / "b.pdf")
    page = pymupdf.open(tmp_path / "b.pdf")[0]
    shown = _corners(page.get_pixmap(clip=pymupdf.Rect(72, 200, 272, 400) * page.rotation_matrix).tobytes("png"))
    assert shown.count((0, 0, 0)) == 1
    image = next(b for b in extract(tmp_path / "b.pdf").blocks if b.kind == "image")
    assert _corners(image.image) == shown


def test_a_title_padded_with_control_characters_makes_an_epub(tmp_path):
    from ratica.extract import extract
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "A line of text.")
    doc.set_metadata({"title": "x"})
    info = int(doc.xref_get_key(-1, "Info")[1].split()[0])
    doc.xref_set_key(info, "Title", f"<{(chr(0xfeff) + 'Chess' + chr(0) * 2).encode('utf-16-be').hex()}>")
    doc.save(tmp_path / "b.pdf")
    book = extract(tmp_path / "b.pdf")
    assert book.title == "Chess"
    assert write_epub(book, {}, tmp_path / "out.epub", lang="pt").exists()


def _chapters(blocks):
    return [c["title"] for c in render._chapters(Book(source="x.pdf", title="t", blocks=blocks), {}, None)]


def _chapters_of(blocks, tmp_path):
    out = write_epub(Book(source="x.pdf", title="t", blocks=blocks), {}, tmp_path / "c.epub", lang="en")
    with zipfile.ZipFile(out) as z:
        return re.findall(r"<text>(.*?)</text>", z.read("EPUB/toc.ncx").decode())[1:]  # the first: the book


def test_a_large_title_page_does_not_leave_the_epub_without_chapters(tmp_path):
    def head(n, text, level):
        return Block(f"h{n}", "heading", text, n, level=level)
    assert _chapters_of([head(1, "The Book", 1), head(2, "Files", 2), head(3, "Ranks", 2)], tmp_path) == [
        "The Book", "Files", "Ranks"]
    assert _chapters_of([head(1, "Files", 1), head(2, "Open", 2), head(3, "Closed", 2), head(4, "Ranks", 1)],
                        tmp_path) == ["Files", "Ranks"]
    noise = [head(n, f"abc {n}", 50) for n in range(2, 6)]  # an OCR layer's sizes
    assert _chapters_of([head(1, "The Book", 1), *noise], tmp_path) == ["The Book"]
    before = Block("p", "paragraph", "To my parents.", 1)
    deep = [head(1, "The Book", 1), head(2, "Series", 2), head(3, "The Author", 3), head(4, "Files", 4),
            head(5, "Ranks", 4)]
    assert _chapters_of([before, *deep], tmp_path)[-2:] == ["Files", "Ranks"]
    untitled = _chapters([Block("p", "paragraph", "To my parents.", 1), Block("q", "paragraph", "And you.", 1), *deep])
    assert untitled[:2] == [None, "The Book"]


def test_a_picture_shown_many_times_is_in_the_epub_once_and_so_is_the_author(tmp_path):
    book = Book(source="x.pdf", title="t", author="Aron Nimzowitsch", blocks=[
        Block(f"b{n}", "image", "", n + 1, image=png_bytes(), image_ext="png", width=240) for n in range(3)])
    with zipfile.ZipFile(write_epub(book, {}, tmp_path / "out.epub", lang="en")) as z:
        pictures = [n for n in z.namelist() if "/images/" in n]
        assert len(pictures) == 1
        assert z.read("EPUB/chap_001.xhtml").decode().count(pictures[0].rsplit("/", 1)[1]) == 3
        assert "Aron Nimzowitsch" in z.read("EPUB/content.opf").decode()
    assert pymupdf.open(write_pdf(book, {}, tmp_path / "out.pdf", lang="en")).metadata["author"] == "Aron Nimzowitsch"
