import importlib.util
from pathlib import Path

import pytest

from ratica.pairs import write_csv

spec = importlib.util.spec_from_file_location(
    "medir_qualidade", Path(__file__).parents[1] / "tools" / "medir_qualidade.py")
medir = importlib.util.module_from_spec(spec)
spec.loader.exec_module(medir)


def _book(folder, name, rows, source="en"):
    """A book's pairs as Ratica made them and as the review left them: (original, made, reviewed)."""
    write_csv([(o, made) for o, made, _ in rows], folder / f"{name}.pt.csv", source, "pt")
    write_csv([(o, right) for o, _, right in rows], folder / f"{name}.pt.corrigido.csv", source, "pt")


@pytest.fixture
def books(tmp_path):
    _book(tmp_path, "a", [(f"White wins pawn number {n} here", f"As brancas ganha o peão {n}", f"As brancas ganham o peão {n}")
                          for n in range(30)])
    _book(tmp_path, "b", [("Black plays 12.Nf3 and is fine", "As pretas jogam 12.Cf3 e bem", "As pretas jogam 12.Cf3 e bem"),
                          ("Chapter 1", "Cap. 1", "Capítulo 1")])
    _book(tmp_path, "c", [(f"Las blancas ganan el peón {n}", "igual", "igual") for n in range(30)], source="es")
    return tmp_path


def _row(out, name):
    return next(line.split() for line in out.splitlines() if line.startswith(name))


def test_the_sample_is_shared_by_the_books_and_is_always_the_same(books):
    pairs = [medir.book_pairs(f) for f in sorted(books.glob("*.corrigido.csv"))]
    chosen = medir.sample(pairs, 10)
    assert sorted(sum(p in book for p in chosen) for book in pairs) == [1, 4, 5]
    assert "Black plays 12.Nf3 and is fine" in [p.original for p in chosen]  # the small book too
    assert medir.sample(pairs, 10) == chosen
    assert "Chapter 1" not in [p.original for p in medir.sample(pairs, 1000)]  # too short to say anything


def test_the_pairs_as_they_were_made_are_measured(books, capsys):
    assert medir.main([str(books), "--pairs", "1000"]) == 0
    out = capsys.readouterr().out
    assert _row(out, "es") == ["es", "30", "100.0", "100.0%", "0.0%", "100.0%"]
    language, pairs, chrf, equal, errors, moves = _row(out, "en")
    assert (pairs, equal, errors, moves) == ("31", "3.2%", "100.0%", "100.0%") and 50 < float(chrf) < 100
    assert _row(out, "todos")[1] == "61"


def test_a_new_translation_is_measured_against_the_review(books, capsys, fake_llama):
    url, seen = fake_llama
    assert medir.main([str(books), "--pairs", "4", "--server-url", url, "--slots", "1"]) == 0
    assert len(seen) >= 4
    assert _row(capsys.readouterr().out, "todos")[3:5] == ["0.0%", "0.0%"]  # none equal, no old error back


def test_a_change_of_prompt_is_tried_without_changing_ratica(books, tmp_path, capsys, fake_llama):
    url, seen = fake_llama
    extra = tmp_path / "extra.txt"
    extra.write_text("White is plural:\nas brancas.\n", encoding="utf-8")
    before = medir.engine._ask_model
    assert medir.main([str(books), "--pairs", "61", "--server-url", url, "--slots", "4", "--prompt", str(extra),
                       "--previous"]) == 0
    assert medir.engine._ask_model is before
    asked = {body["messages"][1]["content"]: body["messages"][0]["content"] for _, body in seen}
    assert all("White is plural: as brancas." in system for system in asked.values())
    assert 'pawn number 6 here"' in asked["White wins pawn number 7 here"]  # the block before it in its book
    assert "comes right after" not in asked["White wins pawn number 0 here"]  # the first of its book


def test_a_new_translation_is_written_as_the_pairs_are(books, monkeypatch):
    """The model keeps the moves as the book prints them: Ratica changes their letters after it, and joins the articles."""
    monkeypatch.setattr(medir, "_translate", lambda text, *_: ("o plano de as brancas é 12.Ab5", "done", ""))
    pair = medir.Pair("es", "el plan de las blancas es 12.Ab5", "", "", "", ())
    assert medir.translate([pair], "http://127.0.0.1:1", 1) == ["o plano das brancas é 12.Bb5"]


def test_the_translations_are_written_to_be_read(books, tmp_path, capsys):
    out = tmp_path / "out.csv"
    assert medir.main([str(books), "--pairs", "61", "--out", str(out)]) == 0
    rows = out.read_text(encoding="utf-8-sig").splitlines()
    assert rows[0] == "idioma,original,feito,revisado,medido" and len(rows) == 62


def test_the_speed_of_a_new_translation_is_told(books, capsys, fake_llama):
    assert medir.main([str(books), "--pairs", "4", "--server-url", fake_llama[0]]) == 0
    assert "palavras/s" in capsys.readouterr().out


def test_folders_without_reviewed_pairs_say_so(tmp_path, capsys):
    assert medir.main([str(tmp_path)]) == 1
    assert "Nenhum par revisado" in capsys.readouterr().err
