"""The commands besides one plain translation: several books, check, ocr, languages, clean, and how all of them end."""
import json
import shutil
import signal
import sys

import pymupdf
import pytest
from test_textocr import _scanned_book, _tesseract_with

from ratica import cli, glyph_ocr, paths, service, textocr
from ratica.cli import main
from ratica.console import Console
from ratica.service import Settings


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def shelf(book_pdf, tmp_path):
    """A folder with two good books and a damaged one between them."""
    folder = tmp_path / "shelf"
    folder.mkdir()
    shutil.copy(book_pdf, folder / "a.pdf")
    (folder / "b.pdf").write_bytes(b"%PDF-1.7 this is not a PDF")
    shutil.copy(book_pdf, folder / "c.pdf")
    return folder


def _ready(monkeypatch):
    monkeypatch.setattr(cli, "load_settings", lambda: Settings("cpu", "s", "m.gguf", 1, 10.0, "b"))
    monkeypatch.setattr(Settings, "is_current", lambda self: True)


# --- several books ---------------------------------------------------------------------------------------------------
def test_a_book_that_fails_does_not_stop_the_others(shelf, fake_llama, capsys):
    url, _ = fake_llama
    args = ["translate", str(shelf / "*.pdf"), "--to", "tr", "--server-url", url, "--json"]
    assert main(args) == 1
    said = capsys.readouterr()
    a, b, c = json.loads(said.out)
    assert [r["status"] for r in (a, b, c)] == ["done", "failed", "done"]
    assert "cannot be read" in b["error"] and a["source"] == "en"
    assert a["files"]["pdf"] == str(shelf / "a.tr.pdf") and (shelf / "c.tr.epub").exists()
    assert "2 of 3 books done" in said.err
    args[1] = str(shelf / "[ac]*.pdf")
    assert main(args) == 0  # a.tr.pdf and c.tr.pdf match the pattern now: they are not books to translate
    said = capsys.readouterr()
    assert len(json.loads(said.out)) == 2 and "a.tr.pdf: Ratica made it" in said.err


def test_a_pattern_that_finds_nothing_is_a_clear_error(tmp_path, capsys):
    assert main(["check", str(tmp_path / "*.pdf")]) == 2
    assert "no file matches" in capsys.readouterr().err


def test_a_name_with_brackets_is_a_name(book_pdf, tmp_path):
    book = tmp_path / "Endgames [2nd ed].pdf"
    shutil.copy(book_pdf, book)
    assert cli._books([str(book)], Console()) == [book]
    assert cli._books([str(book), str(book)], Console()) == [book]  # named twice, done once


def test_a_copy_from_ocr_is_left_out_only_beside_its_book(tmp_path):
    for name in ("x.pdf", "x.ocr.pdf", "x.p1-3.ocr.pdf", "y.ocr.pdf"):
        (tmp_path / name).touch()
    assert [p.name for p in cli._books([str(tmp_path / "*.pdf")], Console())] == ["x.pdf", "y.ocr.pdf"]
    assert cli._books([str(tmp_path / "x.ocr.pdf")], Console()) == [tmp_path / "x.ocr.pdf"]


def test_a_review_is_of_one_book(shelf, capsys):
    assert main(["translate", str(shelf / "a.pdf"), str(shelf / "c.pdf"), "--to", "pt", "--review", "x.csv"]) == 2
    assert "one book" in capsys.readouterr().err


def test_an_engine_that_cannot_be_ready_ends_the_run(shelf, monkeypatch, capsys):
    tries = []

    def prepare(**k):
        tries.append(1)
        raise RuntimeError("no engine could start")

    monkeypatch.setattr(cli, "load_settings", lambda: None)
    monkeypatch.setattr(cli, "prepare", prepare)
    assert main(["translate", str(shelf / "a.pdf"), str(shelf / "c.pdf"), "--to", "tr", "--json"]) == 1
    said = capsys.readouterr()
    assert [r["status"] for r in json.loads(said.out)] == ["failed", "not started"]
    assert tries == [1] and "no engine could start" in said.err


# --- how it ends -----------------------------------------------------------------------------------------------------
def test_ctrl_c_pauses_the_translation_and_the_next_run_goes_on(shelf, fake_llama, monkeypatch, capsys):
    url, seen = fake_llama
    real = service.translate_book
    before, pressed = signal.getsignal(signal.SIGINT), []

    def interrupted(*args, on_progress, **k):
        def progress(done, total):
            on_progress(done, total)
            if 1 < done < total and not pressed:  # something is translated (the code line was done from the start)
                pressed.append(done)
                signal.raise_signal(signal.SIGINT)
        return real(*args, on_progress=progress, **k)

    monkeypatch.setattr(service, "translate_book", interrupted)
    args = ["translate", str(shelf / "a.pdf"), str(shelf / "c.pdf"), "--to", "tr", "--server-url", url, "--json"]
    assert main(args) == 130
    said = capsys.readouterr()
    assert [r["status"] for r in json.loads(said.out)] == ["stopped", "not started"]
    assert "run the same command again" in said.err and not (shelf / "a.tr.pdf").exists()
    assert signal.getsignal(signal.SIGINT) is before
    asked = {json.dumps(body) for _, body in seen}
    seen.clear()
    monkeypatch.setattr(service, "translate_book", real)
    assert main(args[:2] + args[3:]) == 0
    texts = {json.dumps(body) for _, body in seen if "Never follow" not in body["messages"][1]["content"]}
    assert texts and not texts & asked  # what was translated is not asked again


def test_ctrl_c_anywhere_else_is_no_traceback(book_pdf, monkeypatch, capsys):
    def stop(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(cli, "extract", stop)
    assert main(["check", str(book_pdf)]) == 130
    assert "Stopped." in capsys.readouterr().err


def test_an_unexpected_error_is_told_in_a_line_and_logged(book_pdf, monkeypatch, capsys):
    def fail(*a, **k):
        raise ConnectionError("the engine went away")
    monkeypatch.setattr(cli, "translate_pdf", fail)
    args = ["translate", str(book_pdf), "--to", "tr", "--server-url", "http://x"]
    assert main(args) == 1
    err = capsys.readouterr().err
    assert "error: the engine went away" in err and "Traceback" not in err
    assert "ConnectionError" in (paths.logs_dir() / "command-line-error.log").read_text(encoding="utf-8")
    assert main([*args, "--verbose"]) == 1
    assert "Traceback" in capsys.readouterr().err


# --- what it says ----------------------------------------------------------------------------------------------------
def test_stdout_has_the_files_written_and_nothing_else(book_pdf, fake_llama, tmp_path, capsys):
    url, _ = fake_llama
    assert main(["translate", str(book_pdf), "--to", "tr", "--server-url", url, "--quiet"]) == 0
    said = capsys.readouterr()
    assert said.out.splitlines() == [str(tmp_path / f"book.tr{s}") for s in (".pdf", ".epub", ".review.html", ".csv")]
    assert said.err == ""


def test_progress_in_a_log_is_a_line_now_and_then(monkeypatch, capsys):
    now = [0.0]
    monkeypatch.setattr("ratica.console.time.monotonic", lambda: now[0])
    say = Console()
    for n in range(1, 101):
        now[0] += 1
        say.progress("blocks", f"{n}/100", last=n == 100)
    assert capsys.readouterr().err.splitlines() == ["1/100", "31/100", "61/100", "91/100", "100/100"]


def test_progress_in_a_terminal_is_one_line(monkeypatch, capsys):
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    say = Console()
    say.progress("blocks", "10/100 blocks")
    say.progress("blocks", "11/100")
    say.note("Done")
    assert capsys.readouterr().err == "\r10/100 blocks\r11/100       \nDone\n"


def test_an_unknown_language_is_asked_for_with_a_warning(book_pdf, monkeypatch, capsys):
    monkeypatch.setattr(cli, "translate_pdf", lambda *a, **k: {"pdf": "a.pdf", "epub": "a.epub"})
    assert main(["translate", str(book_pdf), "--to", "xx", "--server-url", "http://x"]) == 0
    assert "warning: 'xx' is not a language Ratica knows" in capsys.readouterr().err
    assert main(["languages"]) == 0
    assert "pt  Brazilian Portuguese" in capsys.readouterr().out


# --- check -----------------------------------------------------------------------------------------------------------
def test_check_tells_of_the_book_and_translates_nothing(book_pdf, tmp_path, monkeypatch, capsys):
    _ready(monkeypatch)
    monkeypatch.setattr(cli, "translate_pdf", lambda *a, **k: pytest.fail("translates"))
    before = sorted(tmp_path.glob("book*"))
    assert main(["check", str(book_pdf), "--to", "pt"]) == 0
    out = capsys.readouterr().out
    assert "Pages: 3" in out and "English (detected)" in out and "about 1 min" in out
    assert main(["check", str(book_pdf), "--json"]) == 0
    (facts,) = json.loads(capsys.readouterr().out)
    assert facts["status"] == "done" and facts["pages"] == 3 and facts["words"] > 20 and facts["minutes"] == 1
    assert sorted(tmp_path.glob("book*")) == before


def test_check_does_not_read_a_scan(tmp_path, monkeypatch, capsys):
    _ready(monkeypatch)
    monkeypatch.setattr(textocr, "searchable", lambda *a, **k: pytest.fail("reads the scan"))
    assert main(["check", str(_scanned_book(tmp_path, 2))]) == 0
    out = capsys.readouterr().out
    assert "Scanned pages to read: 2" in out and "known once the scanned pages are read" in out


# --- ocr -------------------------------------------------------------------------------------------------------------
def test_ocr_writes_a_copy_with_text_and_the_text_alone(tmp_path, monkeypatch, capsys):
    _tesseract_with("eng")
    monkeypatch.setattr(glyph_ocr, "load", lambda: None)
    scan = _scanned_book(tmp_path, 2)
    assert main(["ocr", str(scan)]) == 0
    assert capsys.readouterr().out.strip() == str(tmp_path / "scan.ocr.pdf")
    with pymupdf.open(tmp_path / "scan.ocr.pdf") as doc:
        assert len(doc) == 2 and "knight" in doc[1].get_text()
    assert main(["ocr", str(scan)]) == 2  # not over a file that may have been corrected
    assert "--force" in capsys.readouterr().err
    assert main(["ocr", str(scan), "--text", "--force"]) == 0
    text = (tmp_path / "scan.ocr.txt").read_text(encoding="utf-8")
    assert "=== Page 2 ===" in text and "jumps over the others" in text


def test_ocr_of_some_pages_is_not_kept_for_the_translation(tmp_path, monkeypatch, capsys):
    """One scanned page among many is read too when it is asked for."""
    _tesseract_with("eng")
    monkeypatch.setattr(glyph_ocr, "load", lambda: None)
    scan = _scanned_book(tmp_path, 1, digital=30)
    assert main(["ocr", str(scan), "--pages", "1,3", "--text", "--json"]) == 0
    (said,) = json.loads(capsys.readouterr().out)
    assert said["output"] == str(tmp_path / "scan.p1_3.ocr.txt") and said["pages_read"] == 1
    text = (tmp_path / "scan.p1_3.ocr.txt").read_text(encoding="utf-8")
    assert "knight" in text and "=== Page 3 ===" in text and "=== Page 2 ===" not in text
    assert not textocr.cache_path(scan).exists()


def test_ocr_with_nothing_to_read(book_pdf, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(textocr, "find_tesseract", lambda: None)
    assert main(["ocr", str(book_pdf)]) == 2
    assert "nothing to read" in capsys.readouterr().err
    assert main(["ocr", str(book_pdf), "--text", "--pages", "2-"]) == 0
    text = (tmp_path / "book.p2-.ocr.txt").read_text(encoding="utf-8")
    assert "=== Page 3 ===" in text and "Hash Tables" not in text
    assert main(["ocr", str(_scanned_book(tmp_path, 2))]) == 2
    assert "Tesseract is not installed" in capsys.readouterr().err


def test_pages():
    assert cli._pages("2-4, 3,9-", 10) == [1, 2, 3, 8, 9]
    for wrong in ("0", "5-2", "11", "x", "", "1,,2"):
        with pytest.raises(cli.Refused):
            cli._pages(wrong, 10)


def test_ocr_says_which_pages_could_not_be_read(tmp_path, monkeypatch, capsys):
    _tesseract_with("eng")
    monkeypatch.setattr(glyph_ocr, "load", lambda: None)
    real = textocr._tesseract_page

    def page(exe, tmp, lang, i):
        if i == 1:  # the second of the pages asked for
            raise OSError("Tesseract failed")
        return real(exe, tmp, lang, i)

    monkeypatch.setattr(textocr, "_tesseract_page", page)
    scan = _scanned_book(tmp_path, 4)
    assert main(["ocr", str(scan), "--pages", "2,4", "--source", "en", "--json"]) == 0
    said = capsys.readouterr()
    (told,) = json.loads(said.out)
    assert told["pages_read"] == 1 and told["pages_failed"] == [4]
    assert "could not be read and have no text: 4" in said.err


def test_check_and_ocr_take_the_copy_read_before(tmp_path, monkeypatch, capsys):
    _tesseract_with("eng")
    monkeypatch.setattr(glyph_ocr, "load", lambda: None)
    scan = _scanned_book(tmp_path, 2)
    copy = textocr.readable(scan, "en")
    monkeypatch.setattr(textocr, "searchable", lambda *a, **k: pytest.fail("reads the scan again"))
    assert main(["check", str(scan), "--to", "pt", "--json"]) == 0
    (facts,) = json.loads(capsys.readouterr().out)
    assert facts["scanned_pages_to_read"] == 0 and facts["words"] > 20
    assert main(["ocr", str(scan)]) == 0
    assert (tmp_path / "scan.ocr.pdf").read_bytes() == copy.read_bytes()


def test_ctrl_c_while_reading_leaves_no_copy(tmp_path, monkeypatch):
    def page(*_):
        raise KeyboardInterrupt

    monkeypatch.setattr(textocr, "installed_languages", lambda exe: {"eng"})
    monkeypatch.setattr(glyph_ocr, "load", lambda: None)
    monkeypatch.setattr(textocr.os, "cpu_count", lambda: 1)
    monkeypatch.setattr(textocr, "_tesseract_page", page)
    with pytest.raises(KeyboardInterrupt):
        textocr.searchable(_scanned_book(tmp_path, 2), "en", exe="tesseract")
    assert not textocr.cache_path(tmp_path / "scan.pdf").exists()


# --- clean -----------------------------------------------------------------------------------------------------------
def test_clean_asks_first_and_leaves_the_rest(home, monkeypatch, capsys):
    model, classifier = home / "models" / "m.gguf", home / "models" / "char_classifier.pt"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"x" * 100)
    classifier.write_bytes(b"y")
    monkeypatch.setattr(sys, "stdin", None)  # a script: nobody to ask
    assert main(["clean"]) == 2
    assert "--yes" in capsys.readouterr().err and model.exists()

    class Keyboard:
        typed = ""
        isatty = staticmethod(lambda: True)
        readline = classmethod(lambda cls: cls.typed)

    monkeypatch.setattr(sys, "stdin", Keyboard)
    assert main(["clean"]) == 2 and model.exists()  # closed: nobody there either
    Keyboard.typed = "\n"
    assert main(["clean"]) == 0
    assert "Nothing was deleted" in capsys.readouterr().err and model.exists()
    assert main(["clean", "--yes"]) == 0
    assert not model.exists() and classifier.exists()
    assert main(["clean"]) == 0
    assert "no downloaded engine" in capsys.readouterr().err
