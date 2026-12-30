"""Portuguese contractions the model leaves undone: "de as brancas" → "das brancas", "a as pretas" → "às pretas".

The small model writes the preposition and the article apart, mostly before the glossary's terms ("as brancas",
"as pretas"), even when the prompt asks it not to. They are joined here, after the translation, without the
model. Two cases stay apart, as the grammar wants:

* the article belongs to the subject of an infinitive: "a necessidade de as brancas moverem", "antes de o rei
  escapar";
* the article comes before a pronoun and its infinitive ("de o capturar"), or before something that is not a
  word ("peão de a", the a-pawn).

The opening marks of Spanish ("¡oposição diagonal!", "¿por quê?") are dropped too, in every language but Spanish:
the model keeps them from a Spanish book.
"""
import re

JOIN = {
    ("de", "o"): "do", ("de", "a"): "da", ("de", "os"): "dos", ("de", "as"): "das",
    ("em", "o"): "no", ("em", "a"): "na", ("em", "os"): "nos", ("em", "as"): "nas",
    ("por", "o"): "pelo", ("por", "a"): "pela", ("por", "os"): "pelos", ("por", "as"): "pelas",
    ("a", "o"): "ao", ("a", "a"): "à", ("a", "os"): "aos", ("a", "as"): "às",
}
# The word after the noun is looked at, not taken: it may start the next pair ("às brancas a as pretas").
# Right after a comma or a full stop, "A" is a player's initial ("Shirov,A as pretas"), not the preposition.
PAIR = re.compile(r"(?<![,.])\b(de|em|por|a)\s+(o|a|os|as)\s+([^\W\d_]{3,})\b(?=(?:\s+([^\W\d_]+))?)", re.I)
# Of the verbs in -or there is only "pôr" and what is made of it ("compor"): "autor", "defensor" are nouns.
INFINITIVE = re.compile(r"(?:ar|er|ir|p[oô]r|arem|erem|irem|porem|armos|ermos|irmos|pormos)$", re.I)
# The "a" of the a-file is no preposition: "o peão a as brancas ganham".
NAMED_A = re.compile(r"\b(?:colunas?|pe(?:ão|ões)(?: [^\W\d_]+d[oa]s?)?|variantes?|linha|plano|diagrama|grupo|opção|exemplo)\s+$",
                     re.I)
# Nor is it an article in "os peões de a estão fracos"; it is in "os peões de a ala da dama".
PAWN_OF = re.compile(r"\bpe(?:ão|ões)(?: [^\W\d_]+d[oa]s?)?\s+$", re.I)
OF_PAWNS = {"ala", "dama", "torre", "cadeia", "coluna", "estrutura"}
INVERTED = re.compile("[¡¿]")  # only Spanish opens an exclamation or a question
NOUNS_IN_R = {"lugar", "par", "mar", "bar", "colar", "ar", "vapor", "líder", "caráter", "mulher", "militar", "titular",
              "exemplar",  # nor are these: a preposition, and adjectives
              "por", "qualquer", "similar", "regular", "irregular", "singular", "espetacular", "particular",
              }  # words that look like infinitives


def _infinitive(word: str | None) -> bool:
    return bool(word and INFINITIVE.search(word) and word.lower() not in NOUNS_IN_R)


def _names_a_file(m: re.Match, prep: str, art: str, word: str) -> bool:
    """The "a" of the pair names a file, a line or an option, and is no article or preposition."""
    if prep == "a":
        return bool(NAMED_A.search(m.string, 0, m.start()))
    return (prep, art) == ("de", "a") and word not in OF_PAWNS and bool(PAWN_OF.search(m.string, 0, m.start()))


def _join(m: re.Match) -> str:
    prep, art, word, after = m.groups()
    # "de o capturar": a pronoun and its infinitive; "de as brancas moverem": the subject of an infinitive.
    if _infinitive(word) or _infinitive(after) or _names_a_file(m, prep.lower(), art.lower(), word.lower()):
        return m.group(0)
    joined = JOIN[(prep.lower(), art.lower())]
    if prep.isupper() and word.isupper():
        joined = joined.upper()
    elif prep[0].isupper():
        joined = joined[0].upper() + joined[1:]
    return f"{joined} {word}"


def contract(text: str, lang: str) -> str:
    """``text`` with the preposition and article joined where Portuguese joins them, and without Spanish
    opening marks outside Spanish."""
    lang = lang.lower()
    if not lang.startswith("es"):
        text = INVERTED.sub("", text)
    if not lang.startswith("pt"):
        return text
    return PAIR.sub(_join, text)


def contract_all(translations: dict[str, str], lang: str) -> dict[str, str]:
    return {block_id: contract(text, lang) for block_id, text in translations.items()}
