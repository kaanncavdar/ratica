from ratica import tune
from ratica.engine import EngineConfig
from ratica.tune import CALIBRATION, SHORT, measure, pick_slots


def test_picks_the_fastest_setting():
    assert pick_slots({1: 50, 2: 80, 4: 110, 6: 118}) == 6


def test_prefers_fewer_slots_when_the_gain_is_small():
    # 6 slots is only 2% faster than 4: not worth the extra memory
    assert pick_slots({1: 50, 2: 80, 4: 115, 6: 117}) == 4


def test_single_slot_when_parallel_does_not_help():
    assert pick_slots({1: 6.0, 2: 5.8}) == 1


def test_the_speed_is_measured_on_one_engine_at_each_level(fake_llama, monkeypatch, tmp_path):
    url, seen = fake_llama
    started = []

    class Running:  # llama-server, already listening at the fake's address
        def __init__(self, cfg, log_path=None):
            started.append(cfg)
            self.url = url

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    monkeypatch.setattr(tune, "Engine", Running)
    steps = []
    result = measure(EngineConfig(server=tmp_path / "s", model=tmp_path / "m.gguf"), levels=[1, 2],
                     on_step=lambda k, speed: steps.append(k))
    assert [cfg.slots for cfg in started] == [2]  # one engine, with the most slots measured
    assert steps == [1, 2] and set(result["throughput"]) == {1, 2}
    assert result["slots"] in (1, 2) and result["words_per_second"] == result["throughput"][result["slots"]]
    assert result["seconds_per_block"] > 0
    asked = {body["messages"][1]["content"] for _, body in seen}
    assert set(CALIBRATION) | set(SHORT) <= asked  # every paragraph and every short heading was timed


def test_calibration_text_is_several_plain_paragraphs():
    assert len(CALIBRATION) >= 6
    assert all(40 <= len(p.split()) <= 120 for p in CALIBRATION)
