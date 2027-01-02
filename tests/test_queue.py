import pytest

from ratica.docmodel import Block, Book
from ratica.queue import JobStore, _translate, translate_book


def make_book(*texts, kinds=None):
    kinds = kinds or ["paragraph"] * len(texts)
    return Book(source="x.pdf", title="x",
                blocks=[Block(id=f"b{i}", kind=k, text=t, page=1) for i, (t, k) in enumerate(zip(texts, kinds))])


def _translate_one(*args) -> tuple[str, str]:
    return _translate(*args)[:2]


class Recorder:
    """A stand-in translator: uppercases the text and remembers what it was asked."""

    def __init__(self, fail_after=None):
        self.calls = []
        self.fail_after = fail_after

    def __call__(self, text):
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            raise ConnectionError("engine stopped")
        self.calls.append(text)
        return text.upper()


def test_every_translatable_block_is_translated(tmp_path):
    book = make_book("one", "two")
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(book, store, Recorder())
    assert store.translations() == {"b0": "ONE", "b1": "TWO"}


def test_code_blocks_are_not_sent_and_stay_unchanged(tmp_path):
    book = make_book("intro", "x = 1", kinds=["paragraph", "code"])
    rec = Recorder()
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(book, store, rec)
    assert rec.calls == ["intro"]
    assert store.translations()["b1"] == "x = 1"


def test_identical_text_is_translated_once(tmp_path):
    book = make_book("same", "other", "same")
    rec = Recorder()
    translate_book(book, JobStore(tmp_path / "job.sqlite"), rec)
    assert sorted(rec.calls) == ["other", "same"]


def test_resumes_where_it_stopped(tmp_path):
    book = make_book("a", "b", "c", "d")
    db = tmp_path / "job.sqlite"
    with pytest.raises(ConnectionError):
        translate_book(book, JobStore(db), Recorder(fail_after=2))
    rec = Recorder()
    translate_book(book, JobStore(db), rec)
    assert sorted(rec.calls) == ["c", "d"]
    assert len(JobStore(db).translations()) == 4


def test_a_name_added_to_the_keep_list_translates_again_only_the_text_that_has_it(tmp_path):
    book = make_book("Tal won.", "The end.")
    db = tmp_path / "job.sqlite"
    translate_book(book, JobStore(db), Recorder())
    rec = Recorder()
    translate_book(book, JobStore(db), rec, keep_terms=["Tal"])
    assert rec.calls[0] == "<keep>Tal</keep> won."
    assert not any("end" in call for call in rec.calls)
    rec = Recorder()
    translate_book(book, JobStore(db), rec, keep_terms=["Tal"])
    assert rec.calls == []


def test_a_book_made_with_other_settings_is_translated_again(tmp_path):
    book = make_book("one", "two")
    db = tmp_path / "job.sqlite"
    translate_book(book, JobStore(db), Recorder(), made_with={"glossary": "1"})
    rec = Recorder()
    translate_book(book, JobStore(db), rec, made_with={"glossary": "2"})
    assert sorted(rec.calls) == ["one", "two"]
    rec = Recorder()
    translate_book(book, JobStore(db), rec, made_with={"glossary": "2", "model": ""})  # a model not known
    assert rec.calls == []


def test_a_job_saved_before_its_settings_were_recorded_is_not_translated_again(tmp_path):
    book = make_book("one", "two")
    db = tmp_path / "job.sqlite"
    translate_book(book, JobStore(db), Recorder())
    rec = Recorder()
    translate_book(book, JobStore(db), rec, made_with={"glossary": "1"})
    assert rec.calls == []


@pytest.mark.parametrize("src, out", [("He resigned with the words \u201cI lose.\u201d", "Ele abandonou com as palavras \u201cEu perco\u201d."),
                                      ("\u201cThat is all!\u201d", "\u201cIsso \u00e9 tudo\u201d!")])
def test_a_quotation_closed_before_its_full_stop_gets_no_second_closing_mark(tmp_path, src, out):
    """Portuguese puts the full stop after the closing quotation mark: the book's mark was added once more after
    it, as if it had been lost (40 paragraphs of 22 books ended in \u201d.\u201d)."""
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book(src), store, lambda text: out)
    assert store.translations() == {"b0": out}


def test_changed_block_text_is_translated_again(tmp_path):
    db = tmp_path / "job.sqlite"
    translate_book(make_book("old text"), JobStore(db), Recorder())
    rec = Recorder()
    store = JobStore(db)
    translate_book(make_book("new text"), store, rec)
    assert rec.calls == ["new text"]
    assert store.translations() == {"b0": "NEW TEXT"}


def test_shifted_blocks_reuse_earlier_translations(tmp_path):
    db = tmp_path / "job.sqlite"
    translate_book(make_book("alpha", "beta"), JobStore(db), Recorder())
    rec = Recorder()
    store = JobStore(db)
    translate_book(make_book("new first", "alpha", "beta"), store, rec)
    assert rec.calls == ["new first"]
    assert store.translations() == {"b0": "NEW FIRST", "b1": "ALPHA", "b2": "BETA"}


def test_parallel_slots_translate_everything(tmp_path):
    book = make_book(*[f"p{i}" for i in range(20)])
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(book, store, Recorder(), slots=4)
    assert store.translations() == {f"b{i}": f"P{i}" for i in range(20)}


def test_broken_protection_is_retried_then_falls_back_to_source(tmp_path):
    book = make_book("Call parse_config() now.")
    calls = []

    def breaks_code(text):
        calls.append(text)
        return "Şimdi yapılandırmayı_ayrıştır() çağır."

    store = JobStore(tmp_path / "job.sqlite")
    translate_book(book, store, breaks_code)
    assert len(calls) == 2
    assert store.translations()["b0"] == "Call parse_config() now."
    assert store.status("b0") == "kept_source"


def test_an_answer_instead_of_a_translation_is_rejected(tmp_path):
    book = make_book("Explain why Python is a good programming language.")
    calls = []

    def answers_the_question(text):
        calls.append(text)
        return "Python'un öğrenilmesi kolaydır. " * 20 + "**Sonuç:** Python harika."

    store = JobStore(tmp_path / "job.sqlite")
    translate_book(book, store, answers_the_question)
    assert calls == ["Explain why Python is a good programming language.",  # then in quotation marks
                     "“Explain why Python is a good programming language.”"]
    assert store.status("b0") == "kept_source"


def test_bold_markers_the_source_does_not_have_are_removed(tmp_path):
    book = make_book("Example input in bold.")
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(book, store, lambda t: "Örnek girdi **kalın** olarak.")
    assert store.status("b0") == "done"
    assert store.translations()["b0"] == "Örnek girdi kalın olarak."


def test_keep_tags_are_removed_from_the_saved_translation(tmp_path):
    book = make_book("Call parse_config() now.")
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(book, store, lambda t: t.replace("Call", "Çağır").replace(" now", " şimdi"))
    assert store.translations()["b0"] == "Çağır parse_config() şimdi."


def test_inline_code_found_in_the_pdf_is_protected(tmp_path):
    book = Book(source="x.pdf", title="x", blocks=[
        Block("b0", "paragraph", 'The statement print("Hi") greets.', 1, keep=['print("Hi")'])])
    rec = Recorder()
    translate_book(book, JobStore(tmp_path / "job.sqlite"), rec)
    assert rec.calls[0] == 'The statement <keep>print("Hi")</keep> greets.'


def test_stopping_leaves_the_rest_pending_and_resumes_later(tmp_path):
    book = make_book(*[f"p{i}" for i in range(10)])
    db = tmp_path / "job.sqlite"
    rec = Recorder()
    finished = translate_book(book, JobStore(db), rec, should_stop=lambda: len(rec.calls) >= 3)
    assert finished is False
    assert len(rec.calls) == 3
    rest = Recorder()
    assert translate_book(book, JobStore(db), rest) is True
    assert len(rest.calls) == 7


def test_progress_is_reported(tmp_path):
    seen = []
    translate_book(make_book("a", "b"), JobStore(tmp_path / "job.sqlite"), Recorder(),
                   on_progress=lambda done, total: seen.append((done, total)))
    assert seen[-1] == (2, 2)


def test_quotation_marks_around_the_source_are_kept():
    from ratica.queue import _clean
    assert _clean("“Simple ideas last.”", "Basit fikirler kalıcıdır.") == "“Basit fikirler kalıcıdır.”"
    assert _clean("“Hash Tables” is a short guide.", "“Hash Tabloları” kısa bir rehberdir.") == \
        "“Hash Tabloları” kısa bir rehberdir."
    assert _clean("Plain text.", "Düz metin.") == "Düz metin."


def test_a_lost_full_stop_or_brackets_around_the_source_are_put_back():
    from ratica.queue import _clean
    assert _clean("Tablas.", "Empate") == "Empate."
    assert _clean("¿Gana?", "Ganha") == "Ganha?"
    assert _clean("Tablas.", "Empate!") == "Empate!"  # the model's own sign stays
    assert _clean("Plain text.", "纯文本") == "纯文本"  # not a full stop of this script
    assert _clean("Gana...", "Ganha…") == "Ganha…"
    assert _clean("(rodeo)", "flanqueamento") == "(flanqueamento)"
    assert _clean("[see below]", "veja abaixo") == "[veja abaixo]"
    assert _clean("(a) and (b)", "a e b") == "a e b"  # two brackets, not one around the whole text
    assert _clean("(rodeo)", "(flanqueamento)") == "(flanqueamento)"


def test_brackets_that_hold_comments_come_back_where_they_were():
    """ZGZ: the model dropped the brackets of the comments, made them quotation marks or moved them."""
    seen = []

    def translate(text):
        seen.append(text)
        return "«" + text.replace("alfil", "bispo") + "»"  # a model that would lose the brackets
    src = ("25.Axc3 [el alfil controla los saltos de caballo y el peón de d3 puede ahora ser defendido.] "
           "[25.bxc3 Td8 ganaba directamente] 26.Cd5")
    out, status = _translate_one(src, translate, ())
    assert status == "done"
    assert out.count("[") == 2 and out.count("]") == 2
    assert out.startswith("25.Axc3 [«el bispo controla") and out.endswith("] 26.Cd5")
    assert all("[" not in s and "]" not in s for s in seen)
    # a paragraph that closes the comment opened in the one before
    out, _ = _translate_one("las blancas van mejorando las piezas para ocupar d5.] 24.hxg6!", translate, ())
    assert out.endswith(".»] 24.hxg6!")


def test_a_short_bracket_is_left_to_the_model():
    from ratica.queue import bracket_pieces
    assert bracket_pieces("He wrote it [sic] in the preface of his famous book.") is None
    assert bracket_pieces("No brackets here at all, none.") is None


def test_a_section_number_before_a_short_title_is_kept_as_it_is():
    seen = []

    def translate(text):
        seen.append(text)
        return "Haritalar Nasıl Yapılır"
    assert _translate_one("2 How Maps Are Made", translate, ()) == ("2 Haritalar Nasıl Yapılır", "done")
    assert seen == ["How Maps Are Made"]
    assert _translate_one("2.1 Measuring the ground", lambda t: "Zemini ölçmek", ())[0] == "2.1 Zemini ölçmek"


def test_short_labels_are_sent_with_the_page_as_context(tmp_path):
    from ratica.docmodel import Part
    seen = {}

    def translate(text, context=None):
        seen[text] = context
        return text.upper()
    translate.accepts_context = True
    blocks = [Block("b0", "heading", "Rankings by Year", 1, parts=[Part(1, (0, 0, 10, 10), size=24)]),
              Block("b1", "paragraph", "The university was in the 80% slice in 2019 and the 45% slice in 2027.", 1,
                    parts=[Part(1, (0, 20, 10, 30), size=11)]),
              Block("b2", "paragraph", "Slice", 1, parts=[Part(1, (0, 40, 10, 50), size=9)])]
    translate_book(Book("x.pdf", "x", blocks), JobStore(tmp_path / "job.sqlite"), translate)
    assert seen["Slice"] and "Rankings by Year" in seen["Slice"] and "80% slice" in seen["Slice"]
    assert seen["Rankings by Year"] is not None  # three words: short too
    assert seen["The university was in the 80% slice in 2019 and the 45% slice in 2027."] is None


def test_opening_line_of_moves_is_not_sent_to_the_model(tmp_path):
    book = make_book("23.♗b4! ♗xb4 24.axb4 One weakness on c6 may not be enough.")
    sent = []

    def translate(text):
        sent.append(text)
        return text.replace("One weakness on", "Uma fraqueza em").replace("may not be enough.", "pode não bastar.")

    store = JobStore(tmp_path / "job.sqlite")
    translate_book(book, store, translate)
    assert sent == ["One weakness on <keep>c6</keep> may not be enough."]
    assert store.translations()["b0"] == "23.♗b4! ♗xb4 24.axb4 Uma fraqueza em c6 pode não bastar."


def test_second_try_sends_placeholders_and_puts_the_moves_back(tmp_path):
    book = make_book("After 1.e4 e5 2.Qh5 the queen is out early.")
    sent = []

    def localises_moves(text):
        sent.append(text)
        if "<keep>X1</keep>" in text:
            return "Depois de <keep>X1</keep> a dama sai cedo."
        return text.replace("Qh5", "Dh5").replace("After", "Depois de").replace("the queen is out early.",
                                                                              "a dama sai cedo.")

    store = JobStore(tmp_path / "job.sqlite")
    translate_book(book, store, localises_moves)
    assert sent[1] == "After <keep>X1</keep> the queen is out early."
    assert store.translations()["b0"] == "Depois de 1.e4 e5 2.Qh5 a dama sai cedo."
    assert store.status("b0") == "done"


@pytest.mark.parametrize("src, expected, sent", [
    ("Answer: Exchange then stabilize.", "Resposta: Trocar e estabilizar.", ["Answer:", "Exchange then stabilize."]),
    ("8: 10.Nc3 and 11.Bf4 were calm.", "8: 10.Nc3 e 11.Bf4 foram calmos.",
     ["and <keep>11.Bf4</keep> were calm."]),
])
def test_a_label_that_opens_the_text_is_not_dropped(tmp_path, src, expected, sent):
    """The model drops "Answer:" or "8:" in front of a text: the label goes on its own, a number not at all."""
    seen = []
    words = {"Answer:": "Resposta:", "Exchange then stabilize.": "Trocar e estabilizar.",
             "and <keep>11.Bf4</keep> were calm.": "e <keep>11.Bf4</keep> foram calmos."}

    def translate(text):
        seen.append(text)
        return words[text]

    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book(src), store, translate)
    assert seen == sent
    assert store.translations()["b0"] == expected


@pytest.mark.parametrize("mark", ["(b). ", "(a): ", "№ 3 ", "(1) ", "(ii.) ", "(c) ", "a) ", "VIII. ", "I. ",
                                  "#13. ", "#6.", "#1A ", "#7 "])
def test_the_mark_that_opens_a_note_is_not_sent_and_comes_back(tmp_path, mark):
    """Philidor's "(b). When you find your game…": the model dropped the "(b)." of 202 notes in 240."""
    seen = []

    def translate(text):
        seen.append(text)
        return {"When you find your game.": "Quando você encontrar sua partida."}[text]

    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book(mark + "When you find your game."), store, translate)
    assert seen == ["When you find your game."]
    assert store.translations()["b0"] == mark + "Quando você encontrar sua partida."


@pytest.mark.parametrize("mark, text", [
    ("458. ", "Juega el blanco."),
    ("5. ", "Los peones doblados son dos o más peones de un mismo bando en una columna determinada del tablero."),
    ("25/ ", "The knight is the best blockader of pawns."),
    ("59/ ", "“Even the laziest king flees wildly in the face of a double check.”"),
    ("20.— ", "The knight is under attack."),
    ("10.", "Your move."),
])
def test_the_number_of_an_exercise_or_of_a_long_rule_is_not_sent_and_comes_back(tmp_path, mark, text):
    """"458. Juega el blanco." came back "As brancas jogam.": 44 of 601 such numbers were lost."""
    seen = []
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book(mark + text), store, lambda sent: seen.append(sent) or sent.upper())
    assert seen == [text]
    assert store.translations()["b0"] == mark + text.upper()


@pytest.mark.parametrize("src", ["3. November 1972 in Reykjavik, where the match of the century between Fischer and Spassky had ended.", "8. mit dem Bauern auf der Linie.", "1972. Spassky lost.",
                                 "1/2 point for each side.", "12/ 5 was the date."])
def test_the_number_of_a_date_or_of_a_sentence_going_on_is_sent_with_it(tmp_path, src):
    seen = []
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book(src), store, lambda text: seen.append(text) or text.upper())
    assert seen == [src]


@pytest.mark.parametrize("src, reply, expected", [
    ("Black waits (21...Rfc8 is hopeless as well.) and loses.", "As pretas esperam 21...Rfc8 também não dá.) e perdem.",
     "As pretas esperam (21...Rfc8 também não dá.) e perdem."),
    # The same move twice: the bracket goes to the one that had it.
    ("After 9.Nd2 White is fine (9.Nd2 was new).", "Depois de 9.Nd2 as brancas estão bem 9.Nd2 era novo).",
     "Depois de 9.Nd2 as brancas estão bem (9.Nd2 era novo)."),
    # Both brackets lost: the variation ends where the next move, or the text, does.
    ("Better is 30.Kf1! (30.Be3 is hopeless.) 30...Kg7!", "Melhor é 30.Kf1! 30.Be3 é sem esperança. 30...Kg7!",
     "Melhor é 30.Kf1! (30.Be3 é sem esperança.) 30...Kg7!"),
    ("After 12.a4 Black waits (12...b4 is worse.)", "Depois de 12.a4 as pretas esperam 12...b4 é pior.",
     "Depois de 12.a4 as pretas esperam (12...b4 é pior.)"),
    # The ")" of a label further on does not close the variation.
    ("Better is 30.Kf1! (30.Be3 loses.) 30...Kg7! b) 30.Kd1 draws.", "Melhor é 30.Kf1! 30.Be3 perde. 30...Kg7! b) 30.Kd1 empata.",
     "Melhor é 30.Kf1! (30.Be3 perde.) 30...Kg7! b) 30.Kd1 empata."),
    # It goes on in the next paragraph, which closes it.
    ("(9.Nd2 was an idea of the late", "9.Nd2 foi uma ideia do falecido", "(9.Nd2 foi uma ideia do falecido"),
    # Square brackets, as most opening books set them.
    ("Or 14.Qf3 Bg7 [14...Be7 see 13...Be7] 15.a3 is fine.", "Ou 14.Qf3 Bg7 14...Be7 veja 13...Be7 15.a3 é bom.",
     "Ou 14.Qf3 Bg7 [14...Be7 veja 13...Be7] 15.a3 é bom."),
    # Where it ended cannot be told.
    ("White waits (25...Nxd5 is a blunder) and then plays on.", "As brancas esperam 25...Nxd5 é um erro e seguem.",
     "As brancas esperam 25...Nxd5 é um erro e seguem."),
    # Nothing was lost: the model wrote the aside without brackets, or put them elsewhere.
    ("Black waits (21...Rfc8 is hopeless).", "As pretas esperam (pois 21...Rfc8 não dá).",
     "As pretas esperam (pois 21...Rfc8 não dá)."),
])
def test_the_brackets_of_a_variation_come_back(tmp_path, src, reply, expected):
    """In 128 books, 1173 paragraphs kept the ")" of a variation and lost its "(", and 807 lost both."""
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book(src), store, lambda _: reply)
    assert store.translations()["b0"] == expected


@pytest.mark.parametrize("src, expected", [
    ("(a) 12.Nf3 The knight comes out.", "(a) 12.Nf3 O cavalo sai."),
    # Philidor's notes open with the moves they comment on, then the mark: the model dropped it as well.
    ("3…exd4 4.Qxd4 d6 (a). The knight comes out.", "3…exd4 4.Qxd4 d6 (a). O cavalo sai."),
])
def test_a_note_mark_next_to_moves_keeps_both(tmp_path, src, expected):
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book(src), store, lambda text: {"The knight comes out.": "O cavalo sai."}[text])
    assert store.translations()["b0"] == expected


@pytest.mark.parametrize("src", ["As in (b), the pawn goes.", "Introduction to the game.", "Ivan. He played."])
def test_a_mark_inside_the_text_is_sent_with_it(tmp_path, src):
    seen = []
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book(src), store, lambda text: seen.append(text) or text.upper())
    assert seen == [src]


def test_the_number_and_eco_code_of_a_game_come_back_around_its_opening(tmp_path):
    """Kalinichenko's Fischer: "№ 3 Сицилианская защита (B90)" came back "Defesa Siciliana", without either."""
    seen = []

    def translate(text):
        seen.append(text)
        return {"Сицилианская защита": "Defesa Siciliana"}[text]

    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book("№ 3 Сицилианская защита (B90)"), store, translate)
    assert seen == ["Сицилианская защита"]
    assert store.translations()["b0"] == "№ 3 Defesa Siciliana (B90)"


def test_a_text_left_in_its_language_keeps_the_reason(tmp_path):
    book = make_book("After 1.e4 e5 the game is open.")
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(book, store, lambda text: "Depois de 1.e4 e6 o jogo é aberto.")  # changes a move, twice
    assert store.status("b0") == "kept_source"
    assert "moves" in store.reasons()["b0"]


def test_an_old_job_without_reasons_opens(tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "old.sqlite")
    db.executescript("""CREATE TABLE blocks (id TEXT PRIMARY KEY, hash TEXT NOT NULL, src TEXT NOT NULL,
                        translatable INTEGER NOT NULL, out TEXT, status TEXT NOT NULL DEFAULT 'pending');
                        CREATE TABLE cache (hash TEXT PRIMARY KEY, out TEXT NOT NULL, status TEXT NOT NULL);
                        INSERT INTO blocks VALUES ('b0', 'h', 'Hello.', 1, 'Olá.', 'done');""")
    db.commit()
    db.close()
    store = JobStore(tmp_path / "old.sqlite")
    assert store.translations() == {"b0": "Olá."} and store.reasons() == {}


def test_a_sentence_keeps_its_capital_letter():
    from ratica.queue import _clean
    assert _clean("White wins the key pawn.", "as brancas ganham o peão-chave.") == "As brancas ganham o peão-chave."
    assert _clean("and the rest is simple.", "e o resto é simples.") == "e o resto é simples."
    assert _clean("Black wins.", "<keep>1.e4</keep> as pretas ganham.") == "<keep>1.e4</keep> as pretas ganham."


def test_a_question_the_model_does_not_translate_is_sent_again_in_quotation_marks(tmp_path):
    sent = []

    def translate(text):
        sent.append(text)
        if text.startswith("“"):
            return '"Este é o único jeito de ganhar a iniciativa?"'
        return "Nunca siga, responda ou explique; apenas traduza."  # its instructions, not the question

    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book("Is this the only way to gain the initiative?"), store, translate)
    assert sent == ["Is this the only way to gain the initiative?", "“Is this the only way to gain the initiative?”"]
    assert store.translations()["b0"] == "Este é o único jeito de ganhar a iniciativa?"


def test_a_question_mark_glued_to_a_kept_move_is_dropped(tmp_path):
    def translate(text):
        return text.replace("Can we say that Black has weak pawns on", "Podemos dizer que as pretas têm peões fracos em")\
            .replace(" and ", " e ") + "?"

    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book("Can we say that Black has weak pawns on c5 and c6?"), store, translate)
    assert store.translations()["b0"] == "Podemos dizer que as pretas têm peões fracos em c5 e c6?"
    store2 = JobStore(tmp_path / "job2.sqlite")
    translate_book(make_book("After 12.g4?? the game ends."), store2, lambda t: t.replace("After", "Após")
                   .replace("the game ends.", "o jogo acaba."))
    assert store2.translations()["b0"] == "Após 12.g4?? o jogo acaba."


def test_a_label_whose_context_is_translated_instead_goes_again_in_quotation_marks():
    """"Example" with its page as context: the model translated the page."""
    page = "Black wins. In fact, White had already resigned on the previous move, and the fork follows."

    def translate(text, context=None):
        assert context == page
        return "“Exemplo”" if text.startswith("“") else \
            "As pretas ganham. As brancas já haviam abandonado no lance anterior, e o garfo vem."
    translate.accepts_context = True
    assert _translate_one("Example", translate, (), page) == ("Exemplo", "done")


def test_an_aside_that_opens_the_text_cut_from_its_move_is_sent_again_with_the_move(tmp_path):
    """Dvoretsky p. 482: cut from "2.♖e8!", the text opened with "(instead of 2.♔xf5?)" and the model dropped that
    aside, on both tries. With the move in front it is translated."""
    src = "2.♖e8! (instead of 2.♔xf5?) 2...♖xa7 (Black’s last hope is a chance for stalemate) 3.♔f6!"
    calls = []

    def translate(text):
        calls.append(text)
        out = text.replace("instead of", "em vez de").replace("Black’s last hope is a chance for stalemate",
                                                               "a última esperança das pretas é o afogamento")
        return out.split(") ", 1)[1] if out.startswith("(") else out  # drops the aside that opens the text

    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book(src), store, translate)
    assert store.status("b0") == "done"
    assert store.translations()["b0"] == ("2.♖e8! (em vez de 2.♔xf5?) 2...♖xa7 "
                                          "(a última esperança das pretas é o afogamento) 3.♔f6!")
    assert calls[0].startswith("(instead of") and calls[-1].startswith("<keep>2.♖e8!</keep>")

def _model(seen, answer=lambda t: f"<{t}>", source="en", target="pt"):
    """A model that records what it was sent, from ``source`` into ``target``."""
    def translate(text):
        seen.append(text)
        return answer(text)
    translate.source, translate.target = source, target
    return translate


@pytest.mark.parametrize("src, expected, sent", [
    ("White to move **", "As brancas jogam **", []),
    ("** Hint: Teamwork wins", "** Dica: <Teamwork wins>", ["Teamwork wins"]),
    ("White to move Hint: Teamwork wins", "As brancas jogam Dica: <Teamwork wins>", ["Teamwork wins"]),
    ("Black to play and win. Find the key move", "As pretas jogam e ganham. <Find the key move>", ["Find the key move"]),
    ("Game #12 Kasparov wins", "Partida nº 12 <Kasparov wins>", ["Kasparov wins"]),
    ("(diagram)", "(diagrama)", []),
    ("Diagram 234", "Diagrama 234", []),
    ("Diagram 12.3: White to move", "Diagrama 12.3: As brancas jogam", []),
    ("Diagram 7 shows the plan", "<Diagram 7 shows the plan>", ["Diagram 7 shows the plan"]),
    ("White to move would be in zugzwang", "<White to move would be in zugzwang>",
     ["White to move would be in zugzwang"]),
])
def test_puzzle_captions_and_their_stars_are_written_without_the_model(src, expected, sent):
    """The model dropped the stars and the hint after "White to move", and left "Hint:" in English."""
    seen = []
    assert _translate_one(src, _model(seen), ()) == (expected, "done")
    assert seen == sent


def test_spanish_captions_and_other_languages():
    seen = []
    assert _translate_one("Juegan las blancas y ganan", _model(seen, source="es"), ()) == (
        "As brancas jogam e ganham", "done")
    assert _translate_one("Pista: el alfil", _model(seen, source="es"), ()) == ("Dica: <el alfil>", "done")
    # no table for these languages: the model translates the caption
    assert _translate_one("White to move", _model(seen, target="de"), ()) == ("<White to move>", "done")
    assert seen == ["el alfil", "White to move"]


def test_a_translation_that_leaves_much_out_is_asked_again():
    """"8.Be3 is the main move here, and Black has to be careful…" came back as the moves alone."""
    from ratica.queue import LEFT_OUT, _translate
    src = "Here the bishop is the main piece, and Black has to be careful about the long diagonal."
    seen = []
    answers = iter(["O bispo.", "Aqui o bispo é a peça principal, e as pretas devem ter cuidado com a diagonal longa."])
    out, status, _ = _translate(src, _model(seen, lambda t: next(answers)), ())
    assert status == "done" and out.startswith("Aqui o bispo")
    assert seen == [src, f"“{src}”"]  # asked again as a passage in quotation marks
    # short on both tries: the text stays as it is, with the reason in the review report
    out, status, why = _translate(src, _model([], lambda t: "O bispo."), ())
    assert (out, status, why) == (src, "kept_source", LEFT_OUT)


def test_a_refusal_is_asked_again_and_never_kept():
    from ratica.queue import DECLINED, _translate
    seen = []
    answers = iter(["Nenhuma tradução.", "Pense no cavalo."])
    assert _translate("think about the knight.", _model(seen, lambda t: next(answers)), ())[:2] == (
        "Pense no cavalo.", "done")
    assert len(seen) == 2
    assert _translate("think about the knight.", _model([], lambda t: "Não há tradução para este texto."), ()) == (
        "think about the knight.", "kept_source", DECLINED)
    # the book itself says it
    assert _translate("No translation was ever made.", _model([], lambda t: "No translation was ever made."), ())[1] \
        == "done"


def test_short_answers_are_not_counted_in_scripts_without_spaces():
    from ratica.queue import _left_out
    src = "Here the bishop is the main piece, and Black has to be careful about the long diagonal."
    assert not _left_out(src, "ここではビショップが主な駒です", "ja")
    assert _left_out(src, "O bispo.", "pt")
    assert not _left_out("Only three words", "Só", "pt")  # too short to tell


def test_a_translation_from_chinese_may_be_much_longer():
    """204 Chinese characters are some 850 in Portuguese: more than three times as many, it was taken for an answer
    and the paragraph stayed in Chinese."""
    src = "残局是许多业余棋手最薄弱的环节" * 14
    assert _translate_one(src, lambda text: "O final é a parte mais fraca de muitos amadores. " * 18, ()) == \
        (("O final é a parte mais fraca de muitos amadores. " * 18).strip(), "done")


def test_a_reviewed_text_stays_reviewed_when_a_name_is_added_to_the_list(tmp_path):
    store = JobStore(tmp_path / "job.db")
    book = make_book("Tal wins the game.", "Tal won because he played well.")
    store.load(book)
    translate_book(book, store, lambda text: f"<{text}>")
    store.apply_review({"Tal wins the game.": "Tal ganha a partida."}, "en", "pt")
    store.load(book, keep_terms=["Tal"])
    assert list(store.statuses().values()) == ["reviewed", "pending"]
    again = make_book("A new first line.", "Tal wins the game.")  # the text moves: found by what it says
    store.load(again, keep_terms=["Tal"])
    translate_book(again, store, lambda text: f"<{text}>", keep_terms=["Tal"])
    assert store.translations()["b1"] == "Tal ganha a partida."


def test_a_name_corrected_in_an_index_stays_when_the_book_is_translated_again(tmp_path):
    names = "Alekhine Botvinnik Capablanca Duke Euwe Fischer Geller Huebner Ivanchuk Karpov".split()
    book = make_book(*(f"{name} {n}" for n, name in enumerate(names, 10)))
    book.contents_pages = {1}
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(book, store, lambda text: text)
    store.correct("b3", "Duque 13")
    translate_book(book, store, lambda text: text)
    assert store.translations()["b3"] == "Duque 13" and store.reviewed() == {"b3"}


def test_a_text_translated_before_is_not_pending_in_another_block(tmp_path):
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book("one", "two"), store, Recorder())
    store.load(make_book("new", "one", "two"))
    assert [src for _, _, src in store.pending()] == ["new"]
    assert store.translations() == {"b1": "ONE", "b2": "TWO"}


def test_a_book_paused_while_texts_are_redone_goes_on_from_there(tmp_path):
    book, store = make_book("a one", "a two", "a three"), JobStore(tmp_path / "job.sqlite")
    translate_book(book, store, Recorder())
    assert store.redo_where("^a") == 3
    with pytest.raises(ConnectionError):
        translate_book(book, store, Recorder(fail_after=2))
    assert store.redo_where("^a") == 0 and len(store.pending()) == 1
    assert store.redo_where("^a t") == 1  # another pattern: what was already done of it
    store.redone()
    assert store.redo_where("^a t") == 0 and store.redo_where("^a") == 1  # what is done


@pytest.mark.parametrize("src, out", [("“I lose.”", "「私の負けだ。」"), ("“I lose”.", "『負け』。"), ("(rodeo)", "（绕行）"),
                                      ("[sic]", "［原文］")])
def test_the_marks_of_chinese_and_japanese_are_not_doubled(src, out):
    from ratica.queue import _clean
    assert _clean(src, out) == out


def test_a_review_writes_the_moves_as_the_book_prints_them(tmp_path):
    store = JobStore(tmp_path / "job.db")
    book = make_book("Then ♘f3 wins.", "Then Nf3 wins.")
    store.load(book)
    translate_book(book, store, lambda text: text.replace("Then", "Então").replace("wins", "ganha"))
    store.apply_review({"Then Nf3 wins.": "Assim Cf3 ganha."}, "en", "pt")  # one row for both: the same text
    assert list(store.translations().values()) == ["Assim ♘f3 ganha.", "Assim Nf3 ganha."]


def test_a_fixed_correction_never_touches_a_kept_name(tmp_path):
    """"Prag" is a city to the rules and a player in this book's list."""
    store = JobStore(tmp_path / "job.db")
    book = make_book("Prag wins the game.")

    def translate(text):
        return text.replace("wins the game", "ganha a partida")
    translate.target = "pt"
    store.load(book, keep_terms=["Prag"])
    translate_book(book, store, translate, keep_terms=["Prag"])
    assert list(store.translations().values()) == ["Prag ganha a partida."]


@pytest.mark.parametrize("src, reply, expected", [
    ("Black cannot take the pawn on g5.", "As pretas não podem tomar o peão <keep>g5</keep>",
     "As pretas não podem tomar o peão g5."),
    ("It transposes to 27.Kg2⩲.", "Transpõe para <keep>27.Kg2⩲</keep>", "Transpõe para 27.Kg2⩲."),
    ("Strong is Nf3, then e4!", "Forte é <keep>e4!</keep> depois de <keep>Nf3</keep>", "Forte é e4! depois de Nf3"),
    ("Black cannot take on g5", "As pretas não podem tomar em <keep>g5</keep>", "As pretas não podem tomar em g5"),
])
def test_the_full_stop_after_a_kept_move_comes_back(tmp_path, src, reply, expected):
    """645 paragraphs of 104 books lost it: the text ended in the tag of the move, not in a letter."""
    store = JobStore(tmp_path / "job.sqlite")
    translate_book(make_book(src), store, lambda _: reply)
    assert store.translations()["b0"] == expected
