"""Measure how many evaluation and annotation signs the scanned-book path reads.

Digital pages stand in for scans: the pages of each book with the most signs are drawn at 300 dpi into a PDF
of pictures only, read by ``textocr.searchable`` (Tesseract and the glyph model), and both sides go through
``extract``. Signs are counted page by page as multisets: found, lost, and read where the page has none.

    uv run python bench/sinais.py --set ajuste --label base
    uv run python bench/sinais.py --set novos --label fase37

The sign pattern here is the ruler, independent of ``ratica.notation``. Results go to
bench/out/sinais/<label>.json; the drawn pages stay in bench/out/sinais/<label>/.
"""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

import pymupdf

from ratica import extract, textocr

LIBRARY = Path("C:/Python-Chess2/ChessVisionOFF_Puro/PDF Digitais")
# (short name, file, pages searched for signs, 0-based): the books the rules were tuned on …
TUNING = [
    ("Sakaev", "Konstantin Sakaev & Konstantin Landa - The Complete Manual of Positional Chess 2.0 2 (NIC 2017).pdf",
     (60, 110)),
    ("Caruana", "Fabiano Caruana - Caruana's Ruy Lopez (NIC 2021).pdf", (60, 110)),
    ("Kotronias", "Fight 1.d4 with the Tarrasch Defence Kotronias.pdf", (60, 110)),
    ("Marin", "Learn_from_the_Legends_2_Chess_Heroes_at_their_Best_Mihail_Marin.pdf", (60, 110)),
    ("Pavlovic", "Pavlovic - Strategic Play with 1.e4 (2024).pdf", (60, 110)),
    ("Lakdawala", "Lakdawala - Exploiting Weaknesses (2025).pdf", (60, 110)),
]
# … and books only measured once the rules were written.
NEW = [
    ("Ntirlis", "Nikolaos Ntirlis_Win with the English!.pdf", (60, 110)),
    ("Coffeehouse", "Christopher Bernard Gawain Jones - Coffeehouse Repertoire 1.e4 1 (Quality 2021).pdf", (60, 110)),
    ("Grivas", "Grivas Opening Laboratory - Volume 7 - Efstratios Grivas.pdf", (60, 110)),
    ("Stonewall", "Playing the Stonewall Dutch.pdf", (60, 110)),
    ("Catalan", "The Modernized Catalan 1.pdf", (60, 110)),
    ("Barlov", "Barlov_Dynamic_Play_in_the_World_Champions'_Masterpieces_2019.pdf", (60, 110)),
]
SETS = {"ajuste": TUNING, "novos": NEW, "todos": TUNING + NEW}
PER_BOOK = 4
DPI = 300

DASHES = str.maketrans({"–": "-", "−": "-", "—": "-", "Δ": "∆"})
EVAL = re.compile(r"\+/=|=/\+|\+/-|-/\+|\+-(?![-+])|-\+|[±∓⩲⩱∞□∆⇆⇄→↑⟳⨀⊙⌓○⯹]")
MARK = re.compile(r"(?<=[a-h1-8O0+#])(!!|\?\?|!\?|\?!|!|\?)(?![!?])")


def signs(text: str) -> Counter:
    t = text.translate(DASHES)
    found = Counter(m.group(0) for m in EVAL.finditer(t))
    found.update(m.group(1) for m in MARK.finditer(t))
    return found


def page_signs(pdf: Path) -> dict[int, Counter]:
    out: dict[int, Counter] = {}
    for b in extract.extract(pdf).blocks:
        if b.kind not in ("diagram", "image", "figure"):
            out.setdefault(b.page, Counter()).update(signs(b.text))
    return out


def measure(books, out: Path) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, file, (first, last) in books:
        src = pymupdf.open(LIBRARY / file)
        part = pymupdf.open()
        part.insert_pdf(src, from_page=first, to_page=min(last, len(src)) - 1)
        candidates = out / f"{name}_trecho.pdf"
        part.save(candidates)
        found = page_signs(candidates)
        best = sorted(sorted(found, key=lambda p: -sum(found[p].values()))[:PER_BOOK])
        digital, drawn = pymupdf.open(), pymupdf.open()
        for p in best:
            digital.insert_pdf(part, from_page=p - 1, to_page=p - 1)
            page = part[p - 1]
            new = drawn.new_page(width=page.rect.width, height=page.rect.height)
            new.insert_image(new.rect, pixmap=page.get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY))
        digital.save(out / f"{name}_digital.pdf")
        drawn.save(out / f"{name}_imagem.pdf")
        ref = page_signs(out / f"{name}_digital.pdf")
        read = textocr.searchable(out / f"{name}_imagem.pdf", source="en")
        ocr = page_signs(read) if read else {}
        for n, p in enumerate(best, start=1):
            r, o = ref.get(n, Counter()), ocr.get(n, Counter())
            rows.append({"livro": name, "pagina": first + p, "ref": dict(r), "ocr": dict(o),
                         "perdidos": dict(r - o), "inventados": dict(o - r)})
        print(name, "páginas", [first + p for p in best], flush=True)
    return rows


def table(rows: list[dict]) -> None:
    ref, ocr, hit = Counter(), Counter(), Counter()
    for r in rows:
        a, b = Counter(r["ref"]), Counter(r["ocr"])
        ref.update(a)
        ocr.update(b)
        hit.update(a & b)
    marks = {"!", "?", "!!", "??", "!?", "?!"}
    print(f"\n{'sinal':>6} {'ref':>5} {'certos':>6} {'lidos':>5} {'recall':>7} {'precisão':>8}")
    for s in sorted(ref | ocr, key=lambda s: (s in marks, -ref[s])):
        print(f"{s:>6} {ref[s]:>5} {hit[s]:>6} {ocr[s]:>5} {hit[s] / ref[s] if ref[s] else 0:>7.1%} "
              f"{hit[s] / ocr[s] if ocr[s] else 0:>8.1%}")
    for title, keep in (("avaliação", lambda s: s not in marks), ("marcas", lambda s: s in marks)):
        R = sum(v for s, v in ref.items() if keep(s))
        H = sum(v for s, v in hit.items() if keep(s))
        O = sum(v for s, v in ocr.items() if keep(s))
        print(f"{title:>10}: {H}/{R} = {H / R if R else 0:.1%} de recall; {O - H} lidos a mais")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", choices=sorted(SETS), default="ajuste")
    ap.add_argument("--label", required=True)
    args = ap.parse_args()
    out = Path(__file__).parent / "out" / "sinais"
    rows = measure(SETS[args.set], out / args.label)
    (out / f"{args.label}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    table(rows)


if __name__ == "__main__":
    main()
