"""Saving a written PDF without the fonts it repeats.

Every ``insert_htmlbox`` (and a Story) embeds its fonts whole, again: a 13-page book came out with the same
serif font in it 187 times, 9 of its 10 MB. Identical copies are merged and each font keeps only the letters the book
uses (``subset_fonts``); the pages look the same.

MuPDF's own merging (``garbage=3`` or ``4``) compares every object with every other one: 21 s for a book of 2000
text boxes, and a 2170-page book never finished. Here the copies are found by a hash of their contents instead.
"""
import hashlib
import re
import warnings
from pathlib import Path

import pymupdf

SAVE = {"garbage": 2, "deflate": True, "use_objstms": 1}  # the copies merged here are dropped as unused
REF = re.compile(r"(?<![\d.])(\d+) 0 R\b")
# Objects that are what they are by their place in the document, even when they read the same as another.
OWN_PLACE = re.compile(r"/Type\s*/(Page|Pages|Annot|Catalog|ObjStm|XRef|StructElem|StructTreeRoot|Sig|OCG)\b"
                       r"|/Parent\b|/Pg\b")


def merge_copies(doc: pymupdf.Document) -> int:
    """Point every reference to one of a set of identical objects at the same object; returns how many were
    copies. Rounds repeat until none is left: once two fonts' files are one, the fonts read the same too."""
    text = _objects(doc)
    stream = {x: hashlib.sha1(doc.xref_stream_raw(x) or b"").digest() if doc.xref_is_stream(x) else None
              for x in text}
    live, total = set(text), 0
    while True:
        same = _copies(live, text, stream)
        if not same:
            return total
        total += len(same)
        live -= same.keys()
        _repoint_all(doc, live, text, stream, same)


def _objects(doc: pymupdf.Document) -> dict[int, str]:
    """The source of each object of ``doc``, by its xref."""
    text = {}
    for x in range(1, doc.xref_length()):
        try:
            text[x] = doc.xref_object(x, compressed=True)
        except Exception:  # a broken object is left as it is
            pass
    return text


def _copies(live: set[int], text: dict[int, str], stream: dict) -> dict[int, int]:
    """Each object of ``live`` that is a copy of an earlier one -> that one."""
    seen, same = {}, {}
    for x in sorted(live):
        if text[x] in ("null", "") or OWN_PLACE.search(text[x]):
            continue
        first = seen.setdefault((text[x], stream[x]), x)
        if first != x:
            same[x] = first
    return same


def _repoint(t: str, same: dict[int, int]) -> str:
    return REF.sub(lambda m: f"{same.get(int(m[1]), int(m[1]))} 0 R", t)


def _repoint_all(doc: pymupdf.Document, live: set[int], text: dict[int, str], stream: dict,
                 same: dict[int, int]) -> None:
    """Point the references of the objects of ``live`` at the objects their copies are of (``same``)."""
    for x in live:
        new = _repoint(text[x], same)
        if new == text[x]:
            continue
        if stream[x] is None:
            doc.update_object(x, new)
        else:  # update_object would drop the stream's data: only its keys change
            for key in doc.xref_get_keys(x):
                kind, value = doc.xref_get_key(x, key)
                if kind in ("xref", "array", "dict") and (v := _repoint(value, same)) != value:
                    doc.xref_set_key(x, key, v)
        text[x] = new


def _subset(doc: pymupdf.Document) -> None:
    try:
        doc.subset_fonts()
    except Exception as e:  # an odd font must not cost the translated book; merging the copies does most
        warnings.warn(f"fonts were not subset: {e}", stacklevel=3)


def _compact(doc: pymupdf.Document) -> None:
    merge_copies(doc)  # before subsetting: one copy of each font is subset, not 187
    _subset(doc)
    merge_copies(doc)  # what subsetting made the same


def save_compact(doc: pymupdf.Document, path) -> None:
    """Save ``doc`` to a new file."""
    _compact(doc)
    doc.save(path, **SAVE)


def rewrite_compact(doc: pymupdf.Document, path) -> None:
    """Save ``doc`` over the file it was opened from (which a plain save may not overwrite)."""
    _compact(doc)
    data = doc.tobytes(**SAVE)
    doc.close()
    Path(path).write_bytes(data)
