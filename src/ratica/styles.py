"""Bold, italic and colour inside a text: the emphasised word, the title of a book, the moves of the game in bold
among those of a variation.

The model translates plain text, so a book reads the same with its styles or without them. The styled phrases of a
text (``Run``) are looked for in its translation afterwards: a move or a name comes back as it was, and of any other
phrase the model is asked which words of the translation it became (``engine.make_finder``). Its answer counts only
when the translation has those very words; a phrase not found is written as the text around it.
"""
import re
from dataclasses import dataclass, replace
from difflib import SequenceMatcher

from . import notation
from .docmodel import LABEL, Block, Book, Part, letters


@dataclass(frozen=True)
class Run:
    """The characters ``start:end`` of a text and what sets them apart from it; None: as the text around them."""
    start: int
    end: int
    bold: bool | None = None
    italic: bool | None = None
    color: int | None = None

    @property
    def look(self) -> tuple:
        return self.bold, self.italic, self.color


# --- in the book --------------------------------------------------------------------------------------------------

SKIPPED = 4  # characters the joining of lines may leave out at once: the hyphen of a broken word, a list marker


def runs_of(block: Block) -> list[Run]:
    """The styled runs of a block's text, from the pieces its parts were read in (``Part.pieces``). The text had its
    lines joined, words made whole and a drop capital put in front since: both are walked letter by letter. A block
    whose pieces do not match its text has none."""
    if not block.parts or not any(_mixed(p) for p in block.parts):
        return []
    looks = _looks_of_letters(block)
    if looks is None:
        return []
    return [r for r in _tidy(block.text, _grouped(looks), block.parts[0].lead) if _worth(block.text, r)]


def _mixed(part: Part) -> bool:
    return any(_look(part, piece) != (None, None, None) for piece in part.pieces)


def _look(part: Part, piece: tuple) -> tuple:
    """How ``piece`` (text, bold, italic, colour) differs from its ``part``."""
    _, bold, italic, color = piece
    return (bold if bold != part.bold else None, italic if italic != part.italic else None,
            color if color != part.color else None)


def _looks_of_letters(block: Block) -> list[tuple] | None:
    """The look of each character of the text; None when the pieces are not those of the text."""
    read = [(c, _look(p, piece)) for p in block.parts for piece in p.pieces for c in piece[0] if not c.isspace()]
    looks, at, lost = [], 0, 0
    for c in block.text:
        if c.isspace():
            looks.append(None)  # goes with its neighbours
            continue
        step = next((k for k in range(SKIPPED + 1) if at + k < len(read) and read[at + k][0] == c), None)
        if step is None:
            lost += 1
            if lost > 1:  # one: a drop capital put in front
                return None
            looks.append((None, None, None))
            continue
        at += step + 1
        looks.append(read[at - 1][1])
    return looks


def _grouped(looks: list) -> list[Run]:
    """Neighbours of one look as one run, the blanks between them included."""
    runs = []
    for i, look in enumerate(looks):
        if look is None:
            continue
        if runs and runs[-1].look == look:
            runs[-1] = replace(runs[-1], end=i + 1)
        else:
            runs.append(Run(i, i + 1, *look))
    return runs


def _tidy(text: str, runs: list[Run], lead: str) -> list[Run]:
    """Leave out the runs that look as the text does, and those of the label that opens it, which has its own way
    (``Part.lead``), and join those of one look."""
    label = LABEL.match(text) if lead else None
    joined: list[Run] = []
    for run, after in zip(runs, [*runs[1:], None]):
        run = _signs_look(text, run, joined[-1] if joined else None, after)
        if joined and joined[-1].look == run.look:
            joined[-1] = replace(joined[-1], end=run.end)
        else:
            joined.append(run)
    return [r for r in joined if r.look != (None, None, None) and not (label and r.start < label.end())]


def _signs_look(text: str, run: Run, before: Run | None, after: Run | None) -> Run:
    """``run``; one that is only signs or figurines takes the look of the runs beside it if they have one look, and
    figurines that of the move they open: the "♖" of a bold "♖xe6!", as a figurine font has no bold."""
    signs = text[run.start:run.end]
    if after is None or _says_its_look(signs):
        return run
    amid = before is not None and before.look == after.look
    opens = after.start == run.end and any(c in notation.FIGURINES for c in signs)
    return replace(after, start=run.start, end=run.end) if amid or opens else run


def _says_its_look(piece: str) -> bool:
    return any(c.isalnum() for c in piece)


def _worth(text: str, run: Run) -> bool:
    return _says_its_look(text[run.start:run.end])


# --- in the translation -------------------------------------------------------------------------------------------

GROWTH, SLACK = 2, 10  # a phrase becomes at most this many times as long, and this many letters more
_WORD_OR_BLANK = re.compile(r"\s+|\S+")


def phrases_to_ask(block: Block, out: str) -> list[str]:
    """The styled phrases of ``block`` that its translation ``out`` does not have as they were, each once."""
    if out == block.text:
        return []
    return list(dict.fromkeys(p for p in (block.text[r.start:r.end] for r in block.runs)
                              if not _stays(p, block.text, out)))


def _stays(phrase: str, text: str, out: str) -> bool:
    """``phrase`` came through the translation as it was: moves, a name, a number. A word in small letters may be
    another word of the target language ("a", "come"), and is asked for."""
    known = notation.is_notation_only(phrase) or not phrase[:1].islower()
    return known and len(places(phrase, out)) == len(places(phrase, text)) > 0


def places(phrase: str, text: str) -> list[int]:
    """Where ``phrase`` starts in ``text``, as whole words, whatever its capitals."""
    before = r"(?<!\w)" if phrase[:1].isalnum() else ""
    after = r"(?!\w)" if phrase[-1:].isalnum() else ""
    return [m.start() for m in re.finditer(before + re.escape(phrase) + after, text, re.IGNORECASE)]


def in_translation(phrase: str, words: str, translation: str) -> str:
    """The model's answer ``words`` as they stand in ``translation``; "" when they are not in it, or are so many more
    than the ``phrase`` has that the model copied the sentence. Its quotation marks and full stop count for nothing."""
    words = words.strip()
    if re.findall(r"\d+", words) != re.findall(r"\d+", phrase):
        return ""  # "TASK 3", which the translation left out, was said to be "Tempo para pensar"
    bare = words.strip(" .,;:\"'“”‘’«»*")
    for tried in (words, bare):
        found = places(tried, translation) if tried else []
        if found and len(tried) <= GROWTH * letters(phrase) + SLACK:
            return translation[found[0]:found[0] + len(tried)]
    return ""


def placed(block: Block, out: str, found: dict[str, str]) -> list[Run]:
    """The styled runs of the translation ``out`` of ``block``. ``found``: what the phrases became in it, as the model
    said (``phrases_to_ask``); a reader may have corrected the translation since, and a phrase no longer in it is
    left out."""
    if out == block.text:
        return block.runs
    runs, taken = [], []
    for run in block.runs:
        phrase = block.text[run.start:run.end]
        became = phrase if _stays(phrase, block.text, out) else found.get(phrase, "")
        free = [s for s in places(became, out) if became and not any(s < b and s + len(became) > a for a, b in taken)]
        if not free:
            continue
        start = _likeliest(free, run, phrase, block.text, out)
        taken.append((start, start + len(became)))
        runs.append(replace(run, start=start, end=start + len(became)))
    return sorted(runs, key=lambda r: r.start)


def _likeliest(starts: list[int], run: Run, phrase: str, text: str, out: str) -> int:
    """The one of ``starts`` that stands for ``run``: as far along the translation as the run is along its text."""
    along = run.start / max(len(text), 1)
    return min(starts, key=lambda s: abs(s / max(len(out), 1) - along))


def carried(runs: list[Run], before: str, after: str) -> list[Run]:
    """``runs`` of ``before`` where they are in ``after``, the same text with some words written another way: the
    moves in the letters of the language ("Nf3", "Cf3"), a preposition joined to its article ("de as", "das")."""
    if before == after or not runs:
        return runs
    a, b = _words(before), _words(after)
    moved = _moved_words([w for w, _ in a], [w for w, _ in b])
    out = []
    for r in runs:
        first = next((i for i, (w, s) in enumerate(a) if s <= r.start < s + len(w)), None)
        last = next((i for i, (w, s) in enumerate(a) if s < r.end <= s + len(w)), None)
        if first not in moved or last not in moved:
            continue
        start = _inside(a[first], b[moved[first]], r.start - a[first][1])
        end = _inside(a[last], b[moved[last]], r.end - a[last][1])
        if start < end:
            out.append(replace(r, start=start, end=end))
    return out


def _moved_words(before: list[str], after: list[str]) -> dict[int, int]:
    """Where each word of ``before`` is in ``after``; a word that is gone is not there."""
    moved: dict[int, int] = {}
    for _, i1, i2, j1, j2 in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if j2 > j1:
            moved.update((i, min(j1 + i - i1, j2 - 1)) for i in range(i1, i2))
    return moved


def _words(text: str) -> list[tuple[str, int]]:
    return [(m.group(), m.start()) for m in _WORD_OR_BLANK.finditer(text)]


def _inside(old: tuple[str, int], new: tuple[str, int], at: int) -> int:
    """The place in the word ``new`` of the character ``at`` of ``old``: as far from the nearer end of the word."""
    (was, _), (word, start) = old, new
    return start + min(at, len(word)) if at <= len(was) - at else start + max(len(word) - (len(was) - at), 0)


def of_piece(runs: list[Run], text: str, piece: str, at: int) -> tuple[list[Run], int]:
    """The runs that fall in ``piece``, the words of ``text`` from ``at`` on with single blanks between them, and
    where the next piece starts."""
    where, end = _places(text, piece, at)
    out = []
    for r in runs:
        inside = [k for k, w in enumerate(where) if r.start <= w < r.end and not piece[k].isspace()]
        if inside:
            out.append(replace(r, start=inside[0], end=inside[-1] + 1))
    return out, end


def _places(text: str, piece: str, at: int) -> tuple[list[int], int]:
    """The place in ``text`` of each character of ``piece``, and the one after the last."""
    where = []
    for c in piece:
        while at < len(text) and text[at].isspace() != c.isspace():
            at += 1
        where.append(at)
        at += 1
    return where, at


def of_book(book: Book, before: dict[str, str], after: dict[str, str], found: dict[str, dict[str, str]]):
    """{block id: styled runs} of the translations ``after`` as they are written; ``before`` are the same as they
    were saved, and ``found`` what each text's phrases became ({hash of the text: {phrase: words}})."""
    return {b.id: carried(placed(b, before[b.id], found.get(b.hash, {})), before[b.id], after[b.id])
            for b in book.blocks if b.runs and before.get(b.id) and after.get(b.id)}
