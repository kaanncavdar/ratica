"""Command line.

    ratica setup                      download the engine and model, run the speed test
    ratica translate book.pdf --to tr translate (sets itself up on first use)
    ratica info                       hardware and settings, for bug reports
    ratica fonts                      the chess diagram fonts found on this computer

Work is saved as it goes, so running the same translate command again continues where it stopped.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import pymupdf

from . import (__version__, boardfonts, copies, diagram_ocr, glyph_ocr, hardware, keeplist, lifeline, pairs, paths, reread,
               textocr)
from .detect import detect_language
from .engine import LANGUAGES, language_name
from .extract import extract
from .notation import NOTATION_STYLES
from .service import (OutputNotWritten, Settings, book_estimate, copy_used, load_settings, prepare, read_anew,
                      saved_ids, translate_pdf, unreadable)


def _err(msg, end="\n"):
    print(msg, file=sys.stderr, end=end, flush=True)


def _progress_printer():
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
        print(f"\rTranslated {done}/{total} blocks{eta}   ", end="", file=sys.stderr, flush=True)

    return show


def _print_stage(stage: str, done: int, total: int):
    text = {"styles": "Placing bold, italic and colour", "pdf": "Writing the PDF", "epub": "Writing the EPUB"}[stage]
    start = "\n" if done <= 1 else ""  # on a line of its own
    print(f"{start}\r{text}{f' {done}/{total}' if total else '...'}   ", end="", file=sys.stderr, flush=True)


def _download_printer():
    def show(stage, done, total):
        if total > 1:
            print(f"\r{stage}: {done / 2**20:,.0f} / {total / 2**20:,.0f} MB   ", end="", file=sys.stderr, flush=True)
        elif stage == "speed test" and done == 0:
            print("\nMeasuring speed (about a minute)...", file=sys.stderr)
    return show


def _ready_settings() -> Settings:
    s = load_settings()
    if s and s.is_current():
        return s
    _err("First run: getting Ratica ready. This downloads about 5 GB once.")
    return prepare(on_progress=_download_printer(), log=_err)


def setup_command(a) -> int:
    prepare(on_progress=_download_printer(), log=_err)
    return 0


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
    return 0


def fonts_command(a) -> int:
    _print_board_fonts()
    _print_scan_readers()
    model = diagram_ocr.model_path()
    if model.is_file():
        print(f"Diagrams printed as pictures are read with {model}")
    else:
        print(f"Diagrams printed as pictures stay pictures: no piece model at {model} (see ChessVisionOFF)")
    return 0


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
        glyphs, meta = glyph_ocr.model_paths()
        if glyphs.is_file() and meta.is_file():
            print(f"Their figurines are read with {glyphs}")
        else:
            print(f"Their figurines are read as Tesseract reads them (often as letters): no glyph model at {glyphs} "
                  f"and {meta.name} (see ChessVisionOFF)")
    else:
        print("Scanned pages without a text layer cannot be read: Tesseract is not installed "
              "(set RATICA_TESSERACT to its program if it is)")


def translate_command(a) -> int:
    pdf = Path(a.pdf)
    problem = _problem(a, pdf)
    if problem:
        _err(f"error: {problem}")
        return 2
    try:
        keep = _keep_terms(a)
    except keeplist.KeepListError as e:
        _err(f"error: {e}")
        return 2
    book = _read_book(a, pdf)
    if not any(b.translatable for b in book.blocks):
        _err("error: there is no text to translate in this PDF")
        return 2
    source = _source(a, book)
    if source == a.to:
        _err(f"error: the book is already in {language_name(source)} (if it is not, give its language with --source)")
        return 2
    settings = _settings(a, book, pdf, source)
    try:
        result = translate_pdf(pdf, a.to, settings, out_dir=a.out, source=source, server_url=a.server_url,
                               keep_terms=keep, on_progress=_progress_printer(), on_stage=_print_stage, reflow_pdf=a.reflow,
                               notation_style=a.notation, diagram_font=a.diagram_font or "", ocr=not a.no_ocr,
                               diagram_frame=a.diagram_frame, diagram_coordinates=not a.no_diagram_coordinates,
                               book=book, review=a.review, redo_where=a.redo_where or "")
    except OutputNotWritten as e:
        _err(f"\nerror: {e}")
        return 1
    _err("")
    _say_written(result)
    return 0


def _problem(a, pdf: Path) -> str | None:
    """What stops the translation before it starts: a PDF or an option that cannot be used."""
    if not pdf.exists():
        return f"{pdf} not found"
    return unreadable(pdf) or _option_problem(a)


def _option_problem(a) -> str | None:
    if bool(a.llama_server) != bool(a.model):
        return "--llama-server and --model go together: the engine's program and the model it runs"
    if a.review:
        try:
            pairs.read_reviewed(a.review)
        except ValueError as e:
            return str(e)
    if a.redo_where:
        try:
            re.compile(a.redo_where)
        except re.error as e:
            return f"--redo-where: not a regular expression ({e})"
    if a.diagram_font and boardfonts.find(a.diagram_font) is None:
        names = ", ".join(boardfonts.installed()) or "none installed"
        return f"no chess diagram font '{a.diagram_font}' (found: {names})"
    return None


def _keep_terms(a) -> list[str]:
    """The names typed (--keep) and those of the files given (--keep-file)."""
    keep = keeplist.parse_text(a.keep or "")
    for name in a.keep_file or []:
        keep = keeplist.unique([*keep, *keeplist.read_file(name)])
    return keep


def _read_book(a, pdf: Path):
    """The book, its scanned pages read with Tesseract first (unless --no-ocr); its warnings said."""
    out = Path(a.out) if a.out else pdf.parent
    if a.no_ocr:
        text_pdf = pdf
    else:
        again = a.reread is True and _read_again(a, pdf)
        used = "" if again else copy_used(pdf, out, a.to)
        if a.reread is False and (reread.chosen(pdf) == copies.REREAD or copies.is_reread(used)):
            reread.choose(pdf, False)
            if copies.is_reread(used):
                read_anew(pdf, out, a.to)
                used = ""
        if pending := textocr.pending(pdf, used):
            _err(f"Reading {pending} scanned pages with Tesseract (once: the result is kept)…")
        text_pdf = textocr.readable(pdf, a.source, on_progress=lambda d, t: _err(f"\rRead {d}/{t} pages   ", end=""),
                                    used=used, again=again)
        if again:
            read_anew(pdf, out, a.to)
    if text_pdf != pdf:
        _err("")
        if failed := textocr.unread(text_pdf):
            _err(f"warning: {len(failed)} pages could not be read and are left out (--reread tries them again)")
    book = extract(text_pdf)
    for warning in book.warnings:
        _err(f"warning: {warning}")
    return book


def _read_again(a, pdf: Path) -> bool:
    """--reread: the pages with no text are to be read again, and those with a text layer when a trial says they are worth
    it. False: there is nothing to read again."""
    result = reread.trial(pdf, a.source)
    with pymupdf.open(pdf) as doc:
        unread = bool(textocr.unread_pages(doc))
    if result.missing:
        what = {reread.TESSERACT: "Tesseract", reread.GLYPHS: "the glyph model (see `ratica fonts`)",
                reread.LANGUAGE: f"Tesseract's data for {language_name(result.lang)}"}[result.missing]
        _err(f"warning: the text layer is kept: to read the pages again {what} is missing")
        return unread and result.missing != reread.TESSERACT
    if result.pages:
        _err(f"On {reread.TRIAL_PAGES} pages tried, the text layer has {result.before} whole moves and a new reading "
             f"{result.after}: " + ("the book is read again" if result.better else "the text layer is kept"))
        if result.family:  # too few moves on the pages tried say nothing for good
            reread.choose(pdf, result.better, result)
    return result.better or unread


def _source(a, book) -> str:
    """The language the book is in: as given, or detected from its text."""
    if a.source != "auto":
        return a.source
    sample = " ".join(b.text for b in book.blocks if b.translatable)[:20000]
    source = detect_language(sample) or "en"
    _err(f"Source language: {language_name(source)} (detected; use --source to change it)")
    return source


def _settings(a, book, pdf: Path, source: str) -> Settings:
    """The engine: a server of its own (--server-url), one given (--llama-server, --model), or Ratica's."""
    if a.server_url:
        return Settings("external", "", "", a.slots or 1, 0, "")
    if a.llama_server and a.model:
        return Settings("cpu" if a.cpu else "gpu", a.llama_server, a.model, a.slots or 1, 0, "")
    settings = _ready_settings()
    if a.slots:
        settings.slots = a.slots
    done = saved_ids(pdf, Path(a.out) if a.out else pdf.parent, source, a.to, settings)
    minutes = book_estimate(book, settings, done) / 60
    _err(f"Estimated time on this computer: about {max(1, round(minutes))} min")
    return settings


def _say_written(result: dict):
    _err(f"Wrote {result['pdf']}\nWrote {result['epub']}")
    if result.get("report"):
        _err(f"Wrote {result['report']} (where the translation needs a look)")
    if result.get("pairs"):
        _err(f"Wrote {result['pairs']} (translation pairs for the PGN Tradutor Pro)")


def _language(code: str) -> str:
    """A language code as given (--to pt-BR, --source EN) in Ratica's form: its glossary, corrections and
    contractions go by "pt", "en". The region goes (pt-BR is Ratica's "pt", Brazilian Portuguese), but not
    Chinese's: zh-TW is not Ratica's Simplified "zh". A code Ratica has no name for is asked for as it is."""
    code = code.strip().replace("_", "-").lower()
    base = code.split("-")[0]
    return base if code not in LANGUAGES and base in LANGUAGES and base != "zh" else code


def main(argv=None) -> int:
    # A console that cannot write a letter (cp1252, redirected on Windows) shows "?" rather than stop.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(prog="ratica", description="Translate PDF books on your own computer.")
    ap.add_argument("--version", action="version", version=f"ratica {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("setup", help="download the engine and model and measure this computer's speed")
    sub.add_parser("info", help="show hardware and settings (useful for bug reports)")
    sub.add_parser("fonts", help="list the chess diagram fonts found on this computer")

    t = sub.add_parser("translate", help="translate a PDF into PDF + EPUB")
    t.add_argument("pdf")
    t.add_argument("--to", required=True, type=_language, help="target language code, e.g. tr, de, zh")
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
                   help="scanned books: read the pages again, with this version of Ratica if an earlier one read them, or "
                        "in place of a text layer whose figurines are garbled, when a trial on a few pages reads many "
                        "more moves; --no-reread goes back to the scan's own text layer")
    adv = t.add_argument_group("advanced: use your own engine")
    adv.add_argument("--server-url", help="URL of a running llama-server")
    adv.add_argument("--llama-server", help="path to a llama-server executable")
    adv.add_argument("--model", help="path to a .gguf model")
    adv.add_argument("--cpu", action="store_true", help="with --llama-server: do not use the GPU")

    a = ap.parse_args(argv)
    if a.command in ("setup", "translate"):
        lifeline.kill_orphans(paths.engines_dir())  # engines left behind by an earlier crash
    return {"setup": setup_command, "info": info_command, "fonts": fonts_command,
            "translate": translate_command}[a.command](a)


if __name__ == "__main__":
    sys.exit(main())
