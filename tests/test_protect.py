from ratica.protect import book_players, is_intact, protect, same_spans, unprotect


def test_urls_are_kept():
    text, spans = protect("See https://docs.python.org/3/library/json.html for details.")
    assert text == "See <keep>https://docs.python.org/3/library/json.html</keep> for details."
    assert spans == ["https://docs.python.org/3/library/json.html"]


def test_function_calls_and_identifiers_are_kept():
    text, spans = protect("Call parse_config() or list.sort() on my_list.")
    assert spans == ["parse_config()", "list.sort()", "my_list"]
    assert "<keep>parse_config()</keep>" in text


def test_plain_words_are_not_kept():
    text, spans = protect("Hash tables map keys to values. Python is popular.")
    assert spans == []
    assert text == "Hash tables map keys to values. Python is popular."


def test_user_terms_are_kept():
    _, spans = protect("Linus Torvalds wrote Linux.", keep_terms=["Linus Torvalds"])
    assert spans == ["Linus Torvalds"]


def test_short_terms_match_whole_words_only():
    text, spans = protect("Set x to the next index.", keep_terms=["x"])
    assert text == "Set <keep>x</keep> to the next index."
    assert spans == ["x"]


def test_url_with_parentheses_is_one_span():
    _, spans = protect("Read https://en.wikipedia.org/wiki/Hash_(disambiguation) now.")
    assert spans == ["https://en.wikipedia.org/wiki/Hash_(disambiguation)"]


def test_trailing_sentence_punctuation_is_not_part_of_url():
    _, spans = protect("Visit https://example.com.")
    assert spans == ["https://example.com"]


def test_intact_when_every_span_survives():
    assert is_intact("Python'ın <keep>list.sort()</keep> metodu", ["list.sort()"])


def test_not_intact_when_a_span_is_changed():
    assert not is_intact("Python'ın liste.sırala() metodu", ["list.sort()"])


def test_unprotect_removes_tags():
    assert unprotect("Run <keep>git status</keep> now.") == "Run git status now."


def test_placeholders_round_trip():
    from ratica.protect import fill_placeholders, with_placeholders
    sent, spans = with_placeholders("Play 1.e4 e5 2.Nf3 and see parse_config().")
    assert sent == "Play <keep>X1</keep> and see <keep>X2</keep>."
    assert fill_placeholders("Jogue <keep>X1</keep> e veja <keep>X2</keep>.", spans) == \
        "Jogue <keep>1.e4 e5 2.Nf3</keep> e veja <keep>parse_config()</keep>."
    assert fill_placeholders("Jogue <keep>X1</keep> e veja.", spans) is None  # one lost
    assert fill_placeholders("<keep>X1</keep> <keep>X1</keep> <keep>X2</keep>", spans) is None  # one repeated


def test_the_longest_name_wins_and_names_stay_whole_words():
    text, spans = protect("Mark Dvoretsky and Dvoretsky's book; not Dvoretskyy.",
                          keep_terms=["Dvoretsky", "Mark Dvoretsky"])
    assert spans == ["Mark Dvoretsky", "Dvoretsky"]
    assert text.endswith("not Dvoretskyy.")


import pytest  # noqa: E402


@pytest.mark.parametrize("text, players", [
    # a surname that is also a word ("King", "White") was translated: "Rei, Daniel J", "As brancas, Ian"
    ("King, Daniel J (2475) - Mainka, Gregor (2305) [B85] Dortmund, 1987",
     "King, Daniel J (2475) - Mainka, Gregor (2305) [B85]"),
    ("White, Ian (2150) - Guy, David T (2055) [C54] Swansea, 2000", "White, Ian (2150) - Guy, David T (2055) [C54]"),
    ("Game #74: Piay Augusto, Diego (2240) - Devesa Raris, Victor Hugo [C21]",
     "Piay Augusto, Diego (2240) - Devesa Raris, Victor Hugo [C21]"),
    ("Anand,Viswanathan (2770) - Aronian,Levon (2830) [C88]", "Anand,Viswanathan (2770) - Aronian,Levon (2830) [C88]"),
    ("Game #6: Edwards, J (2550) – Mihalko ,J (2530) [B90]", "Edwards, J (2550) – Mihalko ,J (2530) [B90]"),
    ("Lasker, Emanuel - Mc Bride, CR [C30]", "Lasker, Emanuel - Mc Bride, CR [C30]"),
    ("Greco, Gioacchino - NN [C33]", "Greco, Gioacchino - NN [C33]"),
])
def test_the_players_of_a_game_header_are_kept(text, players):
    _, spans = protect(text)
    assert players in spans


@pytest.mark.parametrize("text", [
    "White - Black [B90] is how the database lists it.",  # no surname, given name
    "King, Daniel J played well - very well.",  # no opening code
])
def test_prose_is_no_game_header(text):
    _, spans = protect(text)
    assert not any("," in s for s in spans)


def _one_name_at_a_time(text, keep_terms):
    """The search as it was before the list became one pattern: a reference for the test below."""
    import re

    from ratica import notation
    from ratica.protect import CALL, SNAKE, URL, _trim_url

    found = [(m.start(), m.start() + len(_trim_url(m.group()))) for m in URL.finditer(text)]
    for pattern in (CALL, SNAKE):
        found += [(m.start(), m.end()) for m in pattern.finditer(text)]
    found += notation.spans(text)
    for term in keep_terms:
        found += [(m.start(), m.end()) for m in re.finditer(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text)]
    found.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    spans, end = [], -1
    for a, b in found:
        if a >= end:
            spans.append((a, b))
            end = b
    return spans


def test_a_long_list_of_names_matches_like_one_name_at_a_time():
    import random

    from ratica.protect import _find_spans

    rng = random.Random(7)
    words = ["Tal", "Tal Mikhail", "Mikhail", "Mikhail Tal", "e4", "Petrosian", "x", "Réti", "a.b", "C++", "(c)",
             "Jr.", "snake_case", "Nf3"]
    for _ in range(500):
        terms = rng.sample(words, rng.randint(1, len(words)))
        text = " ".join(rng.choice(words + ["and", "index", ",", "Talx", "1."]) for _ in range(14))
        assert _find_spans(text, terms) == _one_name_at_a_time(text, terms), (text, terms)


def test_two_thousand_names_are_quick():
    import time

    terms = [f"Player{i}" for i in range(2000)]
    start = time.perf_counter()
    for i in range(2000):
        protect(f"In game {i} Player{i} met Player{i + 1} in the final.", keep_terms=terms)
    assert time.perf_counter() - start < 5


def test_the_players_of_a_book_are_its_header_surnames_that_are_no_words():
    # Engqvist's headers are a block of their own: "Smyslov – Darga" came back "Smyslov – Dama", "Andersson – Partos"
    # "Andersson – Partidas", and the surnames in the prose too ("Darga's king")
    texts = ["Smyslov – Darga", "Interzonal, Amsterdam 1964", "Andersson – Partos", "Short – Fenton",
             "USSR – USA Match 1945", "Attack – Defence", "Black is short of time: the attack and the defence.",
             "King, Daniel J (2475) - Mainka, Gregor (2305) [B85] Dortmund, 1987", "Darga's king is weak."]
    players = book_players(texts)
    for name in ("Darga", "Partos", "Fenton", "Mainka", "Smyslov", "Andersson"):
        assert name in players
    for word in ("Short", "Attack", "Defence", "USSR", "USA", "Match", "King"):  # a word of the book, or no header
        assert word not in players
    assert "Short – Fenton" in players  # the header itself: its word surname comes back as it is too


def test_the_book_players_are_kept_in_the_prose():
    players = book_players(["Smyslov – Darga"])
    tagged, spans = protect("Darga's king was safe.", players)
    assert "Darga" in spans


def test_a_move_given_twice_must_come_back_twice():
    """"Nf3, and after ...Nf6 again Nf3": the model wrote the move once, and the check let it through."""
    _, spans = protect("White plays Nf3, and after Nf6 plays Nf3 again.")
    assert not is_intact("As brancas jogam Nf3 e, depois de Nf6, jogam de novo.", spans)
    assert is_intact("As brancas jogam Nf3 e, depois de Nf6, jogam Nf3 de novo.", spans)


def test_a_name_given_twice_may_come_back_once():
    """A name of the do-not-translate list said twice may come back once: "Tal won; he played well"."""
    _, spans = protect("Tal won because Tal played well.", ["Tal"])
    assert is_intact("Tal venceu porque jogou bem.", spans)


@pytest.mark.parametrize("text, kept", [
    ("Kortschnoi,V - Karpov,A Baguio 1978", ["Kortschnoi,V - Karpov,A"]),
    ("Bruzón, L - Short, N. Igualdad.", ["Bruzón, L - Short, N."]),
    ("P.Potapov (2489) – S.Golubov (2469) Moscú", ["P.Potapov (2489) – S.Golubov (2469)"]),
    ("Tb1 Cbd7 Igualdad. Leko, P - Piket, J", ["Tb1 Cbd7", "Leko, P - Piket, J"]),  # the sentence ends first
])
def test_the_players_of_a_game_line_without_its_code_are_kept(text, kept):
    """The model put a space after the comma or the dot of "Caruana,F" and "V. Kortschnoi", or took it away."""
    from ratica.protect import protect
    assert protect(text)[1] == kept


def test_a_sentence_with_a_dash_is_no_game_line():
    from ratica.protect import protect
    assert protect("White wins - Black is lost, A short game.")[1] == []


def test_a_move_inside_another_move_does_not_count_for_it():
    """"d5" was found in "exd5" and in "Nd5": a move the model dropped or changed passed as kept."""
    assert not is_intact("Depois de <keep>exd5</keep> as pretas jogam.", ["exd5", "d5"])
    assert not is_intact("O lance <keep>Nd5</keep> é bom.", ["d5"])
    assert is_intact("Depois de <keep>exd5</keep> vem <keep>d5</keep>.", ["d5", "exd5"])
    assert is_intact("Kasparovs Zug", ["Kasparov"])  # a name takes the endings of its language
    assert is_intact("Kasparova und Kasparov", ["Kasparov", "Kasparova"])
    assert is_intact("o lance♘f3, e Nf3+e o rei", ["♘f3", "Nf3+"])  # glued to a word, but not part of it


def test_a_correction_that_rewrites_a_kept_name_is_seen():
    assert not same_spans("Prag ganha.", "Praga ganha.", ["Prag"])
    assert same_spans("Prag em Praga joga.", "Prag em Praga jogou.", ["Prag"])


def test_a_name_is_kept_with_either_apostrophe():
    for name in ("O'Kelly", "O’Kelly"):
        assert protect("Then O'Kelly and O’Kelly play.", [name])[1] == ["O'Kelly", "O’Kelly"]


@pytest.mark.parametrize("pair", [
    "Averbakh,Y-Korchnoi,V", "Rodriguez,W (2485)-Kramnik,V (2710)", "Jaeger,G–Bonus,C", "Gligoric, S-Larsen, B",
])
def test_players_joined_by_a_bare_hyphen_are_kept(pair):
    """"Averbakh,Korchnoi,V" and "Rodriguez, as brancas (2485)-Kramnik, as pretas" came back."""
    assert pair in protect(f"Black resigned. 0-1 {pair} Erevan 1965.")[1]


def test_a_surname_with_a_hyphen_is_one_player():
    assert protect("Won by Vachier-Lagrave, M in 2015.")[1] == []
