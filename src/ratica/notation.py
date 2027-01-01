"""Find chess notation in text, so a translation can leave it as it is.

Recognised: move numbers in every form books use (``12.``, ``12...``, ``12…``, ``12. ...``), a Black move
without its number but with its dots (``...Nf6``, ``…Nf6``, the dots part of the move), moves in
short algebraic with piece letters of any language or figurines (``Nf3``, ``Cf3``, ``♘f3``), long
algebraic (``e2-e4``, ``Ng1-f3``), castling (``O-O``, ``0-0-0``, ``0—0``), captures with ``x``, ``:`` or ``×``,
promotion in its four forms (``e8=Q``, ``e8Q``, ``e8(Q)``, ``e8/Q``), descriptive notation (``P-K4``,
``N-KB3``, ``PxP``, ``C3BR``), annotation and evaluation signs (``!?``, ``±``, ``⩲``, ``+-``, ``□``, ``∆``),
results (``1-0``, ``½-½``) and the diagram mark ``(D)``.

Neighbouring notation is joined into one span: ``1.e4 e5 2.Nf3 Nc6`` is one span, not four, because
every extra span is one more chance for the model to change something. A variation that is notation from
its opening to its closing parenthesis keeps its parentheses.

The patterns come from the notation tokenizer of PyBoxEditor (``core/estrutura/tokens.py``).
"""
import re

FIGURINES = "♔♕♖♗♘♚♛♜♝♞"
PAWN_FIGURINES = "♙♟"
# Piece letters of every notation language (English KQRBN; pt/es/it/fr/de/nl add C D T L S A F P).
PIECES = "KQRBN" + "CDTLSAFP" + FIGURINES
CYRILLIC = "ФЛСКЦДТО"  # Russian, Ukrainian and Bulgarian; the Russian king is two letters, "Кр"
COLOUR_PREFIXES = "WBNPSZ"  # "W♔d1", "B♖h2": a colour letter glued to a figurine, in piece placements
# Letters that open a move. Old German books print the knight (Springer) in a form OCR reads as a lowercase "s"
# ("3. sc3 sf6"); no word is "s" and a square, so it is a piece only there, never a promotion. Polish (H W G),
# Czech (V J), Turkish (Ş V), Indonesian (M) and Cyrillic letters open a move too.
_LEAD = r"(?:Кр|[" + PIECES + "s" + "HWGVJŞM" + CYRILLIC + r"])"

# Move number: white "12.", black "12...", "12…", "12. ...", "12 ...", "12. . .", "12..". Never followed
# by a digit ("2.5-1.5" is a score) nor glued to another number ("1985." is a year).
_NUMBER = (r"(?<![\d.,/])\d{1,3}(?!\d)"
           r"(?:\s*\.\s*(?:\.\.\.|…)|\.\s\.\s\.|\.\.\.|…|\.\.(?![.\d])|\s(?:\.\.\.|…)|\.(?![.\d])|\.(?=0[-–—−]0))")
_SIGN = (r"\+/=|=/\+|\+/-|-/\+|[+][-–−—](?![-–−—+])|[-–−—][+]|[!?]{1,2}"
         r"|[±∓⩱⩲=∞□⨀⊙ʘ⇄⇆⌓△▼⯹⟳↑→⨁○Δ∆]")
# A sign glued to the move, or a mark and an evaluation ("13.Ne1!?⩲", "b5!↑"), then the novelty mark "N", glued or after
# one space ("9...Ba6!N", "c4! N"); never the knight that opens the next descriptive move ("N-KB3").
_SUFFIX = r"(?:[!?]{1,2}(?=[^\s!?]))?(?:" + _SIGN + r"|oo(?![A-Za-z]))?(?: ?N(?![A-Za-z0-9\-–—]))?"
_CHECK = r"(?:\+(?=[-–−—]\+)|[+#†‡](?![-–−—/]))?"  # "Qe1+-+" is check then -+; "Rxe4+-" is not check
_CAPTURE = "[x:×]"
# OCR of old books spaces the capture out ("L : c3", "d : e5"): a space, never a line break, on either side,
# and a whole square after it ("a: 1" is the article and a move number).
_SPACED_CAPTURE = r"(?: [x:×] ?|[x:×] )(?=[a-h][1-8])"
_END = r"(?![0-9a-z])"  # "g16" is not the move g1
_EN_PASSANT = r"(?:\s?e\.\s?p\.)"
_PROMOTED_TO = "[" + PIECES + CYRILLIC + "]"
_PROMOTION = r"(?:=?" + _PROMOTED_TO + r"|\(" + _PROMOTED_TO + r"\)|/" + _PROMOTED_TO + r")"
_MOVE = (r"(?:" + _LEAD + r"?[a-h][1-8] ?[-–—x:×] ?[a-h](?:[18]" + _PROMOTION + r"|[1-8])"
         r"|" + _LEAD + r"[a-h]?[1-8]?(?:" + _CAPTURE + "|" + _SPACED_CAPTURE + r")?[a-h][1-8]"
         r"|[a-h](?:" + _CAPTURE + "|" + _SPACED_CAPTURE + r")?[a-h]?(?:[18]" + _PROMOTION + r"|[1-8]"
         + _EN_PASSANT + r"?)"
         r"|(?<![^\W_])[Oo0][-–—−][Oo0](?:[-–—−][Oo0])?)" + _CHECK)  # a long dash in old books; not in "então—o"
# Descriptive notation, English ("P-K4", "Kt-KB3", "B-Kt5", "QxP ch", "R-Q1 dis ch") and Spanish/Italian
# ("P4R", "CxA"). Old English books write the knight Kt, also in squares ("B-Kt5", "KtxKt"); check is "ch",
# often apart from the move. A man is named by its file too ("KRP", "QxNP"). Scanned books read by OCR
# lose the hyphen or turn it into a dot, an "l" or a space ("PQR3", "K.N4", "PlB3", "P KN5"), and space
# out captures ("R x R ch", "RPx P"); such a move is kept as it was read, so it comes out as it went in.
_FILE = r"(?:[KQ](?:Kt|[RBN])?|Kt|[RBN])"
_MAN = r"(?:[KQ]?(?:Kt|[RBN])P?|[KQP])"  # "P", "Kt", "KR", "QKt", "RP", "KRP"
# The long form of old English books: "K to Kt 6", "R to Q sq, ch", "Kt — Q 4", "B. to K. B. square", "Kt takes P".
# Men and files may be spaced or dotted ("K B", "K. B."); the rank is a digit, an ordinal or "sq"/"square".
_LONG_FILE = r"(?:[KQ]\.?\s?(?:Kt|[RBN])\.?|Kt\.?|[KQRBN]\.?)"
_LONG_MAN = r"(?:" + _LONG_FILE + r"(?:\s?P\.?)?|P\.?)"
_LONG_RANK = (r"(?:\s?[1-8](?:st|nd|rd|th)?|\s(?:first|second|third|fourth|fifth|sixth|seventh|eighth"
              r"|sq\b\.?|square))")
_LONG = (_LONG_MAN + r"(?:(?:\sto\s|\s?[—–]\s?|\s-\s)" + _LONG_FILE + _LONG_RANK
         + r"|(?:\stakes\s|\s?[—–]\s?|\s-\s)" + _LONG_MAN + r"(?![A-Za-z0-9]))"
         r"(?:,?\s?(?:dis\.?\s|dbl\.?\s)?ch\b\.?)?")
_DESCRIPTIVE = (
    r"(?<![A-Za-z0-9])(?:" + _LONG + r"|"
    + _MAN + r"(?:/" + _FILE + r"?[1-8])?"
    r"(?:(?:-|\.|l| )?" + _FILE + r"[1-8]|\s?x\s?" + _MAN + r"(?:/?" + _FILE + r"?[1-8])?)"
    r"|[RDTBCAP](?:[1-8](?:[TCBA][RD]?|[RD])|(?:[TCBA]?[RD])?x[RDTBCAP](?:[TCBA]?[RD])?)"
    r")(?:\s?(?:dis\.?\s|dbl\.?\s)?ch\b\.?|[+#])?(?:[!?]{1,2})?(?![A-Za-z0-9])")

# A Black move named without its number ("threatening ...f6-f5", "…Qc7") keeps its dots: they say whose move
# it is, and left out of the move they were outside the kept span, where the model dropped them. The dots are
# glued to the move and stand apart from a word ("so on...Nf3" is prose and the move Nf3).
_BLACK_DOTS = r"(?:(?<![\w.…])(?:\.\.\.|…)|(?<![A-Za-z0-9]))"

# The time a player had left after a move ("27.Qd2 [4:21] Rf8 [59]"), in the books of a match. Kept only beside a
# move: on its own "[12]" is a reference.
_CLOCK = r"\[\d{1,2}(?::\d{2}){0,2}\]"

TOKEN = re.compile(
    r"(?P<diagram>\(D\))"
    r"|(?P<clock>" + _CLOCK + r")"
    r"|(?P<number>" + _NUMBER + r")(?P<numbered>\s*" + _MOVE + _SUFFIX + _END + r")?"
    r"|(?P<placement>(?<![A-Za-z])[" + COLOUR_PREFIXES + r"][" + FIGURINES + PAWN_FIGURINES + r"][a-h][1-8])"
    r"|(?P<descriptive>" + _DESCRIPTIVE + r")"
    r"|(?P<broken>(?<![A-Za-z])[" + FIGURINES + r"]\s+" + _CAPTURE + r"?\s?[a-h][1-8]" + _END + r")"
    r"|(?P<move>" + _BLACK_DOTS + _MOVE + _SUFFIX + _END + r")"
    r"|(?P<result>(?<![\w.])(?:1[-–—]0|0[-–—]1|½[-–—]½|1/2[-–—]1/2)(?![\w]))"
    r"|(?P<sign>(?<![\w!?])(?:" + _SIGN + r")(?![\w]))")

# Signs that stand alone in prose as ordinary punctuation; they are notation only next to a move.
_PROSE_SIGNS = {"!", "?", "!!", "??", "!?", "?!", "=", "N"}
# Evaluation signs that are notation even on their own ("White is ⩲", "the position is +-").
_SIGN_ONLY_OK = {"±", "∓", "⩲", "⩱", "∞", "+-", "-+", "+–", "–+", "+−", "−+", "+/=", "=/+", "+/-", "-/+",
                 "□", "∆", "Δ", "⌓", "⇄", "⇆", "⟳", "↑", "→", "⨀", "⊙", "⯹", "⨁", "○"}
# Text allowed between two pieces of notation of one span: spaces, and a move number without its dot
# ("19 ♘xd4!? cxd4 20 b3", the style of many English publishers).
_GAP = re.compile(r"\s*(?:\d{1,3}\s+)?")
_BARE_NUMBER_BEFORE = re.compile(r"(?<![\w.,/])\d{1,3}\s+$")


def tokens(text: str) -> list[tuple[str, int, int]]:
    """(kind, start, end) of every piece of notation, in order. Kinds: number, move, sign, result,
    descriptive, broken (a figurine apart from its square), placement, diagram, clock."""
    out = []
    for m in TOKEN.finditer(text):
        if m.group("number"):
            kind = "move" if m.group("numbered") else "number"
        else:
            kind = m.lastgroup
        out.append((kind, m.start(), m.end()))
    return out


def spans(text: str) -> list[tuple[int, int]]:
    """Character ranges of ``text`` that are chess notation, neighbours joined into one range."""
    out = []
    for start, end, solid in _runs(text):
        kept = _kept_run(text, start, end, solid)
        if kept:
            out.append(kept)
    return _with_variation_label(text, out)


def _runs(text: str) -> list[list]:
    """[start, end, has_move] of the pieces of notation of ``text``, neighbours joined."""
    runs: list[list] = []
    for kind, start, end in tokens(text):
        solid = kind not in ("number", "sign", "clock")
        if runs and _GAP.fullmatch(text, runs[-1][1], start):
            runs[-1][1] = end
            runs[-1][2] = runs[-1][2] or solid
        else:
            runs.append([start, end, solid])
    return runs


def _kept_run(text: str, start: int, end: int, solid: bool) -> tuple[int, int] | None:
    """The range of the run ``start:end`` that is kept; None for one not worth protecting."""
    if solid:
        start = _bare_number_start(text, start)
    piece = text[start:end]
    if not solid and (piece not in _SIGN_ONLY_OK or piece in _PROSE_SIGNS):
        return None  # a bare "12." or a lone "!" in prose is not worth protecting
    # A variation that is notation from "(" to ")" keeps its parentheses.
    if start > 0 and text[start - 1] in "([" and end < len(text) and text[end] in ")]":
        start, end = start - 1, end + 1
    return start, end


def _bare_number_start(text: str, start: int) -> int:
    """"19 ♘xd4": the number without a dot belongs to the move that starts at ``start``."""
    bare = _BARE_NUMBER_BEFORE.search(text, max(0, start - 6), start)
    return bare.start() if bare else start


def _with_variation_label(text: str, out: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The ranges ``out`` with the label of a variation that opens ``text``."""
    label = VARIATION_LABEL.match(text)
    if label:  # kept, and with the moves that follow it
        out = [s for s in out if s[0] >= label.end(1)]  # "b2)" is no pawn on b2
        if out and _GAP.fullmatch(text, label.end(1), out[0][0]):
            out[0] = (label.start(1), out[0][1])
        else:
            out.insert(0, label.span(1))
    return out


# "a) 7...♕c7 8.exd6", "b2) The knight…", "1a) 14.Qe2", "2c11) The knight…": the label of a variation that opens
# a text. Models write it as a word of their language ("a)" → "e)" in Portuguese) or drop it ("1a)", "A2.1)").
VARIATION_LABEL = re.compile(r"\s*((?:[A-Za-z]\d{0,2}(?:\.\d{1,2})*|\d{1,2}(?:\.\d{1,2})+"
                             r"|\d{1,2}[a-z](?:\d{1,2}[a-z]?)*)\))(?=\s)")


# "12.Cd5 y 13.Cf3", "Nf3 o Nc3": the words "and" and "or" of one letter (Spanish, Portuguese, Italian, Russian…).
_WORD = re.compile(r"[^\W\d_]{2,}|(?<=\s)[yeouиі](?=\s)")


def is_notation_only(text: str) -> bool:
    """True when the text holds notation and nothing outside it is a word ("23.axb3 Bc8!?"): such text
    is the same in every language."""
    found = spans(text)
    if not found:
        return False
    rest, last = [], 0
    for start, end in found:
        rest.append(text[last:start])
        last = end
    rest.append(text[last:])
    return not _WORD.search("".join(rest))


def leading(text: str) -> int:
    """Where the text continues after the notation it opens with ("23.♗b4! ♗xb4 24.axb4 One weakness…"
    → the index of "One"), or 0. Models tend to drop such an opening line of moves, so it is not sent.
    Punctuation right after the moves stays with them ("31...♕c7. After" → "After")."""
    found = spans(text)
    if not found or text[:found[0][0]].strip():
        return 0
    after = re.compile(r"[.,;:]*\s+").match(text, found[0][1])
    return after.end() if after else 0


# Piece letters of each language, in the order king, queen, rook, bishop, knight.
PIECE_LETTERS = {
    "en": "KQRBN", "pt": "RDTBC", "es": "RDTAC", "it": "RDTAC", "fr": "RDTFC", "ro": "RDTNC",
    "de": "KDTLS", "nl": "KDTLP", "pl": "KHWGS", "cs": "KDVSJ", "tr": "ŞVKFA",
    "sv": "KDTLS", "id": "RMBGK", "ru": ("Кр", "Ф", "Л", "С", "К"), "uk": ("Кр", "Ф", "Т", "С", "К"), "bg": "ЦДТОК",
}
WHITE_FIGURINES, BLACK_FIGURINES = "♔♕♖♗♘", "♚♛♜♝♞"
NOTATION_STYLES = ("original", "letters", "figurine")
_PROMOTED = re.compile(r"[18](?:=|\(|/)?(.)")
_CASTLING = re.compile(r"[\d\s.…]*[Oo0][-–—−][Oo0]")  # after its number or dots


def localise(text: str, style: str, source: str = "en", target: str = "en") -> str:
    """The moves of ``text`` with their pieces written in another way, after the translation and without the
    model: "letters" uses the target language's letters (``Nf3`` → ``Cf3`` in Portuguese), "figurine" the
    figurines (``♘f3``), which read the same in every language; "original" changes nothing.

    The source language says what a letter means: an English "R" is a rook, a Portuguese one a king. Only the
    piece that opens a move and a pawn's promotion change: descriptive notation ("P-K4") and the novelty mark
    ("Nf3N") stay as they are."""
    if style == "original":
        return text
    dst = WHITE_FIGURINES if style == "figurine" else PIECE_LETTERS.get(target)
    if style not in NOTATION_STYLES or not dst:
        return text
    table = {**dict(zip(PIECE_LETTERS.get(source, PIECE_LETTERS["en"]), dst)),
             **dict(zip(WHITE_FIGURINES, dst)), **dict(zip(BLACK_FIGURINES, dst))}
    out = list(text)
    for kind, start, end in tokens(text):
        if kind in ("move", "broken"):
            _localise_move(text, start, end, table, out)
    return "".join(out)


def _first_letter(text: str, start: int, end: int) -> int | None:
    """Where the move ``start:end`` has its first letter or figurine, after its number or its dots."""
    return next((i for i in range(start, end) if text[i].isalpha() or text[i] in FIGURINES), None)


def _localise_move(text: str, start: int, end: int, table: dict[str, str], out: list[str]) -> None:
    """The piece that opens the move ``start:end`` of ``text``, or a pawn's promotion, written from ``table``
    into ``out`` (the characters of ``text``)."""
    first = _first_letter(text, start, end)
    if first is None or _CASTLING.match(text, start, end):
        return  # castling: its letters are no piece, and a novelty after it ("0-0N") stays an "N"
    if "Кр" in table and text.startswith("Кр", first):
        out[first:first + 2] = table["Кр"], ""
    elif text[first] in table:
        out[first] = table[text[first]]
    elif "a" <= text[first] <= "h":  # a pawn: its promotion piece
        promoted = _PROMOTED.search(text, first, end)
        if promoted and promoted.group(1) in table:
            out[promoted.start(1)] = table[promoted.group(1)]


def localise_all(translations: dict[str, str], style: str, source: str, target: str) -> dict[str, str]:
    """``localise`` over every translated block, notation-only blocks included."""
    if style == "original":
        return translations
    return {block_id: localise(text, style, source, target) for block_id, text in translations.items()}
