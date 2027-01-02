import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

BENCH = Path(__file__).parents[1] / "bench" / "ocr.py"


@pytest.fixture(scope="module")
def ocr():
    spec = importlib.util.spec_from_file_location("bench_ocr", BENCH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["bench_ocr"] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("text,lang,moves", [
    ("12.♘f3 exd5 13.O-O", "en", ["Nf3", "exd5", "O-O"]),
    ("12.Nf3 exd5 13.0—0", "en", ["Nf3", "exd5", "O-O"]),  # letters, a castling with zeros and a long dash
    ("♕:h7 und Sf3", "de", ["Qxh7", "Nf3"]),
    ("Cf3, Txd8", "pt", ["Nf3", "Rxd8"]),
    ("Фd8", "ru", ["Qd8"]),
])
def test_moves_are_counted_whatever_the_book_writes_them_with(ocr, text, lang, moves):
    assert sorted(ocr.items(text, lang)["move"].elements()) == sorted(moves)


def test_a_misread_move_is_one_lost_and_one_too_many(ocr):
    counts = ocr.compare("12.♘f3! ± and a word", "12.♘f5! ∓ and a word")
    assert counts["move"] == [1, 0, 1] and counts["numbered"] == [1, 0, 1]
    assert counts["sign"] == [1, 0, 1] and counts["mark"] == [1, 1, 0] and counts["word"] == [1, 1, 0]


def test_a_figurine_put_in_a_russian_word_is_an_error(ocr):
    assert ocr.compare("37.Фd8-c7", "37.♔d8-c7", "ru")["move"] == [1, 0, 1]
    assert ocr.compare("37.Фd8", "37.♔d8", "ru")["move"] == [1, 0, 1]


def test_a_lost_capture_colon_is_seen(ocr):
    assert ocr.compare("♕:h7", "♕h7")["colon"] == [1, 0, 0]


def test_the_interval_of_a_gain_every_book_shares_is_that_gain(ocr):
    assert ocr.interval([(1, 10)] * 5) == (0.1, 0.1)


def test_a_spoiled_page_keeps_its_size_and_is_the_same_each_time(ocr):
    gray = np.full((50, 40), 255, np.uint8)
    gray[10:20, 10:20] = 0
    a, b = (ocr.spoiled(gray, np.random.default_rng(7)) for _ in range(2))
    assert a.shape == gray.shape and (a == b).all() and a[14:16, 14:16].mean() < 128 < a[40:].mean()
