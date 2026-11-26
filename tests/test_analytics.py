from collections import Counter
from decimal import Decimal

import pytest

from app.analytics import AnalyticsConfig, AnalyticsEngine
from app.analytics.statistics import evidence
from app.models import Trade
from app.replay.demo import START_MS, generate_demo


@pytest.fixture(scope="module")
def demo():
    return generate_demo()


def run(data, config=None):
    engine = AnalyticsEngine(data[0].security_id, config)
    return engine, [event for trade in data for event in engine.ingest(trade)]


def test_known_scenario_and_no_lookahead(demo):
    engine, events = run(demo)
    assert {e.kind for e in events} == {"volume", "frequency", "momentum"}
    assert all(e.ts_ms >= START_MS + 1260000 for e in events)
    assert all(0 <= e.score <= 100 and e.metrics["observations"] >= 20 for e in events)
    assert len({e.id for e in events}) == len(events)
    assert len(engine.bars) == 1799


@pytest.mark.parametrize("window", [10, 30, 60])
def test_reproducible_across_batch_sizes_and_windows(demo, window):
    config = AnalyticsConfig(windows=(window,))
    _, expected = run(demo, config)
    engine = AnalyticsEngine(demo[0].security_id, config)
    actual = []
    for start in range(0, len(demo), 137):
        for trade in demo[start:start + 137]:
            actual.extend(engine.ingest(trade))
    assert actual == expected
    assert {e.kind for e in actual} >= {"volume", "frequency", "momentum"}


def test_cooldown_is_per_detector_and_event_time(demo):
    _, events = run(demo)
    for kind in Counter(e.kind for e in events):
        times = [e.ts_ms for e in events if e.kind == kind]
        assert all(b - a >= 60000 for a, b in zip(times, times[1:]))


def test_constant_series_has_no_anomalies():
    data = [Trade("X", START_MS + s * 1000, Decimal("100"), 5, 0) for s in range(1800)]
    _, events = run(data)
    assert events == []


def test_warmup_late_wrong_instrument_and_idle():
    engine = AnalyticsEngine("X")
    first = Trade("X", START_MS, Decimal("1.0001"), 1, 0)
    assert engine.ingest(first) == []
    assert engine.ingest(Trade("Y", START_MS + 1, Decimal("1"), 1, 0)) == []
    assert engine.ingest(Trade("X", START_MS - 1, Decimal("1"), 1, 0)) == []
    engine.advance(START_MS + 90000)
    assert sum(b.volume for b in list(engine.bars)[-30:]) == 0
    assert not engine.readiness()["30"]["ready"]
    assert not engine.events


def test_long_session_break_resets_baseline(demo):
    engine, _ = run(demo[:6000])
    last = demo[5999]
    engine.ingest(Trade(last.security_id, last.ts_ms + 600000, last.price, 1, 0))
    assert engine.readiness()["30"]["observations"] == 0


def test_statistics_hand_calculated_and_degenerate():
    proof = evidence(100, [1, 2, 3, 4, 5], logarithmic=False)
    assert proof.median == 3
    assert proof.ratio == pytest.approx(100 / 3)
    assert proof.z == pytest.approx(97 / 1.4826)
    assert evidence(0, [0] * 20).score == 0
    assert evidence(1, [0] * 20).ratio is None
    assert evidence(1, []).score == 0
    assert not evidence(1000, [0] * 20).usable
    assert not evidence(0.4, [0] * 20, logarithmic=False).usable


def test_sparse_trades_keep_plot_history_without_false_impulses():
    engine = AnalyticsEngine("X")
    # Similar to the observed ABIO/ABRD stream: isolated trades, long pauses.
    for n in range(30):
        engine.ingest(Trade("X", START_MS + n * 900_000, Decimal("100") + n, 1, 0))
    assert len(engine.chart_bars()) == 30
    assert engine.chart_bars()[-1].close == 129
    assert not engine.events
    assert engine.readiness()["30"]["observations"] == 0


def test_empty_windows_do_not_warm_up_illiquid_instrument():
    engine = AnalyticsEngine("X")
    for n in range(40):
        engine.ingest(Trade("X", START_MS + n * 60_000, Decimal("100"), 1, 0))
    assert not engine.events
    assert not engine.history[30, "momentum"]


def test_first_trade_visible_before_next_trade_and_after_long_pause():
    from app.ui.charts import chart_options
    engine = AnalyticsEngine("X")
    engine.ingest(Trade("X", START_MS, Decimal("43.04"), 12, 0))
    options = chart_options(engine.chart_bars(), [])
    assert options["series"][0]["showSymbol"]
    assert options["series"][0]["data"] == [[START_MS, 43.04]]
    assert options["series"][1]["data"] == [[START_MS, 12]]
    engine.ingest(Trade("X", START_MS + 900_000, Decimal("44"), 7, 0))
    options = chart_options(engine.chart_bars(), [])
    assert options["series"][0]["data"] == [[START_MS, 43.04], [START_MS + 1, None], [START_MS + 900_000, 44]]
    assert sum(v[1] for v in options["series"][1]["data"]) == 19


def test_sensitivity_does_not_increase_events_when_reduced(demo):
    _, quiet = run(demo, AnalyticsConfig(sensitivity="quiet"))
    _, sensitive = run(demo, AnalyticsConfig(sensitivity="sensitive"))
    assert len(quiet) <= len(sensitive)

