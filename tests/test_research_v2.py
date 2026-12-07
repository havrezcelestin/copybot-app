"""Recherche du protocole v2 (étape 4, annexe A3). Données synthétiques. AUCUN appel réseau."""

import shutil
import socket
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from copybot.backtest import research_v2 as rv2
from copybot.backtest.models import Candle
from copybot.backtest.research_v2 import (
    Costs,
    Engine,
    ProtocolV2,
    render_markdown,
    run_research_v2,
    stitch,
    verdict,
    walk_forward_v2,
)
from copybot.cli import main
from tests.test_phase3 import random_candles

D = Decimal
UTC = timezone.utc
T0 = datetime(2023, 1, 2, tzinfo=UTC)
DAY = timedelta(days=1)
ROOT = Path(__file__).resolve().parents[1]
SYMS = ("A/USDT", "B/USDT", "C/USDT")
SMALL = replace(
    ProtocolV2(),
    symbols=SYMS,
    dev_end=T0 + 800 * DAY,
    holdout_end=T0 + 900 * DAY,
    train_bars=250,
    test_bars=100,
    step_bars=100,
    min_train_trades=3,
)
ENGINE = Engine(D("0.000001"), D(5))
BASE = Costs(D("0.1"), D(5))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("appel réseau interdit pendant les tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def full_data():
    return {
        "A/USDT": random_candles(900, seed=1, start=T0),
        "B/USDT": random_candles(900, seed=2, start=T0, price=50.0),
        "C/USDT": random_candles(600, seed=3, start=T0 + 300 * DAY, price=10.0),  # paire arrivée plus tard
    }


def dev_only(data, end=SMALL.dev_end):
    return {s: [c for c in cs if c.ts < end] for s, cs in data.items()}


@pytest.fixture(scope="module")
def report():
    return run_research_v2(dev_only(full_data()), SMALL, ENGINE, load_holdout=None)


# --------------------------------------------------------------------------- protocole


def test_protocol_values_are_the_preregistered_ones():
    p = ProtocolV2()
    assert p.conforms() and not SMALL.conforms()
    assert p.exchange == "binance" and p.symbols == ("BTC/USDT", "ETH/USDT", "SOL/USDT")
    assert (p.train_bars, p.test_bars, p.step_bars, p.min_train_trades) == (730, 182, 182, 10)
    assert p.dev_end == datetime(2025, 12, 1, tzinfo=UTC) and p.holdout_end == datetime(2026, 12, 1, tzinfo=UTC)
    assert (p.fee_pct, p.slippage_bps, p.stress_multipliers) == (D("0.1"), D(5), (2, 3))
    assert (p.max_dd_vs_basket, p.max_dd_pct, p.min_profit_factor, p.min_trades) == (D("0.60"), D(35), 1.2, 100)
    assert p.min_stable_share == D(2) / D(3) and p.min_holdout_sharpe == 0.5
    assert BASE.times(3) == Costs(D("0.3"), D(15))


def test_verdict_rules():
    def crit(*ok_ids):
        return {f"{i}_x": {"ok": i in ok_ids} for i in range(1, 11)}

    assert verdict(crit(*range(1, 11))) == "Retenue"
    assert verdict(crit(1, 3, 5, 6, 8)) == "Prometteuse"
    assert verdict(crit(*range(1, 10))) == "Prometteuse"  # 1 à 9 sans la réserve
    assert verdict(crit(1, 3, 5, 6)) == "Rejetée"
    assert verdict(crit()) == "Rejetée"


# --------------------------------------------------------------------------- fenêtres


def test_walk_forward_pairs_entry_and_chaining():
    data = dev_only(full_data())
    periods = walk_forward_v2(data, "trend_ma", SMALL, BASE, ENGINE, fixed={"n": "100", "k": "2.5"}, with_basket=True)
    assert len(periods) == 5  # débuts 0, 100, 200, 300, 400 : 400 + 350 ≤ 800
    for x in periods:
        # Une paire prend part à une fenêtre si elle a une bougie au début de l'apprentissage (A3, point 2).
        expected = [s for s in SYMS if data[s][0].ts <= x.train_from]
        assert x.pairs == expected
        assert len(x.values) == len(x.basket_values) == 101
    assert [len(x.pairs) for x in periods] == [2, 2, 2, 3, 3]  # C entre quand l'apprentissage commence après lui
    for a, b in zip(periods, periods[1:]):
        assert b.values[0] == a.values[-1] and b.basket_values[0] == a.basket_values[-1]  # capital enchaîné
    curve = stitch([x.values for x in periods])
    assert len(curve) == 5 * 100 + 1 and curve[0] == SMALL.initial_capital


def test_walk_forward_selection_uses_training_only_and_no_future():
    data = dev_only(full_data())
    base = walk_forward_v2(data, "breakout", SMALL, BASE, ENGINE)
    cut = T0 + 550 * DAY
    altered = {
        s: [c if c.ts <= cut else Candle(c.ts, c.open * 3, c.high * 3, c.low * 3, c.close * 3, c.volume) for c in cs]
        for s, cs in data.items()
    }
    other = walk_forward_v2(altered, "breakout", SMALL, BASE, ENGINE)
    done = [i for i, x in enumerate(base) if x.test_to + DAY <= cut]
    assert done  # au moins une période entièrement avant la coupure
    for i in done:
        assert base[i].params == other[i].params and base[i].values == other[i].values


def test_no_params_means_cash():
    data = dev_only(full_data())
    strict = replace(SMALL, min_train_trades=10_000)
    periods = walk_forward_v2(data, "pullback", strict, BASE, ENGINE)
    assert all(x.params is None and x.values == [SMALL.initial_capital] * 101 for x in periods)


# --------------------------------------------------------------------------- protocole complet


def test_report_structure(report):
    assert not report["protocol_conforms"] and report["test_periods"] == 5 and not report["holdout_read"]
    assert [f["family"] for f in report["families"]] == ["trend_ma", "breakout", "pullback", "tsmom_vol"]
    assert sum(len(f["frozen"]) for f in report["families"]) == 19
    for f in report["families"]:
        assert set(f["criteria"]) == set(rv2.LABELS)
        assert f["verdict"] == verdict(f["criteria"])
        assert f["criteria"]["10_holdout"]["ok"] is False and f["holdout"] is None
        assert set(f["stress"]) == {"x2", "x3"}
    md = render_markdown(report)
    assert "NON CONFORME" in md and "Réserve finale" in md and report["conclusion"] in md


def test_holdout_candles_are_refused_in_development():
    with pytest.raises(ValueError, match="réserve finale"):
        run_research_v2(full_data(), SMALL, ENGINE)
    with pytest.raises(ValueError, match="famille inconnue"):
        run_research_v2(dev_only(full_data()), SMALL, ENGINE, families=["magie"])
    with pytest.raises(ValueError, match="manquantes"):
        run_research_v2({"A/USDT": dev_only(full_data())["A/USDT"]}, SMALL, ENGINE)


def test_holdout_read_only_if_1_to_9_pass_and_only_once(tmp_path, monkeypatch):
    calls = []

    def loader():
        calls.append(1)
        return {s: [c for c in cs if c.ts < SMALL.holdout_end] for s, cs in full_data().items()}

    log = tmp_path / "v2_holdout.md"
    # 1. Critères réels (données aléatoires) : s'ils échouent, la réserve n'est pas lue.
    rep0 = run_research_v2(
        dev_only(full_data()), SMALL, ENGINE, families=["trend_ma"], load_holdout=loader, holdout_log=log
    )
    passed = all(v["ok"] for k, v in rep0["families"][0]["criteria"].items() if k != "10_holdout")
    assert (calls == [1]) == passed and rep0["holdout_read"] == passed
    if passed:  # cas improbable sur des données aléatoires : on repart d'un journal vierge
        calls.clear()
        log.unlink()

    # 2. Critères 1 à 9 forcés à « rempli » : la réserve est lue UNE fois et journalisée.
    def all_ok(study, p, trials):
        return {k: {"ok": True, "value": "forcé", "threshold": "—"} for k in rv2.LABELS if k != "10_holdout"}

    monkeypatch.setattr(rv2, "evaluate", all_ok)
    rep = run_research_v2(
        dev_only(full_data()), SMALL, ENGINE, families=["trend_ma"], load_holdout=loader, holdout_log=log
    )
    assert calls == [1] and rep["holdout_read"]
    fam = rep["families"][0]
    assert fam["holdout"]["from"] == SMALL.dev_end.date().isoformat()
    assert fam["criteria"]["10_holdout"]["ok"] == fam["holdout"]["ok"]
    assert "| trend_ma |" in log.read_text(encoding="utf-8")
    # 3. Deuxième passage : refus, la réserve n'est PAS relue.
    rep2 = run_research_v2(
        dev_only(full_data()), SMALL, ENGINE, families=["trend_ma"], load_holdout=loader, holdout_log=log
    )
    assert calls == [1] and not rep2["holdout_read"]
    assert "déjà utilisée" in rep2["families"][0]["criteria"]["10_holdout"]["value"]


# --------------------------------------------------------------------------- commande


def test_cli_v2_refuses_modified_preregistration(tmp_path, capsys):
    docs = tmp_path / "docs"
    docs.mkdir()
    shutil.copy(ROOT / "docs" / "phase3_preregistration_v2.md", docs / "phase3_preregistration_v2.md")
    with (docs / "phase3_preregistration_v2.md").open("a", encoding="utf-8") as fh:
        fh.write("\nSeuil assoupli.\n")
    assert main(["research", "--protocol", "v2", "--docs-dir", str(docs), "--db", str(tmp_path / "x.duckdb")]) == 1
    assert "MODIFIÉE" in capsys.readouterr().err
    assert main(["research", "--protocol", "v2", "--docs-dir", str(tmp_path / "vide")]) == 1


def test_cli_v2_refuses_any_override(tmp_path, capsys):
    for extra in (["--train-bars", "100"], ["--dev-end", "2026-06-01"], ["--allow-holdout-rerun"]):
        assert main(["research", "--protocol", "v2", "--db", str(tmp_path / "x.duckdb"), *extra]) == 1
        assert "aucune modification" in capsys.readouterr().err
    assert main(["research", "--protocol", "v2", "--db", str(tmp_path / "absente.duckdb")]) == 1
    assert "introuvable" in capsys.readouterr().err
