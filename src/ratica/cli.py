"""Command line.

    ratica setup                      download the engine and model, run the speed test
    ratica check book.pdf             what the book is and how long it takes, without translating it
    ratica translate book.pdf --to tr translate (sets itself up on first use); several books one after another
    ratica ocr scan.pdf               read a scanned book: a copy with its text, or the text alone
    ratica languages                  the languages and their codes
    ratica fonts                      the chess diagram fonts found on this computer
    ratica doctor                     what is installed and what is missing
    ratica info                       hardware and settings, for bug reports
    ratica clean                      delete the downloaded engine and model

Work is saved as it goes, so running the same translate command again continues where it stopped. Results (the files
written, ``--json``) go to stdout and all the rest to stderr; see ``console``. Exit codes: 0 done, 1 failed, 2 asked for
something that cannot be done, 130 stopped with Ctrl+C.
"""
import argparse
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import pymupdf

from . import (__version__, boardfonts, copies, diagram_ocr, glyph_ocr, hardware, keeplist, lifeline, pairs, paths,
               reread, textocr)
from .console import Console
from .detect import detect_language
from .docmodel import count_words
from .engine import LANGUAGES, language_name
from .extract import extract
from .notation import NOTATION_STYLES
from .service import (Settings, book_estimate, copy_used, downloads_size, load_settings, prepare, read_anew,
                      remove_downloads, saved_ids, translate_pdf, unreadable)

DOWNLOAD_GB = 5  # the engine and the model, about
DONE, FAILED, REFUSED, STOPPED = 0, 1, 2, 130  # exit codes


class Refused(Exception):
    """What was asked cannot be done as asked (no such file, a wrong option); the message says why."""


class NotReady(Exception):
    """The engine could not be got ready: no book can be translated."""


# --- progress --------------------------------------------------------------------------------------------------------
def _progress_printer(say: Console):
    start, first = time.monotonic(), None

    def show(done, total):
        nonlocal first
        if first is None:
            first = done  # blocks already done before this run (resume, code)
        elapsed = time.monotonic() - start
        rate = (done - first) / elapsed if elapsed > 0 else 0
        # Like the window: only once enough parts are done for the speed to mean something.
        eta = (f", about {int((total - done) / rate // 60) + 1} min left" if done - first >= 20 and done < total
               else "")
        say.progress("blocks", f"Translated {done}/{total} blocks{eta}", last=done == total)

    return show


def _stage_printer(say: Console):
    names = {"styles": "Placing bold, italic and colour", "pdf": "Writing the PDF", "epub": "Writing the EPUB"}

    def show(stage: str, done: int, total: int):
        if done <= 1:
            say.end_line()  # on a line of its own
        say.progress(stage, names[stage] + (f" {done}/{total}" if total else "..."))

    return show


def _download_printer(say: Console):
    def show(stage, done, total):
        if total > 1:
            say.progress(stage, f"{stage}: {done / 2**20:,.0f} / {total / 2**20:,.0f} MB", last=done >= total)
        elif stage == "speed test" and done == 0:
            say.note("Measuring speed (about a minute)...")
    return show


# --- the computer ----------------------------------------------------------------------------------------------------
def _ready_settings(say: Console) -> Settings:
    s = load_settings()
    if s and s.is_current():
        return s
    say.note(f"First run: getting Ratica ready. This downloads about {DOWNLOAD_GB} GB once.")
    try:
        return prepare(on_progress=_download_printer(say), log=say.note)
    except Exception as e:
        raise NotReady(f"Ratica could not be got ready: {_said(e)}") from e


def setup_command(a) -> int:
    s = load_settings()
    if not (s and s.is_current()):
        a.say.note(f"This downloads about {DOWNLOAD_GB} GB once; stopped half way, it goes on from there.")
    prepare(on_progress=_download_printer(a.say), log=a.say.note)
    return DONE


def info_command(a) -> int:
    hw = hardware.probe()
    s = load_settings()
    print(f"Ratica {__version__}")
    print(f"System: {hw['system']} {hw['machine']}")
    cards = [g["name"] + (f" ({g['total_mib']} MiB)" if g["total_mib"] else "") for g in hw["nvidia"]]
    print(f"NVIDIA GPUs: {', '.join(cards) or 'none'}")
    print(f"Backend: {s.backend if s else hw['backend']}")
    print(json.dumps(s.__dict__, indent=1) if s else "Not set up yet: run `ratica setup`.")
    print(f"Data folder: {paths.data_dir()}")
    return DONE


def languages_command(a) -> int:
    for code, name in sorted(LANGUAGES.items(), key=lambda item: item[1]):
        print(f"{code}  {name}")
    return DONE


def fonts_command(a) -> int:
    _print_board_fonts()
    return DONE


def doctor_command(a) -> int:
    """What Ratica works with on this computer: what is there, and what each missing thing costs."""
    s = load_settings()
    free = shutil.disk_usage(paths.data_dir()).free / 1e9
    if s and s.is_current():
        print(f"Engine and model: ready ({s.backend}, {downloads_size() / 1e9:.1f} GB)")
    else:
        print(f"Engine and model: not ready; `ratica setup` downloads them (about {DOWNLOAD_GB} GB)")
        if free < DOWNLOAD_GB + 1:
            print("  There is not enough free disk space for them")
    print(f"Free disk space: {free:.1f} GB in {paths.data_dir()}")
    _print_scan_readers()
    model = diagram_ocr.model_path()
    if model.is_file():
        print(f"Diagrams printed as pictures are read with {model}")
    else:
        print(f"Diagrams printed as pictures stay pictures: no piece model at {model} (see ChessVisionOFF)")
    print(f"Chess diagram fonts: {', '.join(boardfonts.installed()) or 'none found'}")
    return DONE


def clean_command(a) -> int:
    size = downloads_size()
    if not size:
        a.say.note("There is no downloaded engine or model to delete.")
        return DONE
    what = f"the translation engine and AI model Ratica downloaded ({size / 1e9:.1f} GB)"
    if not a.yes:
        if sys.stdin is None or not sys.stdin.isatty():
            raise Refused(f"this deletes {what}; give --yes to go ahead")
        print(f"Delete {what}? Your PDFs and translated books are not affected. [y/N] ", end="", file=sys.stderr,
              flush=True)
        answer = sys.stdin.readline()
        if not answer:  # NUL counts as a terminal on Windows, but nobody is there
            a.say.note("")
            raise Refused(f"this deletes {what}; give --yes to go ahead")
        if answer.strip().lower() not in ("y", "yes"):
            a.say.note("Nothing was deleted.")
            return DONE
    left = remove_downloads()
    if left:
        a.say.error("some files are in use and could not be deleted. Close Ratica's other windows and try again:\n"
                    + "\n".join(f"  {f}" for f in left))
        return FAILED
    a.say.note(f"Deleted {what}. They are downloaded again the next time they are needed.")
    return DONE


def _print_board_fonts():
    """The diagram fonts installed, each with the frames it draws."""
    found = boardfonts.installed()
    if not found:
        print("No chess diagram font found. Install one (Chess Merida, for example) or give a font file with "
              "--diagram-font.")
    for name, path in found.items():
        font = boardfonts.load(path)
        styles = ", ".join(f"{style} frame" + (" with coordinates" if coords else "")
                           for style, coords in font.frames.items() if style != boardfonts.NO_FRAME)
        print(f"{name}  ({path}): {styles}, or no frame")


def _print_scan_readers():
    """Whether scanned pages can be read, and their figurines."""
    tesseract = textocr.find_tesseract()
    if tesseract:
        print(f"Scanned pages without a text layer are read with {tesseract}")
        print(f"  Languages it has data for: {', '.join(_scan_languages(tesseract)) or 'none'}")
        glyphs, meta = glyph_ocr.model_paths()
        if glyphs.is_file() and meta.is_file():
            print(f"Their figurines are read with {glyphs}")
        else:
            print(f"Their figurines are read as Tesseract reads them (often as letters): no glyph model at {glyphs} "
                  f"and {meta.name} (see ChessVisionOFF)")
    else:
        print("Scanned pages without a text layer cannot be read: Tesseract is not installed "
              "(set RATICA_TESSERACT to its program if it is)")


def _scan_languages(tesseract) -> list[str]:
    """Ratica's codes of the languages Tesseract has data for; none when it does not run."""
    try:
        installed = textocr.installed_languages(tesseract)
    except (OSError, subprocess.SubprocessError):
        return []
    return sorted(code for code, name in textocr.TESSERACT_LANGS.items() if name in installed)


# --- the books asked for ---------------------------------------------------------------------------------------------
def _books(given: list[str], say: Console) -> list[Path]:
    """The PDFs named, patterns (``*.pdf``) expanded here: Windows leaves that to the program. Among several, those
    Ratica itself made from another one (``book.pt.pdf``) are left out: ``*.pdf`` finds them the second time."""
    found = []
    for name in given:
        matches = [] if Path(name).exists() or not glob.has_magic(name) else sorted(glob.glob(name, recursive=True))
        if glob.has_magic(name) and not matches and not Path(name).exists():
            raise Refused(f"{name}: no file matches")
        found += [Path(m) for m in matches or [name]]
    books = list({os.path.normcase(p.resolve()): p for p in reversed(found)}.values())[::-1]
    if len(given) == 1 and found == [Path(given[0])]:  # one book, by its name
        return books
    own = [p for p in books if _made_by_ratica(p)]
    for p in own:
        say.note(f"Leaving out {p}: Ratica made it")
    if len(own) == len(books):
        raise Refused("these are all files Ratica made; name one alone to use it")
    return [p for p in books if p not in own]


def _made_by_ratica(pdf: Path) -> bool:
    """Whether ``pdf`` is a translation (its job's folder is beside it) or a copy from ``ratica ocr`` (its book is)."""
    if pdf.with_name(f"{pdf.stem}.ratica").is_dir():
        return True
    book = re.fullmatch(r"(.+?)(\.p[\d_-]+)?\.ocr", pdf.stem)
    return bool(book) and pdf.with_name(f"{book[1]}.pdf").exists()


def _openable(pdf: Path):
    """Refuse a PDF that is not there or cannot be read."""
    if not pdf.exists():
        raise Refused(f"{pdf} not found")
    if problem := unreadable(pdf):
        raise Refused(problem)


def _said(e: Exception) -> str:
    return str(e) or type(e).__name__


def _unexpected(say: Console, e: Exception):
    """Tell of an error; where it came from goes to a log, for a bug report."""
    say.error(_said(e))
    trace = "".join(traceback.format_exception(e))
    say.detail(trace)
    try:
        log = paths.logs_dir() / "command-line-error.log"
        log.write_text(trace, encoding="utf-8")
        say.note(f"Details: {log}")
    except OSError:  # a full disk, perhaps the error itself
        pass


def _each(a, books: list[Path], work) -> int:
    """``work(a, pdf) -> dict`` for every book; one that fails does not stop the others. With ``--json``, what came of
    each is printed at the end, also when stopped."""
    records, code = [], DONE
    try:
        for n, pdf in enumerate(books, start=1):
            a.say.new_work()
            if len(books) > 1:
                a.say.note(f"[{n}/{len(books)}] {pdf}")
            record = {"book": str(pdf), "status": "stopped"}
            records.append(record)
            try:
                record.update({"status": "done", **work(a, pdf)})
            except Refused as e:
                a.say.error(str(e))
                record.update(status="failed", error=str(e))
                code = REFUSED if len(books) == 1 else FAILED
            except NotReady as e:  # nor would the next book go better
                _unexpected(a.say, e)
                record.update(status="failed", error=str(e))
                code = FAILED
                break
            except Exception as e:
                _unexpected(a.say, e)
                record.update(status="failed", error=_said(e))
                code = FAILED
            if record["status"] == "stopped" or (a.stop and n < len(books)):
                raise KeyboardInterrupt
    finally:
        records += [{"book": str(pdf), "status": "not started"} for pdf in books[len(records):]]
        if len(books) > 1:
            _say_summary(a.say, records)
        if a.json:
            a.say.result(json.dumps(records, indent=1))  # in ASCII: any console or pipe can carry it
    return code


def _say_summary(say: Console, records: list[dict]):
    done = sum(r["status"] == "done" for r in records)
    say.note(f"{done} of {len(records)} books done")
    for r in records:
        if r["status"] != "done":
            say.note(f"  {r['status']}: {r['book']}" + (f" ({r['error']})" if r.get("error") else ""))


# --- check -----------------------------------------------------------------------------------------------------------
def check_command(a) -> int:
    return _each(a, _books(a.pdf, a.say), _check)


def _check(a, pdf: Path) -> dict:
    """What ``translate`` would find in the book, told without reading scans, downloading or translating."""
    _openable(pdf)
    used = copy_used(pdf, Path(a.out) if a.out else pdf.parent, a.to) if a.to else ""
    ready = textocr.ready(pdf, used)  # the copy ``translate`` would go on from
    with pymupdf.open(pdf) as doc:
        pages = doc.page_count
        unread = 0 if ready else max(len(textocr.unread_pages(doc)), textocr.pending(pdf, used))
    book = extract(ready or pdf)
    todo = [b for b in book.blocks if b.translatable]
    source = a.source if a.source != "auto" else _detected(book) if todo else None
    facts = {"pages": pages, "scanned_pages_to_read": unread, "can_read_scans": textocr.find_tesseract() is not None,
             "source": source, "paragraphs": len(todo), "words": sum(count_words(b.text) for b in todo),
             "diagrams": sum(b.kind == "diagram" for b in book.blocks), "warnings": book.warnings}
    settings = load_settings()
    if a.to and source:
        done = saved_ids(pdf, Path(a.out) if a.out else pdf.parent, source, a.to, settings)
        facts["paragraphs_translated"] = sum(b.id in done for b in todo)
    else:
        done = frozenset()
    timed = todo and not unread and settings and (settings.words_per_second or settings.real_words_per_second)
    facts["minutes"] = max(1, round(book_estimate(book, settings, done) / 60)) if timed else None
    if not a.json:
        _say_facts(a, pdf, facts)
    return facts


def _say_facts(a, pdf: Path, facts: dict):
    lines = [str(pdf), f"  Pages: {facts['pages']}"]
    if facts["scanned_pages_to_read"]:
        lines.append(f"  Scanned pages to read: {facts['scanned_pages_to_read']} ("
                     + ("`ratica translate` or `ratica ocr` reads them" if facts["can_read_scans"]
                        else "they cannot be read: Tesseract is not installed") + ")")
    if facts["source"]:
        lines.append(f"  Language: {language_name(facts['source'])}" + ("" if a.source != "auto" else " (detected)"))
        if facts["source"] == a.to:
            lines.append("  It is already in the language asked for")
    lines.append(f"  To translate: {facts['words']:,} words in {facts['paragraphs']:,} paragraphs")
    if facts.get("paragraphs_translated"):
        lines.append(f"  Translated before: {facts['paragraphs_translated']:,} paragraphs")
    if facts["diagrams"]:
        lines.append(f"  Chess diagrams: {facts['diagrams']:,}")
    if facts["minutes"]:
        lines.append(f"  Estimated time on this computer: about {facts['minutes']} min")
    elif facts["scanned_pages_to_read"]:
        lines.append("  Estimated time: known once the scanned pages are read")
    elif facts["paragraphs"]:
        lines.append("  Estimated time: known after `ratica setup` measures this computer")
    a.say.result("\n".join([*lines, *(f"  Warning: {w}" for w in facts["warnings"])]))


# --- ocr -------------------------------------------------------------------------------------------------------------
def ocr_command(a) -> int:
    return _each(a, _books(a.pdf, a.say), _ocr)


def _ocr(a, pdf: Path) -> dict:
    """The book, or some pages of it, with the scanned ones read: written as a PDF or as plain text."""
    _openable(pdf)
    with pymupdf.open(pdf) as doc:
        pages = _pages(a.pages, doc.page_count) if a.pages else None
        scans = set(textocr.textless_scans(doc))
        copy = textocr.ready(pdf, "") if pages is None else None  # read before, for a translation or by this command
        whole = pages is None and bool(copy not in (None, pdf) or textocr.unread_pages(doc))  # read as for translation
        wanted = list(range(doc.page_count)) if pages is None else pages
    to_read = [i for i in wanted if i in scans]
    if not to_read and not whole and not a.text:
        raise Refused("there is nothing to read: no scanned page without text here (--text writes the text it has)")
    if to_read and not (whole and copy) and textocr.find_tesseract() is None:
        raise Refused("Tesseract is not installed: scanned pages cannot be read (see `ratica doctor`)")
    part = f".p{re.sub(r'[^0-9-]+', '_', a.pages.strip())}" if a.pages else ""
    out = (Path(a.out) if a.out else pdf.parent) / f"{pdf.stem}{part}.ocr{'.txt' if a.text else '.pdf'}"
    if out.exists() and not a.force:
        raise Refused(f"{out} is there already; give --force to write over it")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        read = _read_pages(a, pdf, wanted, to_read, whole, Path(tmp) / "pages.pdf")
        failed = [wanted[i] + 1 for i in textocr.failed_pages(read)] if to_read else []
        if failed:
            a.say.warning(f"these pages could not be read and have no text: {', '.join(map(str, failed))}")
        half = out.with_name(f"{out.stem}.writing{out.suffix}")
        try:
            if a.text:
                half.write_text(_plain_text(extract(read), wanted), encoding="utf-8")
            else:
                shutil.copyfile(read, half)
            half.replace(out)
        finally:
            half.unlink(missing_ok=True)
    if not a.json:
        a.say.result(str(out))
    return {"output": str(out), "pages": len(wanted), "pages_read": len(to_read) - len(failed), "pages_failed": failed}


def _read_pages(a, pdf: Path, wanted: list[int], to_read: list[int], whole: bool, place: Path) -> Path:
    """A PDF of the pages ``wanted`` with their text: the copy kept for the translation (``whole``), or ``place``."""
    def progress(done, total):
        a.say.progress("ocr", f"Read {done}/{total} pages", last=done == total)

    if whole:
        read = textocr.readable(pdf, a.source, on_progress=progress)
        read = None if read == pdf else read
    elif to_read:
        read = textocr.searchable(pdf, a.source, on_progress=progress, only=wanted, out=place)
    else:
        with pymupdf.open(pdf) as doc:
            doc.select(wanted)
            doc.save(place)
        read = place
    if read is None:
        raise Refused("Tesseract has no language data: scanned pages cannot be read")
    return read


def _pages(text: str, count: int) -> list[int]:
    """The pages (0-based, in the book's order) of "10-20,25,30-": numbers from 1, as a PDF reader counts them."""
    found = set()
    for part in text.split(","):
        m = re.fullmatch(r"\s*(\d+)\s*(?:(-)\s*(\d*)\s*)?", part)
        if not m:
            raise Refused(f"--pages: '{part.strip()}' is not a page or a range (write 10-20,25)")
        first = int(m[1])
        last = int(m[3]) if m[3] else count if m[2] else first
        if not 1 <= first <= last <= count:
            raise Refused(f"--pages: there is no {part.strip()} in this PDF of {count} pages")
        found.update(range(first - 1, last))
    return sorted(found)


def _plain_text(book, pages: list[int]) -> str:
    """The text as the translation would get it, page by page, with the numbers the pages have in the whole book."""
    texts: dict[int, list[str]] = {n: [] for n in range(1, len(pages) + 1)}
    for b in book.blocks:
        text = f"[diagram {b.fen}]" if b.fen else f"{b.marker} {b.text}".strip()
        if text:
            texts.setdefault(b.page, []).append(text)
    return "\n\n".join("\n\n".join([f"=== Page {pages[n - 1] + 1} ===", *found]) for n, found in texts.items()) + "\n"


# --- translate -------------------------------------------------------------------------------------------------------
def translate_command(a) -> int:
    books = _books(a.pdf, a.say)
    _check_options(a, len(books))
    try:
        a.keep_terms = _keep_terms(a)
    except keeplist.KeepListError as e:
        raise Refused(str(e)) from e
    return _each(a, books, _translate)


def _translate(a, pdf: Path) -> dict:
    _openable(pdf)
    book = _read_book(a, pdf)
    if not any(b.translatable for b in book.blocks):
        raise Refused("there is no text to translate in this PDF")
    source = _source(a, book)
    if source == a.to:
        raise Refused(f"the book is already in {language_name(source)} (if it is not, give its language with --source)")
    settings = _settings(a, book, pdf, source)
    a.say.detail(f"Engine: {a.server_url or settings.server} ({settings.backend}), {settings.slots} paragraphs at once")
    with _Pause() as pause:
        result = translate_pdf(pdf, a.to, settings, out_dir=a.out, source=source, server_url=a.server_url,
                               keep_terms=a.keep_terms, on_progress=_progress_printer(a.say), should_stop=pause.asked,
                               on_stage=_stage_printer(a.say), reflow_pdf=a.reflow,
                               notation_style=a.notation, diagram_font=a.diagram_font or "", ocr=not a.no_ocr,
                               diagram_frame=a.diagram_frame, diagram_coordinates=not a.no_diagram_coordinates,
                               book=book, review=a.review, redo_where=a.redo_where or "")
    files = {kind: str(result[kind]) for kind in ("pdf", "epub", "report", "pairs") if result.get(kind)}
    if files:
        _say_written(a, files)
    a.say.detail(f"Translated in {result.get('seconds', 0):.0f} s")
    if not result.get("finished", True):
        return {"status": "stopped", "source": source}
    a.stop = pause.asked()  # it was done all the same, but the next book is not to begin
    return {"source": source, "files": files}


class _Pause:
    """While a book is translated, the first Ctrl+C asks for a pause (the paragraphs under way are finished and
    saved); another one stops at once."""

    def __enter__(self):
        self._asked = threading.Event()
        self._before = None
        if threading.current_thread() is threading.main_thread():
            self._before = signal.signal(signal.SIGINT, self._ask)
        return self

    def _ask(self, *_):
        self._asked.set()
        signal.signal(signal.SIGINT, signal.default_int_handler)
        try:  # not ``print``: the signal may have come in the middle of one
            os.write(2, b"\nStopping once the paragraphs under way are done (Ctrl+C again stops now)...\n")
        except OSError:
            pass

    def asked(self) -> bool:
        return self._asked.is_set()

    def __exit__(self, *_):
        if self._before is not None:
            signal.signal(signal.SIGINT, self._before)


def _check_options(a, books: int):
    if a.to not in LANGUAGES:
        a.say.warning(f"'{a.to}' is not a language Ratica knows; the model is asked for it as it is "
                      "(`ratica languages` lists the codes)")
    if bool(a.llama_server) != bool(a.model):
        raise Refused("--llama-server and --model go together: the engine's program and the model it runs")
    if a.review:
        if books > 1:
            raise Refused("--review is the corrected CSV of one book: give that book alone")
        try:
            pairs.read_reviewed(a.review)
        except ValueError as e:
            raise Refused(str(e)) from e
    if a.redo_where:
        try:
            re.compile(a.redo_where)
        except re.error as e:
            raise Refused(f"--redo-where: not a regular expression ({e})") from e
    if a.diagram_font and boardfonts.find(a.diagram_font) is None:
        names = ", ".join(boardfonts.installed()) or "none installed"
        raise Refused(f"no chess diagram font '{a.diagram_font}' (found: {names})")


def _keep_terms(a) -> list[str]:
    """The names typed (--keep) and those of the files given (--keep-file)."""
    keep = keeplist.parse_text(a.keep or "")
    for name in a.keep_file or []:
        keep = keeplist.unique([*keep, *keeplist.read_file(name)])
    return keep


def _read_book(a, pdf: Path):
    """The book, its scanned pages read with Tesseract first (unless --no-ocr); its warnings said."""
    text_pdf = pdf if a.no_ocr else _read_scans(a, pdf)
    if text_pdf != pdf and (failed := textocr.unread(text_pdf)):
        a.say.warning(f"{len(failed)} pages could not be read and are left out (--reread tries them again)")
    book = extract(text_pdf)
    for warning in book.warnings:
        a.say.warning(warning)
    return book


def _read_scans(a, pdf: Path) -> Path:
    """The PDF with the text of its scanned pages: the copy the translation goes on from, or a new one (--reread)."""
    out = Path(a.out) if a.out else pdf.parent
    again = a.reread is True and _read_again(a, pdf)
    used = "" if again else copy_used(pdf, out, a.to)
    if a.reread is False and (reread.chosen(pdf) == copies.REREAD or copies.is_reread(used)):
        reread.choose(pdf, False)
        if copies.is_reread(used):
            read_anew(pdf, out, a.to)
            used = ""
    if pending := textocr.pending(pdf, used):
        a.say.note(f"Reading {pending} scanned pages with Tesseract (once: the result is kept)…")
    text_pdf = textocr.readable(pdf, a.source, used=used, again=again,
                                on_progress=lambda d, t: a.say.progress("ocr", f"Read {d}/{t} pages", last=d == t))
    if again:
        read_anew(pdf, out, a.to)
    return text_pdf


def _read_again(a, pdf: Path) -> bool:
    """--reread: the pages with no text are to be read again, and those with a text layer when a trial says they are worth
    it. False: there is nothing to read again."""
    result = reread.trial(pdf, a.source)
    with pymupdf.open(pdf) as doc:
        unread = bool(textocr.unread_pages(doc))
    if result.missing:
        what = {reread.TESSERACT: "Tesseract", reread.GLYPHS: "the glyph model (see `ratica doctor`)",
                reread.LANGUAGE: f"Tesseract's data for {language_name(result.lang)}"}[result.missing]
        a.say.warning(f"the text layer is kept: to read the pages again {what} is missing")
        return unread and result.missing != reread.TESSERACT
    if result.pages:
        a.say.note(f"On {reread.TRIAL_PAGES} pages tried, the text layer has {result.before} whole moves and a new "
                   f"reading {result.after}: "
                   + ("the book is read again" if result.better else "the text layer is kept"))
        if result.family:  # too few moves on the pages tried say nothing for good
            reread.choose(pdf, result.better, result)
    return result.better or unread


def _detected(book) -> str:
    sample = " ".join(b.text for b in book.blocks if b.translatable)[:20000]
    return detect_language(sample) or "en"


def _source(a, book) -> str:
    """The language the book is in: as given, or detected from its text."""
    if a.source != "auto":
        return a.source
    source = _detected(book)
    a.say.note(f"Source language: {language_name(source)} (detected; use --source to change it)")
    return source


def _settings(a, book, pdf: Path, source: str) -> Settings:
    """The engine: a server of its own (--server-url), one given (--llama-server, --model), or Ratica's."""
    if a.server_url:
        return Settings("external", "", "", a.slots or 1, 0, "")
    if a.llama_server and a.model:
        return Settings("cpu" if a.cpu else "gpu", a.llama_server, a.model, a.slots or 1, 0, "")
    settings = _ready_settings(a.say)
    if a.slots:
        settings.slots = a.slots
    done = saved_ids(pdf, Path(a.out) if a.out else pdf.parent, source, a.to, settings)
    minutes = book_estimate(book, settings, done) / 60
    a.say.note(f"Estimated time on this computer: about {max(1, round(minutes))} min")
    return settings


def _say_written(a, files: dict[str, str]):
    notes = {"report": "where the translation needs a look", "pairs": "translation pairs for the PGN Tradutor Pro"}
    a.say.note("Written" + "".join(f"; {Path(files[k]).name}: {note}" for k, note in notes.items() if k in files))
    if not a.json:
        for path in files.values():
            a.say.result(path)


def _language(code: str) -> str:
    """A language code as given (--to pt-BR, --source EN) in Ratica's form: its glossary, corrections and
    contractions go by "pt", "en". The region goes (pt-BR is Ratica's "pt", Brazilian Portuguese), but not
    Chinese's: zh-TW is not Ratica's Simplified "zh". A code Ratica has no name for is asked for as it is."""
    code = code.strip().replace("_", "-").lower()
    base = code.split("-")[0]
    return base if code not in LANGUAGES and base in LANGUAGES and base != "zh" else code


# --- the program -----------------------------------------------------------------------------------------------------
COMMANDS = {"setup": setup_command, "check": check_command, "translate": translate_command, "ocr": ocr_command,
            "languages": languages_command, "fonts": fonts_command, "doctor": doctor_command, "info": info_command,
            "clean": clean_command}


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ratica", description="Translate PDF books on your own computer.")
    ap.add_argument("--version", action="version", version=f"ratica {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    loud = common.add_mutually_exclusive_group()
    loud.add_argument("-q", "--quiet", action="store_true", help="say only warnings, errors and results")
    loud.add_argument("-v", "--verbose", action="store_true", help="say more, with the details of an error")
    books = argparse.ArgumentParser(add_help=False, parents=[common])
    books.add_argument("pdf", nargs="+", help="one or more PDFs; patterns such as *.pdf work too")
    books.add_argument("--json", action="store_true", help="print what came of each book as JSON (on stdout)")

    sub.add_parser("setup", parents=[common],
                   help=f"download the engine and model (about {DOWNLOAD_GB} GB) and measure this computer's speed")
    c = sub.add_parser("check", parents=[books], help="tell a book's pages, language, scanned pages and the time it "
                                                      "takes, without translating it")
    c.add_argument("--to", type=_language, help="target language code: count what is translated already")
    c.add_argument("--source", default="auto", type=_language,
                   help="source language code (default: detected from the book)")
    c.add_argument("--out", help="output folder of the translation, if it is not next to the PDF")
    _add_translate(sub.add_parser("translate", parents=[books], help="translate PDFs into PDF + EPUB"))
    o = sub.add_parser("ocr", parents=[books], help="read the scanned pages of a PDF with Tesseract, without "
                                                    "translating: writes <book>.ocr.pdf, or .ocr.txt with --text")
    o.add_argument("--text", action="store_true", help="write the text alone, page by page, as the translation gets it")
    o.add_argument("--pages", help="only these pages, e.g. 10-20,25 (counted from 1, as a PDF reader does)")
    o.add_argument("--source", default="auto", type=_language,
                   help="language the book is in (default: told from a few pages)")
    o.add_argument("--out", help="output folder (default: next to the PDF)")
    o.add_argument("--force", action="store_true", help="write over the file of an earlier run")
    sub.add_parser("languages", parents=[common], help="list the languages and their codes")
    sub.add_parser("fonts", parents=[common], help="list the chess diagram fonts found on this computer")
    sub.add_parser("doctor", parents=[common], help="tell what is installed and what is missing: engine, disk space, "
                                                    "Tesseract, models, fonts")
    sub.add_parser("info", parents=[common], help="show hardware and settings (useful for bug reports)")
    d = sub.add_parser("clean", parents=[common], help="delete the downloaded engine and model; your books stay")
    d.add_argument("-y", "--yes", action="store_true", help="do not ask first")
    return ap


def _add_translate(t: argparse.ArgumentParser):
    t.add_argument("--to", required=True, type=_language,
                   help="target language code, e.g. tr, de, zh (`ratica languages` lists them)")
    t.add_argument("--source", default="auto", type=_language,
                   help="source language code (default: detected from the book)")
    t.add_argument("--out", help="output folder (default: next to the PDF); a book named like another one "
                                    "already translated there gets \"name (2)\" and so on")
    t.add_argument("--keep", help="comma-separated names that must not be translated")
    t.add_argument("--keep-file", action="append", metavar="FILE",
                   help="a list of names that must not be translated: .txt (one per line), .csv, .xlsx, .ods or "
                        ".json (may be given more than once)")
    t.add_argument("--slots", type=int, help="paragraphs translated at once (default: measured)")
    t.add_argument("--reflow", action="store_true",
                   help="typeset a new PDF instead of keeping the original page layout")
    t.add_argument("--notation", choices=NOTATION_STYLES, default="original",
                   help="chess books: write the pieces of the moves as in the book (default), in the target "
                        "language's letters (Nf3 -> Cf3) or as figurines (Nf3 -> ♘f3)")
    t.add_argument("--diagram-font", metavar="FONT",
                   help="chess books: in the EPUB and the reflowed PDF, set the diagrams in this diagram font "
                        "(merida, leipzig… or a .ttf file) instead of pictures: the files get much smaller. "
                        "`ratica fonts` lists the fonts found")
    t.add_argument("--diagram-frame", choices=boardfonts.FRAME_STYLES, default=boardfonts.FRAME_STYLES[0],
                   help="with --diagram-font: the frame round the board, double (default), single or none; a font "
                        "that does not draw the single frame keeps the double one")
    t.add_argument("--no-diagram-coordinates", action="store_true",
                   help="with --diagram-font: no coordinates (a-h, 1-8) along the board. They are drawn by default "
                        "when the font has them; with no frame there are none")
    t.add_argument("--review", metavar="CSV",
                   help="the book's pairs CSV (<book>.<lang>.csv) corrected by a reviewer: its translations take the "
                        "place of the model's in the PDF and the EPUB, and stay when the book is translated again. "
                        "Give the options of the first translation; with nothing else left, no engine is started")
    t.add_argument("--redo-where", metavar="REGEX",
                   help="translate again the paragraphs whose text or translation matches this regular expression "
                        "(a wrong word the model used, say); the rest of a book translated before is kept")
    t.add_argument("--no-ocr", action="store_true",
                   help="scanned books: do not read the pages that have no text layer with Tesseract")
    t.add_argument("--reread", action=argparse.BooleanOptionalAction, default=None,
                   help="scanned books: read the pages again, with this version of Ratica if an earlier one read them, "
                        "or in place of a text layer whose figurines are garbled, when a trial on a few pages reads many "
                        "more moves; --no-reread goes back to the scan's own text layer")
    adv = t.add_argument_group("advanced: use your own engine")
    adv.add_argument("--server-url", help="URL of a running llama-server")
    adv.add_argument("--llama-server", help="path to a llama-server executable")
    adv.add_argument("--model", help="path to a .gguf model")
    adv.add_argument("--cpu", action="store_true", help="with --llama-server: do not use the GPU")


def main(argv=None) -> int:
    # A console that cannot write a letter (cp1252, redirected on Windows) shows "?" rather than stop.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    a = _parser().parse_args(argv)
    a.say, a.stop = Console(a.quiet, a.verbose), False
    try:
        if a.command in ("setup", "translate", "clean"):
            lifeline.kill_orphans(paths.engines_dir())  # engines left behind by an earlier crash
        return COMMANDS[a.command](a)
    except Refused as e:
        a.say.error(str(e))
        return REFUSED
    except KeyboardInterrupt:
        a.say.note({"translate": "Stopped. What was done is saved: run the same command again to go on.",
                    "setup": "Stopped. Run `ratica setup` again to go on with the download."}.get(a.command, "Stopped."))
        return STOPPED
    except Exception as e:
        _unexpected(a.say, e)
        return FAILED


if __name__ == "__main__":
    sys.exit(main())
