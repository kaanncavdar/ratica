import io
import pickle
import sys
import types
import zipfile
from collections import OrderedDict

import numpy as np
import pymupdf
import pytest

from ratica import boardfonts, diagram_ocr
from ratica.docmodel import Block, Book

SHAPES = {"features.0.weight": (32, 1, 3, 3), "features.0.bias": (32,), "features.4.weight": (64, 32, 3, 3),
          "features.4.bias": (64,), "features.8.weight": (128, 64, 3, 3), "features.8.bias": (128,),
          "classifier.1.weight": (256, 8192), "classifier.1.bias": (256,), "classifier.4.weight": (13, 256),
          "classifier.4.bias": (13,)}
for norm, n in ((1, 32), (5, 64), (9, 128)):
    SHAPES.update({f"features.{norm}.{k}": (n,) for k in ("weight", "bias", "running_mean", "running_var")})


def _weights(seed=0):
    rng = np.random.default_rng(seed)
    state = {k: (rng.standard_normal(shape) * 0.1).astype(np.float32) for k, shape in SHAPES.items()}
    for norm in (1, 5, 9):
        state[f"features.{norm}.running_var"] = np.abs(state[f"features.{norm}.running_var"]) + 0.5
    return state


def _save_like_torch(state, path, extra_global=None, plain=False):
    """A checkpoint laid out as ``torch.save`` writes it, made without torch: stand-in ``torch`` modules give
    the pickle the same global names. ``plain``: the state dict alone, as ``torch.save(model.state_dict())``."""
    torch, utils = types.ModuleType("torch"), types.ModuleType("torch._utils")

    class FloatStorage:
        pass

    def _rebuild_tensor_v2(*args):
        pass

    FloatStorage.__module__, _rebuild_tensor_v2.__module__ = "torch", "torch._utils"
    FloatStorage.__qualname__, _rebuild_tensor_v2.__qualname__ = "FloatStorage", "_rebuild_tensor_v2"
    torch.FloatStorage, utils._rebuild_tensor_v2, torch._utils = FloatStorage, _rebuild_tensor_v2, utils
    storages = {}

    class Tensor:
        def __init__(self, array):
            self.array = np.ascontiguousarray(array, dtype=np.float32)

        def __reduce__(self):
            key = str(len(storages))
            storages[key] = self.array.tobytes()
            strides = tuple(s // 4 for s in self.array.strides)
            return _rebuild_tensor_v2, (("storage", FloatStorage, key, "cpu", self.array.size), 0,
                                        self.array.shape, strides, False, OrderedDict())

    class Pickler(pickle.Pickler):
        def persistent_id(self, obj):
            return obj if isinstance(obj, tuple) and obj[:1] == ("storage",) else None

    saved = {"model_state": OrderedDict((k, Tensor(v)) for k, v in state.items()),
             "metadata": {"arch_version": "cnn-gray-64-linear", "class_names": ["empty", *"PNBRQKpnbrqk"]},
             "temperature": 1.0}
    if plain:
        saved = saved["model_state"]
    if extra_global is not None:
        saved["extra"] = extra_global
    buffer = io.BytesIO()
    old = {k: sys.modules.get(k) for k in ("torch", "torch._utils")}
    sys.modules.update({"torch": torch, "torch._utils": utils})
    try:
        Pickler(buffer, protocol=2).dump(saved)
    finally:
        for k, v in old.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("archive/data.pkl", buffer.getvalue())
        for key, data in storages.items():
            z.writestr(f"archive/data/{key}", data)


def _reference(state, x):
    """The network as written, batch norm unfolded: what the folded numpy forward pass must reproduce."""
    def conv(x, w, b):
        n, c, h, wd = x.shape
        p = np.pad(x, ((0, 0), (0, 0), (1, 1), (1, 1)))
        out = np.zeros((n, w.shape[0], h, wd), dtype=np.float64)
        for i in range(3):
            for j in range(3):
                out += np.einsum("nchw,oc->nohw", p[:, :, i:i + h, j:j + wd], w[:, :, i, j])
        return out + b[None, :, None, None]

    for c, bn in ((0, 1), (4, 5), (8, 9)):
        x = conv(x, state[f"features.{c}.weight"], state[f"features.{c}.bias"])
        g, beta = state[f"features.{bn}.weight"], state[f"features.{bn}.bias"]
        mean, var = state[f"features.{bn}.running_mean"], state[f"features.{bn}.running_var"]
        x = (x - mean[None, :, None, None]) / np.sqrt(var[None, :, None, None] + 1e-5) * g[None, :, None, None] \
            + beta[None, :, None, None]
        x = np.maximum(x, 0)
        n, ch, h, w = x.shape
        x = x.reshape(n, ch, h // 2, 2, w // 2, 2).max(axis=(3, 5))
    x = x.reshape(len(x), -1)
    x = np.maximum(x @ state["classifier.1.weight"].T + state["classifier.1.bias"], 0)
    logits = x @ state["classifier.4.weight"].T + state["classifier.4.bias"]
    e = np.exp(logits - logits.max(axis=1, keepdims=True))
    return e / e.sum(axis=1, keepdims=True)


def test_the_piece_classifier_runs_from_a_torch_checkpoint_without_torch(tmp_path):
    state = _weights()
    _save_like_torch(state, tmp_path / "piece_classifier.pt")
    model = diagram_ocr.load(tmp_path / "piece_classifier.pt")
    x = np.random.default_rng(1).random((3, 64, 64)).astype(np.float32)
    assert np.allclose(model.probabilities(x), _reference(state, x[:, None].astype(np.float64)), atol=1e-5)


def test_a_checkpoint_holding_anything_but_tensors_is_refused(tmp_path):
    _save_like_torch(_weights(), tmp_path / "bad.pt", extra_global=print)  # pickled as builtins.print
    with pytest.raises(diagram_ocr.ModelError):
        diagram_ocr.load(tmp_path / "bad.pt")


def test_no_model_file_means_no_reading(tmp_path):
    assert diagram_ocr.load(tmp_path / "none.pt") is None


def _board_picture(hatched=True, frame=True, margin=30, square=40, dark=0.4):
    """A diagram as a gray picture: a frame round eight by eight squares, the dark ones hatched."""
    side = 8 * square
    g = np.ones((side + 2 * margin, side + 2 * margin))
    for r in range(8):
        for c in range(8):
            if (r + c) % 2:
                y, x = margin + r * square, margin + c * square
                cell = g[y:y + square, x:x + square]
                if hatched:
                    i, j = np.indices(cell.shape)
                    cell[(i + j) % 6 < 2] = 0
                else:
                    cell[:] = dark
    if frame:
        g[margin - 3:margin, margin - 3:margin + side + 3] = 0
        g[margin + side:margin + side + 3, margin - 3:margin + side + 3] = 0
        g[margin - 3:margin + side + 3, margin - 3:margin] = 0
        g[margin - 3:margin + side + 3, margin + side:margin + side + 3] = 0
    return g


@pytest.mark.parametrize("hatched", [True, False])
def test_the_board_is_found_inside_its_frame_and_margins(hatched):
    found = diagram_ocr.board(_board_picture(hatched=hatched))
    assert found is not None and found.shape == (326, 326)  # the squares and the frame's lines, no margin
    squares = diagram_ocr.cells(found)
    light, dark = squares[18].mean(), squares[19].mean()  # c6 is light, d6 dark
    assert light > 0.95 and dark < 0.8


class FakeModel:
    """Answers every square with the given letters and probability."""

    def __init__(self, squares, sure=0.999, second=None):
        self.answers = [(squares, sure), (second or squares, sure)]
        self.calls = 0

    def probabilities(self, cells):
        squares, sure = self.answers[min(self.calls, 1)]
        self.calls += 1
        probs = np.full((64, 13), (1 - sure) / 12)
        for i, letter in enumerate(squares):
            probs[i, diagram_ocr.CLASSES.index(letter)] = sure
        return probs


def _squares(placement):
    out = []
    for rank in placement.split("/"):
        for c in rank:
            out += [""] * int(c) if c.isdigit() else [c]
    return out


FEN = "r1b1kb1r/1pqn1ppp/p3pn2/1Bp1N3/5B2/2N5/PPP1QPPP/R2R2K1"


def test_a_sure_and_plausible_reading_is_kept():
    reading = diagram_ocr.read_gray(_board_picture(), FakeModel(_squares(FEN)))
    assert reading.placement == FEN


@pytest.mark.parametrize("model", [
    FakeModel(_squares(FEN), sure=0.95),  # a square read without enough certainty
    FakeModel(_squares(FEN), second=_squares(FEN.replace("q", "Q"))),  # the second look reads otherwise
    FakeModel(_squares("k7/8/8/8/8/8/8/K6k")),  # two black kings
    FakeModel(_squares("P7/8/8/8/8/8/8/K6k")),  # a pawn on the last rank
    FakeModel(_squares("8/8/8/8/8/8/8/8")),  # nothing on the board: a picture that is no diagram
])
def test_a_doubtful_reading_keeps_the_picture(model):
    assert diagram_ocr.read_gray(_board_picture(), model) is None


def test_a_picture_that_is_no_board_is_not_read():
    assert diagram_ocr.read_gray(np.ones((300, 500)), FakeModel(_squares(FEN))) is None  # far from square
    assert diagram_ocr.read_image(b"not a picture", FakeModel(_squares(FEN))) is None


def test_the_book_s_pictures_get_their_position():
    gray = (_board_picture() * 255).astype(np.uint8)
    png = pymupdf.Pixmap(pymupdf.csGRAY, gray.shape[1], gray.shape[0], gray.tobytes(), False)
    picture = Block("b1", "image", "", 1, image=png.tobytes("png"), image_ext="png", width=180)
    other = Block("b2", "paragraph", "White to move.", 1)
    marked = Block("b3", "diagram", "t+v+lV*T", 1, image=png.tobytes("png"), image_ext="png", width=180)
    book = Book("b.pdf", "Book", [picture, other, marked])
    assert diagram_ocr.read_book(book, FakeModel(_squares(FEN))) == 1
    assert picture.fen == FEN and not other.fen
    assert not marked.fen  # a board set in a font whose position was refused: it carries marks a font would lose


def test_a_board_drawn_in_a_diagram_font_is_read_by_chessvisionoff_s_model():
    model, merida = diagram_ocr.load(), boardfonts.find("merida")
    if model is None or merida is None:
        pytest.skip("needs ChessVisionOFF's piece model and Chess Merida installed")
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=300)
    page.insert_font(fontname="board", fontbuffer=merida.data)
    for i, row in enumerate(boardfonts.rows(FEN)):
        page.insert_text((20, 40 + 24 * i), row, fontname="board", fontsize=24)
    picture = page.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY).tobytes("png")
    assert diagram_ocr.read_image(picture, model).placement == FEN


def test_a_picture_whose_position_was_read_is_drawn_in_the_diagram_font(tmp_path):
    from ratica.render import write_epub
    courier = tmp_path / "courier.otf"
    courier.write_bytes(pymupdf.Font("cour").buffer)
    font = boardfonts.load(courier)
    png = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 100, 100), False)
    png.set_rect(png.irect, (255,))
    picture = Block("b1", "image", "", 1, image=png.tobytes("png"), image_ext="png", width=180, fen=FEN)
    out = write_epub(Book(str(tmp_path / "b.pdf"), "Book", [picture]), {}, tmp_path / "b.epub", "pt", board=font)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        chapters = "".join(z.read(n).decode("utf-8") for n in names if n.endswith(".xhtml"))
    assert 'class="board"' in chapters and not any(n.endswith(".png") for n in names)


def test_an_arrow_across_empty_squares_keeps_the_picture():
    picture = _board_picture(hatched=False)
    for t in range(200):  # a line from c2 to g6, through squares the model reads as empty
        y, x = 30 + 260 - t, 30 + 100 + t
        picture[y - 2:y + 2, x - 2:x + 2] = 0
    sparse = "4k3/8/8/8/8/8/8/4K3"
    assert diagram_ocr.read_gray(_board_picture(hatched=False), FakeModel(_squares(sparse))).placement == sparse
    assert diagram_ocr.read_gray(picture, FakeModel(_squares(sparse))) is None


def test_a_side_to_move_mark_beside_the_board_is_left_out():
    board = _board_picture(hatched=False, frame=False, margin=0, dark=0.75)  # light grey squares, no frame
    mark = np.ones((board.shape[0], 48))
    mark[4:28, 12:36] = 0  # a black box at the top of a strip beside the board, as books show black to move
    found = diagram_ocr.board(np.hstack([mark, board]))
    assert found is not None and found.shape == (320, 320)
    squares = diagram_ocr.cells(found)
    assert squares[0].mean() > 0.99 and squares[1].mean() < 0.8  # the grid lies on the squares: a8 light, b8 dark


def test_a_borderless_board_with_squares_as_light_as_paper_is_taken_whole():
    board = _board_picture(hatched=False, frame=False, margin=0, dark=0.9)  # the whole picture is the board
    board[165:195, 85:115] = 0  # a piece on c4 and one on f6, far from the picture's edges
    board[85:115, 205:235] = 0
    found = diagram_ocr.board(board)
    assert found is not None and found.shape == (320, 320)
    squares = diagram_ocr.cells(found)
    assert squares[0].mean() > 0.99 and squares[1].mean() < 0.95  # a8 light, b8 dark: the grid lies on the squares


def test_a_dark_band_with_the_coordinates_round_the_board_is_left_out():
    board = _board_picture(hatched=False, frame=False, margin=0, dark=0.7)
    band = 12
    picture = np.full((320 + 2 * band, 320 + 2 * band), 0.2)  # a dark band, as Hansen's books print round the board
    picture[band:band + 320, band:band + 320] = board
    for i in range(8):  # the files and ranks printed white in the band
        picture[band + 320 + 3:band + 320 + 9, band + 40 * i + 17:band + 40 * i + 23] = 1
        picture[band + 40 * i + 17:band + 40 * i + 23, 3:9] = 1
    found = diagram_ocr.board(picture)
    assert found is not None and found.shape == (320, 320)
    assert np.array_equal(found, board)


def test_the_board_is_cut_at_the_inner_line_of_a_double_frame():
    margin, side = 30, 320
    picture = _board_picture(hatched=True, frame=False, margin=margin)
    a, b = margin - 10, margin + side + 10  # a thick line round the board, a gap of paper, then a thin grey one
    for edge in (slice(a, a + 3), slice(b - 3, b)):
        picture[edge, a:b] = 0
        picture[a:b, edge] = 0
    c, d = margin - 2, margin + side + 2
    for edge in (slice(c, c + 2), slice(d - 2, d)):  # split between two rows, fainter than ink in both
        picture[edge, c:d] = 0.6
        picture[c:d, edge] = 0.6
    found = diagram_ocr.board(picture)
    assert found is not None and max(found.shape) <= side + 4  # the squares and the thin line, not the thick one


def test_a_thick_frame_line_smudged_on_one_side_is_not_taken_for_a_double_frame():
    margin, side = 30, 320
    picture = _board_picture(hatched=True, frame=False, margin=margin)
    a, b = margin - 6, margin + side + 6  # one thick line round the board
    for edge in (slice(a, a + 6), slice(b - 6, b)):
        picture[edge, a:b] = 0
        picture[a:b, edge] = 0
    plain = diagram_ocr._frame(picture.copy())
    picture[a:b:2, b - 4] = 1  # a JPEG has lightened one column of the right-hand line
    assert diagram_ocr._frame(picture) == plain  # the box still takes in the whole line


def _double_frame(margin=30, side=320, band_below=False):
    """A board in a double frame: a thick line, three rows of paper, a thin grey line. ``band_below``: a JPEG has
    run the two lines under the board together into one band."""
    picture = _board_picture(hatched=True, frame=False, margin=margin)
    a, b = margin - 10, margin + side + 10
    for edge in (slice(a, a + 3), slice(b - 3, b)):
        picture[edge, a:b] = 0
        picture[a:b, edge] = 0
    c, d = margin - 4, margin + side + 4
    for edge in (slice(c, c + 2), slice(d - 2, d)):
        picture[edge, c:d] = 0.6
        picture[c:d, edge] = 0.6
    if band_below:
        picture[d - 2:b, a:b] = 0
    return picture


def test_a_double_frame_run_into_one_band_on_a_side_is_cut_there_as_deep_as_across():
    assert diagram_ocr._frame(_double_frame()) == (26, 26, 354, 354)  # inside the thin line, all round
    assert diagram_ocr._frame(_double_frame(band_below=True)) == (26, 26, 354, 354)


class OneAfterAnother:
    """Answers each board (looked at twice) with the next of the positions."""

    def __init__(self, *placements):
        self.models = [FakeModel(_squares(p)) for p in placements]
        self.calls = 0

    def probabilities(self, cells):
        self.calls += 1
        return self.models[(self.calls - 1) // 2].probabilities(cells)


def test_an_ending_without_pawns_stays_a_picture_in_a_book_with_boards_seen_from_black(tmp_path):
    """Nothing tells which way round such a board is, and a turned one was drawn as another position."""
    gray = (_board_picture() * 255).astype(np.uint8)
    png = pymupdf.Pixmap(pymupdf.csGRAY, gray.shape[1], gray.shape[0], gray.tobytes(), False).tobytes("png")
    ending, turned = "8/8/8/3k4/8/3K4/3R4/8", "k7/PPP5/8/8/8/8/ppp5/K7"

    def fens(*placements):
        blocks = [Block(f"b{i}", "image", "", 1, image=png, image_ext="png", width=180) for i in range(len(placements))]
        diagram_ocr.read_book(Book("b.pdf", "Book", blocks), OneAfterAnother(*placements))
        return [b.fen for b in blocks]
    assert fens(ending, FEN) == [ending, FEN]
    assert fens(ending, turned, FEN) == ["", "", FEN]
