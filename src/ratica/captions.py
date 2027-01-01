"""The fixed captions of puzzle books, translated without the model.

"White to move", "Black to play and win", "(diagram)", "Diagram 12", "Hint:" and "Game #12" read the same in every
book, and the model got them wrong: the difficulty stars around them came back lost ("White to move **" → "As
brancas jogam"), the hint after the caption was dropped ("White to move Hint: Teamwork…" → "As brancas jogam"),
"Hint:" stayed in English or came back "Nenhuma tradução.", "Game #" became "Partida #" and "Diagram 234"
"(diagrama) 234". A caption that opens a text is written from a table; the rest of the text goes to the model on
its own.
"""
import re

# Difficulty stars that open or close a caption ("** Hint: …", "White to move ***"): they stay as they are.
STARS = re.compile(r"^\*{1,4}\s+|\s+\*{1,4}$")

_PT_SIDE = {"white": "as brancas", "black": "as pretas", "blancas": "as brancas", "negras": "as pretas"}
_PT_AIM = {"win": "ganham", "draw": "empatam", "ganan": "ganham", "hacen tablas": "empatam", "entablan": "empatam"}


def _side_to_move(side: str, aim: str | None) -> str:
    """"As brancas jogam", "As pretas jogam e ganham"."""
    text = f"{_PT_SIDE[side.lower()]} jogam" + (f" e {_PT_AIM[aim.lower()]}" if aim else "")
    return text[0].upper() + text[1:]


_SIDE_EN = re.compile(r"(?P<side>White|Black) to (?:move|play)(?: and (?P<aim>win|draw))?", re.I)
_SIDE_ES = re.compile(r"(?:Juegan (?:las )?(?P<side>blancas|negras)|(?:Las )?(?P<side2>blancas|negras) juegan)"
                      r"(?: y (?P<aim>ganan|hacen tablas|entablan))?", re.I)

# (pattern, translation, whether any text may follow it) by languages. A pattern matches the caption only. "Hint:"
# and "Game #12" head what follows; "White to move" is followed only by its end, punctuation, stars, a bracket or a
# hint: "White to move would be in zugzwang" is a sentence, not a caption.
_CAPTIONS = {
    ("en", "pt"): [
        (_SIDE_EN, lambda m: _side_to_move(m.group("side"), m.group("aim")), False),
        (re.compile(r"\(diagram\)", re.I), lambda m: "(diagrama)", True),
        (re.compile(r"Diagram (\d+(?:\.\d+)?)\b"), lambda m: f"Diagrama {m.group(1)}", False),
        (re.compile(r"Hint:"), lambda m: "Dica:", True),
        (re.compile(r"Game\s?#\s?(\d{1,4})\b"), lambda m: f"Partida nº {m.group(1)}", True),
    ],
    ("es", "pt"): [
        (_SIDE_ES, lambda m: _side_to_move(m.group("side") or m.group("side2"), m.group("aim")), False),
        (re.compile(r"\(diagrama\)", re.I), lambda m: "(diagrama)", True),
        (re.compile(r"Pista:"), lambda m: "Dica:", True),
    ],
}
_AFTER = re.compile(r"\s*(?:$|[.:;!]+\s*|(?=[*(\[]|Hint:|Pista:))")
_SPACE = re.compile(r"[.:;!]*\s*")


def caption(src: str, source: str | None, target: str | None) -> tuple[str, int] | None:
    """(its translation, where the rest of ``src`` starts) for a fixed caption that opens ``src``, the punctuation
    and space after it included; None when no caption opens it, or the languages have no table."""
    for pattern, write, heads in _CAPTIONS.get((source, (target or "").split("-")[0]), ()):
        m = pattern.match(src)
        if not m:
            continue
        after = (_SPACE if heads else _AFTER).match(src, m.end())
        if not after:
            continue
        return write(m) + src[m.end():after.end()], after.end()  # its punctuation and space as in the book
    return None
