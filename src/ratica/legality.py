"""Moves of a book that cannot be played where they stand: most are misread by the OCR ("♗e5" for "♗c5").

The moves are followed on a board from the positions the book gives: the starting position before a "1.", a
diagram that was read, and every position reached since, by move number, so that a variation finds the move it
leaves from. Where several positions fit, all are kept, and the moves that follow leave the right one.

An impossible move alone proves little: the position may be the wrong one (another game, a diagram not read). So a
move is a suspect only when a legal move spelled almost like it stands in its place and the moves the book prints
next can be played after that one. The move at fault may be an earlier one, misread into another legal move, which
is why the last few before the impossible one are tried too. Nothing is changed in the text: the reader decides.

The idea, and the lesson that the following moves must confirm the repair, come from AbbyChessCraft.
"""
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import NamedTuple

import chess

from . import notation
from .docmodel import Book

KEPT = 16  # positions kept at a time for one move number, the latest first
BACK = 4  # moves before the impossible one that may be the misread one
AHEAD = 8  # moves after it that are tried
# A well-formed move is a suspect when this many moves of its line can be played, before it and after it together,
# CONFIRM of them after it. (In 600 pages of 12 digital books, where every move is right, 15 of 24,676 moves were
# suspected so; asking for 6 moves in all, 28.)
LINE = 8
CONFIRM = 2
# One that is no move as it stands ("Exg6") needs less: moves that must follow, when it comes straight after the move
# before, and when only its number says where it is played. (None was suspected wrongly on those pages.)
CONFIRM_GARBLED, CONFIRM_GARBLED_JUMP = 1, 2
STEP_BACK = 0.4  # what blaming an earlier move costs, for each move back
MAX_COST = 1.6
# With more suspects than this share of the moves followed, it is the reading of the book that is wrong (its
# language, say), not its moves.
TOO_MANY = 0.1

LOOKALIKES = {frozenset(p) for p in ("WQ", "&K", "LK", "8B", "2R", "2B", "ce", "bh", "1l", "1I", "38", "5S", "56",
                                     "68", "gq", "gd", "ad", "ao", "17", "14", "4d", "6b", "6d", "Eh", "tf", "DQ")}
_NUMBER = re.compile(r"\s*([1-9]\d{0,2})(?!\d)([\s.…]*)")  # not the 0 of "0-0"
_BARE_NUMBER = re.compile(r"(?<![\w.,/])(\d{1,3})\s+$")
_CASTLING = re.compile(r"[Oo0QD]\s?[-–—−]\s?[Oo0QD](\s?[-–—−]\s?[Oo0QD])?")
_WORD = re.compile(r"\s*([^\s()\[\],;]{2,9})")
_GARBLED = re.compile(r"(?=\S*[a-h1-8])(?=\S*[^\W\d_])(?=\S*[^\Wa-zA-Z])\S+|(?=\S*[a-h1-8])\S*[^\w\s]\S+")
_GLUE = re.compile(r"[\s()\[\],;]*")
_CORE = r"(?P<file>[a-h])?(?P<rank>[1-8])?\s?[-–—x:×]?\s?(?P<to>[a-h][1-8])(?:[=(/]?(?P<promo>{lead})\)?)?"
_END_MARKS = "+#†‡!?.:"


class Suspect(NamedTuple):
    """A move that cannot be right, where it stands in the text of a block, and the one that fits there, written as
    the book writes its moves."""
    block_id: str
    start: int
    end: int
    read: str
    better: str


@dataclass(eq=False)
class _Move:
    """A move as printed: its place, its half-move number if it has one (2 x number, + 1 for Black), and whether it
    comes right after the move before it. ``key`` is its English spelling without the capture sign; ``form`` its
    parts, None when it is no move as it stands ("Exg6")."""
    block_id: str
    start: int
    end: int
    read: str
    ply: int | None
    glued: bool
    key: str
    form: tuple | None
    captures: bool
    checks: bool


@dataclass(eq=False)
class _Position:
    board: chess.Board
    ply: int
    after: dict[chess.Move, "_Position"] = field(default_factory=dict)
    legal: dict[str, list[chess.Move]] = field(default_factory=dict)  # a move's ``key`` -> the moves it can be


class _Spelling:
    """How the moves of a book are written: its piece letters, and figurines."""

    def __init__(self, source: str):
        letters = notation.PIECE_LETTERS.get(source, notation.PIECE_LETTERS["en"])
        self.letters = dict(zip("KQRBN", letters))
        self.pieces = {**dict(zip(letters, "KQRBN")), **dict(zip(notation.WHITE_FIGURINES, "KQRBN")),
                       **dict(zip(notation.BLACK_FIGURINES, "KQRBN"))}
        lead = "|".join(re.escape(p) for p in sorted(self.pieces, key=len, reverse=True))
        self.core = re.compile(f"(?P<piece>{lead})?\\s?" + _CORE.format(lead=lead))

    def move(self, block_id: str, text: str, start: int, end: int, ply: int | None, glued: bool) -> _Move:
        """The move printed in ``text[start:end]``, after its number."""
        rest = text[start:end]
        key, form, size = self._parsed(rest)
        read = rest[:size]
        return _Move(block_id, start, start + size, read, ply, glued, key, form, bool(re.search("[x:×]", read)),
                     rest[size:size + 1] in tuple("+#†‡") and rest[size + 1:size + 2] not in tuple("-–−—/"))

    def _parsed(self, rest: str) -> tuple[str, tuple | None, int]:
        """The ``key`` and the ``form`` of the move that opens ``rest``, and how many characters it takes."""
        if castling := _CASTLING.match(rest):
            side = "O-O-O" if castling.group(1) else "O-O"
            return side, (chess.KING, side), castling.end()
        if m := self.core.match(rest):
            return self._piece_move(m)
        size = len(rest.rstrip(_END_MARKS))
        return re.sub("[x:×]", "", "".join(self.pieces.get(c, c) for c in rest[:size])), None, size

    def _piece_move(self, m: re.Match) -> tuple[str, tuple, int]:
        piece = self.pieces.get(m["piece"], "")
        promo = self.pieces.get(m["promo"], "") if m["to"][1] in "18" and not piece else ""
        key = piece + (m["file"] or "") + (m["rank"] or "") + m["to"] + promo
        form = (chess.Piece.from_symbol(piece or "P").piece_type, m["file"], m["rank"], m["to"], promo)
        return key, form, m.end() if promo or not m["promo"] else m.end("to")

    def written(self, san: str, like: str, figurines: bool) -> str:
        """``san`` as the book would print it in place of ``like``."""
        if san.startswith("O"):
            return san.replace("O", "0") if "0" in like else san
        names = dict(zip("KQRBN", notation.WHITE_FIGURINES)) if figurines else self.letters
        return "".join(names.get(c, c) for c in san)


def _ply(number: str, dots: str) -> int:
    return 2 * int(number) + ("…" in dots or dots.count(".") > 1)


class _Reader:
    """Reads the moves of a text in order, with "(" and ")" where the book opens and closes a variation."""

    def __init__(self, block, spelling: _Spelling):
        self.block, self.text, self.spelling = block, block.text, spelling
        self.out: list = []
        self.ply: int | None = None  # of the move to come, when its number was printed

    def read(self) -> list:
        last = 0
        for kind, start, end in notation.tokens(self.text):
            if kind in ("number", "move", "broken"):
                glued = self._between(last, start) and last > 0
                self._token(kind, start, end, glued)
                last = end
        self._between(last, len(self.text))
        return self.out

    def _move(self, start: int, end: int, glued: bool) -> None:
        self.out.append(self.spelling.move(self.block.id, self.text, start, end, self.ply, glued))
        self.ply = None

    def _token(self, kind: str, start: int, end: int, glued: bool) -> None:
        number = _NUMBER.match(self.text, start, end) if kind != "broken" else None
        if number:
            self.ply, start = _ply(*number.groups()), number.end()
        elif dots := re.match(r"[.…]+", self.text[start:end]):
            start += dots.end()
            if self.ply is not None and self.ply % 2 == 0:
                self.ply += 1
        if kind != "number":
            self._move(start, end, glued)

    def _between(self, start: int, end: int) -> bool:
        """Read what is between two tokens; whether the moves on its two sides follow each other."""
        rest = self.text[self._garbled(start, end):end]
        self.out.extend("(" if c in "([" else ")" for c in rest if c in "()[]")
        if bare := _BARE_NUMBER.search(rest):
            self.ply = 2 * int(bare.group(1))
            return False
        glued = _GLUE.fullmatch(rest) is not None
        if not glued:
            self.ply = None
        return glued

    def _garbled(self, start: int, end: int) -> int:
        """Read the word where a move should be, right after a number or alone between two moves; where it ends, or
        ``start`` if there is none."""
        gap = self.text[start:end]
        word = _WORD.match(gap)
        if not word or not _GARBLED.fullmatch(word.group(1)):
            return start
        alone = bool(self.out) and isinstance(self.out[-1], _Move) and gap.strip() == word.group(1)
        if self.ply is None and not alone:
            return start
        self._move(start + word.start(1), start + word.end(1), self.ply is None)
        return start + word.end()


class _Follower:
    """The boards of a book as its moves are read."""

    def __init__(self, events: list):
        self.events = events
        self.positions: dict[tuple, _Position] = {}
        self.known: dict[int, deque] = defaultdict(lambda: deque(maxlen=KEPT))
        self.here: list[_Position] = []  # after the last move
        self.open: list[tuple] = []  # what was here when each variation opened
        self.line: list[tuple[_Move, list[_Position]]] = []  # the moves that led here, and where each was played
        self.diagram = ""
        self.found: dict[_Move, str] = {}  # the suspects, and the SAN that fits
        self.followed = 0

    def run(self) -> None:
        for n, event in enumerate(self.events):
            if event == "(":
                self.open.append((self.here, self.line))
                self.line = list(self.line)
            elif event == ")":
                if self.open:
                    self.here, self.line = self.open.pop()
            elif isinstance(event, str):  # a diagram, or "" for one that was not read
                self.diagram, self.here, self.line, self.open = event, [], [], []
            else:
                self._read(n, event)

    # --- positions ---------------------------------------------------------------------------------------------
    def _position(self, board: chess.Board) -> _Position:
        ply = 2 * board.fullmove_number + (board.turn == chess.BLACK)
        key = board.board_fen(), board.castling_rights, board.ep_square, ply
        return self.positions.setdefault(key, _Position(board, ply))

    def _from_diagram(self, ply: int) -> list[_Position]:
        if not self.diagram:
            return []
        board = chess.Board(None)
        board.set_board_fen(self.diagram)
        board.turn, board.fullmove_number = ply % 2 == 0, ply // 2
        board.castling_rights = chess.BB_CORNERS
        board.castling_rights = board.clean_castling_rights()
        return [self._position(board)] if board.is_valid() else []

    def _where(self, move: _Move) -> tuple[list[_Position], bool]:
        """The positions ``move`` may be played in, and whether they come straight from the move before."""
        if move.ply is None:
            return (self.here, True) if move.glued else ([], False)
        straight = [p for p in self.here if p.ply == move.ply]
        found = straight + self._from_diagram(move.ply) + list(self.known[move.ply])
        if move.ply == 2:
            found.append(self._position(chess.Board()))
        return list(dict.fromkeys(found))[:KEPT], bool(straight)

    def _after(self, position: _Position, move: chess.Move) -> _Position:
        if move not in position.after:
            board = position.board.copy(stack=False)
            board.push(move)
            position.after[move] = self._position(board)
        return position.after[move]

    def _played(self, positions: list[_Position], move: _Move) -> list[_Position]:
        """The positions after ``move`` from each of ``positions`` where it can be played."""
        if move.form is None:
            return []
        return list(dict.fromkeys(self._after(p, m) for p in positions for m in self._legal(p, move)))[:KEPT]

    @staticmethod
    def _legal(position: _Position, move: _Move) -> list[chess.Move]:
        cached = position.legal.get(move.key)
        if cached is None:
            cached = position.legal[move.key] = [m for m in position.board.legal_moves
                                                 if _is(position.board, m, move.form)]
        return cached

    # --- reading -----------------------------------------------------------------------------------------------
    def _read(self, n: int, move: _Move) -> None:
        where, straight = self._where(move)
        if not where:
            if move.form and (move.glued or move.ply is not None):
                self.here, self.line = [], []
            return
        line = self.line if straight else []
        after = self._played(where, move)
        if after:
            self.followed += 1
        else:
            repaired = self._repair(n, line[-BACK:] + [(move, where)], straight)
            if repaired is None:
                if move.form:
                    self.here, self.line = [], []
                return
            blamed, san, after = repaired
            self.found[blamed] = san
        self._stand(after)
        self.line = line + [(move, where)]
        if move.ply is not None:
            self.diagram = "" if straight else self.diagram

    def _stand(self, after: list[_Position]) -> None:
        self.here = after
        for p in reversed(after):
            if p in self.known[p.ply]:
                self.known[p.ply].remove(p)
            self.known[p.ply].appendleft(p)

    def _next_moves(self, n: int) -> list[_Move]:
        """The moves that go on from event ``n``, its variations passed over."""
        out, depth = [], 0
        for event in self.events[n + 1:n + 1 + 40 * AHEAD]:
            if event == "(":
                depth += 1
            elif event == ")":
                depth -= 1
                if depth < 0:
                    break
            elif isinstance(event, str):
                break
            elif depth == 0:
                out.append(event)
                if len(out) == AHEAD:
                    break
        return out

    def _repair(self, n: int, line: list, straight: bool) -> tuple[_Move, str, list[_Position]] | None:
        """The move of ``line`` to blame for the last one being impossible, the SAN of the one that fits, and the
        positions after the last move then; None when no repair is confirmed by what follows."""
        ahead, best = self._next_moves(n), None
        if line[-1][0].form is None:
            enough = CONFIRM_GARBLED if straight else CONFIRM_GARBLED_JUMP
        else:
            enough = max(CONFIRM, LINE - (len(self.line) if straight else 0))
        for cost, move, position, legal, between in self._mends(line):
            if best and cost >= best[0]:
                continue
            after = self._replayed([self._after(position, legal)], between)
            if after and self._goes_on(after, ahead, enough):
                best = cost, move, _spelled(position.board, legal, move), after
        return best[1:] if best else None

    def _mends(self, line: list):
        """The legal moves like one of ``line``, from its last move back to one already mended: (cost, the move
        printed, its position, the legal move, the moves of the line after it)."""
        for back, (move, where) in enumerate(reversed(line)):
            if move in self.found:
                return
            between = [m for m, _ in line[len(line) - back:]]
            for position in where:
                for legal in position.board.legal_moves:
                    cost = _cost(position.board, legal, move) + STEP_BACK * back
                    if cost <= MAX_COST:
                        yield cost, move, position, legal, between

    def _replayed(self, here: list[_Position], moves: list[_Move]) -> list[_Position]:
        for move in moves:
            here = self._played(here, move)
        return here

    def _goes_on(self, here: list[_Position], ahead: list[_Move], enough: int) -> bool:
        """Whether the moves printed next can all be played, as far as the line goes, and are ``enough``."""
        count = 0
        for move in ahead:
            if move.ply is None and not move.glued or move.ply not in (None, here[0].ply) or move.form is None:
                break
            here = self._played(here, move)
            if not here:
                return False
            count += 1
        return count >= enough


def _is(board: chess.Board, move: chess.Move, form: tuple) -> bool:
    if form[1] in ("O-O", "O-O-O"):
        return board.is_castling(move) and board.is_kingside_castling(move) == (form[1] == "O-O")
    piece, file, rank, to, promo = form
    origin = chess.square_name(move.from_square)
    if board.piece_type_at(move.from_square) != piece or chess.square_name(move.to_square) != to:
        return False
    if piece == chess.PAWN and file is None and board.is_capture(move):
        return False
    return ((file or origin[0]) == origin[0] and (rank or origin[1]) == origin[1]
            and (chess.piece_symbol(move.promotion).upper() if move.promotion else "") == promo)


def _cost(board: chess.Board, legal: chess.Move, move: _Move) -> float:
    """How unlike ``legal`` the printed move is: one character at most, and its capture and check signs."""
    spelled = min((_unlike(move.key, form) for form in _forms(board, legal)), default=9.0)
    if spelled > 1:
        return 9.0
    captures = board.is_capture(legal)
    marks = 0.7 * (move.captures and not captures) + 0.3 * (captures and not move.captures)
    checks = board.gives_check(legal)
    return spelled + marks + 0.7 * (move.checks and not checks) + 0.2 * (checks and not move.checks)


def _forms(board: chess.Board, legal: chess.Move) -> list[str]:
    """The spellings of a legal move, its capture sign left out."""
    if board.is_castling(legal):
        return ["O-O" if board.is_kingside_castling(legal) else "O-O-O"]
    origin, to = chess.square_name(legal.from_square), chess.square_name(legal.to_square)
    piece = board.piece_type_at(legal.from_square)
    if piece == chess.PAWN:
        promo = chess.piece_symbol(legal.promotion).upper() if legal.promotion else ""
        return [(origin[0] if board.is_capture(legal) else "") + to + promo, origin + to + promo]
    letter = chess.piece_symbol(piece).upper()
    return [letter + to, letter + origin[0] + to, letter + origin[1] + to, letter + origin + to]


def _spelled(board: chess.Board, legal: chess.Move, like: _Move) -> str:
    """The SAN of ``legal``, with the square it starts from when ``like`` is printed with it ("Ba4-b3")."""
    san = board.san(legal).rstrip("+#")
    long = re.search(r"[a-h][1-8](\s?)([-–—x:×])(\s?)[a-h][1-8]", like.read)
    if not long or board.is_castling(legal):
        return san
    captures, sign = board.is_capture(legal), long[2]
    if captures != (sign in "x:×"):
        sign = "x" if captures else "-"
    piece = san[0] if san[0] in "KQRBN" else ""
    promo = san[san.index("="):] if "=" in san else ""
    origin, to = chess.square_name(legal.from_square), chess.square_name(legal.to_square)
    return piece + origin + long[1] + sign + long[3] + to + promo


def _unlike(read: str, form: str) -> float:
    """0 when the same, up to 1 for one character put for another, left out or put in; 9 for more."""
    if read == form:
        return 0.0
    if len(read) == len(form):
        pairs = [(a, b) for a, b in zip(read, form) if a != b]
        return 9.0 if len(pairs) > 1 else 0.5 if frozenset(pairs[0]) in LOOKALIKES else 1.0
    long, short = (read, form) if len(read) > len(form) else (form, read)
    if len(long) - len(short) == 1 and any(long[:i] + long[i + 1:] == short for i in range(len(long))):
        return 1.0
    return 9.0


def suspects(book: Book, source: str = "en") -> list[Suspect]:
    """The moves of ``book``, written in the letters of the language ``source``, that cannot be played where they
    stand while one spelled almost like them can, and the moves that follow it too. Only pages read by OCR are looked at:
    in a digital book the characters are the printer's own."""
    if not book.ocr_pages:
        return []
    pages = {b.id: b.page for b in book.blocks}
    return [s for s in _suspects(book, source)[0] if pages[s.block_id] in book.ocr_pages]


def _suspects(book: Book, source: str) -> tuple[list[Suspect], int]:
    """The suspects, and how many moves could be followed on a board."""
    spelling, events = _Spelling(source), []
    for b in book.blocks:
        if b.fen or b.kind in ("diagram", "image"):
            events.append(b.fen.split(" ")[0])
        elif b.translatable and b.kind not in ("header", "picture"):
            events += _Reader(b, spelling).read()
    follower = _Follower(events)
    follower.run()
    if len(follower.found) > max(3, TOO_MANY * follower.followed):
        return [], follower.followed
    text = "".join(b.text for b in book.blocks if b.translatable)
    figurines = sum(text.count(c) for c in notation.FIGURINES) > 0.2 * len(events)
    out = [Suspect(m.block_id, m.start, m.end, m.read, spelling.written(san, m.read, figurines))
           for m, san in follower.found.items()]
    order = {b.id: n for n, b in enumerate(book.blocks)}
    return sorted(out, key=lambda s: (order[s.block_id], s.start)), follower.followed
