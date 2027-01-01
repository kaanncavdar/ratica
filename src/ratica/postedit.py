"""Fixed corrections made to every translation, after the model: the forms the review of some 200 books put
back each time ("peão de e" → "peão e", "casas brancas" → "casas claras", "renunciaram" → "abandonaram").

The rules are ``assets/postedit/<target>.csv`` (``wrong,right``), the same automatic rules the PGN Tradutor
applies to the pairs, so the book, its PDF and EPUB and its pairs all get them. They match as the PGN Tradutor's
do:

- a rule written in lower case matches any case, and the replacement takes the case of what it replaced
  ("Peão de e" → "Peão e"); a rule with a capital matches only as written;
- a rule never matches part of a word;
- ``@casa@`` stands for any of the 64 squares;
- the longest rule goes first, and what a rule wrote is not touched by the rules after it: a rule that writes what it
  found keeps it from the shorter ones ("desistiram de" is not "abandonaram de").

A translation whose moves would change is left as it was: a rule fixes words, never notation.
"""
import csv
import re
from functools import lru_cache
from pathlib import Path

from .notation import tokens

POSTEDIT_DIR = Path(__file__).parent / "assets" / "postedit"
SQUARE = "@casa@"
SQUARES = tuple(f + r for f in "abcdefgh" for r in "12345678")

# The number of a game or problem: "Partida No. 5", "N. 12", "Partida Não. 3", "#7" → "nº 5" (Brazilian form). After
# the end of a sentence "Não." is an answer ("14...d5? Não. 15.Cxd5").
_NUMBER = re.compile(r"(?<![\w#])(?:N[oº]\.|[Nn]\.|(?<=[a-zí] )Não\.|n\.º|nº\.)\s?(?=\d)")
_OPENS = re.compile(r"(?:^|[.!?)]\s+)$")  # a sentence starts here: "Nº", else "nº"
# "the d1- and f1-squares", "the c- and d-files": the model copies the hanging hyphens. Only in a list of squares or
# files: "the plan ...Kh8-...Rg8" keeps its own.
_SQUARE_LIST = re.compile(r"(?<![^\s(“\"])[a-h][1-8]?-?(?:(?:, (?:e |ou )?| e | ou | nem )[a-h][1-8]?-?)+"
                          r"(?=[\s,.;:)”\"]|$)(?: (?=[,.;:)]))?")
_GAME_HASH = re.compile(r"\b(Partida|Problema|Exercício|Diagrama|Estudo)\s?#\s?(?=\d)")


@lru_cache(maxsize=None)
def rules(target: str) -> tuple[tuple[str, str], ...]:
    """The rules for ``target``, ``@casa@`` spelled out, longest first (file order between equals)."""
    path = POSTEDIT_DIR / f"{target}.csv"
    if not path.exists():
        return ()
    out = []
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            wrong, right = r["wrong"], r["right"]
            if not wrong:
                continue
            if SQUARE in wrong:
                out += [(wrong.replace(SQUARE, s), right.replace(SQUARE, s)) for s in SQUARES]
            else:
                out.append((wrong, right))
    order = sorted(range(len(out)), key=lambda i: (-len(out[i][0]), i))
    return tuple(out[i] for i in order)


def _word(c: str) -> bool:
    return c.isalnum() or c == "_"


@lru_cache(maxsize=None)
def _pattern(wrong: str) -> re.Pattern:
    return re.compile(re.escape(wrong), re.IGNORECASE if wrong == wrong.lower() else 0)


def _matches(text: str, wrong: str) -> list[tuple[int, int]]:
    if (wrong if wrong != wrong.lower() else wrong.lower()) not in (text if wrong != wrong.lower() else text.lower()):
        return []
    out, pos, pattern = [], 0, _pattern(wrong)
    while (m := pattern.search(text, pos)) is not None:
        a, b = m.span()
        if _inside_word(text, wrong, a, b):
            pos = a + 1  # inside a word: look again just after its start
            continue
        out.append((a, b))
        pos = b if b > a else a + 1
    return out


def _inside_word(text: str, wrong: str, a: int, b: int) -> bool:
    """The match ``a:b`` of ``wrong`` in ``text`` goes on into a word there, before it or after it."""
    return ((_word(wrong[0]) and a > 0 and _word(text[a - 1]))
            or (_word(wrong[-1]) and b < len(text) and _word(text[b])))


def _cased(found: str, right: str) -> str:
    letters = [c for c in found if c.isalpha()]
    if letters and all(c.isupper() for c in letters):
        return right.upper()
    if letters and letters[0].isupper():
        return right[:1].upper() + right[1:]
    return right


def _apply(text: str, table) -> str:
    segments = [(text, False)]  # (piece, written by a rule)
    for wrong, right in table:
        updated = []
        for piece, done in segments:
            updated += _rewritten(piece, done, wrong, right)
        segments = updated
    return "".join(piece for piece, _ in segments)


def _rewritten(piece: str, done: bool, wrong: str, right: str) -> list[tuple[str, bool]]:
    """``piece`` (``done``: written by a rule) cut where ``wrong`` stands in it, each ``wrong`` made ``right``."""
    found = [] if done or not piece else _matches(piece, wrong)
    if not found:
        return [(piece, done)]
    out, last = [], 0
    for a, b in found:
        if a > last:
            out.append((piece[last:a], False))
        out.append((_cased(piece[a:b], right), True))
        last = b
    if last < len(piece):
        out.append((piece[last:], False))
    return out


def _moves(text: str) -> list[str]:
    return [text[a:b] for kind, a, b in tokens(text) if kind != "number"]


# The rules that write a noun of the other gender (or, "apuros de tempo", in the plural): the article before it follows.
_TO_FEMININE = ("gerenciamento de tempo", "gerenciamento do tempo", "ligeiro plus", "pequeno plus", "plus posicional",
                "pequeno puxão", "quadrado de fuga", "quadrados de fuga", "jogo de velocidade", "jogos de velocidade",
                "ordenamento de lances", "jogo de probabilidades", "Jogo de Ópera", "Gambito Índio do Rei",
                "Contra-Gambito do Centro", "Gambito do Contra-Centro", "Homem Preso", "Siciliano Fechado",
                "Anti-Sicilianos", *(f"{n} rank" for n in ("primeiro", "segundo", "terceiro", "quarto", "quinto",
                                                           "sexto", "sétimo", "oitavo")))
_TO_MASCULINE = ("lata de vermes", "maraña", "madeira suficiente")
_TO_PLURAL = ("dificuldade de tempo", "tempo de dificuldade")
_FEMININE = {"o": "a", "os": "as", "um": "uma", "uns": "umas", "no": "na", "nos": "nas", "do": "da", "dos": "das",
             "ao": "à", "aos": "às", "pelo": "pela", "pelos": "pelas", "num": "numa", "nenhum": "nenhuma",
             "este": "esta", "esse": "essa", "seu": "sua", "seus": "suas"}
_PLURAL = {"a": "os", "o": "os", "da": "dos", "do": "dos", "na": "nos", "no": "nos", "à": "aos", "ao": "aos",
           "pela": "pelos", "pelo": "pelos", "sua": "seus", "seu": "seus"}
_ARTICLES = [(re.compile(rf"\b({'|'.join(table)})(\s+(?:{'|'.join(map(re.escape, nouns))}))\b", re.I), table)
             for table, nouns in ((_FEMININE, _TO_FEMININE), ({f: m for m, f in _FEMININE.items()}, _TO_MASCULINE),
                                  (_PLURAL, _TO_PLURAL))]


def _agreeing(text: str) -> str:
    """``text`` with the article of each noun a rule is about to change as the new noun wants it."""
    for pattern, table in _ARTICLES:
        text = pattern.sub(lambda m: _cased(m[1], table[m[1].lower()]) + m[2], text)
    return text


def postedit(text: str, target: str | None) -> str:
    """``text``, a translation into ``target``, with the fixed corrections made; as it was if they would touch
    its moves."""
    table = rules(target) if target else ()
    if not text or not table:
        return text
    out = _apply(_agreeing(text) if target == "pt" else text, table)
    if target == "pt":
        out = re.sub(r"\bIgualar é(?=\s\d)", "Igual é", out)  # "Igual é 12.Bxe4", but "Igualar é fácil"
        out = _SQUARE_LIST.sub(lambda m: m[0].replace("-", "").rstrip() if "-" in m[0] else m[0], out)
        out = _GAME_HASH.sub(r"\1 nº ", out)
        out = _NUMBER.sub(lambda m: "Nº " if _OPENS.search(out, 0, m.start()) else "nº ", out)
        out = re.sub(r"(?<!\w)([Nn]º)(?=\d)", r"\1 ", out)  # "nº12" → "nº 12"
    return out if _moves(out) == _moves(text) else text
