"""Bold, italic and colour in the middle of a text, from the book to the translation."""
import pymupdf

from ratica import service, styles
from ratica.docmodel import Block, Part
from ratica.engine import make_finder
from ratica.extract import extract
from ratica.htmltext import in_book_style, text_html
from ratica.layout import write_layout_pdf
from ratica.queue import JobStore, translate_book
from ratica.render import write_epub
from ratica.styles import Run

SOURCE = "He wrote the book Think Like a Grandmaster and played 24.Rxe6! with a bold idea in mind."
OUT = "Ele escreveu o livro Pense como um Grande Mestre e jogou 24.Rxe6! com uma ideia ousada em mente."


def styled_book(path):
    """One paragraph: a title in italic, a move in bold and two words in blue."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_htmlbox(pymupdf.Rect(72, 72, 400, 200),
                        "He wrote the book <i>Think Like a Grandmaster</i> and played <b>24.Rxe6!</b> with a "
                        '<span style="color:#0000ff">bold idea</span> in mind.', css="* {font-family: serif}")
    doc.save(path)
    return extract(path)


def looks(page):
    """{text: (bold, italic, colour)} of the spans of a page."""
    return {s["text"].strip(): (bool(s["flags"] & 16), bool(s["flags"] & 2), s["color"])
            for b in page.get_text("dict")["blocks"] for l in b.get("lines", ()) for s in l["spans"]}


def pieces(text, runs):
    return [(text[r.start:r.end], *r.look) for r in runs]


def translator(found):
    def translate(text):
        return OUT.replace("24.Rxe6!", "<keep>24.Rxe6!</keep>")
    asked = []

    def find(text, translation, phrase):
        asked.append(phrase)
        return found.get(phrase, "")
    translate.find, translate.asked = find, asked
    return translate


FOUND = {"Think Like a Grandmaster": "Pense como um Grande Mestre", "bold idea": "ideia ousada"}


def test_the_styled_phrases_of_a_text_are_read(tmp_path):
    block = styled_book(tmp_path / "b.pdf").blocks[0]
    assert block.text == SOURCE
    assert pieces(block.text, block.runs) == [("Think Like a Grandmaster", None, True, None),
                                              ("24.Rxe6!", True, None, None), ("bold idea", None, None, 0xFF)]


def test_the_phrases_keep_their_style_in_the_page_and_in_the_epub(tmp_path):
    book, store = styled_book(tmp_path / "b.pdf"), JobStore(tmp_path / "j.sqlite")
    translate = translator(FOUND)
    assert translate_book(book, store, translate)
    assert translate.asked == ["Think Like a Grandmaster", "bold idea"]  # the move came back as it was
    out = store.translations()
    runs = styles.of_book(book, out, out, store.phrases())
    page = pymupdf.open(write_layout_pdf(book, out, tmp_path / "o.pdf", runs=runs))[0]
    seen = looks(page)
    assert seen["24.Rxe6!"] == (True, False, 0)
    assert any(t.startswith("Pense") and look == (False, True, 0) for t, look in seen.items())
    assert any(t.startswith("ideia") and look == (False, False, 0xFF) for t, look in seen.items())
    assert any(t.startswith("Ele escreveu") and look == (False, False, 0) for t, look in seen.items())
    epub = write_epub(book, out, tmp_path / "o.epub", "pt", runs=runs)
    import zipfile
    chapter = zipfile.ZipFile(epub).read("EPUB/chap_001.xhtml").decode()
    assert "<i>Pense como um Grande Mestre</i>" in chapter and "<b>24.Rxe6!</b>" in chapter


def test_a_phrase_is_looked_for_once(tmp_path):
    book, store = styled_book(tmp_path / "b.pdf"), JobStore(tmp_path / "j.sqlite")
    translate_book(book, store, translator({}))  # not found: saved as such
    again = translator(FOUND)
    translate_book(book, store, again)
    assert again.asked == [] and store.phrases_to_find(book) == []


def test_a_translation_corrected_by_the_reader_keeps_the_phrases_it_still_has(tmp_path):
    book, store = styled_book(tmp_path / "b.pdf"), JobStore(tmp_path / "j.sqlite")
    translate_book(book, store, translator(FOUND))
    store.correct(book.blocks[0].id, "Escreveu Pense como um Grande Mestre e jogou 24.Rxe6! com boa ideia.")
    out = store.translations()
    assert store.phrases_to_find(book) == []
    placed = styles.of_book(book, out, out, store.phrases())[book.blocks[0].id]
    assert [p[0] for p in pieces(out[book.blocks[0].id], placed)] == ["Pense como um Grande Mestre", "24.Rxe6!"]


def test_a_pause_leaves_the_phrases_for_later(tmp_path):
    book, store = styled_book(tmp_path / "b.pdf"), JobStore(tmp_path / "j.sqlite")
    calls = iter([False])
    assert not translate_book(book, store, translator(FOUND), should_stop=lambda: next(calls, True))
    assert len(store.phrases_to_find(book)) == 2


def test_the_moves_are_followed_into_the_letters_of_the_language(tmp_path, monkeypatch):
    book, store = styled_book(tmp_path / "b.pdf"), JobStore(tmp_path / "j.sqlite")
    translate_book(book, store, translator(FOUND))
    result = {}
    service._write_outputs(book, store, result, tmp_path / "b.pt", "en", "pt", "letters", False, None)
    assert looks(pymupdf.open(result["pdf"])[0])["24.Txe6!"][0]


def test_runs_are_carried_into_a_text_written_another_way():
    before, after = "lance de as brancas com Nf3 e fim", "lance das brancas com Cf3 e fim"
    runs = [Run(9, 19, italic=True), Run(24, 27, bold=True)]
    assert pieces(before, runs)[0][0] == "as brancas"
    assert [p[0] for p in pieces(after, styles.carried(runs, before, after))] == ["das brancas", "Cf3"]


def test_the_answer_of_the_model_counts_only_when_the_translation_has_it():
    out = "Exercício 5: as brancas jogam e ganham. Tempo para pensar: 3 minutos."
    assert styles.in_translation("White", "“As brancas”.", out) == "as brancas"
    assert styles.in_translation("White", "os brancos", out) == ""
    assert styles.in_translation("TASK 3", "Tempo para pensar", out) == ""  # another number, or none
    assert styles.in_translation("play", out, out) == ""  # the whole text


def test_the_finder_asks_for_the_words_of_the_translation():
    asked = []

    def ask(system, text, limit):
        asked.append((system, text))
        return "“ideia ousada”"
    assert make_finder(ask, "en", "pt")(SOURCE, OUT, "bold idea") == "ideia ousada"
    assert "bold idea" in asked[0][1] and OUT in asked[0][1]


def test_each_of_two_equal_phrases_is_found_in_its_place():
    text = "Karpov beat Smith, and later Karpov lost to Jones in the last round of all."
    block = Block("b", "paragraph", text, 1, parts=[Part(1, (0, 0, 9, 9))], runs=[Run(29, 35, bold=True)])
    out = "Karpov venceu Smith, e depois Karpov perdeu para Jones na última rodada de todas."
    assert [r.start for r in styles.placed(block, out, {})] == [30]


def test_a_word_in_small_letters_is_asked_for_even_when_the_translation_has_it():
    block = Block("b", "paragraph", "Such a come back.", 1, runs=[Run(7, 11, italic=True)])
    assert styles.phrases_to_ask(block, "Ele come tudo.") == ["come"]


def test_pieces_that_do_not_match_the_text_give_no_runs():
    part = Part(1, (0, 0, 9, 9), pieces=[("Other words ", False, False, 0), ("here", True, False, 0)])
    assert styles.runs_of(Block("b", "paragraph", "A text read otherwise", 1, parts=[part])) == []


def test_a_figurine_has_the_style_of_its_move():
    part = Part(1, (0, 0, 9, 9), pieces=[("After 24.", False, False, 0), ("♖", False, False, 0),
                                         ("xe6!", True, False, 0), (" he won", False, False, 0)])
    block = Block("b", "paragraph", "After 24.♖xe6! he won", 1, parts=[part])
    part.pieces[0:1] = [("After ", False, False, 0), ("24.", True, False, 0)]
    assert pieces(block.text, styles.runs_of(block)) == [("24.♖xe6!", True, None, None)]


def test_the_runs_of_a_text_are_cut_between_its_boxes():
    text = "one two  three four"
    runs = [Run(4, 14, bold=True)]
    first, at = styles.of_piece(runs, text, "one two", 0)
    second, _ = styles.of_piece(runs, text, "three four", at)
    assert (first, second) == ([Run(4, 7, bold=True)], [Run(0, 5, bold=True)])


def test_a_style_goes_inside_the_move_and_escapes_the_text():
    html = text_html("A & 24.Rxe6! <", runs=[Run(0, 12, bold=True)], style=in_book_style)
    assert html == '<b>A &amp; </b><span class="mv"><b>24.Rxe6!</b></span> &lt;'


def runs_from(*pieces):
    """The runs of a text read in ``pieces`` of (text, bold), in a part that is not bold."""
    text = "".join(t for t, _ in pieces)
    part = Part(1, (0, 0, 100, 20), 10.0, pieces=[(t, bold, False, 0) for t, bold in pieces])
    return [text[r.start:r.end] for r in styles.runs_of(Block("b", "paragraph", text, 1, parts=[part]))]


def test_a_figurine_is_bold_as_the_move_it_opens():
    """A figurine font has no bold of its own."""
    assert runs_from(("He played ", False), ("♖", False), ("xe6!", True), (" at once", False)) == ["♖xe6!"]
    assert runs_from(("He played ", False), ("xe6", True), (" ♖ ", False), ("and won", False)) == ["xe6"]


def test_signs_are_bold_only_between_words_that_are():
    assert runs_from(("one", True), (", ", False), ("two", True), (" three", False)) == ["one, two"]
    assert runs_from(("one", True), (", ", False), ("two", False)) == ["one"]
    assert runs_from(("one ", False), ("(", False), ("two", True), (" three", False)) == ["two"]


def test_a_piece_past_the_end_of_the_text_ends_there():
    assert styles.of_piece([Run(0, 3, bold=True)], "one", "one ", 0)[0] == [Run(0, 3, bold=True)]
