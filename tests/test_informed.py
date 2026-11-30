import json
import math
from datetime import timedelta
from decimal import Decimal

import pytest

from copybot.cli import main
from copybot.config import ConfigError, load_settings, settings_from_dict
from copybot.eyes import DisclosureMockSource, sources_from_settings
from copybot.market.informed import (
    InformedEvent,
    InformedPriceFeed,
    events_from_signals,
    informed_factor,
    informed_feed_from_settings,
)
from copybot.market.price_feed import price_feed_from_settings
from copybot.parser.text_parser import SignalParser
from copybot.pipeline import Pipeline
from copybot.sweep import default_scenarios, run_multi_seed, run_sweep
from copybot.tracking.metrics import compute_metrics
from tests.helpers import T0, H, flat_feed, make_settings

D = Decimal
DAY = timedelta(days=1)
SETTINGS = load_settings()


def informed_settings(**market):
    data = SETTINGS.model_dump(mode="json")
    data["market"].update({"informed_signals": True, **market})
    return settings_from_dict(data)


# --- Mathématiques du facteur ------------------------------------------------ #


def test_factor_shape():
    ev = [InformedEvent("AAPL", T0, +1, "s")]
    tau = 7 * 86400 / math.log(2)
    assert informed_factor(T0 - H, ev, 0.04, tau) == 1.0  # avant le trade : rien
    assert informed_factor(T0, ev, 0.04, tau) == 1.0  # au moment du trade : rien encore
    assert informed_factor(T0 + 7 * DAY, ev, 0.04, tau) == pytest.approx(math.exp(0.02))  # demi-vie
    assert informed_factor(T0 + 365 * DAY, ev, 0.04, tau) == pytest.approx(math.exp(0.04), rel=1e-6)
    sell = [InformedEvent("AAPL", T0, -1, "s")]
    assert informed_factor(T0 + 7 * DAY, sell, 0.04, tau) == pytest.approx(math.exp(-0.02))
    both = ev + sell
    assert informed_factor(T0 + 3 * DAY, both, 0.04, tau) == pytest.approx(1.0)  # effets opposés


def test_informed_feed_scales_only_after_event():
    base = flat_feed([100] * (24 * 30), step=H)
    feed = InformedPriceFeed(base, [InformedEvent("AAPL", T0 + 10 * H, +1, "s")], alpha_pct=D(10), half_life_days=D(1))
    assert feed.price_at("AAPL", T0 + 9 * H) == D(100)
    assert feed.price_at("AAPL", T0 + 10 * H) == D(100)
    at_half_life = feed.price_at("AAPL", T0 + 10 * H + DAY)
    assert at_half_life == (D(100) * D(repr(math.exp(0.05)))).quantize(D("0.01"))  # 105,13
    late = feed.price_at("AAPL", T0 + 29 * DAY)
    assert D("110.5") < late <= D("110.52")  # ≈ 100 × e^0.10 (avantage presque entièrement acquis)
    for b in feed.bars("AAPL"):  # barres toujours cohérentes
        assert b.low <= min(b.open, b.close) and b.high >= max(b.open, b.close)


def test_other_symbols_untouched():
    base = flat_feed([100] * 48)
    feed = InformedPriceFeed(base, [InformedEvent("MSFT", T0, +1, "s")], alpha_pct=D(4), half_life_days=D(1))
    assert feed.bars("AAPL") == base.bars("AAPL")


def test_invalid_parameters():
    with pytest.raises(ValueError):
        InformedPriceFeed(flat_feed([100]), [], alpha_pct=D(0), half_life_days=D(1))
    for bad in ({"informed_alpha_pct": "0"}, {"informed_alpha_pct": "80"}, {"informed_half_life_days": "0"}):
        with pytest.raises(ConfigError):
            informed_settings(**bad)


# --- Événements tirés des signaux --------------------------------------------- #


def test_events_from_sample_signals():
    parser = SignalParser.from_settings(SETTINGS)
    signals = [s for src in sources_from_settings(SETTINGS) for s in src.load()]
    events = events_from_signals(signals, parser)
    parsed_ok = {s.id for s in signals if parser.parse(s).ok}
    assert len(events) == len(parsed_ok)  # doublon et signaux refusés ignorés
    by_id = {}
    for s in signals:  # première occurrence : le doublon republié plus tard ne compte pas
        by_id.setdefault(s.id, s)
    for e in events:
        sig = by_id[e.signal_id]
        assert e.time == (sig.event_at or sig.received_at)  # date du trade d'origine
    assert {e.direction for e in events} == {1, -1}
    assert "GME" not in {e.symbol for e in events}


def test_disabled_by_default_returns_base_feed():
    base = price_feed_from_settings(SETTINGS)
    assert informed_feed_from_settings(base, SETTINGS, []) is base


# --- Effet sur une simulation ----------------------------------------------- #


def _disclosure(tmp_path, lag_days):
    f = tmp_path / f"d{lag_days}.json"
    f.write_text(
        json.dumps(
            {
                "disclosures": [
                    {
                        "symbol": "AAPL",
                        "transaction": "purchase",
                        "trade_date": (T0 + H).isoformat(),
                        "disclosed_at": (T0 + H + lag_days * DAY).isoformat(),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    return DisclosureMockSource("d", f)


@pytest.mark.parametrize("lag_days", [0, 7, 45])
def test_delay_cost_matches_model(tmp_path, lag_days):
    """Prix plats + avantage 10 %, demi-vie 7 j : coût du retard ≈ 10 % × (1 − 2^(−retard/7))."""
    settings = make_settings(
        risk={"max_position_pct": "100", "max_signal_age_seconds": 10**9},
        market={"informed_signals": True, "informed_alpha_pct": "10", "informed_half_life_days": "7"},
    )
    src = _disclosure(tmp_path, lag_days)
    base = flat_feed([100] * (24 * 60))
    feed = informed_feed_from_settings(base, settings, src.load())
    res = Pipeline(settings, feed=feed, sources=[src]).run()
    cost = D(compute_metrics(res)["delay_cost_bps_by_source"]["DISCLOSURE"])
    expected = (math.exp(0.10 * (1 - 2 ** (-lag_days / 7))) - 1) * 10_000
    assert float(cost) == pytest.approx(expected, abs=2)  # arrondis au centime


def test_pipeline_builds_informed_feed_itself():
    res = Pipeline(informed_settings()).run()
    base = price_feed_from_settings(SETTINGS)
    assert res.broker.feed is not base
    assert compute_metrics(res)["informed_signals"] is True
    # le prix de départ est inchangé ; l'effet n'apparaît qu'après les premiers trades d'origine
    assert res.broker.feed.price_at("AAPL", SETTINGS.simulation.start) == base.price_at(
        "AAPL", SETTINGS.simulation.start
    )
    assert res.broker.feed.price_at("NVDA", T0 + 60 * DAY) != base.price_at("NVDA", T0 + 60 * DAY)


def test_informed_sweep_shows_cost_of_delay():
    rows = {r["scenario"]: r for r in run_sweep(informed_settings(), default_scenarios([0]))}
    instant, published = rows["sans-decalage-source-lat0"], rows["lat0"]
    assert published["informed"] == "oui"
    assert D(instant["total_return_pct"]) > D(published["total_return_pct"]) + 5
    assert D(published["delay_cost_bps_disclosure"]) > 300  # retards de 2 à 74 jours


def test_informed_multi_seed_effect_is_significant():
    _, agg = run_multi_seed(informed_settings(), default_scenarios([0]), list(range(42, 50)))
    instant = next(a for a in agg if a["scenario"] == "sans-decalage-source-lat0")
    assert float(instant["return_diff_vs_baseline_mean"]) > 3
    assert float(instant["return_diff_vs_baseline_t"]) > 2  # distinguable du hasard


# --- CLI ------------------------------------------------------------------- #


def test_cli_informed_flags(tmp_path, capsys):
    assert main(["run", "--informed", "--output", str(tmp_path), "--run-name", "r", "--quiet"]) == 0
    summary = json.loads((tmp_path / "r" / "summary.json").read_text(encoding="utf-8"))
    assert summary["informed_signals"] is True and summary["settings"]["market"]["informed_signals"] is True
    capsys.readouterr()
    assert (
        main(
            [
                "sweep-latency",
                "--informed",
                "--latencies",
                "0",
                "--no-instant-copy",
                "--output",
                str(tmp_path),
                "--run-name",
                "s",
            ]
        )
        == 0
    )
    assert "source informée" in capsys.readouterr().out
