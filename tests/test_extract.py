import re

import pymupdf
import pytest
from conftest import BODY, png_bytes, write_pages
from ratica.extract import extract


def kinds(book):
    return [(b.kind, b.text) for b in book.blocks]


def test_heading_is_detected_by_font_size(book_pdf):
    first = next(b for b in extract(book_pdf).blocks if b.kind != "header")
    assert first.kind == "heading"
    assert first.text == "Chapter 1: Hash Tables"


def test_body_text_is_one_paragraph(book_pdf):
    book = extract(book_pdf)
    assert ("paragraph", BODY) in kinds(book)


def test_monospace_text_is_code(book_pdf):
    book = extract(book_pdf)
    assert ("code", "table = {}  # empty dict") in kinds(book)


def test_running_headers_are_marked_and_page_numbers_dropped(book_pdf):
    blocks = extract(book_pdf).blocks
    assert all(b.kind == "header" for b in blocks if b.text == "A Small Book")
    assert not any(b.text.strip().isdigit() for b in blocks)


def test_blocks_keep_reading_order_and_page(book_pdf):
    book = extract(book_pdf)
    assert [b.page for b in book.blocks] == sorted(b.page for b in book.blocks)
    assert book.blocks[-1].page == 3


def test_hyphenated_line_breaks_are_joined(tmp_path):
    pdf = write_pages(tmp_path / "h.pdf", [[("The algorithm is deter-\nministic and fast.", "helv", 11, 90)]])
    assert extract(pdf).blocks[0].text == "The algorithm is deterministic and fast."


def test_running_header_with_section_name_and_page_number_is_dropped(tmp_path):
    sections = ["Background", "Input/output", "Variables"]
    pages = [[(f"1.{n + 1} • {s}     {n + 9}", "helv", 9, 30), ("Body text of the page.", "helv", 11, 90)]
             for n, s in enumerate(sections)]
    texts = [b.text for b in extract(write_pages(tmp_path / "r.pdf", pages)).blocks if b.kind != "header"]
    assert texts == ["Body text of the page."] * 3


def test_paragraph_split_across_pages_is_merged(tmp_path):
    pages = [[("The first part of a sentence that continues", "helv", 11, 90)],
             [("on the next page and ends here.", "helv", 11, 90)]]
    blocks = extract(write_pages(tmp_path / "s.pdf", pages)).blocks
    assert [b.text for b in blocks] == ["The first part of a sentence that continues on the next page and ends here."]


def test_a_running_head_between_the_halves_of_a_paragraph_does_not_split_it(tmp_path):
    sections = ["Background", "Input/output", "Variables"]
    pages = [[(f"1.{n + 1} \u2022 {s}     {n + 9}", "helv", 9, 30), (text, "helv", 11, 90)]
             for n, (s, text) in enumerate(zip(sections, ["The first part of a sentence that continues",
                                                            "on the next page and ends here.",
                                                            "Body text of the page."]))]
    blocks = extract(write_pages(tmp_path / "s.pdf", pages)).blocks
    assert [b.text for b in blocks if b.kind == "paragraph"] == [
        "The first part of a sentence that continues on the next page and ends here.", "Body text of the page."]
    assert len([b for b in blocks if b.kind == "header"]) == 3


def test_inline_code_in_a_paragraph_is_recorded_for_protection(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "The statement ", fontname="helv", fontsize=11)
    x = 72 + pymupdf.get_text_length("The statement ", fontname="helv", fontsize=11)
    page.insert_text((x, 100), 'print("Hi")', fontname="cour", fontsize=11)
    x += pymupdf.get_text_length('print("Hi")', fontname="cour", fontsize=11)
    page.insert_text((x, 100), " shows a greeting.", fontname="helv", fontsize=11)
    doc.save(tmp_path / "i.pdf")
    block = extract(tmp_path / "i.pdf").blocks[0]
    assert block.kind == "paragraph"
    assert block.text == 'The statement print("Hi") shows a greeting.'
    assert block.keep == ['print("Hi")']


def test_images_become_blocks_in_reading_order(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 72, 520, 120), "Text before the figure.", fontname="helv", fontsize=11)
    page.insert_image(pymupdf.Rect(72, 130, 312, 290), stream=png_bytes())
    page.insert_textbox(pymupdf.Rect(72, 300, 520, 350), "Text after the figure.", fontname="helv", fontsize=11)
    doc.save(tmp_path / "img.pdf")
    blocks = extract(tmp_path / "img.pdf").blocks
    assert [b.kind for b in blocks] == ["paragraph", "image", "paragraph"]
    assert blocks[1].image and blocks[1].width == 240


def test_tiny_images_are_ignored(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(72, 72, 80, 80), stream=png_bytes(8, 8))
    page.insert_textbox(pymupdf.Rect(72, 100, 520, 150), "Only text.", fontname="helv", fontsize=11)
    doc.save(tmp_path / "tiny.pdf")
    assert [b.kind for b in extract(tmp_path / "tiny.pdf").blocks] == ["paragraph"]


def test_bullet_lines_become_separate_list_items(tmp_path):
    text = "• Name two examples of computer\nprograms in everyday life.\n• Explain why Python is a good choice."
    blocks = extract(write_pages(tmp_path / "l.pdf", [[(text, "notos", 11, 90)]])).blocks
    assert [(b.kind, b.marker, b.text) for b in blocks] == [
        ("item", "•", "Name two examples of computer programs in everyday life."),
        ("item", "•", "Explain why Python is a good choice."),
    ]


def test_lettered_options_become_separate_items(tmp_path):
    text = "How many types of programs were described?\na. 3\nb. 4\nc. 5"
    blocks = extract(write_pages(tmp_path / "o.pdf", [[(text, "helv", 11, 90)]])).blocks
    assert [(b.kind, b.marker, b.text) for b in blocks] == [
        ("paragraph", "", "How many types of programs were described?"),
        ("item", "a.", "3"), ("item", "b.", "4"), ("item", "c.", "5"),
    ]


def test_symbol_font_text_is_a_formula_and_not_translated(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 72, 520, 100), "Speedup = 1 / (1 - f)", fontname="symb", fontsize=11)
    page.insert_textbox(pymupdf.Rect(72, 110, 520, 150), "Amdahl's law limits the speedup.", fontname="helv",
                        fontsize=11)
    doc.save(tmp_path / "f.pdf")
    blocks = extract(tmp_path / "f.pdf").blocks
    assert blocks[0].kind == "formula" and not blocks[0].translatable
    assert blocks[1].kind == "paragraph"


def test_private_use_characters_keep_the_block_untranslated():
    from ratica.extract import has_unmapped_chars
    assert has_unmapped_chars("CPU time = count  cycles")
    assert has_unmapped_chars("broken � glyph")
    assert has_unmapped_chars("Instruction count \x02 Clock cycles")  # a math font's × read as a control code
    assert not has_unmapped_chars("Işık × π ≈ 3.14\ttab")


def _write_spans(page, x, y, spans):
    """spans: (text, fontname, size, dy); dy shifts the baseline (subscripts go down)."""
    for text, font, size, dy in spans:
        page.insert_text((x, y + dy), text, fontname=font, fontsize=size)
        x += pymupdf.get_text_length(text, fontname=font, fontsize=size)


def test_text_with_subscripts_is_a_formula(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    _write_spans(page, 72, 100, [("Speedup", "tiro", 11, 0), ("overall", "tiro", 7, 3), (" = Execution time", "tiro", 11, 0),
                                  ("old", "tiro", 7, 3), (" / Execution time", "tiro", 11, 0), ("new", "tiro", 7, 3)])
    page.insert_textbox(pymupdf.Rect(72, 150, 520, 200), "Amdahl's law limits the speedup of a program.",
                        fontname="tiro", fontsize=11)
    doc.save(tmp_path / "sub.pdf")
    blocks = extract(tmp_path / "sub.pdf").blocks
    assert blocks[0].kind == "formula"
    assert blocks[-1].kind == "paragraph"


def test_one_footnote_mark_does_not_make_a_paragraph_a_formula(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    _write_spans(page, 72, 100, [("Moore's law has slowed down in recent years, as many authors note", "tiro", 11, 0),
                                  ("1", "tiro", 7, -4), (".", "tiro", 11, 0)])
    doc.save(tmp_path / "fn.pdf")
    assert extract(tmp_path / "fn.pdf").blocks[0].kind == "paragraph"


def test_fraction_parts_next_to_a_formula_stay_with_it(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((200, 92), "Execution time", fontname="tiro", fontsize=9)   # numerator
    page.insert_text((72, 100), "Speedup = \x02", fontname="tiro", fontsize=11)   # the line with the unmapped sign
    page.insert_text((200, 110), "Execution time", fontname="tiro", fontsize=9)  # denominator
    page.insert_textbox(pymupdf.Rect(72, 160, 520, 200), "A normal paragraph far below the formula.",
                        fontname="tiro", fontsize=11)
    doc.save(tmp_path / "frac.pdf")
    kinds = {b.text: b.kind for b in extract(tmp_path / "frac.pdf").blocks}
    assert kinds.get("Execution time") in ("formula", None)  # merged into the formula or marked as one
    assert all(k == "formula" for t, k in kinds.items() if "Execution" in t or "Speedup" in t)
    assert kinds["A normal paragraph far below the formula."] == "paragraph"


def test_blocks_remember_their_box_and_style(tmp_path):
    pdf = write_pages(tmp_path / "s.pdf", [[("A serif paragraph.", "tiro", 11, 90)]])
    part = extract(pdf).blocks[0].parts[0]
    assert part.page == 1 and part.serif and round(part.size) == 11
    assert pymupdf.Rect(part.rect).y0 >= 88


def test_font_name_decides_serif_before_the_unreliable_flag():
    from ratica.extract import looks_serif
    assert not looks_serif("NotoSans-Regular", flags=4)
    assert not looks_serif("ABCDEF+Arial-BoldMT", flags=4)
    assert looks_serif("MMADLM+Times-Roman", flags=0)
    assert looks_serif("NotoSerif-Italic", flags=0)
    assert looks_serif("GCIIFE+AdvOTce3d9a73", flags=4)  # obfuscated name: trust the flag
    assert not looks_serif("GCIIFE+AdvOTce3d9a73", flags=0)


def test_font_name_marks_bold():
    from ratica.extract import looks_bold
    assert looks_bold("NotoSans-Bold", flags=0)
    assert looks_bold("Avenir-Heavy", flags=0)
    assert not looks_bold("NotoSans-Regular", flags=0)
    assert looks_bold("X+AdvOT123", flags=16)


def test_fonts_that_are_mostly_symbols_are_math_fonts():
    from ratica.extract import symbolic_fonts
    spans = [("AdvP4C4E74", "¼"), ("AdvP4C4E74", "ð"), ("AdvP4C4E74", "Þ"), ("AdvP4C4E74", "¼ "),
             ("Times-Roman", "Execution time of the program"), ("Times-Roman", "costs ¼ of the budget"),
             ("MathematicalPi-One", "\x02")]
    assert symbolic_fonts(spans) == {"AdvP4C4E74", "MathematicalPi-One"}


def test_misencoded_math_signs_make_a_formula():
    from ratica.extract import MISENCODED_MATH
    assert MISENCODED_MATH.search("n ¼ Execution time")
    assert not MISENCODED_MATH.search("Execution time of the program")


def test_vertical_text_is_left_alone(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((300, 400), "A rotated figure label", fontname="helv", fontsize=9, rotate=90)
    page.insert_textbox(pymupdf.Rect(72, 72, 250, 120), "Normal text.", fontname="helv", fontsize=11)
    doc.save(tmp_path / "v.pdf")
    kinds = {b.text: b.kind for b in extract(tmp_path / "v.pdf").blocks}
    assert kinds["A rotated figure label"] == "figure"
    assert kinds["Normal text."] == "paragraph"


def test_running_headers_become_translatable_header_blocks(tmp_path):
    sections = ["Background", "Input/output", "Variables"]
    pages = [[(f"1.{n + 1} • {s}     {n + 9}", "notos", 9, 30), ("Body text of the page.", "helv", 11, 90),
              (str(n + 9), "helv", 9, 800)] for n, s in enumerate(sections)]
    blocks = extract(write_pages(tmp_path / "h.pdf", pages)).blocks
    headers = [b for b in blocks if b.kind == "header"]
    assert [b.text for b in headers] == [f"1.{n + 1} • {s} {n + 9}" for n, s in enumerate(sections)]
    assert all(b.translatable for b in headers)
    assert not any(b.text.strip().isdigit() for b in blocks)


def test_a_margin_label_on_the_first_line_is_its_own_block(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    tw.append((72, 100), "Example", font=pymupdf.Font("hebo"), fontsize=10)
    tw.append((140, 100), "Assume a small cache with the following", font=pymupdf.Font("tiro"), fontsize=10)
    tw.append((140, 112), "sizes and hit rates.", font=pymupdf.Font("tiro"), fontsize=10)
    tw.write_text(page)
    doc.save(tmp_path / "label.pdf")
    texts = [b.text for b in extract(tmp_path / "label.pdf").blocks]
    assert "Example" in texts
    assert "Assume a small cache with the following sizes and hit rates." in texts


def test_a_single_line_with_wide_gaps_splits_into_pieces(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    for x, label in ((80, "Model A cluster watts/node"), (260, "Model A 8 cores watts"),
                     (420, "Model B 8 cores watts")):
        tw.append((x, 100), label, font=pymupdf.Font("helv"), fontsize=8)
    tw.write_text(page)
    doc.save(tmp_path / "legend.pdf")
    texts = [b.text for b in extract(tmp_path / "legend.pdf").blocks]
    assert texts == ["Model A cluster watts/node", "Model A 8 cores watts", "Model B 8 cores watts"]


def test_block_ids_are_stable_across_runs(book_pdf):
    assert [b.id for b in extract(book_pdf).blocks] == [b.id for b in extract(book_pdf).blocks]


def _write_rows(path, rows):
    """rows: list of (y, [(x, text, font), ...]) written with one TextWriter, so PyMuPDF sees one block."""
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    for y, cells in rows:
        for x, text, font in cells:
            tw.append((x, y), text, font=pymupdf.Font(font), fontsize=10)
    tw.write_text(page)
    doc.save(path)
    return path


def test_contents_rows_become_one_block_per_cell(tmp_path):
    pdf = _write_rows(tmp_path / "toc.pdf", [
        (100, [(100, "A.1", "hebo"), (130, "Introduction", "helv"), (455, "A-2", "helv")]),
        (114, [(100, "A.2", "hebo"), (130, "Resizing a Hash Table While Readers", "helv"), (455, "A-3", "helv")]),
        (128, [(130, "Keep Working", "helv"), (455, "A-9", "helv")]),
    ])
    blocks = extract(pdf).blocks
    texts = [b.text for b in blocks if b.translatable]
    assert texts == ["Introduction", "Resizing a Hash Table While Readers Keep Working"]
    assert {b.text for b in blocks if not b.translatable} == {"A.1", "A.2", "A-2", "A-3", "A-9"}


def test_a_wrapped_cell_continues_on_the_next_row(tmp_path):
    pdf = _write_rows(tmp_path / "wrap.pdf", [
        (100, [(100, "Appendix C", "helv"), (170, "Resizing a hash table while", "hebo")]),
        (114, [(170, "readers keep working", "hebo")]),
        (128, [(170, "by Ada Writer", "heit")]),
    ])
    texts = [b.text for b in extract(pdf).blocks if b.translatable]
    assert texts == ["Appendix C", "Resizing a hash table while readers keep working", "by Ada Writer"]


def test_words_in_separate_spans_keep_their_spaces(tmp_path):
    pdf = _write_rows(tmp_path / "sp.pdf", [(100, [(100, "Instruction", "helv"), (148, "Set", "helv")])])
    assert extract(pdf).blocks[0].text == "Instruction Set"


def test_a_line_in_another_style_is_not_joined_to_the_block_above(tmp_path):
    pdf = _write_rows(tmp_path / "by.pdf", [(100, [(100, "Hash Functions", "hebo")]),
                                            (130, [(100, "by Ada Writer", "heit")])])
    assert [b.text for b in extract(pdf).blocks] == ["Hash Functions", "by Ada Writer"]


def test_first_line_indent_starts_a_new_paragraph(tmp_path):
    pdf = _write_rows(tmp_path / "ind.pdf", [
        (100, [(84, "Chapter 3 explains how hash tables grow when", "tiro")]),
        (112, [(72, "they fill up here.", "tiro")]),
        (124, [(84, "Chapter 4 covers sorting algorithms and", "tiro")]),
        (136, [(72, "their typical running times.", "tiro")]),
    ])
    blocks = extract(pdf).blocks
    assert [b.text for b in blocks] == ["Chapter 3 explains how hash tables grow when they fill up here.",
                                        "Chapter 4 covers sorting algorithms and their typical running times."]
    assert 10 < blocks[0].parts[0].indent < 14


def test_bullet_glyph_in_its_own_span_stays_outside_the_item_box(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="notos", fontbuffer=pymupdf.Font("notos").buffer)
    page.insert_text((100, 100), "•", fontname="notos", fontsize=10)
    page.insert_text((114, 100), "Hash Tables: Chapter 2 and Chapter 5", fontname="helv", fontsize=10)
    doc.save(tmp_path / "bullet.pdf")
    item = next(b for b in extract(tmp_path / "bullet.pdf").blocks if b.translatable)
    assert item.kind == "item" and item.text == "Hash Tables: Chapter 2 and Chapter 5"
    assert item.parts[0].rect[0] >= 113 and not item.parts[0].marker_in_box


def test_page_references_and_symbols_are_not_translated(tmp_path):
    pdf = _write_rows(tmp_path / "hdr.pdf", [(100, [(38, "xiv", "hebo"), (61, "■", "helv"), (76, "Contents", "helv")])])
    blocks = extract(pdf).blocks
    assert [b.text for b in blocks if b.translatable] == ["Contents"]


def test_font_shape_decides_serif_and_bold_when_the_name_says_nothing(tmp_path):
    from ratica.extract import font_shapes
    doc = pymupdf.open()
    page = doc.new_page()
    for n, (alias, font) in enumerate((("fa", "tiro"), ("fb", "helv"), ("fc", "hebo"))):
        page.insert_font(fontname=alias, fontbuffer=pymupdf.Font(font).buffer)
        page.insert_text((72, 100 + 20 * n), "Hello world", fontname=alias, fontsize=11)
    doc.save(tmp_path / "shapes.pdf")
    doc = pymupdf.open(tmp_path / "shapes.pdf")
    names = {f[3].split("+")[-1]: f[3] for f in doc.get_page_fonts(0)}
    shapes = font_shapes(doc)
    by_look = sorted(shapes[n] for n in names)
    assert by_look == [(False, False), (False, True), (True, False)]


def test_obfuscated_font_names_still_tell_bold_and_italic():
    from ratica.extract import looks_bold, looks_italic
    assert looks_bold("AdvOT3b30f6db.B", flags=4)
    assert looks_italic("AdvOTc0286d31.I", flags=4)
    assert not looks_bold("AdvOTab62ddd1+20", flags=4)


def test_an_accent_drawn_as_its_own_glyph_is_dropped():
    from ratica.extract import drop_accents

    def span(x0, x1, text, font="AdvOTbody"):
        return {"bbox": (x0, 100, x1, 110), "text": text, "font": font, "size": 10, "flags": 4, "color": 0,
                "origin": (x0, 108)}
    spans = [span(192, 315, "written by Ada Writer and Ren"), span(314, 320, "", "AdvP4C4E59"),
             span(315, 319, "e"), span(319, 323, " "), span(323, 349, "Example")]
    assert "".join(s["text"] for s in drop_accents(spans)) == "written by Ada Writer and Rene Example"
    lone = [span(100, 140, "x "), span(141, 147, "", "AdvP4C4E59"), span(149, 160, " y")]
    assert len(drop_accents(lone)) == 3  # not over a letter: a real symbol


def test_a_title_wrapped_onto_a_row_with_a_page_number_continues(tmp_path):
    pdf = _write_rows(tmp_path / "wrap2.pdf", [
        (100, [(100, "C.5", "hebo"), (130, "Resizing a Hash Table While Readers", "helv")]),
        (114, [(130, "Keep Working", "helv"), (455, "C-45", "helv")]),
    ])
    texts = [b.text for b in extract(pdf).blocks if b.translatable]
    assert texts == ["Resizing a Hash Table While Readers Keep Working"]


def test_a_font_that_sets_another_alphabet_is_not_a_math_font():
    """Kalinichenko's Fischer book: its Russian text, in PragmaticaCTT, was taken for a formula and not translated."""
    from ratica.extract import symbolic_fonts
    spans = [("PragmaticaCTT-Regular", "Гениальный шахматист Бобби Фишер не оставил учебника"),
             ("GreekFont", "Ο σκακιστής"), ("TurkishFont", "şah çekti, ölüm"),
             ("AdvP4C4E74", "¼ ð Þ")]
    assert symbolic_fonts(spans) == {"AdvP4C4E74"}


def test_a_font_used_mostly_for_numbers_is_not_a_math_font():
    from ratica.extract import symbolic_fonts
    spans = [("AdvOTnum", "A.1"), ("AdvOTnum", "1.10"), ("AdvOTnum", "2.3"), ("AdvOTnum", "Appendix D")]
    assert symbolic_fonts(spans) == set()


def test_a_symbol_with_no_character_code_is_recognised_by_its_shape(tmp_path):
    from ratica.extract import identify_glyph
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((100, 100), "×", fontname="tiro", fontsize=10)
    span = {"bbox": tuple(pymupdf.Rect(99, 90, 108, 102)), "font": "AdvP4C4E74", "text": "\x01"}
    assert identify_glyph(page, span) == "×"
    blank = {"bbox": (300, 300, 308, 310), "font": "AdvP4C4E74", "text": "\x02"}
    assert identify_glyph(page, blank) is None


def test_a_recognised_symbol_in_a_sentence_keeps_the_sentence_translatable(tmp_path, monkeypatch):
    import ratica.extract as ex
    monkeypatch.setattr(ex, "identify_glyph", lambda page, span: "×")
    doc = pymupdf.open()
    page = doc.new_page()
    tiro, helv = pymupdf.Font("tiro"), pymupdf.Font("helv")  # helv sets only the unreadable sign here
    for y, parts in ((100, ("In our small test we filled a grid of 4", "¼", "4 cells before we sorted the rows.")),
                     (200, ("a", "¼", "b"))):
        tw = pymupdf.TextWriter(page.rect)
        x = tw.append((72, y), parts[0], font=tiro, fontsize=10)[1].x
        x = tw.append((x, y), parts[1], font=helv, fontsize=10)[1].x
        tw.append((x, y), parts[2], font=tiro, fontsize=10)
        tw.write_text(page)
    doc.save(tmp_path / "x.pdf")
    kinds = [(b.kind, b.text) for b in extract(tmp_path / "x.pdf").blocks]
    assert ("paragraph", "In our small test we filled a grid of 4×4 cells before we sorted the rows.") in kinds
    assert ("formula", "a×b") in kinds  # too short to be a sentence: an equation


def test_a_short_title_is_not_continued_by_the_next_row(tmp_path):
    pdf = _write_rows(tmp_path / "toc2.pdf", [
        (100, [(100, "A.1", "hebo"), (130, "A Worked Example: Building a Small Cache Library", "helv"),
               (455, "A-33", "helv")]),
        (114, [(100, "A.2", "hebo"), (130, "Further Reading and Notes", "helv"), (455, "A-47", "helv")]),
        (128, [(130, "Exercises by Ada Writer", "helv"), (455, "A-47", "helv")]),
    ])
    texts = [b.text for b in extract(pdf).blocks if b.translatable]
    assert texts[-2:] == ["Further Reading and Notes", "Exercises by Ada Writer"]


def test_mixed_styles_use_the_plain_style_unless_nearly_all_text_has_it(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    x = tw.append((72, 100), "Sorting Basics:", font=pymupdf.Font("tiit"), fontsize=10)[1].x
    tw.append((x, 100), " Chapter 3", font=pymupdf.Font("tiro"), fontsize=10)
    tw.write_text(page)
    doc.save(tmp_path / "mixed.pdf")
    part = extract(tmp_path / "mixed.pdf").blocks[0].parts[0]
    assert not part.italic


def test_ragged_paragraphs_are_not_marked_justified(tmp_path):
    pdf = _write_rows(tmp_path / "rag.pdf", [
        (100, [(72, "New information and communications technologies, in particular", "helv")]),
        (112, [(72, "high-speed Internet, are changing the way", "helv")]),
        (124, [(72, "companies do business and deliver public services.", "helv")]),
    ])
    assert not extract(pdf).blocks[0].parts[0].justified


def test_subscripts_do_not_decide_the_font_size_and_make_a_formula(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    x = tw.append((90, 200), "Power", font=pymupdf.Font("tiit"), fontsize=10)[1].x
    tw.append((x, 203), "dynamic", font=pymupdf.Font("tiit"), fontsize=7)
    tw.write_text(page)
    doc.save(tmp_path / "sub.pdf")
    block = extract(tmp_path / "sub.pdf").blocks[0]
    assert block.kind == "formula" and block.parts[0].size == 10


def test_straight_quotes_become_curly_when_the_source_uses_curly_ones():
    from ratica.queue import _clean
    assert _clean("“A classic” he said.", '"Bir klasik" dedi.') == "“Bir klasik” dedi."
    assert _clean('"Plain" quotes.', '"Düz" tırnak.') == '"Düz" tırnak.'


def test_two_rows_split_by_a_bar_of_dashes_are_a_formula(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    for y, x, text in ((450, 370, "Bytes Read From Disk"), (456, 368, "-" * 30), (462, 375, "Bytes Requested")):
        tw.append((x, y), text, font=pymupdf.Font("tiro"), fontsize=8)
    tw.write_text(page)
    doc.save(tmp_path / "frac.pdf")
    assert {b.kind for b in extract(tmp_path / "frac.pdf").blocks} == {"formula"}


def test_office_sans_fonts_are_not_serif_even_when_flagged():
    from ratica.extract import looks_serif
    assert not looks_serif("Aptos", flags=4)
    assert not looks_serif("ABCDEF+Aptos-Bold", flags=20)


def test_trailing_blanks_do_not_cut_the_last_letter_off_a_box(tmp_path):
    from ratica.extract import _ink_rect
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((73, 100), "Monday  ", fontname="hebo", fontsize=11)
    span = page.get_text("dict")["blocks"][0]["lines"][0]["spans"][0]
    assert span["text"] == "Monday  "
    assert _ink_rect(span).x1 >= 73 + pymupdf.get_text_length("Monday", "hebo", 11) - 0.5


def test_a_line_wrapping_back_under_an_inline_label_continues_the_sentence(tmp_path):
    pdf = _write_rows(tmp_path / "hang.pdf", [
        (100, [(73, "Monday", "hebo"), (118, "The library opened a new reading room for the", "helv")]),
        (114, [(73, "Faculty of Arts and its visiting students.", "helv")]),
        (140, [(73, "Friday", "hebo"), (118, "A short event.", "helv")]),
    ])
    texts = [b.text for b in extract(pdf).blocks if b.translatable]
    assert texts == ["Monday", "The library opened a new reading room for the Faculty of Arts and its visiting students.",
                     "Friday", "A short event."]


def test_a_bold_subject_does_not_cut_a_sentence_in_two(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    x = tw.append((72, 100), "OUR SCHOOL,", font=pymupdf.Font("hebo"), fontsize=11)[1].x
    tw.append((x + 8, 100), "moved up one place compared with the previous year.", font=pymupdf.Font("helv"), fontsize=11)
    tw.write_text(page)
    doc.save(tmp_path / "subj.pdf")
    texts = [b.text for b in extract(tmp_path / "subj.pdf").blocks if b.translatable]
    assert texts == ["OUR SCHOOL, moved up one place compared with the previous year."]


def test_a_wrapped_line_starting_with_a_number_is_not_a_list_item(tmp_path):
    text = "The survey placed the library at\n36. place, its best result so far."
    blocks = extract(write_pages(tmp_path / "num.pdf", [[(text, "helv", 11, 90)]])).blocks
    assert [(b.kind, b.text) for b in blocks] == [("paragraph", "The survey placed the library at 36. place, its best result so far.")]


def test_an_inline_label_set_apart_by_two_blanks_keeps_its_own_style(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    tw.append((73, 100), "Monday  ", font=pymupdf.Font("hebo"), fontsize=11)
    x = 73 + pymupdf.get_text_length("Monday  ", "hebo", 11)
    tw.append((x, 100), "The library opened a new reading room.", font=pymupdf.Font("helv"), fontsize=11)
    tw.write_text(page)
    doc.save(tmp_path / "lbl.pdf")
    assert [b.text for b in extract(tmp_path / "lbl.pdf").blocks] == ["Monday", "The library opened a new reading room."]


def test_a_number_set_apart_from_a_row_label_is_its_own_cell(tmp_path):
    pdf = _write_rows(tmp_path / "tbl.pdf", [(100, [(72, "Units.", "hebo"), (112, "1.258", "hebo"), (160, "1.397", "hebo")]),
                                              (114, [(72, "Count", "hebo")])])
    blocks = extract(pdf).blocks
    assert [b.text for b in blocks if b.translatable] == ["Units. Count"]
    assert {b.text for b in blocks if not b.translatable} == {"1.258", "1.397"}


def test_lines_that_do_not_overlap_side_to_side_are_not_one_paragraph(tmp_path):
    pdf = _write_rows(tmp_path / "far.pdf", [(100, [(420, "46", "hebo")]), (108, [(72, "Slice", "hebo")])])
    blocks = extract(pdf).blocks
    assert [b.text for b in blocks if b.translatable] == ["Slice"]


def test_a_lone_glyph_takes_no_text_beside_it(tmp_path):
    """A dingbat beside a game's heading becomes a formula, but it is no fraction: the text at its height stays."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "A mistake, after which the advantage passes to Black.", fontname="tiro", fontsize=10)
    page.insert_text((400, 100), "\x02", fontname="tiro", fontsize=10)
    doc.save(tmp_path / "glyph.pdf")
    kinds = {b.text: b.kind for b in extract(tmp_path / "glyph.pdf").blocks}
    assert kinds["A mistake, after which the advantage passes to Black."] == "paragraph"


def test_a_hyphen_of_a_move_square_or_file_at_the_line_end_stays(tmp_path):
    """"b2-b3", "the c4-pawn" and "the h-pawn" broken at the end of a line are not a word broken in two:
    "b2b3" would be another move, "hpawn" no word."""
    text = "White plays b2-\nb3 and then attacks the c4-\npawn, while the h-\npawn waits on its square."
    block = extract(write_pages(tmp_path / "m.pdf", [[(text, "helv", 11, 90)]])).blocks[0]
    assert block.text == "White plays b2-b3 and then attacks the c4-pawn, while the h-pawn waits on its square."


def test_a_compound_the_book_writes_with_its_hyphen_keeps_it_at_the_line_end(tmp_path):
    pages = [[("Converting a pawn-up position is an art. Being a pawn-\nup is not yet winning the position.",
               "helv", 11, 90)]]
    block = extract(write_pages(tmp_path / "c.pdf", pages)).blocks[0]
    assert "Being a pawn-up is not yet" in block.text


def test_book_words_skip_the_pieces_of_a_broken_word():
    from ratica.extract import book_words
    lines = ["The algorithm is deter-", "ministic and a self-made", "rook-and-pawn ending."]
    content = {"blocks": [{"type": 0, "lines": [{"spans": [{"text": t}]} for t in lines]}]}
    words = book_words([content])
    assert not words["deter"] and not words["ministic"]
    assert words["self-made"] == 1 and words["self"] == 1 and words["rook-and-pawn"] == 1


def test_castling_broken_at_the_line_end_is_joined():
    from ratica.extract import _join_lines
    assert _join_lines(["13.♘xe4 0-0-", "0 and Black is fine."]) == "13.♘xe4 0-0-0 and Black is fine."
    assert _join_lines(["12.♗d3 0-", "0-0 wins."]) == "12.♗d3 0-0-0 wins."
    assert _join_lines(["after 8.0-", "0 White"]) == "after 8.0-0 White"
    assert _join_lines(["after 8.0—", "0 White"]) == "after 8.0—0 White"


def test_a_hyphen_before_a_capital_at_the_line_end_stays_without_a_space():
    from collections import Counter

    from ratica.extract import _join_lines
    assert _join_lines(["20.♕c3⩲ Le,Q-", "Bortnyk,O Internet 2020"]) == "20.♕c3⩲ Le,Q-Bortnyk,O Internet 2020"
    assert _join_lines(["the Caro-", "Kann and the Nimzo-", "Indian"]) == "the Caro-Kann and the Nimzo-Indian"
    assert _join_lines(["the knight goes ♘d1-", "♘e3 next"]) == "the knight goes ♘d1-♘e3 next"
    assert _join_lines(["see Chapter 3 -", "The Endgame"]) == "see Chapter 3 - The Endgame"  # a dash, not a hyphen
    words = Counter({"introduction": 3})
    assert _join_lines(["INTRO-", "DUCTION"], words) == "INTRODUCTION"  # a heading broken in a word


def test_a_drop_capital_goes_back_in_front_of_its_paragraph(tmp_path):
    """Kalinichenko's Fischer: "Г" printed large beside "ениальный шахматист…" was translated apart ("G.") and the
    paragraph read "enigmático". A capital that is a word of its own keeps its space ("В партиях", "A game")."""
    helv = pymupdf.Font("helv")
    doc = pymupdf.open()
    for cap, first, second, rest in (
            ("T", "he great player Bobby Fischer", "left no textbook for", "the young players, but one book he wrote."),
            ("A", "game by Robert Fischer is", "always a lesson in", "tactics and strategy at the same time.")):
        page = doc.new_page()
        tw = pymupdf.TextWriter(page.rect)
        tw.append((72, 110), cap, font=helv, fontsize=32)
        tw.append((100, 96), first, font=helv, fontsize=11)
        tw.append((100, 110), second, font=helv, fontsize=11)
        tw.append((72, 124), rest, font=helv, fontsize=11)
        tw.append((72, 300), "Every game counts, and the next game too.", font=helv, fontsize=11)
        tw.write_text(page)
    doc.save(tmp_path / "cap.pdf")
    texts = [b.text for b in extract(tmp_path / "cap.pdf").blocks if b.translatable]
    assert any(t.startswith("The great player Bobby Fischer left") for t in texts)
    assert any(t.startswith("A game by Robert Fischer") for t in texts)
    assert "T" not in texts and "A" not in texts


def test_an_item_whose_marker_is_a_span_of_its_own_starts_after_it(tmp_path):
    """Kalinichenko's Fischer: "24." in a span of its own, the move text after it, the next line back at the
    margin; the indent was measured from the marker and the translation was written over it."""
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    tw.append((72, 100), "24.", font=pymupdf.Font("hebo"), fontsize=11)
    tw.append((92, 100), "The knight comes back to f3 and the queen", font=pymupdf.Font("helv"), fontsize=11)
    tw.append((72, 114), "goes to c2, after which White resigned.", font=pymupdf.Font("helv"), fontsize=11)
    tw.write_text(page)
    doc.save(tmp_path / "item.pdf")
    item = next(b for b in extract(tmp_path / "item.pdf").blocks if b.kind == "item")
    part = item.parts[0]
    assert item.marker == "24." and not part.marker_in_box
    assert part.rect[0] + part.indent >= 91  # where "The knight" starts, past the marker


_SYMBOL_CMAP = """/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def
1 begincodespacerange <00> <FF> endcodespacerange
1 beginbfchar <B7> <%s> endbfchar endcmap CMapName currentdict /CMap defineresource pop end end"""


def _symbol_reads_as(doc, page, code: str):
    """Make the page's Symbol font read its bullet (byte B7) as ``code``, like Symbol and Wingdings in Word PDFs."""
    font = next(x for x, *rest in page.get_fonts() if rest[2] == "Symbol")
    cmap = doc.get_new_xref()
    doc.update_object(cmap, "<<>>")
    doc.update_stream(cmap, (_SYMBOL_CMAP % code).encode())
    doc.xref_set_key(font, "ToUnicode", f"{cmap} 0 R")


def test_a_symbol_font_bullet_does_not_make_its_list_a_formula(tmp_path):
    for code in ("F0B7", "F0FC"):  # Symbol's bullet, Wingdings' check mark
        doc = pymupdf.open()
        page = doc.new_page()
        for y in (100, 140):
            page.insert_text((72, y), "\xb7", fontname="symb", fontsize=11)
            page.insert_text((90, y), "Las blancas dominan la columna abierta y ganan.", fontname="tiro", fontsize=11)
            page.insert_text((90, y + 14), "Segunda línea del mismo punto de la lista.", fontname="tiro", fontsize=11)
        page.insert_text((72, 300), "\xb7", fontname="symb", fontsize=11)
        page.insert_text((90, 300), "= x + 1", fontname="tiro", fontsize=11)
        _symbol_reads_as(doc, page, code)
        doc.save(tmp_path / f"{code}.pdf")
        blocks = extract(tmp_path / f"{code}.pdf").blocks
        items = [b for b in blocks if "blancas" in b.text]
        assert len(items) == 2 and all(b.kind == "item" for b in items)
        assert items[0].text == "Las blancas dominan la columna abierta y ganan. Segunda línea del mismo punto de la lista."
        assert [b.kind for b in blocks if "x + 1" in b.text] == ["formula"]  # an equation keeps its symbol


def test_an_unmapped_glyph_before_words_reads_as_a_bullet():
    from ratica.extract import _read_bullets
    span = {"text": "\x83 Las blancas ganan.", "font": "X", "size": 11}
    lines = [{"text": span["text"], "spans": [span]}]
    _read_bullets(lines)
    assert lines[0]["text"] == "• Las blancas ganan." and lines[0]["spans"][0]["bullet"]
    alone = [{"text": "\x02", "spans": [{"text": "\x02", "font": "X", "size": 11}]}]  # no words: an equation's sign
    _read_bullets(alone)
    assert alone[0]["text"] == "\x02"


def _figurines() -> bytes:
    from importlib.resources import files
    return (files("ratica") / "assets" / "figurines.otf").read_bytes()


def test_a_sign_whose_font_claims_several_lines_stays_on_its_own_line(tmp_path):
    """Cambria Math gives "±" the height of five lines: its line was read as part of the line above, and the
    paragraph came out as "17. 0-0± compensation with the two bishops]"."""
    from conftest import tall_font
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_font(fontname="tall", fontbuffer=tall_font())
    lines = ["[14. Nxa7 Rxa7 15. Bxa7 Qxa7 Black has good", "compensation with the two bishops]",
             "14... Nxb5 15. cxb5 Bb7 16. Rd1 Qd8"]
    for i, line in enumerate(lines):
        page.insert_text((40, 100 + 13.5 * i), line, fontname="helv", fontsize=11)
    page.insert_text((40, 140.5), "17. 0-0", fontname="helv", fontsize=11)
    page.insert_text((76, 140.5), "±", fontname="tall", fontsize=11)
    doc.save(tmp_path / "t.pdf")
    text = " ".join(b.text for b in extract(tmp_path / "t.pdf").blocks if b.translatable)
    assert text.index("bishops]") < text.index("14... Nxb5") < text.index("17. 0-0")


def test_a_bold_move_with_a_figurine_is_a_heading_of_its_own(tmp_path):
    """A figurine font has no bold: "12. ♗e2" (bold, its piece not) was joined to the comment under it, and the
    comment was numbered "12." again."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_font(fontname="fig", fontbuffer=_figurines())
    page.insert_text((40, 100), "12. ", fontname="hebo", fontsize=11)
    page.insert_text((58, 100), "♗", fontname="fig", fontsize=11)
    page.insert_text((67, 100), "e2", fontname="hebo", fontsize=11)
    page.insert_text((40, 113.5), " ", fontname="helv", fontsize=11)  # the empty line between, of the same block
    comment = ["12. Rg1 Bb7 13. g5 hxg5 14. hxg5 In the game Ziatdinov", "against Arakhamia, Cork 2005, Black missed",
               "the excellent possibility of 14... Nxf3 15. Nxf3."]
    for i, line in enumerate(comment):
        page.insert_text((40, 127 + 13.5 * i), line, fontname="helv", fontsize=11)
    doc.save(tmp_path / "t.pdf")
    blocks = [b for b in extract(tmp_path / "t.pdf").blocks if b.text.strip()]
    assert [(b.marker, b.text.split()[0]) for b in blocks] == [("12.", "♗e2"), ("", "12.")]


def test_a_piece_after_a_widened_space_stays_with_its_move(tmp_path):
    """A justified line widens the space before a figurine ("13.  ♕xc3  ♕xc3 14. bxc3  ♔e7 White"): read as the
    cells of a table, it cut the paragraph into pieces that were translated each on its own."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_font(fontname="fig", fontbuffer=_figurines())
    page.insert_text((40, 100), "e5 10. Be3 Bb4 11. f3 d6 12. a3 Bxc3", fontname="helv", fontsize=11)
    x = 40
    for text, font in [("13.", "helv"), ("♕", "fig"), ("xc3", "helv"), ("♕", "fig"), ("xc3 14. bxc3", "helv"),
                       ("♔", "fig"), ("e7 White", "helv")]:
        x += 5.5 if font == "fig" else 0
        page.insert_text((x, 113.5), text, fontname=font, fontsize=11)
        x += pymupdf.get_text_length(text, fontname="helv", fontsize=11) if font == "helv" else 10
    page.insert_text((40, 127), "has the bishop pair but his pawn structure is ruined.", fontname="helv",
                     fontsize=11)
    doc.save(tmp_path / "t.pdf")
    blocks = [b.text for b in extract(tmp_path / "t.pdf").blocks if b.text.strip()]
    assert len(blocks) == 1 and "♔e7 White has the bishop pair" in blocks[0]


def test_an_empty_line_parts_two_paragraphs_of_one_block(tmp_path):
    """Some PDFs keep a column's paragraphs in one block, with an empty line between them."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    lines = ["Not a good line in our opinion.", " ", "A) 8... Ng4?! 9. Bf4 Nge5 10. Bg3 Nxd4 11. Qxd4 f6",
             "12. f4 Bc5 13. Qd2 Nf7 14. e5 f5 15. Bf2 Bxf2 16. Qxf2"]
    for i, line in enumerate(lines):
        page.insert_text((40, 100 + 13.5 * i), line, fontname="helv", fontsize=11)
    doc.save(tmp_path / "t.pdf")
    blocks = [b.text for b in extract(tmp_path / "t.pdf").blocks if b.text.strip()]
    assert blocks == ["Not a good line in our opinion.", "A) 8... Ng4?! 9. Bf4 Nge5 10. Bg3 Nxd4 11. Qxd4 f6 12. f4 "
                      "Bc5 13. Qd2 Nf7 14. e5 f5 15. Bf2 Bxf2 16. Qxf2"]



def test_double_spaced_lines_stay_one_paragraph():
    """Lines set two sizes apart all through the page are no empty lines between paragraphs; twice that is."""
    from ratica.extract import _leading, _split_spaced

    def line(y):
        return {"spans": [{"origin": (40, y), "size": 11, "text": "words"}]}

    lines = [line(100 + 24 * i) for i in range(4)] + [line(100 + 24 * 3 + 48)]
    leading = _leading({"blocks": [{"lines": lines}]})
    assert [len(p) for p in _split_spaced(lines, leading)] == [4, 1]


def test_a_capital_letter_standing_alone_is_no_drop_capital(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 110), "W", fontname="helv", fontsize=32)
    page.insert_text((72, 300), "every game counts, and the next game too.", fontname="helv", fontsize=11)
    doc.save(tmp_path / "w.pdf")
    blocks = extract(tmp_path / "w.pdf").blocks
    assert [(b.kind, b.text) for b in blocks] == [("heading", "W"),
                                                  ("paragraph", "every game counts, and the next game too.")]


def test_without_the_book_s_words_a_hyphen_between_two_words_breaks_a_word():
    from ratica.extract import join_broken
    assert join_broken("the posi-", "tion of the king") == "the position of the king"
    assert join_broken("the c4-", "pawn") == "the c4-pawn"


def test_a_symbol_before_an_equation_in_a_list_is_no_bullet():
    from ratica.extract import _read_bullets
    words = {"text": "Las blancas ganan la partida.", "font": "X", "size": 11}
    sign = {"text": "\uf0b7 = x + 1", "font": "X", "size": 11}
    lines = [{"text": words["text"], "spans": [words]}, {"text": sign["text"], "spans": [sign]}]
    _read_bullets(lines)
    assert lines[1]["text"] == "\uf0b7 = x + 1" and "bullet" not in lines[1]["spans"][0]


def test_a_word_the_pdf_splits_in_two_is_made_whole():
    """Sokolov: "ap proach", "ope ning"; Ilford: "Cam eron"; the model read the halves as two words."""
    from collections import Counter
    from ratica.extract import rejoin_split_words
    words = Counter({"london": 3, "don": 1, "approach": 4, "toward": 3, "ward": 1, "maybe": 5, "may": 9, "be": 40,
                     "cameron": 2, "piezas": 6, "pie": 1, "zas": 1, "website": 1})
    assert rejoin_split_words("He went to Lon don for the ap proach of Cam eron.", words) == (
        "He went to London for the approach of Cameron.")
    assert rejoin_split_words("las pie zas blancas", words) == "las piezas blancas"
    assert rejoin_split_words("to ward off, it may be", words) == "to ward off, it may be"  # common words
    assert rejoin_split_words("Lon Don", words) == "Lon Don"  # a capital after a small letter starts a word
    assert rejoin_split_words("a web site", words) == "a web site"  # written together only once
    assert rejoin_split_words("Nf3 Nc6 and a b c d", words) == "Nf3 Nc6 and a b c d"


def _mixed_line(page, x, y, *spans):
    """Write (text, size, raised by) spans one after the other."""
    for text, size, up in spans:
        page.insert_text((x, y - up), text, fontname="tiro", fontsize=size)
        x += pymupdf.get_text_length(text, "tiro", size)


def test_note_numbers_and_ordinals_do_not_make_a_formula(tmp_path):
    """Any small raised figure counted as mathematics: footnotes, and short texts with a note, stayed untranslated."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox((72, 300, 500, 400), BODY, fontname="tiro", fontsize=11)
    _mixed_line(page, 72, 80, ("The 13", 14, 0), ("th", 8, 5), (" World Championship Match", 14, 0))
    _mixed_line(page, 72, 140, ("Alekhine won the match in Buenos Aires", 11, 0), ("1", 6, 4),
                (" and Capablanca never got a return", 11, 0), ("2", 6, 4), (".", 11, 0))
    _mixed_line(page, 72, 700, ("1", 5.5, 3), (" See My Great Predecessors, volume two.", 9, 0))
    _mixed_line(page, 72, 200, ("E = mc", 11, 0), ("2", 6, 4))
    doc.save(tmp_path / "b.pdf")
    kinds = {b.text: b.translatable for b in extract(tmp_path / "b.pdf").blocks}
    kept = [t for t, translated in kinds.items() if not translated]
    assert "The 13th" in kinds and "See My Great Predecessors, volume two." in kinds
    assert kept == ["E = mc2", "1"]  # the exponent; the note's own number, before it


def test_words_broken_at_any_kind_of_hyphen_are_joined(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    writer, font = pymupdf.TextWriter(page.rect), pymupdf.Font("notos")
    for i, line in enumerate(("White has a better po\u00adsition here and the oppo\u00ad", "nent must defend the weak pawns "
                              "of the queen\u2010", "side with a well\u2010known plan for the rest of the game.")):
        writer.append((72, 100 + 14 * i), line, font=font, fontsize=11)
    writer.write_text(page)
    doc.save(tmp_path / "b.pdf")
    assert extract(tmp_path / "b.pdf").blocks[0].text == (
        "White has a better position here and the opponent must defend the weak pawns of the queenside with a "
        "well-known plan for the rest of the game.")


def test_the_cells_of_a_glossary_are_not_joined_into_a_sentence(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox((72, 300, 500, 400), BODY, fontname="tiro", fontsize=11)
    pairs = (("pin", "clavada"), ("fork", "ataque doble"), ("skewer", "enfilada"), ("castling", "enroque"))
    for i, (a, b) in enumerate(pairs):
        page.insert_text((72, 100 + 14 * i), a, fontname="tiro", fontsize=11)
        page.insert_text((250, 100 + 14 * i), b, fontname="tiro", fontsize=11)
    doc.save(tmp_path / "b.pdf")
    assert [b.text for b in extract(tmp_path / "b.pdf").blocks][:-1] == [t for pair in pairs for t in pair]


def test_text_fonts_named_like_code_or_mathematics_are_text():
    from ratica.extract import MATH_FONT, _is_mono
    span = lambda name: {"flags": 0, "font": name}
    assert not any(_is_mono(span(n)) for n in ("MonotypeCorsiva", "Monotype Garamond"))
    assert all(_is_mono(span(n)) for n in ("DejaVuSansMono", "JetBrainsMono-Regular", "Courier New"))
    assert not any(MATH_FONT.search(n) for n in ("STIXTwoText-Regular", "STIXGeneral-Regular", "Euclid", "Euclid-Bold"))
    assert all(MATH_FONT.search(n) for n in ("STIXTwoMath", "STIXSizeOneSym", "EuclidSymbol", "EuclidExtra"))


def test_text_printed_twice_for_effect_is_read_once(tmp_path):
    """A title drawn again a third of a point away, to look bold, came out twice."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for shift in (0, .3):
        page.insert_text((72 + shift, 100), "The Sicilian Defence", fontname="tibo", fontsize=18)
    page.insert_text((72, 130), "Good. Good.", fontname="tiro", fontsize=11)
    page.insert_textbox((72, 200, 500, 300), BODY, fontname="tiro", fontsize=11)
    doc.save(tmp_path / "b.pdf")
    assert [b.text for b in extract(tmp_path / "b.pdf").blocks][:2] == ["The Sicilian Defence", "Good. Good."]


def test_a_line_broken_in_two_goes_on_in_the_next_one(tmp_path):
    """OCR layers break a line where a word stands apart: the rest of the sentence is no cell of a table."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox((72, 300, 500, 400), BODY, fontname="tiro", fontsize=11)
    for x, y, text in ((200, 100, "The position was better than I believed"),
                       (72, 122, "them to be.")):
        page.insert_text((x, y), text, fontname="tiro", fontsize=11)
    doc.save(tmp_path / "b.pdf")
    texts = [b.text for b in extract(tmp_path / "b.pdf").blocks]
    assert "The position was better than I believed them to be." in texts


PROSE = ("The passed pawn is a criminal that should be kept under lock and key, and mild measures such as police "
         "surveillance are not sufficient at all.")


def test_a_page_scanned_a_little_askew_is_read(tmp_path):
    """Its OCR layer follows the tilt: the whole page was taken for text of a figure and left out."""
    with pymupdf.open() as doc:
        paper = pymupdf.Pixmap(pymupdf.csGRAY, (0, 0, 600, 800))
        paper.clear_with(255)
        for degrees in (0, 0.8, 1.5, -2):
            page = doc.new_page()
            page.insert_image(page.rect, pixmap=paper)
            for i in range(10):
                at = pymupdf.Point(60, 150 + 14 * i)
                page.insert_text(at, PROSE[:80], fontsize=11, render_mode=3, morph=(at, pymupdf.Matrix(degrees)))
        doc.save(tmp_path / "scan.pdf")
    book = extract(tmp_path / "scan.pdf")
    assert {b.page for b in book.blocks if b.translatable} == {1, 2, 3, 4}


def test_boards_in_a_large_diagram_font_do_not_push_the_chapters_down(tmp_path, monkeypatch):
    from ratica import chessfonts
    monkeypatch.setattr(chessfonts, "DIAGRAM_NAME", re.compile("times", re.I))
    board = ["t+v+lV*T", "+oWm+oOo", "o+*+oM*+", "+bO*N*+*", "*+*+*B*+", "+*N*+*+*", "pPp+qPpP", "R*+r+*K*"]
    with pymupdf.open() as doc:
        for chapter in range(1, 5):
            page = doc.new_page()
            page.insert_text((50, 80), f"Chapter {chapter} Open files", fontname="helv", fontsize=18)
            page.insert_textbox((50, 110, 500, 260), PROSE, fontname="helv", fontsize=11)
            for left in (60, 300):
                for i, row in enumerate(board):
                    page.insert_text((left, 300 + 24 * i), row, fontname="tiro", fontsize=24)
        doc.save(tmp_path / "boards.pdf")
    titles = [b for b in extract(tmp_path / "boards.pdf").blocks if b.text.startswith("Chapter")]
    assert [(b.kind, b.level) for b in titles] == [("heading", 1)] * 4


def test_letters_standing_alone_are_no_level_above_the_titles(tmp_path):
    with pymupdf.open() as doc:
        for title, letter in (("Open files", "A"), ("Passed pawns", "B")):
            page = doc.new_page()
            page.insert_text((50, 80), title, fontname="helv", fontsize=18)
            page.insert_text((300, 200), letter, fontname="helv", fontsize=40)
            page.insert_textbox((50, 400, 500, 600), PROSE, fontname="helv", fontsize=11)
        doc.save(tmp_path / "letters.pdf")
    levels = {b.text: b.level for b in extract(tmp_path / "letters.pdf").blocks if b.kind == "heading"}
    assert levels == {"Open files": 1, "Passed pawns": 1, "A": 2, "B": 2}


def test_the_pictures_of_the_page_design_are_no_illustrations(tmp_path):
    with pymupdf.open() as doc:
        logo, photo = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 200, 40)), pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 90, 90))
        logo.clear_with(200)
        photo.clear_with(90)
        for n in range(6):
            page = doc.new_page()
            page.insert_image((50, 20, 250, 60), pixmap=logo)
            page.insert_textbox((50, 100, 500, 300), PROSE, fontname="helv", fontsize=11)
            page.insert_image((50, 320 + 40 * n, 140, 410 + 40 * n), pixmap=photo)
        doc.save(tmp_path / "logo.pdf")
    images = [b for b in extract(tmp_path / "logo.pdf").blocks if b.kind == "image"]
    assert [b.page for b in images] == [1, 2, 3, 4, 5, 6] and all(b.width == 90 for b in images)


def test_a_picture_cropped_on_the_page_is_cropped_in_the_book(tmp_path):
    with pymupdf.open() as doc:
        page = doc.new_page()
        picture = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 400, 400))
        picture.clear_with(0)
        picture.set_rect((0, 0, 400, 200), (255, 0, 0))
        page.insert_image((100, 100, 300, 300), pixmap=picture)
        contents = page.get_contents()[0]
        doc.update_stream(contents, b"q 100 642 200 100 re W n " + doc.xref_stream(contents) + b" Q")
        page.insert_textbox((50, 320, 500, 500), PROSE, fontname="helv", fontsize=11)
        doc.save(tmp_path / "crop.pdf")
    image = next(b for b in extract(tmp_path / "crop.pdf").blocks if b.kind == "image")
    seen = pymupdf.Pixmap(image.image)
    assert seen.width > 1.8 * seen.height and seen.pixel(seen.width // 2, seen.height - 5)[:3] == (255, 0, 0)


@pytest.mark.parametrize("title, found", [("My Sixty Memorable Games", "My Sixty Memorable Games"),
                                          ("Microsoft Word - ch1.doc", "Preface"), ("book.indd", "Preface"),
                                          ("", "Preface")])
def test_the_title_and_the_author_come_from_the_pdf(tmp_path, title, found):
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((50, 80), "Preface", fontname="helv", fontsize=20)
        page.insert_textbox((50, 110, 500, 260), PROSE, fontname="helv", fontsize=11)
        doc.set_metadata({"title": title, "author": "Bobby Fischer"})
        doc.save(tmp_path / "b.pdf")
    book = extract(tmp_path / "b.pdf")
    assert (book.title, book.author) == (found, "Bobby Fischer")


def test_an_author_no_one_gave_is_none(tmp_path):
    with pymupdf.open() as doc:
        doc.new_page().insert_text((50, 80), PROSE[:60], fontsize=11)
        doc.set_metadata({"author": "Unknown"})
        doc.save(tmp_path / "b.pdf")
    assert extract(tmp_path / "b.pdf").author == ""
