"""What the command line says and where: results on stdout, for scripts; all the rest (notes, progress, warnings,
errors) on stderr. Progress rewrites one line of a terminal; in a log file it is a line now and then.
"""
import sys
import time

LOG_EVERY = 30  # seconds between two lines of progress when they cannot be written over


class Console:
    """``quiet`` leaves only warnings and errors on stderr; ``verbose`` adds details."""

    def __init__(self, quiet: bool = False, verbose: bool = False):
        self.quiet, self.verbose = quiet, verbose
        self._width = 0  # of the progress line the cursor is on; 0 when it is on a line of its own
        self._told: dict[str, float] = {}  # when each kind of progress was last logged

    def result(self, text: str):
        """What was asked for."""
        self.end_line()
        print(text, flush=True)

    def note(self, text: str):
        if not self.quiet:
            self._say(text)

    def detail(self, text: str):
        if self.verbose:
            self._say(text)

    def warning(self, text: str):
        self._say(f"warning: {text}")

    def error(self, text: str):
        self._say(f"error: {text}")

    def progress(self, kind: str, text: str, last: bool = False):
        """How far the work of this ``kind`` is; ``last`` when it is done."""
        if self.quiet:
            return
        if sys.stderr.isatty():
            print("\r" + text.ljust(self._width), end="", file=sys.stderr, flush=True)
            self._width = len(text)
            return
        now = time.monotonic()
        if last or kind not in self._told or now - self._told[kind] >= LOG_EVERY:
            self._told[kind] = now
            print(text, file=sys.stderr, flush=True)

    def new_work(self):
        """Another book begins: its progress is logged from its start."""
        self.end_line()
        self._told.clear()

    def end_line(self):
        if self._width:
            print(file=sys.stderr, flush=True)
            self._width = 0

    def _say(self, text: str):
        self.end_line()
        print(text, file=sys.stderr, flush=True)
