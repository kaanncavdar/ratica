"""Measure how well chess notation survives translation of chess books.

Offline (no model): for each book and page range, how many blocks became formula/mark although they hold
prose ("prose lost"), and how many notation tokens of translatable blocks the protection covers.

With ``--translate``: translates those pages with the installed engine and counts, block by block, the
notation tokens of the source that come back unchanged, and the blocks that fell back to the source text.

    uv run python bench/xadrez.py "book.pdf:30-45" "other.pdf:100-110" --label base [--translate --to pt]

The notation pattern here is deliberately independent of ``ratica.xadrez``: it is the ruler, not the code
under test. Results go to bench/out/xadrez/<label>.json.
"""
import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

from ratica.docmodel import Book
from ratica.extract import extract
from ratica.protect import protect

PIECE = "KQRBN♔♕♖♗♘♙♚♛♜♝♞♟"
SQUARE = "[a-h][1-8]"
MOVE = (rf"(?:[O0][-–][O0](?:[-–][O0])?"
        rf"|[{PIECE}][a-h]?[1-8]?[x:]?{SQUARE}"
        rf"|[a-h](?:[x:][a-h])?[1-8](?:=?[QRBN♕♖♗♘])?)"
        rf"[+#†‡]?")
NOTATION = re.compile(rf"(?<![\w-]){MOVE}(?![\w])")
WORD = re.compile(r"[^\W\d_]{3,}")
NOT_TRANSLATED = {"formula", "mark", "code", "figure", "diagram"}
PROSE_LOST_WORDS = 4  # a non-translated block with this many real words held prose


def notation(text: str) -> list[str]:
    return [m.group() for m in NOTATION.finditer(text)]


def looks_like_board(text: str) -> bool:
    """Diagram fonts set a board as rows of 8 glyphs ("t+v+lV*T"): letters, but no prose."""
    rows = text.split()
    return bool(rows) and sum(len(r) in (8, 9, 10) for r in rows) >= 0.6 * len(rows)


def prose_words(text: str) -> int:
    if looks_like_board(text):
        return 0
    return len(WORD.findall(NOTATION.sub(" ", text)))


def covered(text: str) -> tuple[int, int]:
    """(notation tokens in text, tokens that lie inside a protected span)."""
    tagged, _ = protect(text, ())
    total = notation(text)
    inside = []
    for m in re.finditer(r"<keep>(.*?)</keep>", tagged, re.S):
        inside += notation(m.group(1))
    return len(total), min(len(inside), len(total))


def parse_target(arg: str) -> tuple[Path, int, int]:
    m = re.match(r"^(.*?):(\d+)-(\d+)$", arg)
    if not m:
        sys.exit(f"use PDF:FIRST-LAST, got {arg!r}")
    return Path(m.group(1)), int(m.group(2)), int(m.group(3))


def offline(book: Book) -> dict:
    kinds = Counter(b.kind for b in book.blocks)
    lost = [b for b in book.blocks if b.kind in NOT_TRANSLATED and prose_words(b.text) >= PROSE_LOST_WORDS]
    tokens = protected = 0
    for b in book.blocks:
        if b.translatable:
            t, p = covered(b.text)
            tokens += t
            protected += p
    return {
        "blocks": len(book.blocks),
        "kinds": dict(kinds),
        "prose_lost_blocks": len(lost),
        "prose_lost_words": sum(prose_words(b.text) for b in lost),
        "prose_words_total": sum(prose_words(b.text) for b in book.blocks),
        "notation_tokens": tokens,
        "notation_protected": protected,
        "examples_lost": [b.text[:160] for b in lost[:8]],
    }



def online(book: Book, work: Path, lang: str, source: str) -> dict:
    from ratica.engine import Engine, make_translator
    from ratica.queue import JobStore, translate_book
    from ratica.service import load_settings

    settings = load_settings()
    if not settings:
        sys.exit("Ratica is not set up on this computer (no config.json)")
    work.mkdir(parents=True, exist_ok=True)
    store = JobStore(work / "job.sqlite")
    t0 = time.monotonic()
    with Engine(settings.engine_config(), log_path=work / "llama-server.log") as engine:
        translate_book(book, store, make_translator(engine.url, source, lang), slots=settings.slots)
    seconds = time.monotonic() - t0
    out = store.translations()
    total = missing = kept = done = 0
    failures = []
    for b in book.blocks:
        if not b.translatable:
            continue
        status = store.status(b.id)
        if status == "kept_source":
            kept += 1
            continue
        done += 1
        src = Counter(notation(b.text))
        lost = src - Counter(notation(out.get(b.id, "")))
        total += sum(src.values())
        missing += sum(lost.values())
        if lost and len(failures) < 15:
            failures.append({"src": b.text[:300], "out": out.get(b.id, "")[:300], "missing": list(lost.elements())})
    return {"seconds": round(seconds, 1), "translated": done, "kept_source": kept,
            "tokens_in_translated": total, "tokens_missing": missing, "failures": failures}


def write_output(book: Book, work: Path, first: int, last: int, lang: str, style: str = "original",
                 source: str = "en"):
    """The translated pages as the user gets them: the PDF in the original layout (only these pages, or typeset
    anew for a scan), the EPUB and the review report."""
    import pymupdf

    from ratica.layout import write_layout_pdf
    from ratica.queue import JobStore
    from ratica.render import write_epub, write_pdf
    from ratica.report import write_report

    from ratica.contractions import contract_all
    from ratica.notation import localise_all

    translations = contract_all(localise_all(JobStore(work / "job.sqlite").translations(), style, source, lang),
                                lang)
    suffix = "" if style == "original" else f".{style}"
    unplaced: dict[str, str] = {}
    if book.scanned:  # typeset anew, as Ratica does with scans
        write_pdf(book, translations, work / f"pages.{lang}{suffix}.pdf", lang=lang)
    else:
        full = write_layout_pdf(book, translations, work / "full.pdf", unplaced)
        doc = pymupdf.open(full)
        doc.select(list(range(first - 1, last)))
        doc.save(work / f"pages.{lang}{suffix}.pdf", garbage=3, deflate=True)
        doc.close()
        full.unlink()
    write_epub(book, translations, work / f"pages.{lang}{suffix}.epub", lang=lang)
    store = JobStore(work / "job.sqlite")
    write_report(book, translations, store.statuses(), store.reasons(), work / f"review.{lang}{suffix}.html", lang,
                 pages=set(range(first, last + 1)), unplaced=unplaced)
    return {"unplaced": len(unplaced)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("targets", nargs="+", help="PDF:FIRST-LAST (1-based pages)")
    ap.add_argument("--label", required=True)
    ap.add_argument("--translate", action="store_true")
    ap.add_argument("--to", default="pt")
    ap.add_argument("--source", default="en")
    ap.add_argument("--out", default=str(Path(__file__).parent / "out" / "xadrez"))
    ap.add_argument("--write", action="store_true", help="with --translate: also write the pages as PDF and EPUB")
    ap.add_argument("--notation", default="original", choices=("original", "letters", "figurine"),
                    help="with --write: how the pieces of the moves are written")
    a = ap.parse_args()

    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {"label": a.label, "books": {}}
    for target in a.targets:
        pdf, first, last = parse_target(target)
        t0 = time.monotonic()
        full = extract(pdf)
        book = Book(source=full.source, title=full.title,
                    blocks=[b for b in full.blocks if first <= b.page <= last],
                    scanned_pages={p for p in full.scanned_pages if first <= p <= last})
        row = {"pages": f"{first}-{last}", "extract_seconds": round(time.monotonic() - t0, 1), **offline(book)}
        if a.translate:
            work = out_dir / a.label / re.sub(r"\W+", "_", pdf.stem[:40]).strip("_")
            row["online"] = online(book, work, a.to, a.source)
            if a.write:
                row["online"].update(write_output(book, work, first, last, a.to, a.notation, a.source))
        report["books"][pdf.stem[:60]] = row
        print_row(pdf.stem[:45], row)
    path = out_dir / f"{a.label}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n-> {path}")


def print_row(name: str, r: dict):
    pct = lambda a, b: f"{100 * a / b:5.1f}%" if b else "   - "
    print(f"\n{name}  (p. {r['pages']}, {r['blocks']} blocos, extração {r['extract_seconds']}s)")
    print(f"  tipos: {r['kinds']}")
    print(f"  prosa perdida (bloco não traduzível com prosa): {r['prose_lost_blocks']} blocos, "
          f"{pct(r['prose_lost_words'], r['prose_words_total'])} das palavras")
    print(f"  notação protegida: {r['notation_protected']}/{r['notation_tokens']} "
          f"{pct(r['notation_protected'], r['notation_tokens'])}")
    if "online" in r:
        o = r["online"]
        print(f"  tradução: {o['translated']} traduzidos, {o['kept_source']} no original, {o['seconds']}s")
        print(f"  lances alterados nos traduzidos: {o['tokens_missing']}/{o['tokens_in_translated']} "
              f"{pct(o['tokens_missing'], o['tokens_in_translated'])}")
        if "unplaced" in o:
            print(f"  traduzidos que ficam no original na página: {o['unplaced']}")


if __name__ == "__main__":
    main()
