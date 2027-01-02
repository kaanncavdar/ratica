"""Serif and bold of Type3 fonts, which have no font file: measured on the page, or taken from a neighbour."""
import pymupdf

from ratica.extract import _shapes_beside, _stem_shape, type3_shapes


def _l(fontname, gray):
    doc = pymupdf.open()
    page = doc.new_page(width=60, height=60)
    page.insert_text((20, 45), "l", fontname=fontname, fontsize=40, color=(gray, gray, gray))
    return page.get_pixmap(dpi=144, colorspace=pymupdf.csGRAY)


def test_a_gray_letter_is_measured_like_a_black_one():
    assert _stem_shape(_l("tiro", 0.53)) == _stem_shape(_l("tiro", 0)) == (True, False)
    assert _stem_shape(_l("helv", 0.53))[0] is False


def test_a_blank_cut_has_no_shape():
    assert _stem_shape(_l("tiro", 1)) is None


def _type3_page(doc, glyphs: list[str]):
    """A page setting "lll" in one Type3 font per entry of ``glyphs``, which draws that font's "l" (PDF path
    operators, in a glyph space 1000 units high). Such fonts have no font file: the page is all there is."""
    page = doc.new_page(width=300, height=200)
    fonts = []
    for draw in glyphs:
        proc = doc.get_new_xref()
        doc.update_object(proc, "<<>>")
        doc.update_stream(proc, f"400 0 0 0 400 1000 d1 {draw}".encode())
        font = doc.get_new_xref()
        doc.update_object(font, "<</Type/Font/Subtype/Type3/FontBBox[0 0 1000 1000]/FontMatrix[0.001 0 0 0.001 0 0]"
                                f"/CharProcs<</l {proc} 0 R>>/Encoding<</Type/Encoding/Differences[108/l]>>"
                                "/FirstChar 108/LastChar 108/Widths[400]/Resources<<>>>>")
        fonts.append(font)
    doc.xref_set_key(page.xref, "Resources", "<</Font<<" + "".join(f"/T{i} {x} 0 R" for i, x in enumerate(fonts)) + ">>>>")
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(content, "".join(f"BT /T{i} 40 Tf {20 + 90 * i} 100 Td (lll) Tj ET\n"
                                       for i in range(len(fonts))).encode())
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")


SERIF = "150 0 100 1000 re f 50 0 300 50 re f"  # a thin stem on a wide foot
SANS = "175 0 50 1000 re f"
BOLD_SERIF = "100 0 200 1000 re f 0 0 400 50 re f"


def test_the_shape_of_a_type3_font_is_cut_out_of_the_page(tmp_path):
    doc = pymupdf.open()
    _type3_page(doc, [SERIF, SANS, BOLD_SERIF])
    doc.save(tmp_path / "t3.pdf")
    doc = pymupdf.open(tmp_path / "t3.pdf")
    shapes = type3_shapes(doc, [page.get_text("dict") for page in doc])
    in_order = sorted(shapes, key=lambda name: int(name.split("(")[1].split()[0]))  # "Type3 (12 0 R)"
    assert [shapes[name] for name in in_order] == [(True, False), (False, False), (True, True)]


def _line(*spans):
    return {"spans": [{"font": f, "text": t} for f, t in spans]}


def test_a_ligature_font_takes_the_shape_of_the_text_around_it():
    pages = [{"blocks": [{"lines": [_line(("Type3 (41 0 R)", "Chapter "), ("Type3 (355 0 R)", "Th"),
                                          ("Type3 (41 0 R)", "ree")),
                                    _line(("Type3 (118 0 R)", "the "), ("Type3 (327 0 R)", "N"),
                                          ("Type3 (118 0 R)", "f3 move"))]}]}]
    known = {"Type3 (41 0 R)": (True, True), "Type3 (118 0 R)": (True, False)}
    shapes = _shapes_beside(pages, known)
    assert shapes["Type3 (355 0 R)"] == (True, True)
    assert shapes["Type3 (327 0 R)"] == (True, False)
    assert known == {"Type3 (41 0 R)": (True, True), "Type3 (118 0 R)": (True, False)}  # not changed in place


def test_a_letter_too_small_or_cut_through_has_no_shape():
    small = pymupdf.open().new_page(width=30, height=30)
    small.insert_text((10, 20), "l", fontname="tiro", fontsize=10)
    assert _stem_shape(small.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY)) is None  # a few rows: nothing to measure
    page = pymupdf.open().new_page(width=60, height=60)
    for y0, y1 in ((10, 30), (38, 50)):  # a stem with a gap where its middle is measured
        page.draw_rect(pymupdf.Rect(25, y0, 30, y1), color=None, fill=(0, 0, 0))
    assert _stem_shape(page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY)) is None


def test_a_type3_font_on_several_pages_is_measured_once_and_other_fonts_are_skipped(tmp_path):
    doc = pymupdf.open()
    _type3_page(doc, [SERIF])
    doc[0].insert_text((20, 180), "Intro", fontname="helv", fontsize=10)
    doc.copy_page(0)
    doc.save(tmp_path / "t3.pdf")
    doc = pymupdf.open(tmp_path / "t3.pdf")
    shapes = type3_shapes(doc, [page.get_text("dict") for page in doc])
    assert list(shapes.values()) == [(True, False)]
