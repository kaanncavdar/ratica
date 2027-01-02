"""The translated PDF keeps the original pages: only translated text boxes change."""
import pymupdf
import pytest
from conftest import font_copies, png_bytes, tall_font

from ratica.around import bands
from ratica.extract import extract
from ratica.layout import OVERLAPS, TOO_SMALL, _Titles, write_layout_pdf

LONG_EN = ("Hash tables store key and value pairs. A hash function maps each key to a bucket, so lookups "
           "take constant time on average.")
LONG_TR = ("Hash tabloları anahtar ve değer çiftlerini saklar. Bir hash fonksiyonu her anahtarı bir kovaya "
           "eşler, böylece aramalar ortalama olarak sabit zaman alır ve oldukça hızlıdır.")


def make_source(path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 72, 400, 110), "Chapter 1: Hash Tables", fontname="hebo", fontsize=18)
    page.insert_textbox(pymupdf.Rect(72, 120, 400, 200), LONG_EN, fontname="tiro", fontsize=11)
    page.insert_image(pymupdf.Rect(72, 210, 312, 370), stream=png_bytes())
    page.insert_textbox(pymupdf.Rect(72, 380, 400, 400), "table = {}", fontname="cour", fontsize=10)
    doc.new_page()  # a second page, left empty
    doc.save(path)
    return path


def translate_all(book, mapping):
    return {b.id: mapping.get(b.text, b.text) for b in book.blocks}


def test_page_count_and_images_stay_the_same(tmp_path):
    src = make_source(tmp_path / "src.pdf")
    book = extract(src)
    out = write_layout_pdf(book, translate_all(book, {LONG_EN: LONG_TR}), tmp_path / "out.pdf")
    doc = pymupdf.open(out)
    assert len(doc) == 2
    assert len(doc[0].get_images()) == 1


def test_the_links_over_a_translated_paragraph_stay(tmp_path):
    """Erasing the original text took away the links over it: 2,191 links of 177 translated books became 1,835."""
    src = make_source(tmp_path / "src.pdf")
    doc = pymupdf.open(src)
    doc[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(72, 120, 400, 135), "page": 1})
    doc[0].insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 72, 300, 95), "uri": "https://x.org/"})
    doc.save(tmp_path / "linked.pdf")
    book = extract(tmp_path / "linked.pdf")
    out = write_layout_pdf(book, translate_all(book, {LONG_EN: LONG_TR}), tmp_path / "out.pdf")
    links = pymupdf.open(out)[0].get_links()
    assert sorted((l["kind"], l.get("page"), l.get("uri")) for l in links) == [
        (pymupdf.LINK_GOTO, 1, None), (pymupdf.LINK_URI, None, "https://x.org/")]


def test_the_bookmarks_take_the_translated_titles(tmp_path):
    """The outline beside the pages (the PDF's bookmarks) stayed in the book's language."""
    src = make_source(tmp_path / "src.pdf")
    doc = pymupdf.open(src)
    doc.set_toc([[1, "Chapter 1: Hash Tables", 1], [2, "Further reading", 2]])
    doc.save(tmp_path / "marked.pdf")
    book = extract(tmp_path / "marked.pdf")
    out = write_layout_pdf(book, translate_all(book, {"Chapter 1: Hash Tables": "Bölüm 1: Hash Tabloları"}),
                           tmp_path / "out.pdf")
    assert pymupdf.open(out).get_toc() == [[1, "Bölüm 1: Hash Tabloları", 1], [2, "Further reading", 2]]


@pytest.mark.parametrize("pairs, title, translated", [
    # the number over the name, in capitals, as chapters open
    ([("CHAPTER 1", "CAPÍTULO 1"), ("The passed pawn", "O peão passado")],
     "Chapter 1: The passed pawn", "Capítulo 1: O peão passado"),
    # the contents without the outline's colon, whose name goes on in a second line
    ([("Chapter 17 The problem of exchanges.", "Capítulo 17 O problema das trocas."),
      ("Simplifying positions", "Simplificando posições")],
     "Chapter 17: The problem of exchanges. Simplifying positions",
     "Capítulo 17: O problema das trocas. Simplificando posições"),
    # the contents' label beside its number, in a cell of its own
    ([("Chapter", "Capítulo"), ("Defence", "Defesa")], "Chapter 3 Defence", "Capítulo 3 Defesa"),
    # a label the other titles of its kind give
    ([("Flash Cards 1-7", "Cartões de memória 1-7")], "Flash Cards 64-74", "Cartões de memória 64-74"),
    ([("Part II – Dynamics", "Parte II – Dinâmica")], "Part II: Dynamics", "Parte II: Dinâmica"),
    ([("Rook endings", "Finais de torre")], "2.1 Rook endings", "2.1 Finais de torre"),
    # half a title is not translated
    ([("Chapter 1", "Capítulo 1")], "Chapter 2: Defence", None),
    ([("Defence", "Defesa")], "Chapter 2: Defence", None),
    ([("Contents", "Sumário")], "Copyright Page", None),
])
def test_a_bookmark_worded_apart_from_the_page_takes_its_parts_translated(pairs, title, translated):
    """237 of the 331 bookmarks of six books stayed in English: "Chapter 1: The passed pawn" is no block's whole text."""
    assert _Titles(pairs).translate(title) == translated


def test_translated_text_replaces_the_original_in_its_box(tmp_path):
    src = make_source(tmp_path / "src.pdf")
    book = extract(src)
    para = next(b for b in book.blocks if b.text == LONG_EN)
    out = write_layout_pdf(book, translate_all(book, {LONG_EN: LONG_TR}), tmp_path / "out.pdf")
    page = pymupdf.open(out)[0]
    text = " ".join(page.get_text().split())
    assert "Hash tabloları anahtar ve değer" in text
    assert "store key and value pairs" not in text
    box = pymupdf.Rect(para.parts[0].rect)
    hits = page.search_for("anahtar ve değer")
    assert hits and all(box + (-2, -2, 2, 2) in pymupdf.Rect(h) or box.intersects(h) for h in hits)


def test_untranslated_blocks_are_left_untouched(tmp_path):
    src = make_source(tmp_path / "src.pdf")
    book = extract(src)
    out = write_layout_pdf(book, translate_all(book, {LONG_EN: LONG_TR}), tmp_path / "out.pdf")
    page = pymupdf.open(out)[0]
    assert "Chapter 1: Hash Tables" in page.get_text()  # heading had no translation
    assert "table = {}" in page.get_text()


def test_serif_text_stays_serif(tmp_path):
    src = make_source(tmp_path / "src.pdf")
    book = extract(src)
    out = write_layout_pdf(book, translate_all(book, {LONG_EN: LONG_TR}), tmp_path / "out.pdf")
    spans = [s for b in pymupdf.open(out)[0].get_text("dict")["blocks"] if b["type"] == 0
             for l in b["lines"] for s in l["spans"] if "anahtar" in s["text"]]
    assert spans and all(s["flags"] & 4 or "serif" in s["font"].lower() and "sans" not in s["font"].lower()
                         or "charis" in s["font"].lower() for s in spans)


def _sizes(page, word):
    return [s["size"] for b in page.get_text("dict")["blocks"] if b["type"] == 0
            for l in b["lines"] for s in l["spans"] if word in s["text"]]


def test_a_longer_translation_uses_free_space_before_shrinking(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 80, 520, 130), LONG_EN, fontname="helv", fontsize=11)
    page.insert_text((72, 200), "A short line.", fontname="helv", fontsize=11)
    doc.save(tmp_path / "s.pdf")
    book = extract(tmp_path / "s.pdf")
    short = next(b for b in book.blocks if b.text == "A short line.")
    tr = {short.id: "Bu, orijinalinden çok daha uzun olan ve tek satıra sığmayan bir çeviri cümlesidir."}
    out = pymupdf.open(write_layout_pdf(book, tr, tmp_path / "out.pdf"))[0]
    sizes = _sizes(out, "orijinalinden")
    assert sizes and min(sizes) >= 10
    assert len(out.search_for("orijinalinden")) == 1  # a failed first attempt writes nothing


def test_growing_never_covers_other_text(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Short.", fontname="helv", fontsize=11)
    page.insert_text((72, 140), "Next line stays.", fontname="helv", fontsize=11)
    page.insert_textbox(pymupdf.Rect(72, 60, 520, 80), LONG_EN, fontname="helv", fontsize=11)
    doc.save(tmp_path / "g.pdf")
    book = extract(tmp_path / "g.pdf")
    short = next(b for b in book.blocks if b.text == "Short.")
    tr = {short.id: "Kısa değil, epeyce uzun bir çeviri metni ki birkaç satır tutabilir ve aşağı taşmak ister."}
    out = pymupdf.open(write_layout_pdf(book, tr, tmp_path / "out.pdf"))[0]
    below = out.search_for("Next line stays.")[0]
    for h in out.search_for("aşağı"):
        assert h.y1 <= below.y0 + 1


def test_a_block_overlapping_a_formula_is_left_alone(tmp_path):
    from ratica.docmodel import Block, Book, Part
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "X is n times faster: n =", fontname="helv", fontsize=11)
    page.insert_text((220, 100), "time / time", fontname="tiro", fontsize=11)
    doc.save(tmp_path / "o.pdf")
    book = Book(str(tmp_path / "o.pdf"), "t", [
        Block("b0", "item", "X is n times faster: n =", 1, marker="2.", parts=[Part(1, (72, 90, 300, 104), 11)]),
        Block("b1", "formula", "time / time", 1, parts=[Part(1, (220, 90, 280, 104), 11)]),
    ])
    unplaced = {}
    out = pymupdf.open(write_layout_pdf(book, {"b0": "X, n kat daha hızlıdır: n ="}, tmp_path / "out.pdf",
                                        unplaced))[0]
    assert "time / time" in out.get_text()
    assert "X is n times faster" in out.get_text()
    assert unplaced == {"b0": OVERLAPS}  # said in the review


def test_block_boxes_ignore_trailing_blank_space(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Label: n =" + " " * 60, fontname="helv", fontsize=11)
    doc.save(tmp_path / "t.pdf")
    rect = pymupdf.Rect(extract(tmp_path / "t.pdf").blocks[0].parts[0].rect)
    assert rect.x1 < 72 + pymupdf.get_text_length("Label: n =  ", fontname="helv", fontsize=11)


def test_lines_and_boxes_are_obstacles_too(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Short.", fontname="helv", fontsize=11)
    page.draw_line((60, 130), (540, 130), width=1.5)  # a rule under the paragraph
    page.insert_textbox(pymupdf.Rect(72, 60, 520, 80), LONG_EN, fontname="helv", fontsize=11)
    doc.save(tmp_path / "rule.pdf")
    book = extract(tmp_path / "rule.pdf")
    short = next(b for b in book.blocks if b.text == "Short.")
    tr = {short.id: "Kısa değil, epeyce uzun bir çeviri metni ki birkaç satır tutabilir ve aşağı taşmak ister, "
                    "hatta çizginin altına kadar inmek ister ama inmemeli."}
    out = pymupdf.open(write_layout_pdf(book, tr, tmp_path / "out.pdf"))[0]
    words = out.get_text("words")
    assert all(w[3] <= 130 for w in words if w[4] in ("inmemeli.", "ister,", "Kısa"))


def test_text_stays_inside_its_coloured_box(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(60, 80, 320, 140), color=None, fill=(0.85, 0.9, 0.95))
    page.insert_text((72, 100), "Checkpoint", fontname="helv", fontsize=11)
    page.insert_textbox(pymupdf.Rect(60, 200, 540, 260), LONG_EN, fontname="helv", fontsize=11)
    doc.save(tmp_path / "box.pdf")
    book = extract(tmp_path / "box.pdf")
    label = next(b for b in book.blocks if b.text == "Checkpoint")
    tr = {label.id: "Kontrol noktası ve kutunun içinde kalması gereken epey uzun bir etiket metni"}
    out = pymupdf.open(write_layout_pdf(book, tr, tmp_path / "out.pdf"))[0]
    for w in out.get_text("words"):
        if w[4] in ("Kontrol", "metni", "etiket"):
            assert 60 <= w[0] and w[2] <= 321 and w[3] <= 141


def test_paragraphs_of_the_same_style_get_the_same_size(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 72, 520, 130), LONG_EN, fontname="tiro", fontsize=11)
    page.insert_textbox(pymupdf.Rect(72, 140, 520, 198), LONG_EN.replace("Hash", "Search"), fontname="tiro",
                        fontsize=11)
    page.insert_textbox(pymupdf.Rect(72, 205, 520, 260), "A third paragraph keeps the space below busy.",
                        fontname="tiro", fontsize=11)
    doc.save(tmp_path / "same.pdf")
    book = extract(tmp_path / "same.pdf")
    first, second = book.blocks[0], book.blocks[1]
    tr = {first.id: LONG_TR, second.id: "Arama tabloları kısa bir çeviri."}
    out = pymupdf.open(write_layout_pdf(book, tr, tmp_path / "out.pdf"))[0]
    a, b = _sizes(out, "anahtar"), _sizes(out, "Arama")
    assert a and b and abs(min(a) - min(b)) < 0.2


def test_a_translation_that_cannot_fit_leaves_the_original(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(68, 86, 112, 104), color=(0, 0, 0), width=0.8)  # a small table cell
    page.draw_rect(pymupdf.Rect(112, 86, 300, 104), color=(0, 0, 0), width=0.8)  # its neighbour
    page.draw_rect(pymupdf.Rect(68, 104, 300, 122), color=(0, 0, 0), width=0.8)  # the row below
    page.insert_text((72, 100), "Label", fontname="helv", fontsize=11)
    page.insert_text((116, 100), "Value", fontname="helv", fontsize=11)
    doc.save(tmp_path / "tight.pdf")
    book = extract(tmp_path / "tight.pdf")
    label = next(b for b in book.blocks if b.text.startswith("Label"))
    tr = {label.id: "Bu etiket çok çok çok uzun bir çeviriye dönüştü ve asla oraya sığmaz " * 3}
    unplaced = {}
    out = pymupdf.open(write_layout_pdf(book, tr, tmp_path / "out.pdf", unplaced))[0]
    assert "Label" in out.get_text() and "etiket" not in out.get_text()
    assert unplaced == {label.id: TOO_SMALL}


def test_indented_items_may_grow_to_the_column_edge_of_the_text_above(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 72, 520, 120), LONG_EN, fontname="tiro", fontsize=11)
    for i, y in enumerate((140, 154, 168)):
        page.insert_text((130, y), f"{i + 1} table, sized at 1,000,000 slots", fontname="tiro", fontsize=11)
    doc.save(tmp_path / "items.pdf")
    book = extract(tmp_path / "items.pdf")
    first = next(b for b in book.blocks if b.text.startswith("1 table"))
    tr = {first.id: "1 tablo, her biri 1.000.000 yuva kapasitesiyle ayrı ayrı boyutlandırılmış ve derecelendirilmiş"}
    out = pymupdf.open(write_layout_pdf(book, tr, tmp_path / "out.pdf"))[0]
    sizes = _sizes(out, "derecelendirilmiş")
    assert sizes and min(sizes) >= 10.8


def test_serif_text_uses_a_times_like_font(tmp_path):
    src = make_source(tmp_path / "src.pdf")
    book = extract(src)
    out = pymupdf.open(write_layout_pdf(book, translate_all(book, {LONG_EN: LONG_TR}), tmp_path / "out.pdf"))[0]
    fonts = {s["font"] for b in out.get_text("dict")["blocks"] if b["type"] == 0
             for l in b["lines"] for s in l["spans"] if "anahtar" in s["text"]}
    assert fonts and all("Roman" in f or "Times" in f for f in fonts)


def test_a_paragraph_split_across_pages_is_written_back_on_both(tmp_path):
    doc = pymupdf.open()
    for text in ("The first part of a sentence that continues", "on the next page and ends here."):
        doc.new_page().insert_textbox(pymupdf.Rect(72, 90, 500, 130), text, fontname="helv", fontsize=11)
    doc.save(tmp_path / "split.pdf")
    book = extract(tmp_path / "split.pdf")
    assert len(book.blocks) == 1 and len(book.blocks[0].parts) == 2
    tr = {book.blocks[0].id: "Bir sonraki sayfada devam eden bir cümlenin ilk kısmı burada biter."}
    out = pymupdf.open(write_layout_pdf(book, tr, tmp_path / "out.pdf"))
    assert out[0].get_text().strip() and out[1].get_text().strip()
    assert "first part" not in out[0].get_text()


@pytest.mark.parametrize("tight", [0, 1])
def test_a_paragraph_whose_translation_does_not_fit_on_one_of_its_pages_stays_whole_in_the_original(tmp_path, tight):
    texts = ("The first part of a sentence that continues", "on the next page and ends here.")
    doc = pymupdf.open()
    for i, text in enumerate(texts):
        page = doc.new_page()
        y, other = (400, 100) if i == 0 else (100, 400)  # at the foot of one page and the head of the next
        page.insert_text((72, y), text, fontname="helv", fontsize=11)
        if i == tight:  # hemmed in: a longer text has nowhere to go; open on the left, as a box is read apart
            page.draw_polyline([(68, y - 14), (300, y - 14), (300, y + 4), (68, y + 4)], color=(0, 0, 0), width=0.8)
        page.insert_text((72, other), f"Another paragraph, on page {i + 1} only.", fontname="helv", fontsize=11)
    doc.save(tmp_path / "split.pdf")
    book = extract(tmp_path / "split.pdf")
    block = next(b for b in book.blocks if len(b.parts) == 2)
    others = [b for b in book.blocks if b.text.startswith("Another")]
    tr = {block.id: "Uma frase traduzida bem mais comprida do que a original, com muitas palavras a mais, " * 4 + "fim.",
          **{b.id: "Outro texto traduzido." for b in others}}
    unplaced = {}
    out = pymupdf.open(write_layout_pdf(book, tr, tmp_path / "out.pdf", unplaced))
    for page, text in zip(out, texts, strict=True):
        assert text in page.get_text() and "frase" not in page.get_text()
        assert "Outro texto traduzido." in page.get_text()  # the rest of the page is translated
    assert unplaced == {block.id: TOO_SMALL}


def test_a_single_line_keeps_the_top_of_its_original_line(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((150, 100), "Introduction", fontname="helv", fontsize=10)
    doc.save(tmp_path / "one.pdf")
    book = extract(tmp_path / "one.pdf")
    out = write_layout_pdf(book, {book.blocks[0].id: "Giriş bölümü"}, tmp_path / "out.pdf")
    before = pymupdf.open(tmp_path / "one.pdf")[0].search_for("Introduction")[0]
    after = pymupdf.open(out)[0].search_for("Giriş")[0]
    assert abs(after.y1 - before.y1) < 1.0


def test_a_right_aligned_label_grows_to_the_left(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    tw.append((431, 40), "Contents", font=pymupdf.Font("tiro"), fontsize=10)
    tw.append((477, 40), "|", font=pymupdf.Font("helv"), fontsize=10)
    tw.append((491, 40), "xv", font=pymupdf.Font("hebo"), fontsize=10)
    tw.write_text(page)
    doc.save(tmp_path / "hdr.pdf")
    book = extract(tmp_path / "hdr.pdf")
    label = next(b for b in book.blocks if b.text == "Contents")
    out = write_layout_pdf(book, {label.id: "İçindekiler Listesi"}, tmp_path / "out.pdf")
    spans = [s for b in pymupdf.open(out)[0].get_text("dict")["blocks"] for l in b.get("lines", [])
             for s in l["spans"] if "İçindekiler" in s["text"]]
    assert spans and spans[0]["size"] > 9.5
    assert spans[0]["bbox"][2] < 477


def test_the_translation_sits_on_the_original_baseline(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="notos", fontbuffer=pymupdf.Font("notos").buffer)  # tall ascender, like many books
    page.insert_text((150, 100), "Introduction", fontname="notos", fontsize=10)
    doc.save(tmp_path / "one.pdf")
    book = extract(tmp_path / "one.pdf")
    out = write_layout_pdf(book, {book.blocks[0].id: "Giriş"}, tmp_path / "out.pdf")
    spans = [s for b in pymupdf.open(out)[0].get_text("dict")["blocks"] for l in b.get("lines", [])
             for s in l["spans"] if "Giriş" in s["text"]]
    assert abs(spans[0]["origin"][1] - 100) < 0.5


def test_a_paragraph_does_not_widen_to_the_edge_of_a_much_larger_title(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((255, 100), "Hash Tables in Practice", fontname="helv", fontsize=24)
    page.insert_textbox(pymupdf.Rect(255, 200, 450, 260), LONG_EN, fontname="helv", fontsize=10)
    doc.save(tmp_path / "title.pdf")
    book = extract(tmp_path / "title.pdf")
    para = next(b for b in book.blocks if b.text == LONG_EN)
    out = pymupdf.open(write_layout_pdf(book, {para.id: LONG_TR}, tmp_path / "out.pdf"))[0]
    hits = [r for w in ("tabloları", "fonksiyonu", "ortalama") for r in out.search_for(w)]
    assert hits and max(r.x1 for r in hits) <= 452


def test_a_single_line_grows_right_into_free_space_instead_of_wrapping(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((350, 300), "A Sample Source, May 3, 2021", fontname="helv", fontsize=10)
    doc.save(tmp_path / "attr.pdf")
    book = extract(tmp_path / "attr.pdf")
    out = pymupdf.open(write_layout_pdf(book, {book.blocks[0].id: "Örnek Kaynak, 3 Mayıs 2021 günü"},
                                        tmp_path / "out.pdf"))[0]
    lines = [l for b in out.get_text("dict")["blocks"] for l in b.get("lines", [])]
    assert len(lines) == 1 and lines[0]["spans"][0]["size"] > 9.5


def test_a_line_of_a_list_is_not_shrunk_to_match_paragraphs(monkeypatch):
    from ratica import layout
    from ratica.docmodel import Block, Part
    need = {"long": 0.7, "short": 1.0, "line": 1.0, "item": 1.0, "tight": 0.7}
    monkeypatch.setattr(layout, "_needed_scale", lambda body, css, rect: need[body])
    page = pymupdf.open().new_page()
    rows = (("long", 3, "paragraph"), ("short", 3, "paragraph"), ("line", 1, "paragraph"), ("item", 1, "item"),
            ("tight", 1, "paragraph"))
    items = [(Part(1, (72, 72 + 40 * n, 300, 100 + 40 * n), size=11, lines=lines), text, Block(f"b{n}", kind, text, 1))
             for n, (text, lines, kind) in enumerate(rows)]
    scales = {p.body: p.scale for p in layout._plan_page(page, items)}
    # A one-line paragraph takes the paragraphs' size but does not set it ("tight" does not pull them down).
    assert scales == {"long": 0.7, "short": layout.EVEN_SCALE_FLOOR, "line": layout.EVEN_SCALE_FLOOR, "item": 1.0,
                      "tight": 0.7}


def test_only_labels_on_the_right_of_the_page_grow_to_the_left(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    tw.append((89, 115), "A is k times larger than B: k =", font=pymupdf.Font("tiro"), fontsize=10)
    tw.append((212, 115), "Size of A", font=pymupdf.Font("tiit"), fontsize=10)
    tw.write_text(page)
    doc.save(tmp_path / "left.pdf")
    book = extract(tmp_path / "left.pdf")
    label = next(b for b in book.blocks if b.text.startswith("A is"))
    out = pymupdf.open(write_layout_pdf(book, {label.id: "A, B'den k kat daha büyüktür: k ="}, tmp_path / "o.pdf"))
    assert out[0].search_for("büyüktür")[0].x0 > 88


def _label_page(tmp_path, label_font="hebo"):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    tw.append((73, 100), "Mon  ", font=pymupdf.Font(label_font), fontsize=11)
    x = 73 + pymupdf.get_text_length("Mon  ", label_font, 11)
    tw.append((x, 100), "The library opened a new reading room for the", font=pymupdf.Font("helv"), fontsize=11)
    tw.append((73, 114), "Faculty of Arts and its visiting students.", font=pymupdf.Font("helv"), fontsize=11)
    tw.write_text(page)
    doc.save(tmp_path / "label.pdf")
    return extract(tmp_path / "label.pdf")


def test_a_longer_label_pushes_the_first_line_of_its_text_to_the_right(tmp_path):
    book = _label_page(tmp_path)
    label, para = book.blocks[0], book.blocks[1]
    assert label.text == "Mon" and para.parts[0].indent > 0
    tr = {label.id: "Montag der Woche", para.id: "Die Bibliothek eröffnete einen neuen Lesesaal für die Fakultät."}
    page = pymupdf.open(write_layout_pdf(book, tr, tmp_path / "out.pdf"))[0]
    lab = page.search_for("Woche")[0]
    first = page.search_for("Bibliothek")[0]
    assert lab.y0 < first.y1 and first.x0 > lab.x1  # same line, after the label
    assert "Mon " not in page.get_text()  # the old label is gone


def test_text_wrapping_under_an_untranslated_label_does_not_erase_it(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    tw.append((73, 100), "2025-2026  ", font=pymupdf.Font("hebo"), fontsize=11)
    x = 73 + pymupdf.get_text_length("2025-2026  ", "hebo", 11)
    tw.append((x, 100), "Second place in the number of exchange", font=pymupdf.Font("helv"), fontsize=11)
    tw.append((73, 114), "Students, first place by share.", font=pymupdf.Font("helv"), fontsize=11)
    tw.write_text(page)
    doc.save(tmp_path / "num.pdf")
    book = extract(tmp_path / "num.pdf")
    para = next(b for b in book.blocks if b.translatable)
    page = pymupdf.open(write_layout_pdf(book, {para.id: "Austauschstudierende: zweiter Platz nach Anzahl, erster nach Anteil."},
                                         tmp_path / "out.pdf"))[0]
    text = page.get_text()
    assert "2025-2026" in text and "Austauschstudierende" in text


def test_a_longer_label_pushes_a_one_line_text_to_the_right(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    tw.append((73, 100), "Mar  ", font=pymupdf.Font("hebo"), fontsize=11)
    x = 73 + pymupdf.get_text_length("Mar  ", "hebo", 11)
    tw.append((x, 100), "Accreditation was obtained.", font=pymupdf.Font("helv"), fontsize=11)
    tw.write_text(page)
    doc.save(tmp_path / "one.pdf")
    book = extract(tmp_path / "one.pdf")
    label, para = book.blocks[0], book.blocks[1]
    out = pymupdf.open(write_layout_pdf(book, {label.id: "Marchmonth", para.id: "Akkreditierung wurde erteilt."},
                                        tmp_path / "out.pdf"))[0]
    assert out.search_for("Akkreditierung")[0].x0 > out.search_for("Marchmonth")[0].x1


def test_the_first_line_indent_does_not_shrink_with_the_text():
    from ratica.docmodel import Block, Part
    from ratica.layout import _css
    css = _css(Part(1, (0, 0, 100, 30), size=10, indent=40, lines=2), Block("b", "paragraph", "x", 1), scale=0.7)
    assert "text-indent: 40.00px" in css


def test_a_short_label_may_shrink_further_than_a_paragraph():
    from ratica.layout import LABEL_MIN_SCALE, MIN_SCALE, _min_scale
    from ratica.docmodel import Block
    assert LABEL_MIN_SCALE < MIN_SCALE
    assert _min_scale(Block("b", "paragraph", "% Pay", 1)) == LABEL_MIN_SCALE
    assert _min_scale(Block("b", "paragraph", "A sentence of more than three words.", 1)) == MIN_SCALE


def test_erasing_reaches_the_line_end_but_not_text_that_stays():
    from ratica.layout import _to_line_end
    box = pymupdf.Rect(72, 100, 200, 112)
    assert _to_line_end(box, 10, []).x1 > 202  # a trailing blank and a zero-width mark go with the line
    stays = [pymupdf.Rect(201, 100, 230, 112)]
    assert _to_line_end(box, 10, stays).x1 < 201


PROSE = ("Hash tables store key and value pairs. A hash function maps each key to a bucket, so lookups take "
         "constant time on average, and the table grows when it fills up beyond a chosen share of its buckets, "
         "which keeps the chains short and the lookups fast.")


def test_a_centred_caption_is_translated_on_the_same_middle(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 72, 540, 200), PROSE + " " + PROSE, fontname="tiro", fontsize=11, align=3)
    page.insert_textbox(pymupdf.Rect(72, 300, 540, 320), "White to move", fontname="tiro", fontsize=11, align=1)
    doc.save(tmp_path / "src.pdf")
    book = extract(tmp_path / "src.pdf")
    caption = next(b for b in book.blocks if b.text == "White to move")
    assert caption.parts[0].centred
    assert not next(b for b in book.blocks if b.text.startswith("Hash")).parts[0].centred
    middle = (caption.parts[0].rect[0] + caption.parts[0].rect[2]) / 2
    for translation in ("Brancas jogam", "As brancas jogam e ganham material"):  # shorter and longer
        out = write_layout_pdf(book, {caption.id: translation}, tmp_path / "out.pdf")
        hit = pymupdf.open(out)[0].search_for(translation)
        assert hit and abs((hit[0].x0 + hit[-1].x1) / 2 - middle) < 2


def test_a_translation_does_not_grow_over_moves_that_stay_on_its_line():
    """Manual de finales: one line of the PDF holds "4. Re8! (rodeo)" and the moves "4… Ra7 5. Re7! Ra8", which
    stay. The page knows the line as one, so the moves have to be an obstacle of their own."""
    from ratica import layout
    from ratica.docmodel import Block, Part
    page = pymupdf.open().new_page()
    page.insert_text((87, 100), "4. Re8! (rodeo) 4... Ra7 5. Re7! Ra8 6. Rd6!", fontname="tiro", fontsize=15)
    own, moves = page.search_for("4. Re8! (rodeo)")[0], page.search_for("4... Ra7 5. Re7! Ra8 6. Rd6!")[0]
    part = Part(1, tuple(own), size=15, serif=True, boxes=[tuple(own)])
    text = "4. Re8! (flanqueamento definitivo)"
    items = [(part, text, Block("b1", "paragraph", text, 1, parts=[part]))]
    assert layout._plan_page(page, items)[0].rect.x1 > moves.x0  # the line alone: it grows over the moves
    plans = layout._plan_page(page, items, [moves])
    assert not plans or plans[0].rect.x1 <= moves.x0


def test_a_one_line_translation_keeps_its_size():
    # A book's line box ends at the foot of its letters (here as tall as the font size), short of the line spacing
    # the text is set with: the translation used to shrink to about 0.9 to fit that, however short it was.
    from ratica import layout
    from ratica.docmodel import Block, Part
    page = pymupdf.open().new_page()
    part = Part(1, (200, 285, 296, 300), size=15, serif=True, lines=1)
    plans = layout._plan_page(page, [(part, "Niva, jul 1911", Block("b", "paragraph", "Niva, July 1911", 1))])
    assert [p.scale for p in plans] == [1.0]


def test_every_letter_of_the_translation_is_written():
    # MuPDF reports a fit in a box one line and 1 pt tall, and leaves out the second line: the box is measured
    # again, a little shorter, until all of the text is written.
    from ratica import layout
    css = "* { font-family: Times; font-size: 15px; line-height: 18px; margin: 0; padding: 0; }"
    body = "Qual é o melhor lance para as brancas?"
    scale, box = layout._fit(body, css, pymupdf.Rect(10, 10, 175, 29))
    assert 0 < scale < 1
    page = pymupdf.open().new_page()
    page.insert_htmlbox(box, body, css=css, scale_low=0)
    assert page.get_text().split() == body.split()


def test_a_paragraph_keeps_the_line_spacing_of_the_book():
    # From the first line to the last; the box height over the line count comes out tighter (12 here, not 13).
    from ratica import layout
    from ratica.docmodel import Part
    boxes = [(72, 90 + 13 * n, 230, 100 + 13 * n) for n in range(3)]
    part = Part(1, (72, 90, 230, 126), size=10, lines=3, boxes=boxes)
    assert layout._leading(part) == 13


def test_each_font_is_embedded_once_and_only_with_the_letters_used(tmp_path):
    # insert_htmlbox embeds its font again for every text it writes: 187 copies in a 13-page book (9 of 10 MB).
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page()
        for top in (72, 200, 330):
            page.insert_textbox(pymupdf.Rect(72, top, 400, top + 90), LONG_EN, fontname="tiro", fontsize=11)
    doc.save(tmp_path / "src.pdf")
    book = extract(tmp_path / "src.pdf")
    out = write_layout_pdf(book, translate_all(book, {LONG_EN: LONG_TR}), tmp_path / "out.pdf")
    copies = font_copies(out)
    assert copies and all(n == 1 for n in copies.values()), copies
    assert out.stat().st_size < 100_000
    assert pymupdf.open(out)[1].get_text().count("anahtar ve değer") == 3


def _tight_page(tmp_path, texts, size=13.5, pitch=15.5):
    """A page whose lines stand so close that the box of each reaches over the next one. ``texts``: the lines of
    each block and the translation (None: it stays). Returns the rewritten page and what was not written."""
    from ratica.docmodel import Block, Book, Part
    doc = pymupdf.open()
    page = doc.new_page(width=584, height=792)
    y, blocks, translations = 60.0, [], {}
    for k, (lines, translation) in enumerate(texts):
        boxes = []
        for line in lines:
            page.insert_text((36, y), line, fontname="tiro", fontsize=size)
            boxes.append((36.0, y - 0.98 * size, 36 + pymupdf.get_text_length(line, "tiro", size), y + 0.37 * size))
            y += pitch
        rect = (36.0, boxes[0][1], max(b[2] for b in boxes), boxes[-1][3])
        part = Part(page=1, rect=rect, size=size, serif=True, lines=len(lines), boxes=boxes, ascent=0.98 * size,
                    chars=sum(map(len, lines)))
        blocks.append(Block(f"b{k}", "paragraph", " ".join(lines), 1, parts=[part]))
        translations[f"b{k}"] = translation or " ".join(lines)
    doc.save(tmp_path / "src.pdf")
    unplaced = {}
    book = Book(title="t", source=str(tmp_path / "src.pdf"), blocks=blocks)
    out = write_layout_pdf(book, translations, tmp_path / "out.pdf", unplaced)
    return pymupdf.open(out)[0], unplaced


def _baselines(page):
    return sorted({round(s["origin"][1], 1): s["size"] for b in page.get_text("dict")["blocks"]
                   for line in b.get("lines", []) for s in line["spans"] if s["text"].strip()}.items())


ENGLISH = ["Ivan’s introduction struck a chord with me in this respect, as I suspect it does with",
           "most other players, as I personally sometimes persisted with unsuited opening lines",
           "too long, and I was then never able to get a good grasp of them."]
PORTUGUESE = ("A introdução de Ivan tocou uma corda em mim nesse aspecto, pois suspeito que toca na maioria dos outros "
              "jogadores, já que eu pessoalmente às vezes insisti em sistemas de abertura inadequados por tempo demais, "
              "e eu nunca consegui ter um bom domínio delas em todos esses anos de torneio.")


def test_a_longer_paragraph_does_not_run_over_the_next_one_in_tightly_set_text(tmp_path):
    page, unplaced = _tight_page(tmp_path, [(ENGLISH, PORTUGUESE), (ENGLISH, PORTUGUESE), (ENGLISH, PORTUGUESE)])
    assert not unplaced
    lines = _baselines(page)
    assert len(lines) >= 9
    assert all(b[0] - a[0] > 0.8 * max(a[1], b[1]) for a, b in zip(lines, lines[1:])), lines


def test_a_paragraph_right_above_moves_that_stay_is_translated_and_the_moves_are_kept(tmp_path):
    page, unplaced = _tight_page(tmp_path, [(["13.c4-c5"], None), (ENGLISH, PORTUGUESE), (["14.f3-f4 h7-h5"], None)],
                                 pitch=14)
    assert not unplaced
    text = " ".join(page.get_text().split())
    assert "13.c4-c5" in text and "14.f3-f4 h7-h5" in text
    assert "Ivan’s introduction" not in text and "never able" not in text and "torneio." in text


def test_lines_whose_font_claims_too_much_height_are_told_apart():
    """A font that claims six times the height of its letters: three lines came as one box."""
    from ratica.docmodel import Part
    from ratica.layout import Ink, _true_lines

    def ink(base, claimed, x1=200):
        return Ink(pymupdf.Rect(40, *claimed[:1], x1, claimed[1]), pymupdf.Rect(40, base - 11, x1, base + 3.85), base)

    inks = [ink(60, (36, 98)), ink(73, (49, 111)), ink(86, (62, 124))]
    title = Ink(pymupdf.Rect(40, 40, 160, 54), pymupdf.Rect(40, 40, 160, 54), 50)
    part = Part(page=1, rect=(40, 36, 200, 124), size=11, lines=1, boxes=[(40, 36, 200, 124)], ascent=24)
    true = _true_lines(part, [title, *inks], [title.claimed])
    assert true.lines == 3 and [b[1] for b in true.boxes] == [49, 62, 75]
    assert true.rect == (40, 49, 200, 89.85) and true.ascent == 11
    plain = Part(page=1, rect=(40, 40, 160, 54), size=11, lines=1, boxes=[(40, 40, 160, 54)])
    assert _true_lines(plain, [title, *inks]) is plain


def test_the_text_of_others_inside_the_box_of_a_paragraph_is_kept_free():
    from ratica.docmodel import Part
    from ratica.layout import _own_area
    # A date centred over two columns is the paragraph's first line: the rest keeps to the left column.
    boxes = [(130, 144, 289, 155), (28, 167, 192, 179), (28, 180, 192, 191), (28, 192, 192, 204)]
    part = Part(page=1, rect=(28, 144, 289, 204), size=10, lines=4, boxes=boxes)
    column = [pymupdf.Rect(228, 167, 391, 179), pymupdf.Rect(228, 180, 391, 191)]
    assert _own_area(part, column, [pymupdf.Rect(209, 160, 210, 400)]) == pymupdf.Rect(28, 144, 207, 204)
    assert _own_area(part, [], []) == pymupdf.Rect(part.rect)
    # The number of the next entry came along: its title stands beside it.
    part = Part(page=1, rect=(113, 125, 368, 154), size=11.5, lines=2, boxes=[(127, 125, 368, 138), (113, 141, 121, 154)])
    assert _own_area(part, [pymupdf.Rect(127, 141, 181, 154)], []) == pymupdf.Rect(113, 125, 368, 139)


def test_erasing_a_line_does_not_leave_its_text_somewhere_else(tmp_path):
    """Lines set with the ' operator: MuPDF wrote the erased text again, further up the page."""
    from ratica.docmodel import Block, Book, Part
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((300, 280), "x", fontname="tiro", fontsize=12)  # brings in the font
    doc.update_stream(page.get_contents()[0], b"BT /tiro 12 Tf 1 0 0 1 72 120 Tm (Title) Tj 0 -30 Td 0 TL "
                                              b"(White resigns here) ' ET")
    doc.save(tmp_path / "src.pdf")
    line = next(line for b in pymupdf.open(tmp_path / "src.pdf")[0].get_text("dict")["blocks"] for line in b["lines"]
                if "White" in line["spans"][0]["text"])
    box = tuple(line["bbox"])
    part = Part(page=1, rect=box, size=12, serif=True, boxes=[box], ascent=line["spans"][0]["origin"][1] - box[1])
    book = Book(str(tmp_path / "src.pdf"), "t", [Block("b0", "paragraph", "White resigns here", 1, parts=[part])])
    out = write_layout_pdf(book, {"b0": "As brancas abandonam"}, tmp_path / "out.pdf")
    assert pymupdf.open(out)[0].get_text().split() == ["Title", "As", "brancas", "abandonam"]


def test_the_line_spacing_is_written_out_as_plain_moves():
    from ratica.layout import _without_line_spacing
    assert _without_line_spacing(b"BT 12 TL(a \\) ' TL)'[(b)]TJ T*[(c)]TJ ET") == (
        b"BT  0 -12.00000 Td (a \\) ' TL) Tj[(b)]TJ 0 -12.00000 Td[(c)]TJ ET")
    # The spacing set inside q … Q ends with it; TD sets it too.
    assert _without_line_spacing(b"5 TL q 0 -9 TD <41>' Q <42>'") == (
        b" q 0 -9 Td  0 -9.00000 Td <41> Tj Q  0 -5.00000 Td <42> Tj")
    picture = b"q BI /W 2 /H 1 ID (' T* 3 TL EI Q"
    assert _without_line_spacing(picture) == picture


def test_erasing_a_line_keeps_the_letters_of_the_next_line_whose_box_reaches_into_it():
    """Chess figurines claim more than a line's height: erasing the line above took the pieces of the moves below
    ("8. ♕xd4" was left as "8. xd4")."""
    from ratica.layout import _spare_neighbours

    def page_with_two_lines():
        doc = pymupdf.open()
        page = doc.new_page(width=400, height=200)
        page.insert_text((40, 100), "White has the bishop pair", fontname="helv", fontsize=12)
        page.insert_text((40, 110), "Qxd4 b5 Bb7", fontname="helv", fontsize=12)
        return doc, page

    def words(page):
        return page.get_text().split()

    box = pymupdf.Rect(38, 89, 300, 105)  # the first line, reaching into the boxes of the second
    doc, page = page_with_two_lines()
    page.add_redact_annot(box, fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    assert "Qxd4" not in words(page)  # what the plain removal did

    doc, page = page_with_two_lines()
    spared, stuck, again = _spare_neighbours(doc, page, [box], [box])
    assert not stuck and not again
    for r in spared:
        page.add_redact_annot(r, fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    assert words(page) == ["Qxd4", "b5", "Bb7"]


def test_a_line_that_cannot_be_erased_without_its_neighbour_is_told():
    """Lines set over one another: cut back so as to spare the second, the box no longer takes the first."""
    from ratica.layout import _spare_neighbours
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    page.insert_text((40, 100), "White has the bishop pair", fontname="helv", fontsize=12)
    page.insert_text((40, 103), "Qxd4 b5 Bb7", fontname="helv", fontsize=12)
    box = pymupdf.Rect(38, 92, 300, 100)
    spared, stuck, again = _spare_neighbours(doc, page, [box], [box])
    assert stuck == {0}


def test_a_sign_whose_box_spans_several_lines_is_written_again_after_the_erasing():
    """"∓" in Cambria Math claims five lines' height: any erasing across its column took it, however thin, so
    the paragraph above stayed in English ("18. ♔xb2 ♘g6 19. exf7+ ♔h8∓]" under "[Obviously the knight …")."""
    from ratica.layout import _spare_neighbours, _write_again
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((40, 100), "Obviously not correct", fontname="helv", fontsize=11)
    page.insert_font(fontname="tall", fontbuffer=tall_font())
    page.insert_text((40, 113.5), "19. exf7+ Kh8", fontname="helv", fontsize=11)
    page.insert_text((120, 113.5), "±", fontname="tall", fontsize=11)
    box = pymupdf.Rect(38, 90, 300, 102)
    spared, stuck, again = _spare_neighbours(doc, page, [box], [box])
    assert not stuck and spared == [box] and len(again) == 1
    for r in spared:
        page.add_redact_annot(r, fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    assert "±" not in page.get_text()  # what the erasing alone does
    _write_again(page, again)
    doc = pymupdf.open("pdf", doc.tobytes())
    words = [(w[4], round(w[0]), round(w[3])) for w in doc[0].get_text("words")]
    assert "Obviously" not in [w for w, _, _ in words]
    sign = [c for b in doc[0].get_text("rawdict")["blocks"] for l in b["lines"] for s in l["spans"]
            for c in s["chars"] if c["c"] == "±"]
    assert len(sign) == 1 and abs(sign[0]["origin"][0] - 120) < 0.1 and abs(sign[0]["origin"][1] - 113.5) < 0.1


def test_a_sign_of_a_font_with_one_byte_codes_is_not_written_again():
    """Only two-byte codes that are the font's glyph numbers can be written again as they were."""
    from ratica.layout import _glyph_codes
    page = pymupdf.open().new_page(width=400, height=300)
    page.insert_text((40, 100), "+-", fontname="helv", fontsize=11)
    assert not _glyph_codes(page)


def test_a_text_moved_over_by_its_label_is_not_reported_as_left_out(tmp_path):
    book = _label_page(tmp_path)
    label, para = book.blocks[0], book.blocks[1]
    tr = {label.id: "Montag der Woche", para.id: "Die Bibliothek eröffnete einen neuen Lesesaal für die Fakultät."}
    unplaced = {}
    page = pymupdf.open(write_layout_pdf(book, tr, tmp_path / "out.pdf", unplaced))[0]
    assert page.search_for("Bibliothek")  # written on the page …
    assert unplaced == {}  # … so the review does not say it did not fit


def test_the_throwaway_page_does_not_grow_without_end():
    """Each text measured embeds its fonts again; a document that only grew made a 2170-page book slower page
    after page."""
    from ratica import layout
    for _ in range(400):
        layout._fit("<p>Die Bibliothek eröffnete einen Lesesaal.</p>", "* {font-size: 10pt;}",
                    pymupdf.Rect(50, 50, 300, 200))
    assert layout._scratch.xref_length() <= layout.SCRATCH_OBJECTS + 50


def _moves_after_comment(tmp_path):
    """A justified comment whose last line ends early, and the moves in bold that go on from it on that line and
    the next: two blocks of one text. The wide spaces of the last line part it into pieces, as in the book."""
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    reg, bold = pymupdf.Font("tiro"), pymupdf.Font("tibo")

    def justified(y, words, fonts=None):
        fonts = fonts or [reg] * len(words)
        width = sum(f.text_length(w, 12) for f, w in zip(fonts, words))
        gap, x = (200 - width) / (len(words) - 1), 72
        for f, w in zip(fonts, words):
            tw.append((x, y), w, font=f, fontsize=12)
            x += f.text_length(w, 12) + gap

    justified(100, "un poco más que clara.] 25.Cxc5".split())
    justified(114, "Dxc5 26.g5 La después de que las".split())
    justified(128, "blancas ganan una pieza, es comple-".split())
    justified(142, ["tamente", "ganadora.", "26...Txe1"], [reg, reg, bold])
    tw.append((72, 156), "27.Txe1 Df5", font=bold, fontsize=12)
    tw.write_text(page)
    doc.save(tmp_path / "moves.pdf")
    return extract(tmp_path / "moves.pdf")


def _overlapping_lines(page):
    lines = [(pymupdf.Rect(l["bbox"]), "".join(s["text"] for s in l["spans"]).strip())
             for b in page.get_text("dict")["blocks"] for l in b.get("lines", [])]
    return [(ta, tb) for i, (a, ta) in enumerate(lines) for b, tb in lines[i + 1:]
            if ta.strip() and tb.strip() and not (a & b).is_empty and (a & b).height > 0.5 * min(a.height, b.height)
            and (a & b).width > 5]


def test_moves_that_go_on_from_a_comment_are_written_with_it_not_over_it(tmp_path):
    """Written apart, the comment's translation took its whole box and the moves were set over its last line
    ("é completamente ganhadora" under "26...Txe1")."""
    book = _moves_after_comment(tmp_path)
    comment, moves = book.blocks
    assert moves.text == "26...Txe1 27.Txe1 Df5" and moves.parts[0].bold
    tr = {comment.id: "e um pouco mais que clara.] 25.Cxc5 Dxc5 26.g5 Depois que as brancas ganham uma peça, "
                      "a posição é completamente ganhadora.",
          moves.id: "26...Rxe1 27.Rxe1 Qf5"}
    unplaced = {}
    page = pymupdf.open(write_layout_pdf(book, tr, tmp_path / "out.pdf", unplaced))[0]
    assert unplaced == {}
    assert _overlapping_lines(page) == []
    words = [w[4] for w in page.get_text("words")]
    assert words[-3:] == ["26...Rxe1", "27.Rxe1", "Qf5"]  # after the comment, in reading order
    fonts = {s["font"] for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]
             if "Qf5" in s["text"] or "Rxe1" in s["text"]}
    assert fonts and all("Bold" in f for f in fonts)  # the moves keep their bold inside the comment's text


def _part(rect, lines=1, size=10.0, bold=False, boxes=None):
    from ratica.docmodel import Part
    return Part(page=1, rect=rect, size=size, bold=bold, lines=lines, boxes=boxes or [rect])


def test_texts_that_flow_on_are_told_from_texts_side_by_side():
    from ratica.layout import _flows_on
    para = _part((72, 88, 300, 126), lines=3, boxes=[(72, 88, 300, 101), (72, 101, 300, 114), (72, 114, 180, 126)])
    assert _flows_on(para, _part((190, 114, 300, 140), lines=2, bold=True), "… winning.") == "line"
    title = _part((72, 88, 300, 100))
    assert _flows_on(title, _part((72, 101, 110, 113)), "The positional sacrifice of the", label=True) == "next"
    # Text that stays as it is between them parts them: "… largo.] 9.0-0" / "[Generalmente …", or the moves
    # that start the next line before the text goes on ("13.Axf6" / "[Interesante …").
    assert _flows_on(para, _part((190, 114, 300, 140), lines=2, bold=True), "… winning") == "line"
    assert _flows_on(para, _part((200, 114, 300, 140), lines=2, bold=True), "… winning",
                     stays=[pymupdf.Rect(182, 114, 198, 126)]) == ""
    full = _part((72, 88, 300, 126), lines=3, boxes=[(72, 88, 300, 101), (72, 101, 300, 114), (72, 114, 300, 126)])
    below = _part((72, 127, 300, 152), lines=2, boxes=[(110, 127, 300, 139), (72, 139, 300, 152)])
    assert _flows_on(full, below, "… 12.Ah4 De7") == "next"
    assert _flows_on(full, below, "… 12.Ah4 De7", stays=[pymupdf.Rect(72, 127, 105, 139)]) == ""
    # Joined, the text is written from the left of the two: what stays before the first line of the one that
    # follows would be written over ("Responder" / "¿Cuántas" / "piezas puedo incorporar al ataque?").
    word = _part((163, 371, 220, 384), bold=True)
    rest = _part((85, 371, 280, 398), lines=2, bold=True, boxes=[(241, 371, 280, 384), (85, 384, 280, 398)])
    assert _flows_on(word, rest, "¿Cuántas") == "line"
    assert _flows_on(word, rest, "¿Cuántas", stays=[pymupdf.Rect(85, 371, 142, 384)]) == ""
    # Text in the column beside them, on the same lines, is no text between them.
    beside = [pymupdf.Rect(320, 114, 500, 126), pymupdf.Rect(320, 127, 500, 139)]
    assert _flows_on(full, below, "… 12.Ah4 De7", stays=beside) == "next"
    assert _flows_on(para, _part((190, 114, 300, 140), lines=2, bold=True), "… winning", stays=beside) == "line"
    inside = [pymupdf.Rect(250, 101, 290, 113)]
    assert _flows_on(para, _part((72, 127, 300, 152), lines=2), "… winning", stays=inside) == ""
    # A narrow text reaches its own right edge on every line: the line under it is no line it wraps onto.
    date = _part((28, 93, 143, 121), lines=2, bold=True, boxes=[(28, 93, 89, 106), (28, 108, 143, 121)])
    assert _flows_on(date, _part((28, 122, 273, 143), bold=True), "Clase: 18 Fecha: 12/1/2001") == ""
    # The line under a label goes on under its words, and a tall font's box reaches into it.
    tall = _part((28, 122, 273, 143), bold=True)
    assert _flows_on(tall, _part((72, 136, 105, 149), bold=True), "Título: Ataque al enroque. El sacrificio",
                     label=True) == "next"
    # Nor is a title continued by the paragraph under it.
    assert _flows_on(tall, _part((72, 136, 105, 149)), "Título: Ataque al enroque. El sacrificio", label=True) == ""
    # Two cells of a table, one over the other, are not one text.
    assert _flows_on(_part((72, 88, 120, 100)), _part((72, 101, 115, 113)), "Name", label=True) == ""
    # A text that ends its sentence is not continued by the line below it.
    assert _flows_on(title, _part((72, 101, 110, 113)), "The positional sacrifice.", label=True) == ""
    # A label and the text beside it are the business of _inline_labels.
    assert _flows_on(_part((72, 88, 100, 100)), _part((104, 88, 300, 112), lines=2), "Mon", label=True) == ""


def test_text_a_form_field_draws_is_left_as_it_is_not_written_over(tmp_path):
    """A field at the foot of the page ("Registrado a: …", the buyer's name) draws its text over the page: its
    translation was written over it, as nothing can erase it."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 120, 400, 200), LONG_EN, fontname="tiro", fontsize=11)
    field = pymupdf.Widget()
    field.field_type, field.field_name = pymupdf.PDF_WIDGET_TYPE_TEXT, "UserData"
    field.rect, field.field_value = pymupdf.Rect(72, 780, 400, 800), "Registered to: Jane Roe"
    field.text_font, field.text_fontsize = "Helv", 10
    page.add_widget(field)
    note = page.add_freetext_annot(pymupdf.Rect(72, 700, 400, 730), "Copying this book is not allowed.",
                                   fontsize=10)
    note.update()
    doc.save(tmp_path / "src.pdf")
    book = extract(tmp_path / "src.pdf")
    assert [b.text for b in book.blocks] == [LONG_EN]
    out = pymupdf.open(write_layout_pdf(book, translate_all(book, {LONG_EN: LONG_TR}), tmp_path / "out.pdf"))[0]
    assert _overlapping_lines(out) == []
    assert "Registered to: Jane Roe" in out.get_text() and "Hash tabloları" in out.get_text()


def test_pieces_with_another_text_between_them_are_not_joined():
    """The second part of a paragraph runs under a remark that starts at the end of its first line: joined, the
    paragraph's place was cut short at the remark, and the whole paragraph stayed in the source language."""
    from ratica.docmodel import Block
    from ratica.layout import _join_flowing
    first = _part((322, 390, 568, 470), lines=6, boxes=[(322, 390, 568, 403), (322, 457, 568, 470)])
    second = _part((322, 470, 568, 778), lines=21, boxes=[(322, 470, 556, 484), (322, 764, 568, 778)])
    remark = _part((322, 470, 568, 510), lines=3, boxes=[(562, 470, 568, 484), (322, 497, 568, 510)])
    para = Block(id="b1", kind="paragraph", text="x", page=1)
    note = Block(id="b2", kind="paragraph", text="y", page=1)
    para.parts = [first, second]
    out, joined, _ = _join_flowing([(first, "As pretas", para), (second, "vão complicando", para),
                                    (remark, "[42...Tc4]", note)])
    assert [len(j) for j in joined] == [1, 1, 1]


def test_text_that_stays_at_the_end_of_a_line_parts_it_from_the_line_below():
    from ratica.layout import _flows_on
    title, below = _part((72, 88, 260, 100)), _part((72, 101, 290, 113))
    assert _flows_on(title, below, "The positional sacrifice of the") == "next"
    assert _flows_on(title, below, "The positional sacrifice of the", stays=[pymupdf.Rect(262, 88, 285, 100)]) == ""


def test_a_part_without_letters_of_its_own_keeps_its_boxes():
    """Text read in a picture, a part with no line boxes and a line no letter of the page stands in stay as they
    came."""
    from ratica.docmodel import Part
    from ratica.layout import Ink, _true_lines
    ink = Ink(pymupdf.Rect(40, 36, 200, 98), pymupdf.Rect(40, 49, 200, 63.85), 60)
    picture = Part(page=1, rect=(40, 36, 200, 98), size=11, boxes=[(40, 36, 200, 98)], fill=0xFFFFFF)
    assert _true_lines(picture, [ink]) is picture
    bare = Part(page=1, rect=(40, 36, 200, 98), size=11)
    assert _true_lines(bare, [ink]) is bare
    empty = Part(page=1, rect=(40, 36, 200, 124), size=11, lines=2, boxes=[(40, 36, 200, 98), (40, 100, 200, 124)])
    assert _true_lines(empty, [ink]) is empty


def test_a_line_of_blanks_is_no_obstacle():
    from ratica.layout import obstacles_on
    page = pymupdf.open().new_page(width=400, height=200)
    page.insert_text((40, 100), "Text", fontname="helv", fontsize=12)
    page.insert_text((40, 150), "    ", fontname="helv", fontsize=12)
    lines = obstacles_on(page).lines
    assert len(lines) == 1 and lines[0].y1 < 110


def test_a_centred_text_grows_as_far_left_as_right_short_of_what_stands_before_it():
    from ratica.layout import Obstacles, room_for
    page_rect, title = pymupdf.Rect(0, 0, 400, 300), pymupdf.Rect(150, 100, 250, 112)
    alone = Obstacles([], [])
    assert room_for(title, alone, page_rect, 1, grow_down=False, centred=True) == pymupdf.Rect(36, 100, 364, 112)
    number = Obstacles([pymupdf.Rect(40, 100, 120, 112)], [])
    assert room_for(title, number, page_rect, 1, grow_down=False, centred=True) == pymupdf.Rect(122, 100, 278, 112)


def test_a_line_of_the_paragraph_itself_does_not_cut_its_area():
    """Moves that stay, set on a line of the paragraph, are text of others inside its box, yet in one of its lines."""
    from ratica.docmodel import Part
    from ratica.layout import _own_area
    boxes = [(28, 144, 192, 155), (28, 167, 192, 179), (28, 180, 192, 191)]
    part = Part(page=1, rect=(28, 144, 192, 191), size=10, lines=3, boxes=boxes)
    assert _own_area(part, [pymupdf.Rect(120, 167, 192, 179)], []) == pymupdf.Rect(part.rect)


def test_erasing_a_line_keeps_the_letters_of_the_line_above_that_its_box_reaches_into():
    from ratica.layout import _spare_neighbours

    def page_with_two_lines():
        doc = pymupdf.open()
        page = doc.new_page(width=400, height=200)
        page.insert_text((40, 100), "Qxd4 b5 Bb7", fontname="helv", fontsize=12)
        page.insert_text((40, 110), "White has the bishop pair", fontname="helv", fontsize=12)
        return doc, page

    box = pymupdf.Rect(38, 100, 300, 115)  # the second line, reaching into the boxes of the first
    doc, page = page_with_two_lines()
    page.add_redact_annot(box, fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    assert page.get_text().split() == []  # what the plain removal did

    doc, page = page_with_two_lines()
    spared, stuck, again = _spare_neighbours(doc, page, [box], [box])
    assert not stuck and not again and spared[0].y0 > box.y0
    for r in spared:
        page.add_redact_annot(r, fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    assert page.get_text().split() == ["Qxd4", "b5", "Bb7"]


def test_a_rotated_sign_is_not_written_again():
    """Only letters on a horizontal line are put back by their codes."""
    from ratica.layout import _glyph_codes
    page = pymupdf.open().new_page(width=400, height=300)
    page.insert_font(fontname="tall", fontbuffer=tall_font())
    page.insert_text((120, 113.5), "±", fontname="tall", fontsize=11)
    page.insert_text((200, 200), "∓", fontname="tall", fontsize=11, rotate=90)
    assert list(_glyph_codes(page)) == ["±"]


def test_a_sign_whose_font_cannot_be_told_from_another_of_its_name_is_spared_instead():
    """Two fonts of one name: which of them set the sign is not known, so it cannot be written again by its code."""
    from ratica.layout import _spare_neighbours
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((40, 100), "Obviously not correct", fontname="helv", fontsize=11)
    page.insert_font(fontname="tall", fontbuffer=tall_font())
    page.insert_font(fontname="taller", fontbuffer=tall_font(3.2, -2.5))
    page.insert_text((40, 113.5), "19. exf7+ Kh8", fontname="helv", fontsize=11)
    page.insert_text((120, 113.5), "±", fontname="tall", fontsize=11)
    page.insert_text((140, 113.5), "±", fontname="taller", fontsize=11)
    box = pymupdf.Rect(38, 90, 300, 102)
    spared, stuck, again = _spare_neighbours(doc, page, [box], [box])
    assert not again and stuck == {0}


def test_the_dots_already_on_the_page_are_not_written_again():
    """A dot the erasing could not take (it has no width in the PDF) stays where it is: no second one over it."""
    from ratica.contents import Leader
    from ratica.layout import _characters, _write_dots
    page = pymupdf.open().new_page(width=400, height=200)
    page.insert_text((100, 100), ". . .", fontname="helv", fontsize=10)
    dots = [x for c, x, *_ in _characters(page) if c == "."]
    row = Leader(x0=dots[0], x1=dots[-1] + 3, pitch=dots[1] - dots[0], baseline=100, size=10, dots=dots)
    _write_dots(page, row, dots)
    assert [c for c, *_ in _characters(page)] == ["."] * 3
    _write_dots(page, row, [*dots, dots[-1] + row.pitch])
    assert [c for c, *_ in _characters(page)] == ["."] * 4


def test_bookmarks_to_named_places_and_other_files_keep_where_they_go(tmp_path):
    """Writing the whole outline again lost the named destinations (as LaTeX writes them), and a bookmark to another
    file stopped the PDF from being written at all."""
    doc = pymupdf.open(make_source(tmp_path / "src.pdf"))
    names, tree, root, first, second = (doc.get_new_xref() for _ in range(5))
    doc.update_object(names, f"<</Names[(sec1)[{doc[1].xref} 0 R/XYZ 72 500 null]]>>")
    doc.update_object(tree, f"<</Dests {names} 0 R>>")
    doc.xref_set_key(doc.pdf_catalog(), "Names", f"{tree} 0 R")
    doc.update_object(root, f"<</Type/Outlines/First {first} 0 R/Last {second} 0 R/Count 2>>")
    doc.update_object(first, f"<</Title(Chapter 1: Hash Tables)/Parent {root} 0 R/Next {second} 0 R"
                             "/A<</S/GoTo/D(sec1)>>>>")
    doc.update_object(second, f"<</Title(Answers)/Parent {root} 0 R/Prev {first} 0 R"
                              "/A<</S/GoToR/F(answers.pdf)/D[1/XYZ 0 700 0]>>>>")
    doc.xref_set_key(doc.pdf_catalog(), "Outlines", f"{root} 0 R")
    doc.save(tmp_path / "marked.pdf")
    book = extract(tmp_path / "marked.pdf")
    out = write_layout_pdf(book, translate_all(book, {"Chapter 1: Hash Tables": "Bölüm 1: Hash Tabloları"}),
                           tmp_path / "out.pdf")
    before, after = (pymupdf.open(p).get_toc(simple=False) for p in (tmp_path / "marked.pdf", out))
    assert [e[1] for e in after] == ["Bölüm 1: Hash Tabloları", "Answers"]
    assert [e[2] for e in after] == [e[2] for e in before] == [2, -1]
    assert after[1][3]["file"] == "answers.pdf"


def test_a_translation_without_spaces_is_shared_between_its_boxes():
    """Chinese has no blanks to split at: all of it went into the first box, and the second page stayed empty."""
    from ratica.docmodel import Part
    from ratica.layout import split_for_parts
    box = (0, 0, 100, 10)
    text = "白方的车控制着开放线，黑方的兵无法前进。因此白方有充足的时间走12.Nf3来加强进攻。"
    first, second = split_for_parts(text, [Part(1, box, chars=100), Part(2, box, chars=100)])
    assert first + second == text
    assert 0.35 < len(first) / len(text) < 0.65
    for share in range(5, 100, 5):  # no line starts with a closing sign, no move is cut in two
        first, second = split_for_parts(text, [Part(1, box, chars=share), Part(2, box, chars=100 - share)])
        assert second[0] not in "，。" and ("12.Nf3" in first or "12.Nf3" in second)


def test_text_that_reads_back_with_fewer_letters_still_fits():
    """Hindi is shaped, and a soft hyphen or a zero-width space draws nothing: read back, the text had fewer letters
    than were written, and was taken for one that did not fit however large its box."""
    from ratica.layout import _fit
    box = pymupdf.Rect(50, 50, 500, 500)
    css = "* { font-size: 11px; }"
    for text in ("स्थिति बोर्ड पर प्यादा", "As tabelas de disper\u200bsão guardam pa\u00adres."):
        assert _fit(text, css, box)[0] == 1.0
    assert _fit("स्थिति बोर्ड पर प्यादा " * 60, css, pymupdf.Rect(50, 50, 90, 60))[0] < 0.5


def test_a_label_in_another_script_is_as_large_as_a_latin_one(tmp_path):
    """The width of a label beside its text was measured with a font without Cyrillic or Greek: its box came out so
    narrow that "Понедельник" was written at 2.8 points."""
    book = _label_page(tmp_path)
    label = book.blocks[0]
    out = write_layout_pdf(book, {label.id: "Понедельник", book.blocks[1].id: "Библиотека открыла новый читальный зал."},
                           tmp_path / "out.pdf")
    sizes = _sizes(pymupdf.open(out)[0], "Понедельник")
    assert sizes and min(sizes) > 0.9 * label.parts[0].size


ANAND = ("This giant of the pieces has played 75 games at the highest level, winning 20 of them, losing only 6 and "
         "drawing the other 49. These are very good numbers when we say that he is a World Champion and that the "
         "tournaments he plays in are always the strongest ones of the year.")
ANAND_PT = ("Este gigante das peças jogou 75 partidas no mais alto nível, ganhando 20 delas, perdendo apenas 6 e "
            "empatando as outras 49. São números muito bons, se dissermos que ele é Campeão Mundial e que os torneios "
            "de que participa são sempre os mais fortes do ano.")


def around_photo(path, photo, watermark=False):
    """A paragraph with a photo at its top left: four short lines beside it, the others under it."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(photo, stream=png_bytes())
    words, y = ANAND.split(), 110.0
    while words:
        x = 72 if y > photo.y1 or watermark else photo.x1 + 6
        line = ""
        while words and pymupdf.get_text_length(f"{line} {words[0]}", "tiro", 11) < 300 - x:
            line = f"{line} {words.pop(0)}".strip()
        page.insert_text((x, y), line, fontname="tiro", fontsize=11)
        y += 13
    doc.save(path)
    return path


def test_a_translation_runs_around_the_photo_set_into_its_paragraph(tmp_path):
    """The paragraph's box covers the photo beside its first lines, and the translation was written across it."""
    photo = pymupdf.Rect(72, 100, 140, 152)
    book = extract(around_photo(tmp_path / "src.pdf", photo))
    assert [b.text for b in book.blocks if b.translatable] == [ANAND]
    page = pymupdf.open(write_layout_pdf(book, translate_all(book, {ANAND: ANAND_PT}), tmp_path / "out.pdf"))[0]
    words = page.get_text("words")
    assert " ".join(w[4] for w in words) == ANAND_PT
    # (a font's box is taller than its letters)
    assert not [w[4] for w in words if w[0] < photo.x1 - 1 and w[1] < photo.y1 - 4]
    assert min(w[0] for w in words if w[1] > photo.y1) < 75  # under the photo the lines are whole again


def test_a_picture_under_the_text_does_not_push_it_aside(tmp_path):
    """A watermark: the book's own lines run over it."""
    photo = pymupdf.Rect(72, 100, 140, 152)
    book = extract(around_photo(tmp_path / "src.pdf", photo, watermark=True))
    page = pymupdf.open(write_layout_pdf(book, translate_all(book, {ANAND: ANAND_PT}), tmp_path / "out.pdf"))[0]
    assert page.search_for("Este gigante")[0].x0 < 75


def test_a_paragraph_with_other_text_between_its_lines_flows_through_its_own(tmp_path):
    """Moves that stay stood on the paragraph's third line: its box was cut to the lines above, too small for the
    translation, and the whole paragraph stayed in the book's language."""
    from ratica.docmodel import Block, Book, Part
    doc = pymupdf.open()
    page = doc.new_page()
    lines = ["White recaptures on the square and Black", "then has the two central pawns, which is",
             "a good example of this interesting way", "of playing for the black pieces in general"]
    ys = [100, 126, 139, 152]
    for y, line in zip(ys, lines):
        page.insert_text((72, y + 10), line, fontname="tiro", fontsize=11)
    page.insert_text((72, 123), "12.Qe2 Nf6 13.Nf3 Be7 14.O-O O-O 15.Rd1", fontname="tiro", fontsize=11)
    page.draw_line((60, 168), (290, 168))
    page.draw_line((290, 90), (290, 168))
    doc.save(tmp_path / "src.pdf")
    boxes = [(72, y, 262, y + 13) for y in ys]
    part = Part(page=1, rect=(72, 100, 262, 165), size=11, serif=True, lines=4, chars=160, boxes=boxes)
    block = Block(id="b1", kind="paragraph", text=" ".join(lines), page=1, parts=[part])
    stays = Block(id="b2", kind="formula", text="12.Qe2 Nf6 13.Nf3 Be7 14.O-O O-O 15.Rd1", page=1, parts=[
        Part(page=1, rect=(72, 113, 280, 126), size=11, serif=True, lines=1, boxes=[(72, 113, 280, 126)])])
    book = Book(source=str(tmp_path / "src.pdf"), title="", blocks=[block, stays])
    pt = ("As brancas recapturam na casa e as pretas ficam então com os dois peões centrais, o que é um bom exemplo "
          "desta maneira interessante de jogar com as peças pretas em geral")
    unplaced = {}
    text = " ".join(pymupdf.open(write_layout_pdf(book, {"b1": pt}, tmp_path / "out.pdf", unplaced))[0]
                    .get_text().split())
    assert not unplaced
    assert "12.Qe2 Nf6 13.Nf3 Be7" in text and "As brancas recapturam" in text and "em geral" in text
    assert "White recaptures" not in text


@pytest.mark.parametrize("font, lines", [("helv", 2), ("helv", 3), ("tiro", 2), ("tiro", 4)])
def test_a_paragraph_that_opens_with_a_drop_capital_is_translated_whole(tmp_path, font, lines):
    """The large letter stayed on the page: its box covered the next line, and the opening of the chapter was left in
    the original, or the letter stood before the translation ("T O peão…")."""
    helv, lead, words = pymupdf.Font(font), 14, ("he passed pawn is a criminal that should be kept under lock and "
                                                 "key and mild measures are not sufficient at all " * 4).split()
    size = ((lines - 1) * lead + 0.7 * 11) / 0.7
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((50, 140 + (lines - 1) * lead), "T", fontname=font, fontsize=size)
        y, n = 140, 0
        while words:
            left, line = (53 + helv.text_length("T", size) if n < lines else 50), []
            while words and helv.text_length(" ".join([*line, words[0]]), 11) < 500 - left:
                line.append(words.pop(0))
            page.insert_text((left, y), " ".join(line), fontname=font, fontsize=11)
            y, n = y + lead, n + 1
        doc.save(tmp_path / "cap.pdf")
    book, unplaced = extract(tmp_path / "cap.pdf"), {}
    translations = {b.id: "O " + "peão passado é um criminoso " * 8 for b in book.blocks if b.translatable}
    out = write_layout_pdf(book, translations, tmp_path / "out.pdf", unplaced)
    with pymupdf.open(out) as doc:
        text = " ".join(doc[0].get_text().split())
        assert not unplaced and text.startswith("O peão passado") and "T" not in text and "criminal" not in text
        assert min(w[0] for w in doc[0].get_text("words")) < 52  # it takes the room of the letter


def test_the_text_beside_pictures_takes_the_widest_room():
    page = pymupdf.Rect(0, 0, 400, 100)
    left = pymupdf.Rect(100, 0, 150, 100)
    (band,) = bands(page, [left], 10, 12)
    assert (band.x0, band.x1) == (154, 400)
    (band,) = bands(page, [left, pymupdf.Rect(340, 0, 400, 100)], 10, 12)
    assert (band.x0, band.x1) == (154, 336)
    (band,) = bands(page, [pymupdf.Rect(300, 0, 350, 100)], 10, 12)
    assert (band.x0, band.x1) == (0, 296)
