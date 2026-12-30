"""The window's texts in the reader's language. The source is in English; ``assets/locale/<language>.json`` has, under
"texts", the translation of each text of the window, and under "messages" that of what the other modules say
(warnings, errors), which arrive here already written: their variable parts are ``{names}``."""
import json
import re
from pathlib import Path

LOCALE_DIR = Path(__file__).parent / "assets" / "locale"

_texts: dict[str, str] = {}
_messages: list[tuple[re.Pattern, str]] = []


def use(language: str):
    """Show the window in ``language`` ("pt", "pt_BR"); in English when it has no translation."""
    global _texts, _messages
    file = LOCALE_DIR / f"{re.split('[-_]', language)[0].lower()}.json"
    found = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {"texts": {}, "messages": {}}
    _texts = found["texts"]
    _messages = [(_pattern(message), out) for message, out in found["messages"].items()]


def _pattern(message: str) -> re.Pattern:
    parts = re.split(r"\{(\w+)\}", message)  # text, name, text, name, … text
    return re.compile("".join(re.escape(p) if n % 2 == 0 else f"(?P<{p}>.+?)" for n, p in enumerate(parts)), re.S)


def tr(text: str, /, **values) -> str:
    """``text`` in the reader's language, with ``values`` in the place of its ``{names}``."""
    out = _texts.get(text, text)
    return out.format(**values) if values else out


def said(message: str) -> str:
    """A message of another module in the reader's language, as it is when it has no translation."""
    for pattern, out in _messages:
        m = pattern.fullmatch(message)
        if m:
            return out.format(**{name: said(value) for name, value in m.groupdict().items()})
    return message


def number(value: float, decimals: int = 0) -> str:
    """``value`` with the separators of the reader's language: 12,345.6 or 12.345,6."""
    out = f"{value:,.{decimals}f}"
    return out.translate(str.maketrans(",.", ".,")) if tr(",") == "." else out
