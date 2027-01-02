"""The reader's own glossary: how a term is to be translated, for each pair of languages.

It is kept in Ratica's data folder (``glossary/<source>-<target>.csv``, columns source and target), written in the
window or by hand, and counts for every book. A term goes into the instructions only of the texts that have it, before
the chess terms Ratica brings (``assets/glossary``). So a term added or changed makes only those texts be translated
again (``queue.block_key``), not the whole book.
"""
import csv
import re
from functools import lru_cache
from pathlib import Path

from . import paths
from .docmodel import UNSPACED
from .keeplist import KeepListError, read_table

HEADINGS = {"source", "term", "original", "termo"}  # of the first column
TABLE_FILTER = "*.csv *.tsv *.txt *.xlsx *.ods"
_KEPT = re.compile(r"<keep>.*?</keep>", re.S)
_ENDING = r"\w{0,2}"  # "outposts", "blundered" have the terms "outpost", "blunder"


def path(source: str, target: str) -> Path:
    return paths.data_dir() / "glossary" / f"{source}-{target}.csv"


def tidy(rows) -> list[tuple[str, str]]:
    """(term, translation) of each row that has both, trimmed; of a term given twice, the last."""
    found = {}
    for row in rows:
        term, translation = (" ".join(str(c).split()) for c in (*row, "", "")[:2])
        if term and translation:
            found[term.casefold()] = (term, translation)
    return list(found.values())


def read_file(file) -> list[tuple[str, str]]:
    """The terms of a table: the first column translated as the second. ``KeepListError`` when it cannot be read."""
    rows = [r for r in read_table(file) if any(c.strip() for c in r)]
    if rows and rows[0][0].strip().casefold() in HEADINGS:
        rows = rows[1:]
    return tidy(rows)


def load(source: str, target: str) -> list[tuple[str, str]]:
    file = path(source, target)
    return read_file(file) if file.exists() else []


def save(source: str, target: str, terms):
    """Write the glossary; one left empty has no file."""
    file = path(source, target)
    if not terms:
        file.unlink(missing_ok=True)
        return
    file.parent.mkdir(parents=True, exist_ok=True)
    part = file.with_suffix(".part")  # a full disk does not cost the glossary there was
    with open(part, "w", encoding="utf-8-sig", newline="") as f:  # with a BOM: a spreadsheet reads the accents
        writer = csv.writer(f)
        writer.writerow(("source", "target"))
        writer.writerows(terms)
    part.replace(file)


def terms_in(text: str, terms) -> list[tuple[str, str]]:
    """The terms that ``text`` has, in any case and with a short ending, outside what is kept as it is."""
    if not terms:
        return []
    text = _KEPT.sub(" ", text)
    folded = _fold(text)  # most terms are told apart by their first word: a big glossary took minutes for a book
    return [(a, b) for a, b in terms if _first_word(a) in folded and _pattern(a).search(text)]


def _fold(text: str) -> str:
    """``text`` with no difference of case, the Turkish i's (İ, ı) as one with i, as ``re.I`` takes them."""
    return text.casefold().replace("i\u0307", "i").replace("ı", "i")


@lru_cache(maxsize=None)
def _first_word(term: str) -> str:
    return _fold(term.split()[0]) if term.split() else ""


@lru_cache(maxsize=None)  # as many as the glossary has: ``re`` forgets them after some hundreds
def _pattern(term: str) -> re.Pattern:
    words = r"\s+".join(re.escape(w) for w in term.split())
    if re.search(f"[{UNSPACED}]", term):  # written without spaces: no word to end
        return re.compile(words)
    return re.compile(rf"(?<!\w){words}{_ENDING}(?!\w)", re.I)


def instruction(found) -> str:
    """What the prompt says of the terms ``found`` in a text; "" for none."""
    if not found:
        return ""
    return (" In this text, whatever is said above, translate " + "; ".join(f'"{a}" as "{b}"' for a, b in found)
            + ", inflected as the sentence requires.")


__all__ = ["KeepListError", "TABLE_FILTER", "instruction", "load", "path", "read_file", "save", "terms_in", "tidy"]
