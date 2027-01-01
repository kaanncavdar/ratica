"""Desktop window: pick a PDF, pick a language, translate. Everything else happens by itself."""
import html
import sys
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QLocale, QObject, QSettings, Qt, QTranslator, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit,
                               QMainWindow, QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from . import __version__, boardfonts, copies, lifeline, notation, paths, reread, terms, textocr
from .corrections import CorrectionsDialog
from .detect import detect_language
from .docmodel import count_words
from .engine import LANGUAGES
from .extract import extract
from .glossary_editor import GlossaryDialog
from .i18n import number, said, tr, use
from .keeplist import FILE_TYPES, KeepListError, parse_text, read_file, unique
from .queue import JobStore
from .service import (book_estimate, copies_size, copy_used, downloads_size, job_dir, load_settings, outputs_made,
                      prepare, read_anew, remove_copies, remove_downloads, saved_ids, translate_pdf, unreadable,
                      write_book)

ISSUES_URL = "https://github.com/kaanncavdar/ratica/issues"
TESSERACT_URL = "https://tesseract-ocr.github.io/tessdoc/Installation.html"
GLYPHS_URL = "https://github.com/kaanncavdar/ratica#chess-books"

# How the pieces of the moves are written in a chess book's translation (notation.NOTATION_STYLES).
NOTATION_CHOICES = (("original", "As in the book"), ("letters", "Letters of the target language (Nf3 → Cf3)"),
                    ("figurine", "Figurines (Nf3 → ♘f3)"))
SHOWN_COPIES = 50_000_000  # bytes: less is not worth a line of the window
CHESS_MOVES = 10  # moves a book needs to count as a chess book
PICTURES = ""  # the diagram choice that keeps the book's pictures
FRAME_CHOICES = (("double", "Double frame"), ("single", "Single frame"), ("none", "No frame"))
PDF_CHOICES = (("layout", "Original page layout"), ("reflow", "New pages, typeset again (smaller with a diagram font)"))


def is_chess_book(book) -> bool:
    """True when the book has chess moves or diagrams: the choice of notation then matters."""
    if any(b.kind == "diagram" for b in book.blocks):
        return True
    moves = 0
    for b in book.blocks:
        moves += sum(1 for kind, _, _ in notation.tokens(b.text) if kind in ("move", "descriptive"))
        if moves >= CHESS_MOVES:
            return True
    return False

STYLE = """
QWidget { font-size: 10.5pt; }
QFrame#card { background: palette(base); border: 1px solid palette(mid); border-radius: 10px; }
QLabel#title { font-size: 20pt; font-weight: 600; }
QLabel#muted { color: palette(placeholder-text); }
QPushButton#primary { background: #1c6a86; color: white; border: none; border-radius: 6px; padding: 8px 18px;
                      font-weight: 600; }
QPushButton#primary:disabled { background: #9fb6c0; }
QPushButton#primary:hover:enabled { background: #175a72; }
QProgressBar { border: none; background: palette(midlight); border-radius: 4px; height: 8px; text-align: center; }
QProgressBar::chunk { background: #1c6a86; border-radius: 4px; }
"""


def _fmt_minutes(seconds: float) -> str:
    minutes = seconds / 60
    if minutes < 1:
        return tr("less than a minute")
    if minutes < 90:
        return tr("about {n} min", n=round(minutes))
    return tr("about {n} hours", n=number(minutes / 60, 1))


class Bridge(QObject):
    """Signals emitted from worker threads; Qt delivers them on the GUI thread."""
    progress = Signal(int, int)
    stage = Signal(str, float, float)
    making = Signal(str, int, int)
    log = Signal(str)
    done = Signal(object)
    failed = Signal(str)


def _card():
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(8)
    return f, lay


def _muted(text=""):
    lbl = QLabel(text)
    lbl.setObjectName("muted")
    lbl.setWordWrap(True)
    return lbl


def _book_info(book, chess: bool) -> str:
    """The line under the book's name: its pages and words, whether it is a chess book, and the warnings."""
    pages = max((b.page for b in book.blocks), default=0)
    words = sum(count_words(b.text) for b in book.blocks if b.translatable)
    info = (tr("{n} page", n=pages) if pages == 1 else tr("{n} pages", n=number(pages))) + " · "
    info += tr("{n} words to translate", n=number(words))
    if chess:
        info += " · " + tr("chess book: the moves are kept as they are")
    # What the extraction noticed (scanned pages, a text layer from OCR) is the reader's to know too.
    for warning in map(said, book.warnings):
        info += f"<br>⚠ {html.escape(warning[:1].upper() + warning[1:])}"
    return info


def _reading_offers(pdf: Path, book) -> str:
    """What can be done about the reading of a scanned book's pages, as lines under its name, each with its link."""
    def line(text, what, link):
        return f'<br>{text} · <a href="{what}">{link}</a>'

    if textocr.outdated(pdf, book.source):
        failed = len(textocr.unread(Path(book.source)))
        if failed:
            return line("⚠ " + tr("{n} pages could not be read", n=number(failed)), "again", tr("try again"))
        return line(tr("An earlier version of Ratica read these pages"), "again", tr("read them again"))
    if reread.may_be_garbled(book.source, book.scanned_pages):
        return line("⚠ " + tr("The moves in the text of this scan look garbled"), "reread", tr("read its pages again"))
    return ""


def _choose(combo: QComboBox, value: str) -> None:
    """Select the entry of ``combo`` that stands for ``value``, if it has one."""
    idx = combo.findData(value)
    if idx >= 0:
        combo.setCurrentIndex(idx)


def _keep_filter() -> str:
    """The files offered as a list of names."""
    return f"{tr('Name lists')} ({' '.join('*' + t for t in FILE_TYPES)});;{tr('All files')} (*)"


def _font_frames(name: str) -> dict | None:
    """The frames the diagram font ``name`` draws (style: with coordinates); None for pictures or a font that
    cannot be read."""
    font = boardfonts.find(name) if name != PICTURES else None
    return font.frames if font is not None else None


class MainWindow(QMainWindow):
    job_done = Signal(object)
    book_opened = Signal(object)  # the Book, or None when the PDF cannot be read

    def __init__(self, server_url: str | None = None):
        super().__init__()
        self.server_url = server_url  # tests and advanced users: use an already running llama-server
        self.settings = load_settings()
        self.pdf: Path | None = None
        self.book = None
        self.result = None
        self.busy = False
        self.pause_requested = False
        self.reading_scan = False
        self.bridge = Bridge()
        self.bridge.progress.connect(self._on_progress)
        self.bridge.stage.connect(self._on_stage)
        self.bridge.making.connect(self._on_making)
        self.bridge.log.connect(lambda m: self.status.setText(m))
        self.bridge.done.connect(self._on_done)
        self.bridge.failed.connect(self._on_failed)

        self.setWindowTitle("Ratica")
        self.setMinimumSize(560, 640)
        self.setAcceptDrops(True)
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(14)
        title = QLabel("Ratica")
        title.setObjectName("title")
        outer.addWidget(title)
        outer.addWidget(_muted(tr("Translate PDF books on your own computer. Nothing is uploaded.")))
        outer.addWidget(self._setup_card())
        outer.addWidget(self._book_card())
        outer.addWidget(self._run_card())

        foot = _muted(f"Ratica {__version__} · {tr('runs entirely on this computer')} · "
                      f"<a href=\"{ISSUES_URL}\">{tr('report a problem')}</a>")
        foot.setOpenExternalLinks(True)
        outer.addWidget(foot)
        self.storage = _muted()
        self.storage.linkActivated.connect(lambda what: {"remove": self.remove_downloads,
                                                         "copies": self.remove_copies}[what]())
        outer.addWidget(self.storage)
        outer.addStretch(1)
        self.setCentralWidget(root)

        self._load_preferences()

    # --- window parts ------------------------------------------------------------------------------------------
    def _setup_card(self) -> QFrame:
        """The first-run setup: download the engine and the model."""
        self.setup_box, lay = _card()
        lay.addWidget(QLabel(f"<b>{tr('Get ready')}</b>"))
        lay.addWidget(_muted(tr("Ratica downloads its translation engine and AI model once (about 5–6 GB) and "
                                "measures your computer's speed. This takes a few minutes and only happens the "
                                "first time.")))
        self.setup_button = QPushButton(tr("Download and set up"))
        self.setup_button.setObjectName("primary")
        self.setup_button.clicked.connect(self.run_setup)
        self.setup_progress = QProgressBar()
        self.setup_progress.setVisible(False)
        self.setup_status = _muted()
        lay.addWidget(self.setup_button, alignment=Qt.AlignLeft)
        lay.addWidget(self.setup_progress)
        lay.addWidget(self.setup_status)
        return self.setup_box

    def _book_card(self) -> QFrame:
        """The book chosen and what to make of it: the languages, the names kept, the chess choices, the PDF."""
        book_box, lay = _card()
        row = QHBoxLayout()
        self.book_name = QLabel(f"<b>{tr('No book chosen')}</b>")
        self.choose_button = QPushButton(tr("Choose PDF…"))
        self.choose_button.clicked.connect(self.choose_pdf)
        row.addWidget(self.book_name, 1)
        row.addWidget(self.choose_button)
        lay.addLayout(row)
        self.book_info = _muted(tr("Drop a PDF on this window or choose one."))
        self.book_info.linkActivated.connect(self._on_info_link)
        lay.addWidget(self.book_info)

        grid = QGridLayout()
        self._language_rows(grid)
        self._keep_rows(grid)
        self._glossary_row(grid)
        self._chess_rows(grid)
        self.pdf_kind = QComboBox()
        for code, label in PDF_CHOICES:
            self.pdf_kind.addItem(tr(label), code)
        grid.addWidget(QLabel("PDF"), 7, 0)
        grid.addWidget(self.pdf_kind, 7, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        return book_box

    def _language_rows(self, grid: QGridLayout):
        """The languages to translate from and to."""
        self.source_language, self.language = QComboBox(), QComboBox()
        for n, (label, combo) in enumerate(((tr("Translate from"), self.source_language),
                                            (tr("Translate to"), self.language))):
            for name, code in sorted((tr(name), code) for code, name in LANGUAGES.items()):
                combo.addItem(name, code)
            combo.currentIndexChanged.connect(lambda _: self._on_language())
            grid.addWidget(QLabel(label), n, 0)
            grid.addWidget(combo, n, 1)

    def _keep_rows(self, grid: QGridLayout):
        """The do-not-translate names: typed, and from a list file."""
        self.keep = QLineEdit()
        self.keep.setPlaceholderText(tr("names, separated by commas (optional)"))
        self.keep_file: Path | None = None
        self.keep_file_button = QPushButton(tr("From file…"))
        self.keep_file_button.setToolTip(tr("Add a list of names from a file: text (one per line or separated by "
                                         "commas), CSV, Excel (.xlsx), LibreOffice (.ods) or JSON. In a table the "
                                         "names are read from the first column."))
        self.keep_file_button.clicked.connect(self.choose_keep_file)
        self.keep_file_info = _muted()
        self.keep_file_remove = QPushButton(tr("Remove"))
        self.keep_file_remove.clicked.connect(lambda: self.set_keep_file(None))
        keep_row, keep_file_row = QHBoxLayout(), QHBoxLayout()
        keep_row.addWidget(self.keep, 1)
        keep_row.addWidget(self.keep_file_button)
        keep_file_row.addWidget(self.keep_file_info, 1)
        keep_file_row.addWidget(self.keep_file_remove)
        self.keep_file_info.setVisible(False)
        self.keep_file_remove.setVisible(False)
        grid.addWidget(QLabel(tr("Do not translate")), 2, 0)
        grid.addLayout(keep_row, 2, 1)
        grid.addLayout(keep_file_row, 3, 1)  # the list file, once one is chosen

    def _glossary_row(self, grid: QGridLayout):
        """The reader's own terms for the pair of languages chosen."""
        self.glossary_info = _muted()
        self.glossary_button = QPushButton(tr("Edit…"))
        self.glossary_button.setToolTip(tr("Say how a term is to be translated, in all your books"))
        self.glossary_button.clicked.connect(self.open_glossary)
        row = QHBoxLayout()
        row.addWidget(self.glossary_info, 1)
        row.addWidget(self.glossary_button)
        grid.addWidget(QLabel(tr("Glossary")), 4, 0)
        grid.addLayout(row, 4, 1)

    def _chess_rows(self, grid: QGridLayout):
        """The notation and the diagrams of a chess book, hidden until one is opened."""
        self.notation = QComboBox()
        for code, label in NOTATION_CHOICES:
            self.notation.addItem(tr(label), code)
        self.notation_label = QLabel(tr("Chess moves"))
        grid.addWidget(self.notation_label, 5, 0)
        grid.addWidget(self.notation, 5, 1)
        self.diagrams = QComboBox()
        self.diagrams.addItem(tr("Pictures, as in the book"), PICTURES)
        for name in boardfonts.installed():
            self.diagrams.addItem(tr("{name} font (small files)", name=name), name)
        self.diagrams.setToolTip(tr("In the EPUB and the newly typeset PDF, draw the diagrams whose position can be "
                                 "read with this chess font instead of pictures"))
        self.diagrams_label = QLabel(tr("Diagrams"))
        self.frame = QComboBox()
        for code, label in FRAME_CHOICES:
            self.frame.addItem(tr(label), code)
        self.frame.setToolTip(tr("The frame round a diagram drawn in the font; a frame the font does not draw is "
                              "greyed out"))
        self.coordinates = QCheckBox(tr("Coordinates"))
        self.coordinates.setChecked(True)
        self.coordinates.setToolTip(tr("Draw a-h and 1-8 along the board, in the same frame (where the font has them)"))
        diagram_row = QHBoxLayout()
        diagram_row.addWidget(self.diagrams, 1)
        diagram_row.addWidget(self.frame)
        diagram_row.addWidget(self.coordinates)
        grid.addWidget(self.diagrams_label, 6, 0)
        grid.addLayout(diagram_row, 6, 1)
        self.diagrams.currentIndexChanged.connect(self._offer_diagram_styles)
        self.frame.currentIndexChanged.connect(self._offer_diagram_styles)
        for w in self._chess_widgets():
            w.setVisible(False)  # shown for a chess book

    def _run_card(self) -> QFrame:
        """The translation: its estimate, progress and buttons, and what it made."""
        run_box, lay = _card()
        self.estimate = QLabel("")
        lay.addWidget(self.estimate)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        lay.addWidget(self.progress)
        self.status = _muted()
        lay.addWidget(self.status)
        row = QHBoxLayout()
        self.start_button = QPushButton(tr("Translate"))
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(self._on_start_clicked)
        self.pause_button = QPushButton(tr("Pause"))
        self.pause_button.setVisible(False)
        self.pause_button.clicked.connect(self._on_pause_clicked)
        row.addWidget(self.start_button)
        row.addWidget(self.pause_button)
        self.correct_button = QPushButton(tr("Correct text…"))
        self.correct_button.setToolTip(tr("Read the translation beside the original, correct it and write the book "
                                          "again"))
        self.correct_button.setEnabled(False)
        self.correct_button.clicked.connect(self.open_corrections)
        row.addWidget(self.correct_button)
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()  # what was made, on a line of its own: all the buttons in one do not fit the window
        self.open_pdf_button = QPushButton(tr("Open PDF"))
        self.open_epub_button = QPushButton(tr("Open EPUB"))
        self.open_folder_button = QPushButton(tr("Show folder"))
        self.open_review_button = QPushButton(tr("Open review"))
        self.open_review_button.setToolTip(tr("Where the translation needs a look: text left in the original, "
                                           "unknown fonts, each page with its blocks"))
        self.open_review_button.setEnabled(False)
        self.open_review_button.clicked.connect(lambda: self._open(self.result and self.result.get("report")))
        for b, attr in ((self.open_pdf_button, "pdf"), (self.open_epub_button, "epub")):
            b.setEnabled(False)
            b.clicked.connect(lambda _=False, a=attr: self._open(self.result and self.result[a]))
        self.open_folder_button.setEnabled(False)
        self.open_folder_button.clicked.connect(lambda: self._open(self.pdf and self.pdf.parent))
        for b in (self.open_pdf_button, self.open_epub_button, self.open_review_button, self.open_folder_button):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        return run_box

    def _load_preferences(self):
        """The choices of the last translation."""
        prefs = QSettings("Ratica", "Ratica")
        default = prefs.value("target", QLocale.system().name().split("_")[0])
        self.set_source("en")
        self.set_target(default if default in LANGUAGES and default != "en" else "es")
        self.set_notation(prefs.value("notation", "original"))
        self.set_diagrams(prefs.value("diagram_font", PICTURES))
        self.set_diagram_style(prefs.value("diagram_frame", FRAME_CHOICES[0][0]),
                               prefs.value("diagram_coordinates", True, type=bool))
        idx = self.pdf_kind.findData(prefs.value("pdf", "layout"))
        self.pdf_kind.setCurrentIndex(max(idx, 0))
        self._refresh()

    # --- state -------------------------------------------------------------------------------------------------
    def ready(self) -> bool:
        return bool(self.server_url) or bool(self.settings and self.settings.is_current())

    def target(self) -> str:
        return self.language.currentData()

    def source(self) -> str:
        return self.source_language.currentData()

    def set_source(self, code: str):
        _choose(self.source_language, code)

    def set_target(self, code: str):
        _choose(self.language, code)

    def notation_style(self) -> str:
        return self.notation.currentData() if self.notation.isVisibleTo(self) else "original"

    def set_notation(self, code: str):
        _choose(self.notation, code)

    def diagram_font(self) -> str:
        return self.diagrams.currentData() if self.diagrams.isVisibleTo(self) else PICTURES

    def set_diagrams(self, name: str):
        _choose(self.diagrams, name)

    def diagram_frame(self) -> str:
        return self.frame.currentData()

    def diagram_coordinates(self) -> bool:
        return self.coordinates.isChecked() and self.coordinates.isEnabled()

    def set_diagram_style(self, frame: str, coordinates: bool):
        _choose(self.frame, frame)
        self.coordinates.setChecked(coordinates)
        self._offer_diagram_styles()

    def _chess_widgets(self):
        return (self.notation_label, self.notation, self.diagrams_label, self.diagrams, self.frame, self.coordinates)

    def _offer_diagram_styles(self):
        """Grey out the frames and the coordinates the chosen diagram font does not draw (all of them while the
        diagrams stay pictures). A font that cannot be read is given the benefit of the doubt."""
        name = self.diagrams.currentData()
        frames = _font_frames(name)
        for i in range(self.frame.count()):
            self.frame.model().item(i).setEnabled(frames is None or self.frame.itemData(i) in frames)
        if frames is not None and self.frame.currentData() not in frames:
            self.frame.setCurrentIndex(0)  # the double frame, which every diagram font draws
        frame = self.frame.currentData()
        self.frame.setEnabled(name != PICTURES)
        self.coordinates.setEnabled(name != PICTURES and frame != boardfonts.NO_FRAME
                                    and (frames is None or frames.get(frame, False)))

    def reflow(self) -> bool:
        return self.pdf_kind.currentData() == "reflow"

    def _job_file(self) -> Path:
        return job_dir(self.pdf, self.pdf.parent, self.target()) / "job.sqlite"

    def _on_language(self):
        """Another language was chosen: its translation may have been made from another copy of a scanned book."""
        self._refresh()
        if self.book is None or self.busy or not self._done_ids():
            return
        used = copy_used(self.pdf, self.pdf.parent, self.target())
        if used != copies.key_of(self.book.source) and textocr.ready(self.pdf, used) not in (None, Path(self.book.source)):
            self.open_pdf(self.pdf)

    def _done_ids(self) -> set[str]:
        if not self.pdf:
            return set()
        db = self._job_file()
        return set(JobStore(db).translations()) if db.exists() else set()

    def remove_downloads(self):
        size = downloads_size() / 1e9
        answer = QMessageBox.question(
            self, "Ratica", tr("Delete the translation engine and AI model Ratica downloaded ({size} GB)?\n\n"
                               "Your PDFs and translated books are not affected. Ratica downloads the files again the "
                               "next time you set it up.", size=number(size, 1)))
        if answer != QMessageBox.StandardButton.Yes:
            return
        left = remove_downloads()
        self.settings = load_settings()
        self._refresh()
        if left:
            QMessageBox.warning(self, "Ratica", tr("Some files are in use and could not be deleted. Close the other "
                                                   "Ratica windows and delete the downloads again."))

    def remove_copies(self):
        """Delete the copies of scanned books that no translation uses."""
        mine = self.book.source if self.book else None
        answer = QMessageBox.question(
            self, "Ratica", tr("Delete the copies of scanned books that no translation uses ({size} GB)?\n\n"
                               "Your PDFs and translations are not affected. Ratica reads the pages of those books "
                               "again if you open them.", size=number(copies_size(mine) / 1e9, 1)))
        if answer == QMessageBox.StandardButton.Yes:
            remove_copies(mine)
            self._refresh()

    def _refresh(self):
        self._refresh_storage()
        self.setup_box.setVisible(not self.ready())
        same = self.source() == self.target()
        empty = self.book is not None and not any(b.translatable for b in self.book.blocks)
        can_start = self.ready() and self.book is not None and not self.busy and not same and not empty
        self.start_button.setEnabled(can_start)
        done = self._done_ids() if self.book is not None and not same else set()
        self.correct_button.setEnabled(not self.busy and any(
            b.translatable and b.id in done for b in (self.book.blocks if self.book else ())))
        self.choose_button.setEnabled(not self.busy)
        self._refresh_outputs(same)
        self._refresh_glossary(same)
        counts = saved_ids(self.pdf, self.pdf.parent, self.source(), self.target(), self.settings) if done else done
        self._refresh_estimate(same, empty, counts)

    def _refresh_outputs(self, same: bool):
        """The buttons that open what a translation into the language chosen made, now or another day."""
        ready = self.book is not None and not self.busy
        self.result = outputs_made(self.pdf, self.target()) if ready and not same else None
        for b, kind in ((self.open_pdf_button, "pdf"), (self.open_epub_button, "epub"),
                        (self.open_review_button, "report")):
            b.setEnabled(bool(self.result and self.result[kind]))
        self.open_folder_button.setEnabled(self.pdf is not None)

    def _refresh_glossary(self, same: bool):
        """How many terms of the reader's own count for the languages chosen; ``same``: both are one."""
        self.glossary_button.setEnabled(not self.busy and not same)
        try:
            n = len(terms.load(self.source(), self.target())) if not same else 0
        except KeepListError as e:
            self.glossary_info.setText("⚠ " + html.escape(said(str(e))))
            return
        self.glossary_info.setText(tr("none of your own terms yet") if n == 0 else tr("1 term of your own") if n == 1
                                   else tr("{n} terms of your own", n=number(n)))

    def _refresh_storage(self):
        """The size of the downloads, with a link to delete them (nothing while they are in use)."""
        in_use = self.busy or not self.setup_button.isEnabled()  # translating, or setup downloads them
        size = 0 if in_use or self.server_url else downloads_size()
        lines = [tr("Downloaded engine and model: {size} GB", size=number(size / 1e9, 1))
                 + f' · <a href="remove">{tr("delete")}</a>'] if size else []
        read = 0 if self.busy else copies_size(self.book.source if self.book else None)
        if read >= SHOWN_COPIES:
            lines.append(tr("Copies of scanned books no translation uses: {size} GB", size=number(read / 1e9, 1))
                         + f' · <a href="copies">{tr("delete")}</a>')
        self.storage.setText("<br>".join(lines))

    def _refresh_estimate(self, same: bool, empty: bool, done: set[str]):
        """The time the book takes with the blocks ``done`` left out, or why it cannot be translated; ``same``:
        both languages are one."""
        self.estimate.setText("")
        if self.book is None:
            return
        if empty:
            self.estimate.setText(tr("There is no text to translate in this PDF."))
            return
        if same:
            self.estimate.setText(tr("Choose two different languages."))
            return
        self._refresh_start_text(done)
        if self.settings and self.settings.words_per_second:
            left = book_estimate(self.book, self.settings, done)
            self.estimate.setText(tr("{time} on this computer", time=f"<b>{_fmt_minutes(left).capitalize()}</b>"))

    def _refresh_start_text(self, done: set[str]):
        """Translate, Resume or Translate again, by the blocks already translated (``done``)."""
        todo = {b.id for b in self.book.blocks if b.translatable}
        if self.busy or not done:
            self.start_button.setText(tr("Translate"))
        else:
            self.start_button.setText(tr("Translate again") if todo <= done else tr("Resume"))

    # --- actions -----------------------------------------------------------------------------------------------
    def choose_pdf(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Choose a PDF"), str(Path.home()), f"{tr('PDF files')} (*.pdf)")
        if path:
            self.open_pdf(path)

    def choose_keep_file(self):
        start = str(self.keep_file.parent if self.keep_file else Path.home())
        path, _ = QFileDialog.getOpenFileName(self, tr("Choose a list of names"), start, _keep_filter())
        if path:
            self.set_keep_file(path)

    def set_keep_file(self, path) -> bool:
        """Use the names in this file as well as the typed ones (None: stop using the file). False, with a
        message, when the file cannot be read."""
        if path is None:
            self.keep_file = None
        else:
            try:
                names = read_file(path)
            except KeepListError as e:
                QMessageBox.warning(self, "Ratica", tr("This list cannot be read:\n{error}", error=said(str(e))))
                return False
            if not names:
                QMessageBox.warning(self, "Ratica", tr("There are no names in {file}.", file=Path(path).name))
                return False
            self.keep_file = Path(path)
            shown = ", ".join(names[:3]) + (", …" if len(names) > 3 else "")
            file = f"<b>{html.escape(self.keep_file.name)}</b>"
            count = tr("+ 1 name from {file}", file=file) if len(names) == 1 else tr(
                "+ {n} names from {file}", n=number(len(names)), file=file)
            self.keep_file_info.setText(f"{count}: {html.escape(shown)}")
            self.keep_file_info.setToolTip(str(self.keep_file))
        for w in (self.keep_file_info, self.keep_file_remove):
            w.setVisible(self.keep_file is not None)
        return True

    def keep_terms(self) -> list[str]:
        """The names typed in the field, then those of the list file, without repeats."""
        typed = parse_text(self.keep.text())
        return unique([*typed, *read_file(self.keep_file)]) if self.keep_file else typed

    def open_pdf(self, path, read_scan: bool = True):
        """Read the book in the background: a big one takes a minute. ``book_opened`` tells when it is shown."""
        if self.busy:
            return
        self.pdf = pdf = Path(path)
        self.busy = True
        self.book = None
        self.book_name.setText(f"<b>{html.escape(pdf.name)}</b>")
        self.book_info.setText(tr("Reading the book…"))
        self.status.setText("")  # it was the last book's
        self.progress.setVisible(False)
        self._refresh()

        lang = self.target()

        def work():
            try:
                used = copy_used(pdf, pdf.parent, lang)
                pages = textocr.pending(pdf, used) if read_scan else 0
                if pages:
                    self.bridge.done.emit(("scan needed", pages))
                    return
                book = extract(textocr.readable(pdf, used=used))
                self.bridge.done.emit(("book", (book, _reading_offers(pdf, book))))
            except Exception as e:  # a damaged PDF, or one with a password
                self.bridge.done.emit(("unreadable", unreadable(pdf, e)))

        threading.Thread(target=work, daemon=True).start()

    def _show_book(self, read: tuple):
        book, offers = read
        self.busy = False
        self.book = book
        chess = is_chess_book(self.book)
        self.book_line = _book_info(self.book, chess) + offers
        self.book_info.setText(self.book_line)
        for w in self._chess_widgets():
            w.setVisible(chess)
        sample = " ".join(b.text for b in self.book.blocks if b.translatable)[:20000]
        detected = detect_language(sample)
        if detected in LANGUAGES:
            self.set_source(detected)
        self._refresh()
        self.book_opened.emit(self.book)

    def _on_info_link(self, what: str):
        if not self.busy:
            {"go on": self.read_scan, "again": self.read_again, "reread": self.try_reading}[what]()

    def read_again(self):
        """Read the pages with this version of Ratica, and those that could not be read before."""
        self.read_scan(again=True)

    def try_reading(self):
        """Read a few pages of a scan that has a text layer, to tell whether the book is worth reading again."""
        self.busy = True
        self.status.setText(tr("Reading a few pages to compare…"))
        self._refresh()
        pdf, source, pages = self.pdf, self.source(), self.book.scanned_pages

        def work():
            try:
                self.bridge.done.emit(("tried", reread.trial(pdf, source, pages)))
            except Exception as e:
                (paths.logs_dir() / "last-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
                self.bridge.failed.emit(f"{tr('The scanned pages could not be read')}: {said(str(e))}")

        threading.Thread(target=work, daemon=True).start()

    def _on_tried(self, trial):
        """Say what came of the trial, and let the reader choose."""
        self.busy = False
        self.status.setText("")
        self._refresh()
        if not trial.better and not trial.missing:
            if trial.family:
                reread.choose(self.pdf, False, trial)
            self.status.setText(
                tr("A new reading is not better than the text this PDF has, which is used as it is.") if trial.family else
                tr("The pages tried have too few moves to tell. The text this PDF has is used as it is."))
            return
        text, button = self._reading_question(trial)
        box = QMessageBox(QMessageBox.Icon.Question, "Ratica", text, parent=self)
        yes = box.addButton(button, QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("Use it as it is"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        wanted = box.clickedButton() is yes
        if trial.missing:
            if wanted:
                QDesktopServices.openUrl(QUrl(GLYPHS_URL if trial.missing == reread.GLYPHS else TESSERACT_URL))
            return
        reread.choose(self.pdf, wanted, trial)
        if wanted:
            self.read_scan(trial.pages, again=True)

    def _reading_question(self, trial) -> tuple[str, str]:
        """The message about a trial, and its button."""
        garbled = tr("The text of this scan has its moves garbled.")
        if trial.missing:
            lack = {reread.TESSERACT: tr("To read it again Tesseract is missing."),
                    reread.GLYPHS: tr("To read it again with its figurines the glyph model is missing."),
                    reread.LANGUAGE: tr("Tesseract does not have the data of this language: {language}.",
                                        language=tr(LANGUAGES.get(trial.lang, trial.lang)))}[trial.missing]
            return f"{garbled} {lack}", tr("How to install")
        return " ".join((garbled, self._reading_outcome(trial),
                         *([tr("Your corrections of texts that then read otherwise stay in “Correct text…”.")]
                           if self._done_ids() else []))), tr("Read again")

    def _reading_outcome(self, trial) -> str:
        """How long it takes to read the book again, and what comes of it."""
        time = _fmt_minutes(trial.seconds)
        if trial.in_place:
            return tr("Reading it again takes {time} and can be paused. The pages keep their layout; only the moves, "
                      "their numbers and signs are put right.", time=time)
        return tr("Reading it again takes {time} and can be paused. The book comes out typeset anew, as an EPUB and a "
                  "new PDF.", time=time)

    def read_scan(self, pages: int = 0, again: bool = False):
        """Read a scanned book's pages with Tesseract in the background, then open the copy with their text. ``again``:
        at the reader's request, though there is a text to translate already."""
        self.busy = True
        self.reading_scan = True
        self.pause_requested = False  # a pause was of the last translation
        self.book_info.setText(tr("Reading the pages of this scanned book with Tesseract (the result is kept)…")
                               if again or not pages else
                               tr("A scanned book with no text layer: reading its {pages} pages with Tesseract "
                                  "(only this once; the result is kept)…", pages=pages))
        self.pause_button.setVisible(True)
        self.pause_button.setEnabled(True)
        self._refresh()
        pdf, lang, source = self.pdf, self.target(), self.source() if again else None

        def work():
            try:
                used = "" if again else copy_used(pdf, pdf.parent, lang)
                textocr.readable(pdf, source, on_progress=lambda d, t: self.bridge.log.emit(
                    tr("Reading the scanned pages: {done} of {total}", done=d, total=t)),
                    should_stop=lambda: self.pause_requested, used=used, again=again)
                if self.pause_requested and textocr.incomplete(pdf, source):
                    self.bridge.done.emit(("scan paused", again))
                    return
                if again:
                    read_anew(pdf, pdf.parent, lang)
                self.bridge.done.emit(("scan", pdf))
            except Exception as e:
                (paths.logs_dir() / "last-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
                self.bridge.failed.emit(f"{tr('The scanned pages could not be read')}: {said(str(e))}")

        threading.Thread(target=work, daemon=True).start()

    def run_setup(self):
        self.setup_button.setEnabled(False)
        self.setup_progress.setVisible(True)
        self._refresh_storage()

        def work():
            try:
                s = prepare(on_progress=lambda st, d, t: self.bridge.stage.emit(st, d, t),
                            log=lambda m: self.bridge.stage.emit(m, 0, 0))
                self.bridge.done.emit(("setup", s))
            except Exception as e:
                self.bridge.done.emit(("setup failed", f"{tr('Setup failed')}: {said(str(e))}"))

        threading.Thread(target=work, daemon=True).start()

    def _on_start_clicked(self):
        self.pause_requested = False
        self.start()

    def _on_pause_clicked(self):
        self.pause_requested = True
        self.pause_button.setEnabled(False)
        self.status.setText(tr("Pausing after the pages in progress…") if self.reading_scan else
                            tr("Pausing after the paragraphs in progress…"))

    def start(self):
        if not self.book:
            return
        try:
            keep = self.keep_terms()  # the list file is read again: changes made to it since count
        except KeepListError as e:
            QMessageBox.warning(self, "Ratica", tr("The do-not-translate list cannot be read:\n{error}",
                                                       error=said(str(e))))
            return
        self.busy = True
        outputs = self._output_choices()
        self._run_first = None
        self.progress.setVisible(True)
        self.pause_button.setVisible(True)
        self.pause_button.setEnabled(True)
        self.status.setText(tr("Starting the translation engine…"))
        self._refresh()
        pdf, lang, source, settings, url = self.pdf, self.target(), self.source(), self.settings, self.server_url
        book = self.book  # as it was read to be shown: it is not read again
        self._make_book(tr("Translation stopped"), lambda: translate_pdf(
            pdf, lang, settings, source=source, server_url=url, keep_terms=keep,
            on_progress=lambda d, t: self.bridge.progress.emit(d, t),
            should_stop=lambda: self.pause_requested, book=book, on_stage=self.bridge.making.emit, **outputs))

    def _output_choices(self) -> dict:
        """How the PDF and the EPUB are to be written, as ``service`` takes it; remembered for the next book."""
        prefs = QSettings("Ratica", "Ratica")
        prefs.setValue("target", self.target())
        choices = {"notation_style": self.notation_style(), "reflow_pdf": self.reflow(),
                   "diagram_font": self.diagram_font(), "diagram_frame": self.diagram_frame(),
                   "diagram_coordinates": self.diagram_coordinates()}
        if self.notation.isVisibleTo(self):
            prefs.setValue("notation", choices["notation_style"])
            prefs.setValue("diagram_font", choices["diagram_font"])
            prefs.setValue("diagram_frame", choices["diagram_frame"])
            prefs.setValue("diagram_coordinates", self.coordinates.isChecked())
        prefs.setValue("pdf", self.pdf_kind.currentData())
        return choices

    def _make_book(self, failure: str, make):
        """Run ``make``, which returns the book's result, in the background; ``failure`` opens the message when it
        cannot."""
        def work():
            try:
                self.bridge.done.emit(("translate", make()))
            except Exception as e:
                (paths.logs_dir() / "last-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
                self.bridge.failed.emit(f"{failure}: {said(str(e))}")

        threading.Thread(target=work, daemon=True).start()

    def open_glossary(self):
        """Edit the reader's terms for the languages chosen."""
        try:
            self.glossary = GlossaryDialog(self.source(), self.target(), self)
        except KeepListError as e:
            QMessageBox.warning(self, "Ratica", tr("This glossary cannot be read:\n{error}", error=said(str(e))))
            return
        self.glossary.finished.connect(self._on_glossary_closed)
        self.glossary.open()

    def _on_glossary_closed(self):
        if self.glossary.changed:
            self._refresh()
            if self.book is not None and self._done_ids():
                self.status.setText(tr("Your glossary is saved. Translate the book again to use it: only the texts "
                                       "with the terms you changed are translated anew."))
        self.glossary.deleteLater()

    def open_corrections(self):
        """Show the translation beside the original, to correct it."""
        self.corrections = CorrectionsDialog(self.book, self._job_file(), self)
        self.corrections.finished.connect(self._on_corrections_closed)
        self.corrections.open()

    def _on_corrections_closed(self):
        dialog = self.corrections
        if dialog.write_asked:
            self.write_corrected()
        elif dialog.changed:
            self.status.setText(tr("Your corrections are saved. To put them in the PDF and the EPUB, open "
                                   "“Correct text…” and choose “Write the book again”.")
                                if dialog.complete else
                                tr("Your corrections are saved. They go into the book when its translation is "
                                   "finished."))
        dialog.deleteLater()

    def write_corrected(self):
        """Write the PDF and the EPUB again with the corrections, without the engine."""
        self.busy = True
        outputs = self._output_choices()
        self.progress.setVisible(True)
        self.progress.setMaximum(0)
        self.status.setText(tr("Writing the book with your corrections…"))
        self._refresh()
        pdf, lang, book, source = self.pdf, self.target(), self.book, self.source()
        self._make_book(tr("The book could not be written"), lambda: write_book(
            pdf, lang, book, source, on_stage=self.bridge.making.emit, **outputs))

    # --- worker callbacks --------------------------------------------------------------------------------------
    def _on_progress(self, done, total):
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(done)
        # Live estimate from the speed of this run, once enough parts are done to be meaningful.
        now = time.monotonic()
        if self._run_first is None:
            self._run_first, self._run_start = done, now
        left = ""
        finished_now = done - self._run_first
        if finished_now >= 20 and done < total:
            rate = finished_now / (now - self._run_start)
            left = " · " + tr("{time} left", time=_fmt_minutes((total - done) / rate))
        self.status.setText(tr("Translated {done} of {total} parts", done=number(done), total=number(total)) + left)

    def _on_making(self, stage, done, total):
        """What goes on once every part is translated, so that a full bar does not look stuck."""
        self.progress.setMaximum(total)  # 0: a busy indicator
        self.progress.setValue(done)
        if stage != "styles":
            self.pause_button.setEnabled(False)  # seconds or minutes, with nothing to go on from later
        text = {"styles": tr("Placing bold, italic and colour in the translation"), "pdf": tr("Writing the PDF"),
                "epub": tr("Writing the EPUB")}[stage]
        self.status.setText(f"{text}: {tr('{done} of {total}', done=number(done), total=number(total))}" if total
                            else f"{text}…")

    def _on_stage(self, stage, done, total):
        if total > 1:
            self.setup_progress.setMaximum(1000)
            self.setup_progress.setValue(int(1000 * done / total))
            self.setup_status.setText(
                tr("Downloading the model: {done} of {total} GB" if stage == "model" else
                   "Downloading the engine: {done} of {total} GB", done=number(done / 2**30, 2),
                   total=number(total / 2**30, 2)))
        elif stage == "speed test":
            self.setup_progress.setMaximum(0)  # busy indicator
            self.setup_status.setText(tr("Measuring this computer's speed (about a minute)…"))
        elif total == 0 and done == 0:
            self.setup_status.setText(said(stage))

    def _on_done(self, payload):
        kind, value = payload
        {"book": self._show_book, "unreadable": self._on_unreadable, "scan needed": self.read_scan,
         "scan": self._on_scan_read, "scan paused": self._on_scan_paused, "tried": self._on_tried, "setup": self._on_setup, "setup failed": self._on_setup_failed,
         "translate": self._on_translated}[kind](value)

    def _on_unreadable(self, message: str):
        self.busy = False
        self.book_info.setText("")
        self._refresh()
        QMessageBox.warning(self, "Ratica", said(message))
        self.book_opened.emit(None)

    def _on_scan_paused(self, again: bool):
        """The reader stopped the reading of the pages: it goes on from there when asked, or when the book is opened."""
        self._end_reading()
        self.busy = False
        self.status.setText("")
        self.book_info.setText(f"{tr('Paused. The pages read so far are kept.')} "
                               f"<a href=\"{'again' if again else 'go on'}\">{tr('Go on reading')}</a>")
        self._refresh()
        self.job_done.emit(None)

    def _end_reading(self):
        self.reading_scan = False
        self.pause_button.setVisible(False)

    def _on_scan_read(self, pdf: Path):
        self._end_reading()
        self.busy = False
        self.open_pdf(pdf, read_scan=False)

    def _on_setup(self, settings):
        self.settings = settings
        self._end_setup()
        self.job_done.emit(settings)

    def _on_setup_failed(self, message: str):
        self.setup_status.setText(message)
        self._end_setup()
        self._warn(message)

    def _end_setup(self):
        self.setup_progress.setVisible(False)
        self.setup_button.setEnabled(True)  # to try again, or once the downloads are deleted
        self._refresh()

    def _still_bar(self, full: bool):
        """The bar stops: it was moving with no end known while the files were written (``_on_making``)."""
        self.progress.setMaximum(max(self.progress.maximum(), 1))
        if full:
            self.progress.setValue(self.progress.maximum())

    def _on_translated(self, result: dict):
        self.busy = False
        self._still_bar(result["finished"])
        self.pause_button.setVisible(False)
        if result["finished"]:
            took = _fmt_minutes(result["seconds"])
            self.status.setText(
                tr("Done in {time}. Saved next to the original PDF (with the translation pairs, .csv, for the PGN "
                   "Tradutor Pro).", time=took) if result.get("pairs") else
                tr("Done in {time}. Saved next to the original PDF.", time=took))
            self.settings = load_settings() or self.settings  # with the speed this book taught
        else:
            self.status.setText(tr("Paused. Your progress is saved; press Resume to continue."))
        self._refresh()
        self.job_done.emit(result)

    def _on_failed(self, message):
        """The translation, or the reading of a scan, stopped."""
        self.busy = False
        self._still_bar(False)
        self._end_reading()
        self.status.setText(message)
        self.book_info.setText("" if self.book is None else self.book_line)
        self._refresh()
        self._warn(message)

    def _warn(self, message: str):
        QMessageBox.warning(self, "Ratica", f"{message}\n\n{tr('Details are in {folder}', folder=paths.logs_dir())}")
        self.job_done.emit(None)

    def _open(self, path):
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # --- drag and drop -----------------------------------------------------------------------------------------
    def dragEnterEvent(self, e):
        if any(u.toLocalFile().lower().endswith((".pdf", *FILE_TYPES)) for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        """A PDF opens the book; a list of names (.txt, .csv, .xlsx, .ods, .json) becomes the do-not-translate
        list."""
        for u in e.mimeData().urls():
            path = u.toLocalFile()
            if path.lower().endswith(".pdf"):
                self.open_pdf(path)
                break
            if path.lower().endswith(FILE_TYPES) and not self.busy:
                self.set_keep_file(path)
                break

    def closeEvent(self, e):
        if self.busy:
            self.pause_requested = True  # progress is already saved paragraph by paragraph
        self.bridge.blockSignals(True)  # a translation stopped by this is no failure to tell of
        lifeline.stop_all()  # never leave the engine holding GPU memory
        super().closeEvent(e)


def main():
    lifeline.kill_orphans(paths.engines_dir())  # engines left behind by an earlier crash
    app = QApplication(sys.argv)
    app.setApplicationName("Ratica")
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "assets" / "icon.png")))
    use(QLocale.system().name())
    qt_texts = QTranslator(app)  # the buttons of the message boxes ("Yes", "No")
    if qt_texts.load(QLocale.system(), "qtbase", "_", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(qt_texts)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    w = MainWindow()
    w.resize(640, 720)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
