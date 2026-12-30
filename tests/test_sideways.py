"""Pages whose text lies on its side: read, translated and written as the book has them."""
import pymupdf
import pytest

from ratica import sideways
from ratica.extract import extract
from ratica.layout import write_layout_pdf

ROWS = {"Opening played by White": "Abertura jogada pelas brancas", "Result of the game": "Resultado da partida",
        "The players agreed to a draw after the exchange of the rooks.":
            "Os jogadores concordaram com o empate após a troca das torres."}


def lying_page(path, rotate=90, page_rotation=0, crop=None):
    """A page of 400 x 600 with the ROWS written at ``rotate`` degrees, a filled square and an upright number."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=600)
    for n, text in enumerate(ROWS):
        x = 100 + 60 * n
        at = {90: (x, 540), 270: (400 - x, 60), 180: (380, 600 - x)}[rotate]
        page.insert_text(at, text, fontname="helv", fontsize=11, rotate=rotate)
    page.draw_rect(pymupdf.Rect(20, 20, 40, 40), fill=(1, 0, 0), color=(1, 0, 0))
    page.insert_text((200, 590), "17", fontname="helv", fontsize=9)
    page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(20, 20, 40, 40), "uri": "https://example.org"})
    if crop:
        page.set_cropbox(pymupdf.Rect(crop))
    page.set_rotation(page_rotation)
    doc.save(path)
    return path


def lines_of(page):
    return {"".join(s["text"] for s in l["spans"]).strip(): l
            for b in page.get_text("dict")["blocks"] for l in b.get("lines", ())}


def translated(path, out):
    book = extract(path)
    write_layout_pdf(book, {b.id: ROWS.get(b.text, b.text) for b in book.blocks}, out)
    return book, pymupdf.open(out)[0]


@pytest.mark.parametrize("rotate, page_rotation, crop", [
    (90, 0, None), (270, 0, None), (180, 0, None), (90, 90, None), (270, 270, None), (90, 0, (10, 15, 390, 595)),
    (90, 90, (10, 15, 390, 595))])
def test_a_page_on_its_side_is_translated_where_it_lies(tmp_path, rotate, page_rotation, crop):
    source = lying_page(tmp_path / "s.pdf", rotate, page_rotation, crop)
    book, page = translated(source, tmp_path / "o.pdf")
    assert {b.text for b in book.blocks if b.kind == "paragraph"} >= set(ROWS)
    was, now = pymupdf.open(source)[0], lines_of(page)
    assert (page.rotation, page.mediabox, page.cropbox) == (was.rotation, was.mediabox, was.cropbox)
    before = lines_of(was)
    for text, translation in ROWS.items():
        line = now[translation]
        assert line["dir"] == pytest.approx(before[text]["dir"], abs=1e-3)
        assert line["spans"][0]["origin"] == pytest.approx(before[text]["spans"][0]["origin"], abs=1.5)
        assert text not in now
    assert now["17"]["bbox"] == pytest.approx(before["17"]["bbox"], abs=0.1)
    assert [l["from"] for l in page.get_links()] == [l["from"] for l in was.get_links()]
    square = pymupdf.Rect(12, 17, 42, 42) if crop is None else None
    if square and not page_rotation:
        assert page.get_pixmap(clip=square).samples == was.get_pixmap(clip=square).samples


def test_a_page_turned_and_turned_back_is_drawn_as_it_was(tmp_path):
    source = lying_page(tmp_path / "s.pdf", crop=(10, 15, 390, 595))
    doc = pymupdf.open(source)
    was = doc[0].get_pixmap(dpi=72).samples
    before = sideways.turn(doc, {1: 90})
    assert doc[0].rect == pymupdf.Rect(0, 0, 580, 380)
    assert doc[0].get_pixmap(dpi=72).samples != was
    sideways.turn_back(doc, before)
    now = doc[0].get_pixmap(dpi=72).samples
    assert len(now) == len(was) and max(abs(a - b) for a, b in zip(now, was)) <= 8


def test_a_label_on_its_side_does_not_turn_the_page():
    def content(*lines):
        return {"blocks": [{"lines": [{"dir": d, "wmode": w, "spans": [{"text": t}]} for t, d, w in lines]}]}
    long = "a text of more than thirty letters, as a table has"
    assert sideways.found([content((long, (0, -1), 0))]) == {1: 90}
    assert sideways.found([content(("An axis of a chart", (0, -1), 0))]) == {}
    assert sideways.found([content((long, (0, -1), 0), (long + " and more", (1, 0), 0))]) == {}
    assert sideways.found([content(("縦書きの日本語" * 9, (0, 1), 1))]) == {}  # Japanese from top to bottom
