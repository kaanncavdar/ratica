import pytest

from ratica import notation
from ratica.notation import is_notation_only, leading, spans
from ratica.protect import is_intact, protect


def kept(text):
    return [text[a:b] for a, b in spans(text)]


@pytest.mark.parametrize("text, expected", [
    # a game line is one span; moves mentioned in prose are protected too
    ("After 1.e4 e5 2.Nf3 Nc6 3.Bb5 White threatens Rc1 and Kh3.", ["1.e4 e5 2.Nf3 Nc6 3.Bb5", "Rc1", "Kh3"]),
    # black move numbers in every form, glued signs, castling with O and 0, dashes
    ("Black should play 14...Qxd4+! here, not O-O-O?!", ["14...Qxd4+!", "O-O-O?!"]),
    ("12. ... Qd5 13.Nxc5 Qxc5 14.0–0–0 Kb8 1–0", ["12. ... Qd5 13.Nxc5 Qxc5 14.0–0–0 Kb8 1–0"]),
    ("16.dxe5 0-0-0 17.Nc7", ["16.dxe5 0-0-0 17.Nc7"]),
    ("12…Nd7 13 ...Nf6", ["12…Nd7 13 ...Nf6"]),
    # numbers without a dot (Batsford, Nunn)
    ("19 ♘xd4!? cxd4 20 b3 also came into consideration.", ["19 ♘xd4!? cxd4 20 b3"]),
    ("There is now the threat of 22 ♕b7, winning a pawn.", ["22 ♕b7"]),
    # squares, pawn captures, promotion
    ("The pawn on e4 is strong; exd5 opens the c-file. Then a4 and h8=Q+.", ["e4", "exd5", "a4", "h8=Q+"]),
    ("e8Q e8(N) e8/R", ["e8Q e8(N) e8/R"]),
    # figurines, evaluation signs and a whole variation in parentheses
    ("axb5 27.♘d4 ♗c8 28.♖a8⩲) 27.♘d4 and (21.♘xh6+ ♔h8 22.♘f7+ ♔g8∆) wins",
     ["axb5 27.♘d4 ♗c8 28.♖a8⩲", "27.♘d4", "(21.♘xh6+ ♔h8 22.♘f7+ ♔g8∆)"]),
    # old notation: colon captures, descriptive moves, long algebraic
    ("1. Bc5+ K:a6 (if Kc6, then 2. a7 Kb7 3. Kc7 and Draw)", ["1. Bc5+ K:a6", "Kc6", "2. a7 Kb7 3. Kc7"]),
    ("P-K4 PxP N-KB3 is the old way", ["P-K4 PxP N-KB3"]),
    # old English books: Kt for the knight, also in squares, and check as "ch", "dis ch"
    ("3 B-Kt5 P-QR3 and 23 KtxKt is check", ["3 B-Kt5 P-QR3", "23 KtxKt"]),
    ("if 13 BxKt ch QxB 14 R-Q1 the pawn falls", ["13 BxKt ch QxB 14 R-Q1"]),
    ("Then 22 R-Q1 dis ch wins; 15 P-B4! is strong", ["22 R-Q1 dis ch", "15 P-B4!"]),
    ("Kt-KB3 and Q/Kt3-Kt5", ["Kt-KB3", "Q/Kt3-Kt5"]),
    ("33 KR-K1 QxNP 34 RP x P", ["33 KR-K1 QxNP 34 RP x P"]),
    # old German books as OCR reads them: the knight as "s", captures spaced out
    ("1 d4 sf6 2. c4 e6 3. sbc3, Lb4", ["1 d4 sf6 2. c4 e6 3. sbc3", "Lb4"]),
    ("Nach 14 L : f6 D : e4 15 d : e5", ["14 L : f6 D : e4 15 d : e5"]),
    # as OCR reads a scanned book: the hyphen lost or read as a dot, an "l" or a space
    ("22 PQR3 BB4 then 33 K.Q2 KlB4 and 49 B K5, N.K1 ch", ["22 PQR3 BB4", "33 K.Q2 KlB4", "49 B K5", "N.K1 ch"]),
    ("1. e2 – e4 e7-e5 2.Ng1-f3 Nb8—c6", ["1. e2 – e4 e7-e5 2.Ng1-f3 Nb8—c6"]),
    ("Nxe5 B:e5 B×e5", ["Nxe5 B:e5 B×e5"]),
    # evaluations on their own, check and novelty forms
    ("White is +- here, or ±, or +/=.", ["+-", "±", "+/="]),
    ("18.Rxe4+- and wins", ["18.Rxe4+-"]),
    ("35.Qe1+-+", ["35.Qe1+-+"]),
    ("12.Nf3N Nbd7", ["12.Nf3N Nbd7"]),
    # the novelty after a sign, glued or after a space, never the knight of the next descriptive move
    ("9...Ba6!N was new, and so was c4! N here; 12.Nf3!?N and 14...Qb6 N", ["9...Ba6!N", "c4! N", "12.Nf3!?N",
                                                                         "14...Qb6 N"]),
    ("0-0N is new", ["0-0N"]),
    # the long dash of old books, and the words of one letter it may stand between
    ("After 9.0—0 O—O—O 10.d4 he plays 0—0—0! at once", ["9.0—0 O—O—O 10.d4", "0—0—0!"]),
    ("então—o rei, não—o peão", []),
    # the long descriptive form of old English books: "to", "takes", a dash with spaces, dotted men, "sq"
    ("53 K to Kt 6 and R to Q sq, ch wins", ["53 K to Kt 6", "R to Q sq, ch"]),
    ("Kt — Q 4 or Kt—B 5, then Q—Q 3", ["Kt — Q 4", "Kt—B 5", "Q—Q 3"]),
    ("read B. to K. B. square, then P to K B fourth", ["B. to K. B. square", "P to K B fourth"]),
    ("Kt to K B 3 12 B to Q Kt 5 and B takes B, P takes B", ["Kt to K B 3 12 B to Q Kt 5", "B takes B", "P takes B"]),
    ("12.Qh5† Ke7", ["12.Qh5† Ke7"]),
    # piece letters of other languages, piece placement, the diagram mark
    ("1.Cf3 Cf6 2.Tb1 Dxd4", ["1.Cf3 Cf6 2.Tb1 Dxd4"]),
    ("1.Sf3 Gb4 2.Wxe1 Hd5 3.Je5 Vd8 4.Şg2", ["1.Sf3 Gb4 2.Wxe1 Hd5 3.Je5 Vd8 4.Şg2"]),  # pl, cs, tr
    ("White: W♔d1, W♖h2", ["W♔d1", "W♖h2"]),
    ("See the position (D) now.", ["(D)"]),
])
def test_notation_spans(text, expected):
    assert kept(text) == expected


@pytest.mark.parametrize("text", [
    "A good move. Really! Yes? It's 1985, chapter 12. The B team and Mr Nf.",
    "a score of 2.5-1.5 and 3.0 points",
    "Version 2.0 of the g16 engine",
    "The index of items",
    "He won 2 games and drew 3 in 1985.",
    "Pawn takes Kt in the end. Check (ch.) is rare, and so is a chance.",
    "as casas e o peão: 1",  # the article or "e" before a colon is no pawn
    "Then N to the center; it goes to Q 3 and wins; P to Q",  # "to" needs a man before it and a square after it
    "Kasparov—Karpov 1985, Nimzowitsch—Alekhine, A — B",
])
def test_prose_is_left_alone(text):
    assert kept(text) == []


def test_a_line_break_ends_a_move():
    assert kept("O rei vai para e4:\na1 é a casa") == ["e4", "a1"]  # two squares, not the capture e4:a1
    assert kept("Ke4:\na1") == ["Ke4", "a1"]


def test_question_mark_after_a_move_stays_with_it():
    assert kept("What about 23.Rxf7?") == ["23.Rxf7?"]


@pytest.mark.parametrize("text, only", [
    ("23.axb3 Bc8!?", True),
    ("(21.♘xh6+ ♔h8 22.♘f7+ ♔g8∆)", True),
    ("14.h4!? is the move", False),
    ("p0", False),  # no notation at all
    ("", False),
])
def test_notation_only(text, only):
    assert is_notation_only(text) is only


def test_protect_wraps_notation_and_checks_it():
    tagged, kept_spans = protect("After 1.e4 e5 2.Nf3 the knight on f3 is strong.")
    assert tagged == "After <keep>1.e4 e5 2.Nf3</keep> the knight on <keep>f3</keep> is strong."
    assert kept_spans == ["1.e4 e5 2.Nf3", "f3"]
    assert is_intact("Depois de 1.e4 e5 2.Nf3 o cavalo em f3 é forte.", kept_spans)
    assert not is_intact("Depois de 1.e4 e5 2.Cf3 o cavalo em f3 é forte.", kept_spans)


@pytest.mark.parametrize("text, rest", [
    ("23.♗b4! ♗xb4 24.axb4 One weakness on c6 may not be enough.", "One weakness on c6 may not be enough."),
    ("  14.h4!? is the move", "is the move"),
    ("The move 14.h4!? is good", None),
    ("23.axb3 Bc8!?", None),  # nothing follows: handled as notation only
    ("31...♕c7. After 32.f4 White has problems.", "After 32.f4 White has problems."),
    ("31...♕c7Then", None),
])
def test_leading_notation(text, rest):
    cut = leading(text)
    assert (text[cut:] if cut else None) == rest


@pytest.mark.parametrize("text, style, expected", [
    ("1.e4 e5 2.Nf3 Nc6 3.Bb5 a6 4.O-O Be7 5.Re1 b5", "letters", "1.e4 e5 2.Cf3 Cc6 3.Bb5 a6 4.O-O Be7 5.Te1 b5"),
    ("23.♗b4! ♗xb4 24.Kh1 Qxd8+", "letters", "23.Bb4! Bxb4 24.Rh1 Dxd8+"),
    ("1.e4 e5 2.Nf3 Kh1 Qxd8+", "figurine", "1.e4 e5 2.♘f3 ♔h1 ♕xd8+"),
    ("e8=Q e8Q exd8(N) f1/R", "letters", "e8=D e8D exd8(C) f1/T"),  # promotions
    ("Nf3N", "letters", "Cf3N"),  # the novelty mark stays
    ("P-K4 N-KB3", "letters", "P-K4 N-KB3"),  # descriptive notation stays
    ("as brancas jogam Nf3 e o cavalo em f3. 1-0", "letters", "as brancas jogam Cf3 e o cavalo em f3. 1-0"),
    ("2.Nf3 Nc6", "original", "2.Nf3 Nc6"),
    ("12.0—0—0 Nf3", "letters", "12.0—0—0 Cf3"),
    ("12.0-0 Nf3", "letters", "12.0-0 Cf3"),  # castling written with zeros has no piece
    ("0-0N 12...0-0 Nf3 9...Nf6!N", "letters", "0-0N 12...0-0 Cf3 9...Cf6!N"),  # the novelty after castling stays
])
def test_localise(text, style, expected):
    assert notation.localise(text, style, "en", "pt") == expected


def test_the_source_language_says_what_a_letter_means():
    assert notation.localise("1.e4 e5 2.Cf3 Rh1", "figurine", "pt", "en") == "1.e4 e5 2.♘f3 ♔h1"
    assert notation.localise("2.Cf3 Rh1", "letters", "pt", "en") == "2.Nf3 Kh1"


def test_unknown_target_letters_leave_the_text():
    assert notation.localise("2.Nf3", "letters", "en", "zh") == "2.Nf3"


def test_localise_all_covers_notation_only_blocks():
    out = notation.localise_all({"b0": "23.axb3 Bc8!?", "b1": "O cavalo vai a Nf3."}, "letters", "en", "pt")
    assert out == {"b0": "23.axb3 Bc8!?", "b1": "O cavalo vai a Cf3."}


@pytest.mark.parametrize("text, expected, rest", [
    ("a) 7...♕c7 8.exd6 exd6 17.♖ae1 and White got the upper hand.", ["a) 7...♕c7 8.exd6 exd6 17.♖ae1"],
     "and White got the upper hand."),
    ("b2) The knight goes to d5.", ["b2)", "d5"], "The knight goes to d5."),
    ("A) 1.e4 e5", ["A) 1.e4 e5"], None),
    ("The a) line is better.", [], None),  # a label opens the text
    # labels that number a branch of a branch ("1a)", "2c11)", "3a2)"): the model dropped them
    ("1a) 14.De2 Bg4 15.h3 and White is better.", ["1a) 14.De2 Bg4 15.h3"], "and White is better."),
    ("2c11) The knight goes to d5.", ["2c11)", "d5"], "The knight goes to d5."),
    ("3a2) 9...Nf6 10.Bb5+", ["3a2) 9...Nf6 10.Bb5+"], None),
])
def test_the_label_of_a_variation_stays_with_it(text, expected, rest):
    """Models write "a)" as a word of their language ("a)" → "e)" in Portuguese): the label is kept."""
    assert [text[a:b] for a, b in spans(text)] == expected
    cut = leading(text)
    assert (text[cut:] if cut else None) == rest


@pytest.mark.parametrize("text, expected, rest", [
    # the clock time a player had left, after each move ("[4]", "[4:21]", "[1:02:13]"): the model dropped it
    ("46.Qd7+ [4] Kh6 [8] 47.Qh3+ [6] The threefold repetition is a draw.",
     ["46.Qd7+ [4] Kh6 [8] 47.Qh3+ [6]"], "The threefold repetition is a draw."),
    ("30.Qc4 [4:21] Crushing. 30...e5 [1:59] 31.Bxe5 [1:02:13]",
     ["30.Qc4 [4:21]", "30...e5 [1:59] 31.Bxe5 [1:02:13]"], "Crushing. 30...e5 [1:59] 31.Bxe5 [1:02:13]"),
    # a number in brackets away from a move is a reference, not a clock
    ("See the notes [12] and [3:4].", [], None),
])
def test_the_clock_time_stays_with_its_move(text, expected, rest):
    """Books of a match give the time each player had left after a move; the model dropped it."""
    assert kept(text) == expected
    cut = leading(text)
    assert (text[cut:] if cut else None) == rest


@pytest.mark.parametrize("text, expected", [
    # a Black move named without its number keeps its dots: the model dropped them when they were left out
    ("Threatening ...f6-f5 and then ...Rb1†.", ["...f6-f5", "...Rb1†"]),
    ("Black waits with …Qc7, or plays ...0-0.", ["…Qc7", "...0-0"]),
    ("(...Nc8) was also possible", ["(...Nc8)"]),
    ("after 12.Nf3 ...Nd7 13.Bd3", ["12.Nf3 ...Nd7 13.Bd3"]),
    # dots that belong to a word, a move number or a space before the move are not a Black move's
    ("and so on...Nf3", ["Nf3"]),
    ("12...Nd7 13 ...Nf6", ["12...Nd7 13 ...Nf6"]),
    ("He hesitated... Nf3 came later", ["Nf3"]),
])
def test_a_black_move_keeps_its_dots(text, expected):
    assert kept(text) == expected


def test_the_dots_are_part_of_the_move():
    assert [(k, t) for k, a, b in notation.tokens("allowing ...Be1!") for t in ["allowing ...Be1!"[a:b]]] == [
        ("move", "...Be1!")]
    tagged, spans_kept = protect("Threatening ...f6-f5.")
    assert spans_kept == ["...f6-f5"] and "<keep>...f6-f5</keep>" in tagged
    assert notation.localise("then ...Rb1 and ...Nc8", "letters", "en", "pt") == "then ...Tb1 and ...Cc8"


@pytest.mark.parametrize("text, source, expected", [
    ("Крe2 и Фd4, затем Лxf7", "ru", "Ke2 и Qd4, затем Rxf7"),
    ("Сg5 Кf3 e8Ф", "ru", "Bg5 Nf3 e8Q"),
    ("Тad1", "uk", "Rad1"),
    ("Цe2 Дd4 Тf7 Оg5 Кf3", "bg", "Ke2 Qd4 Rf7 Bg5 Nf3"),
    ("Lg5 Sf3 Dd4 Td1", "sv", "Bg5 Nf3 Qd4 Rd1"),
    ("Mf3 Gg5 Bd1", "id", "Qf3 Bg5 Rd1"),
])
def test_the_letters_of_other_languages_are_pieces(text, source, expected):
    assert notation.localise(text, "letters", source, "en") == expected


def test_a_russian_reader_gets_russian_letters():
    assert notation.localise("Kf1 Nf3", "letters", "en", "ru") == "Крf1 Кf3"
    assert kept("После Крe2 ферзь на d4") == ["Крe2", "d4"]


@pytest.mark.parametrize("text, only", [
    ("12.Cd5 y 13.Cf3", False), ("12.Nd5 o 13.Nf3", False), ("12.Nd5 e 13.Nf3", False),
    ("23.axb3 Bc8!?", True), ("12.Nd5 13.Nf3", True)])
def test_two_moves_joined_by_a_word_of_one_letter_are_translated(text, only):
    from ratica.notation import is_notation_only
    assert is_notation_only(text) is only


@pytest.mark.parametrize("text, expected", [
    # the numbered labels of a repertoire book: 331 of 2382 came back without them
    ("B2.2) 16...dxe4 17.♘c5 is rather complicated.", ["B2.2) 16...dxe4 17.♘c5"]),
    ("A1.2.1) In case of 18.Nc2 all is well.", ["A1.2.1)", "18.Nc2"]),
    ("4.1) 4.♘f3 e5 and not that.", ["4.1) 4.♘f3 e5"]),
    ("It scored 2.5) at most.", []),
])
def test_the_dotted_label_of_a_variation_is_kept(text, expected):
    assert kept(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("While 13.♘e1!?⩲ is no weaker, 6.♗b5+!+– wins.", ["13.♘e1!?⩲", "6.♗b5+!+–"]),
    ("Here 15.0-0-0?! b5!↑ is strong.", ["15.0-0-0?! b5!↑"]),
    ("Was it 13.Ne1!? Yes.", ["13.Ne1!?"]),
])
def test_the_evaluation_after_a_mark_is_kept(text, expected):
    assert kept(text) == expected
