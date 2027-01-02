"""Changing a word or a phrase in the whole translation at once: the window's "Replace…".

Each text changed is saved as a correction, so it can be undone on its own afterwards, and all of them together while
the window is open. A text that would lose a move, a link or code of its original is left as it is.
"""
import re
from dataclasses import dataclass

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from .i18n import number, tr
from .protect import is_intact, protect

TYPING_PAUSE = 250  # milliseconds


@dataclass
class Change:
    """A text of the book (its first block), its translation now and as it would be."""
    block_id: str
    out: str
    new: str
    places: int  # in the text


def changes(rows, find: str, new: str, whole_words: bool = True, match_case: bool = False) -> tuple[list[Change], int]:
    """What replacing ``find`` with ``new`` changes in ``rows`` (``corrections.Row``), and how many texts are left as
    they are because one of their moves would change."""
    if not find.strip():
        return [], 0
    pattern = _pattern(find, whole_words, match_case)
    out, kept = [], 0
    for row in rows:
        text, places = pattern.subn(lambda m: new if match_case else _capital_as(m.group(), find, new), row.out)
        text = " ".join(text.split())  # a word taken away leaves two blanks
        if not places or not text or text == row.out:
            continue
        spans = protect(row.block.text)[1]
        if is_intact(row.out, spans) and not is_intact(text, spans):
            kept += 1
            continue
        out.append(Change(row.block.id, row.out, text, places))
    return out, kept


def _pattern(find: str, whole_words: bool, match_case: bool) -> re.Pattern:
    before = r"(?<!\w)" if whole_words and re.match(r"\w", find) else ""
    after = r"(?!\w)" if whole_words and re.search(r"\w$", find) else ""
    return re.compile(before + re.escape(find) + after, 0 if match_case else re.IGNORECASE)


def _capital_as(was: str, find: str, new: str) -> str:
    """``new`` with the capitals of ``was``: "Peões suspensos" opens a sentence, "PEÕES SUSPENSOS" is a title. Found
    just as the reader typed it ("GM"), it becomes what the reader typed for it."""
    if was == find:
        return new
    if len(was) > 1 and was.isupper():
        return new.upper()
    if was[:1].isupper():
        return new[:1].upper() + new[1:]
    if find[:1].isupper() and new[1:] == new[1:].lower():  # "Cavaleiro" → "Cavalo" typed so, found as "cavaleiro"
        return new[:1].lower() + new[1:]
    return new


class ReplaceDialog(QDialog):
    """Replace in the texts ``rows()`` of the job ``store``; ``on_change`` is told after each change."""

    def __init__(self, store, rows, on_change, find: str = "", parent=None):
        super().__init__(parent)
        self.store, self.rows, self.on_change = store, rows, on_change
        self.before: list[list[tuple]] = []  # of each replacement made, what ``JobStore.put_back`` needs
        self.found: list[Change] = []
        self.setWindowTitle(tr("Replace in the whole translation"))
        self.find, self.new = QLineEdit(find), QLineEdit()
        form = QFormLayout()
        form.addRow(tr("Find"), self.find)
        form.addRow(tr("Replace with"), self.new)
        self.whole_words, self.match_case = QCheckBox(tr("Whole words only")), QCheckBox(tr("Match case"))
        self.whole_words.setChecked(True)
        self.count = QLabel()
        self.count.setWordWrap(True)
        self.count.setMinimumWidth(420)
        self.replace_button, self.undo_button = QPushButton(tr("Replace all")), QPushButton(tr("Undo"))
        close = QPushButton(tr("Close"))
        self.replace_button.setObjectName("primary")
        self.undo_button.setEnabled(False)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        for b, pressed in ((close, self.reject), (self.undo_button, self.undo), (self.replace_button, self.replace)):
            b.setAutoDefault(False)
            b.clicked.connect(pressed)
            buttons.addWidget(b)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.whole_words)
        lay.addWidget(self.match_case)
        lay.addWidget(self.count)
        lay.addLayout(buttons)
        self.typing = QTimer(self, singleShot=True, interval=TYPING_PAUSE)
        self.typing.timeout.connect(self.look)
        for box in (self.whole_words, self.match_case):
            box.toggled.connect(lambda _: self.look())
        for line in (self.find, self.new):
            line.textChanged.connect(lambda _: self._on_typed())
        self.look()

    def _on_typed(self):
        """Look once the typing pauses: a common word takes seconds in a big book. Until then nothing is replaced."""
        self.replace_button.setEnabled(False)
        self.typing.start()

    def look(self):
        """Count what would change."""
        self.typing.stop()
        self.found, kept = changes(self.rows(), self.find.text(), self.new.text(), self.whole_words.isChecked(),
                                   self.match_case.isChecked())
        self.replace_button.setEnabled(bool(self.found))
        if not self.find.text().strip():
            self.count.setText(tr("The moves are never changed. Each text changed is saved as a correction."))
            return
        note = tr("To change: {places} places in {texts} texts.", places=number(sum(c.places for c in self.found)),
                  texts=number(len(self.found)))
        if kept:
            note += " " + tr("{n} texts are left as they are, because a move, a link or code would change.",
                             n=number(kept))
        self.count.setText(note)

    def replace(self):
        n = len(self.found)
        self.before.append(self.store.correct_all({c.block_id: c.new for c in self.found}))
        self.undo_button.setEnabled(True)
        self.on_change()
        self.look()
        self.count.setText(tr("Changed: {n} texts.", n=number(n)))

    def undo(self):
        """Take back the last replacement; pressed again, the one before it."""
        self.store.put_back(self.before.pop())
        self.undo_button.setEnabled(bool(self.before))
        self.on_change()
        self.look()
