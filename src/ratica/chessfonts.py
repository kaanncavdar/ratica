"""Chess fonts in a PDF's text: what their characters really are.

* **Figurine fonts** draw a piece where the text says a letter or a symbol: in ChessBase's SemFig the "N"
  is a knight and "²" is ⩲. Their text is decoded to Unicode (♘, ⩲) so it reads as notation and is never
  taken for mathematics. A font whose name says nothing (a Type3 font) is known by what it sets: lone piece
  letters, or ChessBase's codes right after the moves.
* **Publisher text fonts** that keep evaluation signs in private code points (New in Chess: U+E302 is +−).
* **Diagram fonts** set a whole board as rows of glyphs ("t+v+lV*T"): such text is a diagram, not prose.
* **OCR layers**: a PDF whose text came out of a factory OCR (Acrobat ClearScan, FineReader…) has
  unreliable notation; the reader is warned.

Every table was measured on real books: a character that is not in a table passes as it came. The
figurine tables and the OCR markers come from PyBoxEditor (``core/pdf_nativo.py``); the New in Chess one was
read from glyph crops of a NIC book, the Figgeorg one from the key of signs of three Informator-style books.
"""
import re
from collections import Counter

# ChessBase figurine fonts (SemFigNormal, SemFigBold). The signs after "„" were read from glyph crops of the
# library (Kotronias, Coffeehouse, Barlov, Catalan…): "©" is the equals sign over infinity (compensation, 534
# times), "ƒ" the arrow up (initiative), "‚" the arrow (attack), "÷" infinity, "¹" the segment (better is), "‰"
# the circular arrow (development).
CHESSBASE = {
    "K": "♔", "Q": "♕", "R": "♖", "B": "♗", "N": "♘", "§": "♙",
    "²": "⩲", "³": "⩱", "µ": "∓", "™": "□", "…": "Δ", "„": "⇄",
    "©": "⯹", "ƒ": "↑", "‚": "→", "÷": "∞", "¹": "⌓", "‰": "⟳",
}
# ChessBase "SP" fonts (SPTimeFig, SPAriesFig, FigurineCB TimeSP…), used by Quality Chess: the pieces live in
# ¢£¤¥¦, and the letters are letters, because whole paragraphs are set in these fonts.
CHESSBASE_SP = {
    "¢": "♔", "£": "♕", "¦": "♖", "¥": "♗", "¤": "♘", "§": "♙",
    "©": "⯹", "²": "⩲", "³": "⩱", "µ": "∓", "μ": "∓", "¹": "⌓", "÷": "∞",
    "ƒ": "↑", "‚": "→", "„": "⇄", "…": "Δ", "‡": "⨀", "™": "□", "‘": "⇔", "”": "⊞",
}
# SkakNew-Figurine, from the font's own key table. Its lowercase letters are symbols, except a file letter
# followed by a rank digit, which is a square ("f3" is not "⩲3").
SKAKNEW = {
    "K": "♔", "Q": "♕", "R": "♖", "B": "♗", "N": "♘", "p": "♙", "X": "x",
    "A": "→", "C": "↑", "D": "⨀", "E": "△", "F": "□", "G": "⇗", "H": "⇔", "I": "⊞",
    "J": "✕", "L": "⊥", "M": "⟪", "O": "⟫", "P": "‖", "S": ">", "T": "⨁", "U": "○",
    "V": "⇄", "a": "⧉", "b": "⌓", "c": "±", "d": "⦂", "e": "∓", "f": "⩲", "g": "⩱",
    "h": "+–", "i": "–+", "j": "=", "k": "∞", "l": "—", "m": "#", "n": "⯹", "o": "◪",
    "q": "○-○", "r": "♁", "s": "▚", "t": "↻", "u": "○○", "v": "∟", "x": "✕", "y": "◯",
}
# Informator's sign font (FiggeorgNormal, FiggeorgBold), read from the "system of signs" page of Barlov, Zlatanovic
# and the Arkhangelsk book and from glyph crops of their text: ChessBase's codes for the evaluation signs, the other
# signs of the key (‹ worse is, ‡ centre, ¸ « kingside and queenside, ¬ endgame, º doubled pawns, ¼ passed pawn,
# † time, ª with, ¦ the rook of "¦ 3/b"), and letters that are letters: "N" is a novelty, "R" "various moves". "®"
# and "¯" (bishops of opposite and of the same colour) have no Unicode sign and pass as they came.
FIGGEORG = {
    "²": "⩲", "³": "⩱", "µ": "∓", "©": "⯹", "‰": "⟳", "‚": "→", "ƒ": "↑", "„": "⇄", "™": "□", "¹": "⌓",
    "‹": "≤", "‡": "⊞", "¸": "⟫", "«": "⟪", "¬": "⊥", "º": "⯼", "¼": "⯽", "†": "⊕", "ª": "∟", "¦": "♖",
}
# CAChess (CAChess, CAChess,Bold), the figurine font of the Spanish magazines "Amateur" (2020s): ChessBase SP's
# codes for the pieces, nothing else measured (its "°" and "›" pass as they came). Its name says "chess": without
# this entry it was a diagram font and every piece of the magazines' games was dropped ("¥xe4" came out "e4").
CACHESS = {"¢": "♔", "£": "♕", "¦": "♖", "¥": "♗", "¤": "♘", "§": "♙"}
# The "Habs" figurine fonts. FigurineHlvHabs (the Spanish magazine "TT", whole paragraphs set in it) keeps ChessBase
# SP's codes, and its letters are letters: with the generic table below, "Pelikan" came out "♙elikan" and every "¥g7"
# lost its piece. FigurineTmsHabs (Everyman's "Move by Move" books) sets only the pieces, in Ê Ë Ì Í Î, each piece a
# span of its own between spans of the text font ("4 " "Ì" "c3"). These are capitals of Spanish and Portuguese words
# ("Índice"), so they are pieces only alone in their span or right before a square. "DiagramHabsburg" is a board.
HABS = dict(CHESSBASE_SP)  # a table of its own: only these fonts read Ê Ë Ì Í Î
HABS_PIECES = {"Ê": "♔", "Ë": "♕", "Ì": "♘", "Í": "♗", "Î": "♖"}
_HABS_PIECE = re.compile(r"^[ÊËÌÍÎ]+$|[ÊËÌÍÎ](?=[a-h]?[1-8]?x?[a-h][1-8])")
# Any other figurine font: only the capitals are pieces.
FIGURINE = {"K": "♔", "Q": "♕", "R": "♖", "B": "♗", "N": "♘", "P": "♙"}
# New in Chess text fonts (NICJoannaNova, NICHelvetica…): evaluation signs in private code points, two signs
# shifted from U+2A7x to U+4A7x (they print as ⩱ and ⩲, the text says 䩱 and 䩲), and ⩱ and ⩲ themselves swapped:
# U+2A71 prints the plus over the equals sign (⩲, White is slightly better) and U+2A72 the other way round, in
# both NIC fonts of the Sakaev (31 and 2 glyphs); no other font of the library swaps them.
NEW_IN_CHESS = {
    "": "±", "": "∓", "": "+−", "": "−+", "": "=", "": "=∞",
    "䩱": "⩱", "䩲": "⩲", "⩱": "⩲", "⩲": "⩱",
}

# (part of the font name, table): the first match wins, so the specific names come before "figurine".
_FONT_TABLES = (
    ("semfig", CHESSBASE),
    ("sptimefig", CHESSBASE_SP),
    ("spariesfig", CHESSBASE_SP),
    ("figurinecbtimesp", CHESSBASE_SP),
    ("figurinecbariessp", CHESSBASE_SP),
    ("skaknewfigurine", SKAKNEW),
    ("figgeorg", FIGGEORG),
    ("cachess", CACHESS),
    ("figurinehlvhabs", HABS),
    ("figurinehelvhabs", HABS),
    ("figurinetmshabs", HABS),
    ("figurine", FIGURINE),
)
# New in Chess text fonts with the pieces in Latin-1 letters (NIC-JoannaA, NIC-Akzidenz-Medium of Sveshnikov's "Grand
# Prix Attack"): "3.Àf3 Àc6 8.Ãe3 ©b6 22.Õhg1 ®f7". The same codes are letters and signs in the prose ("© 2016"), so
# they are pieces only right before a square.
NIC_PIECES = {"À": "♘", "Ã": "♗", "©": "♕", "Õ": "♖", "®": "♔"}
_NIC_PIECE = re.compile(r"[ÀÃ©Õ®](?=[a-h]?[1-8]?x?[a-h][1-8])")
_TEXT_FONT_TABLES = (("nic", NEW_IN_CHESS),)  # matched at the start of the name only

DIAGRAM_NAME = re.compile(r"chess|skak|merida|diagram|schach|echecs|scacchi|ajedrez|xadrez|leipzig|kingdom|linares"
                          r"|nicroest")
_SUBSET = re.compile(r"^[A-Z]{6}\+")
_SQUARE_AFTER = re.compile(r"[1-8]")

# Fonts that only an OCR program writes, and producers whose stamp says the text was recognised.
OCR_FONTS = {"hiddenhorzocr", "hiddenvertocr", "glyphlessfont"}
_CLEARSCAN = re.compile(r"^fd\d+$")
OCR_PRODUCERS = ("paper capture", "clearscan", "finereader", "abbyy", "tesseract", "ocrmypdf", "omnipage",
                 "readiris")


def _key(font: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _SUBSET.sub("", font).lower())


def is_clearscan_font(font: str) -> bool:
    """A font that Acrobat's ClearScan cut from a scan ("Fd708303")."""
    return bool(_CLEARSCAN.match(_key(font)))


def figurine_table(font: str) -> dict | None:
    key = _key(font)
    return next((table for part, table in _FONT_TABLES if part in key), None)


def is_figurine_font(font: str) -> bool:
    return figurine_table(font) is not None


def is_diagram_font(font: str) -> bool:
    return not is_figurine_font(font) and bool(DIAGRAM_NAME.search(_key(font)))


# A font with no telling name (a Type3 font, "OTS-derived-font") that sets nothing but lone piece letters is a
# figurine font: the book prints "18.♕d6+" as "18." in the text font, "Q" in that font, "d6+" in the text font.
_LONE_PIECE = re.compile(r"^[KQRBNP]$")
MIN_LONE_PIECES = 3


def lone_piece_fonts(spans) -> set[str]:
    """Fonts of ``spans`` ((font, text) pairs) whose every span is one piece letter, at least a few times."""
    pieces, other = Counter(), set()
    for font, text in spans:
        text = text.strip()
        if text:
            if _LONE_PIECE.match(text):
                pieces[font] += 1
            else:
                other.add(font)
    return {f for f, n in pieces.items() if n >= MIN_LONE_PIECES and f not in other and not figurine_table(f)}


# A font with no telling name that sets ChessBase's codes: the Type3 copies of SemFig in a converted book ("8.Ne5²",
# the ² drawn as ⩲), or a text font that carries nothing but the signs (a translated Sakaev that lost SemFig prints
# the ² of "Nge2²" as a superscript two). Nearly every span of such a font is made of pieces, signs and the plain
# marks, and its signs come right after a move. Prose has © and µ too, but in spans with words, or not after a move.
# "°" is a ChessBase sign too (∞ over =: Grivas, the Portuguese Sakaev), with no Unicode sign: it stays as it came.
# "…" (Δ) is left out: it is also the ellipsis of "19…h5", which bold fonts set alone ("d2+ 8 …").
SIGN_CODES = "²³µ™„©ƒ‚÷¹‰"
_CODED = re.compile(rf"^[KQRBN{SIGN_CODES}°±+\-–−=#!?\d\s]+$")
_AFTER_MOVE = re.compile(r"(?:[a-h][1-8]|[O0][-–—−][O0](?:[-–—−][O0])?)[+#†!?]*\s*$")
CODED_SHARE = 0.95
MIN_SIGNS = 3


def _sign_counts(spans) -> tuple[Counter, Counter, Counter, Counter]:
    """By font: the spans of ``spans`` with text, those made of codes, those of them with a sign, and those of these
    that come right after a move."""
    total, coded, signs, after_move = Counter(), Counter(), Counter(), Counter()
    before = ""
    for font, text in spans:
        stripped = text.strip()
        if stripped:
            total[font] += 1
            if _CODED.match(stripped):
                coded[font] += 1
                if any(c in SIGN_CODES for c in stripped):
                    signs[font] += 1
                    after_move[font] += bool(_AFTER_MOVE.search(before))
        before = (before + text)[-12:]
    return total, coded, signs, after_move


def _sign_candidates(total: Counter, coded: Counter, signs: Counter) -> set[str]:
    """Fonts that set signs and whose spans are nearly all codes, nor a figurine or diagram font by name."""
    return {f for f in signs if coded[f] >= CODED_SHARE * total[f] and not figurine_table(f)
            and not is_diagram_font(f)}


def chessbase_fonts(spans) -> set[str]:
    """Fonts of ``spans`` ((font, text) pairs, in reading order) that set ChessBase's figurines and signs."""
    total, coded, signs, after_move = _sign_counts(spans)
    candidates = _sign_candidates(total, coded, signs)
    found = {f for f in candidates if after_move[f] >= MIN_SIGNS}
    # A converted book cuts SemFig into a Type3 font per chapter or page, often with one or two signs each
    # ("Ndf6„"; the key to the symbols, where no move comes before): their signs are counted together.
    type3 = {f for f in candidates if f.startswith("Type3")}
    if sum(after_move[f] for f in type3) >= MIN_SIGNS:
        found |= type3
    return found


def _letter_pieces(font: str, key: str, text: str) -> str:
    """``text`` with the pieces that New in Chess's and the Habs fonts set in letters as figurines."""
    if key.startswith("nic") and not is_diagram_font(font):
        text = _NIC_PIECE.sub(lambda m: NIC_PIECES[m.group()], text)
    if figurine_table(font) is HABS:
        text = _HABS_PIECE.sub(lambda m: "".join(HABS_PIECES[c] for c in m.group()), text)
    return text


def _decode_table(font: str, key: str, text: str, figurines, chessbase) -> dict | None:
    """The table ``text`` in ``font`` is read with (see ``decode``), or None."""
    return (figurine_table(font) or (CHESSBASE if font in chessbase and _CODED.match(text) else None)
            or (FIGURINE if font in figurines else None)
            or next((t for part, t in _TEXT_FONT_TABLES if key.startswith(part)), None))


def _read_with(table: dict, text: str) -> str:
    """``text`` read with ``table``; in SkakNew's, a file letter before a rank stays a square."""
    out = []
    for i, c in enumerate(text):
        square = table is SKAKNEW and "a" <= c <= "h" and _SQUARE_AFTER.match(text, i + 1)
        out.append(c if square else table.get(c, c))
    return "".join(out)


def decode(font: str, text: str, figurines=(), chessbase=()) -> str:
    """The text of a span as it reads on the page: figurines and evaluation signs as Unicode.

    ``figurines`` are fonts known to be figurine fonts although their name does not say so; ``chessbase`` are fonts
    known to set ChessBase's codes (``chessbase_fonts``), of which only the spans made of codes are read."""
    key = _key(font)
    text = _letter_pieces(font, key, text)
    table = _decode_table(font, key, text, figurines, chessbase)
    return _read_with(table, text) if table else text


def decode_span(span: dict, figurines=(), chessbase=()) -> dict:
    text = decode(span["font"], span["text"], figurines, chessbase)
    return span if text == span["text"] else {**span, "text": text}


# Chess Merida as Eksmo sets it in the text of its Russian books (Kalinichenko's "Bobby Fischer", 2014): the
# board font's own pieces in low codes, read from the printed glyphs, and the rook in the code of the space, so
# "17.♘e1 ♖ae8" comes out "17. \x02e1  ae8". The same font draws the book's diagrams in other codes, and in
# another Merida "!" is a corner of the board: only a span of nothing but these codes, on a line of text in
# another font, is read this way.
MERIDA_INLINE = {"\x02": "♘", "\x03": "♗", "\x04": "♕", "!": "♔", " ": "♖"}
_MERIDA_INLINE_SPAN = re.compile(r"^[\x02\x03\x04! ]+$")
# Board fonts that a book also sets in its text, for the pieces of the moves, read from the printed glyphs. Their
# letters went out as they came: the queen, rook and bishop of the ISChess books were "I", "G" and "E" ("1.Ixa7+!",
# "2.Ga2+") in every language, and the black pieces of DiagramTTFritz, which are small letters, made no move for the
# model, which dropped them ("135. Rd8 rd8 Rd8" came out "135. Td8 Td8").
# - ISChess (Russian publishers, 2026): its own letters, one colour.
# - Chess Alpha in Shereshevsky's Persian "Studying the Chess Classics": small letters, "h" the knight.
# - DiagramTTFritz (ChessBase): "L" the bishop; capitals are White's pieces, small letters Black's.
INLINE_PIECES = {
    "ischess": dict(zip("KIGEC", "♔♕♖♗♘")),
    "chessalpha": dict(zip("kqrbh", "♔♕♖♗♘")),
    "diagramttfritz": dict(zip("KQRLNPkqrlnp", "♔♕♖♗♘♙♚♛♜♝♞♟")),
}
# The same fonts draw the boards: a letter is a piece of a move only right before a square set in a text font (its file
# may be typed in Cyrillic: "K" and "е3").
_SQUARE_NEXT = re.compile(r"[a-hасе]?[1-8]?[x:×х]?[a-hасе][1-8]")


def _inline_piece(span: dict, after: dict | None) -> str | None:
    """The piece a span of a board font sets in a move of the text, its spaces kept; None for anything else."""
    table = INLINE_PIECES.get(_key(span["font"]))
    text = span["text"]
    if (table is None or text.strip() not in table or text[-1:].isspace() or after is None
            or is_diagram_font(after["font"]) or not _SQUARE_NEXT.match(after["text"])):
        return None
    return text.replace(text.strip(), table[text.strip()])


# Russian books type some squares with the Cyrillic letters that look like a, c and e ("1. е4 с5 21. а3"): one
# move in twenty in the Fischer book. Next to a rank and outside a word they are the file letters.
_CYRILLIC_FILES = str.maketrans("асех", "acex")  # and х, the Cyrillic kha, for the x of a capture ("♘хе7")
_CYRILLIC_SQUARE = re.compile(r"(?<![^\W\d_])((?:Кр|[♔-♟KQRBNФЛСКЦДТО])?[a-hасе]?[x×:х]?[a-hасе][1-8])(?!\w)")
# A pawn's capture named by its two files ("bа", "dс"): one of them Latin, the files side by side.
_CYRILLIC_PAWN_CAPTURE = re.compile(r"(?<![^\W\d_])([a-hасе])([a-hасе])(?![^\W\d_])")


def _pawn_capture(m) -> str:
    a, b = (c.translate(_CYRILLIC_FILES) for c in m.groups())
    one_latin = (m.group(1) == a) != (m.group(2) == b)
    return a + b if one_latin and abs(ord(a) - ord(b)) == 1 else m.group()


# The same in an opening's ECO code: "Испанская партия (С87)", "(Е86)".
_CYRILLIC_ECO = re.compile(r"\(([АВСЕ])(\d{2})\)")
_CYRILLIC_VOLUMES = str.maketrans("АВСЕ", "ABCE")


def latin_squares(text: str) -> str:
    """``text`` with the squares and ECO codes typed in Cyrillic look-alike letters written in Latin ones ("е4" ->
    "e4", "(С87)" -> "(C87)")."""
    text = _CYRILLIC_SQUARE.sub(lambda m: m.group(1).translate(_CYRILLIC_FILES), text)
    text = _CYRILLIC_PAWN_CAPTURE.sub(_pawn_capture, text)
    return _CYRILLIC_ECO.sub(lambda m: f"({m.group(1).translate(_CYRILLIC_VOLUMES)}{m.group(2)})", text)


def decode_line(spans: list[dict], figurines=(), chessbase=()) -> list[dict]:
    """The spans of one line, decoded (``decode_span``), with Chess Merida's figurines read where it sets them in
    the text (``MERIDA_INLINE``), the pieces other board fonts set there (``INLINE_PIECES``) and the squares typed
    in Cyrillic letters in Latin ones."""
    spans = [decode_span(s, figurines, chessbase) for s in spans]
    text_fonts = {s["font"] for s in spans if not is_diagram_font(s["font"]) and s["text"].strip()}
    return [_in_line(s, after, text_fonts) for s, after in zip(spans, [*spans[1:], None])]


def _in_line(s: dict, after: dict | None, text_fonts: set[str]) -> dict:
    """A decoded span of a line (``decode_line``) as it reads there: ``after`` is the span that follows it, and
    ``text_fonts`` the line's fonts that are no diagram fonts."""
    piece = _inline_piece(s, after)
    if piece:
        return {**s, "text": piece}
    if (text_fonts and "merida" in _key(s["font"]) and is_diagram_font(s["font"])
            and _MERIDA_INLINE_SPAN.match(s["text"])):
        return {**s, "text": "".join(MERIDA_INLINE[c] for c in s["text"])}
    if not is_diagram_font(s["font"]):
        text = latin_squares(s["text"])
        if text != s["text"]:
            return {**s, "text": text}
    return s


# The coordinates printed along a diagram's edge: "a b c d e f g h", "8 7 6 5 4 3 2 1", or a piece of them.
BOARD_AXIS = re.compile(r"^(?:[a-h](?:\s+[a-h])*|[1-8](?:\s+[1-8])*)$")


def looks_like_board(text: str) -> bool:
    """Diagram-font text: rows of eight squares ("t+v+lV*T", "IiI_.iIi"), and no words."""
    rows = text.split()
    return bool(rows) and sum(len(r) in (8, 9, 10) for r in rows) >= 0.6 * len(rows)


def ocr_layer(fonts, producer: str) -> str | None:
    """Why the PDF's text looks like a factory OCR layer, or None."""
    for font in fonts:
        key = _key(font)
        if key in OCR_FONTS or _CLEARSCAN.match(key):
            return f"font {font}"
    low = (producer or "").lower()
    return next((f"producer {p}" for p in OCR_PRODUCERS if p in low), None)
