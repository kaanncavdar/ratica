"""The brackets around a variation, put back when the model dropped them.

"30.Kf1! (30.Be3 is hopeless.) 30...Kg7!" came back "30.Kf1! 30.Be3 é sem esperança. 30...Kg7!", with its variation
run into the moves of the game, or with the closing bracket alone. The moves come back as they were, so they tell
where the brackets go: the first before the move it stood before, the other before the move that followed it.
"""
from typing import NamedTuple

from .protect import find_whole


class _Aside(NamedTuple):
    start: int  # of the move its bracket opens on
    closed: bool  # in the same text
    after: int | None  # where the move that follows it starts, or the end of the text; None: words follow


def kept(src: str, out: str, spans: list[str]) -> str:
    """``out``, the translation of ``src``, with the brackets it lost around the variations that open on a move;
    ``spans`` are the kept spans of ``src``, in order."""
    for pair in ("()", "[]"):
        if out.count(pair[0]) < src.count(pair[0]):
            out = _with_pair(src, out, _places(src, spans), pair)
    return out


def _with_pair(src: str, out: str, places: dict[int, str], pair: str) -> str:
    for aside in reversed(_asides(src, list(places), pair)):  # from the end: the places before it stay
        start = _same_place(src, out, places[aside.start], aside.start)
        if start is None or out[start - 1:start] == pair[0]:
            continue
        end = _end(src, out, places, aside, start, pair)
        if end is not None:
            out = out[:start] + pair[0] + out[start:end[0]] + end[1] + out[end[0]:]
    return out


def _places(src: str, spans: list[str]) -> dict[int, str]:
    """{where it starts in ``src``: the span}."""
    places, at = {}, 0
    for span in spans:
        at = src.index(span, at)
        places[at] = span
        at += len(span)
    return places


def _asides(src: str, starts: list[int], pair: str) -> list[_Aside]:
    found = []
    for start in starts:
        if src[start - 1:start] != pair[0]:
            continue
        close = _close(src[start:], pair)
        if close is None:
            found.append(_Aside(start, False, None))
            continue
        rest = start + close + 1
        after = rest + len(src[rest:]) - len(src[rest:].lstrip())
        found.append(_Aside(start, True, after if after in starts or after == len(src) else None))
    return found


def _close(text: str, pair: str) -> int | None:
    """Where the bracket opened just before ``text`` closes."""
    depth = 1
    for i, c in enumerate(text):
        depth += (c == pair[0]) - (c == pair[1])
        if depth == 0:
            return i
    return None


def _same_place(src: str, out: str, span: str, start: int) -> int | None:
    """Where the ``span`` that starts at ``start`` in ``src`` is in ``out``; None when ``out`` has it more times or
    fewer."""
    there, here = ([a for a, _ in find_whole(span, text)] for text in (src, out))
    return here[there.index(start)] if start in there and len(there) == len(here) else None


def _end(src: str, out: str, places: dict[int, str], aside: _Aside, start: int,
         pair: str) -> tuple[int, str] | None:
    """(where the aside that starts at ``start`` in ``out`` ends, the bracket to write there); None when it cannot
    be told."""
    if not aside.closed:
        return start, ""
    stop = None
    if aside.after is not None:
        stop = len(out) if aside.after == len(src) else _same_place(src, out, places[aside.after], aside.after)
    if stop is None or stop <= start:  # its ")" came back if as many did: not that of a label, "b)"
        came_back = out.count(pair[1]) >= src.count(pair[1]) and _close(out[start:], pair) is not None
        return (start, "") if came_back else None
    inside = out[start:stop].rstrip()
    close = _close(inside, pair)
    if close == len(inside) - 1:
        return start, ""
    balanced = inside.count(pair[0]) == inside.count(pair[1])
    return (start + len(inside), pair[1]) if close is None and balanced else None
