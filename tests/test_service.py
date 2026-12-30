import pytest

from ratica.docmodel import Block, Book
from ratica.service import Settings, estimate_seconds, load_settings, save_settings


def test_settings_round_trip(tmp_path):
    s = Settings(backend="cuda", server="/e/llama-server", model="/m/g.gguf", slots=6, words_per_second=42.0,
                 llama_build="b11211")
    save_settings(s, tmp_path / "config.json")
    assert load_settings(tmp_path / "config.json") == s


def test_missing_or_broken_settings_mean_not_set_up(tmp_path):
    assert load_settings(tmp_path / "none.json") is None
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    assert load_settings(tmp_path / "bad.json") is None


def test_settings_from_another_engine_build_are_stale(tmp_path):
    s = Settings(backend="cuda", server="s", model="m", slots=4, words_per_second=40.0, llama_build="b0001")
    save_settings(s, tmp_path / "config.json")
    assert load_settings(tmp_path / "config.json").is_current() is False


def test_estimate_counts_only_translatable_words():
    book = Book("x.pdf", "x", [Block("b0", "paragraph", "one two three four", 1),
                               Block("b1", "code", "x = 1 + 2 + 3", 1),
                               Block("b2", "heading", "five six", 1)])
    assert estimate_seconds(book, words_per_second=2.0) == 3.0


def test_estimate_adds_a_fixed_cost_per_block():
    book = Book("x.pdf", "x", [Block("b0", "item", "a. true", 1), Block("b1", "item", "b. false", 1),
                               Block("b2", "code", "x = 1", 1)])
    assert estimate_seconds(book, words_per_second=4.0, seconds_per_block=0.5) == 2.0


def test_settings_saved_before_the_block_cost_existed_still_load(tmp_path):
    (tmp_path / "old.json").write_text('{"backend": "cuda", "server": "s", "model": "m", "slots": 4, '
                                       '"words_per_second": 60.0, "llama_build": "b11211"}', encoding="utf-8")
    assert load_settings(tmp_path / "old.json").seconds_per_block == 0


def test_book_estimate_adds_real_text_margin_and_engine_start():
    from ratica.service import ENGINE_START_SECONDS, REAL_TEXT_FACTOR, book_estimate
    s = Settings(backend="cuda", server="s", model="m", slots=4, words_per_second=10.0, llama_build="b11211",
                 seconds_per_block=0.5)
    book = Book("x.pdf", "x", [Block("b0", "paragraph", " ".join(["w"] * 100), 1)])
    assert book_estimate(book, s) == (10 + 0.5) * REAL_TEXT_FACTOR + ENGINE_START_SECONDS


def test_real_translation_speed_is_learned():
    from ratica.service import learn_speed
    s = Settings(backend="cuda", server="s", model="m", slots=8, words_per_second=80.0, llama_build="b11211",
                 seconds_per_block=0.1)
    s2 = learn_speed(s, words=72000, seconds=2520)  # a real book: ~28.6 words/s
    assert s2.real_words_per_second == pytest.approx(28.57, abs=0.1)
    s3 = learn_speed(s2, words=70000, seconds=1750)  # next book: 40 words/s, averaged with the first
    assert 28.6 < s3.real_words_per_second < 40


def test_book_estimate_uses_the_learned_speed():
    from ratica.service import ENGINE_START_SECONDS, book_estimate
    s = Settings(backend="cuda", server="s", model="m", slots=8, words_per_second=80.0, llama_build="b11211",
                 seconds_per_block=0.1, real_words_per_second=20.0)
    book = Book("x.pdf", "x", [Block("b0", "paragraph", " ".join(["w"] * 200), 1)])
    assert book_estimate(book, s) == pytest.approx(10 + ENGINE_START_SECONDS)


def test_estimate_skips_blocks_already_done():
    book = Book("x.pdf", "x", [Block("b0", "paragraph", "one two", 1), Block("b1", "paragraph", "three four", 1)])
    assert estimate_seconds(book, words_per_second=1.0, done_ids={"b0"}) == 2.0


def test_downloaded_files_can_be_measured_and_removed(tmp_path, monkeypatch):
    from ratica import paths
    from ratica.service import downloads_size, remove_downloads
    monkeypatch.setenv("RATICA_HOME", str(tmp_path))
    (paths.models_dir()).mkdir(parents=True)
    (paths.models_dir() / "model.gguf").write_bytes(b"x" * 1000)
    (paths.engines_dir() / "b1").mkdir(parents=True)
    (paths.engines_dir() / "b1" / "llama-server").write_bytes(b"y" * 500)
    paths.config_path().write_text("{}", encoding="utf-8")
    (paths.logs_dir() / "hardware.json").write_text("{}", encoding="utf-8")
    assert downloads_size() == 1500
    remove_downloads()
    assert downloads_size() == 0
    assert not paths.config_path().exists()  # setup starts over next time
    assert (paths.logs_dir() / "hardware.json").exists()  # logs stay for bug reports


def _scan(path):
    """A book of one scanned page: a picture of text, with no text layer."""
    import pymupdf
    words = pymupdf.open()
    words.new_page(width=300, height=200).insert_text((20, 100), "A page of a scanned book.", fontsize=16)
    doc = pymupdf.open()
    doc.new_page(width=300, height=200).insert_image(pymupdf.Rect(0, 0, 300, 200), pixmap=words[0].get_pixmap(dpi=150))
    doc.save(path)
    return path


def test_pausing_while_the_scanned_pages_are_read_pauses_the_translation(tmp_path, monkeypatch):
    """Paused while Tesseract read the pages, the book came out "done": a PDF without one translated word."""
    from pathlib import Path

    from ratica import service, textocr
    paused = []

    def read_until_paused(pdf, source=None, on_progress=None, should_stop=None, exe=None):
        paused.append(True)  # the reader presses Pause while the pages are being read
        assert should_stop()
        return None  # what reading returns when it is told to stop

    monkeypatch.setattr(textocr, "searchable", read_until_paused)
    monkeypatch.setattr(textocr, "find_tesseract", lambda: Path("tesseract"))
    monkeypatch.setattr(service, "make_translator", lambda *a: lambda text: text.upper())
    pdf = _scan(tmp_path / "scan.pdf")
    result = service.translate_pdf(pdf, "pt", server_url="http://x", should_stop=lambda: bool(paused))
    assert paused and result["finished"] is False
    assert result["pdf"] is None and not (tmp_path / "scan.pt.pdf").exists()


def _book(path, text):
    import pymupdf
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    doc.new_page().insert_textbox((72, 72, 500, 300), text, fontsize=12)
    doc.save(path)
    return path


def _text(path):
    import pymupdf
    with pymupdf.open(path) as doc:
        return doc[0].get_text().strip()


def test_books_of_the_same_name_from_different_folders_keep_their_own_job_and_files(tmp_path, monkeypatch):
    """With one output folder for many books, two books called book.pdf shared one job and one set of files:
    the second overwrote the first's translation and took its saved progress for its own."""
    from ratica import service
    asked = []

    def translator(*a):
        def translate(text):
            asked.append(text)
            return text.upper()
        return translate

    monkeypatch.setattr(service, "make_translator", translator)
    first = _book(tmp_path / "a" / "book.pdf", "The first book speaks about the bishop pair.")
    second = _book(tmp_path / "b" / "book.pdf", "The second book is about rook endings.")
    out = tmp_path / "out"
    a = service.translate_pdf(first, "pt", server_url="http://x", out_dir=out, ocr=False)
    b = service.translate_pdf(second, "pt", server_url="http://x", out_dir=out, ocr=False)
    assert a["pdf"] != b["pdf"] and a["epub"] != b["epub"] and a["report"] != b["report"]
    assert _text(a["pdf"]) == "THE FIRST BOOK SPEAKS ABOUT THE BISHOP PAIR."
    assert _text(b["pdf"]) == "THE SECOND BOOK IS ABOUT ROOK ENDINGS."
    asked.clear()
    again = service.translate_pdf(first, "pt", server_url="http://x", out_dir=out, ocr=False)
    assert asked == [] and again["pdf"] == a["pdf"]  # the first book finds its own saved work again
    assert _text(a["pdf"]) == "THE FIRST BOOK SPEAKS ABOUT THE BISHOP PAIR."


def test_an_output_that_cannot_be_written_does_not_stop_the_others(tmp_path, monkeypatch):
    """The PDF left open in a reader could not be overwritten: the translation ended in an error, and the EPUB,
    the pairs and the review report were not written either."""
    from ratica import service
    monkeypatch.setattr(service, "make_translator", lambda *a: lambda text: text.upper())
    pdf = _book(tmp_path / "book.pdf", "A book about the bishop pair.")
    (tmp_path / "book.pt.pdf").mkdir()  # in the way, as a PDF another program holds open is on Windows
    (tmp_path / "book.pt.pdf" / "file").touch()  # MuPDF removes an empty folder on Linux
    with pytest.raises(service.OutputNotWritten, match=r"book\.pt\.pdf.*translate again"):
        service.translate_pdf(pdf, "pt", server_url="http://x", ocr=False)
    for written in ("book.pt.epub", "book.pt.csv", "book.pt.review.html"):
        assert (tmp_path / written).is_file()


def test_a_book_translated_again_from_another_language_or_with_another_glossary_is_made_anew(tmp_path, monkeypatch):
    """The saved progress kept the translation from the language chosen first: choosing the right one, or getting
    a corrected glossary, changed nothing, not even with "Translate again"."""
    from ratica import engine, service
    asked = []

    def translator(url, source, target):
        def translate(text):
            asked.append(source)
            return text.upper()
        return translate

    monkeypatch.setattr(service, "make_translator", translator)
    glossary = tmp_path / "glossary"
    glossary.mkdir()
    (glossary / "en-pt.csv").write_text("source,target\nbishop,bispo\n", encoding="utf-8")
    monkeypatch.setattr(engine, "GLOSSARY_DIR", glossary)
    pdf = _book(tmp_path / "book.pdf", "The bishop pair is strong.")

    def run(source):
        asked.clear()
        service.translate_pdf(pdf, "pt", server_url="http://x", source=source, ocr=False)
        return asked[:]

    assert run("en") == ["en"]
    assert run("en") == []
    assert run("de") == ["de"]
    (glossary / "en-pt.csv").write_text("source,target\nbishop,bispo\npair,par\n", encoding="utf-8")
    assert run("de") == ["de"]


def test_removing_the_downloads_keeps_the_models_copied_from_chessvisionoff(tmp_path, monkeypatch):
    """"Delete downloads" deleted the whole models folder, with the piece and glyph classifiers copied there by hand
    from ChessVisionOFF, which setup does not download again."""
    from ratica import install, paths, service
    monkeypatch.setenv("RATICA_HOME", str(tmp_path))
    models = paths.models_dir()
    models.mkdir(parents=True)
    (models / install.MODEL.name).write_bytes(b"m" * 300)
    (models / (install.MODEL.name + ".part")).write_bytes(b"m" * 20)
    (models / "piece_classifier.pt").write_bytes(b"p" * 7)
    (models / "char_classifier.pt").write_bytes(b"c" * 5)
    engine = paths.engines_dir() / "b1-cuda"
    engine.mkdir(parents=True)
    (engine / "llama-server.exe").write_bytes(b"e" * 1000)
    assert service.downloads_size() == 1320
    service.remove_downloads()
    assert sorted(f.name for f in models.iterdir()) == ["char_classifier.pt", "piece_classifier.pt"]
    assert not paths.engines_dir().exists()
    assert service.downloads_size() == 0


@pytest.fixture
def cuda_machine(tmp_path, monkeypatch):
    """A computer with an NVIDIA card whose engines are downloaded by ``engines[backend]()`` and run (are measured)
    by ``runs[backend]()``."""
    from pathlib import Path
    from ratica import install, service
    monkeypatch.setenv("RATICA_HOME", str(tmp_path))
    monkeypatch.setattr(service.hardware, "probe", lambda: {"system": "Windows", "machine": "AMD64",
                                                             "nvidia": [{"name": "RTX"}], "backend": "cuda"})
    monkeypatch.setattr(install, "install_model", lambda *a: Path("model.gguf"))
    engines, runs = {}, {}

    def install_engine(system, backend, *a):
        engines.get(backend, lambda: None)()
        return Path(f"{backend}/llama-server.exe")

    def measure(cfg, **k):
        runs.get(cfg.server.parent.name, lambda: None)()
        return {"slots": 2, "words_per_second": 30.0, "seconds_per_block": 1.0}

    monkeypatch.setattr(install, "install_engine", install_engine)
    monkeypatch.setattr(service, "measure", measure)
    return engines, runs


def test_an_engine_that_cannot_run_falls_back_to_the_next_one(cuda_machine):
    from ratica import service
    engines, runs = cuda_machine

    def old_driver():
        raise RuntimeError("CUDA driver version is insufficient")

    runs["cuda"] = old_driver
    assert service.prepare(log=lambda *a: None).backend == "vulkan"


def test_an_engine_that_writes_nonsense_falls_back_to_the_next_one(cuda_machine):
    from ratica import service
    from ratica.queue import CUT_OFF, TextRefused
    _, runs = cuda_machine

    def endless():
        raise TextRefused(CUT_OFF)

    runs["cuda"] = endless
    assert service.prepare(log=lambda *a: None).backend == "vulkan"


@pytest.mark.parametrize("failure", [ConnectionError, InterruptedError])
def test_a_download_that_fails_stops_setup_instead_of_choosing_a_slower_engine(cuda_machine, failure):
    """The network dropped while the CUDA engine was downloaded (or the download was stopped): setup went on to
    download Vulkan, and kept that slower choice for good."""
    import requests
    from ratica import service
    engines, _ = cuda_machine
    error = requests.ConnectionError("network dropped") if failure is ConnectionError else InterruptedError("stop")

    def drop():
        raise error

    engines["cuda"] = drop
    with pytest.raises(type(error)):
        service.prepare(log=lambda *a: None)
    assert load_settings() is None


def test_a_book_already_translated_is_written_again_without_starting_the_engine(tmp_path, monkeypatch):
    """Writing the book again in another notation started the engine (a minute) though it had nothing to ask."""
    from ratica import service
    monkeypatch.setattr(service, "make_translator", lambda *a: str.upper)
    settings = Settings(backend="cuda", server="s", model="m.gguf", slots=1, words_per_second=10.0, llama_build="b")
    pdf = _book(tmp_path / "book.pdf", "The bishop pair is strong.")
    assert service.translate_pdf(pdf, "pt", settings, server_url="http://x", ocr=False)["finished"]

    def no_engine(*a, **k):
        raise AssertionError("the engine was started")

    monkeypatch.setattr(service, "Engine", no_engine)
    result = service.translate_pdf(pdf, "pt", settings, ocr=False, notation_style="figurine")
    assert result["finished"] and result["pdf"].exists()


def test_a_diagram_font_that_is_not_there_stops_before_anything_is_done(book_pdf, tmp_path):
    from ratica.service import translate_pdf
    with pytest.raises(ValueError, match="diagram font not found: no-such-font"):
        translate_pdf(book_pdf, "pt", server_url="http://127.0.0.1:9", out_dir=tmp_path / "out",
                      diagram_font="no-such-font")
    assert not (tmp_path / "out").exists()


def test_a_review_goes_back_into_the_book_and_stays_when_it_is_translated_again(tmp_path, monkeypatch):
    """The reviewers' corrections reached only the CSV: the PDF and the EPUB kept the model's text."""
    import csv
    import pymupdf
    from ratica import engine, service
    asked = []

    def translator(url, source, target):
        def translate(text):
            asked.append(text)
            return "O par de bispos é forte, Nf3."
        return translate

    monkeypatch.setattr(service, "make_translator", translator)
    pdf = _book(tmp_path / "book.pdf", "The bishop pair is strong, Nf3.")
    first = service.translate_pdf(pdf, "pt", server_url="http://x", source="en", ocr=False)
    rows = list(csv.DictReader(open(first["pairs"], encoding="utf-8-sig", newline="")))
    assert rows[0]["translated_comment"] == "O par de bispos é forte, Cf3." and rows[0]["verified"] == "0"
    reviewed = tmp_path / "book.pt.corrigido.csv"
    with open(reviewed, "w", encoding="utf-8-sig", newline="") as h:
        w = csv.DictWriter(h, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerow({**rows[0], "translated_comment": "O par de bispos é muito forte, Cf3."})

    def no_engine(*a, **k):
        raise AssertionError("the engine was started")

    monkeypatch.setattr(service, "Engine", no_engine)
    settings = Settings(backend="cuda", server="s", model="m.gguf", slots=1, words_per_second=10.0, llama_build="b")
    asked.clear()
    result = service.translate_pdf(pdf, "pt", settings, source="en", ocr=False, review=reviewed)
    assert asked == [] and result["finished"]
    text = "".join(page.get_text() for page in pymupdf.open(result["pdf"]))
    assert "muito forte" in " ".join(text.split())
    rows = list(csv.DictReader(open(result["pairs"], encoding="utf-8-sig", newline="")))
    assert rows[0]["translated_comment"] == "O par de bispos é muito forte, Cf3." and rows[0]["verified"] == "1"
    # another glossary makes the book anew, but not what the reviewer wrote
    glossary = tmp_path / "glossary"
    glossary.mkdir()
    (glossary / "en-pt.csv").write_text("source,target\nbishop,bispo\n", encoding="utf-8")
    monkeypatch.setattr(engine, "GLOSSARY_DIR", glossary)
    result = service.translate_pdf(pdf, "pt", server_url="http://x", source="en", ocr=False)
    assert asked == []
    text = "".join(page.get_text() for page in pymupdf.open(result["pdf"]))
    assert "muito forte" in " ".join(text.split())


def test_a_file_that_is_no_pairs_csv_is_refused(tmp_path):
    from ratica.pairs import read_reviewed
    path = tmp_path / "x.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not a pairs CSV"):
        read_reviewed(path)


def test_only_the_paragraphs_that_match_are_translated_again(tmp_path, monkeypatch):
    """A book translated before never changed: its translations are kept by hash, so a corrected glossary or
    notation reached only new books."""
    from ratica import service
    asked = []

    def translator(url, source, target):
        def translate(text):
            asked.append(text)
            return text.upper()
        return translate

    monkeypatch.setattr(service, "make_translator", translator)
    pdf = _book(tmp_path / "book.pdf", "The bishop pair is strong.")
    service.translate_pdf(pdf, "pt", server_url="http://x", source="en", ocr=False)
    asked.clear()
    service.translate_pdf(pdf, "pt", server_url="http://x", source="en", ocr=False, redo_where="queen")
    assert asked == []
    service.translate_pdf(pdf, "pt", server_url="http://x", source="en", ocr=False, redo_where="BISHOP")
    assert asked == ["The bishop pair is strong."]  # found in the translation
    service.translate_pdf(pdf, "pt", server_url="http://x", source="en", ocr=False, redo_where="BISHOP")
    assert len(asked) == 2  # it had been finished: asked for again, it is done again


def test_a_reviewed_paragraph_is_not_translated_again(tmp_path):
    from ratica.docmodel import Block, Book
    from ratica.queue import JobStore
    book = Book(source="x.pdf", title="t", blocks=[Block(id="p1-0", page=1, kind="paragraph", text="The bishop pair.")])
    store = JobStore(tmp_path / "job.sqlite")
    store.load(book)
    store.save(["p1-0"], "O par de bispos.", "done")
    assert store.apply_review({"The bishop pair.": "O par dos bispos."}, "en", "pt") == 1
    assert store.redo_where("bispos") == 0
    assert store.translations() == {"p1-0": "O par dos bispos."}


def test_text_written_without_spaces_counts_its_words():
    """A Chinese paragraph is one "word" between spaces: a book of hours was announced in minutes, and its speed
    (one word a paragraph) learned for the next books."""
    zh = "在国际象棋的开局阶段，双方首先应当争夺中心，因为控制中心的一方能够更自由地调动自己的棋子。"  # 25 to 30 in English
    book = Book("x.pdf", "x", [Block("b0", "paragraph", zh, 1)])
    assert 15 <= estimate_seconds(book, words_per_second=1.0) <= 35


def test_a_job_whose_record_was_cut_off_is_taken_up_again(tmp_path):
    from ratica.service import OWNER_FILE, job_dir, work_dir
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF")
    d = work_dir(pdf, tmp_path, "pt")
    (d / OWNER_FILE).write_text("", encoding="utf-8")  # the computer went off while it was written
    assert job_dir(pdf, tmp_path, "pt") == d


def test_a_styled_phrase_left_to_find_starts_the_engine(tmp_path, monkeypatch):
    """A term added to the glossary and taken out again: the texts came back from the cache after it was decided that
    no engine was needed, and their phrases in bold were asked of no server ("Invalid URL")."""
    import pymupdf
    from ratica import service, terms
    pdf = tmp_path / "book.pdf"
    with pymupdf.open() as doc:
        page, x = doc.new_page(), 72
        for text, font in (("The first line speaks about ", "helv"), ("quiet strength", "hebo"),
                           (" in every outpost.", "helv")):
            page.insert_text((x, 100), text, fontname=font, fontsize=11)
            x += pymupdf.get_text_length(text, font, 11)
        doc.save(pdf)
    started = []

    class FakeEngine:
        url = "http://engine"

        def __init__(self, *a, **k):
            started.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    def translator(url, source, target):
        end = "posto avançado" if terms.load(source, target) else "casa forte"

        def translate(text):
            return f"A primeira linha fala da força silenciosa em cada {end}."

        def find(text, translation, phrase):
            assert url, "asked with no engine running"
            return "força silenciosa"
        translate.find = find
        return translate

    monkeypatch.setattr(service, "Engine", FakeEngine)
    monkeypatch.setattr(service, "make_translator", translator)
    settings = Settings(backend="cpu", server="s", model="m.gguf", slots=1, words_per_second=1.0, llama_build="")
    for glossary in ([], [("outpost", "posto avançado")], []):
        terms.save("en", "pt", glossary)
        assert service.translate_pdf(pdf, "pt", settings, ocr=False)["finished"]
    assert len(started) == 3


def test_what_one_run_was_given_is_not_kept_with_the_speed_it_taught(monkeypatch, tmp_path):
    from dataclasses import replace
    from ratica import service
    monkeypatch.setenv("RATICA_HOME", str(tmp_path))
    settings = Settings(backend="cuda", server="s", model="m", slots=8, words_per_second=80.0, llama_build="b")
    save_settings(settings)
    service._learn(replace(settings, slots=1), service.LEARN_MIN_WORDS, 100)
    assert load_settings() == replace(settings, real_words_per_second=20.0)


def test_downloads_in_use_do_not_stop_the_others_from_going(tmp_path, monkeypatch):
    from pathlib import Path
    from ratica import paths, service
    monkeypatch.setenv("RATICA_HOME", str(tmp_path))
    paths.models_dir().mkdir(parents=True, exist_ok=True)
    held, other = paths.models_dir() / "a.gguf", paths.models_dir() / "b.gguf"
    for file in (held, other, paths.config_path()):
        file.write_text("{}", encoding="utf-8")
    unlink = Path.unlink

    def in_use(self, *a, **k):
        if self == held:
            raise PermissionError("in use")
        unlink(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", in_use)
    assert service.remove_downloads() == [held]
    assert not other.exists() and not paths.config_path().exists()


@pytest.mark.parametrize("title, written", [("My Sixty Memorable Games", "My Sixty Memorable Games"),
                                            ("THE BISHOP PAIR", "O PAR DE BISPOS"), ("", "O PAR DE BISPOS")])
def test_the_book_keeps_its_title_or_that_of_its_heading_translated(tmp_path, monkeypatch, title, written):
    import re
    import zipfile
    import pymupdf
    from ratica import service
    monkeypatch.setattr(service, "make_translator", lambda *a: lambda t: (
        "O PAR DE BISPOS" if t == "The Bishop Pair" else "As brancas ganham aqui com um lance simples."))
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 80), "The Bishop Pair", fontsize=20)
        page.insert_text((72, 120), "White wins here with a simple move of the rook.", fontsize=11)
        doc.set_metadata({"title": title})
        doc.save(tmp_path / "book.pdf")
    out = service.translate_pdf(tmp_path / "book.pdf", "pt", server_url="http://x", ocr=False)
    with zipfile.ZipFile(out["epub"]) as z:
        assert re.search(r"<dc:title[^>]*>(.*?)<", z.read("EPUB/content.opf").decode()).group(1) == written
