import csv

import pytest

from ratica import pairs, service
from ratica.docmodel import Block, Book, Part


def _block(n, kind, text):
    return Block(f"b{n}", kind, text, 1, parts=[Part(1, (72, 100, 400, 120))])


def test_pairs_keep_what_the_model_translated_once_each():
    book = Book("b.pdf", "Book", [_block(1, "paragraph", "White  to\nmove."), _block(2, "notation", "1.e4 e5"),
                                  _block(3, "paragraph", "Black resigned."), _block(4, "paragraph", "1-0"),
                                  _block(5, "paragraph", "White to move.")])
    translations = {"b1": "As brancas jogam.", "b2": "1.e4 e5", "b3": "As pretas abandonaram.", "b4": "1-0",
                    "b5": "Jogam as brancas."}
    assert pairs.collect(book, translations) == [("White to move.", "As brancas jogam."),
                                                 ("Black resigned.", "As pretas abandonaram.")]


def test_the_csv_is_the_one_the_pgn_tradutor_pro_imports(tmp_path):
    path = pairs.write_csv([("Black resigned.", "As pretas abandonaram, \"enfim\".")], tmp_path / "b.pt.csv",
                           "en", "pt")
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")  # UTF-8 with a BOM, as that program writes
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows == [{"original_comment": "Black resigned.", "translated_comment": "As pretas abandonaram, \"enfim\".",
                     "source_language": "en", "target_language": "pt", "verified": "0"}]


def test_every_translated_book_leaves_its_pairs_beside_the_pdf(book_pdf, monkeypatch):
    def fake_translator(url, source, target):
        def translate(text, context=None):
            return "[pt] " + text
        translate.target = target
        return translate

    monkeypatch.setattr(service, "make_translator", fake_translator)
    result = service.translate_pdf(book_pdf, "pt", server_url="http://x", ocr=False)
    assert result["finished"] and result["pairs"] == book_pdf.parent / "book.pt.csv"
    with open(result["pairs"], encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows and all(r["translated_comment"] == "[pt] " + r["original_comment"] for r in rows)
    assert {(r["source_language"], r["target_language"], r["verified"]) for r in rows} == {("en", "pt", "0")}
    assert any(r["original_comment"].startswith("Chapter 1") for r in rows)


def test_the_moves_are_in_letters_as_the_pgn_tradutor_pro_writes_them():
    # The original in its own letters, the translation in the target's (that program's rule P3).
    book = Book("b.pdf", "Book", [_block(1, "paragraph", "After 14.♘f3 ♕xd4+ the rook goes to d1.")])
    assert pairs.collect(book, {"b1": "Depois de 14.♘f3 ♕xd4+ a torre vai para d1."}, "en", "pt") == [
        ("After 14.Nf3 Qxd4+ the rook goes to d1.", "Depois de 14.Cf3 Dxd4+ a torre vai para d1.")]
    letters = Book("b.pdf", "Book", [_block(1, "paragraph", "14.Nf3 Rd1 is strong.")])
    assert pairs.collect(letters, {"b1": "14.Nf3 Rd1 é forte."}, "en", "pt") == [
        ("14.Nf3 Rd1 is strong.", "14.Cf3 Td1 é forte.")]


def test_a_line_of_moves_alone_is_not_a_pair():
    # The model returns it unchanged; only the piece letters would make the two sides differ.
    book = Book("b.pdf", "Book", [_block(1, "paragraph", "46.hxg5† Kxg5 47.Na7 Rc4")])
    assert pairs.collect(book, {"b1": "46.hxg5† Kxg5 47.Na7 Rc4"}, "en", "pt") == []


@pytest.mark.parametrize("encoding, delimiter", [("utf-8-sig", ","), ("cp1252", ";"), ("utf-8", ";"),
                                                 ("utf-16", "\t")])
def test_a_review_saved_by_a_spreadsheet_is_read(tmp_path, encoding, delimiter):
    """Excel in Brazil writes ";" between the columns, and may drop the empty cells at the end of a row."""
    path = tmp_path / "review.csv"
    with open(path, "w", encoding=encoding, newline="") as f:
        writer = csv.writer(f, delimiter=delimiter)
        writer.writerows([pairs.CSV_HEADERS, ["Black resigned; White, too.", "As pretas\nabandonaram; é."],
                          ["Left out."]])
    assert pairs.read_reviewed(path) == {"Black resigned; White, too.": "As pretas abandonaram; é."}
