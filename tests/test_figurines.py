import zipfile

import pymupdf

from ratica import figurines
from ratica.docmodel import Block, Book, Part
from ratica.layout import write_layout_pdf
from ratica.render import write_epub, write_pdf


def test_runs_of_figurines_get_their_own_font():
    assert figurines.mark("15.♗xf6 ♖♘ e") == '15.<span class="fig">♗</span>xf6 <span class="fig">♖♘</span> e'
    assert figurines.mark("no pieces") == "no pieces"


def test_the_font_sets_a_figurine_narrower_than_a_full_em():
    font = pymupdf.Font(fontbuffer=figurines.font_bytes())
    assert all(0.6 < font.glyph_advance(c) < 0.9 for c in range(0x2654, 0x2660))


def _book(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "15.Bxf6 Rxf6 is good.", fontname="tiro", fontsize=11)
    doc.save(tmp_path / "src.pdf")
    part = Part(page=1, rect=(72, 90, 300, 104), size=11, serif=True, lines=1)
    return Book(source=str(tmp_path / "src.pdf"), title="t", blocks=[Block(id="b1", kind="paragraph",
                                                                            text="15.Bxf6 Rxf6 is good.", page=1,
                                                                            parts=[part])])


def test_the_rewritten_page_and_the_reflowed_pdf_use_it(tmp_path):
    book = _book(tmp_path)
    tr = {"b1": "15.♗xf6 ♖xf6 é bom."}
    for out in (write_layout_pdf(book, tr, tmp_path / "l.pdf"), write_pdf(book, tr, tmp_path / "r.pdf", lang="pt")):
        spans = [s for p in pymupdf.open(out) for b in p.get_text("dict")["blocks"] for l in b.get("lines", [])
                 for s in l["spans"]]
        # subsetting the fonts on save writes the name as "Ratica Figurines Regular"
        assert {s["font"].replace(" ", "").replace("-", "") for s in spans if "♗" in s["text"]} == {
            "RaticaFigurinesRegular"}


def test_the_epub_carries_the_font(tmp_path):
    path = write_epub(_book(tmp_path), {"b1": "15.♗xf6 é bom."}, tmp_path / "b.epub", lang="pt")
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        css = z.read(next(n for n in names if n.endswith("book.css"))).decode()
        chapter = z.read(next(n for n in names if n.endswith("chap_001.xhtml"))).decode()
    assert any(n.endswith("fonts/figurines.otf") for n in names)
    assert "url(../fonts/figurines.otf)" in css and '<span class="fig">♗</span>' in chapter


def test_an_opening_label_keeps_its_style():
    from ratica.htmltext import text_html

    assert text_html("Resposta: Trocar ♘ e estabilizar.", "b") == \
        '<b>Resposta:</b> Trocar <span class="fig">♘</span> e estabilizar.'
    assert text_html("Resposta: Trocar.", "") == "Resposta: Trocar."
    assert text_html("Sem rótulo aqui.", "bi") == "Sem rótulo aqui."


def test_extraction_records_a_bold_label_before_plain_text(tmp_path):
    from ratica.extract import extract

    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    x = tw.append((72, 100), "Answer:", font=pymupdf.Font("tibo"), fontsize=11)[1].x
    tw.append((x + 3, 100), "Exchange then stabilize, and the position holds.", font=pymupdf.Font("tiro"), fontsize=11)
    tw.write_text(page)
    doc.save(tmp_path / "label.pdf")
    (block,) = [b for b in extract(tmp_path / "label.pdf").blocks if b.translatable]
    assert block.text.startswith("Answer: Exchange") and block.parts[0].lead == "b" and not block.parts[0].bold


def test_each_move_is_kept_on_one_line():
    from ratica.htmltext import text_html
    assert text_html("a ideia de ... c7-c5 & 3. ♗h7 depois") == \
        'a ideia de ... <span class="mv">c7-c5</span> &amp; <span class="mv">3. <span class="fig">♗</span>h7</span>' \
        ' depois'


def test_a_move_does_not_break_at_its_hyphen_on_the_page():
    import pymupdf
    from ratica.htmltext import CSS, text_html
    text = ("Em primeiro lugar, há a ideia de ... c7-c5. Para impedir essa ruptura libertadora, as brancas podem "
            "jogar b2-b4, mas este lance")
    page = pymupdf.open().new_page(width=400, height=300)
    page.insert_htmlbox(pymupdf.Rect(20, 20, 214, 290), f"<p>{text_html(text)}</p>", css=CSS + " p{font-size:11pt}")
    words = page.get_text().split()
    assert "c7-c5." in words and "b2-b4," in words
