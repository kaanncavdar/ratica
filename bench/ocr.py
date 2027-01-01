"""Measure what the scanned-book path reads: moves, numbered moves, evaluation signs, marks and words.

Pages of digital books stand in for scans: each is drawn at 300 dpi into a PDF of pictures only, clean or spoiled as a
poor scan is, read by ``textocr.searchable``, and both sides go through ``extract``, so what is measured is what the
reader gets. Two picks of pages: the densest in signs (those of ``bench/sinais.py``) and some drawn by lot.

    uv run python bench/ocr.py draw
    uv run python bench/ocr.py read --label base --state spoiled
    uv run python bench/ocr.py table --label p2 --against base

    uv run python bench/ocr.py strays --label p2      figurines read in books printed with letters (there are none)
    uv run python bench/ocr.py sheets                 the pages of real scans to transcribe by hand, drawn by lot
    uv run python bench/ocr.py gold --label p2        real scans against the pages transcribed
    uv run python bench/ocr.py draw|read|gold --final the last test: books and pages no rule was written on

Items are counted page by page as multisets: of the reference, found, and read where the page has none (so one
misread move counts as one lost and one too many). A piece's letter and its figurine count as the same. Results go to
bench/out/ocr/<label>/, the drawn pages to bench/out/ocr/pages/. The hand transcriptions are text of books: they stay in
bench/data/local/, out of git (``gold`` says how they are written).
"""
import argparse
import json
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
import pymupdf

sys.path.insert(0, str(Path(__file__).parent))
import sinais  # noqa: E402

from ratica import extract, glyph_ocr, notation, textocr  # noqa: E402

OUT = Path(__file__).parent / "out" / "ocr"
GOLD = Path(__file__).parent / "data" / "local" / "ocr"
SCANS = Path("C:/Python-Chess2/ChessVisionOFF_Puro/PDF")
DPI = 300
STATES = ("clean", "spoiled")
PICKS = ("dense", "lot")
PER_BOOK = 4
SEED = 20261231
BOOKS = {name: (file, pages) for name, file, pages in sinais.SETS["todos"]}
# Books no rule was written on, read once, for the last test (part of the file's name, language).
FINAL_BOOKS = {
    "CemFinais": ("100 Finais  Que Voce", "pt"), "Important": ("300_Most_Important_Chess_Positions", "en"),
    "Construa": ("Construa Seu Xadrez 1", "pt"), "ExtraPawn": ("Converting An Extra Pawn", "en"),
    "NoEstudies": ("No estudies aperturas", "es"), "LondonFiles": ("The_London_Files", "en"),
    "Najdorf": ("The Najdorf Bg5 Revisited. Volume 1", "en"),
}
FINAL_SPAN = (60, 110)
# Books printed with letters, in descriptive or in Cyrillic notation (part of the file's name, Tesseract's language).
LETTER_BOOKS = {
    "Brinckmann": "deu", "Gunderam": "deu", "Gutmayer": "deu", "Estrin": "deu", "1937 Kemeri": "deu",
    "Kasparian": "eng", "Kmoch": "nld", "Neumann": "fra", "Pachman L. Modern": "eng", "Болеславский": "rus",
}
# Real scans printed with figurines, to be transcribed by hand (part of the file's name, language).
GOLD_BOOKS = {
    "Aagaard": ("A Matter of Endgame Technique", "en"), "Yusupov4": ("metodo_Yusupov_4", "es"),
    "Vishy": ("Vishy_Anand", "en"), "Gallagher": ("GALLAGHER", "en"), "FloresRios": ("Flores Rios", "en"),
    "SecretsTraining": ("Secrets of Chess Training School", "en"), "Karpov1": ("Combinations -World Champions-1", "en"),
    "Burgess": ("Burgess G", "en"),
}
PER_GOLD = 3

FIGURES = str.maketrans({**dict(zip("♔♕♖♗♘", "KQRBN")), **dict(zip("♚♛♜♝♞", "KQRBN")), "×": "x", "–": "-", "−": "-",
                         "—": "-", "Δ": "∆", "△": "∆", "ﬁ": "fi", "ﬂ": "fl", "’": "'", "✝": "†"})
PIECE = "[KQRBN]"
MOVE = re.compile(rf"(?:(?<![A-Za-z0-9]){PIECE}?[a-h][1-8][-x:][a-h][1-8]|{PIECE}[a-h]?[1-8]?[x:]?[a-h][1-8]"
                  rf"|(?<![A-Za-z0-9])(?:[a-h][x:])?[a-h][1-8]"
                  rf"(?:=?[QRBN])?(?![0-9a-z])|[0O]-[0O](?:-[0O])?)")
NUMBERED = re.compile(rf"(?<!\d)(\d{{1,3}})\s?(\.\s?\.\s?\.|…|\.)\s?({MOVE.pattern})")
WORD = re.compile(r"(?<![\w])[^\W\d_]{4,}(?![\w])")


def pieces_in_english(text: str, lang: str) -> str:
    """``text`` with the moves' pieces in English letters, from the book's own."""
    return text if lang == "en" else notation.localise(text, "letters", lang, "en")


def items(text: str, lang: str = "en") -> dict[str, Counter]:
    """What ``text`` holds of each kind."""
    t = pieces_in_english(text, lang).translate(FIGURES)
    return {"move": Counter(m.group().replace("0", "O").replace(":", "x") for m in MOVE.finditer(t)),
            "numbered": Counter((m[1], len(m[2]) > 1 or m[2] == "…", m[3].replace("0", "O").replace(":", "x"))
                                for m in NUMBERED.finditer(t)),
            "colon": Counter(m.group() for m in re.finditer(rf"{PIECE}?[a-h]?:[a-h][1-8]", t)),
            "sign": Counter(m.group() for m in sinais.EVAL.finditer(t)),
            "mark": Counter(m.group(1) for m in sinais.MARK.finditer(t)),
            "word": Counter(w.lower() for w in WORD.findall(text.translate(FIGURES)))}


def compare(reference: str, read: str, lang: str = "en") -> dict[str, list[int]]:
    """Of each kind: how many the page has, how many of them were read, how many were read that it does not have."""
    a, b = items(reference, lang), items(read, lang)
    return {k: [a[k].total(), (a[k] & b[k]).total(), (b[k] - a[k]).total()] for k in a}


def spoiled(gray: np.ndarray, rng) -> np.ndarray:
    """The page as a poor scan shows it: 180 dpi, blurred, faded, with noise, drawn at 300 dpi again."""
    h, w = gray.shape
    small = glyph_ocr._bilinear(gray, int(h * .6), int(w * .6))
    p = np.pad(small, 1, mode="edge")
    small = (p[1:-1, 1:-1] * 4 + p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:]) / 8
    small = np.clip(small * 0.82 + 30 + rng.normal(0, 14, small.shape), 0, 255)
    return np.clip(glyph_ocr._bilinear(small, h, w), 0, 255).astype(np.uint8)


def page_texts(pdf: Path) -> dict[int, str]:
    out: dict[int, list[str]] = {}
    for b in extract.extract(pdf).blocks:
        if b.kind not in ("diagram", "image", "figure"):
            out.setdefault(b.page, []).append(b.text)
    return {page: "\n".join(texts) for page, texts in out.items()}


def dense_pages(src, span: tuple[int, int], tmp: Path) -> list[int]:
    """The pages (0-based) ``bench/sinais.py`` measures: of ``span``, the ones with the most signs."""
    part = pymupdf.open()
    part.insert_pdf(src, from_page=span[0], to_page=min(span[1], len(src)) - 1)
    part.save(tmp)
    found = sinais.page_signs(tmp)
    tmp.unlink()
    return sorted(span[0] + p - 1 for p in sorted(found, key=lambda p: -sum(found[p].values()))[:PER_BOOK])


def drawn_by_lot(src, name: str, without: list[int]) -> list[int]:
    """Pages with moves from the middle of the book, by lot, the same each time."""
    pages = [i for i in range(len(src) // 10, 9 * len(src) // 10) if i not in without]
    random.Random(f"{SEED}{name}").shuffle(pages)
    return sorted([i for i in pages[:80] if len(MOVE.findall(src[i].get_text().translate(FIGURES))) >= 5][:PER_BOOK])


def draw(name: str) -> None:
    """The digital pages of a book and the same as pictures, clean and spoiled."""
    if name in FINAL_BOOKS:
        file, span = next(f.name for f in sinais.LIBRARY.glob("*.pdf") if FINAL_BOOKS[name][0] in f.name), FINAL_SPAN
    else:
        file, span = BOOKS[name]
    folder = OUT / "pages"
    folder.mkdir(parents=True, exist_ok=True)
    src = pymupdf.open(sinais.LIBRARY / file)
    dense = dense_pages(src, span, folder / f"{name}.tmp.pdf")
    for pick, pages in (("dense", dense), ("lot", drawn_by_lot(src, name, dense))):
        digital, rng = pymupdf.open(), np.random.default_rng(7)
        drawn = {state: pymupdf.open() for state in STATES}
        for i in pages:
            digital.insert_pdf(src, from_page=i, to_page=i)
            pix = src[i].get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY)
            gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
            bad = spoiled(gray, rng)
            pictures = {"clean": pix, "spoiled": pymupdf.Pixmap(pymupdf.csGRAY, pix.width, pix.height, bad.tobytes(),
                                                                False)}
            for state, doc in drawn.items():
                page = doc.new_page(width=src[i].rect.width, height=src[i].rect.height)
                page.insert_image(page.rect, pixmap=pictures[state])
        digital.save(folder / f"{name}_{pick}_digital.pdf", garbage=3)
        for state, doc in drawn.items():
            doc.save(folder / f"{name}_{pick}_{state}.pdf", garbage=3)
        print(name, pick, [i + 1 for i in pages], flush=True)


def _copies_in(folder: Path) -> None:
    """The copies with their text go to ``folder``, not to the reader's own data."""
    textocr.cache_path = lambda pdf: folder / "copies" / Path(pdf).stem / Path(pdf).name


def read(name: str, pick: str, state: str, label: str) -> None:
    folder = OUT / label
    folder.mkdir(parents=True, exist_ok=True)
    _copies_in(folder)
    pages, t0 = OUT / "pages", time.monotonic()
    lang = FINAL_BOOKS.get(name, ("", "en"))[1]
    copy = textocr.searchable(pages / f"{name}_{pick}_{state}.pdf", lang)
    seconds = time.monotonic() - t0
    want, got = page_texts(pages / f"{name}_{pick}_digital.pdf"), page_texts(copy)
    rows = [{"book": name, "page": p, "counts": compare(want[p], got.get(p, ""), lang), "got": got.get(p, "")}
            for p in sorted(want)]
    (folder / f"{name}_{pick}_{state}.json").write_text(
        json.dumps({"seconds": seconds / len(rows), "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(name, pick, state, f"{seconds / len(rows):.1f} s a page", flush=True)


def by_book(label: str, pick: str, state: str) -> dict[str, dict[str, list[int]]]:
    out = {}
    for f in sorted((OUT / label).glob(f"*_{pick}_{state}.json")):
        sums: dict[str, list[int]] = {}
        for row in json.loads(f.read_text(encoding="utf-8"))["rows"]:
            for kind, c in row["counts"].items():
                sums[kind] = [a + b for a, b in zip(sums.get(kind, [0, 0, 0]), c)]
        out[f.name.split("_")[0]] = sums
    return out


def interval(pairs: list[tuple[int, int]], rounds: int = 5000) -> tuple[float, float]:
    """The 95% interval of sum(gain) / sum(total) over books drawn with repetition."""
    rng = random.Random(1)
    shares = sorted(sum(g for g, _ in s) / max(1, sum(t for _, t in s))
                    for s in ([rng.choice(pairs) for _ in pairs] for _ in range(rounds)))
    return shares[int(.025 * rounds)], shares[int(.975 * rounds)]


def table(label: str, against: str | None) -> None:
    for pick in PICKS:
        for state in STATES:
            now = by_book(label, pick, state)
            if not now:
                continue
            old = by_book(against, pick, state) if against else {}
            books = [b for b in now if not against or b in old]
            print(f"\n{pick}, {state}: {len(books)} books")
            for kind in next(iter(now.values())):
                total, hit, extra = (sum(now[b][kind][j] for b in books) for j in range(3))
                line = f"  {kind:9} {hit:5}/{total:<5} {hit / total if total else 0:7.2%}  too many {extra:4}"
                if against and total:
                    gains = [(now[b][kind][1] - old[b][kind][1], now[b][kind][0]) for b in books]
                    low, high = interval(gains)
                    worst = min(zip((g for g, _ in gains), books))
                    line += (f"   {sum(g for g, _ in gains):+4} ({low:+.2%} to {high:+.2%}), too many "
                             f"{extra - sum(old[b][kind][2] for b in books):+}, worst book {worst[1]} {worst[0]:+}")
                print(line)


def strays(part: str, label: str, pages: int) -> None:
    """Figurines read in a book that has none: each is an error, and no transcription is needed to see it."""
    folder = OUT / label
    _copies_in(folder)
    folder.mkdir(parents=True, exist_ok=True)
    src = pymupdf.open(next(f for f in SCANS.glob("*.pdf") if part in f.name))
    lang, drawn, kept = LETTER_BOOKS[part], pymupdf.open(), []
    some = list(range(len(src) // 10, 9 * len(src) // 10))
    random.Random(f"{SEED}{part}").shuffle(some)
    for i in sorted(some[:pages]):
        page = drawn.new_page(width=src[i].rect.width, height=src[i].rect.height)
        page.insert_image(page.rect, pixmap=src[i].get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY))
        kept.append(i)
    name = re.sub(r"\W+", "_", part)
    pdf = folder / f"{name}_letters.pdf"
    drawn.save(pdf)
    code = next(c for c, t in textocr.TESSERACT_LANGS.items() if t == lang)
    with pymupdf.open(textocr.searchable(pdf, code)) as doc:
        texts = [page.get_text() for page in doc]
        family = (textocr.reading(doc) or {}).get("familia")
    found = [(kept[n] + 1, w) for n, t in enumerate(texts) for w in t.split() if any(c in notation.FIGURINES for c in w)]
    (folder / f"{name}_strays.json").write_text(json.dumps(
        {"family": family, "strays": found, "texts": texts}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{part}: {len(found)} figurines in {len(kept)} pages (family {family})", found[:8], flush=True)


def sheets() -> None:
    """The pages of ``GOLD_BOOKS`` to be transcribed, by lot: each as a picture, and a file per book to write in. One of
    a book's pages is sealed: it is transcribed too, and read only for the last test. A file there already stays."""
    GOLD.mkdir(parents=True, exist_ok=True)
    for name, (part, lang) in GOLD_BOOKS.items():
        src = pymupdf.open(next(f for f in SCANS.glob("*.pdf") if part in f.name))
        rng, pages = random.Random(f"{SEED}{name}"), list(range(len(src) // 10, 9 * len(src) // 10))
        rng.shuffle(pages)
        unread = not any(src[i].get_text().strip() for i in pages[:20])  # no text to tell the pages with moves by
        some = [i + 1 for i in pages[:200]
                if unread or len(re.findall("[a-h][1-8]", src[i].get_text())) >= 15][:PER_GOLD]
        told = GOLD / f"{name}.json"
        if not told.exists():
            told.write_text(json.dumps({"pdf": part, "lang": lang, "sealed": [rng.choice(some)],
                                        "pages": {str(p): "" for p in sorted(some)}}, ensure_ascii=False, indent=1),
                            encoding="utf-8")
        for p in some:
            src[p - 1].get_pixmap(dpi=200).save(GOLD / f"{name}_p{p}.png")
        print(name, sorted(some), flush=True)


def gold(label: str, sealed: bool = False) -> None:
    """Real scans against bench/data/local/ocr/<name>.json: {"pdf": "<part of the file's name>", "lang": "en",
    "pages": {"<page, 1-based>": "<its moves, numbers and signs, in the page's order>"}, "sealed": [<pages kept for the
    last test>]}. Only the pages not sealed are read, or only those with ``sealed``: once, in the last test."""
    files = sorted(GOLD.glob("*.json"))
    if not files:
        print(f"no transcribed page in {GOLD}")
    folder = OUT / label
    _copies_in(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for f in files:
        told = json.loads(f.read_text(encoding="utf-8"))
        pages = [p for p, text in told["pages"].items() if text and (int(p) in told.get("sealed", [])) == sealed]
        if not pages:
            print(f"{f.stem}: not transcribed yet")
            continue
        src = pymupdf.open(next(p for p in SCANS.glob("*.pdf") if told["pdf"] in p.name))
        drawn = pymupdf.open()
        for p in pages:
            old = src[int(p) - 1]
            page = drawn.new_page(width=old.rect.width, height=old.rect.height)
            page.insert_image(page.rect, pixmap=old.get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY))
        pdf = folder / f"{f.stem}_gold.pdf"
        drawn.save(pdf)
        got, sums = page_texts(textocr.searchable(pdf, told["lang"])), {}
        for n, p in enumerate(pages, start=1):
            for kind, c in compare(told["pages"][p], got.get(n, ""), told["lang"]).items():
                sums[kind] = [a + b for a, b in zip(sums.get(kind, [0, 0, 0]), c)]
        print(f.stem, {k: f"{h}/{t}, too many {x}" for k, (t, h, x) in sums.items() if k != "word"}, flush=True)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=("draw", "read", "table", "strays", "sheets", "gold"))
    ap.add_argument("--label", default="base")
    ap.add_argument("--against")
    ap.add_argument("--books", nargs="+")
    ap.add_argument("--state", choices=STATES, nargs="+", default=list(STATES))
    ap.add_argument("--pick", choices=PICKS, nargs="+", default=list(PICKS))
    ap.add_argument("--pages", type=int, default=10, help="strays: pages of each book")
    ap.add_argument("--final", action="store_true",
                    help="the books and the sealed pages kept for the last test, which are read once")
    a = ap.parse_args()
    if a.what == "table":
        table(a.label, a.against)
    elif a.what == "sheets":
        sheets()
    elif a.what == "gold":
        gold(a.label, a.final)
    elif a.what == "strays":
        for part in a.books or LETTER_BOOKS:
            strays(part, a.label, a.pages)
    else:
        for name in a.books or (FINAL_BOOKS if a.final else BOOKS):
            if a.what == "draw":
                draw(name)
            else:
                for pick in a.pick:
                    for state in a.state:
                        read(name, pick, state, a.label)


if __name__ == "__main__":
    main()
