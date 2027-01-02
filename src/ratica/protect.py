"""Mark spans that must survive translation unchanged with <keep>…</keep> tags.

Kept: URLs, function calls such as ``parse_config()``, snake_case identifiers, chess notation
(``1.e4 e5 2.Nf3``, ``♘xd4+``, ``±``; see ``notation``), the players of a game header and any terms from the user's do-not-translate list. After translation, ``is_intact`` checks that
every kept span came back verbatim.
"""
import functools
import re
from collections import Counter

from . import notation

KEEP_OPEN, KEEP_CLOSE = "<keep>", "</keep>"

URL = re.compile(r"https?://[^\s<>\"']+")
CALL = re.compile(r"\b[A-Za-z_][\w.]*\(\)")
SNAKE = re.compile(r"\b[A-Za-z]\w*_\w+\b")
# The players of a game header, up to its opening code: "King, Daniel J (2475) - Mainka, Gregor (2305) [B85]".
# A surname that is also a word ("King", "White") was translated ("Rei, Daniel J", "As brancas, Ian"). The first
# player is written surname, given name, and the code says it is a game.
_NAME = r"[A-Z][\w'’.]*(?:[ -](?:(?:de|da|del|di|der|van|von|le|la) )?[A-Z][\w'’.]*)*"
_RATING = r"(?:\s?\(\d{3,4}\))?"
GAME_HEADER = re.compile(r"(?<![\w'’])" + _NAME + r"\s?,\s?" + _NAME + _RATING + r"\s[-–]\s" + _NAME
                         + r"(?:\s?,\s?" + _NAME + r")?" + _RATING + r"\s\[[A-E]\d{2}\]")

# The players of a game line without its opening code, each written with an initial: "Kortschnoi,V - Karpov,A",
# "V.Kortschnoi - A.Karpov (2700)", "Averbakh,Y-Korchnoi,V". The model put a space after the
# comma or the dot, or took it away. A surname without dots: "Igualdad. Leko, P" ends a sentence before the name.
_SURNAME = r"[A-Z][\w'’]*(?:[ -](?:(?:de|da|del|di|der|van|von|le|la) )?[A-Z][\w'’]*)*"
_INITIALS = r"[A-Z]\.?(?:\s?[A-Z]\.?)?(?![\w'’])"
_PLAYER = r"(?:" + _SURNAME + r"\s?,\s?" + _INITIALS + r"|[A-Z]\.(?:\s?[A-Z]\.)?\s?[A-Z][\w'’-]+)" + _RATING
PLAYER_PAIR = re.compile(r"(?<![\w'’])" + _PLAYER + r"(?:\s[-–]\s|[-–])" + _PLAYER)

# A header that is a block of its own, two players and nothing else: "Smyslov – Darga", "Short – Fenton" (Engqvist).
# A match between countries comes with more ("USSR – USA Match 1945") and is no header.
_SIDE = _NAME + r"(?:\s?,\s?" + _NAME + r")?" + _RATING
_PLAYERS_BLOCK = re.compile(r"^\s*" + _SIDE + r"\s[-–]\s" + _SIDE + r"\s*$")
_LOWER_WORD = re.compile(r"(?<![\w'’])[a-z][a-z'’]+")
_NOT_NAMES = {"White", "Black", "King", "Queen", "Rook", "Bishop", "Knight", "Pawn", "Draw", "Game", "Match", "Round",
              "Defense", "Defence", "Attack", "Opening", "Gambit", "Variation", "System", "Chess", "Master", "Solutions",
              "Exercises", "Practice", "Drills", "Training", "Unknown", "The", "Introduction", "Chapter", "Part",
              "Endgame", "Lines", "Editor", "Publisher", "Artwork", "Author", "Translator"}


def book_players(texts) -> list[str]:
    """The players a book names in its game headers, to keep in all its text: the surnames that are no word of the
    book ("Darga" came back "Dama" in "Smyslov – Darga" and in the prose; "Partos" "Partidas"), and each header with
    such a surname whole ("Short – Fenton": its Short is a word, "short", and came back "Curto").

    A surname written in small letters somewhere in the book is a word there ("Short", "Attack" of "Attack –
    Defence"): it is translated as usual outside its own header."""
    words = {w for t in texts for w in _LOWER_WORD.findall(t)}
    names, headers = set(), []
    for text in texts:
        found, whole = _headers(text, words)
        for header in found:
            surnames = _surnames(header, words)
            if surnames:
                names |= surnames
                if whole and header == text.strip():
                    headers.append(header)
    return sorted(names) + headers


def _headers(text: str, words: set[str]) -> tuple[list[str], bool]:
    """The game headers in ``text``, and whether ``text`` is itself one of two players (``_players_block``)."""
    found = [m.group() for m in GAME_HEADER.finditer(text)]
    whole = _players_block(text, words)
    if whole:
        found.append(text.strip())
    return found, whole


def _surnames(header: str, words: set[str]) -> set[str]:
    """The surnames of the players of ``header`` that are no word of the book (``words``)."""
    sides = re.split(r"\s[-–]\s", header.split("[")[0], maxsplit=1)
    return {w for side in sides for w in re.sub(r"\(\d+\)", "", side).split(",")[0].split()
            if len(w) >= 3 and w[0].isupper() and w.lower() not in words and w not in _NOT_NAMES}


def _players_block(text: str, words: set[str]) -> bool:
    """Whether ``text`` is a header of two players and nothing else; not a running head or a title: "Improve Your
    Attacking Chess – Simon Williams"."""
    if not _PLAYERS_BLOCK.match(text) or re.search(r"['’]s\b", text):  # "Petrov’s Defense – Russian Game"
        return False
    sides = _player_sides(text)
    return (all(len(side) <= 2 for side in sides) and _words_alone(sides, words)
            and not any(w in _NOT_NAMES for side in sides for w in side))  # "Practice Drills - Solutions"


def _player_sides(text: str) -> list[list[str]]:
    """The words of each side of the header ``text``, its particles ("Dr", "de", "van") left out."""
    return [[w for w in side.split() if w not in ("Dr", "de", "da", "del", "di", "der", "van", "von", "le", "la")]
            for side in re.split(r"\s[-–]\s", text.strip(), maxsplit=1)]


def _words_alone(sides: list[list[str]], words: set[str]) -> bool:
    """At most one name of the two ``sides`` is a word of the book, and alone on its side: "Kasparov – Short", not
    "Fundamental Checkmates – Antonio Gude"."""
    tokens = [w.lower() for side in sides for w in side]
    lone_word = [len(side) == 1 for side in sides if any(w.lower() in words for w in side)]
    return sum(w in words for w in tokens) <= 1 and all(lone_word)


def _trim_url(url: str) -> str:
    """Drop sentence punctuation and unbalanced closing parentheses from a URL's end."""
    while url and url[-1] in ".,;:!?)":
        if url[-1] == ")" and url.count("(") >= url.count(")"):
            break
        url = url[:-1]
    return url


@functools.lru_cache(maxsize=64)
def _terms_pattern(terms: tuple[str, ...]) -> re.Pattern:
    """One pattern for the whole do-not-translate list (a list read from a file may hold hundreds of names,
    and every paragraph is searched): at each place a term may start, the longest term that ends there as a
    whole word. Terms never start or end inside a word ("x" must not match the x in "index"). The straight apostrophe
    and the typographic one are the same ("O'Kelly")."""
    alternatives = "|".join(re.sub("['’]", "['’]", re.escape(t)) for t in sorted({t for t in terms if t}, key=len, reverse=True))
    if not alternatives:
        return re.compile(r"(?!)()")
    return re.compile(r"(?<!\w)(?=((?:" + alternatives + r")(?!\w)))")


def _find_spans(text: str, keep_terms) -> list[tuple[int, int]]:
    found = []
    for m in URL.finditer(text):
        found.append((m.start(), m.start() + len(_trim_url(m.group()))))
    for pattern in (CALL, SNAKE, GAME_HEADER, PLAYER_PAIR):
        found += [(m.start(), m.end()) for m in pattern.finditer(text)]
    found += notation.spans(text)
    if keep_terms:
        found += [(m.start(1), m.end(1)) for m in _terms_pattern(tuple(keep_terms)).finditer(text)]
    # Keep the earliest, then longest, span; drop anything overlapping it.
    found.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    spans, end = [], -1
    for start, stop in found:
        if start >= end:
            spans.append((start, stop))
            end = stop
    return spans


def kept_terms(text: str, keep_terms) -> list[str]:
    """The terms of the do-not-translate list that ``text`` holds, each once."""
    if not keep_terms:
        return []
    return sorted({m.group(1) for m in _terms_pattern(tuple(keep_terms)).finditer(text)})


def protect(text: str, keep_terms=()) -> tuple[str, list[str]]:
    """Return the text with kept spans wrapped in <keep> tags, and the list of kept spans."""
    spans = _find_spans(text, keep_terms)
    out, last = [], 0
    for start, stop in spans:
        out += [text[last:start], KEEP_OPEN, text[start:stop], KEEP_CLOSE]
        last = stop
    out.append(text[last:])
    return "".join(out), [text[a:b] for a, b in spans]


def with_placeholders(text: str, keep_terms=()) -> tuple[str, list[str]]:
    """Like ``protect``, but every kept span is sent as a short placeholder (``<keep>X1</keep>``): for a model
    that keeps changing what it was asked to copy (a figurine into a letter, "Q" into the "D" of its own
    language). ``fill_placeholders`` puts the spans back."""
    spans = _find_spans(text, keep_terms)
    out, last = [], 0
    for i, (start, stop) in enumerate(spans, 1):
        out += [text[last:start], f"{KEEP_OPEN}X{i}{KEEP_CLOSE}"]
        last = stop
    out.append(text[last:])
    return "".join(out), [text[a:b] for a, b in spans]


def fill_placeholders(translation: str, spans: list[str]) -> str | None:
    """The translation with each placeholder replaced by its span; None if one is missing or repeated."""
    for i, span in enumerate(spans, 1):
        tag = f"{KEEP_OPEN}X{i}{KEEP_CLOSE}"
        if translation.count(tag) != 1:
            return None
        translation = translation.replace(tag, KEEP_OPEN + span + KEEP_CLOSE)
    return translation


def is_intact(translation: str, spans: list[str]) -> bool:
    """True when ``translation`` has every kept span. A move given more than once must come back as many times (the
    model drops a repeated one); a name may come back once ("Tal won because he played well")."""
    rest = translation
    for span, times in sorted(Counter(spans).items(), key=lambda s: -len(s[0])):  # "exd5" before the "d5" in it
        moves = notation.is_notation_only(span)
        rest, found = _whole(span, moves).subn("\0", rest)
        if found < (times if moves else 1):
            return False
    return True


def same_spans(before: str, after: str, spans: list[str]) -> bool:
    """A correction that made ``before`` into ``after`` left the kept spans as they were ("Prag" the player did not
    become the city, "Praga")."""
    return all(len(_whole(s, True).findall(before)) == len(_whole(s, True).findall(after)) for s in set(spans))


def find_whole(span: str, text: str) -> list[tuple[int, int]]:
    """Where ``span``, a move, stands on its own in ``text``."""
    return [m.span() for m in _whole(span, True).finditer(text)]


def _whole(span: str, alone: bool) -> re.Pattern:
    """``span``, where it stands on its own if so asked ("d5" is not alone in "Nd5"). A name in a translation need
    not: it may take an ending ("Kasparovs Zug")."""
    before = r"(?<![A-Za-z0-9])" if alone and span[0].isalnum() else ""
    after = r"(?![A-Za-z0-9])" if alone and span[-1].isalnum() else ""
    return re.compile(before + re.escape(span) + after)


def unprotect(text: str) -> str:
    return text.replace(KEEP_OPEN, "").replace(KEEP_CLOSE, "")
