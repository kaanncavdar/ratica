import re

import pytest

from ratica.cli import main


def test_translate_writes_pdf_and_epub(book_pdf, fake_llama, tmp_path):
    url, _ = fake_llama
    out = tmp_path / "out"
    assert main(["translate", str(book_pdf), "--to", "tr", "--server-url", url, "--out", str(out)]) == 0
    assert (out / "book.tr.pdf").exists()
    assert (out / "book.tr.epub").exists()


def test_translated_pdf_keeps_the_original_pages(book_pdf, fake_llama, tmp_path):
    import pymupdf
    url, _ = fake_llama
    out = tmp_path / "out"
    main(["translate", str(book_pdf), "--to", "tr", "--server-url", url, "--out", str(out)])
    assert len(pymupdf.open(out / "book.tr.pdf")) == len(pymupdf.open(book_pdf))


def test_second_run_reuses_saved_work(book_pdf, fake_llama, tmp_path):
    url, seen = fake_llama
    args = ["translate", str(book_pdf), "--to", "tr", "--server-url", url, "--out", str(tmp_path / "out")]
    main(args)
    first = len(seen)
    main(args)
    assert first > 0
    assert len(seen) == first


def test_the_first_translation_gets_ratica_ready_and_shows_the_downloads(book_pdf, tmp_path, monkeypatch, capsys):
    from ratica import cli
    from ratica.service import Settings
    made = Settings("cpu", "llama-server", "model.gguf", 1, 10.0, "b11211")
    saved, used = [None], []

    def prepare(on_progress, log):
        on_progress("model", 100 * 2**20, 200 * 2**20)
        on_progress("speed test", 0, 1)
        saved[0] = made
        return made

    monkeypatch.setattr(cli, "load_settings", lambda: saved[0])
    monkeypatch.setattr(Settings, "is_current", lambda self: True)
    monkeypatch.setattr(cli, "prepare", prepare)
    monkeypatch.setattr(cli, "translate_pdf", lambda pdf, to, settings, **k: used.append(settings) or
                        {"pdf": tmp_path / "a.pdf", "epub": tmp_path / "a.epub"})
    args = ["translate", str(book_pdf), "--to", "tr", "--out", str(tmp_path)]
    assert main(args) == 0
    err = capsys.readouterr().err
    assert "First run" in err and "model: 100 / 200 MB" in err and "Measuring speed" in err
    assert main(args) == 0  # ready now: nothing is downloaded again
    assert "First run" not in capsys.readouterr().err
    assert used == [made, made]


def test_the_time_told_for_a_book_begun_is_that_of_the_rest(book_pdf, tmp_path, monkeypatch, capsys):
    from ratica import cli
    from ratica.service import Settings
    monkeypatch.setattr(cli, "load_settings", lambda: Settings("cpu", "s", "m.gguf", 1, 0.05, "b"))
    monkeypatch.setattr(Settings, "is_current", lambda self: True)
    monkeypatch.setattr(cli, "translate_pdf", lambda *a, **k: {"pdf": "a.pdf", "epub": "a.epub"})
    told = []
    for done in (set(), {b.id for b in cli.extract(book_pdf).blocks}):
        monkeypatch.setattr(cli, "saved_ids", lambda *a, found=done: found)
        assert main(["translate", str(book_pdf), "--to", "tr", "--out", str(tmp_path)]) == 0
        told.append(re.search(r"about (\d+) min", capsys.readouterr().err).group(1))
    assert int(told[0]) > 5 and told[1] == "1"


def test_the_book_is_read_once(book_pdf, fake_llama, tmp_path, monkeypatch):
    """It was read to detect its language and estimate the time, then read again to translate it."""
    from ratica import cli, service
    from ratica.extract import extract
    url, _ = fake_llama
    reads = []

    def counted(pdf, **k):
        reads.append(pdf)
        return extract(pdf, **k)

    monkeypatch.setattr(cli, "extract", counted)
    monkeypatch.setattr(service, "extract", counted)
    assert main(["translate", str(book_pdf), "--to", "tr", "--server-url", url, "--out", str(tmp_path)]) == 0
    assert len(reads) == 1


def test_info_prints_hardware_and_settings(capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("RATICA_HOME", str(tmp_path))
    assert main(["info"]) == 0
    out = capsys.readouterr().out
    assert "Backend:" in out and "Not set up yet" in out


def test_missing_pdf_is_a_clear_error(tmp_path, capsys):
    assert main(["translate", str(tmp_path / "nope.pdf"), "--to", "tr", "--server-url", "http://x"]) == 2
    assert "not found" in capsys.readouterr().err


def test_the_source_language_is_detected_when_not_given(fake_llama, tmp_path, capsys):
    from conftest import write_pages
    url, seen = fake_llama
    text = ("Das Programm liest das Buch und schreibt die Übersetzung in die Seiten, die der Leser sieht. "
            "Es ist nicht schwer, und die Seiten bleiben, wie sie sind.")
    pdf = write_pages(tmp_path / "buch.pdf", [[(text, "helv", 11, 90)]])
    assert main(["translate", str(pdf), "--to", "en", "--server-url", url]) == 0
    assert "from German to English" in seen[0][1]["messages"][0]["content"]
    assert "German" in capsys.readouterr().err


def test_keep_file_adds_names_to_keep(book_pdf, tmp_path, monkeypatch):
    from ratica import cli
    names = tmp_path / "nomes.txt"
    names.write_text("Dvoretsky\nYusupov\n", encoding="utf-8")
    seen = {}

    def fake_translate(pdf, lang, settings, **kw):
        seen["keep"] = kw["keep_terms"]
        return {"pdf": "a.pdf", "epub": "a.epub"}

    monkeypatch.setattr(cli, "translate_pdf", fake_translate)
    assert main(["translate", str(book_pdf), "--to", "pt", "--server-url", "http://x", "--no-ocr",
                 "--keep", "Tal, Yusupov", "--keep-file", str(names)]) == 0
    assert seen["keep"] == ["Tal", "Yusupov", "Dvoretsky"]


@pytest.mark.parametrize("given, meant", [("pt-BR", "pt"), ("PT", "pt"), ("de_DE", "de"), ("zh-TW", "zh-tw"),
                                          ("fi", "fi")])
def test_a_language_code_with_its_region_is_the_one_ratica_knows(book_pdf, monkeypatch, given, meant):
    """--to pt-BR translated with no glossary, corrections or contractions: they go by "pt". Traditional Chinese is
    not Ratica's Simplified "zh", and a language Ratica has no name for is still asked for as it is."""
    from ratica import cli
    seen = {}

    def fake_translate(pdf, lang, settings, **kw):
        seen["to"], seen["from"] = lang, kw["source"]
        return {"pdf": "a.pdf", "epub": "a.epub"}

    monkeypatch.setattr(cli, "translate_pdf", fake_translate)
    assert main(["translate", str(book_pdf), "--to", given, "--source", "EN", "--server-url", "http://x",
                 "--no-ocr"]) == 0
    assert seen == {"to": meant, "from": "en"}


def test_the_help_prints_on_a_console_that_cannot_write_every_letter(monkeypatch):
    """Redirected on a Windows set up for Western languages, the output is cp1252: the help's \u2658 stopped it."""
    import io
    import sys
    console = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", console)
    with pytest.raises(SystemExit) as stop:
        main(["translate", "--help"])
    assert stop.value.code == 0
    console.flush()
    assert b"Nf3" in console.buffer.getvalue()


def test_missing_keep_file_is_a_clear_error(book_pdf, tmp_path, capsys):
    assert main(["translate", str(book_pdf), "--to", "pt", "--server-url", "http://x",
                 "--keep-file", str(tmp_path / "nope.txt")]) == 2
    assert "nope.txt was not found" in capsys.readouterr().err


def test_the_diagram_frame_and_coordinates_are_passed_on(book_pdf, tmp_path, monkeypatch):
    import pymupdf

    from ratica import cli
    courier = tmp_path / "courier.otf"
    courier.write_bytes(pymupdf.Font("cour").buffer)
    seen = {}

    def fake_translate(pdf, lang, settings, **kw):
        seen.update(kw)
        return {"pdf": "a.pdf", "epub": "a.epub"}

    monkeypatch.setattr(cli, "translate_pdf", fake_translate)
    args = ["translate", str(book_pdf), "--to", "pt", "--server-url", "http://x", "--no-ocr",
            "--diagram-font", str(courier)]
    assert main(args) == 0
    assert seen["diagram_frame"] == "double" and seen["diagram_coordinates"] is True
    assert main([*args, "--diagram-frame", "single", "--no-diagram-coordinates"]) == 0
    assert seen["diagram_frame"] == "single" and seen["diagram_coordinates"] is False


def test_doctor_says_what_is_missing_and_what_reads_the_pictures_of_diagrams(tmp_path, monkeypatch, capsys):
    from ratica import boardfonts, diagram_ocr, textocr
    model = tmp_path / "pieces.onnx"
    model.write_bytes(b"weights")
    monkeypatch.setattr(boardfonts, "installed", lambda: {})
    monkeypatch.setattr(textocr, "find_tesseract", lambda: None)
    monkeypatch.setattr(diagram_ocr, "model_path", lambda: model)
    monkeypatch.setenv("RATICA_HOME", str(tmp_path))
    assert main(["fonts"]) == 0
    assert "No chess diagram font found" in capsys.readouterr().out
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "Engine and model: not ready" in out and "Free disk space" in out
    assert "Chess diagram fonts: none found" in out
    assert "cannot be read: Tesseract is not installed" in out
    assert f"Diagrams printed as pictures are read with {model}" in out


def test_a_missing_review_or_a_broken_pattern_is_a_clear_error(book_pdf, tmp_path, capsys):
    assert main(["translate", str(book_pdf), "--to", "pt", "--server-url", "http://x",
                 "--review", str(tmp_path / "nope.csv")]) == 2
    assert "nope.csv was not found" in capsys.readouterr().err
    other = tmp_path / "other.csv"
    other.write_text("a,b\n1,2\n", encoding="utf-8")
    assert main(["translate", str(book_pdf), "--to", "pt", "--server-url", "http://x", "--review", str(other)]) == 2
    assert "not a pairs CSV" in capsys.readouterr().err
    assert main(["translate", str(book_pdf), "--to", "pt", "--server-url", "http://x", "--redo-where", "(bispo"]) == 2
    assert "--redo-where: not a regular expression" in capsys.readouterr().err


def test_a_book_already_in_the_target_language_is_refused(book_pdf, fake_llama, tmp_path, capsys):
    """An English book asked for in English took its hours to come back in English; the window does not start it."""
    url, seen = fake_llama
    assert main(["translate", str(book_pdf), "--to", "en", "--server-url", url, "--out", str(tmp_path / "o")]) == 2
    assert "already in English" in capsys.readouterr().err
    assert not seen and not (tmp_path / "o").exists()


@pytest.mark.parametrize("kind", ["damaged", "with a password"])
def test_a_pdf_that_cannot_be_read_is_a_clear_error(tmp_path, capsys, kind):
    import pymupdf
    path = tmp_path / "bad.pdf"
    if kind == "damaged":
        path.write_bytes(b"%PDF-1.7 this is not a PDF")
    else:
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "Secret text of the book.")
        doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    assert main(["translate", str(path), "--to", "tr"]) == 2
    err = capsys.readouterr().err
    assert "error: This PDF cannot be read" in err
    assert ("password" in err) == (kind == "with a password")


def test_an_output_open_in_another_program_is_a_clear_error(book_pdf, monkeypatch, capsys):
    from ratica import cli
    from ratica.service import OutputNotWritten

    def translate(*a, **k):
        raise OutputNotWritten("could not write book.tr.pdf. If another program has it open, close it")

    monkeypatch.setattr(cli, "translate_pdf", translate)
    assert main(["translate", str(book_pdf), "--to", "tr", "--server-url", "http://x"]) == 1
    assert "error: could not write book.tr.pdf" in capsys.readouterr().err


@pytest.mark.parametrize("alone", ["--llama-server", "--model"])
def test_an_engine_of_one_s_own_needs_its_program_and_its_model(book_pdf, monkeypatch, capsys, alone):
    """One without the other was dropped without a word, and Ratica's own engine downloaded (5 GB) and used."""
    from ratica import cli
    monkeypatch.setattr(cli, "prepare", lambda **k: pytest.fail("downloads Ratica's engine"))
    monkeypatch.setattr(cli, "load_settings", lambda: None)
    assert main(["translate", str(book_pdf), "--to", "tr", alone, str(book_pdf)]) == 2
    assert "--llama-server and --model" in capsys.readouterr().err
