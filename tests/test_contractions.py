import pytest

from ratica.contractions import contract, contract_all


@pytest.mark.parametrize("text, expected", [
    ("O melhor lance de as brancas, agora.", "O melhor lance das brancas, agora."),
    ("21.♘xa8 dá a as brancas uma vantagem", "21.♘xa8 dá às brancas uma vantagem"),
    ("A construção de as brancas é típica", "A construção das brancas é típica"),
    ("o rei em o centro e a torre por a coluna", "o rei no centro e a torre pela coluna"),
    ("De os dois lances, o primeiro", "Dos dois lances, o primeiro"),
    ("às brancas a as pretas de as torres", "às brancas às pretas das torres"),
    ("é a vez de as brancas.", "é a vez das brancas."),
    ("O ATAQUE DE AS BRANCAS", "O ATAQUE DAS BRANCAS"),
    ("A as brancas resta esperar", "Às brancas resta esperar"),
])
def test_preposition_and_article_are_joined(text, expected):
    assert contract(text, "pt") == expected


@pytest.mark.parametrize("text", [
    "a necessidade de as brancas moverem seu bispo",  # the subject of an infinitive
    "no caso de as brancas jogarem ♗c1-h6",
    "antes de o rei escapar",
    "a ideia de o capturar",  # a pronoun and its infinitive
    "o peão de a e o de b",  # the a-pawn
    "a casa de a4 e de b5",
    "Shirov,A as pretas abandonaram",  # a player's initial, not the preposition "a"
    "Kotov,A o melhor lance",
    "(Karpov.A as brancas)",
    "com o peão a as brancas ganham",  # the a-pawn, the a-file, line a
    "na coluna a as torres dominam",
    "Coluna a as torres dominam",
    "na variante a o rei escapa",
])
def test_what_the_grammar_keeps_apart_stays(text):
    assert contract(text, "pt") == text


def test_a_noun_ending_in_r_is_no_infinitive():
    assert contract("a defesa de o lugar", "pt") == "a defesa do lugar"


def test_other_languages_are_left_alone():
    assert contract("de as", "es") == "de as"
    assert contract_all({"b1": "de as brancas"}, "en") == {"b1": "de as brancas"}
    assert contract_all({"b1": "de as brancas"}, "pt-BR") == {"b1": "das brancas"}


def test_spanish_opening_marks_go_outside_spanish():
    assert contract("7. Ra5! (¡oposição diagonal!) e ¿por quê?", "pt") == "7. Ra5! (oposição diagonal!) e por quê?"
    assert contract("¡Hola!", "en") == "Hola!"
    assert contract("¡Ganan las blancas!", "es") == "¡Ganan las blancas!"


@pytest.mark.parametrize("text, joined", [
    ("A força de as peças por toda parte.", "A força das peças por toda parte."),
    ("O valor de a posição superior das brancas.", "O valor da posição superior das brancas."),
    ("A ameaça de o peão maior que parece.", "A ameaça do peão maior que parece."),
])
def test_a_word_in_or_that_is_no_verb_does_not_stop_the_contraction(text, joined):
    """"por" and "superior" end like infinitives ("compor"), and kept the article apart as for one."""
    assert contract(text, "pt") == joined


@pytest.mark.parametrize("text", [
    "O peão passado de a avança.", "Os peões de a estão fracos.", "É hora de o pôr em jogo.",
    "a hora de a dama pôr pressão", "de as brancas compor", "Na opção A as pretas empatam"])
def test_the_a_file_and_the_verb_to_put_keep_the_pair_apart(text):
    assert contract(text, "pt") == text


@pytest.mark.parametrize("text, joined", [
    ("a opinião de o autor", "a opinião do autor"), ("a escolha de o computador", "a escolha do computador"),
    ("o plano de o defensor", "o plano do defensor"), ("os peões de a ala da dama", "os peões da ala da dama"),
    ("o valor de o melhor lance", "o valor do melhor lance"), ("a favor de o líder", "a favor do líder")])
def test_a_noun_in_or_is_no_verb(text, joined):
    assert contract(text, "pt") == joined
