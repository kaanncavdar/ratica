"""The window where a reader corrects a translation: each text beside its original, with the page it came from.

A correction is saved in the book's job as soon as the reader leaves the text (``JobStore.correct``), as a review
brought back from the pairs CSV is: translating the book again keeps it. The PDF and the EPUB take the corrections
when they are written again, which needs no engine (``service.write_book``).

In a scanned book, the moves the OCR seems to have misread are looked for in the background (``legality``) and shown
with the move that fits; only the reader changes them. When such a book was read again and a text corrected before reads
otherwise now, the correction is offered for it.
"""
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher

import pymupdf
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPalette, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QTableView, QVBoxLayout, QWidget)

from . import diagram_ocr, sideways
from .docmodel import Block, Book
from .i18n import number, said, tr
from .legality import Suspect, suspects
from .notation import is_notation_only
from .protect import find_whole, is_intact, protect
from .queue import JobStore
from .replacing import ReplaceDialog

ALL, TO_CHECK, CORRECTED, SUSPECT = "all", "check", "corrected", "suspect"
FILTERS = ((ALL, "All texts"), (TO_CHECK, "To check"), (CORRECTED, "Corrected"))
COLUMNS = ("Page", "Original", "Translation", "")
PAGE_DPI = 144  # sharp enough for the page pane of a large window
ALIKE, SURELY_ALIKE = 0.8, 0.9  # how alike two readings of one text are, on the same page and when the page is not known
ACCENT = QColor("#1c6a86")


def one_line(text: str) -> str:
    return " ".join(text.split())


@dataclass(eq=False)  # each row is itself: comparing two would compare their blocks
class Row:
    """A text of the book and its translation; ``places`` counts the blocks that have this same text."""
    block: Block
    out: str
    status: str
    reason: str
    places: int = 1
    suspects: list[Suspect] = field(default_factory=list)
    earlier: str = ""  # what the reader made of this text when the book was read otherwise

    @property
    def corrected(self) -> bool:
        return self.status == "reviewed"

    @property
    def moves_differ(self) -> bool:
        return self.differs(self.out)

    def differs(self, translation: str) -> bool:
        """``translation`` lacks a move of the original, a suspect one read as the suggestion where it was changed."""
        left = self.suspects_in(translation)
        text = self.block.text
        for s in reversed(self.suspects):
            if s not in left:
                text = text[:s.start] + s.better + text[s.end:]
        return moves_differ(self.block.text, translation) and moves_differ(text, translation)

    def suspects_in(self, translation: str) -> list[Suspect]:
        """The suspect moves that ``translation`` still has as they were read."""
        return [s for s in self.suspects
                if len(find_whole(s.read, translation)) >= max(1, len(find_whole(s.read, self.block.text)))]

    @property
    def suspect(self) -> bool:
        """A suspect move nobody changed; the model may have written it otherwise, a reader not without looking."""
        return bool(self.suspects_in(self.out) if self.corrected else self.suspects)

    @property
    def to_check(self) -> bool:
        """Left in the source language, or corrected into other moves (the model's own are checked as they come), or
        corrected before the book was read again."""
        return (self.status == "kept_source" or (self.corrected and self.moves_differ)
                or bool(self.earlier) and not self.corrected)

    @property
    def label(self) -> str:
        if self.suspect:
            return tr("suspect move")
        if self.corrected:
            return tr("moves differ") if self.moves_differ else tr("corrected")
        if self.status == "kept_source":
            return tr("not translated")
        return tr("corrected before") if self.earlier else ""


def moves_differ(original: str, translation: str) -> bool:
    """A move, or other text kept as it is (a URL, code), of the original is not in the translation."""
    return not is_intact(translation, protect(original)[1])


def find_suspects(book: Book, source: str) -> list[Suspect]:
    """The suspect moves of ``book``, its printed boards read to know the positions. ``book`` is left as it is."""
    copy = replace(book, blocks=[replace(b) if b.kind == "image" else b for b in book.blocks])
    diagram_ocr.read_book(copy)
    return suspects(copy, source)


def suggest(row: Row, translation: str) -> tuple[Suspect, str] | None:
    """The first suspect move left in ``translation``, and the translation with the suggestion in its place."""
    for s in row.suspects_in(translation):
        nth = sum(start < s.start for start, _ in find_whole(s.read, row.block.text))
        places = find_whole(s.read, translation)
        start, end = places[min(nth, len(places) - 1)]
        return s, translation[:start] + s.better + translation[end:]
    return None


def earlier_correction(block: Block, kept: list[tuple[str, str, int]]) -> str:
    """Of the corrections of texts the book does not have any more (``JobStore.kept_corrections``), the one made of this
    block as it was read before; "" when there is none."""
    best, found = 0.0, ""
    for src, out, page in kept:
        if page not in (0, block.page):
            continue
        match = SequenceMatcher(None, src, block.text, autojunk=False)
        least = ALIKE if page else SURELY_ALIKE
        if match.real_quick_ratio() >= least and match.quick_ratio() >= least and (alike := match.ratio()) >= max(
                least, best):
            best, found = alike, out
    return found


def homeless_corrections(kept: list[tuple[str, str, int]], rows: list[Row]) -> list[tuple[str, str, int]]:
    """Of the corrections ``kept``, those offered for no text, nor made of one again."""
    placed = {r.earlier for r in rows} | {r.out for r in rows if r.corrected}
    return [k for k in kept if k[1] not in placed]


def rows_of(book: Book, store: JobStore, found: list[Suspect] = ()) -> list[Row]:
    """The translated texts of the book in reading order, each once: a running header is corrected in one place.
    Lines of moves alone are left out, unless a move in them is among the suspects ``found``, and so is a text that
    changed since it was translated."""
    texts, suspect = {b.id: b.text for b in book.blocks}, defaultdict(dict)
    for s in found:  # by text, as the rows are; the same place in it once
        suspect[texts[s.block_id]].setdefault(s.start, s)
    saved = store.entries()
    blocks = [b for b in book.blocks if b.translatable and b.id in saved and saved[b.id][0] == b.text
              and (b.text in suspect or not is_notation_only(b.text))]
    places = Counter(b.text for b in blocks)
    first = {}
    for b in blocks:
        first.setdefault(b.text, b)
    kept = store.kept_corrections()
    return [Row(b, *saved[b.id][1:], places[b.text], [s for _, s in sorted(suspect[b.text].items())],
                earlier_correction(b, kept)) for b in first.values()]


class TextsModel(QAbstractTableModel):
    """The texts that pass the filter and the search."""

    def __init__(self, rows: list[Row], parent=None):
        super().__init__(parent)
        self.rows = rows
        self.shown = list(rows)

    def show_only(self, which: str, search: str):
        needle = search.casefold().strip()
        wanted = {ALL: lambda r: True, TO_CHECK: lambda r: r.to_check, CORRECTED: lambda r: r.corrected,
                  SUSPECT: lambda r: r.suspect}[which]
        self.beginResetModel()
        self.shown = [r for r in self.rows if wanted(r)
                      and (needle in r.block.text.casefold() or needle in r.out.casefold())]
        self.endResetModel()

    def changed(self, row: Row):
        if row in self.shown:
            n = self.shown.index(row)
            self.dataChanged.emit(self.index(n, 0), self.index(n, len(COLUMNS) - 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.shown)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return tr(COLUMNS[section]) if COLUMNS[section] else ""
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        row = self.shown[index.row()]
        return (str(row.block.page), one_line(row.block.text), one_line(row.out), row.label)[index.column()]


class PageView(QScrollArea):
    """The page of the book a text is on, with a box round the text."""

    def __init__(self, book: Book):
        super().__init__()
        self.doc = pymupdf.open(book.source)
        sideways.turn(self.doc, book.sideways)  # upright, to be read beside the translation
        self.page_shown = None  # (page number, its picture)
        self.marked: QPixmap | None = None  # the picture with the box
        self.top = 0.0  # where the text starts, as a share of the page's height
        self.picture = QLabel()
        self.setWidget(self.picture)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)

    def close_book(self):
        self.doc.close()

    def show_block(self, block: Block | None):
        if block is None:
            self.marked = None
            self.picture.clear()
            return
        page = self.doc[block.page - 1]
        if self.page_shown is None or self.page_shown[0] != block.page:
            pix = page.get_pixmap(dpi=PAGE_DPI, alpha=False)
            image = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888)
            self.page_shown = (block.page, QPixmap.fromImage(image))
        self.marked = QPixmap(self.page_shown[1])
        scale = PAGE_DPI / 72
        rects = [pymupdf.Rect(p.rect) * page.rotation_matrix for p in block.parts if p.page == block.page]
        painter = QPainter(self.marked)
        painter.setPen(ACCENT)
        fill = QColor(ACCENT)
        fill.setAlpha(45)
        painter.setBrush(fill)
        for r in rects:
            painter.drawRect(QRectF(r.x0 * scale - 3, r.y0 * scale - 3, r.width * scale + 6, r.height * scale + 6))
        painter.end()
        self.top = min((r.y0 for r in rects), default=0) / page.rect.height
        self._fit()

    def _fit(self):
        if self.marked is None:
            return
        picture = self.marked.scaledToWidth(max(self.viewport().width(), 50),
                                            Qt.TransformationMode.SmoothTransformation)
        self.picture.setPixmap(picture)
        self.picture.resize(picture.size())
        self.verticalScrollBar().setValue(int(self.top * picture.height() - self.viewport().height() / 3))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()


class _Finder(QObject):
    """Looks for the suspect moves in a thread; ``found`` brings them, or None when it could not."""
    found = Signal(object)

    def start(self, book: Book, source: str):
        threading.Thread(target=self._run, args=(book, source), daemon=True).start()

    def _run(self, book: Book, source: str):
        try:
            result = find_suspects(book, source)
        except Exception:  # an aid only: the corrections go on without it
            result = None
        try:
            self.found.emit(result)
        except RuntimeError:  # the program is closing
            pass


class CorrectionsDialog(QDialog):
    """Correct the translation of ``book``, saved in the job at ``db``. After it closes, ``changed`` says whether
    anything was corrected and ``write_asked`` whether to write the book again."""

    def __init__(self, book: Book, db, parent=None):
        super().__init__(parent)
        self.store = JobStore(db)
        self.book = book
        self.kept = self.store.kept_corrections()
        self.finder = None
        self.complete = self.store.is_complete(book)
        self.changed = self.write_asked = False
        self.row: Row | None = None  # the text in the editor
        self.model = TextsModel(rows_of(book, self.store), self)
        self.setWindowTitle(tr("Correct the translation"))
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(1180, 760)

        self.page = PageView(book)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self._texts_side())
        split.addWidget(self.page)
        split.setSizes([740, 440])
        split.setChildrenCollapsible(False)
        lay = QVBoxLayout(self)
        lay.addWidget(split, 1)
        lay.addLayout(self._bottom_row())
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)  # Enter in the search box presses nothing
        for keys, step in (("Ctrl+Down", 1), ("Ctrl+Up", -1)):
            QShortcut(QKeySequence(keys), self, activated=lambda s=step: self.go(s))
        QShortcut(QKeySequence("Ctrl+H"), self, activated=self.open_replace)
        self.refilter()
        self.editor.setFocus()
        if book.scanned_pages:
            self.filter.addItem(tr("Suspect moves (looking…)"), SUSPECT)
            self.filter.setItemData(self.filter.count() - 1, tr("Moves of scanned pages that cannot be played where "
                                    "they stand, most of them misread by the OCR"), Qt.ItemDataRole.ToolTipRole)
            self.finder = _Finder()
            self.finder.found.connect(self._on_found)
            self.finder.start(book, self.store.source_language() or "en")

    # --- window parts ------------------------------------------------------------------------------------------
    def _texts_side(self) -> QWidget:
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search the original and the translation"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self.refilter())
        self.filter = QComboBox()
        for code, label in FILTERS:
            self.filter.addItem(tr(label), code)
        self.filter.setItemData(1, tr("Texts left in the original language, and corrections whose moves differ from "
                                   "the original's"), Qt.ItemDataRole.ToolTipRole)
        self.filter.currentIndexChanged.connect(lambda _: self.refilter())
        self.count = QLabel()
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.filter)
        top.addWidget(self.count)
        self.replace_button = QPushButton(tr("Replace…"))
        self.replace_button.setToolTip(tr("Change a word or a phrase in the whole translation (Ctrl+H)"))
        self.replace_button.clicked.connect(self.open_replace)
        top.addWidget(self.replace_button)

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setWordWrap(False)
        colours = self.table.palette()  # the current text stands out while the editor has the keyboard, too
        for role in (QPalette.ColorRole.Highlight, QPalette.ColorRole.HighlightedText):
            colours.setColor(QPalette.ColorGroup.Inactive, role, colours.color(QPalette.ColorGroup.Active, role))
        self.table.setPalette(colours)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        for n, width in ((0, 55), (3, 110)):
            self.table.setColumnWidth(n, width)
        for n in (1, 2):
            header.setSectionResizeMode(n, QHeaderView.ResizeMode.Stretch)
        self.table.selectionModel().currentRowChanged.connect(lambda now, _: self._on_row(now))

        self.original, self.editor = QPlainTextEdit(), QPlainTextEdit()
        self.original.setReadOnly(True)
        self.editor.textChanged.connect(self._on_typed)
        panes = QHBoxLayout()
        for label, pane in (("Original", self.original), ("Translation", self.editor)):
            title = QLabel(tr(label))
            title.setBuddy(pane)
            pane.setAccessibleName(tr(label))
            column = QVBoxLayout()
            column.addWidget(title)
            column.addWidget(pane)
            panes.addLayout(column, 1)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)

        self.previous_button, self.next_button = QPushButton(tr("Previous")), QPushButton(tr("Next"))
        self.previous_button.setToolTip(tr("Ctrl+Up"))
        self.next_button.setToolTip(tr("Ctrl+Down"))
        self.previous_button.clicked.connect(lambda: self.go(-1))
        self.next_button.clicked.connect(lambda: self.go(1))
        self.undo_button = QPushButton(tr("Undo correction"))
        self.undo_button.setToolTip(tr("Put the machine's translation of this text back"))
        self.undo_button.clicked.connect(self.undo)
        moves = QHBoxLayout()
        moves.addWidget(self.previous_button)
        moves.addWidget(self.next_button)
        moves.addWidget(self.undo_button)
        self.suggestion_button = QPushButton()
        self.suggestion_button.setToolTip(tr("Put the move that fits in the translation"))
        self.suggestion_button.clicked.connect(self._on_suggestion)
        moves.addWidget(self.suggestion_button)
        self.earlier_button = QPushButton(tr("Your earlier correction"))
        self.earlier_button.clicked.connect(lambda: self.editor.setPlainText(self.row.earlier))
        moves.addWidget(self.earlier_button)
        moves.addStretch(1)

        editing = QWidget()
        below = QVBoxLayout(editing)
        below.setContentsMargins(0, 0, 0, 0)
        below.addLayout(panes, 1)
        below.addWidget(self.note)
        below.addLayout(moves)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.table)
        split.addWidget(editing)
        split.setSizes([380, 280])
        split.setChildrenCollapsible(False)
        side = QWidget()
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        return side

    def _bottom_row(self) -> QHBoxLayout:
        hint = QLabel(tr("Corrections are saved as you go. Moves are shown as the book prints them.")
                      if self.complete else
                      tr("Corrections are saved as you go. They go into the book when its translation is finished."))
        self.close_button = QPushButton(tr("Close"))
        self.close_button.clicked.connect(self.reject)
        self.write_button = QPushButton(tr("Write the book again"))
        self.write_button.setObjectName("primary")
        self.write_button.setToolTip(tr("Make the PDF and the EPUB with the corrections"))
        self.write_button.setVisible(self.complete)
        self.write_button.clicked.connect(self._on_write)
        row = QHBoxLayout()
        row.addWidget(hint, 1)
        self.homeless = homeless_corrections(self.kept, self.model.rows)
        if self.homeless:
            other = QPushButton(tr("Other earlier corrections ({n})…", n=number(len(self.homeless))))
            other.setToolTip(tr("Corrections made before the book was read again, of texts not found in it now"))
            other.clicked.connect(self.show_homeless)
            row.addWidget(other)
        row.addWidget(self.close_button)
        row.addWidget(self.write_button)
        return row

    def show_homeless(self):
        """The earlier corrections that no text of the book is offered, to be copied by hand."""
        self.homeless_window = QDialog(self)
        self.homeless_window.setWindowTitle(tr("Other earlier corrections"))
        self.homeless_window.resize(700, 480)
        text = QPlainTextEdit("\n\n".join(
            (tr("Page {n}", n=page) + "\n" if page else "") + f"{src}\n→ {out}" for src, out, page in self.homeless))
        text.setReadOnly(True)
        QVBoxLayout(self.homeless_window).addWidget(text)
        self.homeless_window.open()

    # --- the list ----------------------------------------------------------------------------------------------
    def refilter(self):
        """List the texts the filter and the search let through, staying on the current one if it is among them."""
        self.save()
        row = self.row
        self.model.show_only(self.filter.currentData(), self.search.text())
        shown = self.model.shown
        self.count.setText(tr("1 text") if len(shown) == 1 else tr("{n} texts", n=number(len(shown))))
        if shown:
            self._select(shown.index(row) if row in shown else 0)
        else:
            self._show(None)

    def _on_found(self, found: list[Suspect] | None):
        """The suspect moves are known. The text being corrected stays as it is, and so does the list until it is
        filtered again, unless it is the list of suspects that was waiting."""
        if self.finder is None:  # closed meanwhile
            return
        old = {r.block.text: r for r in self.model.rows}
        rows = []
        for new in rows_of(self.book, self.store, found or []):
            row = old.get(new.block.text, new)
            row.suspects = new.suspects
            rows.append(row)
        self.model.rows = rows
        for row in self.model.shown:
            if row.suspects:
                self.model.changed(row)
        n = self.filter.findData(SUSPECT)
        self.filter.setItemText(n, tr("Suspect moves (not checked)") if found is None else
                                tr("Suspect moves ({n})", n=number(sum(r.suspect for r in rows))))
        if self.filter.currentIndex() == n:
            self.refilter()
        else:
            self._refresh_text()

    def go(self, step: int):
        n = self.table.currentIndex().row() + step
        if 0 <= n < len(self.model.shown):
            self._select(n)

    def _select(self, n: int):
        index = self.model.index(n, 1)
        self.table.setCurrentIndex(index)
        self.table.scrollTo(index)

    def _on_row(self, index):
        if index.isValid():
            self.save()
            self._show(self.model.shown[index.row()])

    # --- the text ----------------------------------------------------------------------------------------------
    def _show(self, row: Row | None):
        self.row = row
        self.original.setPlainText(row.block.text if row else "")
        self.editor.blockSignals(True)  # shown, not typed
        self.editor.setPlainText(row.out if row else "")
        self.editor.blockSignals(False)
        self.editor.setEnabled(row is not None)
        self.page.show_block(row.block if row else None)
        self._refresh_text()

    def _typed(self) -> str | None:
        """What the reader made of the text; None when it is as it was, or was left empty."""
        if self.row is None:
            return None
        text = one_line(self.editor.toPlainText())
        return text if text and text != one_line(self.row.out) else None

    def _on_typed(self):
        self._refresh_text()

    def _refresh_text(self):
        """The note under the text, and the buttons that depend on it."""
        n = self.table.currentIndex().row()
        self.previous_button.setEnabled(self.row is not None and n > 0)
        self.next_button.setEnabled(self.row is not None and n < len(self.model.shown) - 1)
        self.undo_button.setEnabled(self.row is not None and (
            self._typed() is not None or (self.row.corrected and self.store.can_restore(self.row.block.id))))
        self.note.setText(self._note())
        offer = suggest(self.row, self.editor.toPlainText()) if self.row else None
        self.suggestion_button.setVisible(offer is not None)
        if offer:
            self.suggestion_button.setText(tr("Put {better} for {read}", better=offer[0].better, read=offer[0].read))
        earlier = self.row.earlier if self.row and not self.row.corrected else ""
        self.earlier_button.setVisible(bool(earlier) and one_line(self.editor.toPlainText()) != one_line(earlier))
        self.earlier_button.setToolTip(tr("What you made of this text before the book was read again:\n{text}",
                                          text=earlier))

    def _on_suggestion(self):
        offer = suggest(self.row, self.editor.toPlainText())
        if offer:
            self.editor.setPlainText(offer[1])

    def _note(self) -> str:
        if self.row is None:
            return tr("No text matches.") if self.model.rows else tr("This book has no translated text.")
        notes = self._text_notes(self.editor.toPlainText())
        if self.row.status == "kept_source":
            notes.append(tr("Left in the original language: {reason}.", reason=said(self.row.reason)) if self.row.reason
                         else tr("Left in the original language."))
        if self.row.places > 1:
            notes.append(tr("This text is in {n} places; a correction changes all of them.", n=self.row.places))
        return " ".join(notes)

    def _text_notes(self, text: str) -> list[str]:
        """What is wrong with the translation as it is in the editor."""
        notes = []
        if not text.strip():
            notes.append(tr("An empty text is not saved: the translation stays as it was."))
        elif self.row.differs(text):
            notes.append(tr("⚠ A move, a link or code of the original is missing from this translation."))
        for s in self.row.suspects_in(text) if self.row.corrected or self._typed() else self.row.suspects:
            notes.append(tr("⚠ {read} cannot be played here; {better} can, and the moves after it too. Compare with "
                            "the page.", read=s.read, better=s.better))
        return notes

    def save(self):
        """Save what was typed, if anything."""
        text = self._typed()
        if text is None:
            return
        self.store.correct(self.row.block.id, text)
        self._reload()

    def undo(self):
        """Drop what was typed, or else the correction saved before."""
        if self._typed() is None and self.row.corrected:
            self.store.restore(self.row.block.id)
            self._reload()
        self._show(self.row)

    def _reload(self):
        """The current text as the job has it now."""
        _, self.row.out, self.row.status, self.row.reason = self.store.entries()[self.row.block.id]
        self.changed = True
        self.model.changed(self.row)

    def open_replace(self):
        self.save()
        self.replacing = ReplaceDialog(self.store, lambda: self.model.rows, self._on_replaced, self.search.text(), self)
        self.replacing.open()

    def _on_replaced(self):
        """Many texts changed at once: the list and the text shown are read again."""
        saved = self.store.entries()
        for row in self.model.rows:
            _, row.out, row.status, row.reason = saved[row.block.id]
        self.changed = True
        self.model.layoutChanged.emit()
        self._show(self.row)

    # --- closing -----------------------------------------------------------------------------------------------
    def _on_write(self):
        self.write_asked = True
        self.accept()

    def done(self, result):
        """Every way out comes here: the buttons, Escape and the window's own close button."""
        self.save()
        self.row = self.finder = None
        self.store.close()
        self.page.close_book()
        super().done(result)
