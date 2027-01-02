"""Scans set anew in type cut from them (ClearScan): the moves come from a new reading, the prose and the layout stay."""
import random

import pymupdf
import pytest

from ratica import copies, extract, glyph_ocr, layers, notation, reread, retyped, textocr

LINES = ["The knight goes to tt:lf3 and the rook follows it to l:ta8 with a clear advantage here",
         "1 92 1 was the year when 2 ... 'it>h8 was played, and then 3 .i.xb5+ Black resigned",
         "A rook move such as l:td7 wins as well, and the annotator says so in the book of 1921"]
READ = {"tt:lf3": "♘f3", "l:ta8": "♖a8", "'it>h8": "♔h8", ".i.xb5+": "♗xb5+", "l:td7": "♖d7"}


@pytest.fixture
def cut(monkeypatch):
    """Helvetica stands in for the fonts ClearScan cuts from a scan."""
    monkeypatch.setattr(retyped, "is_cut_from_scan", lambda font: "Helvetica" in font)


def _book(path, pages=3, lines=LINES, bold=()):
    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page(width=500, height=300)
        for n, line in enumerate(lines):
            page.insert_text((40, 60 + 20 * n), line, fontsize=10, fontname="hebo" if n in bold else "helv")
    doc.save(path)
    return path


def _read(page, read=READ, join=()):
    """The page's words as a new reading gives them: ``read`` instead of the garbled ones, ``join`` neighbours in one."""
    out = []
    for x0, y0, x1, y1, word, *_ in page.get_text("words"):
        if out and (out[-1][4], word) in join:
            out[-1][2:] = [x1, y1, join[out[-1][4], word]]
        else:
            out.append([x0, y0, x1, y1, read.get(word, word)])
    return out


def _texts(content):
    return ["".join(s["text"] for s in line["spans"]) for line in retyped._lines(content)]


def test_the_moves_are_those_read_again_and_the_prose_stays(tmp_path, cut):
    with pymupdf.open(_book(tmp_path / "a.pdf", 1)) as doc:
        join = {("1", "92"): "192", ("192", "1"): "1921", ("2", "..."): "2...", ("2...", "♔h8"): "2...♔h8",
                ("2...", "'it>h8"): "2...♔h8", ("3", ".i.xb5+"): "3.♗xb5+"}
        words = _read(doc[0], {**READ, "knight": "kmight", "clear": "c1ear"}, join)
        found = _texts(retyped.put_right(doc, {0: words})[0])
    assert found == ["The knight goes to ♘f3 and the rook follows it to ♖a8 with a clear advantage here",
                     "1921 was the year when 2...♔h8 was played, and then 3.♗xb5+ Black resigned",
                     "A rook move such as ♖d7 wins as well, and the annotator says so in the book of 1921"]


@pytest.mark.parametrize("was, text, expected", [
    ("lt::lxd5,", "♘xd5,", "♘xd5,"),
    ("1 92 1", "1921", "1921"),
    ("of ten", "often", "of ten"),  # the prose is not touched, even its spaces
    ("tt:lg5?!", "g5?!", "tt:lg5?!"),  # the piece was lost: seen to be garbled, which "g5" would not be
    ("l...g5", "1...g5", "1...g5"),  # a pawn's move whose number was garbled
    ("exdS", "exd5", "exd5"),
    ("11", "1", "11"),
    ("10 .", "10...", "10..."),
    ("defence", "♘e7", "defence"),  # a word of the book
    ("i..xe4;", "♗xed;", "♗xe4;"),  # the piece of the one, the square of the other
    ("played", "plaved", "played"),
    ("0—0", "0-0", "0-0"),
    ("♘f3", "♘f3", "♘f3"),
    ("I", "1", "I"),  # no number in the place of a word, a move or a result …
    ("a", "4", "a"),
    ("e4", "4.", "e4"),
    ("♘f3", "3.", "♘f3"),
    ("1-0", "1", "1-0"),
    ("l.", "1.", "1."),
    ("I4.", "14.", "14."),
    ("12.tt:lf3", "♘f3", "12.♘f3"),  # … and neither the number of a move nor its check is lost
    ("(3 ... tt:lf3)", "...♘f3)", "(3 ... ♘f3)"),
    ("tt:lf3+!", "♘f3!", "♘f3+!"),
    ("12.tt:lf3", "12.♘f3", "12.♘f3"),
])
def test_what_a_line_says_where_two_readings_differ(was, text, expected):
    assert retyped._better(was, text, {"defence"}) == expected


def test_a_move_the_text_lacks_is_put_in_and_one_printed_across_two_lines_is_whole(tmp_path, cut):
    doc = pymupdf.open()
    page = doc.new_page(width=500, height=200)
    page.insert_text((40, 60), "Now the move wins at once", fontsize=10)
    page.insert_text((40, 100), "1", fontsize=10)
    page.insert_text((75, 100), "'it>h8 2.f4 wins", fontsize=10)
    words = page.get_text("words")
    end, start, rest = words[5][2], words[6], words[7]
    read = [[*w[:5]] for w in words[:6]] + [[end + 5, words[0][1], end + 30, words[0][3], "♕h5"],
                                            [start[0], start[1], rest[2], rest[3], "1...♔h8"]]
    assert _texts(retyped.put_right(doc, {0: read})[0]) == ["Now the move wins at once ♕h5", "1...♔h8 2.f4 wins"]


def test_a_figurine_with_a_control_code_is_no_space():
    chars = [({"c": c}, 0) for c in "a \x1dd4 b"]
    assert retyped._words(chars) == [(0, 1), (2, 5), (6, 7)]


def test_words_printed_in_bold_are_marked_so(tmp_path, cut):
    with pymupdf.open(_book(tmp_path / "b.pdf", 2, bold=(1,))) as doc:
        contents = retyped.put_right(doc, {i: _read(doc[i]) for i in range(2)})
    for content in contents.values():
        bold = [{bool(s["flags"] & pymupdf.TEXT_FONT_BOLD) for s in line["spans"]} for line in retyped._lines(content)]
        assert bold == [{False}, {True}, {False}]


def test_a_short_line_of_tall_letters_is_not_in_larger_type(tmp_path, cut):
    """"20...g6" is drawn taller than a line of prose, its "g" weighing more in it; a title is thicker for its size."""
    doc = pymupdf.open()
    page = doc.new_page(width=500, height=300)
    for n, line in enumerate([*LINES, *LINES]):
        page.insert_text((40, 60 + 15 * n), line, fontsize=10)
    page.insert_text((40, 180), "20...g6", fontsize=10, fontname="hebo")
    page.insert_text((40, 230), "Regular title", fontsize=20)
    page.insert_text((40, 270), "Bold title", fontsize=20, fontname="hebo")
    content = retyped.put_right(doc, {0: _read(page)})[0]
    bold = {"".join(s["text"] for s in line["spans"]).strip(): {bool(s["flags"] & pymupdf.TEXT_FONT_BOLD)
                                                              for s in line["spans"]} for line in retyped._lines(content)}
    assert bold["20...g6"] == {True} and bold["Regular title"] == {False} and bold["Bold title"] == {True}


def test_a_damaged_record_of_the_words_read_is_no_record():
    doc = [None]
    assert retyped.read_again(doc, {retyped.READ: {"0": [[1, 2, 3, 4, "e4"]], "7": [[1, 2, 3, 4, "e5"]]}}) == {
        0: [[1, 2, 3, 4, "e4"]]}
    for told in (None, {}, {retyped.READ: []}, {retyped.READ: {"x": [[1]]}}, {retyped.READ: {"0": [["a"] * 5]}}):
        assert retyped.read_again(doc, told) == {}


@pytest.fixture
def book(tmp_path, monkeypatch, cut):
    """A book set anew, and a reader that sees its figurines."""
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    pdf = _book(tmp_path / "book.pdf", 4, [line for line in LINES for _ in range(2)])
    original = pymupdf.open(pdf)
    layer = pymupdf.open()
    layer.new_page(width=500, height=300)
    monkeypatch.setattr(textocr, "find_tesseract", lambda: "tesseract")
    monkeypatch.setattr(textocr, "installed_languages", lambda exe: {"eng"})
    monkeypatch.setattr(textocr, "_tesseract_page", lambda exe, tmp, lang, i: (layer.tobytes(), str(i)))
    monkeypatch.setattr(glyph_ocr, "load", lambda: "model")
    monkeypatch.setattr(glyph_ocr, "family", lambda pages, model: glyph_ocr.FIGURINE)

    def words_as_read(hocr, gray, model, book):
        scale = textocr.DPI / 72
        words = _read(original[int(hocr)])
        return [(tuple(v * scale for v in w[:4]), w[4]) for w in words], 5

    def fix_figurines(layer, hocr, gray, model, book):
        doc = pymupdf.open()
        doc.new_page().insert_text((20, 50), " ".join(w[4] for w in _read(original[int(hocr)])).translate(
            str.maketrans(notation.WHITE_FIGURINES, "KQRBN")), fontsize=3)
        return doc.tobytes(), 5

    monkeypatch.setattr(glyph_ocr, "words_as_read", words_as_read)
    monkeypatch.setattr(glyph_ocr, "fix_figurines", fix_figurines)
    yield pdf
    original.close()


def test_a_book_set_anew_is_read_again_in_place_when_chosen(book):
    before = " ".join(b.text for b in extract.extract(book).blocks)
    assert "tt:lf3" in before and reread.may_be_garbled(book, set())
    assert textocr.readable(book) == book and textocr.pending(book) == 0  # never by itself
    trial = reread.trial(book)
    assert trial.better and trial.in_place and trial.before == 0 and trial.pages == 4
    reread.choose(book, True, trial)
    assert textocr.pending(book) == 4
    copy = textocr.readable(book, "en", again=True)
    found = extract.extract(copy)
    after = " ".join(b.text for b in found.blocks)
    assert after.count("♘f3") == 8 and after.count("♗xb5+") == 8 and "tt:lf3" not in after
    assert not found.scanned and found.ocr_pages == {1, 2, 3, 4}  # it keeps its layout, and its moves may be wrong
    with pymupdf.open(book) as a, pymupdf.open(copy) as b:
        assert [p.get_pixmap().samples for p in a] == [p.get_pixmap().samples for p in b]
        assert [p.get_text() for p in a] == [p.get_text() for p in b]
    reread.choose(book, False)
    assert " ".join(b.text for b in extract.extract(textocr.readable(book)).blocks) == before


def test_a_book_of_letters_keeps_its_text(book, monkeypatch):
    monkeypatch.setattr(glyph_ocr, "family", lambda pages, model: glyph_ocr.LETTERS)
    assert not reread.trial(book).better
    reread.choose(book, True)  # chosen all the same
    copy = textocr.readable(book, "en", again=True)
    assert copies.key_of(copy) != copies.THE_PDF
    assert [b.text for b in extract.extract(copy).blocks] == [b.text for b in extract.extract(book).blocks]


def test_a_digital_book_is_none_of_these(tmp_path):
    with pymupdf.open(_book(tmp_path / "d.pdf")) as doc:
        assert retyped.pages(doc) == [] and layers.layered_pages(doc) == []
    assert not reread.may_be_garbled(tmp_path / "d.pdf", set())


def test_a_move_is_not_set_in_the_type_of_the_specks_read_in_it():
    line = {"spans": [{"size": 8.0}, {"size": 2.0}]}
    big, speck = ({"c": "b", "bbox": (0, 0, 5, 8)}, 0), ({"c": "•", "bbox": (0, 0, 1, 2)}, 1)
    assert retyped._span_of(line, [big, big, *[speck] * 7, big], 2, 10) == 0  # more specks than letters
    assert retyped._span_of(line, [big, big, *[speck] * 7, big], 2, 9) == 1  # nothing else to go by


def test_words_read_on_top_of_each_other_do_no_harm(tmp_path):
    """A tall line may be given the words of two lines: nothing breaks, and the words outside them stay."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=500, height=300)
        page.insert_text((40, 60), "the move 1. e4 tt:lf3 and wins at once", fontsize=10)
        page.insert_text((210, 62), ")", fontsize=24)
        some = ("e5", "12.", "♖d1", "♘f3", "a", "the")
        for seed in range(300):
            r = random.Random(seed)
            words = []
            for y in (38, 50):
                x = 40 + r.uniform(0, 10)
                while x < 200:
                    end = x + r.uniform(8, 30)
                    words.append([x, y, end, y + 12, r.choice(some)])
                    x = end + r.uniform(3, 8)
            assert "once" in " ".join(_texts(retyped.put_right(doc, {0: words}, {"once"})[0]))


def test_a_book_partly_set_anew_counts_only_the_pages_read_again(book):
    with pymupdf.open(book) as doc:
        for _ in range(3):
            doc.new_page(width=500, height=300).insert_text((40, 60), LINES[0] * 3, fontname="tiro")
            doc[-1].insert_text((40, 90), "one", fontname="helv")  # a word in such a font does not make the page one
        doc.saveIncr()
    trial = reread.trial(book)
    assert trial.pages == 4 and trial.in_place
