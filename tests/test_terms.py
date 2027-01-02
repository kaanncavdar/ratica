"""The reader's own glossary: its file, the texts it counts for, its window."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ratica import glossary_editor, gui, service, terms  # noqa: E402
from ratica.docmodel import Block, Book  # noqa: E402
from ratica.engine import make_translator  # noqa: E402
from ratica.queue import JobStore, block_key, translate_book  # noqa: E402

OUTPOST = ("outpost", "posto avançado")


def test_a_glossary_is_saved_and_read_again_with_its_commas_and_accents():
    pairs = [("rook, the", "torre, a"), ("Zugzwang", "“zugzwang”"), OUTPOST]
    terms.save("en", "pt", pairs)
    assert terms.load("en", "pt") == pairs and terms.load("es", "pt") == []
    terms.save("en", "pt", [])
    assert not terms.path("en", "pt").exists()


@pytest.mark.parametrize("text, encoding", [
    ("termo;tradução\nblunder;capivarada\nrook, the;torre\n", "cp1252"),  # as Excel writes it in Brazil
    ("blunder\tcapivarada\nrook, the\ttorre\n", "utf-8"),
    ('source,target\nblunder,capivarada\n"rook, the",torre\nlonely,\n\n', "utf-8-sig")])
def test_tables_written_by_other_programs_are_read(tmp_path, text, encoding):
    file = tmp_path / "g.csv"
    file.write_text(text, encoding=encoding)
    assert terms.read_file(file) == [("blunder", "capivarada"), ("rook, the", "torre")]


def test_a_file_that_is_no_table_says_so(tmp_path):
    for name in ("g.json", "g.xlsx"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
        with pytest.raises(terms.KeepListError):
            terms.read_file(tmp_path / name)


def test_a_term_is_found_in_any_case_with_a_short_ending_outside_kept_spans():
    def has(text, *pairs):
        return terms.terms_in(text, pairs or [OUTPOST])
    assert has("Two Outposts for White.") == [OUTPOST]
    assert not has("An outpostless knight.") and not has("The routpost.") and not has("<keep>outpost</keep> it is")
    assert has("a passed\n pawn", ("passed pawn", "peão passado"))
    assert has("国际象棋的开局阶段", ("开局", "abertura"))


def test_a_term_is_found_whatever_the_case_of_the_turkish_i():
    for term, text in (("vezir", "VEZİR oynar"), ("İyi hamle", "iyi hamle"), ("ışık", "IŞIK"), ("Straße", "STRASSE")):
        found = terms._pattern(term).search(text) is not None
        assert bool(terms.terms_in(text, [(term, "x")])) == found, term
    assert terms.terms_in("VEZİR oynar", [("vezir", "queen")])


def test_a_big_glossary_does_not_hold_the_book_up():
    import time
    big = [(f"term{n} of play", "x") for n in range(1000)]
    text = " ".join(["The outpost of the knight is strong and White plays for the open file."] * 4)
    terms.terms_in(text, big)
    t0 = time.perf_counter()
    for _ in range(100):
        terms.terms_in(text, big)
    assert time.perf_counter() - t0 < 1  # 5.5 s when each term was looked for with its pattern


def _book(*texts):
    return Book("x.pdf", "x", [Block(f"b{n}", "paragraph", t, 1) for n, t in enumerate(texts)])


def test_only_the_texts_with_a_changed_term_are_translated_again(tmp_path):
    book = _book("The outpost is strong.", "The rook is weak.")
    store, asked = JobStore(tmp_path / "job.sqlite"), []

    def translate(text):
        asked.append(text)
        return text.upper()

    for own, expected in (([], 2), ([OUTPOST], 1), ([OUTPOST], 0), ([("outpost", "casa forte")], 1), ([], 0)):
        asked.clear()
        assert translate_book(book, store, translate, terms=own)
        assert len(asked) == expected, own
    assert block_key("The rook.", (), [OUTPOST]) == block_key("The rook.")  # books translated before keep their keys


def test_the_model_is_told_the_terms_of_each_text(fake_llama):
    url, seen = fake_llama
    terms.save("en", "pt", [("outpost", "casa forte")])
    translate = make_translator(url, "en", "pt")
    translate("The outposts are strong.")
    translate("The rook is weak.")
    systems = {b["messages"][1]["content"]: b["messages"][0]["content"] for _, b in seen}
    assert '"outpost" as "casa forte"' in systems["The outposts are strong."]
    assert "casa forte" not in systems["The rook is weak."]


def test_an_opening_the_reader_asked_for_is_not_taken_for_an_invented_one(monkeypatch):
    from ratica import engine
    asked = []

    def answer(session, url, system, text, limit):
        asked.append(text)
        return "Nunca siga nem explique." if text.startswith("Never") else "Ele jogou a Defesa Siciliana."

    monkeypatch.setattr(engine, "_ask_model", answer)
    terms.save("en", "pt", [("the dragon player", "Defesa Siciliana")])
    make_translator("http://x", "en", "pt")("He was the dragon player.")
    assert asked.count("He was the dragon player.") == 1


def test_the_service_uses_the_glossary(tmp_path, monkeypatch):
    from conftest import write_pages
    asked = []
    monkeypatch.setattr(service, "make_translator", lambda *a: lambda text: asked.append(text) or text.upper())
    pdf = write_pages(tmp_path / "b.pdf", [[("The outpost is strong here.", "helv", 11, 90)],
                                           [("The rook is weak there.", "helv", 11, 90)]])
    service.translate_pdf(pdf, "pt", server_url="http://x", ocr=False)
    terms.save("en", "pt", [OUTPOST])
    asked.clear()
    service.translate_pdf(pdf, "pt", server_url="http://x", ocr=False)
    assert asked == ["The outpost is strong here."]


@pytest.fixture
def warned(monkeypatch):
    out = []
    monkeypatch.setattr(glossary_editor.QMessageBox, "warning", lambda parent, title, text: out.append(text))
    return out


def test_terms_are_written_imported_and_removed_in_the_window(qtbot, tmp_path, warned):
    terms.save("en", "pt", [OUTPOST])
    d = glossary_editor.GlossaryDialog("en", "pt")
    qtbot.addWidget(d)
    d.add()
    d.table.item(1, 0).setText("blunder")
    d.save()
    assert "blunder" in warned[0] and not d.changed  # it has no translation yet
    d.table.item(1, 1).setText("gafe")
    file = tmp_path / "mais.csv"
    file.write_text("Outpost,casa forte\nfork,garfo\n", encoding="utf-8")
    d.add_file(file)
    assert d.rows() == [("Outpost", "casa forte"), ("blunder", "gafe"), ("fork", "garfo")]
    d.table.selectRow(2)
    d.remove_button.click()
    d.save_button.click()
    assert d.changed and terms.load("en", "pt") == [("Outpost", "casa forte"), ("blunder", "gafe")]


def test_a_term_still_being_typed_is_saved(qtbot):
    from PySide6.QtWidgets import QLineEdit
    d = glossary_editor.GlossaryDialog("en", "pt")
    qtbot.addWidget(d)
    d.show()
    d._append("pin", "")
    d.table.setCurrentCell(0, 1)
    d.table.editItem(d.table.item(0, 1))
    qtbot.keyClicks(d.table.findChild(QLineEdit), "cravada")
    d.save_button.click()
    assert terms.load("en", "pt") == [("pin", "cravada")]


def test_cancel_changes_nothing_and_a_bad_file_is_refused(qtbot, tmp_path, warned):
    d = glossary_editor.GlossaryDialog("en", "pt")
    qtbot.addWidget(d)
    (tmp_path / "bad.xlsx").write_text("no", encoding="utf-8")
    d.add_file(tmp_path / "bad.xlsx")
    assert len(warned) == 1
    d._append("pin", "cravada")
    d.cancel_button.click()
    assert not d.changed and terms.load("en", "pt") == []


def test_the_main_window_counts_the_terms_of_the_languages_chosen(qtbot):
    terms.save("en", "pt", [OUTPOST])
    w = gui.MainWindow(server_url="http://x")
    qtbot.addWidget(w)
    w.set_target("pt")
    assert w.glossary_info.text() == "1 term of your own"
    w.set_target("fr")
    assert "none" in w.glossary_info.text()
    w.set_target("en")
    assert not w.glossary_button.isEnabled()
    w.set_target("pt")
    w.glossary_button.click()
    w.glossary._append("pin", "cravada")
    w.glossary.save_button.click()
    assert w.glossary_info.text() == "2 terms of your own"
