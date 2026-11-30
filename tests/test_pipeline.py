import csv
import json
import os
import subprocess
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from copybot.cli import main
from copybot.config import load_settings
from copybot.eyes import ChannelMockSource
from copybot.market.price_feed import BarPriceFeed
from copybot.models import Action
from copybot.models import RejectReason as R
from copybot.pipeline import Pipeline, run_simulation
from copybot.tracking.export import export_run
from copybot.tracking.ledger import Ledger, read_journal
from copybot.tracking.metrics import compute_metrics
from tests.helpers import T0, H, bar, make_settings

D = Decimal
ROOT = Path(__file__).resolve().parents[1]
SETTINGS = load_settings()


@pytest.fixture(scope="module")
def sample_run():
    return run_simulation(SETTINGS)


def raw(result, staged):
    """Texte (ou JSON) du signal d'origine d'un refus."""
    sigs, intents = result.signals_by_id, result.intents
    sid = staged.rejection.subject_id
    sig = sigs.get(sid) or (sigs.get(intents[sid].signal_id) if sid in intents else None)
    return sig.payload


# =========================================================================== #
# Simulation complète sur les données d'exemple
# =========================================================================== #


def test_channel_scenarios_end_as_announced(sample_run):
    outcomes = {
        (raw(sample_run, s), s.stage, s.rejection.reason)
        for s in sample_run.rejections
        if isinstance(raw(sample_run, s), str)
    }
    expected = {
        ("🚀 Achat $NVDA 1000 $ SL 120", "ingestion", R.DUPLICATE),
        ("achète un peu d'Apple", "parser", R.AMBIGUOUS),
        ("BUY MSFT 5 actions", "risk", R.POSITION_LIMIT),
        ("SHORT TSLA 10 actions", "parser", R.SHORT_NOT_ALLOWED),
        ("BUY GME 10 actions", "parser", R.SYMBOL_NOT_ALLOWED),
        ("SELL AMZN 2 actions", "risk", R.NO_POSITION),
        ("BUY TSLA 1500 $ SL 300", "risk", R.INVALID_STOP),
        ("BUY SPY 5000 $", "risk", R.ORDER_LIMIT),
        ("BUY AAPL 10", "parser", R.AMBIGUOUS),
        ("SELL AAPL 20 actions", "risk", R.EXCEEDS_HOLDING),
        ("maybe buy AMZN?", "parser", R.AMBIGUOUS),
        ("SELL MSFT 1 action SL 380", "parser", R.INVALID_STOP),
        ("Vente AMZN 1000 €", "parser", R.INVALID_SIZE),
    }
    assert expected <= outcomes


def test_every_signal_has_exactly_one_outcome(sample_run):
    r = sample_run
    early = len(r.rejections_at("ingestion")) + len(r.rejections_at("parser"))
    assert len(r.signals) == early + len(r.intents)
    assert len(r.intents) == len(r.rejections_at("risk")) + len(r.orders)
    signal_fills = [f for f in r.fills if f.order_id in r.orders]
    assert len(r.orders) == len(signal_fills) + len(r.rejections_at("broker")) + len(r.broker.pending_orders)


def test_invariants_no_leverage_no_short(sample_run):
    b = sample_run.broker
    assert all(p.cash >= 0 for p in b.equity_curve)
    assert all(p.quantity >= 0 for p in b.positions.values())
    # rejouer les exécutions : on ne vend jamais plus que ce qu'on a
    held: dict[str, Decimal] = {}
    for f in b.fills:
        held[f.symbol] = held.get(f.symbol, D(0)) + (f.quantity if f.action is Action.BUY else -f.quantity)
        assert held[f.symbol] >= 0


def test_pnl_identity(sample_run):
    m = compute_metrics(sample_run)
    gain = D(m["final_equity"]) - D(m["initial_capital"])
    assert abs(gain - (D(m["realized_pnl"]) + D(m["unrealized_pnl"]))) <= D("0.02")  # arrondis au centime


def test_sample_run_has_stops_and_delayed_copies(sample_run):
    m = compute_metrics(sample_run)
    assert m["counts"]["stop_loss_fills"] >= 1
    assert set(m["counts"]["signals_by_source"]) == {"CHANNEL", "DISCLOSURE", "PORTFOLIO"}
    kinds = {
        sample_run.signals_by_id[sample_run.intents[o.intent_id].signal_id].kind.value
        for o in sample_run.orders.values()
    }
    assert kinds == {"CHANNEL", "DISCLOSURE", "PORTFOLIO"}


def test_run_is_reproducible():
    a, b = run_simulation(SETTINGS), run_simulation(SETTINGS)
    assert [(f.id, f.price, f.fees, f.filled_at) for f in a.fills] == [
        (f.id, f.price, f.fees, f.filled_at) for f in b.fills
    ]
    assert a.broker.equity_curve == b.broker.equity_curve
    strip = lambda recs: [(r["type"], r["time"], r["data"]) for r in recs]  # noqa: E731
    assert strip(a.ledger.records) == strip(b.ledger.records)


def test_latency_is_applied():
    data = SETTINGS.model_dump(mode="json")
    data["execution"]["latency_seconds"] = 3600
    from copybot.config import settings_from_dict

    res = run_simulation(settings_from_dict(data))
    for f in res.fills:
        if f.order_id in res.orders:
            o = res.orders[f.order_id]
            assert f.filled_at - o.requested_at == timedelta(hours=1)


# =========================================================================== #
# Scénarios ciblés (prix construits à la main)
# =========================================================================== #


def mini_pipeline(tmp_path, lines, prices, **sections):
    channel = tmp_path / "c.txt"
    channel.write_text("\n".join(lines) + "\n", encoding="utf-8")
    sections.setdefault("risk", {}).update({"max_order_notional": "10000", "max_position_pct": "100"})
    settings = make_settings(**sections)
    feed = BarPriceFeed(bar(T0 + i * H, p) for i, p in enumerate(prices))
    return Pipeline(settings, feed=feed, sources=[ChannelMockSource("c", channel)])


def test_kill_switch_logged_and_blocks_buys(tmp_path):
    p = mini_pipeline(
        tmp_path,
        [
            "2026-01-05T14:30:00Z | BUY AAPL 90 actions",
            "2026-01-05T17:30:00Z | BUY AAPL 1 action",
            "2026-01-05T17:30:00Z | SELL AAPL 10 actions",
        ],
        [100, 80, 70, 72, 75],
    )
    res = p.run()
    [kill] = res.ledger.of_type("kill_switch")
    assert kill["time"] == (T0 + 2 * H).isoformat() and D(kill["data"]["drawdown_pct"]) == 27
    assert [r.reason for r in res.rejections_at("risk")] == [R.KILL_SWITCH]
    assert [f.action for f in res.fills] == [Action.BUY, Action.SELL]  # la vente reste permise


def test_signals_outside_price_period(tmp_path):
    p = mini_pipeline(
        tmp_path,
        [
            "2026-01-01T10:00:00Z | BUY AAPL 1 action",
            "2026-01-05T15:30:00Z | BUY AAPL 1 action SL 90",
            "2026-02-01T10:00:00Z | BUY AAPL 2 actions",
        ],
        [100, 100],
    )
    res = p.run()
    reasons = [(s.stage, s.rejection.reason) for s in res.rejections]
    assert reasons == [("ingestion", R.STALE_SIGNAL), ("ingestion", R.NO_PRICE)]
    assert len(res.fills) == 1


def test_broker_rejection_after_latency_is_tracked(tmp_path):
    p = mini_pipeline(
        tmp_path, ["2026-01-05T14:30:00Z | BUY AAPL 90 actions"], [100, 200], execution={"latency_seconds": 3600}
    )
    res = p.run()
    assert [(s.stage, s.rejection.reason) for s in res.rejections] == [("broker", R.INSUFFICIENT_CASH)]
    assert res.fills == [] and res.broker.cash == D(10000)


# =========================================================================== #
# Journal JSONL et exports
# =========================================================================== #


def test_ledger_is_append_only(tmp_path):
    path = tmp_path / "journal.jsonl"
    with Ledger(path) as led:
        led.log("signal", T0, {"texte": "achète"})
    with pytest.raises(FileExistsError):
        Ledger(path)
    with pytest.raises(ValueError):
        Ledger().log("inconnu", T0, {})


def test_journal_and_exports(tmp_path):
    run_dir = tmp_path / "run"
    with Ledger(run_dir / "journal.jsonl") as led:
        res = run_simulation(SETTINGS, ledger=led)
    files = export_run(res, run_dir)

    journal = read_journal(run_dir / "journal.jsonl")
    assert journal[0]["type"] == "run_start" and journal[-1]["type"] == "run_end"
    assert journal[0]["data"]["mode"] == "paper"
    assert [r["seq"] for r in journal] == list(range(1, len(journal) + 1))
    assert [r["time"] for r in journal] == sorted(r["time"] for r in journal)
    text = (run_dir / "journal.jsonl").read_text(encoding="utf-8")
    assert "achète un peu d'Apple" in text and "\\u00e8" not in text  # accents non échappés
    counts = {t: sum(r["type"] == t for r in journal) for t in ("signal", "intent", "order", "fill", "rejection")}
    assert counts == {
        "signal": 53,
        "intent": len(res.intents),
        "order": len(res.orders),
        "fill": len(res.fills),
        "rejection": len(res.rejections),
    }

    summary = json.loads(files["summary"].read_text(encoding="utf-8"))
    assert summary["mode"] == "paper" and summary["settings"]["simulation"]["seed"] == 42

    def read(name):
        raw_bytes = (run_dir / name).read_bytes()
        assert raw_bytes.startswith(b"\xef\xbb\xbf")  # BOM UTF-8 pour Excel
        with (run_dir / name).open(encoding="utf-8-sig", newline="") as fh:
            return list(csv.DictReader(fh))

    orders = read("orders.csv")
    assert len(orders) == len(res.orders)
    assert {o["status"] for o in orders} <= {"FILLED", "REJECTED", "PENDING"}
    assert all(o["source"] for o in orders)
    fills = read("fills.csv")
    assert {f["origin"] for f in fills} == {"SIGNAL", "STOP_LOSS"}
    rej = read("rejections.csv")
    assert any(r["raw_signal"] == "Vente AMZN 1000 €" for r in rej)
    assert any("Déclarant fictif" in r["raw_signal"] for r in rej)
    curve = read("equity_curve.csv")
    assert len(curve) == len(res.broker.equity_curve)
    assert curve[0]["equity"] == "10000.0000"
    assert all(D(row["cash"]) >= 0 for row in curve)
    read("positions.csv")


# =========================================================================== #
# CLI (dont l'encodage UTF-8 sous Windows)
# =========================================================================== #


def test_cli_run(tmp_path, capsys):
    assert main(["run", "--output", str(tmp_path), "--run-name", "r1", "--latency", "60"]) == 0
    out = capsys.readouterr().out
    assert "Résumé de la simulation" in out and "Capital final" in out
    summary = json.loads((tmp_path / "r1" / "summary.json").read_text(encoding="utf-8"))
    assert summary["latency_seconds"] == 60
    # même nom = refus (le journal n'est jamais écrasé)
    assert main(["run", "--output", str(tmp_path), "--run-name", "r1"]) == 1
    assert "existe déjà" in capsys.readouterr().err


def test_cli_rejects_negative_latency(tmp_path, capsys):
    with pytest.raises(SystemExit):
        main(["run", "--latency", "-5", "--output", str(tmp_path)])


def _subprocess(args):
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    if sys.platform == "win32":
        env["PYTHONIOENCODING"] = "cp1252"  # simule une console Windows historique
    return subprocess.run(
        [sys.executable, "-m", "copybot.cli", *args], capture_output=True, env=env, cwd=ROOT, timeout=120
    )


def test_cli_output_is_utf8_even_with_legacy_console_encoding(tmp_path):
    proc = _subprocess(["run", "--output", str(tmp_path), "--run-name", "enc"])
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    out = proc.stdout.decode("utf-8")  # lève une erreur si la sortie n'est pas de l'UTF-8
    assert "Résumé" in out and "→" in out and "─" in out


def test_cli_errors_are_utf8(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text('[simulation]\nmode = "live"\n', encoding="utf-8")
    proc = _subprocess(["check-config", "--config", str(bad)])
    assert proc.returncode == 1
    assert "refusé" in proc.stderr.decode("utf-8")
