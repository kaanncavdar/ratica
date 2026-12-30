"""The window in another language: every text of it has its translation."""
import ast
import json
import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ratica import corrections, engine, gui, i18n, queue  # noqa: E402

SOURCE = Path(i18n.__file__).parent
PT = json.loads((i18n.LOCALE_DIR / "pt.json").read_text(encoding="utf-8"))
NAMES = re.compile(r"\{(\w+)\}")


@pytest.fixture
def portuguese():
    i18n.use("pt_BR")
    yield
    i18n.use("en")


def _texts_in_the_code() -> set[str]:
    """The literals given to ``tr``, and the names of the lists it is given one by one."""
    found = set(engine.LANGUAGES.values()) | {c for c in corrections.COLUMNS if c}
    for choices in (gui.NOTATION_CHOICES, gui.FRAME_CHOICES, gui.PDF_CHOICES, corrections.FILTERS):
        found |= {label for _, label in choices}
    for file in SOURCE.glob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "tr":
                text = node.args[0]
                for part in (text.body, text.orelse) if isinstance(text, ast.IfExp) else (text,):
                    if isinstance(part, ast.Constant):
                        found.add(part.value)
    return found


def test_every_text_of_the_window_is_translated_and_no_other_is_kept():
    assert _texts_in_the_code() == set(PT["texts"])


@pytest.mark.parametrize("part", ["texts", "messages"])
def test_a_translation_has_the_values_of_its_text(part):
    for text, out in PT[part].items():
        assert out.strip() and set(NAMES.findall(text)) == set(NAMES.findall(out)), text


def test_every_reason_a_text_stays_in_the_original_is_translated(portuguese):
    for reason in (queue.LOST_KEPT, queue.TOO_LONG, queue.LEFT_OUT, queue.DECLINED, queue.LOST_PLACEHOLDERS,
                   queue.CUT_OFF, queue.REFUSED, queue.REFUSED + ": 5000 tokens"):
        assert i18n.said(reason) != reason


def test_messages_already_written_are_translated_with_their_values(portuguese):
    assert i18n.said("this PDF: unknown") == "this PDF: unknown"  # one with no translation stays
    assert i18n.said("could not write C:\\a.pdf (denied). If another program has it open, close it and translate "
                     "again: the translation is saved.").startswith("não foi possível gravar C:\\a.pdf (denied).")
    # a message inside another
    read = ("the scanned pages were read here with Tesseract (eng): its figurines were read again with "
            "ChessVisionOFF's glyph model, but some moves may still be wrong, and the translation keeps those errors")
    assert "Tesseract (eng): as figurinhas foram relidas" in i18n.said(read)


def test_the_messages_translated_are_still_those_of_the_code():
    """A message reworded in its module would come out in English without a word: its first words are looked for."""
    code = " ".join((SOURCE / f"{m}.py").read_text(encoding="utf-8") for m in (
        "service", "install", "engine", "extract", "keeplist", "queue"))
    joined = re.sub(r'"\s*\n\s*(?:\(?\s*)f?"', "", code)  # texts written over several lines
    for message in PT["messages"]:
        longest = max(re.split(r"\{\w+\}", message), key=len).split("\n")[0].rstrip(": ")
        assert longest in joined, message


def test_numbers_are_written_as_the_language_does(portuguese):
    assert i18n.number(12345) == "12.345" and i18n.number(1234.5, 1) == "1.234,5"
    i18n.use("en")
    assert i18n.number(1234.5, 1) == "1,234.5"


def test_a_language_with_no_translation_is_shown_in_english():
    i18n.use("fr_FR")
    assert i18n.tr("Translate") == "Translate" and i18n.said("x") == "x"


def test_the_window_opens_in_portuguese(qtbot, portuguese, monkeypatch, book_pdf):
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QLabel
    monkeypatch.setattr(gui, "load_settings", lambda: None)
    w = gui.MainWindow(server_url="http://x")
    qtbot.addWidget(w)
    with qtbot.waitSignal(w.book_opened, timeout=20000):
        w.open_pdf(book_pdf)
    assert "3 páginas" in w.book_info.text() and w.start_button.text() == "Traduzir"
    shown = {x.text() for kind in (QAbstractButton, QLabel) for x in w.findChildren(kind)}
    shown |= {c.itemText(i) for c in w.findChildren(QComboBox) for i in range(c.count())}
    english = {text for text, out in PT["texts"].items() if out != text}
    assert not shown & english
