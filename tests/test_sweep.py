import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from copybot.cli import main
from copybot.config import load_settings
from copybot.eyes import DisclosureMockSource, sources_from_settings
from copybot.pipeline import Pipeline
from copybot.sweep import (
    Scenario,
    WithoutSourceLag,
    aggregate_rows,
    default_scenarios,
    format_duration,
    parse_duration,
    parse_durations,
    parse_seeds,
    run_multi_seed,
    run_sweep,
)
from copybot.tracking.metrics import compute_metrics
from copybot.tracking.runs import list_runs, list_sweeps, load_sweep
from tests.helpers import T0, H, flat_feed, make_settings

D = Decimal
SETTINGS = load_settings()
ROOT = Path(__file__).resolve().parents[1]


# --- Durées et graines ------------------------------------------------------ #


@pytest.mark.parametrize(
    "text, seconds",
    [
        ("0", 0),
        ("90", 90),
        ("90s", 90),
        ("15m", 900),
        ("15min", 900),
        ("4h", 14400),
        ("1d", 86400),
        ("2j", 172800),
        (" 7D ", 604800),
    ],
)
def test_parse_duration(text, seconds):
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "-1h", "1.5h", "1 semaine", "h"])
def test_parse_duration_errors(text):
    with pytest.raises(ValueError):
        parse_duration(text)


def test_parse_durations_dedup_and_format():
    assert parse_durations("0,1h,3600,1d") == [0, 3600, 86400]
    assert [format_duration(x) for x in (0, 60, 3600, 86400, 90, 5400)] == ["0", "1min", "1h", "1j", "90s", "90min"]


def test_parse_seeds():
    assert parse_seeds("42-44,50,43") == [42, 43, 44, 50]
    for bad in ("", "a", "5-3", "1-5000"):
        with pytest.raises(ValueError):
            parse_seeds(bad)


def test_default_scenarios():
    sc = default_scenarios([0, 3600])
    assert [s.label for s in sc] == ["sans-decalage-source-lat0", "lat0", "lat1h"]
    assert [s.short for s in sc] == ["0 · trade d'origine", "0 · publication", "1h · publication"]
    assert len(default_scenarios([0], with_instant_source=False)) == 1


# --- Contrefactuel sans retard de source ------------------------------------ #


def test_without_source_lag_moves_reception_to_event():
    inner = DisclosureMockSource("d", ROOT / "data" / "samples" / "disclosures.json")
    original = inner.load()
    shifted = WithoutSourceLag(inner).load()
    assert len(shifted) == len(original)
    assert {s.id for s in shifted} == {s.id for s in original}  # même identité de signal
    assert all(s.received_at == s.event_at for s in shifted)
    assert [s.received_at for s in shifted] == sorted(s.received_at for s in shifted)


def test_delay_cost_measures_source_lag(tmp_path):
    """Trade d'origine à 100, publication 2 h plus tard à 120 : coût du retard = +2000 pb."""
    f = tmp_path / "d.json"
    f.write_text(
        json.dumps(
            {
                "disclosures": [
                    {
                        "symbol": "AAPL",
                        "transaction": "purchase",
                        "trade_date": T0.isoformat(),
                        "disclosed_at": (T0 + 2 * H).isoformat(),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    settings = make_settings(risk={"max_position_pct": "100"})
    feed = flat_feed([100, 110, 120, 120])
    src = DisclosureMockSource("d", f)

    published = Pipeline(settings, feed=feed, sources=[src]).run()
    assert compute_metrics(published)["delay_cost_bps_by_source"] == {"DISCLOSURE": "2000.00"}
    instant = Pipeline(settings, feed=feed, sources=[WithoutSourceLag(src)]).run()
    assert compute_metrics(instant)["delay_cost_bps_by_source"] == {"DISCLOSURE": "0.00"}


# --- Comparaison sur une graine ---------------------------------------------- #


@pytest.fixture(scope="module")
def single(tmp_path_factory):
    out = tmp_path_factory.mktemp("sweep") / "s"
    rows = run_sweep(SETTINGS, default_scenarios([0, 86400]), out)
    return out, rows


def test_sweep_rows(single):
    out, rows = single
    assert [r["scenario"] for r in rows] == ["sans-decalage-source-lat0", "lat0", "lat1j"]
    instant, lat0, lat1d = rows
    # sans retard ni latence, le seul coût est le slippage fixe (5 pb), pour toutes les sources
    assert (
        instant["delay_cost_bps_channel"],
        instant["delay_cost_bps_disclosure"],
        instant["delay_cost_bps_portfolio"],
    ) == ("5.00", "5.00", "5.00")
    assert lat0["delay_cost_bps_channel"] == "5.00"  # canal en temps réel : pas de retard de source
    assert lat0["delay_cost_bps_disclosure"] != "5.00"  # 2 à 74 jours de retard
    assert lat0["final_equity"] == "9973.70"  # identique à `copybot run` (graine 42, latence 0)
    assert lat1d["latency_seconds"] == 86400


def test_sweep_files(single):
    out, rows = single
    assert {p.name for p in out.iterdir()} >= {
        "comparison.csv",
        "comparison.json",
        "lat0",
        "lat1j",
        "sans-decalage-source-lat0",
    }
    assert json.loads((out / "comparison.json").read_text(encoding="utf-8")) == json.loads(json.dumps(rows))
    summary = json.loads((out / "lat1j" / "summary.json").read_text(encoding="utf-8"))
    assert summary["latency_seconds"] == 86400
    assert (out / "comparison.csv").read_bytes().startswith(b"\xef\xbb\xbf")


def test_sweep_latency_really_applied(single):
    out, _ = single
    import csv

    with (out / "lat1j" / "orders.csv").open(encoding="utf-8-sig") as fh:
        orders = list(csv.DictReader(fh))
    from datetime import datetime

    for o in orders:
        delay = datetime.fromisoformat(o["execute_at"]) - datetime.fromisoformat(o["requested_at"])
        assert delay == timedelta(days=1)


def test_sweep_is_deterministic(single):
    _, rows = single
    again = run_sweep(SETTINGS, default_scenarios([0, 86400]))
    strip = lambda rs: [{k: v for k, v in r.items() if k != "run_dir"} for r in rs]  # noqa: E731
    assert strip(again) == strip(rows)


def test_dashboard_sees_sweep(single):
    out, _ = single
    assert list_sweeps(out.parent) == [out]
    names = {r.name for r in list_runs(out.parent)}
    assert {"s/lat0", "s/lat1j", "s/sans-decalage-source-lat0"} <= names
    data = load_sweep(out)
    assert not data.multi_seed and len(data.comparison) == 3


# --- Plusieurs graines ------------------------------------------------------- #


def test_multi_seed(tmp_path):
    out = tmp_path / "m"
    detailed, agg = run_multi_seed(SETTINGS, default_scenarios([0, 3600]), [42, 43, 44], out)
    assert len(detailed) == 9 and {r["seed"] for r in detailed} == {42, 43, 44}
    assert [a["scenario"] for a in agg] == ["sans-decalage-source-lat0", "lat0", "lat1h"]
    base = next(a for a in agg if a["scenario"] == "lat0")
    assert base["return_diff_vs_baseline_mean"] == "0.00" and base["seeds"] == 3
    other = next(a for a in agg if a["scenario"] == "lat1h")
    assert other["return_diff_vs_baseline_std"] != ""
    assert {p.name for p in out.iterdir()} == {"comparison.csv", "comparison.json", "aggregate.csv", "aggregate.json"}
    data = load_sweep(out)
    assert data.multi_seed and data.seeds == 3


def test_multi_seed_keep_runs(tmp_path):
    out = tmp_path / "k"
    run_multi_seed(SETTINGS, [Scenario(0)], [42, 43], out, keep_runs=True)
    assert (out / "seed-42" / "lat0" / "summary.json").is_file()
    assert not (out / "seed-42" / "comparison.csv").exists()


def test_paired_difference_math():
    rows = [
        {
            "seed": s,
            "scenario": sc,
            "short": sc,
            "description": sc,
            "latency_seconds": 0,
            "latency": "0",
            "source_lag": "",
            "total_return_pct": str(r),
            "max_drawdown_pct": "1",
            "fills": 1,
            "rejections": 0,
            "kill_switch": "non",
        }
        for s, (a, b) in enumerate([(1, 2), (5, 7), (-3, -2)])
        for sc, r in (("lat0", a), ("lat1h", b))
    ]
    agg = {a["scenario"]: a for a in aggregate_rows(rows)}
    assert agg["lat1h"]["return_diff_vs_baseline_mean"] == "1.33"  # (1 + 2 + 1) / 3
    assert agg["lat1h"]["return_diff_vs_baseline_std"] == "0.58"
    assert agg["lat1h"]["return_diff_vs_baseline_t"] == "4.00"


# --- CLI --------------------------------------------------------------------- #


def test_cli_sweep_single(tmp_path, capsys):
    assert main(["sweep-latency", "--latencies", "0,4h", "--output", str(tmp_path), "--run-name", "x"]) == 0
    out = capsys.readouterr().out
    assert "0 · trade d'origine" in out and "4h · publication" in out and "une seule graine" in out
    assert (tmp_path / "x" / "comparison.csv").is_file()
    assert main(["sweep-latency", "--output", str(tmp_path), "--run-name", "x"]) == 1


def test_cli_sweep_multi_seed(tmp_path, capsys):
    assert (
        main(
            [
                "sweep-latency",
                "--latencies",
                "0,1h",
                "--seeds",
                "42-43",
                "--no-instant-copy",
                "--output",
                str(tmp_path),
                "--run-name",
                "m",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "2 graines" in out and "référence" in out and "Écart apparié" in out
    assert (tmp_path / "m" / "aggregate.csv").is_file()


@pytest.mark.parametrize("args", [["--latencies", "1 semaine"], ["--seeds", "abc"]])
def test_cli_sweep_bad_input(tmp_path, capsys, args):
    assert main(["sweep-latency", *args, "--output", str(tmp_path)]) == 1
    assert "ERREUR" in capsys.readouterr().err


def test_dashboard_latency_view(single):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    out, _ = single
    at = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=60)
    at.run()
    at.sidebar.text_input[0].set_value(str(out.parent)).run()
    at.sidebar.radio[0].set_value("Impact de la latence").run()
    assert not at.exception, at.exception
    assert at.title[0].value == "Impact de la latence"
    assert any("une seule graine" in w.value.lower() for w in at.warning)


def test_sources_unchanged_by_wrapper_when_no_event():
    channel = sources_from_settings(SETTINGS)[0]
    assert WithoutSourceLag(channel).load() == channel.load()
