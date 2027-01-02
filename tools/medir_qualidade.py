"""How close a translation comes to the reviewed one: a ruler for a change of prompt, glossary or model.

The reviewed pairs (``<book>.pt.corrigido.csv``) are the reference, and the pairs Ratica made (``<book>.pt.csv``,
beside them) tell what the review had to change. The sample is always the same for the same folders: the same
number of pairs from each book, chosen by the hash of the original, so two runs can be compared.

    uv run python tools/medir_qualidade.py FOLDER...                                    the pairs as they were made
    uv run python tools/medir_qualidade.py FOLDER... --server-url http://127.0.0.1:8080 translated again now

A change is tried before Ratica has it: ``--prompt FILE`` adds the file's text to the prompt, and ``--previous``
gives each block the one before it in its book. Another model is tried on a server that runs it. ``--out FILE``
writes the translations, to be read side by side.

It measures, by source language:

- ``chrF``: closeness to the reviewed text, 0 to 100;
- ``iguais``: translations equal to the reviewed one;
- ``erros``: of the words the review took out of the first translation, the share that is in this one (a
  translation as it was made has them all, by definition: the figure is for a new one);
- ``lances``: translations whose moves are those of the reviewed text.

A development tool: it only reads the pairs, and starts no server.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

from sacrebleu.metrics import CHRF

from ratica import engine
from ratica.contractions import contract
from ratica.notation import localise, tokens
from ratica.pairs import read_reviewed
from ratica.protect import book_players
from ratica.queue import _translate

REVIEWED, MADE = ".corrigido.csv", ".csv"
MIN_WORDS = 4  # a shorter pair is a label or a name: it says little of the translation
PREVIOUS_CHARS = 200
_WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")


class Pair(NamedTuple):
    source: str  # its language
    original: str
    made: str
    reviewed: str
    before: str  # the original of the block before it in its book, "" for the first
    book: tuple[str, ...]  # every original of its book


def _language(path: Path) -> str:
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return next((row["source_language"] for row in csv.DictReader(handle)), "")


def book_pairs(reviewed: Path) -> list[Pair]:
    """The pairs of a reviewed book that Ratica translated, those with some prose."""
    made = read_reviewed(reviewed.with_name(reviewed.name.removesuffix(REVIEWED) + MADE))
    language, right = _language(reviewed), read_reviewed(reviewed)
    book = tuple(right)
    return [Pair(language, original, made[original], right[original], before, book)
            for before, original in zip(("", *book), book)
            if original in made and len(_WORD.findall(original)) >= MIN_WORDS]


def _order(pair: Pair) -> str:
    return hashlib.sha1(pair.original.encode("utf-8")).hexdigest()


def sample(books: list[list[Pair]], size: int) -> list[Pair]:
    """``size`` pairs shared equally by the books, so each language weighs what its books do; no original twice."""
    ranked = sorted((place, _order(pair), pair) for book in books
                    for place, pair in enumerate(sorted(book, key=_order)))
    chosen = {pair.original: pair for *_, pair in reversed(ranked)}  # of a repeated original, its first place
    return list(reversed(chosen.values()))[:size]


def _words(text: str) -> Counter:
    return Counter(w.lower() for w in _WORD.findall(text))


def _moves(text: str) -> list[str]:
    return [text[a:b] for kind, a, b in tokens(text) if kind != "number"]


def score(pairs: list[Pair], translations: list[str]) -> dict[str, float]:
    """The measures of ``translations``, one for each of ``pairs``."""
    chrf = CHRF()
    taken_out = back = 0
    for pair, text in zip(pairs, translations, strict=True):
        wrong = _words(pair.made) - _words(pair.reviewed)
        taken_out += wrong.total()
        back += (wrong & (_words(text) - _words(pair.reviewed))).total()
    n = len(pairs)
    return {
        "pares": n,
        "chrF": sum(chrf.sentence_score(t, [p.reviewed]).score for p, t in zip(pairs, translations)) / n,
        "iguais": 100 * sum(t == p.reviewed for p, t in zip(pairs, translations)) / n,
        "erros": 100 * back / taken_out if taken_out else 0.0,
        "lances": 100 * sum(_moves(t) == _moves(p.reviewed) for p, t in zip(pairs, translations)) / n,
    }


_asking = threading.local()  # .before: the block before the one this thread translates


@contextlib.contextmanager
def _prompt_with(extra: str, previous: bool):
    """Ratica's requests with ``extra`` at the end of the prompt and, when ``previous``, the block before."""
    ask = engine._ask_model

    def ask_more(session, url, system, text, limit):
        before = getattr(_asking, "before", "") if previous else ""
        after = (f'The text comes right after this passage, given only to choose the right meaning, never to be '
                 f'translated: "{before[-PREVIOUS_CHARS:]}"') if before else ""
        return ask(session, url, " ".join(filter(None, (system, extra, after))), text, limit)

    engine._ask_model = ask_more
    try:
        yield
    finally:
        engine._ask_model = ask


def _as_a_pair(translation: str, source: str) -> str:
    """What the model gave, as the pairs have it: articles joined and moves in letters (``pairs.collect``)."""
    return " ".join(localise(contract(translation, "pt"), "letters", source, "pt").split())


def translate(pairs: list[Pair], url: str, slots: int, extra: str = "", previous: bool = False) -> list[str]:
    """The pairs' originals translated now, each block as Ratica translates it, with the moves in letters."""
    translators = {source: engine.make_translator(url, source, "pt") for source in {p.source for p in pairs}}

    players = {id(p.book): book_players(p.book) for p in {id(p.book): p for p in pairs}.values()}  # stay as they are

    def one(pair: Pair) -> str:
        _asking.before = pair.before
        return _as_a_pair(_translate(pair.original, translators[pair.source], players[id(pair.book)])[0], pair.source)

    with _prompt_with(" ".join(extra.split()), previous), ThreadPoolExecutor(slots) as pool:
        return list(pool.map(one, pairs))


def write_out(path: Path, pairs: list[Pair], translations: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["idioma", "original", "feito", "revisado", "medido"])
        writer.writerows((p.source, p.original, p.made, p.reviewed, t) for p, t in zip(pairs, translations))


def report(pairs: list[Pair], translations: list[str]) -> str:
    """The table of the measures: a line for each language and one for them all."""
    lines = [f"{'idioma':8}{'pares':>7}{'chrF':>8}{'iguais':>9}{'erros':>9}{'lances':>9}"]
    for source in [*sorted({p.source for p in pairs}), None]:
        chosen = [(p, t) for p, t in zip(pairs, translations) if source in (None, p.source)]
        s = score([p for p, _ in chosen], [t for _, t in chosen])
        lines.append(f"{source or 'todos':8}{s['pares']:7}{s['chrF']:8.1f}{s['iguais']:8.1f}%{s['erros']:8.1f}%"
                     f"{s['lances']:8.1f}%")
    return "\n".join(lines)


def _translated_now(pairs: list[Pair], a) -> list[str]:
    """``translate`` with the options ``a`` of the command line; tells its speed."""
    start = time.perf_counter()
    extra = a.prompt.read_text(encoding="utf-8") if a.prompt else ""
    translations = translate(pairs, a.server_url, a.slots, extra, a.previous)
    seconds = time.perf_counter() - start
    words = sum(len(p.original.split()) for p in pairs)
    print(f"{seconds:.0f} s, {words / seconds:.1f} palavras/s")
    return translations


def _arguments(argv) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compara traduções com os pares revisados (*.pt.corrigido.csv).")
    parser.add_argument("folders", nargs="+", type=Path, help="pastas com os pares revisados e os do Ratica")
    parser.add_argument("--pairs", type=int, default=800, help="tamanho da amostra (800)")
    parser.add_argument("--server-url", help="llama-server que traduz a amostra de novo; sem ele, mede os pares feitos")
    parser.add_argument("--slots", type=int, default=8, help="pedidos ao mesmo tempo (8)")
    parser.add_argument("--prompt", type=Path, help="arquivo com texto a mais para o prompt")
    parser.add_argument("--previous", action="store_true", help="dá a cada bloco o anterior como contexto")
    parser.add_argument("--out", type=Path, help="CSV onde gravar as traduções medidas")
    a = parser.parse_args(argv)
    if (a.prompt or a.previous) and not a.server_url:
        parser.error("--prompt e --previous só valem com --server-url")
    return a


def main(argv=None) -> int:
    a = _arguments(argv)
    files = [f for folder in a.folders for f in sorted(folder.glob(f"*{REVIEWED}"))]
    pairs = sample([book_pairs(f) for f in files if f.with_name(f.name.removesuffix(REVIEWED) + MADE).exists()],
                   a.pairs)
    if not pairs:
        print("Nenhum par revisado nessas pastas.", file=sys.stderr)
        return 1
    translations = _translated_now(pairs, a) if a.server_url else [p.made for p in pairs]
    print(report(pairs, translations))
    if a.out:
        write_out(a.out, pairs, translations)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
