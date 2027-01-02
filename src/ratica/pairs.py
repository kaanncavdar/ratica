"""The translation pairs of a book, as a CSV the PGN Tradutor Pro imports.

Each translated book leaves, beside its PDF, ``<book>.<lang>.csv``: one row per block of text the model
translated, original and translation, in the columns the PGN Tradutor Pro reads with *Importar CSV*:

    original_comment, translated_comment, source_language, target_language, verified

UTF-8 with a BOM, as that program writes its own. Its key is (original, source, target) and it never
overwrites a translation it has without asking, so the same book imported twice adds nothing. ``verified`` is 0 for
the model's translations and 1 for those brought back from a review (``read_reviewed``).

The same CSV, corrected by a reviewer, brings the review back into the book: ``read_reviewed`` reads it and
``JobStore.apply_review`` puts each corrected translation in place of the model's, for the PDF and the EPUB.

What is left out: blocks that stayed in the book's language (notation, diagrams, labels, a block the model
returned unchanged, such as a line of moves alone), and a repeated original after its first translation (a running header, say).

The moves are written as that program writes them, whatever the book prints (figurines, letters) and whatever
notation was chosen for the PDF: the original with the letters of its language (``Nf3``), the translation with
the target language's (``Cf3``), the rule its translator follows and checks (its SPEC, 3.5).
"""
import csv
from pathlib import Path

from .docmodel import Book
from .keeplist import read_table
from .notation import localise

CSV_HEADERS = ["original_comment", "translated_comment", "source_language", "target_language", "verified"]


def _clean(text: str) -> str:
    return " ".join(text.split())


def original_key(text: str, source: str) -> str:
    """A block's text as its pair writes it: the key of its row in the CSV and in a reviewed copy of it."""
    return _clean(localise(text, "letters", source, source))


def read_reviewed(path) -> dict[str, str]:
    """{original: translation} of a reviewed pairs CSV (the columns of ``CSV_HEADERS``), moves in each language's
    letters as ``collect`` wrote them; as a spreadsheet saves it too (";" between the columns, a Windows encoding,
    .xlsx). ``ValueError`` when it is no such table."""
    heading, *rows = read_table(path) or [[]]
    missing = {"original_comment", "translated_comment"} - set(heading)
    if missing:
        raise ValueError(f"{path}: not a pairs CSV (no column {', '.join(sorted(missing))})")
    columns = heading.index("original_comment"), heading.index("translated_comment")
    pairs = ([_clean(row[n]) if n < len(row) else "" for n in columns] for row in rows)
    return {original: translation for original, translation in pairs if original and translation}


def collect(book: Book, translations: dict[str, str], source: str = "en", target: str = "pt") -> list[tuple[str, str]]:
    """``(original, translation)`` of each translated block, in reading order, without repeats; ``translations``
    with the moves as the book prints them."""
    pairs, seen = [], set()
    for b in book.blocks:
        if not b.translatable or b.id not in translations:
            continue
        if _clean(b.text) == _clean(translations[b.id]):
            continue  # the model returned it as it was: moves alone, or a name (only the letters would differ)
        original = original_key(b.text, source)
        translation = _clean(localise(translations[b.id], "letters", source, target))
        if not original or not translation or original == translation or original in seen:
            continue
        seen.add(original)
        pairs.append((original, translation))
    return pairs


def write_csv(pairs: list[tuple[str, str]], path, source: str, target: str, verified=frozenset()) -> Path:
    """The pairs as a CSV; those whose original is in ``verified`` (translations from a review) marked so."""
    path = Path(path)
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_HEADERS)
        writer.writerows((original, translation, source, target, "1" if original in verified else "0")
                         for original, translation in pairs)
    return path
