"""Protocole v3 : moteur d'allocation, registre d'essais, exploration, gel, réserve. AUCUN appel réseau."""

import json
import shutil
import socket
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from copybot.backtest import research_v3 as rv3
from copybot.backtest.allocation import (
    AbsMomentum,
    BtcAndTrend,
    BtcFilter,
    ConstantExposure,
    RelMomentum,
    Series,
    TrendPerPair,
    VolTarget,
    cap_weights,
    run_allocation,
    v3_candidates,
)
from copybot.backtest.models import Candle
from copybot.backtest.trials import GENESIS, RegistryError, TrialRegistry
from copybot.cli import main
from copybot.doctor import FAIL, OK, PREREG_V3_SHA256, check_protocol_v3, normalized_sha256
from tests.test_phase3 import random_candles

D = Decimal
UTC = timezone.utc
T0 = datetime(2022, 1, 3, tzinfo=UTC)
DAY = timedelta(days=1)
ROOT = Path(__file__).resolve().parents[1]
ZERO_COSTS = dict(fee_pct=D(0), slippage_bps=D(0), quantity_step=D("0.00000001"), min_notional=D(0))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("appel réseau interdit pendant les tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def series(prices, start=T0):
    return [Candle(start + i * DAY, *(D(str(p)),) * 4, D(1)) for i, p in enumerate(prices)]


# --------------------------------------------------------------------------- indicateurs et bornes


def test_series_indicators_by_hand():
    s = Series(series([1, 2, 3, 4, 8]))
    assert s.sma(2, 3) == D(2) and s.sma(4, 2) == D(6) and s.sma(1, 3) is None
    assert s.ret(4, 1) == D(1) and s.ret(4, 4) == D(7) and s.ret(0, 1) is None
    flat = Series(series([5] * 40))
    assert flat.vol(39, 30) == 0.0 and flat.vol(10, 30) is None


def test_cap_weights():
    assert cap_weights({"A": D(1)}, 1) == {"A": D(1)}  # une seule paire utilisable : 100 % permis
    assert cap_weights({"A": D(1)}, 2) == {"A": D("0.5")}
    w = cap_weights({"A": D("0.5"), "B": D("0.5"), "C": D("0.5")}, 3)
    assert D("0.9999999") < sum(w.values()) <= 1 and w["A"] == w["B"] == w["C"]  # 3 × 1/3 en Decimal
    assert cap_weights({"A": D(-1), "B": D(0)}, 2) == {}


def test_candidates_are_unique_and_counted():
    keys = [c.key() for c in v3_candidates()]
    assert len(keys) == len(set(keys)) == 58
    assert "vol_target(base=trend_pair(n=100), target=0.3)" in keys


# --------------------------------------------------------------------------- moteur


def two_pairs(n=260, jump_at=None):
    a = [100] * n
    if jump_at is not None:
        a = [100] * jump_at + [200] * (n - jump_at)
    return {"BTC/USDT": series(a), "ETH/USDT": series([50] * n)}


def test_constant_exposure_and_rebalance_by_hand():
    data = two_pairs(260, jump_at=240)
    start = T0 + 230 * DAY
    r = run_allocation(
        data, ConstantExposure("1"), start=start, end=T0 + 260 * DAY, initial_capital=D(1000), **ZERO_COSTS
    )
    # Décision à la clôture du 229e jour (deux paires utilisables, 50 % chacune) → achat à l'ouverture du 230e.
    # Jour 240 : BTC double → 2/3 contre 1/3, écart > 2 points → retour à 50/50 à l'ouverture du jour 241.
    assert r.values[0] == D(1000) and r.values[10] == D(1000) and r.values[11] == D(1500)
    assert r.holdings == {"BTC/USDT": D("3.75"), "ETH/USDT": D(15)}
    assert r.orders == 4 and r.cash == 0 and r.final_equity == D(1500)


def test_pair_usable_from_201st_candle_and_no_trade_below_threshold():
    data = {"BTC/USDT": series([100] * 260), "ETH/USDT": series([50] * 60, start=T0 + 200 * DAY)}
    r = run_allocation(
        data, ConstantExposure("1"), start=T0 + 210 * DAY, end=T0 + 260 * DAY, initial_capital=D(1000), **ZERO_COSTS
    )
    assert r.holdings == {"BTC/USDT": D(10)}  # ETH n'a que 60 bougies : jamais utilisable, BTC seul à 100 %
    assert r.orders == 1


def test_signal_at_close_executes_next_open():
    prices = [100] * 210 + [90] * 10 + [120] * 20  # BTC repasse au-dessus de sa moyenne le jour 220
    data = {"BTC/USDT": series(prices)}
    r = run_allocation(
        data, BtcFilter(20), start=T0 + 205 * DAY, end=T0 + 240 * DAY, initial_capital=D(1000), **ZERO_COSTS
    )
    # Jours 205-209 : 100 = moyenne → hors marché ; 210-219 : 90 < moyenne ; 220 : 120 > moyenne (clôture)
    # → achat à l'ouverture du jour 221, au prix 120. La valeur reste 1 000 (prix constant ensuite).
    assert r.orders == 1 and r.holdings == {"BTC/USDT": D("8.33333333")}  # 1 000 / 120 au pas de 1e-8
    assert r.cash == D("0.0000004") and all(v == D(1000) for v in r.values)


def test_costs_are_paid_and_cash_never_negative():
    data = {s: random_candles(400, seed=i + 1, start=T0) for i, s in enumerate(("BTC/USDT", "ETH/USDT"))}
    for strat in (TrendPerPair(20), AbsMomentum(14), RelMomentum(14, 1), VolTarget(BtcFilter(20), "0.3")):
        r = run_allocation(
            data,
            strat,
            start=T0 + 250 * DAY,
            end=T0 + 400 * DAY,
            initial_capital=D(10000),
            fee_pct=D("0.1"),
            slippage_bps=D(5),
        )
        assert r.cash >= 0 and (r.orders == 0 or r.fees > 0)
        assert len(r.values) == 151


def test_allocation_no_lookahead():
    data = {s: random_candles(500, seed=i + 7, start=T0) for i, s in enumerate(("BTC/USDT", "ETH/USDT", "SOL/USDT"))}
    cut = T0 + 380 * DAY
    future = {
        s: [c if c.ts <= cut else Candle(c.ts, c.open * 3, c.high * 3, c.low * 3, c.close * 3, c.volume) for c in cs]
        for s, cs in data.items()
    }
    for strat in v3_candidates()[::5] + [BtcAndTrend(100, 20)]:
        kw = dict(
            start=T0 + 250 * DAY, end=T0 + 500 * DAY, initial_capital=D(10000), fee_pct=D("0.1"), slippage_bps=D(5)
        )
        a, b = run_allocation(data, strat, **kw), run_allocation(future, strat, **kw)
        k = next(i for i, t in enumerate(a.times) if t > cut)
        assert a.values[:k] == b.values[:k], strat.key()


# --------------------------------------------------------------------------- registre


def test_registry_chain_and_tamper_detection(tmp_path):
    reg = TrialRegistry(tmp_path / "t.jsonl")
    assert reg.count() == 0 and reg.head() == GENESIS
    r1 = reg.append("a", {"x": 1.5})
    r2 = reg.append("b", {"x": -2})
    assert reg.count() == 2 and r2["prev"] == r1["hash"] and reg.head() == r2["hash"]
    with pytest.raises(RegistryError, match="déjà inscrit"):
        reg.append("a", {})
    lines = reg.path.read_text(encoding="utf-8").splitlines()
    reg.path.write_text(lines[0].replace("1.5", "9.5") + "\n" + lines[1] + "\n", encoding="utf-8")
    with pytest.raises(RegistryError, match="modifié"):
        reg.verify()
    reg.path.write_text(lines[1] + "\n", encoding="utf-8")  # 1re ligne effacée
    with pytest.raises(RegistryError, match="numéro"):
        reg.verify()


# --------------------------------------------------------------------------- protocole complet

SMALL = replace(
    rv3.ProtocolV3(),
    measure_start=T0 + 300 * DAY,
    second_half=T0 + 500 * DAY,
    dev_end=T0 + 700 * DAY,
    holdout_end=T0 + 800 * DAY,
    min_orders=1,
)
ENGINE = rv3.Engine()


def full_data():
    return {
        "BTC/USDT": random_candles(800, seed=11, start=T0),
        "ETH/USDT": random_candles(800, seed=12, start=T0, price=50.0),
        "SOL/USDT": random_candles(500, seed=13, start=T0 + 300 * DAY, price=10.0),
    }


def dev_only(d, end=SMALL.dev_end):
    return {s: [c for c in cs if c.ts < end] for s, cs in d.items()}


@pytest.fixture
def docs(tmp_path, monkeypatch):
    d = tmp_path / "docs"
    (d / "results").mkdir(parents=True)
    shutil.copy(ROOT / "docs" / "phase3_preregistration_v3.md", d / "phase3_preregistration_v3.md")
    frozen = [{"daily_sharpe": 0.01 * i} for i in range(19)]
    (d / "results" / "phase3_v2_research_report.json").write_text(
        json.dumps({"families": [{"frozen": frozen}]}), encoding="utf-8"
    )
    small = [ConstantExposure("1"), TrendPerPair(20), BtcFilter(50), AbsMomentum(30), RelMomentum(30, 1)]
    monkeypatch.setattr(rv3, "v3_candidates", lambda: small)
    return rv3.Paths(d)


def test_explore_registers_every_trial_once(docs):
    recs = rv3.explore(dev_only(full_data()), SMALL, ENGINE, docs)
    assert [r["key"] for r in recs] == [c.key() for c in rv3.v3_candidates()]
    assert rv3.explore(dev_only(full_data()), SMALL, ENGINE, docs) == recs  # rien n'est relancé ni réinscrit
    d = recs[0]["data"]
    assert {"return_pct", "max_drawdown_pct", "sharpe", "daily_sharpe", "orders", "return_x3_pct"} <= set(d)
    with pytest.raises(ValueError, match="réserve finale"):
        rv3.explore(full_data(), SMALL, ENGINE, docs)


def test_judge_counts_all_trials_and_freeze_closes_registry(docs):
    rv3.explore(dev_only(full_data()), SMALL, ENGINE, docs)
    j = rv3.judge(dev_only(full_data()), SMALL, ENGINE, docs)
    assert j["n_trials"] == 19 + 5 and j["v3_trials"] == 5
    for row in j["rows"]:
        assert set(row["criteria"]) == {"F1", "F2", "F3", "F4", "F5", "F6"}
        assert row["passed"] == all(row["criteria"].values())
    assert j["finalists"] == [x["key"] for x in sorted(j["rows"], key=lambda x: (-x["dsr"], x["n"])) if x["passed"]][:3]
    md = rv3.render_markdown(j, SMALL)
    assert "NON CONFORME" in md and "Tous les essais" in md
    rv3.freeze(j, docs)
    assert rv3.read_freeze(docs)["registry_head"] == j["registry_head"]
    with pytest.raises(ValueError, match="registre est fermé"):
        rv3.explore(dev_only(full_data()), SMALL, ENGINE, docs)
    with pytest.raises(ValueError, match="déjà gelés"):
        rv3.freeze(j, docs)


def test_holdout_guards_and_single_use(docs, monkeypatch):
    with pytest.raises(ValueError, match="non gelés"):
        rv3.holdout(full_data(), SMALL, ENGINE, docs)
    rv3.explore(dev_only(full_data()), SMALL, ENGINE, docs)
    j = rv3.judge(dev_only(full_data()), SMALL, ENGINE, docs)
    j["finalists"] = ["trend_pair(n=20)"]  # finaliste forcé pour tester le chemin de la réserve
    rv3.freeze(j, docs)
    monkeypatch.setattr(rv3, "code_sha256", lambda: "autre")
    with pytest.raises(ValueError, match="code des stratégies a changé"):
        rv3.holdout(full_data(), SMALL, ENGINE, docs)
    monkeypatch.undo()
    monkeypatch.setattr(rv3, "v3_candidates", lambda: [TrendPerPair(20)])
    out = rv3.holdout(full_data(), SMALL, ENGINE, docs)
    assert len(out) == 1 and set(out[0]["criteria"]) == {"H1", "H2", "H3", "H4"}
    assert out[0]["validated"] == all(out[0]["criteria"].values())
    assert "`trend_pair(n=20)`" in docs.holdout_log.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="déjà utilisée"):
        rv3.holdout(full_data(), SMALL, ENGINE, docs)


def test_holdout_refused_without_finalist_or_after_registry_change(docs):
    rv3.explore(dev_only(full_data()), SMALL, ENGINE, docs)
    j = rv3.judge(dev_only(full_data()), SMALL, ENGINE, docs)
    j["finalists"] = []
    rv3.freeze(j, docs)
    assert "Aucun finaliste" in docs.finalists.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="aucun finaliste"):
        rv3.holdout(full_data(), SMALL, ENGINE, docs)
    TrialRegistry(docs.registry).append("ajout tardif", {})
    with pytest.raises(ValueError, match="registre a changé"):
        rv3.holdout(full_data(), SMALL, ENGINE, docs)


# --------------------------------------------------------------------------- garde-fous


def test_preregistration_v3_frozen_and_doctor(tmp_path):
    path = ROOT / "docs" / "phase3_preregistration_v3.md"
    assert normalized_sha256(path) == PREREG_V3_SHA256
    text = path.read_text(encoding="utf-8")
    assert "PRÉ-INSCRIPTION" in text and "**≥ 0,95**" in text and "**p < 0,05**" in text
    docs = tmp_path / "docs"
    (docs / "results").mkdir(parents=True)
    (docs / "phase3_preregistration_v3.md").write_text(text.replace("**≥ 0,95**", "**≥ 0,50**"), encoding="utf-8")
    checks = {c.name: c for c in check_protocol_v3(docs)}
    assert checks["pré-inscription"].status == FAIL and "INTACTE" in checks["réserve finale"].detail
    reg = TrialRegistry(docs / "results" / "phase3_v3_trials.jsonl")
    reg.append("a", {"x": 1})
    assert check_protocol_v3(docs)[1].status == OK
    reg.path.write_text(reg.path.read_text(encoding="utf-8").replace('"x":1', '"x":2'), encoding="utf-8")
    assert check_protocol_v3(docs)[1].status == FAIL


def test_cli_v3_refusals(tmp_path, capsys):
    docs = tmp_path / "docs"
    docs.mkdir()
    shutil.copy(ROOT / "docs" / "phase3_preregistration_v3.md", docs / "phase3_preregistration_v3.md")
    db = str(tmp_path / "x.duckdb")
    assert main(["research", "--protocol", "v3", "--docs-dir", str(docs), "--db", db]) == 1
    assert "--stage" in capsys.readouterr().err
    assert main(["research", "--protocol", "v3", "--stage", "explore", "--docs-dir", str(docs), "--families", "x"]) == 1
    assert "aucune modification" in capsys.readouterr().err
    with (docs / "phase3_preregistration_v3.md").open("a", encoding="utf-8") as fh:
        fh.write("\nSeuil assoupli.\n")
    assert main(["research", "--protocol", "v3", "--stage", "explore", "--docs-dir", str(docs), "--db", db]) == 1
    assert "MODIFIÉE" in capsys.readouterr().err
