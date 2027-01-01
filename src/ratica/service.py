"""High-level operations shared by the command line and the GUI.

``prepare`` gets the machine ready (hardware probe, downloads, speed test) and saves the
result; ``translate_pdf`` runs one book from start, or from where it paused, to PDF + EPUB.
"""
import hashlib
import itertools
import json
import os
import shutil
import time
from functools import partial
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import pymupdf

from . import boardfonts, copies, diagram_ocr, hardware, install, paths, styles, textocr
from .docmodel import Book, count_words
from .engine import Engine, EngineConfig, made_with, make_translator
from .extract import extract
from .layout import write_layout_pdf
from .contractions import contract_all
from .notation import localise_all
from . import pairs as translation_pairs
from . import terms as own_terms
from .queue import JobStore, TextRefused, translate_book
from .render import write_epub, write_pdf
from .report import write_report
from .tune import measure


@dataclass
class Settings:
    backend: str
    server: str
    model: str
    slots: int
    words_per_second: float
    llama_build: str
    seconds_per_block: float = 0  # fixed cost of each request, measured on short texts
    real_words_per_second: float = 0  # learned from whole books; beats the short speed test once known

    def is_current(self) -> bool:
        return (self.llama_build == install.LLAMA_BUILD and Path(self.server).exists()
                and Path(self.model).exists())

    def engine_config(self) -> EngineConfig:
        return EngineConfig(server=Path(self.server), model=Path(self.model), slots=self.slots,
                            gpu=self.backend != "cpu")


def load_settings(path=None) -> Settings | None:
    path = Path(path or paths.config_path())
    try:
        return Settings(**json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


def save_settings(s: Settings, path=None):
    Path(path or paths.config_path()).write_text(json.dumps(asdict(s), indent=1), encoding="utf-8")


def estimate_seconds(book: Book, words_per_second: float, done_ids=frozenset(), seconds_per_block: float = 0) -> float:
    """Words over measured speed, plus a fixed cost per paragraph (books have many short ones)."""
    todo = [b for b in book.blocks if b.translatable and b.id not in done_ids]
    return sum(count_words(b.text) for b in todo) / words_per_second + len(todo) * seconds_per_block


ENGINE_START_SECONDS = 45  # loading the model before the first paragraph
REAL_TEXT_FACTOR = 1.25  # real books translate ~20-25% slower than the calibration text (longer paragraphs)


def book_estimate(book: Book, settings: Settings, done_ids=frozenset()) -> float:
    """Seconds this computer needs for the rest of ``book``, as shown to the user before starting."""
    if settings.real_words_per_second:  # measured on real books: already includes every overhead
        return estimate_seconds(book, settings.real_words_per_second, done_ids) + ENGINE_START_SECONDS
    work = estimate_seconds(book, settings.words_per_second, done_ids, settings.seconds_per_block)
    return work * REAL_TEXT_FACTOR + ENGINE_START_SECONDS


LEARN_MIN_WORDS = 2000  # shorter runs say little about sustained speed


def learn_speed(settings: Settings, words: int, seconds: float) -> Settings:
    """Fold the speed of a finished translation into the settings (averaged with earlier books)."""
    observed = words / max(seconds, 1)
    old = settings.real_words_per_second
    return replace(settings, real_words_per_second=round((old + observed) / 2 if old else observed, 2))


def prepare(on_progress=None, should_stop=None, log=print) -> Settings:
    """Download what this machine needs and measure its speed. Safe to call again: finished steps are skipped."""
    progress = on_progress or (lambda stage, done, total: None)
    hw = hardware.probe()
    (paths.logs_dir() / "hardware.json").write_text(json.dumps(hw, indent=1), encoding="utf-8")
    log(f"Hardware: {hw['system']} {hw['machine']}, "
        f"{', '.join(g['name'] for g in hw['nvidia']) or 'no NVIDIA GPU'} -> {hw['backend']}")

    model = install.install_model(lambda d, t: progress("model", d, t), should_stop)
    # Try the best engine first; fall back if it cannot start (for example, an old driver). A download that fails
    # (the network dropped, or it was stopped) stops setup instead, which goes on from there the next time: it says
    # nothing of the engine.
    order = {"cuda": ["cuda", "vulkan", "cpu"], "vulkan": ["vulkan", "cpu"], "metal": ["metal", "cpu"],
             "cpu": ["cpu"]}[hw["backend"]]
    last_error = None
    for backend in order:
        server = install.install_engine(hw["system"], backend, lambda d, t: progress("engine", d, t), should_stop)
        try:
            cfg = EngineConfig(server=server, model=model, gpu=backend != "cpu")
            progress("speed test", 0, 1)
            result = measure(cfg, log_path=paths.logs_dir() / f"speedtest-{backend}.log",
                             on_step=lambda k, wps: log(f"  {k} at once: {wps:.1f} words/s"))
            progress("speed test", 1, 1)
        except (RuntimeError, TimeoutError, OSError, TextRefused) as e:  # refused: it runs, but writes nonsense
            log(f"{backend} did not work ({e}); trying the next option")
            last_error = e
            continue
        s = Settings(backend=backend, server=str(server), model=str(model), slots=result["slots"],
                     words_per_second=round(result["words_per_second"], 2), llama_build=install.LLAMA_BUILD,
                     seconds_per_block=round(result["seconds_per_block"], 3))
        save_settings(s)
        log(f"Ready: {backend}, {s.slots} paragraphs at once, {s.words_per_second:.0f} words/s")
        return s
    raise RuntimeError(f"no engine could start on this computer: {last_error}")


def _downloads() -> list[Path]:
    """What setup downloads: the engines and the models (GGUF files, finished or not, this one or an earlier one).
    The other files of the models folder (the classifiers copied there from ChessVisionOFF) are not downloaded
    again, and stay."""
    models = paths.models_dir()
    return [paths.engines_dir(), paths.data_dir() / "downloads", *(models.glob("*.gguf*") if models.is_dir() else [])]


def _files(path: Path) -> list[Path]:
    return [f for f in path.rglob("*") if f.is_file()] if path.is_dir() else [path] if path.is_file() else []


def copies_size(but: Path | None = None) -> int:
    """Bytes taken by the copies of scanned books that no translation uses (``but``: the one of the open book)."""
    return sum(f.stat().st_size for d in copies.unused(but) for f in _files(d))


def remove_copies(but: Path | None = None):
    """Delete the copies ``copies_size`` counts: those books are read again when they are opened."""
    for d in copies.unused(but):
        copies.drop(d)


def downloads_size() -> int:
    """Bytes taken by the downloaded engine and model."""
    return sum(f.stat().st_size for p in _downloads() for f in _files(p))


def remove_downloads() -> list[Path]:
    """Delete the engine and model (setup downloads them again when needed); the files that could not be, in use by
    another program. Logs are kept for bug reports; translated books and their saved progress live next to the PDFs
    and are not touched."""
    for p in _downloads():
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            _drop(p)
    paths.config_path().unlink(missing_ok=True)
    return [f for p in _downloads() for f in _files(p)]


class OutputNotWritten(OSError):
    """A translated book's file could not be written (another program holds it open, say). The others were
    written, and the translation stays saved."""


def unreadable(pdf: Path, error: Exception | None = None) -> str | None:
    """What to tell of a PDF that cannot be opened, or not read (``error``); None when it opens."""
    try:
        with pymupdf.open(pdf) as doc:
            if doc.needs_pass:
                return ("This PDF cannot be read: it is protected by a password. Open it in a PDF reader, save a "
                        "copy without the password, and choose that copy.")
    except Exception as e:
        error = error or e
    return f"This PDF cannot be read:\n{error}" if error else None


OWNER_FILE = "source.json"  # in a job's folder: the book it belongs to


def _book_id(pdf: Path) -> dict:
    return {"path": os.path.normcase(str(pdf.resolve())),
            "sha1": hashlib.sha1(pdf.read_bytes()).hexdigest()}


def _owner(job: Path) -> dict:
    """The book a job's folder belongs to; {} when it does not say (no record, or one cut off by a crash)."""
    try:
        return json.loads((job / OWNER_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def job_dir(pdf: Path, out_dir: Path, lang: str) -> Path:
    """The folder of ``pdf``'s job in ``out_dir``, which may not be there yet: ``<name>.<lang>.ratica``, or
    ``<name> (2).<lang>.ratica`` and so on when another book of that name has it (one output folder for books of
    many folders). A job belongs to the book at the same path, or to the same file moved elsewhere; a folder that
    does not say its book is taken as it is. The book's output files are named like its folder (see
    ``translate_pdf``). Nothing is written: see ``work_dir``."""
    pdf = Path(pdf)
    me = None
    for n in itertools.count(1):
        d = Path(out_dir) / f"{pdf.stem if n == 1 else f'{pdf.stem} ({n})'}.{lang}.ratica"
        owner = _owner(d)
        if not owner or owner.get("path") == os.path.normcase(str(pdf.resolve())):
            return d
        me = me or _book_id(pdf)
        if owner.get("sha1") == me["sha1"]:
            return d


def work_dir(pdf: Path, out_dir: Path, lang: str) -> Path:
    """``job_dir``, made and marked as the book's."""
    d = job_dir(pdf, out_dir, lang)
    if not _owner(d):
        d.mkdir(parents=True, exist_ok=True)
        (d / OWNER_FILE).write_text(json.dumps(_book_id(Path(pdf))), encoding="utf-8")
    return d


OUTPUTS = {"pdf": ".pdf", "epub": ".epub", "pairs": ".csv", "report": ".review.html"}


def outputs_made(pdf: Path, lang: str) -> dict | None:
    """The files a translation of ``pdf`` made before, beside it, as ``translate_pdf`` tells them; None without a
    PDF and an EPUB."""
    pdf = Path(pdf)
    work = job_dir(pdf, pdf.parent, lang)
    if not work.is_dir():
        return None
    files = {kind: work.with_name(work.name.removesuffix(".ratica") + suffix) for kind, suffix in OUTPUTS.items()}
    found = {kind: f if f.exists() else None for kind, f in files.items()}
    return found if found["pdf"] and found["epub"] else None


def translate_pdf(pdf, lang: str, settings: Settings | None = None, out_dir=None, source: str = "en",
                  server_url: str | None = None, keep_terms=(), on_progress=None, should_stop=None,
                  reflow_pdf: bool = False, notation_style: str = "original", diagram_font: str = "",
                  ocr: bool = True, diagram_frame: str = "double", diagram_coordinates: bool = True,
                  book: Book | None = None, review=None, redo_where: str = "", on_stage=None) -> dict:
    """Translate one PDF. Returns {"finished", "pdf", "epub", "seconds"}; paused jobs resume on the next call.

    The PDF keeps the original page layout unless ``reflow_pdf`` asks for a newly typeset book;
    the EPUB is always reflowed. ``notation_style`` writes the moves' pieces as in the book ("original"), in the
    target language's letters ("letters") or as figurines ("figurine"); see ``notation.localise``.
    ``diagram_font`` (a font name such as "merida", or a font file) sets the diagrams whose position is known in
    that diagram font in the EPUB and the reflowed PDF, instead of as pictures, in ``diagram_frame`` ("double",
    "single" or "none") and with their coordinates if ``diagram_coordinates`` (where the font draws them); see
    ``boardfonts``. Boards printed
    as pictures get their position read too when ChessVisionOFF's piece model is installed; see ``diagram_ocr``.
    A scanned book with no text layer is read with Tesseract first, unless ``ocr`` is False; see ``textocr``.
    ``book`` is the book as ``extract`` read it, when the caller has it already (the window, which shows it): it
    is used if it was read from the same file, and not read again.
    ``review`` is the book's pairs CSV corrected by a reviewer: its translations take the place of the model's
    (see ``JobStore.apply_review``), and the outputs are written again without the engine if nothing else is left.
    ``redo_where``, a regular expression, translates again the blocks whose text or translation matches it (see
    ``JobStore.redo_where``): a book already translated otherwise never changes, its translations kept by hash.
    ``on_stage(stage, done, total)`` tells what is done once all is translated: "styles" (looking for the phrases in
    bold, italic or colour), "pdf" (with its pages, or 0 of 0) and "epub".
    """
    board = _board(diagram_font, diagram_frame, diagram_coordinates)
    pdf = Path(pdf)
    out_dir = Path(out_dir) if out_dir else pdf.parent
    work = work_dir(pdf, out_dir, lang)
    name = work.name.removesuffix(f".{lang}.ratica")  # the book's name, or "name (2)" beside another of that name
    used = copy_used(pdf, out_dir, lang)
    book = _book_to_translate(pdf, source, ocr, should_stop, book, used)
    if book is None:  # paused while reading the scanned pages
        return {"finished": False, "pdf": None, "epub": None, "report": None, "pairs": None, "seconds": 0.0}
    if board is not None:
        diagram_ocr.read_book(book)
    store = JobStore(work / "job.sqlite")
    made = made_with(source, lang, _model_name(settings))
    terms = own_terms.load(source, lang)  # the reader's glossary, which the translator reads too
    if ocr:  # the job goes on from this copy from now on, whatever version of Ratica opens it
        key = copies.key_of(book.source)
        copies.use(key, pdf, work, store.use_copy(key))
    store.load(book, keep_terms, made, terms)  # here: what is left to ask tells whether the engine is needed at all
    if redo_where:
        store.redo_where(redo_where)
    if review:
        store.apply_review(translation_pairs.read_reviewed(review), source, lang)
    to_ask = [src for _, _, src in store.pending()]
    t0 = time.monotonic()

    def run(url, slots):
        return translate_book(book, store, make_translator(url, source, lang), slots=slots, keep_terms=keep_terms,
                              on_progress=on_progress, should_stop=should_stop, made_with=made, terms=terms,
                              on_phrases=partial(on_stage, "styles") if on_stage else None)

    finished = _run_engine(run, settings, server_url, bool(to_ask or store.phrases_to_find(book)), work)
    result = {"finished": finished, "pdf": None, "epub": None, "report": None, "pairs": None,
              "seconds": time.monotonic() - t0}
    if finished:
        store.redone()
        _learn(settings, sum(count_words(src) for src in to_ask), result["seconds"])
        _write_outputs(book, store, result, out_dir / f"{name}.{lang}", source, lang, notation_style,
                       reflow_pdf or book.scanned, board, on_stage)
    store.close()  # the folder can be moved with the book while Ratica is open
    return result


def write_book(pdf, lang: str, book: Book, source: str = "en", out_dir=None, reflow_pdf: bool = False,
               notation_style: str = "original", diagram_font: str = "", diagram_frame: str = "double",
               diagram_coordinates: bool = True, on_stage=None) -> dict:
    """Write the outputs of a translated book again, from the translations saved in its job as they are (corrected
    in the window, say): no engine, and nothing is translated again, whatever the settings are now. ``source``
    counts only for a job that did not record its language. The rest is as in ``translate_pdf``."""
    t0 = time.monotonic()
    board = _board(diagram_font, diagram_frame, diagram_coordinates)
    pdf = Path(pdf)
    out_dir = Path(out_dir) if out_dir else pdf.parent
    work = job_dir(pdf, out_dir, lang)
    store = JobStore(work / "job.sqlite")
    try:
        if not store.is_complete(book):
            raise ValueError("this book is not translated to its end yet")
        if board is not None:
            diagram_ocr.read_book(book)
        result = {"finished": True, "pdf": None, "epub": None, "report": None, "pairs": None, "seconds": 0.0}
        _write_outputs(book, store, result, out_dir / work.name.removesuffix(".ratica"),
                       store.source_language() or source, lang, notation_style, reflow_pdf or book.scanned, board,
                       on_stage)
    finally:
        store.close()
    result["seconds"] = time.monotonic() - t0
    return result


def _board(diagram_font: str, frame: str, coordinates: bool):
    """The diagram font asked for, in its frame and with its coordinates or not; None for pictures."""
    if not diagram_font:
        return None
    board = boardfonts.find(diagram_font)
    if board is None:
        raise ValueError(f"diagram font not found: {diagram_font}")
    return board.styled(frame, coordinates)


def copy_used(pdf: Path, out_dir: Path, lang: str) -> str:
    """The copy of a scanned book its translation in ``out_dir`` was made from (``textocr.readable``'s ``used``); ""
    when there is no translation yet, or the reader asked for the book to be read again (``read_anew``)."""
    db = job_dir(pdf, out_dir, lang) / "job.sqlite"
    if not db.exists():
        return ""
    store = JobStore(db)
    try:
        key = store.copy_used()
    finally:
        store.close()
    if key:  # the job may have been moved since: the copy knows where it is from now on
        copies.use(key, Path(pdf), db.parent)
    if key is None:  # a job of before this was recorded: it used the copy of the version it was made with
        old = textocr.older_copy(pdf)
        key = copies.key_of(old) if old else ""
    return key


def read_anew(pdf: Path, out_dir: Path, lang: str):
    """The book was read again at the reader's request: its translation goes on from the new copy. What was translated
    stays, text by text, and the corrections of the texts that read otherwise now are offered again."""
    db = job_dir(pdf, out_dir, lang) / "job.sqlite"
    if db.exists():
        store = JobStore(db)
        try:
            store.leave_copy()
        finally:
            store.close()


def _book_to_translate(pdf: Path, source: str, ocr: bool, should_stop, book: Book | None, used: str = ""
                       ) -> Book | None:
    """The book with its text: a scan read with Tesseract first. None when stopped while reading it."""
    text_pdf = textocr.readable(pdf, source, should_stop=should_stop, used=used) if ocr else pdf
    if ocr and should_stop and should_stop() and textocr.left_unread(pdf, text_pdf):
        return None
    if book is None or book.source != str(text_pdf):
        book = extract(text_pdf)
    return book


def _model_name(settings: Settings | None) -> str:
    """The model's file name; not known for a server of its own."""
    return Path(settings.model).name if settings and settings.model else ""


def saved_ids(pdf: Path, out_dir: Path, source: str, lang: str, settings: Settings | None) -> set[str]:
    """The blocks of ``pdf`` whose saved translation counts with these settings: with another source language,
    glossary or model than theirs, all but a reviewer's are translated anew."""
    db = job_dir(pdf, out_dir, lang) / "job.sqlite"
    if not db.exists():
        return set()
    store = JobStore(db)
    try:
        return store.reviewed() if store.made_otherwise(made_with(source, lang, _model_name(settings))) else set(
            store.translations())
    finally:
        store.close()


def _run_engine(run, settings: Settings | None, server_url: str | None, needed: bool, work: Path) -> bool:
    """``run(url, slots)`` on the server given, on none when nothing is left to ask, or on the installed engine."""
    if server_url:
        return run(server_url, settings.slots if settings else 1)
    if not needed:  # all of it translated before (written again in another notation, say): no engine to start
        return run("", settings.slots)
    with Engine(settings.engine_config(), log_path=work / "llama-server.log") as engine:
        return run(engine.url, settings.slots)


def _learn(settings: Settings | None, new_words: int, seconds: float):
    """Learn this computer's real speed from whole books run on the installed engine."""
    if settings and settings.llama_build and new_words >= LEARN_MIN_WORDS:
        saved = load_settings() or settings  # what this run alone was given (--slots) is not kept
        save_settings(learn_speed(saved, new_words, seconds))


def _drop(path: Path):
    try:
        path.unlink(missing_ok=True)
    except OSError:  # held by another program, or by the writer that failed
        pass


def _write_outputs(book: Book, store: JobStore, result: dict, stem: Path, source: str, lang: str,
                   notation_style: str, reflow: bool, board, on_stage=None):
    """The PDF, the EPUB, the pairs and the review report, named ``stem`` + their suffix, into ``result``. A file
    that cannot be written does not cost the others; then OutputNotWritten names it. Each is written beside its place
    and put there whole: a program closed half way leaves the file of before, not one that does not open."""
    tell = on_stage or (lambda *_: None)
    saved = store.translations()
    translations = contract_all(localise_all(saved, notation_style, source, lang), lang)
    runs = styles.of_book(book, saved, translations, store.phrases())
    title = " ".join(book.title.split()).casefold()  # the PDF's own, or its first heading (``extract``)
    book.title = next((translations[b.id] for b in book.blocks if b.kind == "heading" and b.id in translations
                       and " ".join(b.text.split()).casefold() == title), book.title)
    unplaced: dict[str, str] = {}
    failed: list[tuple[Path, Exception]] = []

    def write(kind: str, make):
        suffix = OUTPUTS[kind]
        path = stem.with_name(stem.name + suffix)
        half = stem.with_name(f"{stem.name}.writing{suffix}")
        try:
            make(half)
            os.replace(half, path)
            result[kind] = path
        except Exception as e:
            failed.append((path, e))
            _drop(half)

    tell("pdf", 0, 0)
    if reflow:  # a scan's words are pixels: writing over them would leave them there
        write("pdf", lambda p: write_pdf(book, translations, p, lang=lang, board=board, runs=runs))
    else:
        write("pdf", lambda p: write_layout_pdf(book, translations, p, unplaced, runs, partial(tell, "pdf")))
    tell("epub", 0, 0)
    write("epub", lambda p: write_epub(book, translations, p, lang=lang, board=board, runs=runs))
    # The pairs for the PGN Tradutor Pro, its moves in each language's letters (see ``pairs``).
    reviewed = store.reviewed()
    verified = {translation_pairs.original_key(b.text, source) for b in book.blocks if b.id in reviewed}
    write("pairs", lambda p: translation_pairs.write_csv(
        translation_pairs.collect(book, contract_all(store.translations(), lang), source, lang), p, source, lang,
        verified))
    write("report", lambda p: write_report(
        book, translations, store.statuses(), store.reasons(), p, lang, unplaced=unplaced))
    if failed:
        files = "; ".join(f"{path} ({e})" for path, e in failed)
        raise OutputNotWritten(f"could not write {files}. If another program has it open, close it and "
                               "translate again: the translation is saved.") from failed[0][1]
