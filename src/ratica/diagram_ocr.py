"""The position of a diagram printed as a picture, read with ChessVisionOFF's piece classifier.

ChessVisionOFF (the same author's diagram reader) trains a small network that tells, from a 64 x 64 gray picture
of one square, what stands on it: empty or one of the twelve pieces. Ratica runs that network here with numpy
alone (no torch, no onnxruntime), from the checkpoint file ChessVisionOFF writes (``piece_classifier.pt``), read
by an unpickler that only rebuilds tensors and plain data.

The board is found inside the picture (past its margins, its frame, a side-to-move mark or coordinates beside
it), cut into 64 squares and each square classified, then read again drawn at another scale. A reading is kept
only when both agree, every square is read with at least 99% certainty and the position is plausible (no side
with two kings or more than eight pawns or sixteen pieces, no pawn on the first or last rank, white's pawns not
above black's) and no empty square carries a mark (an arrow, a star); anything else keeps the picture, because a
wrong diagram is worse than a picture of the right one.
"""

import pickle
import zipfile
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pymupdf

from . import paths

CLASSES = ("", "P", "N", "B", "R", "Q", "K", "p", "n", "b", "r", "q", "k")
MODEL_FILE = "piece_classifier.pt"
ARCHITECTURE = "cnn-gray-64-linear"
CELL = 64  # the network reads squares of 64 x 64 pixels
BOARD = 800  # the board is drawn this many pixels across before it is cut, as ChessVisionOFF does
MIN_PROBABILITY = 0.99  # every square must be read at least this surely
BN_EPS = 1e-5

_DTYPES = {"FloatStorage": np.float32, "DoubleStorage": np.float64, "HalfStorage": np.float16,
           "LongStorage": np.int64, "IntStorage": np.int32, "ShortStorage": np.int16, "CharStorage": np.int8,
           "ByteStorage": np.uint8, "BoolStorage": np.bool_}


class ModelError(Exception):
    pass


def _rebuild_tensor(storage, offset, size, stride, *_):
    if not size:
        return storage[offset].item()
    item = storage.itemsize
    return np.lib.stride_tricks.as_strided(storage[offset:], shape=tuple(size),
                                           strides=tuple(s * item for s in stride)).copy()


class _Checkpoint(pickle.Unpickler):
    """Unpickles a torch checkpoint into numpy arrays, refusing anything but tensors and plain data."""

    def __init__(self, file, archive: zipfile.ZipFile, prefix: str):
        super().__init__(file)
        self.archive, self.prefix = archive, prefix

    def find_class(self, module, name):
        if (module, name) == ("collections", "OrderedDict"):
            return OrderedDict
        if (module, name) in (("torch._utils", "_rebuild_tensor_v2"), ("torch._utils", "_rebuild_tensor")):
            return _rebuild_tensor
        if module == "torch" and name in _DTYPES:
            return _DTYPES[name]
        raise ModelError(f"the model file holds {module}.{name}, which Ratica does not load")

    def persistent_load(self, pid):
        kind, dtype, key, _location, _numel = pid
        if kind != "storage":
            raise ModelError("unknown storage in the model file")
        return np.frombuffer(self.archive.read(f"{self.prefix}/data/{key}"), dtype=dtype)


def load_checkpoint(path) -> dict:
    """The dict saved by ``torch.save`` in ``path``, with numpy arrays for its tensors."""
    with zipfile.ZipFile(path) as archive:
        pkl = next((n for n in archive.namelist() if n.endswith("/data.pkl")), None)
        if pkl is None:
            raise ModelError("not a torch checkpoint")
        with archive.open(pkl) as f:
            return _Checkpoint(f, archive, pkl[: -len("/data.pkl")]).load()


class PieceClassifier:
    """ChessVisionOFF's ``cnn-gray-64-linear``: three conv 3x3 + batch norm + ReLU + max pool 2 blocks (32, 64 and
    128 channels), then 8192 -> 256 -> 13. Batch norm is folded into the convolutions."""

    def __init__(self, checkpoint: dict):
        meta = checkpoint.get("metadata") or {}
        if meta.get("arch_version", ARCHITECTURE) != ARCHITECTURE:
            raise ModelError(f"model architecture {meta.get('arch_version')} is not {ARCHITECTURE}")
        if tuple(meta.get("class_names", ("empty",) + CLASSES[1:])) != ("empty",) + CLASSES[1:]:
            raise ModelError("the model's classes are not the thirteen of a square")
        state = checkpoint["model_state"]
        self.convs = []
        for conv, norm in ((0, 1), (4, 5), (8, 9)):
            w, b = state[f"features.{conv}.weight"], state[f"features.{conv}.bias"]
            scale = state[f"features.{norm}.weight"] / np.sqrt(state[f"features.{norm}.running_var"] + BN_EPS)
            shift = state[f"features.{norm}.bias"] - state[f"features.{norm}.running_mean"] * scale
            self.convs.append(((w * scale[:, None, None, None]).astype(np.float32),
                               (b * scale + shift).astype(np.float32)))
        self.dense = [(state["classifier.1.weight"].astype(np.float32), state["classifier.1.bias"].astype(np.float32)),
                      (state["classifier.4.weight"].astype(np.float32), state["classifier.4.bias"].astype(np.float32))]

    @staticmethod
    def _conv(x, w, b):
        padded = np.pad(x, ((0, 0), (0, 0), (1, 1), (1, 1)))
        windows = np.lib.stride_tricks.sliding_window_view(padded, (3, 3), axis=(2, 3))  # n c h w 3 3
        out = np.tensordot(windows, w, axes=([1, 4, 5], [1, 2, 3]))  # n h w o
        return out.transpose(0, 3, 1, 2) + b[None, :, None, None]

    def probabilities(self, cells: np.ndarray) -> np.ndarray:
        """(n, 64, 64) floats in [0, 1] (white paper = 1) -> (n, 13) probabilities."""
        x = cells[:, None].astype(np.float32)
        for w, b in self.convs:
            x = np.maximum(self._conv(x, w, b), 0)
            n, c, h, wd = x.shape
            x = x.reshape(n, c, h // 2, 2, wd // 2, 2).max(axis=(3, 5))
        x = x.reshape(len(x), -1)
        (w1, b1), (w2, b2) = self.dense
        logits = np.maximum(x @ w1.T + b1, 0) @ w2.T + b2
        logits -= logits.max(axis=1, keepdims=True)
        e = np.exp(logits)
        return e / e.sum(axis=1, keepdims=True)


def model_path() -> Path:
    return paths.data_dir() / "models" / MODEL_FILE


_loaded: dict[str, PieceClassifier] = {}


def load(path=None) -> PieceClassifier | None:
    """The classifier at ``path`` (default: Ratica's data folder), or None if there is no model file."""
    path = Path(path) if path else model_path()
    if not path.is_file():
        return None
    key = str(path.resolve())
    if key not in _loaded:
        _loaded[key] = PieceClassifier(load_checkpoint(path))
    return _loaded[key]


# --- the board inside a picture ---------------------------------------------------------------------------------

@lru_cache(maxsize=16)  # some MB each, and the boards cut from a scan are of many sizes
def _resample(length_in: int, length_out: int) -> np.ndarray:
    """(out, in) weights that average the input pixels each output pixel covers (area resampling)."""
    m = np.zeros((length_out, length_in), dtype=np.float32)
    scale = length_in / length_out
    for i in range(length_out):
        a, b = i * scale, (i + 1) * scale
        for j in range(int(a), min(int(np.ceil(b)), length_in)):
            m[i, j] = min(b, j + 1) - max(a, j)
        m[i] /= m[i].sum()
    return m


def resize(gray: np.ndarray, height: int, width: int) -> np.ndarray:
    return _resample(gray.shape[0], height) @ gray @ _resample(gray.shape[1], width).T


FRAME_RUN = 0.6  # a frame line runs unbroken over at least this share of the board's side
INK = 0.5  # darker than this (of white) is ink
PAPER = 0.85  # lighter than this (of white) is paper: grey squares and thin grey edges are the board's
MARGIN_SHARE = 0.01  # rows and columns with less than this share of non-paper around the board are margin


def _longest_run(line: np.ndarray) -> int:
    edges = np.flatnonzero(np.diff(np.concatenate(([0], line.astype(np.int8), [0]))))
    return int((edges[1::2] - edges[::2]).max()) if len(edges) else 0


def _lines(ink: np.ndarray) -> np.ndarray:
    """The rows of ``ink`` that hold an unbroken line across most of it (not a row of hatching)."""
    length = ink.shape[1]
    likely = np.flatnonzero(ink.mean(axis=1) >= FRAME_RUN)
    return np.array([r for r in likely if _longest_run(ink[r]) >= FRAME_RUN * length], dtype=int)


def _span(share: np.ndarray) -> tuple[int, int]:
    inked = np.flatnonzero(share >= MARGIN_SHARE)
    return (int(inked[0]), int(inked[-1]) + 1) if len(inked) else (0, len(share))


FRAME_GAP = 0.03  # of the side: a second, inner frame line stands at most this far inside the first
GAP_PAPER = 0.9  # the paper between the two lines of a double frame: not drawn over at least a tenth of the side


def _is_line(row: np.ndarray) -> bool:
    return row.mean() >= FRAME_RUN and _longest_run(row) >= FRAME_RUN * len(row)


def _inner_line(drawn: np.ndarray) -> tuple[int, int]:
    """The rows of ``drawn`` (not paper), from its first, that the frame's line fills, and how many of them to skip to
    the inner line of a double frame: the frame's line, then paper, then a second line within ``FRAME_GAP``; 0 without
    one. The inner line, thin, is often split between two rows of a JPEG and fainter than ink in both."""
    h = len(drawn)
    gap = max(2, int(h * FRAME_GAP))
    k = 0
    while k < gap and _is_line(drawn[k]):
        k += 1
    if not k or k == gap:  # no frame line, or a band, not a line
        return 0, 0
    for r in range(k + 1, min(h - 1, k + gap)):
        if _is_line(drawn[r] | drawn[r + 1]):
            inner = r if drawn[r].mean() >= drawn[r + 1].mean() else r + 1
            if drawn[k:inner].mean(axis=1).min() >= GAP_PAPER:  # a speck in a thick line, not paper between two
                return k, 0
            return k, inner
    return k, 0


def _inner_lines(box: np.ndarray, framed_rows: bool, framed_cols: bool) -> tuple[int, int, int, int]:
    """How many rows and columns of ``box`` (not paper) to skip, from its top, bottom, left and right, to the inner
    line of a double frame. The frame is drawn alike all round, so it must show on two sides at least: on one alone, it
    is a thick line a JPEG has smudged. Where a JPEG has run the two lines together into one band, that side is cut as
    deep as the opposite one, if its band is as wide."""
    sides = _framed_sides(box, framed_rows, framed_cols)
    if sum(cut > 0 for _, cut in sides) < 2:
        return 0, 0, 0, 0
    cuts = [cut for _, cut in sides]
    _cut_bands(sides, cuts)
    return cuts[0], cuts[1], cuts[2], cuts[3]


def _framed_sides(box: np.ndarray, framed_rows: bool, framed_cols: bool) -> list[tuple[int, int]]:
    """``_inner_line`` from the top, bottom, left and right of ``box``; (0, 0) on the sides with no frame."""
    return [_inner_line(box) if framed_rows else (0, 0), _inner_line(box[::-1]) if framed_rows else (0, 0),
            _inner_line(box.T) if framed_cols else (0, 0), _inner_line(box.T[::-1]) if framed_cols else (0, 0)]


def _cut_bands(sides: list[tuple[int, int]], cuts: list[int]) -> None:
    """A side with no inner line but a band as wide as the opposite side's cut is cut as deep."""
    for i, j in ((0, 1), (1, 0), (2, 3), (3, 2)):
        if cuts[i] and not cuts[j] and sides[j][0] >= cuts[i]:
            cuts[j] = cuts[i]


def _frame(gray: np.ndarray) -> tuple[int, int, int, int]:
    """The board's box in ``gray``: inside its outermost long straight lines (the inner one of a double frame), or
    the part of the picture that is not blank paper without them."""
    drawn = gray < PAPER
    (y0, y1), (x0, x1) = _span(drawn.mean(axis=1)), _span(drawn.mean(axis=0))
    ink = gray[y0:y1, x0:x1] < INK
    h, w = ink.shape
    rows, cols = _lines(ink), _lines(ink.T)
    framed_rows = len(rows) >= 2 and rows[-1] - rows[0] > h / 2
    framed_cols = len(cols) >= 2 and cols[-1] - cols[0] > w / 2
    if framed_rows:
        y0, y1 = y0 + rows[0], y0 + rows[-1] + 1
    if framed_cols:
        x0, x1 = x0 + cols[0], x0 + cols[-1] + 1
    top, bottom, left, right = _inner_lines(gray[y0:y1, x0:x1] < PAPER, framed_rows, framed_cols)
    return x0 + left, y0 + top, x1 - right, y1 - bottom


def _edge_profile(gray: np.ndarray, axis: int) -> np.ndarray:
    profile = np.abs(np.diff(gray, axis=axis)).sum(axis=1 - axis)
    return np.convolve(profile, np.ones(5, dtype=np.float32) / 5, mode="same")


def _fit_grid(profile: np.ndarray, max_inset: float = 0.12) -> tuple[int, int] | None:
    """Where the nine lines of the grid stand best along one axis (ChessVisionOFF's ``_fit_grid_1d``), or None
    when they stand no better than over the whole length."""
    length = len(profile) + 1
    inset = max(1, int(length * max_inset))
    starts, ends = np.arange(0, inset), np.arange(length - inset, length)
    ks = np.arange(9, dtype=np.float32)
    where = starts[:, None, None] + (ends[None, :, None] - starts[:, None, None]) * ks / 8
    response = profile[np.clip(np.rint(where).astype(int), 0, len(profile) - 1)].sum(axis=2)
    best = np.unravel_index(int(np.argmax(response)), response.shape)
    if response[0, -1] <= 0 or response[best] < 1.15 * response[0, -1]:
        return None
    return int(starts[best[0]]), int(ends[best[1]])


def checker_contrast(board: np.ndarray) -> float:
    """How much the squares of one colour differ from the other's, less the spread within each (ChessVisionOFF's
    ``_checker_score``): high when an 8 x 8 grid lies on the squares."""
    means = resize(board, 160, 160).reshape(8, 20, 8, 20).mean(axis=(1, 3))
    even = (np.indices((8, 8)).sum(axis=0) % 2) == 0
    contrast = abs(float(means[even].mean()) - float(means[~even].mean()))
    spread = (float(means[even].std()) + float(means[~even].std())) / 2
    return float(np.clip(contrast * 2.4 - spread * 0.9, 0.0, 1.0))


BAND = 0.10  # a dark band round the board (coordinates printed in it) is at most this share of the side


def _grid_inside(board: np.ndarray) -> np.ndarray | None:
    h, w = board.shape
    gx, gy = _fit_grid(_edge_profile(board, axis=1)), _fit_grid(_edge_profile(board, axis=0))
    if gx is None and gy is None:
        return None
    (x0, x1), (y0, y1) = gx or (0, w), gy or (0, h)
    return board[y0:y1, x0:x1]


def _band(ink_share: np.ndarray) -> int:
    """How many of the first rows are ink nearly across: a band thicker than a line, or 0."""
    limit = int(len(ink_share) * BAND)
    n = 0
    while n < limit and ink_share[n] >= FRAME_RUN:
        n += 1
    return n if n < limit else 0


def _inside_band(board: np.ndarray) -> np.ndarray | None:
    """``board`` without the dark band framing it, the coordinates printed white in it (Hansen's books): the band
    holds no long unbroken line, and the grid fitted to the edges lands a few pixels off the squares."""
    ink = board < INK
    rows, cols = ink.mean(axis=1), ink.mean(axis=0)
    top, bottom, left, right = _band(rows), _band(rows[::-1]), _band(cols), _band(cols[::-1])
    if not top + bottom + left + right:
        return None
    return board[top:len(rows) - bottom, left:len(cols) - right]


def _tighten(board: np.ndarray) -> np.ndarray:
    """``board`` cut to the grid inside a double frame or a dark band, when that makes its squares tell apart much
    better: the edges alone pull the grid off boards that were already right (ChessVisionOFF's ``tighten_board``).
    Of the two cuts, the one whose squares tell apart best."""
    before = checker_contrast(board)
    best, best_contrast = board, before
    for inner in (_grid_inside(board), _inside_band(board)):
        if inner is None or min(inner.shape) < 64:
            continue
        after = checker_contrast(inner)
        if after >= before + 0.10 and after >= before * 1.3 and after > best_contrast:
            best, best_contrast = inner, after
    return best


SQUARE = 1.04  # a board is square: a box longer than this on one side holds something more (a mark, coordinates)


def _square_in(box: np.ndarray) -> np.ndarray | None:
    """The square board in ``box`` when ``box`` is longer one way (a side-to-move mark or coordinates beside the
    board): the square of its short side whose squares alternate best between the two colours. Edges alone would
    take a square that holds the mark and leaves a file out, which looks just as much like a grid."""
    h, w = box.shape
    if max(h, w) <= SQUARE * min(h, w):
        return box
    if max(h, w) > 1.3 * min(h, w):
        return None
    side = min(h, w)
    cut = (lambda o: box[:, o:o + side]) if w > h else (lambda o: box[o:o + side, :])
    best = max(range(max(h, w) - side + 1), key=lambda o: checker_contrast(cut(o)))
    return cut(best)


WHOLE_GAIN = 0.05  # the whole picture is taken for the board when its squares tell apart this much better


def _framed(gray: np.ndarray) -> np.ndarray | None:
    x0, y0, x1, y1 = _frame(gray)
    found = gray[y0:y1, x0:x1]
    if min(found.shape) < 64:
        return None
    found = _square_in(found)
    if found is None:
        return None
    found = _tighten(found)
    h, w = found.shape
    return found if max(h, w) <= 1.06 * min(h, w) else None


def board(gray: np.ndarray) -> np.ndarray | None:
    """The board in ``gray`` (floats, white = 1) cut to its eight by eight squares, or None.

    A square picture may be the board itself, with no frame and squares so light they pass for paper: the frame is
    then sought round the pieces alone and cuts the board short. The whole picture is kept when its squares
    alternate clearly better than those of the box that was found."""
    found = _framed(gray)
    h, w = gray.shape
    if max(h, w) <= SQUARE * min(h, w) and min(h, w) >= 64:
        if found is None or checker_contrast(gray) > checker_contrast(found) + WHOLE_GAIN:
            return gray
    return found


def cells(board: np.ndarray, size: int = BOARD) -> np.ndarray:
    """The 64 squares (a8..h1) of ``board``, each 64 x 64, cut from it drawn ``size`` pixels across."""
    square = resize(board, size, size)
    side = size // 8
    split = square.reshape(8, side, 8, side).transpose(0, 2, 1, 3).reshape(64, side, side)
    shrink = _resample(side, CELL)
    return np.einsum("ij,njk,lk->nil", shrink, split, shrink, optimize=True)


class Reading(NamedTuple):
    squares: list[str]  # 64 letters ("" when empty), as they stand in the picture, whichever side it is seen from
    sure: float  # the least sure of them

    @property
    def placement(self) -> str:
        return _placement(self.squares)


def _placement(squares: list[str]) -> str:
    ranks = []
    for r in range(8):
        text, run = "", 0
        for letter in squares[8 * r: 8 * r + 8]:
            if letter:
                text += (str(run) if run else "") + letter
                run = 0
            else:
                run += 1
        ranks.append(text + (str(run) if run else ""))
    return "/".join(ranks)


def plausible(squares: list[str]) -> bool:
    every = "".join(squares)
    back = "".join(squares[:8] + squares[56:])
    return _plausible_counts(every) and "P" not in back and "p" not in back


def _plausible_counts(every: str) -> bool:
    """At most one king, eight pawns and sixteen men a side."""
    white, black = sum(c.isupper() for c in every), sum(c.islower() for c in every)
    return (every.count("K") <= 1 and every.count("k") <= 1 and every.count("P") <= 8 and every.count("p") <= 8
            and white <= 16 and black <= 16)


PAWN_GAP = 1.0  # ranks: white's pawns standing this far above black's say the board is seen from black's side


def upside_down(squares: list[str]) -> bool:
    """The pawns say the board is drawn from black's side: white's stand above black's."""
    white = [i // 8 for i, c in enumerate(squares) if c == "P"]
    black = [i // 8 for i, c in enumerate(squares) if c == "p"]
    return bool(white and black) and sum(white) / len(white) + PAWN_GAP <= sum(black) / len(black)


MARK_INK = 0.3  # darker than the empty squares of its colour by this much is something drawn on the square
MARK_SHARE = 0.01  # of the middle of an empty square: that much drawn on it is a mark (an arrow, a star, a cross)


def marked(squares_seen: np.ndarray, squares: list[str]) -> bool:
    """Something is drawn on a light square read as empty (an arrow, a star, a cross), or the grid is off the
    squares: it looks unlike the other empty light squares. Dark squares are left out, since the phase of their
    hatching changes from one to the next. A diagram in a font would lose the mark."""
    middle = squares_seen[:, 12:52, 12:52]
    by_colour = [[i for i in range(64) if (i // 8 + i % 8) % 2 == c and not squares[i]] for c in (0, 1)]
    by_colour = [empty for empty in by_colour if len(empty) >= 3]
    if not by_colour:
        return False
    empty = max(by_colour, key=lambda e: float(np.median(middle[e])))
    usual = np.median(middle[empty], axis=0)
    return max(float(((usual - middle[i]) > MARK_INK).mean()) for i in empty) > MARK_SHARE


SECOND_LOOK = 960  # pixels: the board is read again drawn this large, and both readings must agree


def _squares(probs: np.ndarray) -> tuple[list[str], float]:
    return [CLASSES[k] for k in probs.argmax(axis=1)], float(probs.max(axis=1).min())


def read_gray(gray: np.ndarray, model: PieceClassifier) -> Reading | None:
    """The board in the picture ``gray`` (floats, white = 1), or None when it is not read for sure: a square read
    below ``MIN_PROBABILITY``, a second look at another scale that reads otherwise, an impossible position, an
    empty board, or a mark on an empty square (``marked``)."""
    found = board(gray)
    if found is None:
        return None
    seen = cells(found)
    squares, worst = _squares(model.probabilities(seen))
    if worst < MIN_PROBABILITY or not any(squares) or not plausible(squares) or marked(seen, squares):
        return None
    again, worst_again = _squares(model.probabilities(cells(found, SECOND_LOOK)))
    if again != squares or worst_again < MIN_PROBABILITY:
        return None
    return Reading(squares, min(worst, worst_again))


def gray_image(data: bytes) -> np.ndarray | None:
    """The picture in ``data`` (PNG, JPEG...) in gray, as floats (white = 1), transparency over white paper."""
    try:
        pix = pymupdf.Pixmap(data)
        if pix.colorspace is not None and pix.colorspace.n != 1:
            pix = pymupdf.Pixmap(pymupdf.csGRAY, pix)
    except Exception:
        return None
    if pix.colorspace is None or pix.width < 64 or pix.height < 64:
        return None
    samples = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n) / 255.0
    gray = samples[..., 0]
    return gray * samples[..., 1] + (1 - samples[..., 1]) if pix.alpha else gray


def read_image(data: bytes, model: PieceClassifier) -> Reading | None:
    gray = gray_image(data)
    return None if gray is None else read_gray(gray, model)


def read_book(book, model: PieceClassifier | None = None) -> int:
    """Read the position of each picture of ``book`` that is a board; how many were read. Diagrams set in a font
    are left alone: one whose position ``positions`` refused carries marks (arrows, crosses) a font would lose.

    A board seen from black's side stays a picture; and in a book that prints some so, one without pawns of both
    colours too: nothing tells which way round it is."""
    model = model or load()
    if model is None:
        return 0
    pictures = [b for b in book.blocks if b.kind == "image" and b.image and not b.fen]
    boards = _upright([(b, reading) for b in pictures if (reading := read_image(b.image, model))])
    for b, reading in boards:
        b.fen = reading.placement
    return len(boards)


def _upright(boards: list[tuple]) -> list[tuple]:
    """The (block, reading) of ``boards`` known to be seen from white's side."""
    upright = [(b, reading) for b, reading in boards if not upside_down(reading.squares)]
    if len(upright) == len(boards):
        return boards
    return [(b, reading) for b, reading in upright if {"P", "p"} <= set(reading.squares)]
