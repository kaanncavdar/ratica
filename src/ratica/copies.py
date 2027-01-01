"""The copies of scanned books that Ratica gave a text layer (``textocr``): which book each was made of, which
translations use it, and what the reader chose for a scan that came with a poor text layer of its own.

Each copy has a folder in ``ocr/`` of Ratica's data. A translation is saved by the text of its paragraphs, so a book
read again, by a later version or with another model, would lose the corrections of every paragraph that now reads
otherwise. So a translation stays with the copy it was made from, until the reader asks for the book to be read again,
and a copy is deleted only when no translation uses it.
"""
import hashlib
import json
import os
import shutil
from pathlib import Path

from . import paths

ABOUT = "about.json"  # in a copy's folder: the PDF it was made of and the jobs that use it
DECISION = "decisao.json"  # … and the reader's choice for a scan with a text layer of its own
THE_PDF = "-"  # a job's copy, when the book was translated from the PDF itself
REREAD, KEEP = "reread", "keep"


def folder() -> Path:
    return paths.data_dir() / "ocr"


def read_json(path: Path) -> dict:
    """The object in the file; {} when there is none, or it was cut off by a crash."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_whole(path: Path, data: bytes):
    """Write the file beside its place and put it there whole."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    os.replace(part, path)


def _write_json(path: Path, data: dict):
    write_whole(path, json.dumps(data, ensure_ascii=False).encode("utf-8"))


def _sha1(pdf: Path) -> str:
    with open(pdf, "rb") as f:
        return hashlib.file_digest(f, "sha1").hexdigest()


def begin(place: Path, pdf: Path):
    """Note in the copy's folder ``place`` which PDF it is made of, unless it says so already."""
    if not made_of(place, pdf):
        st = pdf.stat()
        _write_json(place / ABOUT, {"pdf": str(pdf.resolve()), "size": st.st_size, "mtime_ns": st.st_mtime_ns,
                                    "sha1": _sha1(pdf), "jobs": read_json(place / ABOUT).get("jobs", [])})


def made_of(place: Path, pdf: Path) -> bool:
    """The folder's copy was made of this very file, wherever it was then."""
    about, st = read_json(place / ABOUT), pdf.stat()
    if about.get("size") != st.st_size:
        return False
    return about.get("mtime_ns") == st.st_mtime_ns or about.get("sha1") == _sha1(pdf)


def copy_in(place: Path) -> Path | None:
    """The finished copy in the folder."""
    return next(iter(sorted(place.glob("*.pdf"))), None) if place.is_dir() else None


def key_of(text_pdf: Path) -> str:
    """What a job records of the PDF its book was read from: the copy's folder, or that it is the PDF itself."""
    text_pdf = Path(text_pdf)
    return text_pdf.parent.name if text_pdf.parent.parent == folder() else THE_PDF


def use(key: str, pdf: Path, job: Path, before: str = ""):
    """The translation in the folder ``job`` is made from the copy ``key`` now; the one it was made from before is
    deleted when no other uses it."""
    if before and before not in (key, THE_PDF):
        _leave(folder() / before, job)
    place = folder() / key
    if key == THE_PDF or not place.is_dir():
        return
    unsaid = not read_json(place / ABOUT)  # made before copies said who uses them
    begin(place, pdf)
    about = read_json(place / ABOUT)
    if unsaid:
        about["others"] = True
    if str(job.resolve()) not in about["jobs"]:
        _write_json(place / ABOUT, {**about, "jobs": [*about["jobs"], str(job.resolve())]})


def _leave(place: Path, job: Path):
    about = read_json(place / ABOUT)
    if not about:
        return
    about["jobs"] = [j for j in about.get("jobs", []) if j != str(job.resolve())]
    _write_json(place / ABOUT, about)
    if not in_use(place):
        drop(place)


def drop(place: Path):
    """Delete the copy in the folder and the pages kept for it; the reader's choice for the book stays."""
    if not decision(place):
        shutil.rmtree(place, ignore_errors=True)
        return
    for f in place.iterdir():
        if f.is_dir():
            shutil.rmtree(f, ignore_errors=True)
        elif f.name not in (ABOUT, DECISION):
            f.unlink(missing_ok=True)


def in_use(place: Path) -> bool:
    """A translation uses the folder's copy, or may: a copy that does not say, or a job on a disk not connected."""
    about = read_json(place / ABOUT)
    if not about or about.get("others"):
        return True
    return any((Path(j) / "job.sqlite").exists() or not Path(Path(j).anchor).exists() for j in about.get("jobs", []))


def used_copy(pdf: Path) -> Path | None:
    """A copy of ``pdf`` some translation uses, whatever version made it."""
    for about in folder().glob(f"*/{ABOUT}"):
        if read_json(about).get("jobs") and made_of(about.parent, pdf) and in_use(about.parent):
            copy = copy_in(about.parent)
            if copy is not None:
                return copy
    return None


def unused(but: Path | None = None) -> list[Path]:
    """The folders of the copies no translation uses, ``but`` the one of the book that is open."""
    if not folder().is_dir():
        return []
    return [d for d in sorted(folder().iterdir()) if d.is_dir() and not in_use(d)
            and (but is None or d != Path(but).parent)]


def decision(place: Path) -> str:
    """What the reader chose for the scan: ``REREAD``, ``KEEP``, or "" when not asked yet."""
    return read_json(place / DECISION).get("choice", "")


def decide(place: Path, pdf: Path, choice: str, **why):
    begin(place, pdf)
    _write_json(place / DECISION, {"choice": choice, **why})
