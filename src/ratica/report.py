"""The review report: one HTML page that says where a translated book needs a human look.

* what happened to the blocks: translated, notation left as it is, left in the source language (and why),
  not translated by kind;
* the warnings of the extraction (OCR layer, scan…);
* the fonts of the PDF and what Ratica took them for; a font with private-use or unmapped characters that
  no table reads is probably a chess font whose figurines come out wrong;
* untranslated blocks that look like prose (a board, a formula or a label that swallowed a sentence);
* the pages to look at, drawn with a coloured box on every block: hovering a box shows its original and its
  translation.

The page needs nothing but a browser: the page pictures are inside it.
"""
import base64
import html
import re
from collections import Counter
from pathlib import Path

import pymupdf

from . import chessfonts, sideways
from .docmodel import Book
from .extract import has_unmapped_chars, symbolic_fonts
from .notation import is_notation_only

PROSE_WORDS = 4  # an untranslated block with this many words may hold prose
WORD = re.compile(r"[^\W\d_]{3,}")
PAGES_SHOWN = 30
PAGE_DPI = 60
PRIVATE_USE = re.compile("[-]")

COLOURS = {
    "translated": "#2e7d32", "notation": "#1565c0", "kept_source": "#c62828", "unplaced": "#6a1b9a",
    "suspect": "#ef6c00", "other": "#9e9e9e",
}
LABELS = {
    "translated": "traduzido", "notation": "notação, como está", "kept_source": "no original",
    "unplaced": "traduzido, mas no original na página",
    "suspect": "não traduzido, parece prosa", "other": "não traduzido (diagrama, fórmula, rótulo…)",
}
KINDS = {"formula": "fórmula", "diagram": "diagrama", "mark": "rótulo", "code": "código", "figure": "figura",
         "header": "cabeçalho", "image": "imagem"}


def _state(block, translations: dict, statuses: dict, unplaced: dict) -> str:
    if block.translatable:
        if statuses.get(block.id) == "kept_source":
            return "kept_source"
        if block.id in unplaced:
            return "unplaced"
        if is_notation_only(block.text):
            return "notation"
        return "translated"
    if block.kind not in ("image", "header") and len(WORD.findall(block.text)) >= PROSE_WORDS \
            and not chessfonts.looks_like_board(block.text):
        return "suspect"
    return "other"


def font_table(doc) -> list[dict]:
    """Every font of the PDF, how many characters it sets and what Ratica took it for."""
    spans = [(s["font"], s["text"]) for page in doc for b in page.get_text("dict")["blocks"]
             for l in b.get("lines", []) for s in l["spans"]]
    symbolic = symbolic_fonts(spans)
    lone = chessfonts.lone_piece_fonts(spans) | chessfonts.chessbase_fonts(spans)
    chars, odd, sample = _font_counts(spans)
    rows = []
    for font, n in chars.most_common():
        name = re.sub(r"^[A-Z]{6}\+", "", font)
        kind = _font_kind(font, name, sample[font], lone, symbolic)
        signs = "\ue300\ue302"  # private-use evaluation signs, which a text font table reads
        read = chessfonts.decode(font, signs) != signs
        unknown = odd[font] > 0 and kind not in ("figurinhas", "diagrama") and not read
        rows.append({"font": name, "chars": n, "kind": kind, "unknown": unknown})
    return rows


def _font_counts(spans) -> tuple[Counter, Counter, dict]:
    """Per font of ``spans``: the characters it sets, the odd ones among them (private-use or unmapped) and a
    sample of its text."""
    chars, odd, sample = Counter(), Counter(), {}
    for font, text in spans:
        n = len(text.strip())
        chars[font] += n
        if len(sample.get(font, "")) < 2000:
            sample[font] = sample.get(font, "") + " " + text
        odd[font] += len(PRIVATE_USE.findall(text)) + (n if has_unmapped_chars(text) else 0)
    return chars, odd, sample


def _font_kind(font: str, name: str, sample: str, lone: set[str], symbolic: set[str]) -> str:
    """What Ratica took ``font`` (``name`` without its subset prefix) for."""
    if chessfonts.figurine_table(font) or font in lone:
        return "figurinhas"
    if chessfonts.is_diagram_font(font) or chessfonts.looks_like_board(sample):
        return "diagrama"  # by its name, or by its rows of eight squares
    if name in symbolic:
        return "símbolos / fórmula"
    return "texto"


def write_report(book: Book, translations: dict[str, str], statuses: dict[str, str], reasons: dict[str, str],
                 path, lang: str, pages=None, unplaced: dict[str, str] | None = None) -> Path:
    """Write the review report of ``book`` to ``path``. ``statuses`` and ``reasons`` come from the job
    (``JobStore``); ``pages`` limits the report to those pages (1-based); ``unplaced`` are the translated blocks
    the rewritten page keeps in the source language, and why (``layout.write_layout_pdf``)."""
    path = Path(path)
    unplaced = unplaced or {}
    blocks = [b for b in book.blocks if pages is None or b.page in pages]
    states = {b.id: _state(b, translations, statuses, unplaced) for b in blocks}
    doc = pymupdf.open(book.source)
    sideways.turn(doc, book.sideways)

    def where(state):
        return [b for b in blocks if states[b.id] == state]

    kept, off_page, suspect = where("kept_source"), where("unplaced"), where("suspect")
    out = [*_heading(book, lang), *_summary(book, blocks, states), *_warnings(book), *_fonts(doc),
           *_kept(kept, reasons), *_off_page(off_page, unplaced), *_suspect(suspect),
           *_pages(doc, blocks, states, translations, sorted({b.page for b in kept + off_page + suspect})),
           "</body></html>"]
    path.write_text("\n".join(out), encoding="utf-8")
    return path


def _heading(book: Book, lang: str) -> list[str]:
    return [f"<!DOCTYPE html><html lang='pt-BR'><head><meta charset='utf-8'>"
            f"<title>Revisão: {html.escape(book.title)}</title><style>{CSS}</style></head><body>",
            f"<h1>Revisão da tradução</h1><p class='sub'>{html.escape(book.title)} → {html.escape(lang)}"
            f" · {html.escape(Path(book.source).name)}</p>"]


def _summary(book: Book, blocks, states) -> list[str]:
    count = Counter(states.values())
    out = ["<h2>Resumo</h2><table class='sum'>"]
    for state in ("translated", "notation", "kept_source", "unplaced", "suspect", "other"):
        out.append(f"<tr><td><span class='dot' style='background:{COLOURS[state]}'></span>{LABELS[state]}</td>"
                   f"<td class='n'>{count.get(state, 0)}</td></tr>")
    out.append("</table>")
    other = Counter(KINDS.get(b.kind, b.kind) for b in blocks if states[b.id] == "other")
    if other:
        out.append("<p class='note'>Não traduzidos por tipo: "
                   + ", ".join(f"{k} {n}" for k, n in other.most_common()) + ".</p>")
    if book.scanned:
        out.append("<p class='note'>Livro escaneado: a tradução sai só em EPUB e em PDF refeito.</p>")
    return out


def _warnings(book: Book) -> list[str]:
    if not book.warnings:
        return []
    return ["<h2>Avisos</h2><ul>" + "".join(f"<li>{html.escape(w)}</li>" for w in book.warnings) + "</ul>"]


def _fonts(doc) -> list[str]:
    out = ["<h2>Fontes</h2><table><tr><th>fonte</th><th>caracteres</th><th>lida como</th></tr>"]
    for f in font_table(doc):
        flag = " <b class='warn'>desconhecida: caracteres sem mapeamento</b>" if f["unknown"] else ""
        out.append(f"<tr><td>{html.escape(f['font'])}</td><td class='n'>{f['chars']}</td>"
                   f"<td>{f['kind']}{flag}</td></tr>")
    out.append("</table>")
    return out


def _rows(header: str, cells: list[tuple]) -> list[str]:
    """A table: its header row (three columns), one row of each three cells."""
    return [f"<table><tr>{header}</tr>",
            *(f"<tr><td>{a}</td><td>{b}</td><td>{c}</td></tr>" for a, b, c in cells),
            "</table>"]


def _kept(kept, reasons) -> list[str]:
    out = [f"<h2>No idioma original ({len(kept)})</h2>"]
    if not kept:
        return [*out, "<p class='note'>Nenhum.</p>"]
    return [*out, *_rows("<th>pág.</th><th>motivo</th><th>texto</th>",
                         [(b.page, html.escape(reasons.get(b.id) or '—'), html.escape(b.text[:400])) for b in kept])]


def _off_page(off_page, unplaced) -> list[str]:
    """Only the PDF in the original layout has them."""
    if not off_page:
        return []
    rows = _rows("<th>pág.</th><th>motivo</th><th>texto</th>",
                 [(b.page, html.escape(unplaced[b.id]), html.escape(b.text[:400])) for b in off_page])
    return [f"<h2>Traduzidos, mas no original na página ({len(off_page)})</h2>"
            "<p class='note'>O PDF com o leiaute original deixa estes blocos como estão; o EPUB e o PDF "
            "refeito (--reflow) trazem a tradução.</p>" + rows[0], *rows[1:]]


def _suspect(suspect) -> list[str]:
    out = [f"<h2>Não traduzidos que parecem prosa ({len(suspect)})</h2>"]
    if not suspect:
        return [*out, "<p class='note'>Nenhum.</p>"]
    return [*out, *_rows("<th>pág.</th><th>tipo</th><th>texto</th>",
                         [(b.page, KINDS.get(b.kind, b.kind), html.escape(b.text[:400])) for b in suspect])]


def _pages(doc, blocks, states, translations, to_see: list[int]) -> list[str]:
    out = [f"<h2>Páginas para olhar ({len(to_see)})</h2>"]
    if len(to_see) > PAGES_SHOWN:
        out.append(f"<p class='note'>Mostradas as {PAGES_SHOWN} primeiras.</p>")
    legend = "".join(f"<span><span class='dot' style='background:{COLOURS[s]}'></span>{LABELS[s]}</span>"
                     for s in COLOURS)
    if to_see:
        out.append(f"<p class='legend'>{legend}</p><p class='note'>Passe o mouse sobre uma caixa para ver o "
                   "original e a tradução.</p>")
    for pno in to_see[:PAGES_SHOWN]:
        out.append(_page_figure(doc, pno, [b for b in blocks if b.page == pno], states, translations))
    return out


def _page_figure(doc, pno: int, blocks, states, translations) -> str:
    page = doc[pno - 1]
    pix = page.get_pixmap(dpi=PAGE_DPI)
    png = base64.b64encode(pix.tobytes("png")).decode()
    w, h = page.rect.width, page.rect.height
    boxes = []
    for b in blocks:
        colour = COLOURS[states[b.id]]
        tip = f"[{LABELS[states[b.id]]}]\n{b.text}"
        if b.translatable and translations.get(b.id, b.text) != b.text:
            tip += f"\n\n→ {translations[b.id]}"
        for p in b.parts:
            if p.page != pno:
                continue
            x0, y0, x1, y1 = pymupdf.Rect(p.rect) * page.rotation_matrix  # the page as it is shown
            boxes.append(f"<rect x='{x0:.1f}' y='{y0:.1f}' width='{x1 - x0:.1f}' height='{y1 - y0:.1f}' "
                         f"style='stroke:{colour};fill:{colour}'><title>{html.escape(tip)}</title></rect>")
    return (f"<figure><figcaption>página {pno}</figcaption><svg viewBox='0 0 {w:.0f} {h:.0f}' "
            f"width='{pix.width * 1.6:.0f}'><image href='data:image/png;base64,{png}' width='{w:.0f}' "
            f"height='{h:.0f}'/>{''.join(boxes)}</svg></figure>")


CSS = """
body { font-family: system-ui, sans-serif; margin: 2em auto; max-width: 70em; padding: 0 1em; color: #222; }
h1 { margin-bottom: 0; } .sub { color: #666; margin-top: .2em; }
h2 { margin-top: 1.8em; border-bottom: 1px solid #ddd; padding-bottom: .2em; }
table { border-collapse: collapse; margin: .5em 0; } td, th { border: 1px solid #ddd; padding: .3em .6em;
vertical-align: top; text-align: left; } th { background: #f5f5f5; } td.n { text-align: right; }
table.sum td { border: none; padding: .15em .8em .15em 0; }
.dot { display: inline-block; width: .8em; height: .8em; border-radius: 50%; margin-right: .5em; }
.note { color: #555; } .warn { color: #c62828; font-weight: 600; }
.legend span { margin-right: 1.2em; white-space: nowrap; }
figure { margin: 1.5em 0; } figcaption { font-weight: 600; margin-bottom: .3em; }
svg { border: 1px solid #ccc; max-width: 100%; height: auto; }
svg rect { fill-opacity: .12; stroke-width: 1.2; } svg rect:hover { fill-opacity: .35; }
"""
