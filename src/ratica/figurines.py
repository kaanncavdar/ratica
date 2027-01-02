"""The figurines (♔…♟) of the written book, in a font that sets them tight.

Fonts without chess pieces fall back to Noto Sans Symbols 2, whose figurines are a full em wide with white on
both sides: "15.♗xf6" reads "15. ♗ xf6". ``assets/figurines.otf`` has the same figurines without that white
(made by ``tools/make_figurine_font.py``; SIL Open Font License). Every run of figurines in the HTML of a block
is wrapped in ``<span class="fig">`` and that class is set in this font.
"""
import re
from pathlib import Path

FONT_FILE = "figurines.otf"
FONT = Path(__file__).parent / "assets" / FONT_FILE
RUN = re.compile("[♔-♟]+")
CSS = f"@font-face {{ font-family: figurines; src: url({FONT_FILE}); }} .fig {{ font-family: figurines; }}"


def mark(escaped: str) -> str:
    """HTML text (already escaped) with each run of figurines in a ``fig`` span."""
    return RUN.sub(lambda m: f'<span class="fig">{m.group()}</span>', escaped)


def font_bytes() -> bytes:
    return FONT.read_bytes()
