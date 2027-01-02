"""Figurines and evaluation signs in scanned books, read with ChessVisionOFF's glyph classifier.

Tesseract has no figurines: it reads ♕ as "W", ♔ as "&" or "L", ♖ and ♗ as "2" or "8", so a move like ``♖d7`` comes
out as ``2d7`` and cannot be put right from the text alone (the "2" stands for two pieces). Nor has it the rarer
evaluation signs: ⩲ comes out "+", "£" or "e", ∞ comes out "00". ChessVisionOFF (the
same author's diagram and text reader) trains a small network that tells, from a 32 x 32 gray picture of one
printed glyph, which of 314 characters and ligatures it is, the figurines among them. Ratica runs it with numpy
alone, from the two files ChessVisionOFF writes (``char_classifier.pt`` and ``char_meta.json``), put in Ratica's
data folder under ``models/``; Ratica does not ship them.

Four looks at the words Tesseract read, in its hOCR, on the page picture it read:
- in a word that can be a move (its number, then a glyph that is not a lowercase letter, then something) the glyph
  that may be a piece: when the network surely sees a figurine there, it replaces what Tesseract wrote for it;
- every short word with a digit or a figurine, glyph by glyph: when the network is sure of every glyph and they
  spell notation, the word becomes what they spell ("1l.♗d4" -> "11.♗d4"). So do shorter words without a digit
  that may be a move all the same: one with a letter where a square's digit goes ("Rxfl", "bS.", "dé", the 1, 5
  and 6 Tesseract took for letters), and one Tesseract itself doubted ("bho" for ♔h6: the king, the "h", the "6");
- in such a word that was not replaced, the signs after the move's last square (or castling): when the network is
  sure of them and they hold a sign Tesseract cannot read, or Tesseract wrote there what cannot follow a move, they
  replace what Tesseract wrote there, while the move keeps Tesseract's reading ("11.0-0£)" -> "11.0-0⩲)", the
  zeros doubted; "0-0!2N" -> "0-0!?N");
- a move's number read as a word of its own, perhaps with one glyph more, and the word after it, read together
  glyph by glyph: when they spell one move whose piece is a figurine, the number's word becomes the move and the
  other word nothing ("13.8 xa8" -> "13.♕xa8", "31. g4†" -> "31.♕g4†" with the ♕ in neither word, "19. ♗xc5" ->
  "19.♗xc5"). A pawn's move keeps its space ("26. a3"), and two moves read together stay apart ("30.♔g3 f5").
Glyphs are the runs of inked columns in the word's box, widened to whole glyphs (Tesseract may start a word in the
middle of one); a run much wider than tall is cut where its ink is thinnest, and each side again while it is (a
figurine touching its square), and a word whose glyphs do not all read surely is cut less deep and read again (an
"∞" is wide, and one glyph). A glyph read unsurely whose ink is two pieces side by side is read as two ("–)"
kerned together), one drawn as "=" over or under "∞" as the sign the two make. A full stop, a hyphen, "=", "□"
and brackets are told by their shape, which the network loses or doubts once they are stretched to its square
("[" looks like an "L"), and so is a ring with a dot in it (the zugzwang sign, an O to the network); a round
glyph in a move's number is a zero, and the network's cross is the dagger of a check. Letters whose two cases
differ only in size ("c", "x", "o"...) count both together, and "c" and "x" are written small but for the piece.
A word read anew keeps the "!" and "?" that Tesseract read after its move and the glyphs lost (a mark touching
the square, read with it).
A word the network is unsure of keeps what Tesseract read; so does a letter that is a letter (``Nf3`` in a book
printed with letters is read as that letter). The new words go into Tesseract's text-only PDF page.

How much is believed depends on what the book is printed with (``Print``), told from a few of its pages (``family``):
in a book of figurines one seen less surely (``LIKELY``) is taken too, when the word then is a whole move; in a book of
letters, or in Cyrillic, none is: the piece stays the letter Tesseract read, in the book's own alphabet.
Last, what follows a move's last square and is neither a mark nor a check becomes the evaluation sign the network sees
there (``_signs_after``): a sign read at 0.85 was left as the letter or digit Tesseract made of it.
"""
import hashlib
import json
import re
from pathlib import Path
from typing import NamedTuple

import numpy as np

from . import notation, paths
from .diagram_ocr import ModelError, PieceClassifier, load_checkpoint

MODEL_FILE = "char_classifier.pt"
META_FILE = "char_meta.json"
SIDE = 32  # the network reads glyphs drawn 32 x 32
INK = 128  # darker than this (of 255) is ink
SURE = 0.98  # the network must see the figurine at least this surely …
LIKELY = 0.5  # … or this surely in a book of figurines, when the word with it is a whole move
SIGN_SURE = 0.8  # and an evaluation sign after a move this surely
FIGURINES = "♔♕♖♗♘"
WORD_SURE = 0.9  # every glyph of a word read again must be at least this sure
# A word without a digit is read again too when it may be a move all the same, up to this many characters: one
# Tesseract doubted (its x_wconf below ``DOUBTED``, of 100), or one with a letter it writes for a rank's digit
# ("l" or "I" for 1, "S" for 5, "é" for 6) where a move's square ends ("Rxfl", "bS.", "dé", "Bal" for ♖a1).
SHORT = 8
DOUBTED = 80
# What a book prints its pieces with: told from the share of its words with a square whose piece is a figurine, seen
# surely or less surely (the network doubts all those of a drawing it does not know), on ``ENOUGH`` such words at least.
# Books of figurines measured 0.38 and more, books of letters 0.04 at most.
FIGURINE, LETTERS = "figurine", "letters"
MANY, FEW, ENOUGH = 0.3, 0.1, 30
CYRILLIC_LANGS = ("rus", "ukr", "bul")
# The Latin letters the network writes for Cyrillic pieces drawn the same ("Cc8" for the bishop "Сc8").
CYRILLIC = {"K": "К", "C": "С", "T": "Т", "O": "О"}
BATCH = 256  # glyphs the network reads at a time
# Words whose "l" a font draws like its "1", so that they spell a move ("el" -> "e1", "Tal" -> "Ta1").
SPELL_MOVES = frozenset("el El al Al del Del dal Dal bel Bel gel Hal Cal Tal".split())
MOVE_NUMBER = re.compile(r"[(\[⌓□∆△]*\d+(?!\d)(\.(?!\d))?")  # with its dot or without: "(12.", "⌓8...", "4♕h6"
RANK_LOOKALIKES = "lIi|ZzSsé"
LOOKS_LIKE_MOVE = re.compile(r"^(?:\d+\.+)?[^\sa-z]{0,2}[a-h]?x?[a-h][" + re.escape(RANK_LOOKALIKES)
                             + r"][+#†!?.,;:)]*$")
# Letters that are the same shape in both cases, told apart only by size, which a glyph drawn 32 x 32 has lost.
CASELESS = "cosvwxz"
COMMAS = ",;"  # what a small low blob is when the network says so, rather than a full stop
LETTER_ROWS = 8  # a word less high than this, in pixels, holds no letters: a rule, a dash or dots
JOINED = 1.3  # a glyph wider than this many times its height is two glyphs touching
# How deep the runs of a word are cut, tried in turn until the word reads: as long as a piece is wide, once (a
# cut through the thin arm of a "+" in "+–+" spoils it, where the pieces of ink are read apart), not at all (an
# "∞" is wide, and one glyph).
CUTS = (None, 1, 0)
DOT = 0.25  # a blob no taller than this share of the word, low in it, is a full stop (stretched, it looks like "—")
BAR = 0.7  # the strokes of "=" are solid: ink across their rows at least this much
# Two strokes of one glyph overlap across at least this share of the narrower one ("i", "=", "⩲", "!"); two
# glyphs whose columns only touch ("–)" kerned together) overlap less.
STACKED = 0.5
# Evaluation signs Tesseract has no glyph for: "⩲" comes out "+", "£" or "e", "∞" comes out "00".
RARE_SIGNS = "±∓⩱⩲∞□△Δ∆⌓⇄⇆→↑⟳⨀⊙○⯹"
# What a move may carry: check, the common signs, "+−", the rare ones, "N" (a novelty).
AFTER_MOVE = "+#†‡!?=-–−—N" + RARE_SIGNS
# The network's names for signs chess books print otherwise: its cross is the dagger of a check ("♖e1†").
SAME = {"✝": "†"}
# A zero and an O, which the network, seeing each glyph stretched to its square, hardly tells apart: in a move's
# number ("10.", "(20...") such a glyph is a zero, as surely as it is either.
ROUND = "0Oo"
ZUGZWANG = "⨀"  # a ring with a dot in its middle, which the network takes for an O
# Signs drawn as "=" and another sign one over the other, in drawings the network may not know: (what is on top,
# what is under it) -> the sign. "=" over "∞" is the compensation sign; "∞" over "=" is New in Chess's, which its
# fonts write "=∞" (``chessfonts``).
STACKS = {("=", "∞"): "⯹", ("∞", "="): "=∞"}
CLOSING = ".,;:)]"  # punctuation that may close a move
# Glyphs drawn alike in many fonts, which the network tells apart badly: after the file of a square they are its rank.
RANK_OF = {**dict.fromkeys("1lI|", "1"), **dict.fromkeys("5Ss", "5")}
# The end of a move: its last square, or castling.
MOVE_END = re.compile(r"[a-h][1-8]|[O0o][-–—−][O0o](?:[-–—−][O0o])?")

# The glyphs of a word up to the file of its move's last square, with the piece or the capture before it, where the glyph
# that follows is taken for the rank (``RANK_OF``).
RANK_PLACE = re.compile(r"[(\[]?(?:\d+\.+)?([" + FIGURINES + r"][a-h]?[1-8]?[xX:]?|[a-h][xX:])?[a-h]"
                        r"(?=[1lI|5Ss][" + re.escape(AFTER_MOVE + CLOSING) + r" ]*$)")
PAWN_TO_5 = re.compile(r"(?<![^\W\d])[a-h]S(?!\w)")

# A word that can be a move: its number ("12." or "12..."), then the glyph that may be a piece, then the rest.
MOVE_WORD = re.compile(r"^(\d+\.(?:\.\.)?)?([^a-z\s])(\S+)?$")
# A move Tesseract split in two words: its number, perhaps with one glyph more (the figurine read as a digit,
# "13.8 xa8"), then the rest of the move no further on than ``NEAR`` times the line's height. Read together, the
# two must spell a move whose piece is a figurine right after its number.
NUMBER_WORD = re.compile(r"^[(\[]?\d+(?:\.+\S?)?$")
NEAR = 1.5
# A figurine Tesseract took for two letters ("YH" for ♔, "4%" for ♕), the second still there after the piece is put in …
SECOND_HALF = re.compile(r"[A-Z%](?=[x:×]?[a-h]|$)")
# … and one it left in a word of its own, the square in the next, no further on than ``CLOSE`` times the line's height.
LONE_PIECE = re.compile(r"^[(\[]?(?:\d+\.+)?[" + FIGURINES + "]$")
CLOSE = 0.5
# A capture written with a colon whose piece is a word of its own, read as anything ("4 :b6" for ♘:b6, "36...A) :c3").
CAPTURE = re.compile(r":[a-h][1-8](?!\d)")
TAKES = re.compile(r"([(\[]*(?:\d+\.+)?)\S{1,3}$")
NESTED = 0.8  # a word with this share of its width inside the word before it is print read twice
NUMBERED_PIECE = re.compile(r"^[(\[]?\d+\.+[" + FIGURINES + "]")
SQUARE = re.compile(r"[a-h][1-8](?!\d)")
# One whole move and nothing else: its number, the piece or the pawn's file, the square, its signs.
WHOLE_MOVE = re.compile(r"[(\[]*(?:\d+[.…]*)?(?:[KQRBN" + FIGURINES + r"](?:[a-h][1-8][-–—]|[a-h]?[1-8]?)[x:×]?[a-h][1-8]"
                        r"|(?:[a-h][x:×])?[a-h][1-8](?:=?[KQRBN" + FIGURINES + r"])?)[" + re.escape(AFTER_MOVE + CLOSING)
                        + r"/]*$")
# What may come after a move's last square: marks, then something Tesseract may have made of a sign, then what closes.
SIGN_TAIL = re.compile(r"([!?]*)([^!?" + re.escape(CLOSING) + r"]{1,3})([" + re.escape(CLOSING) + r"]*)$")
TAIL_SIGNS = "±∓⩲⩱∞□△→↑⇄⯹"  # … the signs looked for there: not a ring, which a letter may look like
A_CHECK = re.compile(r"[+†‡#](?![=\-–—_/])")  # a check or a mate, which stays; "+=" is a sign misread whole
LONE_PLUS = re.compile(r"([!?]*)\+([" + re.escape(CLOSING) + r"]*)$")  # a check, or what Tesseract makes of a sign…
PLUS_SIGNS = "±∓⩲⩱"  # … with a plus in it: in 12 books each one seen was printed, and none of their 207 checks was lost
NO_SIGN = ("#", "+-", "-+", "—+", "+—", "–+", "+–")  # … unless it is a sign Tesseract does read
PIECE_PLACE = re.compile(r"[(\[]*(?:\d+[.…]+)?")  # what comes before the piece of a move
LATIN_PIECE = re.compile(r"[A-Z](?=\S)")
CYRILLIC_PIECE = re.compile(r"Кр|[ФЛСКТЦДО]")
WORD = re.compile(r"<span class='ocrx_word'[^>]*?title='bbox (\d+) (\d+) (\d+) (\d+)(?:; x_wconf (\d+))?[;']",
                  re.S)
WORD_TEXT = re.compile(r"<span class='ocrx_word'[^>]*>(.*?)</span>", re.S)
TJ = re.compile(rb"\[ <([0-9A-Fa-f]*)> \] TJ")


def _bilinear(image: np.ndarray, height: int, width: int) -> np.ndarray:
    """``image`` resampled as OpenCV's ``resize`` with linear interpolation does (the network was trained so)."""
    def axis(n_out: int, n_in: int):
        x = np.clip((np.arange(n_out) + 0.5) * n_in / n_out - 0.5, 0, n_in - 1)
        x0 = np.floor(x).astype(int)
        return x0, np.minimum(x0 + 1, n_in - 1), (x - x0).astype(np.float32)

    (y0, y1, fy), (x0, x1, fx) = axis(height, image.shape[0]), axis(width, image.shape[1])
    image = image.astype(np.float32)
    top = image[y0][:, x0] * (1 - fx) + image[y0][:, x1] * fx
    bottom = image[y1][:, x0] * (1 - fx) + image[y1][:, x1] * fx
    return top * (1 - fy[:, None]) + bottom * fy[:, None]


class Print(NamedTuple):
    """What a book prints its moves with: ``FIGURINE``, ``LETTERS`` or "" (not known), and Tesseract's name for its
    language."""
    family: str = ""
    lang: str = ""

    @property
    def letters(self) -> bool:
        """No piece of this book is a figurine."""
        return self.family == LETTERS or self.cyrillic

    @property
    def cyrillic(self) -> bool:
        return self.lang in CYRILLIC_LANGS


class GlyphClassifier:
    """ChessVisionOFF's ``SimpleCNN``: three conv 3x3 + ReLU + max pool 2 blocks (32, 64 and 128 channels), then
    2048 -> 256 -> one logit per class, divided by the calibrated temperature."""

    def __init__(self, state: dict, meta: dict):
        classes = meta.get("idx_to_char") or {}
        try:
            self.classes = [classes[str(i)] for i in range(int(meta["num_classes"]))]
            self.temperature = float(meta["temperatura"])
        except (KeyError, TypeError, ValueError) as e:
            raise ModelError(f"the glyph model's description is incomplete: {e}") from None
        if not self.temperature > 0 or state["fc2.weight"].shape[0] != len(self.classes):
            raise ModelError("the glyph model and its description do not match")
        self.convs = [(state[f"conv{i}.weight"].astype(np.float32), state[f"conv{i}.bias"].astype(np.float32))
                      for i in (1, 2, 3)]
        self.dense = [(state[f"fc{i}.weight"].astype(np.float32), state[f"fc{i}.bias"].astype(np.float32))
                      for i in (1, 2)]

    def read(self, glyphs: list[np.ndarray]) -> tuple[list[str], np.ndarray]:
        """The character each glyph most likely is, and how surely (``best``)."""
        return self.best(self.probabilities(glyphs))

    def share(self, p: np.ndarray, chars: str) -> np.ndarray:
        """How surely each glyph (a row of probabilities ``p``) is one of ``chars``, together."""
        return p[:, [self.classes.index(c) for c in chars if c in self.classes]].sum(axis=1)

    def best(self, p: np.ndarray) -> tuple[list[str], np.ndarray]:
        """The character each row of probabilities ``p`` most likely is, and how surely: a letter of ``CASELESS``
        counts both its cases together (the network cannot see which), and is written in the case it found
        likelier."""
        p = p.copy()
        if not hasattr(self, "_pairs"):
            self._pairs = [(self.classes.index(c), self.classes.index(c.upper())) for c in CASELESS
                           if c in self.classes and c.upper() in self.classes]
        for lower, upper in self._pairs:
            both = p[:, lower] + p[:, upper]
            p[:, lower], p[:, upper] = np.where(p[:, lower] >= p[:, upper], both, 0), np.where(
                p[:, lower] >= p[:, upper], 0, both)
        best = p.argmax(axis=1)
        return [self.classes[int(j)] for j in best], p[np.arange(len(p)), best]

    def probabilities(self, glyphs: list[np.ndarray]) -> np.ndarray:
        """Gray pictures of glyphs (0-255, any size, dark ink on light paper) -> (n, classes) probabilities. They are
        read ``BATCH`` at a time: a dense page holds thousands, which together take gigabytes."""
        return np.concatenate([self._batch(glyphs[k:k + BATCH]) for k in range(0, len(glyphs), BATCH)])

    def _batch(self, glyphs: list[np.ndarray]) -> np.ndarray:
        x = np.stack([np.round(_bilinear(g, SIDE, SIDE)) for g in glyphs])[:, None].astype(np.float32) / 255
        for w, b in self.convs:
            x = np.maximum(PieceClassifier._conv(x, w, b), 0)
            n, c, h, wd = x.shape
            x = x.reshape(n, c, h // 2, 2, wd // 2, 2).max(axis=(3, 5))
        x = x.reshape(len(x), -1)
        (w1, b1), (w2, b2) = self.dense
        logits = (np.maximum(x @ w1.T + b1, 0) @ w2.T + b2) / self.temperature
        logits -= logits.max(axis=1, keepdims=True)
        e = np.exp(logits)
        return e / e.sum(axis=1, keepdims=True)


def model_paths() -> tuple[Path, Path]:
    models = paths.data_dir() / "models"
    return models / MODEL_FILE, models / META_FILE


_loaded: dict[str, GlyphClassifier] = {}


def load(model=None, meta=None) -> GlyphClassifier | None:
    """The classifier (default: from Ratica's data folder), or None when either file is missing. A description
    written for another model (its ``modelo_sha256``) is refused: its classes would name the wrong characters."""
    default_model, default_meta = model_paths()
    model, meta = Path(model or default_model), Path(meta or default_meta)
    if not (model.is_file() and meta.is_file()):
        return None
    key = f"{model.resolve()}|{meta.resolve()}"
    if key not in _loaded:
        described = json.loads(meta.read_text(encoding="utf-8"))
        want = described.get("modelo_sha256")
        if want and hashlib.sha256(model.read_bytes()).hexdigest() != want:
            raise ModelError(f"{meta.name} describes another model than {model.name}")
        _loaded[key] = GlyphClassifier(load_checkpoint(model), described)
    return _loaded[key]


def _runs(line: np.ndarray) -> list[tuple[int, int]]:
    d = np.diff(np.concatenate(([0], line.astype(np.int8), [0])))
    return list(zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist()))


def _glyph_spans(ink: np.ndarray, depth: int | None = None) -> list[tuple[int, int]]:
    """The columns of each glyph of a word (``ink``, true where dark): runs of inked columns, a run much wider
    than tall cut where the ink is thinnest, and each side again while it is (a figurine touching the next
    letters, as some books print them: "♕xf6" is cut into "♕x" and "f6", "♕x" into "♕" and "x"). ``depth``
    cuts a run so many times deep at most (``CUTS``)."""
    def cut(a: int, b: int, left: int | None) -> list[tuple[int, int]]:
        rows = np.flatnonzero(ink[:, a:b].any(axis=1))
        tall = rows[-1] + 1 - rows[0]
        if left != 0 and b - a > JOINED * tall and tall >= 0.5 * len(ink):  # not a dash
            lo, hi = a + int(0.5 * tall), b - int(0.3 * tall)
            if hi > lo:
                at = lo + int(np.argmin(ink[:, lo:hi].sum(axis=0)))
                deeper = None if left is None else left - 1
                return cut(a, at, deeper) + cut(at, b, deeper)
        return [(a, b)]

    if len(ink) < LETTER_ROWS:  # a rule Tesseract took for a word: it has no glyphs to cut apart
        return _runs(ink.any(axis=0))

    return [span for a, b in _runs(ink.any(axis=0)) for span in cut(a, b, depth)]


class Word(NamedTuple):
    """A word of Tesseract's hOCR: its box in pixels of the page it read, its text, and how sure Tesseract was of
    it (its x_wconf, 0 to 100; 100 when the hOCR does not say)."""
    box: tuple[int, int, int, int]
    text: str
    sure: int = 100


def _hocr_words(hocr: str) -> list[Word]:
    import html
    out = []
    for span in WORD_TEXT.finditer(hocr):
        found = WORD.match(span.group(0))
        if found:
            *box, sure = found.groups()
            text = html.unescape(re.sub(r"<[^>]+>", "", span.group(1))).strip()
            out.append(Word(tuple(map(int, box)), text, int(sure) if sure else 100))
    return out


def _whole(gray: np.ndarray, box) -> tuple[int, int, int, int]:
    """``box`` widened to whole glyphs: Tesseract may start or end a word in the middle of one, the rest of it in
    no word ("18." and "Wf2", the left of the ♕ in neither, read as a narrower piece)."""
    x0, y0, x1, y1 = box
    band = gray[y0:y1 + 1] < INK

    def joined(inside: int, outside: int) -> bool:  # ink going on across the edge, a row up or down at most
        near = band[:, outside].copy()
        near[1:] |= band[:-1, outside]
        near[:-1] |= band[1:, outside]
        return bool((band[:, inside] & near).any())

    while x0 > 0 and joined(x0, x0 - 1):
        x0 -= 1
    while x1 + 1 < band.shape[1] and joined(x1, x1 + 1):
        x1 += 1
    return x0, y0, x1, y1


def _piece_glyph(gray: np.ndarray, box, text: str) -> tuple[np.ndarray, int, int] | None:
    """The picture of the glyph that may be a piece in a move word, its place in ``text``, and how many glyphs the
    word has; None for a word that cannot be a move, or whose glyphs do not stand apart (the number's digits
    touching, say)."""
    m = MOVE_WORD.match(text)
    if not m or not m.group(3):
        return None
    x0, y0, x1, y1 = _whole(gray, box)
    word = gray[y0:y1 + 1, x0:x1 + 1]
    if word.size == 0:
        return None
    glyphs = _glyph_spans(word < INK)
    at = len(m.group(1) or "")
    if len(glyphs) <= at:
        return None
    a, b = glyphs[at]
    rows = np.flatnonzero((word[:, a:b] < INK).any(axis=1))
    return word[rows[0]:rows[-1] + 1, a:b], at, len(glyphs)


def _shape(picture: np.ndarray, top: int, height: int) -> str:
    """The character a glyph's shape alone shows: ".", "-", "=", "□", "[" or "]", which the network mixes up or
    doubts once stretched to its square (a stretched "=" looks like ":"), or "". ``top`` is the glyph's first row
    in its word, ``height`` the word's."""
    ink = picture < INK
    rows = np.flatnonzero(ink.any(axis=1))
    if not len(rows):
        return ""
    tall, wide = rows[-1] + 1 - rows[0], picture.shape[1]
    if tall <= DOT * height and len(rows) == tall:  # one stroke: "=" and ":" are two
        stroke = _stroke(tall, wide, top + rows[0], top + rows[-1] + 1, height)
        if stroke:
            return stroke
    return _drawn_sign(ink, rows, tall, wide, height)


def _stroke(tall: int, wide: int, first: int, bottom: int, height: int) -> str:
    """"." or "-" for a glyph of one stroke, from its size and where it lies in its word (rows ``first`` to
    ``bottom``), else ""."""
    if bottom >= 0.6 * height and 0.5 <= wide / tall <= 2:
        return "."
    if wide >= 1.5 * tall and 0.25 * height <= (first + bottom) / 2 <= 0.75 * height:
        return "-"
    return ""


def _drawn_sign(ink: np.ndarray, rows: np.ndarray, tall: int, wide: int, height: int) -> str:
    """"=", "□", "[" or "]" from the glyph's ink (``rows``, its inked rows), else ""."""
    if _two_bars(ink, tall, wide):
        return "="  # two bars, one over the other, wider than tall: ":" is taller than wide, "⇄" not solid
    if tall >= 0.3 * height and 0.8 <= wide / tall <= 1.25 and _boxed(ink[rows[0]:rows[-1] + 1]):
        return "□"
    if tall >= 0.6 * height and wide <= 0.4 * tall:
        return _bracket(ink[rows[0]:rows[-1] + 1])
    return ""


def _two_bars(ink: np.ndarray, tall: int, wide: int) -> bool:
    strokes = _runs(ink.any(axis=1))
    return len(strokes) == 2 and wide >= 1.5 * tall and all(ink[a:b].mean() >= BAR for a, b in strokes)


def _bracket(ink: np.ndarray) -> str:
    """"[" or "]" when a tall, narrow glyph's ink is a stem down one side and a bar across its top and its bottom
    (the network, seeing it stretched to its square, takes "[" for an "L"), else ""."""
    h, w = ink.shape
    e = max(1, round(0.08 * h))
    if ink[:e].any(axis=0).mean() < 0.8 or ink[-e:].any(axis=0).mean() < 0.8:
        return ""
    middle, half = ink[e + 1:h - e - 1], w // 2
    if not len(middle) or not middle.any(axis=1).all():
        return ""
    sides = (("[", middle[:, 0], middle[:, half + 1:]), ("]", middle[:, -1], middle[:, :w - half - 1]))
    for sign, stem, rest in sides:  # the stem inked all down, the other half empty
        if stem.mean() >= 0.95 and (~rest.any(axis=1)).mean() >= 0.95:
            return sign
    return ""


def _boxed(ink: np.ndarray) -> bool:
    """Whether a glyph's ink is the outline of a square ("□", which the network reads unsurely): its four edges
    inked nearly all along and about as thick, its middle empty. An "O" leaves the corners empty, a "D" the
    right edge; the box some books set before a paragraph has a shadow, two edges thicker than the others."""
    h, w = ink.shape
    e = max(1, round(0.15 * min(h, w)))
    edges = (ink[:e].any(axis=0), ink[-e:].any(axis=0), ink[:, :e].any(axis=1), ink[:, -e:].any(axis=1))
    if min(edge.mean() for edge in edges) < 0.9 or ink[h // 4:h - h // 4, w // 4:w - w // 4].any():
        return False
    across, down = ink[h // 2], ink[:, w // 2]
    thick = [int(np.argmin(np.append(line, False))) for line in (across, across[::-1], down, down[::-1])]
    return max(thick) <= 1.5 * min(thick) + 1


def _ringed(picture: np.ndarray) -> bool:
    """Whether a round glyph is a ring with a dot in its middle (the zugzwang sign, which the network takes for
    an O): about as wide as tall, and two pieces of ink, the small one about the middle of the other."""
    h, w = picture.shape
    if not 0.8 <= w / h <= 1.25:  # a zero is narrower
        return False
    labels = _components(picture < INK)
    pieces = []
    for label in np.unique(labels[labels > 0]):
        rows, cols = np.nonzero(labels == label)
        pieces.append((rows.size, rows.min(), rows.max() + 1, cols.min(), cols.max() + 1))
    if len(pieces) != 2:
        return False
    (_, r0, r1, c0, c1), (_, d0, d1, e0, e1) = sorted(pieces, reverse=True)
    tall, wide = r1 - r0, c1 - c0
    return (d1 - d0 <= tall / 3 and e1 - e0 <= wide / 3 and abs(d0 + d1 - r0 - r1) <= tall / 3
            and abs(e0 + e1 - c0 - c1) <= wide / 3)


def _worth_reading(text: str, sure: int) -> bool:
    """Whether a word Tesseract read (``text``, and how sure it was of it, 0 to 100) may be, or hold, a move worth
    reading again glyph by glyph: a short one with a digit or a figurine, or a shorter one without that may be a
    move all the same (``LOOKS_LIKE_MOVE``, or doubted by Tesseract)."""
    if len(text) > 14:
        return False
    if any(ch.isdigit() or ch in FIGURINES for ch in text):
        return True
    return len(text) <= SHORT and (sure < DOUBTED or bool(LOOKS_LIKE_MOVE.match(text)))


def _word_glyphs(gray: np.ndarray, box, depth: int | None = None) -> list[tuple[np.ndarray, str, int, int]] | None:
    """The glyphs of the word in ``box``, its runs cut ``depth`` deep at most (``_glyph_spans``): each one's
    picture, the character its shape alone shows (``_shape``), its first row in the word and the word's
    height."""
    x0, y0, x1, y1 = _whole(gray, box)
    word = gray[y0:y1 + 1, x0:x1 + 1]
    if word.size == 0:
        return None
    height, glyphs = word.shape[0], []
    for a, b in _glyph_spans(word < INK, depth):
        rows = np.flatnonzero((word[:, a:b] < INK).any(axis=1))
        top = int(rows[0])
        picture = word[top:rows[-1] + 1, a:b]
        glyphs.append((picture, _shape(picture, top, height), top, height))
    return glyphs or None


def _components(ink: np.ndarray) -> np.ndarray:
    """Each inked pixel labelled with its 8-connected piece of ink (0 for paper), by spreading the largest label
    to the neighbours until nothing changes. Meant for one glyph's small picture."""
    labels = np.where(ink, np.arange(1, ink.size + 1).reshape(ink.shape), 0)
    h, w = labels.shape
    while True:
        p = np.pad(labels, 1)
        spread = np.where(ink, np.max([p[i:i + h, j:j + w] for i in range(3) for j in range(3)], axis=0), 0)
        if np.array_equal(spread, labels):
            return labels
        labels = spread


def _split(picture: np.ndarray) -> list[tuple[np.ndarray, int]] | None:
    """A glyph that is two glyphs whose columns touch ("–)" kerned together): each one's picture, with the
    other's ink painted out, and its first row in ``picture``; None when it is one glyph. Pieces of ink stacked
    over each other (the dot of an "i", the strokes of "=" or "⩲") stay together."""
    labels = _components(picture < INK)
    pieces = []
    for label in np.unique(labels[labels > 0]):
        cols = np.flatnonzero((labels == label).any(axis=0))
        pieces.append((int(cols[0]), int(cols[-1]) + 1, int(label)))
    groups: list[list] = []
    for a, b, label in sorted(pieces):
        if groups:
            ga, gb, members = groups[-1]
            if min(b, gb) - max(a, ga) >= STACKED * min(b - a, gb - ga):
                groups[-1] = [ga, max(b, gb), members | {label}]
                continue
        groups.append([a, b, {label}])
    if len(groups) < 2:
        return None
    parts = []
    for a, b, members in groups:
        mine = np.isin(labels, list(members))
        rows = np.flatnonzero(mine.any(axis=1))
        parts.append((np.where(mine, picture, 255).astype(np.uint8)[rows[0]:rows[-1] + 1, a:b], int(rows[0])))
    return parts


def _with_bars(picture: np.ndarray) -> tuple[np.ndarray, bool] | None:
    """A glyph drawn as "=" (``_shape``) over or under another sign: that sign's picture, and whether the "=" is
    on top; None for any other glyph (``STACKS``)."""
    ink = picture < INK
    rows = _runs(ink.any(axis=1))
    if len(rows) < 3:
        return None

    def part(r0: int, r1: int) -> np.ndarray:
        cols = np.flatnonzero(ink[r0:r1].any(axis=0))
        return picture[r0:r1, cols[0]:cols[-1] + 1]

    if _shape(part(rows[0][0], rows[1][1]), 0, len(picture)) == "=":
        return part(rows[2][0], rows[-1][1]), True
    if _shape(part(rows[-2][0], rows[-1][1]), 0, len(picture)) == "=":
        return part(rows[0][0], rows[-3][1]), False
    return None


def _notation_reading(chars: list[str], text: str) -> str:
    """The word the glyphs spell, with "c" and "x" small (squares are "c7", captures "x"), except for the piece
    itself, which keeps the case Tesseract gave it (it saw the line: "cxd4", "Cxd4") or is small before a rank."""
    m = MOVE_WORD.match(text)
    piece = len(m.group(1) or "") if m else 0
    return "".join(_cx_case(chars, i, piece, text) if c.lower() in "cx" else c for i, c in enumerate(chars))


def _cx_case(chars: list[str], i: int, piece: int, text: str) -> str:
    """The "c" or "x" glyph ``chars[i]`` written small, unless it is the piece (at ``piece``) and no rank
    follows it: then as Tesseract wrote it, when the two readings are as long."""
    c = chars[i]
    if i != piece or i + 1 < len(chars) and chars[i + 1].isdigit():
        return c.lower()
    if len(chars) == len(text) and text[i].lower() == c.lower():
        return text[i]
    return c


def _corrected(text: str, at: int, figurine: str) -> str:
    """``text`` with the piece at ``at`` written as ``figurine``, and what Tesseract made of the rest of the same
    glyph ("W%c2": ♕ read as two signs) dropped."""
    end = at + 1
    while end < len(text) - 2 and not text[end].isalnum():
        end += 1
    return text[:at] + figurine + text[end:]


def _end_key(move_end: str) -> str:
    """A move's end as both readings may spell it: "C5" is "c5", "0-0" is "O-O", and so is "0—0"."""
    return re.sub("[–—−]", "-", move_end.lower().replace("0", "o"))


def _marks_kept(reading: str, text: str) -> str:
    """``reading`` (a word its glyphs spell) with the "!" and "?" that Tesseract read after the move (``text``)
    and the glyphs lost: a mark touching the square goes into a glyph the network reads as the square alone
    ("f7?" read as its ligature "f7")."""
    mine = list(re.finditer(MOVE_END.pattern, reading, re.I))
    theirs = list(MOVE_END.finditer(text))
    if mine and theirs and _end_key(mine[-1].group()) == _end_key(theirs[-1].group()):
        tail, said = reading[mine[-1].end():], text[theirs[-1].end():]
        marks = "[!?]*"
        if len(said) > len(tail) and re.fullmatch(marks + marks.join(map(re.escape, tail)) + marks, said):
            return reading[:mine[-1].end()] + said
    return reading


def _signed(text: str, reads: list[tuple[str, float]]) -> str | None:
    """``text`` (a word Tesseract read) with the signs after its move as its glyphs show them, when they hold an
    evaluation sign Tesseract has no glyph for (``RARE_SIGNS``: "11.0-0£)" -> "11.0-0⩲)"), or when Tesseract wrote
    there what cannot follow a move ("0-0!2N" -> "0-0!?N"). ``reads`` are the word's glyphs as the network read
    them (character, how surely).

    The move's end (its last square, or castling) must be the same in both readings. After it come signs the
    network is sure of, then closing punctuation, which keeps what Tesseract wrote when the network is unsure of
    it (the "]" of "∞]", read as "1"). The move itself stays as Tesseract read it: unlike a whole word read
    again, one glyph the network doubts there ("0" or "O") does not cost the sign. None when nothing changes."""
    spelled = "".join(c for c, _ in reads)
    mine = list(re.finditer(MOVE_END.pattern, spelled, re.I))
    theirs = list(MOVE_END.finditer(text))
    if not mine or not theirs or _end_key(mine[-1].group()) != _end_key(theirs[-1].group()):
        return None
    k = _glyphs_spelling(reads, mine[-1].end())
    if k is None:
        return None
    signs, k = _sure_signs(reads, k)
    end = theirs[-1].end()
    if not _signs_wanted(signs, text[end:]):
        return None
    closing = _closing(reads[k:], text[end:])
    if closing is None:
        return None
    new = text[:end] + signs + closing
    return new if new != text else None


def _glyphs_spelling(reads: list[tuple[str, float]], end: int) -> int | None:
    """How many of the glyphs read spell the first ``end`` characters; None if they end inside a glyph."""
    k, at = 0, 0
    while at < end:
        at += len(reads[k][0])
        k += 1
    if at != end:  # the move ends inside a glyph read as two characters
        return None
    return k


def _sure_signs(reads: list[tuple[str, float]], k: int) -> tuple[str, int]:
    """The signs that may follow a move, read surely from glyph ``k`` on, and the glyph after them."""
    signs = ""
    while k < len(reads) and reads[k][1] >= WORD_SURE and all(c in AFTER_MOVE for c in reads[k][0]):
        signs += reads[k][0]
        k += 1
    return signs, k


def _signs_wanted(signs: str, after: str) -> bool:
    """Whether the signs the glyphs show after the move replace what Tesseract wrote there (``after``): they hold
    a sign Tesseract has no glyph for, or Tesseract wrote what cannot follow a move."""
    garbled = any(c not in AFTER_MOVE + CLOSING for c in after)
    return any(c in RARE_SIGNS for c in signs) or bool(signs) and garbled


def _closing(rest: list[tuple[str, float]], after: str) -> str | None:
    """The closing punctuation after the signs: the glyphs' (``rest``) when the network is sure of it, else as
    much of Tesseract's (``after``, what it wrote after the move) as there are glyphs; None if it has less."""
    if all(p >= WORD_SURE and all(c in CLOSING for c in ch) for ch, p in rest):
        return "".join(ch for ch, _ in rest)
    closing = re.search(f"[{re.escape(CLOSING)}]*$", after).group()
    if len(closing) < len(rest):
        return None
    return closing[len(closing) - len(rest):]


def _number(row: list[tuple[str, float, float]]) -> list[tuple[str, float]]:
    """A word's glyphs read (character, how surely, how surely a zero or an O), the round glyphs of the move
    number it opens read as zeros ("1O." -> "10."), as surely as they are either: a number has no letters."""
    first, end, number = _move_number([c for c, *_ in row])
    return [("0", zero) if number and first < j < end and c in ROUND else (c, p)
            for j, (c, p, zero) in enumerate(row)]


def _move_number(chars: list[str]) -> tuple[int, int, bool]:
    """Where the digits that open the word lie (round glyphs taken for digits after the first), from ``first``
    to ``end``, and whether a full stop after them makes them a move's number."""
    first = 1 if chars[:1] in (["("], ["["]) else 0
    end = first + 1 if first < len(chars) and chars[first] in "123456789" else first
    while first < end < len(chars) and (chars[end].isdigit() or chars[end] in ROUND):
        end += 1
    number = first < end < len(chars) and chars[end] == "."
    return first, end, number


def _read_words(model: GlyphClassifier, words: list[list[tuple[np.ndarray, str, int, int]]]
                ) -> list[list[tuple[str, float]]]:
    """Each word's glyphs read (character, how surely), all words at once. A glyph's shape alone decides ".",
    "-", "=" and "□" (unless the network sees a comma), and a ring with a dot in it is the zugzwang sign; the
    round glyphs of a move's number are zeros (``_number``). A glyph read unsurely that is two glyphs whose
    columns touch (``_split``) is read as those two, when the network is sure of both; one drawn as "=" over or
    under another sign, as the sign the two make (``STACKS``)."""
    flat = [g for glyphs in words for g, *_ in glyphs]
    if not flat:
        return [[] for _ in words]
    reads, unsure, stacked = _first_reads(model, flat, words)
    if stacked:  # "=" over "∞", "∞" over "="
        _read_stacked(model, stacked, reads)
    if unsure:
        _read_split(model, unsure, reads)
    return _flattened(reads)


def _first_reads(model: GlyphClassifier, flat: list[np.ndarray], words: list[list[tuple[np.ndarray, str, int, int]]]
                 ) -> tuple[list, list, list]:
    """Each word's glyphs read whole (a list of one read per glyph); and the unsure glyphs to look at again, those
    that are two glyphs (word, glyph, the parts) and those drawn with "=" (word, glyph, the other sign, "=" on
    top)."""
    p = model.probabilities(flat)
    (chars, sure), zero = model.best(p), model.share(p, ROUND)
    reads, unsure, stacked, k = [], [], [], 0
    for n, glyphs in enumerate(words):
        row = []
        for picture, shape, top, height in glyphs:
            shape = shape or _low_comma(picture, top, height, chars[k])
            row.append(_glyph_read(picture, shape, chars[k], sure[k], zero[k]))
            k += 1
        row = _number(row)
        _second_looks(n, row, glyphs, unsure, stacked)
        reads.append([[read] for read in row])
    return reads, unsure, stacked


def _low_comma(picture: np.ndarray, top: int, height: int, char: str) -> str:
    """A straight comma, stretched to the network's square, looks like a slash; but a slash is as tall as its word."""
    return "," if char == "/" and len(picture) <= 0.5 * height and top >= 0.5 * height else ""


def _glyph_read(picture: np.ndarray, shape: str, char: str, sure: float, zero: float) -> tuple[str, float, float]:
    """A glyph as the network read it (character, how surely, how surely a zero or an O), or as its shape or its
    ring shows it."""
    char, q = SAME.get(char, char), float(sure)
    if shape and char not in COMMAS:
        char, q = shape, 1.0
    elif char == "=" and len(picture) > picture.shape[1]:  # the two dots of a capture, stretched: "Se5:"
        char = ":"
    elif char in ROUND and _ringed(picture):
        char, q = ZUGZWANG, 1.0
    return char, q, float(zero)


def _second_looks(n: int, row: list[tuple[str, float]], glyphs: list[tuple[np.ndarray, str, int, int]],
                  unsure: list, stacked: list) -> None:
    """The glyphs of word ``n`` read unsurely that are two glyphs go into ``unsure``, those drawn with "=" into
    ``stacked``."""
    for j, ((_, q), (picture, _, top, height)) in enumerate(zip(row, glyphs)):
        if q >= WORD_SURE:
            continue
        if parts := _split(picture):
            unsure.append((n, j, [(part, top + at, height) for part, at in parts]))
        elif stack := _with_bars(picture):
            stacked.append((n, j, *stack))


def _read_stacked(model: GlyphClassifier, stacked: list, reads: list) -> None:
    for (n, j, _, on_top), char, q in zip(stacked, *model.read([other for _, _, other, _ in stacked])):
        sign = STACKS.get(("=", char) if on_top else (char, "="))
        if sign and q >= WORD_SURE:
            reads[n][j] = [(sign, float(q))]


def _read_split(model: GlyphClassifier, unsure: list, reads: list) -> None:
    """Each glyph that is two glyphs read as those two, when the network is sure of both."""
    chars, sure = model.read([part for *_, parts in unsure for part, _, _ in parts])
    k = 0
    for n, j, parts in unsure:
        got = []
        for part, top, height in parts:
            got.append(_part_read(part, top, height, chars[k], sure[k]))
            k += 1
        if min(q for _, q in got) >= WORD_SURE:
            reads[n][j] = got


def _part_read(part: np.ndarray, top: int, height: int, char: str, sure: float) -> tuple[str, float]:
    char, q = SAME.get(char, char), float(sure)
    shape = _shape(part, top, height)
    return (shape, 1.0) if shape and char not in COMMAS else (char, q)


def _flattened(reads: list) -> list[list[tuple[str, float]]]:
    """Each word's reads, a glyph read as two as two reads."""
    return [[read for glyph in row for read in glyph] for row in reads]


def _split_moves(words: list[Word], texts: dict[int, str]) -> list[tuple[int, tuple[int, int, int, int], str]]:
    """The moves Tesseract split in two words (``NUMBER_WORD``): the first word's index, the box of both, and
    their text together (``texts`` holds the words already read anew)."""
    out = []
    for i, (a, b) in enumerate(zip(words, words[1:])):
        first, second = texts.get(i, a.text), texts.get(i + 1, b.text)
        height = max(a.box[3] - a.box[1], b.box[3] - b.box[1])
        if (NUMBER_WORD.match(first) and second and second[0] not in "0123456789(" and a.box[2] < b.box[0]
                and b.box[0] - a.box[2] <= NEAR * height and abs(a.box[3] - b.box[3]) <= height / 2):
            box = (a.box[0], min(a.box[1], b.box[1]), b.box[2], max(a.box[3], b.box[3]))
            out.append((i, box, first + second))
    return out


def _joined_moves(words: list[Word], texts: dict[int, str], gray: np.ndarray, model: GlyphClassifier
                  ) -> dict[int, str]:
    """The moves Tesseract split in two words, read glyph by glyph as one word, cut less deep while unsure
    (``CUTS``): index of a word -> its new text, the first word the whole move ("13.8 xa8" -> "13.♕xa8", "31.
    g4†" -> "31.♕g4†", the ♕ in no word), the second nothing. Only a move whose piece is a figurine right after
    its number, and one move: two moves read together ("30.♔g3 f5") stay apart."""
    pending, count, out = {i: (box, text) for i, box, text in _split_moves(words, texts)}, {}, {}
    for depth in CUTS:
        todo = _cut_anew(gray, {i: box for i, (box, _) in pending.items()}, depth, count)
        for (i, _), read in zip(todo, _read_words(model, [glyphs for _, glyphs in todo])):
            if min(p for _, p in read) < WORD_SURE:
                continue
            reading = _one_move(read, pending.pop(i)[1])
            if reading:
                out[i], out[i + 1] = reading, ""
    return out


def _pieces_joined(words: list[Word], texts: dict[int, str]) -> dict[int, str]:
    """The moves whose figurine is a word of its own ("♔" and "g7"), put together as ``_joined_moves`` does."""
    out = {}
    for i, (a, b) in enumerate(zip(words, words[1:])):
        first, second = texts.get(i, a.text), texts.get(i + 1, b.text)
        height = max(a.box[3] - a.box[1], b.box[3] - b.box[1])
        if (LONE_PIECE.match(first) and second and WHOLE_MOVE.match(first + second)
                and 0 <= b.box[0] - a.box[2] <= CLOSE * height and abs(a.box[3] - b.box[3]) <= height / 2):
            out[i], out[i + 1] = first + second, ""
    return out


def _captures_joined(words: list[Word], texts: dict[int, str], gray: np.ndarray, model: GlyphClassifier
                     ) -> dict[int, str]:
    """The captures whose piece Tesseract left in a word of its own (``CAPTURE``), put together as ``_joined_moves`` does
    when the network surely sees a figurine there: the last glyph of that word, cut each way (``CUTS``)."""
    pending, out = {}, {}
    for i, (a, b) in enumerate(zip(words, words[1:])):
        first, second = texts.get(i, a.text), texts.get(i + 1, b.text)
        height = max(a.box[3] - a.box[1], b.box[3] - b.box[1])
        piece = TAKES.match(first)
        if (piece and CAPTURE.match(second) and 0 <= b.box[0] - a.box[2] <= CLOSE * height
                and abs(a.box[3] - b.box[3]) <= height / 2):
            pending[i] = piece[1], second
    count = {}
    for depth in CUTS:
        todo = _cut_anew(gray, {i: words[i].box for i in pending if i not in out}, depth, count)
        for (i, _), read in zip(todo, _read_words(model, [glyphs for _, glyphs in todo])):
            number, second = pending[i]
            char, sure = read[-1]
            if char in tuple(FIGURINES) and sure >= SURE and (number or len(read) == 1):
                out[i], out[i + 1] = number + char + second, ""
    return out


def _read_twice(words: list[Word], texts: dict[int, str]) -> list[int]:
    """The words that lie inside the one before them, which was read whole from its glyphs and ends with the same
    ("21...♕d8", whose box holds the next word, "d8")."""
    out = []
    for i, (a, b) in enumerate(zip(words, words[1:])):
        inside = min(a.box[2], b.box[2]) - max(a.box[0], b.box[0])
        level = a.box[1] < (b.box[1] + b.box[3]) / 2 < a.box[3]
        text = texts.get(i + 1, b.text)
        if text and i in texts and level and inside >= NESTED * (b.box[2] - b.box[0]) and texts[i].endswith(text):
            out.append(i + 1)
    return out


def _cut_anew(gray: np.ndarray, boxes: dict[int, tuple[int, int, int, int]], depth: int | None,
              count: dict[int, int]) -> list[tuple[int, list[tuple[np.ndarray, str, int, int]]]]:
    """The words in ``boxes`` (index of a word -> its box) cut ``depth`` deep that this cut gives other glyphs
    than the last (``count``: how many glyphs each had): (index, glyphs)."""
    todo = []
    for i, box in boxes.items():
        glyphs = _word_glyphs(gray, box, depth)
        if glyphs and len(glyphs) != count.get(i):
            count[i] = len(glyphs)
            todo.append((i, glyphs))
    return todo


def _one_move(read: list[tuple[str, float]], text: str) -> str | None:
    """What the glyphs of a split move (``text``, Tesseract's two words together) spell, if it is one move whose
    piece is a figurine right after its number."""
    reading = _marks_kept(_notation_reading([c for c, _ in read], text), text)
    if NUMBERED_PIECE.match(reading) and len(MOVE_END.findall(reading)) == 1 and notation.is_notation_only(reading):
        return reading
    return None


def family(pages: list[tuple[str, np.ndarray]], model: GlyphClassifier) -> str:
    """What the book prints its pieces with (``FIGURINE``, ``LETTERS``, or "" when that cannot be told), from a few
    pages: each one's hOCR and its picture."""
    seen = squares = 0
    for hocr, gray in pages:
        words = _hocr_words(hocr)
        sure, likely = _figurines_seen(words, gray, model)
        seen += len(sure) + len(likely)
        squares += sum(bool(SQUARE.search(w.text)) for w in words)
    if squares < ENOUGH:
        return ""
    return FIGURINE if seen >= MANY * squares else LETTERS if seen <= FEW * squares else ""


def fix_figurines(layer: bytes, hocr: str, gray: np.ndarray, model: GlyphClassifier, book: Print = Print()
                  ) -> tuple[bytes, int]:
    """Tesseract's text-only page (``layer``) with the figurines and evaluation signs its words should have had:
    the words come from its hOCR (``hocr``, their boxes in pixels of ``gray``, the page it read) and its PDF in
    the same order. ``book`` is what the book is printed with. Returns the page and how many words changed."""
    words = _hocr_words(hocr)
    new_text = corrected_words(words, gray, model, book)
    if not new_text:
        return layer, 0
    return _patched(layer, words, new_text)


def words_as_read(hocr: str, gray: np.ndarray, model: GlyphClassifier, book: Print = Print()
                  ) -> tuple[list[tuple[tuple[int, int, int, int], str]], int]:
    """The words of the page as ``fix_figurines`` writes them, each with its box in pixels of ``gray`` (two that are one
    move in one box), and how many changed."""
    words, out = _hocr_words(hocr), []
    new_text = corrected_words(words, gray, model, book)
    for i, word in enumerate(words):
        text = new_text.get(i, word.text)
        if text:
            out.append((word.box, text))
        elif out and i in new_text:  # the rest of the move before it
            (x0, y0, x1, y1), move = out[-1]
            out[-1] = (min(x0, word.box[0]), min(y0, word.box[1]), max(x1, word.box[2]), max(y1, word.box[3])), move
    return out, len(new_text)


def corrected_words(words: list[Word], gray: np.ndarray, model: GlyphClassifier, book: Print = Print()
                    ) -> dict[int, str]:
    """Index of each word that was misread -> its corrected text."""
    sure, likely = ({}, {}) if book.letters else _figurines_seen(words, gray, model)
    if book.family != FIGURINE:
        likely = {}
    new_text = _read_again(words, {**sure, **likely}, gray, model, book)
    # A figurine seen less surely is taken in a whole move only; the other words are read as without it.
    broken = [i for i in likely if new_text.get(i) != "" and not WHOLE_MOVE.match(new_text.get(i, words[i].text))]
    if broken:
        without = _read_again([words[i] for i in broken], {}, gray, model, book, apart=True)
        for n, i in enumerate(broken):
            new_text.pop(i, None)
            if n in without:
                new_text[i] = without[n]
    new_text.update(_signs_after(words, new_text, gray, model))
    new_text.update(dict.fromkeys(_read_twice(words, new_text), ""))
    return {i: text for i, text in new_text.items() if text != words[i].text}


def _read_again(words: list[Word], seen: dict[int, str], gray: np.ndarray, model: GlyphClassifier, book: Print,
                apart: bool = False) -> dict[int, str]:
    """``seen`` (the words whose figurine was put in) and every other word its glyphs change; ``apart``: the words are
    not neighbours, so that none is half of a move with the next."""
    new_text = dict(seen)
    tries, whole = _read_anew(words, new_text, gray, model, book)
    _put_signs(words, new_text, tries, whole)
    if not apart and not book.letters:  # only a move with a figurine is put together
        new_text.update(_joined_moves(words, new_text, gray, model))
        new_text.update(_pieces_joined(words, new_text))
        new_text.update(_captures_joined(words, new_text, gray, model))
    return new_text


def _figurines_seen(words: list[Word], gray: np.ndarray, model: GlyphClassifier
                    ) -> tuple[dict[int, str], dict[int, str]]:
    """The move words whose piece the network sees as a figurine Tesseract did not write, surely (``SURE``) and less
    surely (``LIKELY``): index of the word -> its corrected text."""
    found = [(i, glyph) for i, w in enumerate(words) if (glyph := _piece_glyph(gray, w.box, w.text))]
    sure, likely = {}, {}
    if found:
        probs = model.probabilities([g for _, (g, _, _) in found])
        for (i, (_, at, count)), p in zip(found, probs):
            best = int(p.argmax())
            char, text = model.classes[best], words[i].text
            if char in FIGURINES and p[best] >= LIKELY and text[at] != char:
                half = count < len(text) and SECOND_HALF.match(text, at + 1)
                new = text[:at] + char + text[at + 2:] if half else _corrected(text, at, char)
                (sure if p[best] >= SURE else likely)[i] = new
    return sure, likely


def _read_anew(words: list[Word], new_text: dict[int, str], gray: np.ndarray, model: GlyphClassifier,
               book: Print = Print()) -> tuple[dict[int, list], set[int]]:
    """The words worth reading again, read glyph by glyph: those whose glyphs spell notation surely go into
    ``new_text``. Returns each word's readings, and which words were spelled anew."""
    pending = {i: w.box for i, w in enumerate(words) if _worth_reading(new_text.get(i, w.text), w.sure)}
    count, tries, whole = {}, {}, set()  # glyphs of a word as last cut; its readings; words spelled anew
    for depth in CUTS:  # a word whose glyphs are not all read surely is cut less deep and read again
        todo = _cut_anew(gray, pending, depth, count)
        for (i, _), read in zip(todo, _read_words(model, [glyphs for _, glyphs in todo])):
            text = new_text.get(i, words[i].text)
            if book.family == FIGURINE:
                read = _with_rank(read, text)
            tries.setdefault(i, []).append(read)
            if _all_sure(read, text):
                del pending[i]
                reading = _spelled_anew(read, text, words[i].sure, book)
                if reading is not None:
                    new_text[i] = reading
                    whole.add(i)
    return tries, whole


def _with_rank(read: list[tuple[str, float]], text: str) -> list[tuple[str, float]]:
    """A word's glyphs, the one that ends the square of a move read as its rank (``RANK_OF``): "♖xcl" is "♖xc1", "♗bS+"
    is "♗b5+". Without a piece or a capture before the square it is one only where Tesseract, which saw the line, read a
    capital (``text``, "fS"): "as" and "el" are words."""
    chars = "".join(c if len(c) == 1 else " " for c, _ in read)  # a place for each glyph
    move = RANK_PLACE.match(chars)
    if move is None or read[move.end()][1] < LIKELY:
        return read
    if not move[1] and not PAWN_TO_5.search(text):
        return read
    return [*read[:move.end()], (RANK_OF[chars[move.end()]], 1.0), *read[move.end() + 1:]]


def _all_sure(read: list[tuple[str, float]], text: str) -> bool:
    """Whether every glyph of a word is read surely. Two may be read less so: the figurine ``text`` (the word so far)
    already has, and the mark that closes the word when Tesseract read the same there (the network doubts a bold colon,
    and "B♔d3:" stayed "Ba3:" for it)."""
    last = read[-1][0]
    agreed = len(read) > 1 and last in tuple(CLOSING) and text.endswith(last)
    return all(p >= (LIKELY if c in tuple(FIGURINES) and c in text else WORD_SURE)
               for c, p in (read[:-1] if agreed else read))


def _spelled_anew(read: list[tuple[str, float]], current: str, sure: int = 0, book: Print = Print()
                  ) -> str | None:
    """The notation the glyphs read spell, if it is not the word's ``current`` text, which Tesseract was ``sure`` of
    (0 to 100). A word it is sure of stays a word (``SPELL_MOVES``), and the number of a move a number, with its dot."""
    if sure >= DOUBTED and current.strip(CLOSING + "!?") in SPELL_MOVES:
        return None
    reading = _marks_kept(_notation_reading([c for c, _ in read], current), current)
    reading = _as_printed(reading, current, book)
    numbered = MOVE_NUMBER.match(current)
    if numbered and numbered.group(1):
        reading = _with_number(reading)
    return reading if reading != current and notation.is_notation_only(reading) else None


def _as_printed(reading: str, current: str, book: Print) -> str:
    """``reading`` with its piece as the book prints it. The network, seeing each glyph stretched to its square, takes
    the knight of a German book for a small "s" ("Sf3" -> "sf3") and a Cyrillic piece for its Latin twin ("Сc8"), and
    in a book of letters it may see a figurine where there is none ("Ф98—с7" -> "♔d8-c7"): then the piece is the letter
    Tesseract read (``current``), and the word stays as it was ("") when that is no piece."""
    at, was = PIECE_PLACE.match(reading).end(), current[PIECE_PLACE.match(current).end():]
    piece, rest = reading[at:at + 1], reading[at + 1:]
    if piece == "s" and (was[:1] == "S" or book.family == LETTERS and book.lang == "deu"):
        piece = "S"
    if book.letters:
        if any(c in FIGURINES for c in rest):
            return ""
        if book.cyrillic and piece == "K" and rest[:1] == "p":  # the king, "Кр"
            piece, rest = "Кр", rest[1:]
        own = CYRILLIC_PIECE if book.cyrillic else LATIN_PIECE
        if piece in tuple(FIGURINES):
            read = own.match(was)
            if not read:
                return ""
            piece = read.group()
        elif book.cyrillic:
            piece = CYRILLIC.get(piece, piece)
        rest = re.sub("-{2,}(?=[a-h])", "-", rest)  # a long dash in two pieces
    return reading[:at] + piece + rest


def _with_number(reading: str) -> str:
    """``reading`` with the number that opens it, its dot put back when that was too faint to be read; "" when it opens
    with none, or what follows is no move ("1]...c5")."""
    number = MOVE_NUMBER.match(reading)
    if number is None or number.group(1):
        return reading if number else ""
    move = reading[number.end():]
    opens = move[:1].isalpha() or move[:1] in tuple(FIGURINES)
    return f"{number.group()}.{move}" if opens and notation.is_notation_only(move) else ""


def _put_signs(words: list[Word], new_text: dict[int, str], tries: dict[int, list], whole: set[int]) -> None:
    """The signs after the move (``_signed``) of each word read again but not spelled anew, from its first
    reading that changes them."""
    for i, reads in tries.items():
        if i not in whole:
            signed = next(filter(None, (_signed(new_text.get(i, words[i].text), read) for read in reads)), None)
            if signed:
                new_text[i] = signed


def _signs_after(words: list[Word], new_text: dict[int, str], gray: np.ndarray, model: GlyphClassifier
                 ) -> dict[int, str]:
    """The words whose move is followed by something that is neither a mark, a check nor a sign, where the network sees
    an evaluation sign (``SIGN_SURE``): index of the word -> its text with the sign ("♗e6F" -> "♗e6∓"). The move and
    its check are not touched, but for a "+" alone that the network sees as a sign with a plus in it (``PLUS_SIGNS``).
    The word's glyphs are cut in each way (``CUTS``) until one shows the sign."""
    tails = {}
    for i, word in enumerate(words):
        text = new_text.get(i, word.text)
        ends = list(MOVE_END.finditer(text))
        plus = ends and LONE_PLUS.match(text[ends[-1].end():])
        if plus:
            tails[i] = text[:ends[-1].end()] + plus[1], plus[2], PLUS_SIGNS
            continue
        end = ends[-1].end() if ends else 0
        check = A_CHECK.match(text, end)
        end = check.end() if check else end
        tail = ends and SIGN_TAIL.match(text[end:])
        if tail and tail[2] not in NO_SIGN and not any(c in RARE_SIGNS for c in tail[2]):
            tails[i] = text[:end] + tail[1], tail[3], TAIL_SIGNS
    out, count = {}, {}
    for depth in CUTS:
        todo = _cut_anew(gray, {i: words[i].box for i in tails if i not in out}, depth, count)
        for (i, _), read in zip(todo, _read_words(model, [glyphs for _, glyphs in todo])):
            sign = _last_sign(read)
            if sign and sign in tails[i][2]:
                out[i] = tails[i][0] + sign + tails[i][1]
    return out


def _last_sign(read: list[tuple[str, float]]) -> str:
    """The evaluation sign the word's glyphs end with, closing punctuation and glyphs not read left out, or ""."""
    k = len(read) - 1
    while k >= 0 and (read[k][0] in CLOSING or read[k][1] < LIKELY):
        k -= 1
    return read[k][0] if k > 0 and read[k][0] in TAIL_SIGNS and read[k][1] >= SIGN_SURE else ""


class _Patch:
    """The PDF holds the hOCR's words in the same order (one may be missing): walk both together, writing each
    corrected word in place of Tesseract's."""

    def __init__(self, words: list[Word], new_text: dict[int, str]):
        self.words, self.new_text = words, new_text
        self.next_word, self.changed = 0, 0

    def __call__(self, match: re.Match) -> bytes:
        try:
            word = bytes.fromhex(match.group(1).decode()).decode("utf-16-be")
        except ValueError:
            return match.group(0)
        stripped = word.strip()
        for i in range(self.next_word, min(self.next_word + 3, len(self.words))):
            if self.words[i].text == stripped:
                self.next_word = i + 1
                if i in self.new_text:
                    self.changed += 1
                    new = self.new_text[i] + word[len(word.rstrip()):]
                    return b"[ <" + new.encode("utf-16-be").hex().upper().encode() + b"> ] TJ"
                break
        return match.group(0)


def _patched(layer: bytes, words: list[Word], new_text: dict[int, str]) -> tuple[bytes, int]:
    patch = _Patch(words, new_text)
    import pymupdf
    with pymupdf.open("pdf", layer) as doc:
        page = doc[0]
        for xref in page.get_contents():
            doc.update_stream(xref, TJ.sub(patch, doc.xref_stream(xref)))
        out = doc.tobytes()
    return out, patch.changed
