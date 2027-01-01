"""Resumable translation job: every block's state lives in SQLite and is saved as soon as it is done.

Blocks are sent to the translator several at a time (``slots``). Identical source text is
translated once. A translation that drops a protected span is retried once and otherwise
replaced by the source text, so code and URLs are never corrupted. So is a text the engine cannot translate
(``TextRefused``); any other engine error stops the job, and it resumes where it stopped.
"""
import re
import sqlite3
import string
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import asides, contents
from . import pairs, styles
from .captions import STARS, caption
from .docmodel import LABEL, Book, letters, text_hash
from .notation import FIGURINES, is_notation_only, leading, localise
from .postedit import postedit
from .terms import terms_in
from .protect import (KEEP_CLOSE, book_players, fill_placeholders, is_intact, kept_terms, protect,
                      same_spans, unprotect, with_placeholders)

SCHEMA = """
CREATE TABLE IF NOT EXISTS blocks (
    id TEXT PRIMARY KEY,
    hash TEXT NOT NULL,
    src TEXT NOT NULL,
    translatable INTEGER NOT NULL,
    out TEXT,
    status TEXT NOT NULL DEFAULT 'pending'  -- pending | done | kept_source | reviewed (from a reviewer)
);
CREATE INDEX IF NOT EXISTS blocks_hash ON blocks(hash);
-- Every finished translation by source-text hash, so it survives blocks being renumbered.
CREATE TABLE IF NOT EXISTS cache (
    hash TEXT PRIMARY KEY,
    out TEXT NOT NULL,
    status TEXT NOT NULL
);
-- What the model had made of the texts a reviewer corrected, to undo a correction.
CREATE TABLE IF NOT EXISTS machine (
    hash TEXT PRIMARY KEY,
    out TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL
);
-- What the styled phrases of a text (``styles``) became in its translation; ``made``: the hash of that translation.
CREATE TABLE IF NOT EXISTS phrases (
    hash TEXT NOT NULL,
    phrase TEXT NOT NULL,
    words TEXT NOT NULL,
    made TEXT NOT NULL,
    PRIMARY KEY (hash, phrase)
);
-- The settings the translations were made with (source language, glossary, model), one row each.
-- The corrections of texts that the book no longer has (it was read again, and reads otherwise there): offered for the
-- text now in their place.
CREATE TABLE IF NOT EXISTS corrected (
    hash TEXT PRIMARY KEY,
    src TEXT NOT NULL,
    out TEXT NOT NULL,
    page INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS job (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def block_key(text: str, keep_terms=(), terms=()) -> str:
    """What a text's translation is saved under: the text, and what it holds of the do-not-translate list and of
    the reader's glossary (``terms``). A name or a term added there has the texts with it translated again, no
    other."""
    names = [*kept_terms(text, keep_terms), *(f"{a}={b}" for a, b in terms_in(text, terms))]
    return text_hash("\0".join([text, *names])) if names else text_hash(text)


class JobStore:
    def __init__(self, path):
        self.db = sqlite3.connect(Path(path))
        self.db.executescript(SCHEMA)
        for table in ("blocks", "cache"):  # jobs saved before the review report kept no reason
            if "reason" not in {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")}:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN reason TEXT NOT NULL DEFAULT ''")
        if "page" not in {row[1] for row in self.db.execute("PRAGMA table_info(blocks)")}:  # 0: not known
            self.db.execute("ALTER TABLE blocks ADD COLUMN page INTEGER NOT NULL DEFAULT 0")

    def load(self, book: Book, keep_terms=(), made_with: dict[str, str] | None = None, terms=()):
        self._settings(made_with or {})
        rows = [(b.id, block_key(b.text, keep_terms, terms), b.text, int(b.translatable), b.page) for b in book.blocks]
        self._keep_corrections({b.text for b in book.blocks})
        # A block whose text changed (new PDF, or improved extraction) starts over; text that
        # was already translated elsewhere is still reused through its hash. A reviewer's translation of the same
        # text stays when only the names to keep changed, and is saved under the new hash.
        self.db.executemany("""
            INSERT INTO blocks (id, hash, src, translatable, page) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET hash = excluded.hash, src = excluded.src,
                translatable = excluded.translatable,
                out = CASE WHEN blocks.status = 'reviewed' AND blocks.src = excluded.src THEN blocks.out END,
                status = CASE WHEN blocks.status = 'reviewed' AND blocks.src = excluded.src THEN 'reviewed'
                    ELSE 'pending' END
            WHERE blocks.hash != excluded.hash OR blocks.translatable != excluded.translatable""", rows)
        self.db.executemany("UPDATE blocks SET page = ? WHERE id = ?", [(b.page, b.id) for b in book.blocks])
        self.db.execute("INSERT OR REPLACE INTO cache (hash, out, status, reason) "
                        "SELECT hash, out, status, reason FROM blocks WHERE status = 'reviewed'")
        current = {b.id for b in book.blocks}
        stale = [(i,) for (i,) in self.db.execute("SELECT id FROM blocks") if i not in current]
        self.db.executemany("DELETE FROM blocks WHERE id = ?", stale)
        # Untranslatable blocks (code) are final as they are.
        self.db.execute("UPDATE blocks SET out = src, status = 'done' WHERE translatable = 0 AND status = 'pending'")
        # A text translated before, whatever its block was: from here on, pending is what the engine is needed for.
        self.db.execute("UPDATE blocks SET out = cache.out, status = cache.status, reason = cache.reason FROM cache "
                        "WHERE cache.hash = blocks.hash AND blocks.status = 'pending'")
        self.db.commit()

    def _keep_corrections(self, texts: set[str]):
        """Set aside the corrections of the texts that are not among the book's ``texts`` any more."""
        lost = [row for row in self.db.execute("SELECT hash, src, out, page FROM blocks WHERE status = 'reviewed'")
                if row[1] not in texts]
        self.db.executemany("INSERT OR REPLACE INTO corrected (hash, src, out, page) VALUES (?, ?, ?, ?)", lost)

    def kept_corrections(self) -> list[tuple[str, str, int]]:
        """(text, correction, page) of each text corrected that the book does not have any more; page 0: not known."""
        return self.db.execute("SELECT src, out, page FROM corrected ORDER BY page").fetchall()

    def copy_used(self) -> str | None:
        """What the book was read from when it was translated (``copies.key_of``); "" when it is to be read as this
        version does, None for a job that does not say."""
        row = self.db.execute("SELECT value FROM job WHERE key = 'copy'").fetchone()
        return row[0] if row else None

    def use_copy(self, key: str) -> str:
        """Record the copy the book is read from now; returns the one it was read from before, "" when not known."""
        saved = dict(self.db.execute("SELECT key, value FROM job WHERE key IN ('copy', 'copy before')"))
        self.db.execute("DELETE FROM job WHERE key = 'copy before'")
        self.db.execute("INSERT OR REPLACE INTO job (key, value) VALUES ('copy', ?)", (key,))
        self.db.commit()
        return saved.get("copy") or saved.get("copy before", "")

    def leave_copy(self):
        """The book was read again: the next translation goes on from the new copy, which takes this one's place."""
        before = self.copy_used()
        if before:
            self.db.execute("INSERT OR REPLACE INTO job (key, value) VALUES ('copy before', ?)", (before,))
        self.db.execute("INSERT OR REPLACE INTO job (key, value) VALUES ('copy', '')")
        self.db.commit()

    def _settings(self, made_with: dict[str, str]):
        """Translations made with other settings (another source language, glossary or model) are made again.
        A setting not known ("", the model of a server started elsewhere) changes nothing, nor does one that the
        job did not record (a job saved before its settings were recorded keeps its translations)."""
        if self.made_otherwise(made_with):  # a reviewer's translation stays
            self.db.execute("DELETE FROM cache WHERE status != 'reviewed'")
            self.db.execute("DELETE FROM machine")
            self.db.execute("UPDATE blocks SET out = NULL, status = 'pending', reason = '' "
                            "WHERE translatable = 1 AND status != 'reviewed'")
        self.db.executemany("INSERT OR REPLACE INTO job (key, value) VALUES (?, ?)",
                            [(k, v) for k, v in made_with.items() if v])

    def made_otherwise(self, made_with: dict[str, str]) -> bool:
        """The job's translations were made with other settings than these (see ``_settings``)."""
        saved = dict(self.db.execute("SELECT key, value FROM job").fetchall())
        return any(v and saved.get(k, v) != v for k, v in made_with.items())

    def pending(self) -> list[tuple[str, str, str]]:
        return self.db.execute("SELECT id, hash, src FROM blocks WHERE status = 'pending' ORDER BY id").fetchall()

    def save(self, ids, out: str, status: str, reason: str = ""):
        self.db.executemany("UPDATE blocks SET out = ?, status = ?, reason = ? WHERE id = ?",
                            [(out, status, reason, i) for i in ids])
        self.db.execute("INSERT OR REPLACE INTO cache (hash, out, status, reason) SELECT hash, ?, ?, ? FROM blocks "
                        "WHERE id = ?", (out, status, reason, ids[0]))
        self.db.commit()

    def apply_review(self, reviewed: dict[str, str], source: str, target: str) -> int:
        """Put the translations of a review (``pairs.read_reviewed``) in place of the model's, for every block whose
        text is a reviewed original; how many blocks changed. They are saved as 'reviewed': translating the book
        again, with another model or glossary, keeps them."""
        changed = 0
        for block_id, h, src, out in self.db.execute(
                "SELECT id, hash, src, out FROM blocks WHERE translatable = 1").fetchall():
            translation = reviewed.get(pairs.original_key(src, source))
            if translation is None:
                continue
            style = "figurine" if any(c in FIGURINES for c in src) else "letters"
            text = localise(translation, style, target, source)  # the moves as the book prints them
            if text != out:
                changed += 1
            self._remember_machine(h)
            self.db.execute("UPDATE blocks SET out = ?, status = 'reviewed', reason = '' WHERE id = ?", (text, block_id))
            self.db.execute("INSERT OR REPLACE INTO cache (hash, out, status, reason) VALUES (?, ?, 'reviewed', '')",
                            (h, text))
        self.db.commit()
        return changed

    def correct(self, block_id: str, text: str):
        """Put a reader's ``text``, its moves as the book prints them, in place of the translation of this block
        and of every other with the same source text. It is saved as a review is (``apply_review``)."""
        h = self._hash(block_id)
        self._remember_machine(h)
        self._put(h, text, "reviewed", "")

    def correct_all(self, texts: dict[str, str]) -> list[tuple[str, str, str, str]]:
        """``correct`` for many blocks at once ({block id: text}); returns what ``put_back`` takes to undo it."""
        before = []
        for block_id, text in texts.items():
            h = self._hash(block_id)
            before.append((h, *self.db.execute("SELECT out, status, reason FROM blocks WHERE id = ?",
                                               (block_id,)).fetchone()))
            self._remember_machine(h)
            self._write(h, text, "reviewed", "")
        self.db.commit()
        return before

    def put_back(self, before: list[tuple[str, str, str, str]]):
        """The translations as they were before ``correct_all``, a reader's own correction included."""
        for h, out, status, reason in before:
            self._write(h, out, status, reason)
        self.db.commit()

    def restore(self, block_id: str):
        """Undo a correction: the model's translation comes back, when the job has it (``can_restore``)."""
        h = self._hash(block_id)
        made = self._machine(h)
        if made:
            self._put(h, *made)

    def can_restore(self, block_id: str) -> bool:
        return self._machine(self._hash(block_id)) is not None

    def _hash(self, block_id: str) -> str:
        return self.db.execute("SELECT hash FROM blocks WHERE id = ?", (block_id,)).fetchone()[0]

    def _machine(self, h: str):
        return self.db.execute("SELECT out, status, reason FROM machine WHERE hash = ?", (h,)).fetchone()

    def _remember_machine(self, h: str):
        self.db.execute("INSERT OR REPLACE INTO machine (hash, out, status, reason) SELECT hash, out, status, reason "
                        "FROM blocks WHERE hash = ? AND status IN ('done', 'kept_source') LIMIT 1", (h,))

    def _put(self, h: str, out: str, status: str, reason: str):
        self._write(h, out, status, reason)
        self.db.commit()

    def _write(self, h: str, out: str, status: str, reason: str):
        self.db.execute("UPDATE blocks SET out = ?, status = ?, reason = ? WHERE hash = ? AND translatable = 1",
                        (out, status, reason, h))
        self.db.execute("INSERT OR REPLACE INTO cache (hash, out, status, reason) VALUES (?, ?, ?, ?)",
                        (h, out, status, reason))

    def redo_where(self, pattern: str) -> int:
        """Translate again the blocks whose source text or translation matches the regular expression ``pattern``
        (a wrong form the model used, a notation it did not know): they go back to pending and out of the cache.
        A reviewer's translation stays. How many blocks were sent back: none when this same pattern is still being
        redone (``redone`` was not reached), or a book paused would start over each time."""
        if self.db.execute("SELECT 1 FROM job WHERE key = 'redoing' AND value = ?", (pattern,)).fetchone():
            return 0
        found = re.compile(pattern)
        rows = self.db.execute("SELECT id, hash, src, out FROM blocks WHERE translatable = 1 "
                               "AND status IN ('done', 'kept_source')").fetchall()
        redo = [(i, h) for i, h, src, out in rows if found.search(src) or (out and found.search(out))]
        self.db.executemany("UPDATE blocks SET out = NULL, status = 'pending', reason = '' WHERE id = ?",
                            [(i,) for i, _ in redo])
        self.db.executemany("DELETE FROM cache WHERE hash = ? AND status != 'reviewed'", [(h,) for _, h in redo])
        self.db.execute("INSERT OR REPLACE INTO job (key, value) VALUES ('redoing', ?)", (pattern,))
        self.db.commit()
        return len(redo)

    def redone(self):
        """The book is translated to its end: ``redo_where`` starts anew."""
        self.db.execute("DELETE FROM job WHERE key = 'redoing'")
        self.db.commit()

    def reviewed(self) -> set[str]:
        """The blocks whose translation came from a review."""
        return {i for (i,) in self.db.execute("SELECT id FROM blocks WHERE status = 'reviewed'")}

    def statuses(self) -> dict[str, str]:
        return dict(self.db.execute("SELECT id, status FROM blocks").fetchall())

    def reasons(self) -> dict[str, str]:
        """Why each block left in its source language stayed so."""
        return dict(self.db.execute("SELECT id, reason FROM blocks WHERE status = 'kept_source'").fetchall())

    def counts(self) -> tuple[int, int]:
        done, total = self.db.execute("SELECT SUM(status != 'pending'), COUNT(*) FROM blocks").fetchone()
        return done or 0, total

    def translations(self) -> dict[str, str]:
        return dict(self.db.execute("SELECT id, out FROM blocks WHERE status != 'pending'").fetchall())

    def entries(self) -> dict[str, list[str]]:
        """Every finished block: its source text, its translation, its status and the reason of the status."""
        return {i: rest for i, *rest in self.db.execute(
            "SELECT id, src, out, status, reason FROM blocks WHERE status != 'pending'")}

    def phrases_to_find(self, book: Book) -> list[tuple[str, str, str]]:
        """(text, translation, phrase) of each styled phrase not looked for yet in what the model made of its text.
        A reader's translation has those found in the model's that it still has."""
        asked = {(h, phrase): made for h, phrase, made in self.db.execute("SELECT hash, phrase, made FROM phrases")}
        done = {i: out for i, (_, out, status, _) in self.entries().items() if status == "done"}
        todo = {}
        for b in book.blocks:
            if b.runs and b.id in done:
                made = text_hash(done[b.id])
                for phrase in styles.phrases_to_ask(b, done[b.id]):
                    if asked.get((b.hash, phrase)) != made:
                        todo[b.hash, phrase] = b.text, done[b.id], phrase
        return list(todo.values())

    def save_phrase(self, text: str, translation: str, phrase: str, words: str):
        """``words``: what ``phrase`` became; "" when it was not found, so that it is not asked again."""
        self.db.execute("INSERT OR REPLACE INTO phrases (hash, phrase, words, made) VALUES (?, ?, ?, ?)",
                        (text_hash(text), phrase, words, text_hash(translation)))
        self.db.commit()

    def phrases(self) -> dict[str, dict[str, str]]:
        """{hash of a text: {styled phrase: its words in the translation}}."""
        found: dict[str, dict[str, str]] = {}
        for h, phrase, words in self.db.execute("SELECT hash, phrase, words FROM phrases WHERE words != ''"):
            found.setdefault(h, {})[phrase] = words
        return found

    def is_complete(self, book: Book) -> bool:
        """Every text of ``book``, as it reads now, has its translation."""
        saved = self.entries()
        return all(b.id in saved and saved[b.id][0] == b.text for b in book.blocks if b.translatable)

    def source_language(self) -> str:
        """The language the book was translated from; "" for a job that did not record it."""
        row = self.db.execute("SELECT value FROM job WHERE key = 'source'").fetchone()
        return row[0] if row else ""

    def close(self):
        self.db.close()

    def status(self, block_id: str) -> str:
        return self.db.execute("SELECT status FROM blocks WHERE id = ?", (block_id,)).fetchone()[0]


class TextRefused(Exception):
    """Raised by a translator for a text the engine cannot translate (its reason is the message): the text stays in
    the source language, with the reason in the review report, and the book goes on. Any other error of the engine
    stops the book."""


MAX_GROWTH = 3  # a translation longer than 3x its source (+ slack) is an answer, not a translation


def looks_like_translation(src: str, out: str) -> bool:
    """Reject outputs where the model answered or explained the text instead of translating it."""
    return len(out) <= MAX_GROWTH * letters(src) + 40


OPENING_QUOTES, CLOSING_QUOTES = "“\"‘«„「『", "”\"’»“」』"
WIDE = {"(": "（", "[": "［"}  # as Chinese and Japanese write them


def _clean(src: str, out: str) -> str:
    """Drop Markdown bold markers the model added on its own, and put back quotation marks that
    enclosed the whole source but were lost."""
    out = out.strip()
    if "**" not in src:
        out = out.replace("**", "")
    src = src.strip()
    if not out:
        return out
    out = _ends_kept(src, _quotes_kept(src, _book_quotes(src, out)))
    # "White wins the key pawn." → "as brancas ganham…": the sentence keeps its capital letter.
    if src[:1].isupper() and out[:1].islower():
        out = out[0].upper() + out[1:]
    return out


def _book_quotes(src: str, out: str) -> str:
    """The model wrote straight quotes: use the book's."""
    if "“" not in src or '"' not in out or "“" in out:
        return out
    parts = out.split('"')
    return "".join(p + ("“" if i % 2 == 0 else "”") for i, p in enumerate(parts[:-1])) + parts[-1]


def _quotes_kept(src: str, out: str) -> str:
    if src[:1] in OPENING_QUOTES and out[0] not in OPENING_QUOTES:
        out = src[0] + out
    # “I lose.” → “Eu perco”.: the mark closes the quotation before its full stop, as the target language writes it.
    if src[-1:] in CLOSING_QUOTES and out.rstrip(".!?…。！？")[-1:] not in CLOSING_QUOTES:
        out = out + src[-1]
    return out


def _stop_lost(src: str, out: str) -> bool:
    """"…the pawn on g5." → "…o peão <keep>g5</keep>": the text ends in a move, without its full stop. Not a "!",
    which would pass for a mark of the move."""
    if src[-1:] != "." or not out.endswith(KEEP_CLOSE) or out.removesuffix(KEEP_CLOSE)[-1:] in ".!?…)]":
        return False
    letters = [c for c in _KEPT.sub("", out) if c.isalpha()]
    return not letters or ord(letters[-1]) < LETTERS_WITH_STOPS


def _ends_kept(src: str, out: str) -> str:
    # "Tablas." → "Empate": a short text loses its full stop; "(rodeo)" → "flanqueamento": its brackets.
    if src[-1:] in ".!?" and out[-1].isalnum() and ord(out[-1]) < LETTERS_WITH_STOPS or _stop_lost(src, out):
        out = out + src[-1]
    if _enclosed(src) and out[0] not in (src[0], WIDE.get(src[0])):
        out = src[0] + out + src[-1]
    return out


# "Is this the only way to gain the initiative?": a bare question the model may take for one put to it, and
# answer or meet with the words of its instructions. Its translation must still be a question.
QUESTION_MARKS = {"el": "?;", "ja": ""}  # Greek asks with ";"; Japanese often with "か。" alone: not checked
QUESTION = re.compile(r"[?？؟][\"”’»)\]]*$")


def _lost_question(src: str, out: str, target: str | None) -> bool:
    marks = QUESTION_MARKS.get(target, "?？؟")
    return bool(marks and QUESTION.search(src.strip())) and not any(c in out for c in marks)


# The model left much of the text out ("White to move Hint: Teamwork…" → "As brancas jogam"; "8.Be3 is the main
# move…" → the moves alone). In the review of 191 books, a translation with less than half the words of a text of 8
# words or more, notation left aside, was wrong 9 times in 10. Not counted for scripts written without spaces.
LEFT_OUT_WORDS, LEFT_OUT_SHARE = 8, 0.5
NO_SPACES = {"ja", "zh", "ko", "th", "lo", "km", "my"}
_KEPT = re.compile(r"<keep>.*?</keep>", re.S)
# The model said it would not or could not translate ("Nenhuma tradução.", "Não há tradução para este texto.").
REFUSAL = re.compile(r"^\W*(?:nenhuma tradução|não (?:há|existe) (?:tradução|texto)|não traduz|sem tradução"
                     r"|no translation|nothing to translate|sin traducción|no hay (?:traducción|texto))", re.I)


def _prose_words(text: str) -> int:
    return len(_WORD.findall(_KEPT.sub(" ", text)))


def _left_out(sent: str, out: str, target: str | None) -> bool:
    """``out`` has less than half the words of ``sent``, kept spans left aside."""
    if (target or "").split("-")[0] in NO_SPACES:
        return False
    words = _prose_words(sent)
    return words >= LEFT_OUT_WORDS and _prose_words(out) < LEFT_OUT_SHARE * words


def _refused(src: str, out: str) -> bool:
    """The model said it would not translate, and the book did not say so itself."""
    return bool(REFUSAL.match(out)) and not REFUSAL.match(src)


def _unquote(src: str, out: str) -> str:
    out = out.strip()
    if out[:1] in OPENING_QUOTES and out[-1:] in CLOSING_QUOTES and src[:1] not in OPENING_QUOTES:
        out = out[1:-1].strip()
    return out


# "c6?" ends a question, and the move keeps the "?" as its sign: the model then adds a "?" of its own, and
# "c6??" reads as a blunder. A sign glued to a kept move that the source did not have there is dropped.
GLUED_SIGN = re.compile(r"(<keep>[^<]*[?!]</keep>)([?!]+)")


def _unglue(tagged: str, out: str) -> str:
    return GLUED_SIGN.sub(lambda m: m.group(0) if m.group(0) in tagged else m.group(1), out)


LETTERS_WITH_STOPS = 0x0590  # Latin, Greek and Cyrillic end a sentence with "."; Chinese or Hindi do not
_BRACKETS = {"(": ")", "[": "]"}


def _enclosed(text: str) -> bool:
    """"(rodeo)": one pair of brackets around the whole text, not "(a) and (b)"."""
    close = _BRACKETS.get(text[:1])
    if close is None or len(text) < 3 or text[-1] != close:
        return False
    depth = 0
    for i, c in enumerate(text):
        depth += (c == text[0]) - (c == close)
        if depth == 0 and i < len(text) - 1:
            return False
    return True


# "2 How Maps Are Made", "2.1 Measuring the ground", "2- Las piezas": models tend to drop such numbers.
SECTION_NUMBER = re.compile(r"^(\d{1,2}(?:\.\d{1,3})*(?:\.|\s?[-–])?\s+)(?=[A-ZÀ-ÖØ-Þ])")
SECTION_TITLE_WORDS = 12

# "(b). When you find your game…", "(1) That neither King…", "(ii.) Let it be…", "VIII. The players move…": the
# mark of a note or a rule that opens a paragraph. The model drops it, so it is not sent and goes back in front of
# the translation as it is, like a section number. So does the number of a game: "№ 3 Сицилианская защита (B90)"
# came back "Defesa Siciliana (B90)". And that of an exercise, sometimes set against its text: "#13. Juega el negro",
# "#6.Nuevamente" (95% of 3000 came back without it), or "458. Juega el blanco.", "10.Your move.", "25/ The knight…",
# "20.— The knight is under attack.": not a year ("1972. Spassky…") nor the day of a date ("3. November 1972"), which
# the model writes as its language does.
NOTE_MARK = re.compile(r"^(?:(?:\((?:\d{1,3}|[A-Za-z]|[ivxlc]{1,6}|[IVXLC]{1,6})\.?\)[.:]?|(?:\d{1,3}|[a-z])\)"
                       r"|[IVXLC]{1,6}\.|[№#] ?\d{1,4}[A-Z]?\.?)\s+|#\d{1,4}\.)(?=\S)"
                       r"|^\d{1,3}(?:/|\.\s?[—–])\s+(?=[“\"]?[^\W\d_])"
                       r"|^\d{1,3}\.\s*(?=[^\W\d_a-zà-öø-ÿ][^\W\d_]{2,}(?!\w|\.?\s+\d))")
# The ECO code that closes the heading of a game: "Сицилианская защита (B90)" came back without it half the time.
TRAILING_ECO = re.compile(r"\s*\([A-E]\d{2}\)$")


# Square brackets that hold the comments of a game ("25.Axc3 [el alfil controla los saltos…] [25.bxc3 Td8 ganaba…]",
# the Spanish magazine ZGZ): the model dropped them, turned them into quotation marks or moved them, 20 to 50 times
# in a magazine. The text is cut at each bracket, each piece translated on its own and the brackets put back where
# they were. Only when a piece the brackets hold has a sentence of its own: "[sic]" or "[B85]" is left to the model.
_BRACKET = re.compile(r"[\[\]]")
_WORD = re.compile(r"[^\W\d_]{2,}")
BRACKET_WORDS = 5


def bracket_pieces(src: str) -> list[str] | None:
    """``src`` cut at its square brackets, brackets included as pieces of their own, when a piece they hold (after
    an opening bracket or before a closing one) has ``BRACKET_WORDS`` words; else None."""
    if not _BRACKET.search(src):
        return None
    pieces = [p for p in re.split(r"([\[\]])", src) if p]
    for i, p in enumerate(pieces):
        held = _held(pieces, i)
        if p not in "[]" and held and len(_WORD.findall(p)) >= BRACKET_WORDS:
            return pieces
    return None


def _held(pieces: list[str], i: int) -> bool:
    """The piece ``i`` stands after an opening bracket or before a closing one."""
    return bool((i and pieces[i - 1] == "[") or (i + 1 < len(pieces) and pieces[i + 1] == "]"))


SHORT_WORDS = 3  # texts this short are translated with their page as context
CONTEXT_CHARS = 300


def page_contexts(book: Book) -> dict[int, str]:
    """For each page: its title (the largest text) and its longest passage, to tell short labels what they
    are about."""
    by_page: dict[int, list] = {}
    for b in book.blocks:
        if b.translatable and b.parts:
            by_page.setdefault(b.page, []).append(b)
    contexts = {}
    for page, blocks in by_page.items():
        title = max(blocks, key=lambda b: b.parts[0].size).text
        longest = max(blocks, key=lambda b: len(b.text)).text
        text = title if longest == title else f"{title}. {longest}"
        contexts[page] = text[:CONTEXT_CHARS]
    return contexts


# Why a text stayed in its source language, for the review report.
LOST_KEPT = "the model changed or dropped what must stay as it is (moves, names, code)"
TOO_LONG = "the model answered or explained the text instead of translating it"
LEFT_OUT = "the model left out much of the text, on both tries"
DECLINED = "the model said it would not translate the text, on both tries"
LOST_PLACEHOLDERS = "the model dropped the placeholders of the moves on the second try"
CUT_OFF = "the translation reached the engine's length limit and was cut off"
REFUSED = "the engine refused the text"


def _translate(src: str, translate, keep_terms, context: str | None = None, *,
               split_moves: bool = True) -> tuple[str, str, str]:
    """(text, status, why it is the source text) for one text. A text in one of the FORMS is translated in its
    pieces; any other is asked as it is."""
    for form in FORMS:
        result = form(src, translate, keep_terms, context, split_moves)
        if result:
            return result
    return _ask(src, translate, keep_terms, context)


def _wrapped(src: str, before: str, after: str, result: tuple[str, str, str]) -> tuple[str, str, str]:
    """The translation of the inside of ``src`` between ``before`` and ``after``; ``src`` itself when it failed."""
    out, status, why = result
    return (before + out + after, status, why) if status == "done" else (src, status, why)


def _starred(src, translate, keep_terms, context, split_moves):
    """"White to move **": the difficulty stars stay where they are, the model dropped them."""
    marks = list(STARS.finditer(src))
    if not marks:
        return None
    start = marks[0].end() if marks[0].start() == 0 else 0
    end = marks[-1].start() if marks[-1].end() == len(src) and marks[-1].start() else len(src)
    if start >= end:
        return None
    return _wrapped(src, src[:start], src[end:], _translate(src[start:end], translate, keep_terms, context,
                                                           split_moves=split_moves))


def _captioned(src, translate, keep_terms, context, split_moves):
    """"White to move Hint: Teamwork…": the caption from its table, the rest by the model on its own."""
    found = caption(src, getattr(translate, "source", None), getattr(translate, "target", None))
    if not found:
        return None
    head, rest = found
    if not _WORD.search(src[rest:]):
        return head + src[rest:], "done", ""
    return _wrapped(src, head, "", _translate(src[rest:], translate, keep_terms, context, split_moves=split_moves))


def _noted(src, translate, keep_terms, context, split_moves):
    mark = NOTE_MARK.match(src)
    if not mark:
        return None
    return _wrapped(src, src[:mark.end()], "", _translate(src[mark.end():], translate, keep_terms, context,
                                                          split_moves=split_moves))


def _with_eco(src, translate, keep_terms, context, split_moves):
    eco = TRAILING_ECO.search(src)
    if not eco or not eco.start():
        return None
    return _wrapped(src, "", src[eco.start():], _translate(src[:eco.start()], translate, keep_terms, context,
                                                           split_moves=split_moves))


def _numbered_title(src, translate, keep_terms, context, split_moves):
    number = SECTION_NUMBER.match(src)
    if not number or len(src.split()) > SECTION_TITLE_WORDS:
        return None
    return _wrapped(src, number.group(1), "", _translate(src[number.end():], translate, keep_terms, context))


def _labelled(src, translate, keep_terms, context, split_moves):
    """"Answer: …": the label translated on its own, unless it is a number. "Chapter 1: The Early Years" goes
    whole, as the book has it elsewhere without the colon."""
    label = LABEL.match(src)
    if not label or re.search(r"[^\W\d_].*\d", label.group()):
        return None
    head = label.group()
    if any(c.isalpha() for c in head):
        # Its context is the text it heads: the page's would make "Answer:" a word of the page.
        out, status, why = _translate(head.rstrip(), translate, keep_terms, src[:CONTEXT_CHARS])
        if status != "done":
            return src, status, why
        head = out.rstrip(" .:;") + ":" + head[len(head.rstrip()):]
    return _wrapped(src, head, "", _translate(src[label.end():], translate, keep_terms, context))


def _only_notation(src, translate, keep_terms, context, split_moves):
    """"23.axb3 Bc8!?": the same in every language, and left as it is on the page."""
    return (src, "done", "") if is_notation_only(src) else None


def _bracketed(src, translate, keep_terms, context, split_moves):
    """Each piece in or out of brackets on its own; the brackets, and pieces with no word, as they are."""
    pieces = bracket_pieces(src)
    if not pieces:
        return None
    out = []
    for piece in pieces:
        core = piece.strip()
        if piece in "[]" or not _WORD.search(core):
            out.append(piece)
            continue
        done, status, why = _translate(core, translate, keep_terms, context, split_moves=split_moves)
        if status != "done":
            return src, status, why
        lead = piece[:len(piece) - len(piece.lstrip())]
        out.append(lead + done + piece[len(piece.rstrip()):])
    return "".join(out), "done", ""


def _after_moves(src, translate, keep_terms, context, split_moves):
    """A line of moves that opens a comment stays in front of the translated comment."""
    moves = leading(src) if split_moves else 0
    if not moves:
        return None
    out, status, why = _translate(src[moves:], translate, keep_terms, context)
    if status == "done":
        return src[:moves] + out, status, why
    # "2.♖e8! (instead of 2.♔xf5?) 2...♖xa7 …": cut from its move, the text opens with an aside the model
    # drops, on both tries. With the move in front, as a kept span, the aside is translated.
    whole = _translate(src, translate, keep_terms, context, split_moves=False)
    return whole if whole[1] == "done" else (src, status, why)


FORMS = (_starred, _captioned, _noted, _with_eco, _numbered_title, _labelled, _only_notation, _bracketed, _after_moves)  # in this order


def _ask(src: str, translate, keep_terms, context: str | None) -> tuple[str, str, str]:
    """The text asked of the model, its kept spans protected; again with placeholders when they came back
    changed: at temperature 0 the model would only make the same change again."""
    tagged, spans = protect(src, keep_terms)
    placeholders, _ = with_placeholders(src, keep_terms)
    call = _caller(translate, context)
    target = getattr(translate, "target", None)
    why = ""
    for sent in dict.fromkeys((tagged, placeholders)):  # with nothing kept, a second try would be the first
        try:
            reply = _reply(call, src, sent, target)
        except TextRefused as e:
            return src, "kept_source", str(e)
        out = _clean(src, reply)
        if sent is placeholders:
            out = fill_placeholders(out, spans)
        if out is not None:
            out = _unglue(tagged, out)
        why = _fault(out, tagged, spans, target)
        if not why:
            plain = asides.kept(src, unprotect(out), spans)
            edited = postedit(plain, target)
            return edited if same_spans(plain, edited, spans) else plain, "done", ""
    return src, "kept_source", why


def _caller(translate, context: str | None):
    """``translate`` with the context, when there is one and it takes it."""
    with_context = context and getattr(translate, "accepts_context", False)

    def call(text: str) -> str:
        return translate(text, context=context) if with_context else translate(text)
    return call


def _reply(call, src: str, sent: str, target: str | None) -> str:
    reply = call(sent)
    # It translated the page given as context ("Example"), or took the text for something put to it: in
    # quotation marks it reads as a text to translate.
    if (not looks_like_translation(sent, reply) or _lost_question(src, reply, target)
            or _left_out(sent, reply, target) or _refused(src, reply)):
        reply = _unquote(src, call(f"“{sent}”"))
    return reply


def _fault(out: str | None, tagged: str, spans, target: str | None) -> str:
    """Why ``out``, the answer to ``tagged`` (the text with its kept spans marked), is no translation to keep; ""
    when it is one."""
    if out is None:
        return LOST_PLACEHOLDERS
    if not is_intact(out, spans):
        return LOST_KEPT
    if not looks_like_translation(tagged, out):
        return TOO_LONG
    if _refused(tagged, out):
        return DECLINED
    if _left_out(tagged, out, target):
        return LEFT_OUT
    return ""


def _without_limit(translate):
    """``translate`` for labels that may take the room they need, when it can be told so."""
    if not getattr(translate, "accepts_tight", False):
        return translate

    def ask(text: str, context: str | None = None) -> str:
        return translate(text, context=context, tight=False)

    ask.accepts_context, ask.target = True, getattr(translate, "target", None)
    ask.source = getattr(translate, "source", None)
    return ask


_ENTRY_LABEL = re.compile(r"^(?:([A-Za-z]|\d{1,2}|[IVX]{1,5})[.)]|\d{1,2}(?:\.\d{1,2}){1,2})\s+(?=\S)")
_NAME_AND_PAGES = re.compile(r"^[^\d]*[^\W\d_][^\d]*\d[\d\s,.;–-]*$")  # "Duke 435", "Fier 178, 196, 352-353"
_PLACE_AND_YEAR = re.compile(r"^\D*\b(?:1[89]|20)\d\d$")  # "Vienna 1882", in an index of games
_NAME_ALONE = re.compile(r"^[^\W\d_]\S+(?: \S+){0,2}$")  # "L'Ami", its pages in a column of their own
ALONE_ROWS, ALONE_SHARE = 20, 0.9  # less sure signs than a name with its pages
NAME_ROWS = 8  # an index of players has at least this many such rows on a page …
NAME_SHARE = 0.6  # … and this share of them comes back as it was
# Where a game was played, as tables of games shorten it ("Moscow Wch match", "Zurich ct 1953", "Riga ch-URS"):
# written out, the words do not fit the column.
_EVENT = re.compile(r"\b(?:Wch|Ech|izt|ct|ol|tt|jr|cr|ch(?:-[A-Z]{3})?)\b(?: match\b)?")
TABLE_CELLS = 3  # texts side by side: a table, whose columns are narrow
_NUMBER_SIGN = re.compile(r"\b(?:no|nr|núm|num)\b\.?|[#№º]", re.I)


def _translate_entry(src: str, translate, keep_terms, context: str | None = None) -> tuple[str, str, str]:
    """``_translate`` for an entry of a table of contents or an index, which stands among others of its form."""
    if len(src.strip()) == 1:
        return src, "done", ""  # the letter over the names that start with it: "I" came back as "Eu"
    ask = _without_limit(translate)
    out, status, why = _translate(src, ask, keep_terms, context)
    if getattr(translate, "target", None) == "pt" and re.match(r"chapter\b", src, re.I):
        out = re.sub(r"^Cap\.", "Capítulo", out)  # two in twenty came back short, among others written out
    if src.isupper() and len(src) > 3:
        out, status, why = _in_capitals(src, ask, keep_terms, context, (out, status, why))
    if status == "done":
        out = _entry_form(src, out)
    return out, status, why


def _in_capitals(src: str, ask, keep_terms, context: str | None, result: tuple[str, str, str]) -> tuple[str, str, str]:
    """``result``, the translation of ``src``, an entry in capitals: asked again in small letters when it did not
    come, and written in capitals."""
    out, status, why = result
    if status != "done" or out == src:  # capitals pass for a name ("STALEMATE")
        again = _translate(string.capwords(src), ask, keep_terms, context)
        if again[1] == "done":
            out, status, why = again
    if status == "done":
        out = out.upper()  # one in three came back in small letters
    return out, status, why


def _entry_form(src: str, out: str) -> str:
    """``out``, the translation of the entry ``src``, with the number sign and the label ``src`` has."""
    if not _NUMBER_SIGN.search(src):  # "Partida 4.", "Partida nº 5.", "Partida 6."
        out = re.sub(r"(?<=\w )[Nn][º°]\s?(?=\d)", "", out)
    label = _ENTRY_LABEL.match(src)
    if label and not re.match(
            re.escape(label.group(1)) + r"\s*[.):–-]" if label.group(1) else re.escape(label.group().strip()) + r"\b",
            out, re.I):
        out = label.group() + out  # "A. Understanding …" came back without its "A."
    return out


def _in_tables(book: Book) -> set[str]:
    """The entries that stand in a table ("White  Black  Event  Page"): their column has no room for long words."""
    rows: dict[tuple, list[str]] = {}
    for b in book.blocks:
        if b.page in book.contents_pages and b.translatable and b.parts:
            rows.setdefault((b.page, round(b.parts[0].rect[1])), []).append(b.id)
    return {i for ids in rows.values() if len(ids) >= TABLE_CELLS for i in ids}


def _keep_names(book: Book, store: JobStore) -> None:
    """In an index of players the few surnames that are also words ("Duke", "Baron") stay as the others did; a
    reader's correction stays too."""
    pages = _name_rows(book)
    done = store.translations()
    reviewed = store.reviewed()
    for (_, enough, share), rows in pages.items():
        changed = [b for b in rows if done.get(b.id, b.text) != b.text]
        if len(rows) >= enough and len(rows) - len(changed) >= share * len(rows):
            for b in changed:
                if b.id not in reviewed:
                    store.save([b.id], b.text, "done")


def _name_rows(book: Book) -> dict[tuple, list]:
    """The entries of the book's pages of contents that may be names, by (page, rows enough, share kept)."""
    pages: dict[tuple, list] = {}
    for b in book.blocks:
        if b.page in book.contents_pages and b.translatable and not contents.TITLE.match(b.text):
            sure = _name_signs(b.text.strip())
            if sure:
                pages.setdefault((b.page, *sure), []).append(b)
    return pages


def _name_signs(text: str) -> tuple[int, float] | None:
    """(rows enough, share kept) of the sign that the entry ``text`` is a name; None when it is none."""
    words = re.findall(r"[^\W\d_]\S*", text)
    if not words or not words[-1][0].isupper() or _PLACE_AND_YEAR.match(text):
        return None  # "Training position", "Draws by repetition 45": a name ends in a capital
    if _NAME_AND_PAGES.match(text):
        return NAME_ROWS, NAME_SHARE
    if _NAME_ALONE.match(text) and not re.search(r"\d", text):
        return ALONE_ROWS, ALONE_SHARE
    return None


def translate_book(book: Book, store: JobStore, translate, *, slots: int = 1, keep_terms=(), on_progress=None,
                   should_stop=None, made_with: dict[str, str] | None = None, terms=(), on_phrases=None) -> bool:
    """Translate every pending block of ``book`` with ``translate(text) -> text`` and save it in ``store``.

    Returns True when the whole book is done, False when ``should_stop()`` asked to pause;
    work in flight is finished and saved before returning. ``made_with`` names the settings the translation
    depends on (see ``JobStore._settings``), ``terms`` the reader's glossary the translator uses.
    ``on_phrases(done, total)`` follows the search for the styled phrases, once all is translated.
    """
    store.load(book, keep_terms, made_with, terms)
    asks = _pending_asks(book, store, keep_terms)

    def report():
        if on_progress:
            on_progress(*store.counts())

    report()
    todo = _ask_all(asks, store, translate, max(1, slots), should_stop, report)
    if not todo:
        _keep_names(book, store)
        todo = _find_phrases(book, store, translate, max(1, slots), should_stop, on_phrases)
    return not todo


def _find_phrases(book: Book, store: JobStore, translate, slots: int, should_stop, on_phrases) -> list:
    """Look in the translations for the phrases the book sets in bold, italic or another colour; those left when
    asked to pause. A translator that cannot ``find`` leaves the text in one style."""
    find = getattr(translate, "find", None)
    todo = store.phrases_to_find(book) if find else []
    total = len(todo)
    with ThreadPoolExecutor(max_workers=slots) as pool:
        while todo and not (should_stop and should_stop()):
            batch, todo = todo[:slots], todo[slots:]
            for asked, words in zip(batch, pool.map(lambda a: find(*a), batch), strict=True):
                store.save_phrase(*asked, words)
            if on_phrases:
                on_phrases(total - len(todo), total)
    return todo


class _Asks:
    """The pending texts of a book, each asked once (by its hash): the blocks waiting for it, its text, the terms
    it keeps, the context it goes with, and whether it is an entry of contents."""

    def __init__(self, book: Book, keep_terms):
        self.inline_code = {b.id: b.keep for b in book.blocks}
        # The players of the book's game headers come back as they are in all its text ("Darga" is no "Dama").
        self.kept = [*keep_terms, *book_players([b.text for b in book.blocks if b.translatable])]
        self.page_of = {b.id: b.page for b in book.blocks}
        # A title read inside a picture has room around it, and the model shortens a label it is told must fit
        # ("Chapter 1" → "Cap. 1"): it goes without the page as context. An entry of a table of contents has room
        # too (some chapters came back as "Capítulo", others as "Cap."), but needs the context: alone, "Set 5"
        # came back as "Sete".
        self.roomy = {b.id for b in book.blocks if b.kind == "picture"}
        self.cells = _in_tables(book)
        self.entries = {b.id for b in book.blocks if b.page in book.contents_pages} - self.cells
        self.page_context = page_contexts(book)
        self.groups: dict[str, list[str]] = {}
        self.sources: dict[str, str] = {}
        self.terms: dict[str, list[str]] = {}
        self.contexts: dict[str, str | None] = {}
        self.listed: set[str] = set()

    def add(self, block_id: str, h: str, src: str):
        self.groups.setdefault(h, []).append(block_id)
        self.sources[h] = src
        self.terms[h] = [*self.kept, *self.inline_code.get(block_id, [])]
        if block_id in self.cells:
            self.terms[h] += _EVENT.findall(src)
        if h in self.contexts:
            return
        if block_id in self.entries:
            self.listed.add(h)
        short = len(src.split()) <= SHORT_WORDS and block_id not in self.roomy
        self.contexts[h] = self.page_context.get(self.page_of.get(block_id)) if short else None

    def submit(self, pool, h: str, translate):
        work = _translate_entry if h in self.listed else _translate
        return pool.submit(work, self.sources[h], translate, self.terms[h], self.contexts[h])


def _pending_asks(book: Book, store: JobStore, keep_terms) -> _Asks:
    """Group pending blocks by source text."""
    asks = _Asks(book, keep_terms)
    for block_id, h, src in store.pending():
        asks.add(block_id, h, src)
    return asks


def _ask_all(asks: _Asks, store: JobStore, translate, slots: int, should_stop, report) -> list[str]:
    """Ask every text, ``slots`` at a time, saving each answer as it comes; the texts left when asked to pause."""
    todo = list(asks.groups)
    stopped = False
    with ThreadPoolExecutor(max_workers=slots) as pool:
        in_flight = {}
        while todo or in_flight:
            # Keep exactly `slots` blocks in flight, in reading order, unless asked to pause.
            while todo and len(in_flight) < slots and not stopped:
                if should_stop and should_stop():
                    stopped = True
                    break
                h = todo.pop(0)
                in_flight[asks.submit(pool, h, translate)] = h
            if not in_flight:
                break
            fut = next(as_completed(in_flight))
            h = in_flight.pop(fut)
            out, status, why = fut.result()  # an engine error propagates; finished work is already saved
            store.save(asks.groups[h], out, status, why)
            report()
    return todo
