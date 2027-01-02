import hashlib
import json

import numpy as np
import pymupdf
import pytest

from ratica import cli, glyph_ocr, textocr
from ratica.diagram_ocr import ModelError

from test_diagram_ocr import _save_like_torch

SHAPES = {"conv1.weight": (32, 1, 3, 3), "conv1.bias": (32,), "conv2.weight": (64, 32, 3, 3), "conv2.bias": (64,),
          "conv3.weight": (128, 64, 3, 3), "conv3.bias": (128,), "fc1.weight": (256, 2048), "fc1.bias": (256,),
          "fc2.weight": (5, 256), "fc2.bias": (5,)}
CLASSES = ["a", "1", "♖", "c", "C"]


def _model_files(tmp_path, sha=None):
    rng = np.random.default_rng(0)
    state = {k: (rng.standard_normal(shape) * 0.1).astype(np.float32) for k, shape in SHAPES.items()}
    model = tmp_path / "char_classifier.pt"
    _save_like_torch(state, model, plain=True)
    meta = {"idx_to_char": {str(i): c for i, c in enumerate(CLASSES)}, "num_classes": len(CLASSES),
            "temperatura": 1.5, "modelo_sha256": sha or hashlib.sha256(model.read_bytes()).hexdigest()}
    (tmp_path / "char_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return state, model, tmp_path / "char_meta.json"


def _reference(state, x, temperature):
    """The network as ChessVisionOFF writes it: conv + ReLU + max pool three times, two dense layers."""
    for i in (1, 2, 3):
        w, b = state[f"conv{i}.weight"], state[f"conv{i}.bias"]
        n, c, h, wd = x.shape
        p = np.pad(x, ((0, 0), (0, 0), (1, 1), (1, 1)))
        out = np.zeros((n, w.shape[0], h, wd))
        for di in range(3):
            for dj in range(3):
                out += np.einsum("nchw,oc->nohw", p[:, :, di:di + h, dj:dj + wd], w[:, :, di, dj])
        x = np.maximum(out + b[None, :, None, None], 0).reshape(n, -1, h // 2, 2, wd // 2, 2).max(axis=(3, 5))
    x = np.maximum(x.reshape(len(x), -1) @ state["fc1.weight"].T + state["fc1.bias"], 0)
    logits = (x @ state["fc2.weight"].T + state["fc2.bias"]) / temperature
    e = np.exp(logits - logits.max(axis=1, keepdims=True))
    return e / e.sum(axis=1, keepdims=True)


def test_the_glyph_classifier_runs_from_chessvisionoffs_files_without_torch(tmp_path):
    state, model, meta = _model_files(tmp_path)
    classifier = glyph_ocr.load(model, meta)
    glyphs = [np.random.default_rng(1).integers(0, 256, (32, 32)).astype(np.uint8) for _ in range(3)]
    want = _reference(state, np.stack(glyphs)[:, None].astype(np.float64) / 255, 1.5)
    assert classifier.classes == CLASSES
    assert np.allclose(classifier.probabilities(glyphs), want, atol=1e-5)


def test_a_description_of_another_model_is_refused(tmp_path):
    _, model, meta = _model_files(tmp_path, sha="0" * 64)
    with pytest.raises(ModelError):
        glyph_ocr.load(model, meta)


def test_without_the_model_files_there_is_no_glyph_reading(tmp_path):
    assert glyph_ocr.load(tmp_path / "char_classifier.pt", tmp_path / "char_meta.json") is None


# A page of move words drawn with blocks: each glyph a black block whose width says which character it is, the
# full stop a small square low in the line, the hyphen a short bar halfway up, "=" two of them, the zugzwang sign
# a ring with a dot in it. The fake network reads the width ("✝" is its name for a cross).
WIDTHS = {"1": 5, "7": 7, "4": 8, "d": 9, "c": 10, "x": 13, "♗": 14, "♖": 18, "—": 4, "⩲": 22, "0": 25,
          "∞": 34, "✝": 16}
HEIGHT, TOP = 24, 2


def _ring(tall=20, wide=24, dot=True):
    """A ring ``tall`` x ``wide``, with a dot in its middle (the zugzwang sign) or without (an O)."""
    y, x = np.mgrid[:tall, :wide]
    r = np.hypot((y - (tall - 1) / 2) / (tall / 2), (x - (wide - 1) / 2) / (wide / 2))
    ink = (r >= 0.7) & (r <= 1) | dot & (r <= 0.2)
    return np.where(ink, 0, 255).astype(np.uint8)


def _bracket(sign="[", tall=20, wide=6, top=True, bottom=True):
    """A bracket ``tall`` x ``wide``: a stem two columns thick down one side, bars two rows thick across its top
    and bottom (without them, an "L" or a stroke)."""
    ink = np.zeros((tall, wide), bool)
    ink[:, :2] = True
    ink[:2] |= top
    ink[-2:] |= bottom
    return np.where(ink[:, ::-1] if sign == "]" else ink, 0, 255).astype(np.uint8)


class FakeGlyphs(glyph_ocr.GlyphClassifier):
    def __init__(self):
        self.classes = [*WIDTHS, "C", "O"]

    def probabilities(self, glyphs):
        out = np.full((len(glyphs), len(self.classes)), 0.001)
        for row, g in zip(out, glyphs):
            char = min(WIDTHS, key=lambda c: abs(WIDTHS[c] - g.shape[1]))
            if abs(WIDTHS[char] - g.shape[1]) > 2:  # no glyph it knows: two touching, say
                row[self.classes.index(char)] = 0.3
            elif char == "c":  # the network cannot tell its case: more C than c, but both together are sure
                row[self.classes.index("C")], row[self.classes.index("c")] = 0.6, 0.39
            elif char == "0":  # a zero or a capital O: unsure
                row[self.classes.index("0")], row[self.classes.index("O")] = 0.6, 0.39
            else:
                row[self.classes.index(char)] = 0.99
        return out


def _draw(gray, x, glyphs):
    """Draw a word's glyphs from ``x``; a "+" joins the next one to it by a thin stroke, as a figurine
    touching its square. Returns the word's right edge."""
    joined = False
    for g in glyphs:
        if g == "+":
            gray[TOP + 16:TOP + 18, x] = 0
            x, joined = x + 1, True
            continue
        if not joined:
            x += 3
        if g == ".":
            gray[TOP + 16:TOP + 20, x:x + 4] = 0
            x += 4
        elif g == "-":
            gray[TOP + 9:TOP + 12, x:x + 8] = 0
            x += 8
        elif g == "=":
            gray[TOP + 7:TOP + 9, x:x + 12] = gray[TOP + 12:TOP + 14, x:x + 12] = 0
            x += 12
        elif g == "⨀":
            gray[TOP:TOP + 20, x:x + 24] = _ring()
            x += 24
        elif g in "[]":
            gray[TOP:TOP + 20, x:x + 6] = _bracket(g)
            x += 6
        else:
            gray[TOP:TOP + 20, x:x + WIDTHS[g]] = 0
            x += WIDTHS[g]
        joined = False
    return x


def _page(words):
    """The picture, Tesseract's hOCR and its text-only PDF for ``words``: (what Tesseract read, the glyphs, and
    how sure Tesseract was of the word, 90 unless given)."""
    gray = np.full((HEIGHT, 400), 255, np.uint8)
    spans, x = [], 0
    for text, glyphs, *sure in words:
        end = _draw(gray, x, glyphs)
        spans.append(f"<span class='ocrx_word' id='w{len(spans)}' title='bbox {x} 0 {end + 1} {HEIGHT - 1}; "
                     f"x_wconf {sure[0] if sure else 90}'>{text}</span>")
        x = end + 12
    hocr = "<div class='ocr_page'>" + " ".join(spans) + "</div>"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((10, 10), "x")
    tj = b"".join(b"[ <" + (t + " ").encode("utf-16-be").hex().upper().encode() + b"> ] TJ\n" for t, *_ in words)
    doc.update_stream(page.get_contents()[0], b"BT /F1 10 Tf 10 10 Td\n" + tj + b"ET")
    return gray, hocr, doc.tobytes()


def _words_in(layer):
    with pymupdf.open("pdf", layer) as doc:
        stream = b"".join(doc.xref_stream(x) for x in doc[0].get_contents())
    return [bytes.fromhex(h.decode()).decode("utf-16-be").strip() for h in glyph_ocr.TJ.findall(stream)]


def test_the_figurines_tesseract_misread_are_put_back_in_its_text_layer():
    gray, hocr, layer = _page([
        ("17.2d4", ["1", "7", ".", "♗", "d", "4"]),  # ♗ read as "2"
        ("Hc7", ["♖", "+", "c", "7"]),  # ♖ read as "H", touching the "c"
        ("1l.2d4", ["1", "1", ".", "♗", "d", "4"]),  # the whole word read again: the full stop by its shape
        ("cxd4", ["c", "x", "d", "4"]),  # a pawn's capture: Tesseract saw its case, the network cannot
        ("the", ["d", "c", "x"]),  # a word without a digit is not a move: left alone whatever it looks like
    ])
    fixed, changed = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs())
    assert _words_in(fixed) == ["17.♗d4", "♖c7", "11.♗d4", "cxd4", "the"]
    assert changed == 3


def test_a_move_tesseract_read_without_a_digit_is_read_again():
    gray, hocr, layer = _page([
        ("cxdl", ["c", "x", "d", "1"]),  # the 1 read as "l": a move all the same
        ("cdo", ["♗", "d", "4"], 20),  # read as letters, and Tesseract doubted the word
        ("cdo", ["♗", "d", "4"]),  # the same word read surely: a word, left alone
        ("dl", ["d", "c"]),  # may be a move, but its glyphs spell none
    ])
    fixed, changed = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs())
    assert _words_in(fixed) == ["cxd1", "♗d4", "cdo", "dl"] and changed == 2


@pytest.mark.parametrize("text, sure, read", [
    ("Rxfl", 95, True), ("bS.", 95, True), ("hé!,", 95, True), ("Bal", 95, True), ("20.Rael", 95, True),
    ("the", 95, False), ("ches", 76, True), ("approaches", 40, False), ("e4-pawn", 95, True),
])
def test_which_words_are_read_again(text, sure, read):
    assert glyph_ocr._worth_reading(text, sure) is read


def test_the_hocr_says_how_sure_tesseract_was_of_each_word():
    hocr = ("<span class='ocrx_word' id='w1' title='bbox 1 2 3 4; x_wconf 37'>bho</span>"
            "<span class='ocrx_word' id='w2' title='bbox 5 6 7 8'>a&amp;b</span>")
    assert glyph_ocr._hocr_words(hocr) == [((1, 2, 3, 4), "bho", 37), ((5, 6, 7, 8), "a&b", 100)]


def test_a_word_read_unsurely_is_left_as_tesseract_read_it():
    class Unsure(FakeGlyphs):
        def probabilities(self, glyphs):
            p = super().probabilities(glyphs)
            return np.where(p > 0.5, 0.5, p)

    gray, hocr, layer = _page([("17.2d4", ["1", "7", ".", "♗", "d", "4"])])
    fixed, changed = glyph_ocr.fix_figurines(layer, hocr, gray, Unsure())
    assert _words_in(fixed) == ["17.2d4"] and changed == 0
    gray, hocr, layer = _page([("17.", ["1", "7", "."]), ("Wd4", ["♗", "d", "4"])])  # a move split in two words
    fixed, changed = glyph_ocr.fix_figurines(layer, hocr, gray, Unsure())
    assert _words_in(fixed) == ["17.", "Wd4"] and changed == 0


def test_a_word_the_text_layer_cannot_spell_is_left_in_it():
    gray, hocr, layer = _page([("17.2d4", ["1", "7", ".", "♗", "d", "4"])])
    with pymupdf.open("pdf", layer) as doc:
        xref = doc[0].get_contents()[0]
        doc.update_stream(xref, doc.xref_stream(xref).replace(b"Td\n", b"Td\n[ <D800> ] TJ\n"))  # half a character
        layer = doc.tobytes()
    fixed, changed = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs())
    with pymupdf.open("pdf", fixed) as doc:
        stream = b"".join(doc.xref_stream(x) for x in doc[0].get_contents())
    assert b"[ <D800> ] TJ" in stream and "17.♗d4 ".encode("utf-16-be").hex().upper().encode() in stream
    assert changed == 1


def test_a_letter_whose_case_the_network_cannot_see_counts_both_cases():
    c = np.zeros((20, WIDTHS["c"]), np.uint8)
    chars, sure = FakeGlyphs().read([c])
    assert chars == ["C"] and sure[0] == pytest.approx(0.99)


def test_a_square_is_written_small_and_a_piece_keeps_the_case_tesseract_saw():
    assert glyph_ocr._notation_reading(list("♖C7"), "Hc7") == "♖c7"
    assert glyph_ocr._notation_reading(list("Cxd4"), "cxd4") == "cxd4"
    assert glyph_ocr._notation_reading(list("Cxd4"), "Cxd4") == "Cxd4"
    assert glyph_ocr._notation_reading(list("C4."), "c4,") == "c4."


def test_an_evaluation_sign_tesseract_cannot_read_is_put_after_the_move():
    gray, hocr, layer = _page([
        ("11.0-0£", ["1", "1", ".", "0", "-", "0", "⩲"]),  # the network doubts the zeros, not the sign
        ("17.d4", ["1", "7", ".", "d", "4"]),  # nothing after the move: left alone
    ])
    fixed, changed = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs())
    assert _words_in(fixed) == ["11.0-0⩲", "17.d4"] and changed == 1


def _sure(word: str, unsure: dict | None = None) -> list[tuple[str, float]]:
    return [(c, (unsure or {}).get(c, 1.0)) for c in word]


@pytest.mark.parametrize("text, reads, expected", [
    ("11.0-0£)", _sure("11.0-0⩲)", {"0": 0.62}), "11.0-0⩲)"),  # castling, the zeros doubted
    ("11.0—0£)", _sure("11.0-0⩲)", {"0": 0.62}), "11.0—0⩲)"),  # … with the long dash of an old book
    ("12.e300]", _sure("12.e3∞1", {"1": 0.79}), "12.e3∞]"),  # the bracket read as "1": Tesseract's stays
    ("2xg5+.", _sure("♘xg5⩲.", {"♘": 0.81}), "2xg5⩲."),  # the move stays as Tesseract read it
    ("12.e3", _sure("12.e3⩲"), "12.e3⩲"),  # Tesseract dropped the sign
    ("10...0-0!2N", _sure("10...0-0!?N", {"0": 0.62}), "10...0-0!?N"),  # what cannot follow a move: "2"
    ("12.e3!", _sure("12.e3!"), None),  # signs Tesseract reads are left to it …
    ("12.e3!", _sure("12.e3!?"), None),  # … even when the glyphs say more
    ("f3's", _sure("f3's"), None),  # no sign after the move
    ("12.e4+", _sure("12.e3⩲"), None),  # not the same move
    ("12.e3+", _sure("12.e3⩲", {"⩲": 0.5}), None),  # an unsure sign
    ("e4-pawn", _sure("e4-pawn"), None),  # a word after the move, not signs
    ("12.e3⩲;", _sure("12.e3⩲;"), None),  # nothing to change
    ("12.e3+", [*_sure("12.e"), ("3⩲", 1.0)], None),  # the move ends inside a glyph read as two characters
])
def test_the_signs_after_a_move_come_from_its_glyphs(text, reads, expected):
    assert glyph_ocr._signed(text, reads) == expected


def test_two_glyphs_whose_columns_touch_are_read_apart():
    picture = np.full((20, 29), 255, np.uint8)
    picture[0:10, 0:18] = 0  # a figurine, 18 wide …
    picture[12:20, 16:29] = 0  # … and an "x", 13 wide, under its last two columns without touching it
    assert [p.shape[1] for p, _ in glyph_ocr._split(picture)] == [18, 13]
    reads = glyph_ocr._read_words(FakeGlyphs(), [[(picture, "", 0, 24)]])  # 29 wide: nothing the network knows
    assert [c for c, _ in reads[0]] == ["♖", "x"]


def test_the_strokes_of_one_glyph_stay_together():
    equals = np.full((12, 10), 255, np.uint8)
    equals[2:4, :] = equals[8:10, :] = 0
    i = np.full((20, 4), 255, np.uint8)
    i[0:3, 1:3] = i[6:20, :] = 0
    assert glyph_ocr._split(equals) is None and glyph_ocr._split(i) is None


def test_a_round_glyph_in_a_move_number_is_a_zero():
    gray, hocr, layer = _page([("1O.2d4", ["1", "0", ".", "♗", "d", "4"])])  # the network doubts zero or O
    fixed, changed = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs())
    assert _words_in(fixed) == ["10.♗d4"] and changed == 1
    number = glyph_ocr._number
    assert number([("1", .99, 0), ("O", .6, .99), (".", 1, 0)]) == [("1", .99), ("0", .99), (".", 1)]
    assert number([("(", .99, 0), ("2", .99, 0), ("o", .7, .95), (".", 1, 0)])[2] == ("0", .95)
    assert number([("O", .6, .99), ("-", 1, 0), ("O", .6, .99)]) == [("O", .6), ("-", 1), ("O", .6)]  # castling
    assert number([("1", .99, 0), ("O", .6, .99)]) == [("1", .99), ("O", .6)]  # no full stop: not a number


def test_two_bars_are_an_equals_sign_and_the_networks_cross_a_dagger():
    gray, hocr, layer = _page([
        ("d1=2", ["d", "1", "=", "♖"]),  # "=" stretched to the network's square looks like another glyph
        ("2d7t", ["♖", "d", "7", "✝"]),  # a check printed as a dagger, which the network names a cross
    ])
    fixed, changed = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs())
    assert _words_in(fixed) == ["d1=♖", "♖d7†"] and changed == 2


def test_a_ring_with_a_dot_in_it_is_the_zugzwang_sign():
    gray, hocr, layer = _page([("17.d40", ["1", "7", ".", "d", "4", "⨀"])])  # to the network, a zero or an O
    fixed, changed = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs())
    assert _words_in(fixed) == ["17.d4⨀"] and changed == 1
    assert glyph_ocr._ringed(_ring())
    assert not glyph_ocr._ringed(_ring(dot=False))  # an O
    assert not glyph_ocr._ringed(_ring(20, 13))  # a zero, narrower


def test_glyphs_touching_in_a_row_are_cut_apart_as_deep_as_allowed():
    ink = np.zeros((20, 56), bool)
    ink[:, 0:18] = ink[:, 19:37] = ink[:, 38:56] = True  # three wide glyphs …
    ink[16:18, 18] = ink[16:18, 37] = True  # … joined by thin strokes
    assert glyph_ocr._glyph_spans(ink) == [(0, 18), (18, 37), (37, 56)]
    assert glyph_ocr._glyph_spans(ink, 1) == [(0, 18), (18, 56)]
    assert glyph_ocr._glyph_spans(ink, 0) == [(0, 56)]


@pytest.mark.parametrize("rows", [1, 2, 5])
def test_a_rule_taken_for_a_word_does_not_stop_the_reading(rows):
    """Tesseract gives a thin line across the page as a word: a row high, its cut left a half with no ink."""
    spans = glyph_ocr._glyph_spans(np.ones((rows, 5000), bool))
    assert spans[0][0] == 0 and spans[-1][1] == 5000
    assert all(a < b for a, b in spans)


def test_a_wide_glyph_whose_pieces_do_not_read_is_read_whole():
    gray, hocr, layer = _page([("17.d400", ["1", "7", ".", "d", "4", "∞"])])  # "∞": wider than tall, one glyph
    fixed, changed = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs())
    assert _words_in(fixed) == ["17.d4∞"] and changed == 1


def test_a_word_box_that_starts_inside_a_glyph_takes_the_whole_glyph():
    gray, hocr, layer = _page([("2d4", ["♗", "d", "4"])])
    hocr = hocr.replace("bbox 0 0", "bbox 9 0")  # Tesseract's word starts in the middle of the ♗
    fixed, changed = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs())
    assert _words_in(fixed) == ["♗d4"] and changed == 1


class Loops(glyph_ocr.GlyphClassifier):
    """Reads a glyph at least twice as wide as tall as "∞", any other unsurely."""

    def __init__(self):
        self.classes = ["∞", "+"]

    def probabilities(self, glyphs):
        return np.array([[0.99, 0.01] if g.shape[1] >= 2 * g.shape[0] else [0.5, 0.5] for g in glyphs])


def test_a_sign_drawn_as_equals_over_or_under_infinity_is_read_as_that_sign():
    equals = np.full((7, 26), 255, np.uint8)
    equals[0:2] = equals[5:7] = 0
    gap, infinity = np.full((3, 26), 255, np.uint8), np.hstack([_ring(12, 13, dot=False)] * 2)
    over, under = np.vstack([equals, gap, infinity]), np.vstack([infinity, gap, equals])
    reads = glyph_ocr._read_words(Loops(), [[(over, "", 0, 22)], [(under, "", 0, 22)], [(equals, "=", 0, 22)]])
    assert reads == [[("⯹", 0.99)], [("=∞", 0.99)], [("=", 1.0)]]
    assert glyph_ocr._with_bars(infinity) is None


def _square(side=20, edges=(2, 2, 2, 2)):
    """The outline of a square, its top, bottom, left and right edges so thick."""
    picture = np.full((side, side), 255, np.uint8)
    top, bottom, left, right = edges
    picture[:top] = picture[side - bottom:] = 0
    picture[:, :left] = picture[:, side - right:] = 0
    return picture


def test_an_empty_square_is_the_box_sign_but_a_shadowed_one_is_not():
    assert glyph_ocr._shape(_square(), 2, 24) == "□"
    assert glyph_ocr._shape(_square(edges=(2, 5, 2, 5)), 2, 24) == ""  # the box set before a paragraph
    assert glyph_ocr._shape(_ring(20, 20, dot=False), 2, 24) == ""  # an O
    assert glyph_ocr._shape(np.full((20, 20), 255, np.uint8), 2, 24) == ""  # no ink at all


@pytest.mark.parametrize("reading, text, expected", [
    ("30.♖xf7", "30.Rxf7?", "30.♖xf7?"),  # the "?" went into the glyph read as "f7"
    ("♖xf7+", "Rxf7+!", "♖xf7+!"),
    ("e4.", "e4?.", "e4?."),
    ("0-0", "O-O!", "0-0!"),
    ("e4⩲", "e4+", "e4⩲"),  # not a mark: the glyphs' reading stays
    ("e4", "e4?+", "e4"),
    ("e4!", "e5!?", "e4!"),  # not the same move
])
def test_the_marks_tesseract_read_after_the_move_are_kept(reading, text, expected):
    assert glyph_ocr._marks_kept(reading, text) == expected


def test_a_move_tesseract_split_after_its_number_is_read_as_one_word():
    gray, hocr, layer = _page([
        ("17.4", ["1", "7", ".", "♖"]), ("d4", ["d", "4"]),  # ♖ read as a digit, the rest of the move apart
        ("14.", ["1", "4", "."]), ("cxd4", ["c", "x", "d", "4"]),  # no piece: a pawn's move keeps its space
        ("17.", ["1", "7", "."]), ("♗d4c4", ["♗", "d", "4", "c", "4"]),  # two moves read together stay apart
    ])
    fixed, changed = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs())
    assert _words_in(fixed) == ["17.♖d4", "", "14.", "cxd4", "17.", "♗d4c4"] and changed == 2


def test_the_figurine_tesseract_left_out_of_both_words_is_read_with_them():
    gray, hocr, layer = _page([("17.", ["1", "7", "."]), ("d4", ["♗", "d", "4"])])
    hocr = hocr.replace("bbox 18 0", "bbox 35 0")  # the ♗ (x 18 to 32) in neither word
    fixed, _ = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs())
    assert _words_in(fixed) == ["17.♗d4", ""]


@pytest.mark.parametrize("first, second, apart, pair", [
    ("17.", "♗d4", 10, True), ("(17...", "Wd4", 10, True), ("13.8", "xa8", 10, True), ("7", "...♗f5!", 10, True),
    ("17.", "♗d4", 40, False),  # too far for one move
    ("17.", "18.", 10, False), ("1936.", "(The", 10, False), ("the", "♗d4", 10, False), ("17.♗d4", "e5", 10, False),
])
def test_which_neighbouring_words_may_be_one_move(first, second, apart, pair):
    words = [glyph_ocr.Word((0, 0, 30, 23), first), glyph_ocr.Word((30 + apart, 0, 80, 23), second)]
    assert bool(glyph_ocr._split_moves(words, {})) is pair


def test_words_on_two_lines_are_not_one_move():
    words = [glyph_ocr.Word((0, 0, 30, 23), "17."), glyph_ocr.Word((40, 30, 80, 53), "♗d4")]
    assert glyph_ocr._split_moves(words, {}) == []


def test_ratica_doctor_says_whether_the_figurines_of_scans_can_be_read(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RATICA_HOME", str(tmp_path))
    monkeypatch.setattr(textocr, "find_tesseract", lambda: "tesseract")
    cli.main(["doctor"])
    assert "no glyph model at" in capsys.readouterr().out
    model, meta = glyph_ocr.model_paths()
    model.parent.mkdir(parents=True)
    model.write_bytes(b"weights")
    meta.write_text("{}", encoding="utf-8")
    cli.main(["doctor"])
    assert f"Their figurines are read with {model}" in capsys.readouterr().out


def test_a_bracket_is_told_by_its_shape_and_the_move_after_it_is_read():
    # "[" is an "L" to the network, which is unsure of it: the word is not read anew
    gray, hocr, layer = _page([("[17.2d4]", ["[", "1", "7", ".", "♗", "d", "4", "]"])])
    fixed, _ = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs())
    assert _words_in(fixed) == ["[17.♗d4]"]


@pytest.mark.parametrize("picture, shape", [
    (_bracket("["), "["), (_bracket("]"), "]"), (_bracket("[", tall=40, wide=10), "["),
    (_bracket("[", top=False), ""),  # an "L"
    (_bracket("[", top=False, bottom=False), ""),  # a stroke: "|", "l", "1"
    (_bracket("[", wide=16), ""),  # too wide for a bracket: an "E" or a "C"
    (_bracket("[", tall=8, wide=3), ""),  # too short for the line
])
def test_which_glyphs_are_brackets(picture, shape):
    assert glyph_ocr._shape(picture, 0, 24) == shape


def _read(text, sure=0.99):
    return [(c, sure) for c in text]


def test_a_word_tesseract_is_sure_of_is_not_made_a_move():
    """The font's "l" and "1" are one shape: "el" was written "e1" all over Spanish books, and "Tal" "Ta1"."""
    assert glyph_ocr._spelled_anew(_read("e1"), "el", 95) is None
    assert glyph_ocr._spelled_anew(_read("Ta1"), "Tal,", 92) is None
    assert glyph_ocr._spelled_anew(_read("e1"), "el", 40) == "e1"  # it doubted the word
    assert glyph_ocr._spelled_anew(_read("Rel"), "Rel", 95) is None


def test_the_number_of_a_move_stays_one():
    assert glyph_ocr._spelled_anew(_read("Q2.e4"), "12.e4", 90) is None
    assert glyph_ocr._spelled_anew(_read("♕2.e4"), "12.e4", 90) is None
    assert glyph_ocr._spelled_anew(_read("12.e5"), "12.e4", 60) == "12.e5"
    assert glyph_ocr._spelled_anew(_read("⌓8...♗e7)"), "8...2€7)", 60) == "⌓8...♗e7)"  # a sign before the number
    assert glyph_ocr._spelled_anew(_read("4♕h6+"), "4.Wh6+", 60) == "4.♕h6+"  # the dot was too faint to be read
    assert glyph_ocr._spelled_anew(_read("4Nf3+"), "4.Wf3+", 60) == "4.Nf3+"
    assert glyph_ocr._spelled_anew(_read("1]...c5!"), "11...c5!", 60) is None
    assert glyph_ocr._spelled_anew(_read("e4"), "64", 60) == "e4"  # a number with no dot is a square misread
    assert glyph_ocr._spelled_anew(_read("...e5."), "...¢5.", 60) == "...e5."  # no number


def test_a_low_short_slash_is_a_comma():
    comma, slash = np.zeros((9, 4)), np.zeros((30, 12))
    assert glyph_ocr._low_comma(comma, 24, 33, "/") == ","
    assert glyph_ocr._low_comma(slash, 0, 33, "/") == "" and glyph_ocr._low_comma(comma, 24, 33, "a") == ""


def test_a_page_of_many_glyphs_is_read_in_parts(tmp_path):
    """All the glyphs of a dense page at once took gigabytes."""
    _, model, meta = _model_files(tmp_path)
    classifier = glyph_ocr.load(model, meta)
    glyphs = [np.random.default_rng(k).integers(0, 256, (32, 32)).astype(np.uint8) for k in range(glyph_ocr.BATCH + 3)]
    sizes, part = [], classifier._batch
    classifier._batch = lambda g: sizes.append(len(g)) or part(g)
    whole = classifier.probabilities(glyphs)
    assert sizes == [glyph_ocr.BATCH, 3] and np.allclose(whole[-3:], part(glyphs[-3:]), atol=1e-6)


class Doubting(FakeGlyphs):
    """The network less sure of some glyphs: {character: how surely it is seen}."""

    def __init__(self, **less):
        super().__init__()
        self.less = less.get("less", {})

    def probabilities(self, glyphs):
        p = super().probabilities(glyphs)
        for row in p:
            best = self.classes[int(row.argmax())]
            if best in self.less and row.max() > 0.9:
                row[row.argmax()] = self.less[best]
        return p


@pytest.mark.parametrize("family, read", [("figurine", ["17.♗d4", "2d4d"]), ("", ["17.2d4", "2d4d"]),
                                          ("letters", ["17.2d4", "2d4d"])])
def test_a_figurine_seen_less_surely_is_taken_in_a_whole_move_of_a_book_of_figurines(family, read):
    gray, hocr, layer = _page([("17.2d4", ["1", "7", ".", "♗", "d", "4"]), ("2d4d", ["♗", "d", "4", "d"])])
    fixed, _ = glyph_ocr.fix_figurines(layer, hocr, gray, Doubting(less={"♗": 0.6}), glyph_ocr.Print(family, "eng"))
    assert _words_in(fixed) == read


@pytest.mark.parametrize("text, whole", [
    ("♖f1", True), ("12.♖f1!?", True), ("(12...♘gxf3±", True), ("exd8=♕+", True), ("♕:h7", True), ("♘g1-f3", True),
    ("♖2f1%", False), ("♔e4♔", False), ("♔f", False), ("♔erzevom", False), ("♖f1x", False),
])
def test_what_a_whole_move_is(text, whole):
    assert bool(glyph_ocr.WHOLE_MOVE.match(text)) is whole


@pytest.mark.parametrize("text, glyphs, less, read", [
    ("cxd4F", ["c", "x", "d", "4", "∞"], 0.85, "cxd4∞"),
    ("cxd40]", ["c", "x", "d", "4", "∞", "]"], 0.85, "cxd4∞]"),
    ("cxd4F", ["c", "x", "d", "4", "∞"], 0.7, "cxd4F"),  # seen too unsurely
    ("cxd4!", ["c", "x", "d", "4", "∞"], 0.85, "cxd4!"),  # a mark is no misread sign
    ("cxd4±", ["c", "x", "d", "4", "∞"], 0.85, "cxd4±"),  # a sign Tesseract did read
])
def test_what_follows_a_move_becomes_the_sign_the_network_sees_there(text, glyphs, less, read):
    gray, hocr, layer = _page([(text, glyphs)])
    fixed, _ = glyph_ocr.fix_figurines(layer, hocr, gray, Doubting(less={"∞": less}))
    assert _words_in(fixed) == [read]


@pytest.mark.parametrize("reading, tesseract, family, lang, printed", [
    ("♔d8-c7", "Ф98—с7", "", "rus", "Фd8-c7"),  # no piece of a Russian book is a figurine: the queen is its letter
    ("♔d8", "98", "", "rus", ""),  # no letter to put there: the word stays
    ("Cc8-b7", "Сс8—№7", "", "rus", "Сc8-b7"),  # the Latin C is the Cyrillic С
    ("Kpd3-c3", "Кр43—с3", "", "rus", "Крd3-c3"),
    ("Kpa7--b7", "Кра7-57", "", "rus", "Крa7-b7"),
    ("2.sf3", "2.Sf3", "letters", "deu", "2.Sf3"),
    ("15.sd7!!", "15.5d7!!", "letters", "deu", "15.Sd7!!"),
    ("♔e5:", "Se5:", "letters", "deu", "Se5:"),
    ("♗d4", "2d4", "figurine", "eng", "♗d4"),
    ("cxd4", "cxd4", "letters", "deu", "cxd4"),
])
def test_the_piece_is_written_as_the_book_prints_it(reading, tesseract, family, lang, printed):
    assert glyph_ocr._as_printed(reading, tesseract, glyph_ocr.Print(family, lang)) == printed


def test_no_figurine_goes_into_a_book_of_letters():
    words = [("17.2d4", ["1", "7", ".", "♗", "d", "4"]), ("17.", ["1", "7", "."]), ("xd4", ["♗", "d", "4"])]
    gray, hocr, layer = _page(words)
    for book in (glyph_ocr.Print("letters", "deu"), glyph_ocr.Print("", "rus")):
        fixed, _ = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs(), book)
        assert not any(c in glyph_ocr.FIGURINES for c in "".join(_words_in(fixed)))


@pytest.mark.parametrize("glyph, text, count, family", [("♗", "2d4", 30, "figurine"), ("d", "dd4", 30, "letters"),
                                                        ("♗", "2d4", 29, "")])
def test_what_a_book_prints_its_pieces_with_is_told_from_its_squares(glyph, text, count, family):
    gray, hocr, _ = _page([(text, [glyph, "d", "4"])] * 3)
    page = (hocr, gray)
    pages = [page] * (count // 3) + ([] if count % 3 == 0 else [_page([(text, [glyph, "d", "4"])] * (count % 3))[1::-1]])
    assert glyph_ocr.family(pages, FakeGlyphs()) == family


@pytest.mark.parametrize("figurines, family", [(30, "figurine"), (5, ""), (1, "letters")])
def test_figurines_of_a_drawing_the_network_doubts_are_figurines_too(figurines, family):
    words = [("2d4", ["♗", "d", "4"])] * figurines + [("dd4", ["d", "d", "4"])] * (30 - figurines)
    pages = [_page(words[n:n + 3])[1::-1] for n in range(0, 30, 3)]
    assert glyph_ocr.family(pages, Doubting(less={"♗": 0.7})) == family


def test_the_two_dots_of_a_capture_are_not_an_equals_sign():
    tall = np.full((20, 6), 255, np.uint8)
    assert glyph_ocr._glyph_read(tall, "", "=", 0.95, 0.0)[0] == ":"
    assert glyph_ocr._glyph_read(tall.T, "", "=", 0.95, 0.0)[0] == "="


@pytest.mark.parametrize("text, read", [("cxd4+", "cxd4+"), ("cxd4†", "cxd4†"), ("cxd4#", "cxd4#"),
                                        ("cxd4+F", "cxd4+∞"), ("cxd4#F", "cxd4#∞"), ("cxd4+=", "cxd4∞")])
def test_a_check_is_never_taken_for_a_sign(text, read):
    gray, hocr, layer = _page([(text, ["c", "x", "d", "4", "∞"])])
    fixed, _ = glyph_ocr.fix_figurines(layer, hocr, gray, Doubting(less={"∞": 0.85}))
    assert _words_in(fixed) == [read]


@pytest.mark.parametrize("text, seen, read", [("cxd4+", "⩲", "cxd4⩲"), ("cxd4+)", "⩲", "cxd4⩲)"), ("cxd4!+", "⩲", "cxd4!⩲"),
                                              ("cxd4+", "∞", "cxd4+"), ("cxd4#", "⩲", "cxd4#"), ("cxd4†", "⩲", "cxd4†")])
def test_a_plus_alone_is_a_sign_only_where_one_with_a_plus_is_seen(text, seen, read):
    """Tesseract reads "⩲" as "+" in poor scans; a mate, or another sign than one with a plus in it, changes nothing."""
    gray, hocr, layer = _page([(text, ["c", "x", "d", "4", seen])])
    fixed, _ = glyph_ocr.fix_figurines(layer, hocr, gray, Doubting(less={seen: 0.85}))
    assert _words_in(fixed) == [read]


@pytest.mark.parametrize("words, read", [
    ([("YH", ["♗"]), ("d4", ["d", "4"])], ["♗d4", ""]),  # one figurine taken for two letters, apart from its square
    ([("YH", ["♗"]), (":d4+", ["x", "d", "4", "c"])], ["♗:d4+", ""]),
    ([("17.4%", ["1", "7", ".", "♗"]), ("d4", ["d", "4"])], ["17.♗d4", ""]),
    ([("YHd4", ["♗", "d", "4"])], ["♗d4"]),
    ([("Hd4", ["♗", "d", "4"])], ["♗d4"]),
    ([("YH", ["♗"]), ("the", ["d", "c", "x"])], ["♗", "the"]),  # no move: two words still
])
def test_a_figurine_taken_for_two_letters_is_one_piece_of_its_move(words, read):
    gray, hocr, layer = _page(words)
    fixed, _ = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs(), glyph_ocr.Print("figurine", "eng"))
    assert _words_in(fixed) == read


@pytest.mark.parametrize("text, left, top, twice", [
    ("d8", 130, 0, True), ("d8", 195, 0, False), ("d8", 130, 60, False),  # beside it, on the line below
    ("e8", 130, 0, False),  # not what the first one ends with
])
def test_a_word_inside_the_one_before_it_is_not_read_twice(text, left, top, twice):
    words = [glyph_ocr.Word((0, 0, 170, 36), "21..."), glyph_ocr.Word((left, top, left + 38, top + 40), text)]
    assert glyph_ocr._read_twice(words, {0: "21...♕d8"}) == ([1] if twice else [])
    assert glyph_ocr._read_twice(words, {}) == []


def test_the_capture_after_a_figurine_taken_for_two_letters_stays():
    gray, hocr, _ = _page([("YW:d4", ["♗", "x", "d", "4"])])
    assert glyph_ocr._figurines_seen(glyph_ocr._hocr_words(hocr), gray, FakeGlyphs())[0] == {0: "♗:d4"}


@pytest.mark.parametrize("text, less, read", [
    ("Ba2:", {":": 0.51}, "B♔a2:"),  # the colon is doubted, but Tesseract read one too
    ("Ba2", {":": 0.51}, "Ba2"),  # … and here it did not
    ("Ba2:", {":": 0.51, "a": 0.7}, "Ba2:"),  # another glyph is doubted
])
def test_a_doubted_mark_that_closes_a_word_does_not_cost_its_figurine(monkeypatch, text, less, read):
    """"B♔a2:", where the black king stands, in a line of bold: the network was unsure of the colon alone, and the word
    stayed as Tesseract read it, a move of the bishop."""
    gray, hocr, layer = _page([(text, ["d", "♗", "c", "4", "7"], 1)])
    seen = [(char, less.get(char, 1.0)) for char in "B♔a2:"]
    monkeypatch.setattr(glyph_ocr, "_read_words", lambda model, words: [seen for _ in words])
    fixed, _ = glyph_ocr.fix_figurines(layer, hocr, gray, FakeGlyphs(), glyph_ocr.Print("figurine", "eng"))
    assert _words_in(fixed) == [read]


@pytest.mark.parametrize("glyphs, text, read", [
    ("♖xcl#", "Bxcl#", "♖xc1#"), ("(♔hl", "(Gh]", "(♔h1"), ("12.♗bS+", "12.QbS+", "12.♗b5+"), ("bxcl", "bxcl", "bxc1"),
    ("fS", "fS", "f5"), ("7.fs", "7.fS", "7.f5"),  # the network does not tell the case, Tesseract does
    ("as", "as", "as"), ("el", "el", "el"), ("♖cla", "Hcla", "♖cla"),
])
def test_a_glyph_after_the_file_of_a_square_is_its_rank(glyphs, text, read):
    """A "1" is drawn like an "l", and a "5" like an "S", in many books: the network is unsure of them."""
    got = glyph_ocr._with_rank([(c, 0.6 if c in "lSs" else 1.0) for c in glyphs], text)
    assert "".join(c for c, _ in got) == read
    assert all(p == 1.0 for _, p in got) is (read != glyphs)


def test_a_figurine_already_seen_may_be_read_less_surely():
    read = [("♕", 0.6), ("a", 1.0), ("4", 1.0)]
    assert glyph_ocr._all_sure(read, "♕ad")
    assert not glyph_ocr._all_sure(read, "Wad")
    assert not glyph_ocr._all_sure([("♕", 0.6), ("a", 0.8), ("4", 1.0)], "♕ad")


@pytest.mark.parametrize("first, second, apart, seen, sure, read", [
    ("4", ":b6", 3, "♘", 1.0, "♘:b6"),
    ("36...A)", ":c3+", 3, "36...♘", 1.0, "36...♘:c3+"),
    ("4", ":b6", 3, "♘", 0.9, None),  # not surely a figurine
    ("4", ":b6", 3, "4", 1.0, None),
    ("4", ":b6", 30, "♘", 1.0, None),  # too far
    ("4", "b6", 3, "♘", 1.0, None),  # no capture
    ("1", ":0", 3, "♘", 1.0, None),  # a result
])
def test_the_piece_of_a_capture_read_apart_is_put_back(monkeypatch, first, second, apart, seen, sure, read):
    monkeypatch.setattr(glyph_ocr, "_word_glyphs", lambda gray, box, depth: [None] * len(seen))
    monkeypatch.setattr(glyph_ocr, "_read_words", lambda model, words: [[(c, sure) for c in seen] for _ in words])
    words = [glyph_ocr.Word((0, 0, 20, 20), first, 50), glyph_ocr.Word((20 + apart, 0, 60, 20), second, 50)]
    got = glyph_ocr._captures_joined(words, {}, None, None)
    assert got == ({0: read, 1: ""} if read else {})
