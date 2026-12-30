"""The window where the reader writes the glossary of a pair of languages (see ``terms``)."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from . import terms
from .engine import language_name
from .i18n import said, tr


class GlossaryDialog(QDialog):
    """Edit the terms from ``source`` to ``target``. After it closes, ``changed`` says whether they changed."""

    def __init__(self, source: str, target: str, parent=None):
        super().__init__(parent)
        self.pair = source, target
        self.changed = False
        self.setWindowTitle(tr("Your glossary"))
        self.resize(560, 480)
        lay = QVBoxLayout(self)
        about = QLabel(tr("How you want each term translated, in all your books. Your terms come before the chess "
                          "terms Ratica already knows."))
        about.setWordWrap(True)
        lay.addWidget(about)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([tr(language_name(source)), tr(language_name(target))])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        lay.addWidget(self.table, 1)

        self.add_button = QPushButton(tr("Add term"))
        self.add_button.clicked.connect(self.add)
        self.remove_button = QPushButton(tr("Remove"))
        self.remove_button.clicked.connect(self.remove)
        self.import_button = QPushButton(tr("From file…"))
        self.import_button.setToolTip(tr("Add the terms of a table (.csv, .xlsx or .ods): the term in the first "
                                         "column, its translation in the second"))
        self.import_button.clicked.connect(self.choose_file)
        self.cancel_button = QPushButton(tr("Cancel"))
        self.cancel_button.clicked.connect(self.reject)
        self.save_button = QPushButton(tr("Save"))
        self.save_button.setObjectName("primary")
        self.save_button.clicked.connect(self.save)
        row = QHBoxLayout()
        for button in (self.add_button, self.remove_button, self.import_button):
            row.addWidget(button)
        row.addStretch(1)
        row.addWidget(self.cancel_button)
        row.addWidget(self.save_button)
        lay.addLayout(row)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)  # Enter ends the typing in a cell, not the window
        QShortcut(QKeySequence.StandardKey.Delete, self.table, activated=self.remove,
                  context=Qt.ShortcutContext.WidgetShortcut)
        self.saved = terms.load(source, target)
        self.show_terms(self.saved)

    def show_terms(self, found):
        self.table.setRowCount(0)
        for pair in found:
            self._append(*pair)

    def _append(self, term: str, translation: str):
        n = self.table.rowCount()
        self.table.insertRow(n)
        for column, text in enumerate((term, translation)):
            self.table.setItem(n, column, QTableWidgetItem(text))

    def rows(self) -> list[tuple[str, str]]:
        """What the table has, as it was typed."""
        def cell(n, column):
            item = self.table.item(n, column)
            return item.text().strip() if item else ""
        return [(cell(n, 0), cell(n, 1)) for n in range(self.table.rowCount())]

    def add(self):
        """A new line, ready to be typed in."""
        self._append("", "")
        item = self.table.item(self.table.rowCount() - 1, 0)
        self.table.setCurrentItem(item)
        self.table.editItem(item)

    def remove(self):
        for n in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(n)

    def choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Choose a glossary"), str(Path.home()),
                                              f"{tr('Tables')} ({terms.TABLE_FILTER})")
        if path:
            self.add_file(path)

    def add_file(self, path):
        """Add the terms of a table; those already here take its translation."""
        try:
            found = terms.read_file(path)
        except terms.KeepListError as e:
            QMessageBox.warning(self, "Ratica", tr("This glossary cannot be read:\n{error}", error=said(str(e))))
            return
        if not found:
            QMessageBox.warning(self, "Ratica", tr("There are no terms with a translation in {file}.",
                                                   file=Path(path).name))
            return
        self.show_terms(terms.tidy([*self.rows(), *found]))

    def save(self):
        """Save and close, unless a term has no translation yet."""
        self.table.setCurrentItem(None)  # what is being typed in a cell counts
        for n, (term, translation) in enumerate(self.rows()):
            if bool(term) != bool(translation):
                self.table.setCurrentCell(n, 1 if term else 0)
                QMessageBox.warning(self, "Ratica", tr("“{text}” is alone in its line: write the term and its "
                                                       "translation, or remove the line.", text=term or translation))
                return
        new = terms.tidy(self.rows())
        if new != self.saved:
            try:
                terms.save(*self.pair, new)
            except OSError as e:
                QMessageBox.warning(self, "Ratica", tr("The glossary could not be saved:\n{error}", error=e))
                return
            self.changed = True
        self.accept()
