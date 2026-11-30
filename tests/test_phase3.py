"""Phase 3 : indicateurs, stop relevable, 4 familles, enchaînement hors échantillon, protocole.
AUCUN appel réseau."""

import json
import math
import random
import socket
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pandas as pd
import pytest

pytest.importorskip("duckdb")

from copybot.backtest import (  # noqa: E402
    Backtester,
    Candle,
    EnterLong,
    RaiseStop,
    Strategy,
    research,  # noqa: E402
)
from copybot.backtest import indicators as ind  # noqa: E402
from copybot.backtest.metrics import compute_metrics  # noqa: E402
from copybot.backtest.models import History  # noqa: E402
from copybot.backtest.research import Protocol, evaluate_criteria, run_research, stitch, verdict  # noqa: E402
from copybot.backtest.strategy import STRATEGIES, build_strategy  # noqa: E402
from copybot.backtest.swing import PHASE3_FAMILIES  # noqa: E402
from copybot.backtest.walkforward import expand_grid, walk_forward  # noqa: E402
from copybot.cli import main  # noqa: E402
from copybot.config import BacktestConfig  # noqa: E402
from copybot.data.store import CandleStore  # noqa: E402

D = Decimal
UTC = timezone.utc
T0 = datetime(2022, 1, 1, tzinfo=UTC)
DAY = timedelta(days=1)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("appel réseau interdit pendant les tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def c(i, o, h, low, cl):
    return Candle(T0 + i * DAY, D(str(o)), D(str(h)), D(str(low)), D(str(cl)), D(1))


def flat(*closes):
    return [c(i, x, x, x, x) for i, x in enumerate(closes)]


def random_candles(n, seed=1, start=T0, drift=0.001, vol=0.03, price=100.0):
    rng = random.Random(seed)
    out, p = [], price
    for i in range(n):
        regime = 1 if (i // 150) % 2 == 0 else -1  # alternance de tendances : déclenche toutes les familles
        o = p
        cl = o * math.exp(rng.gauss(drift * regime, vol))
        h, low = max(o, cl) * (1 + abs(rng.gauss(0, vol / 2))), min(o, cl) * (1 - abs(rng.gauss(0, vol / 2)))
        out.append(Candle(start + i * DAY, *(D(f"{x:.4f}") for x in (o, h, low, cl)), D(1)))
        p = cl
    return out


def cfg(**kw):
    base = dict(
        initial_capital="10000",
        taker_fee_pct="0.1",
        maker_fee_pct="0.1",
        slippage_bps="5",
        quantity_step="0.00000001",
        min_notional="0",
    )
    base.update(kw)
    return BacktestConfig(**base)


def bt(cs, strategy, **kw):
    params = dict(
        timeframe="1d",
        initial_capital=D(10000),
        taker_fee_pct=D("0.1"),
        maker_fee_pct=D("0.1"),
        slippage_bps=D(5),
        quantity_step=D("0.00000001"),
        min_notional=D(0),
    )
    params.update(kw)
    return Backtester(cs, strategy, **params).run()


# =========================================================================== #
# Indicateurs : calculs manuels
# =========================================================================== #


def test_sma_manual():
    assert ind.sma([D(1), D(2), D(3), D(4), D(5)], 3) == [None, None, D(2), D(3), D(4)]


def test_atr_wilder_manual():
    cs = [c(0, 9, 10, 8, 9), c(1, 10, 11, 9, 10), c(2, 10, 12, 9, 11), c(3, 11, 11, 7, 8), c(4, 19, 20, 18, 19)]
    assert ind.true_range(cs) == [D(2), D(2), D(3), D(4), D(12)]  # bougie 4 : saut de 8 à 20 → |20 − 8| = 12
    atr = ind.atr_wilder(cs, 3)
    assert atr[:2] == [None, None]
    assert atr[2] == D(7) / 3  # (2 + 2 + 3) / 3
    assert atr[3] == (D(7) / 3 * 2 + 4) / 3  # = 26/9
    assert atr[4] == (atr[3] * 2 + 12) / 3  # = 160/27
    assert float(atr[4]) == pytest.approx(160 / 27)


def test_rsi_wilder_manual():
    closes = [D(x) for x in (10, 11, 10, 12, 11, 13)]  # variations : +1, −1, +2, −1, +2
    rsi = ind.rsi_wilder(closes, 3)
    assert rsi[:3] == [None, None, None]
    assert rsi[3] == D(75)  # hausses 1, baisses 1/3 → RS = 3 → 100 − 100/4
    assert float(rsi[4]) == pytest.approx(100 - 100 / (1 + (2 / 3) / (5 / 9)))  # 54,545…
    assert float(rsi[5]) == pytest.approx(75)  # hausses 10/9, baisses 10/27 → RS = 3
    assert ind.rsi_wilder([D(x) for x in (1, 2, 3, 4)], 3)[3] == D(100)  # aucune baisse
    assert ind.rsi_wilder([D(5)] * 4, 3)[3] == D(50)  # ni hausse ni baisse


def test_highest_lowest_previous_exclude_current():
    v = [D(x) for x in (1, 5, 3, 4, 2)]
    assert ind.highest_previous(v, 2) == [None, None, D(5), D(5), D(4)]
    assert ind.lowest_previous(v, 2) == [None, None, D(1), D(3), D(3)]


def test_rate_of_change_and_volatility_manual():
    assert ind.rate_of_change([D(100), D(110), D(121)], 2) == [None, None, D("0.21")]
    closes = [D(100), D(110), D(99), D("108.9")]
    vol = ind.realized_volatility(closes, 2, periods_per_year=1)
    expected = abs(math.log(1.1) - math.log(0.9)) / math.sqrt(2)  # écart-type échantillon de 2 rendements
    assert vol[:2] == [None, None]
    assert float(vol[2]) == pytest.approx(expected, rel=1e-12)
    annual = ind.realized_volatility(closes, 2)  # × √365
    assert float(annual[2]) == pytest.approx(expected * math.sqrt(365), rel=1e-12)


@pytest.mark.parametrize(
    "fn",
    [
        lambda cs: ind.sma([x.close for x in cs], 20),
        lambda cs: ind.atr_wilder(cs, 20),
        lambda cs: ind.rsi_wilder([x.close for x in cs], 3),
        lambda cs: ind.highest_previous([x.high for x in cs], 55),
        lambda cs: ind.lowest_previous([x.low for x in cs], 27),
        lambda cs: ind.rate_of_change([x.close for x in cs], 60),
        lambda cs: ind.realized_volatility([x.close for x in cs], 30),
    ],
)
def test_indicators_are_causal(fn):
    """Les valeurs déjà calculées ne changent pas quand on ajoute (ou modifie) des bougies futures."""
    cs = random_candles(300, seed=4)
    other_future = cs[:180] + random_candles(120, seed=99, start=T0 + 180 * DAY, price=500.0)
    assert fn(cs)[:180] == fn(cs[:180]) == fn(other_future)[:180]


def test_invalid_periods():
    for bad in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            ind.sma([D(1)], bad)
    with pytest.raises(ValueError):
        ind.realized_volatility([D(1), D(2)], 1)


def test_history_indicator_view_blocks_future():
    cs = random_candles(30)
    h = History(cs, 10, {})
    view = h.indicator(("sma", 3), lambda x: ind.sma([k.close for k in x], 3))
    assert len(view) == 10 and view[-1] == ind.sma([k.close for k in cs], 3)[9]
    with pytest.raises(IndexError, match="futur"):
        view[10]


# =========================================================================== #
# Stop relevable (RaiseStop)
# =========================================================================== #


class Scripted(Strategy):
    name = "scripted"

    def __init__(self, actions):
        self.actions = actions

    def on_candle(self, ctx):
        return self.actions.get(ctx.index)


def test_raise_stop_only_goes_up_and_applies_next_candle():
    cs = [
        c(0, 100, 100, 100, 100),
        c(1, 100, 105, 99, 104),
        c(2, 104, 110, 103, 108),
        c(3, 108, 109, 101, 102),
        c(4, 102, 103, 96, 97),
        c(5, 97, 97, 97, 97),
    ]
    s = Scripted(
        {
            0: EnterLong(fraction=D(1), stop_loss=D(90)),
            1: RaiseStop(D(95)),  # monte : appliqué
            2: RaiseStop(D(92)),  # plus bas : ignoré (le stop reste à 95)
            3: RaiseStop(D(98)),
        }
    )  # monte à 98 ; touché par la bougie 4 (plus bas 96)
    r = bt(cs, s, taker_fee_pct=D(0), maker_fee_pct=D(0), slippage_bps=D(0))
    [t] = r.trades
    assert t.exit_reason == "trailing_stop" and t.exit_time == cs[4].ts and t.exit_price == D(98)
    assert t.stop_loss == D(90) and t.final_stop == D(98)


def test_raise_stop_does_not_trigger_on_decision_candle():
    # Stop relevé à 103 à la clôture de la bougie 1 (dont le plus bas est 99) : pas de sortie rétroactive.
    cs = [c(0, 100, 100, 100, 100), c(1, 100, 106, 99, 105), c(2, 105, 107, 104, 106), c(3, 106, 106, 106, 106)]
    r = bt(cs, Scripted({0: EnterLong(fraction=D(1)), 1: RaiseStop(D(103))}), close_at_end=False)
    assert r.trades == [] and r.open_position.stop_loss == D(103)


def test_raise_stop_without_position_is_rejected():
    r = bt(flat(100, 100, 100), Scripted({0: RaiseStop(D(90))}))
    assert [x.reason for x in r.rejections] == ["NO_POSITION"]
    with pytest.raises(ValueError):
        RaiseStop(D(0))


# =========================================================================== #
# Les 4 familles
# =========================================================================== #


def test_preregistered_grids():
    assert set(PHASE3_FAMILIES) == {"trend_ma", "breakout", "pullback", "tsmom_vol"}
    combos = {f: expand_grid(spec["grid"]) for f, spec in PHASE3_FAMILIES.items()}
    assert {f: len(v) for f, v in combos.items()} == {"trend_ma": 6, "breakout": 4, "pullback": 6, "tsmom_vol": 3}
    assert sum(len(v) for v in combos.values()) == 19
    for f, spec in PHASE3_FAMILIES.items():
        assert f in STRATEGIES
        for params in combos[f] + [spec["default"]]:
            build_strategy(f, params)


class Recorder(Strategy):
    def __init__(self, inner):
        self.inner, self.log = inner, []
        self.name = inner.name

    def reset(self):
        self.inner.reset()
        self.log = []

    def on_candle(self, ctx):
        a = self.inner.on_candle(ctx)
        self.log.append((ctx.index, a))
        return a


ALL_CONFIGS = [(f, p) for f, spec in PHASE3_FAMILIES.items() for p in expand_grid(spec["grid"])]


@pytest.mark.parametrize("family, params", ALL_CONFIGS, ids=[f"{f}-{p}" for f, p in ALL_CONFIGS])
def test_no_lookahead_each_configuration(family, params):
    """Remplacer TOUT le futur après la bougie k ne change aucune décision prise jusqu'à k."""
    cs = random_candles(700, seed=21)
    k = 520
    altered = cs[: k + 1] + random_candles(179, seed=77, start=cs[k + 1].ts, price=float(cs[k].close) * 3)
    a, b = Recorder(build_strategy(family, params)), Recorder(build_strategy(family, params))
    bt(cs, a)
    bt(altered, b)
    upto = lambda log: [x for x in log if x[0] <= k]  # noqa: E731
    assert upto(a.log) == upto(b.log)
    assert any(x[1] is not None for x in upto(a.log)), "la configuration ne fait rien : test sans valeur"


def actions_of(r, kind):
    return [t for t in r.trades if t.tag == kind]


def test_trend_ma_behaviour():
    cs = random_candles(700, seed=21)
    r = bt(cs, build_strategy("trend_ma", {"n": "100", "k": "2.5"}))
    assert r.trades and all(t.entry_time >= cs[119].ts for t in r.trades)  # n − 1 + 20 bougies minimum
    assert {t.exit_reason for t in r.trades} <= {"signal", "trailing_stop", "stop_loss", "end"}
    assert any(t.exit_reason == "trailing_stop" for t in r.trades)


def test_breakout_risks_about_one_percent():
    cs = random_candles(700, seed=21)
    r = bt(
        cs,
        build_strategy("breakout", {"n": "20", "stop_atr": "2"}),
        taker_fee_pct=D(0),
        maker_fee_pct=D(0),
        slippage_bps=D(0),
    )
    assert all(t.tag == "breakout" for t in r.trades)
    capital, checked = D(10000), 0
    for t in r.trades:  # une seule position à la fois : capital à l'entrée = 10 000 + PnL des trades précédents
        if t.exit_reason == "stop_loss" and t.exit_price == t.stop_loss and t.cost < capital:
            # sans frais ni slippage, perte au stop = 1 % du capital (à l'arrondi de quantité près)
            assert -t.pnl == pytest.approx(capital * D("0.01"), rel=D("0.001"))
            checked += 1
        capital += t.pnl
    assert checked >= 3


def test_pullback_only_in_uptrend_with_max_bars():
    cs = random_candles(700, seed=21)
    r = bt(cs, build_strategy("pullback", {"rsi_threshold": "30", "max_bars": "5"}))
    assert r.trades and all(t.bars_held <= 6 for t in r.trades)  # 5 bougies + la bougie de sortie
    idx = {x.ts: i for i, x in enumerate(cs)}
    sma200 = ind.sma([x.close for x in cs], 200)
    for t in r.trades:
        decision = idx[t.entry_time] - 1
        assert cs[decision].close > sma200[decision]  # jamais sous la moyenne 200 jours


def test_tsmom_vol_scales_size_with_volatility():
    calm = random_candles(400, seed=3, vol=0.01)
    wild = random_candles(400, seed=3, vol=0.08)
    rc = bt(calm, build_strategy("tsmom_vol", {"lookback": "30"}), close_at_end=False)
    rw = bt(wild, build_strategy("tsmom_vol", {"lookback": "30"}), close_at_end=False)

    def first_exposure(r):
        t = (r.trades or [None])[0]
        return t.cost / D(10000) if t else None

    assert first_exposure(rc) is not None and first_exposure(rw) is not None
    assert first_exposure(rc) > D("0.99")  # vol ~19 %/an < 40 % : investi à 100 %
    assert first_exposure(rw) < D("0.5")  # vol ~150 %/an : taille fortement réduite


# =========================================================================== #
# Courbe enchaînée hors échantillon
# =========================================================================== #


def test_stitch_out_of_sample():
    cs = random_candles(700, seed=8)
    wf = walk_forward(
        cs, cfg(), strategy="trend_ma", grid={"n": ["100"], "k": ["2.5"]}, train_bars=300, test_bars=100, min_trades=0
    )
    st = stitch([w.test_result for w in wf.windows], "trend_ma")
    assert st.final_equity == wf.final_equity
    assert len(st.trades) == sum(len(w.test_result.trades) for w in wf.windows)
    assert len(st.equity_curve) == sum(len(w.test_result.equity_curve) for w in wf.windows) - len(wf.windows) + 1
    times = [p.time for p in st.equity_curve]
    assert times == sorted(times) and len(set(times)) == len(times)  # aucun point en double
    peak = D(0)
    for p in st.equity_curve:
        peak = max(peak, p.equity)
        assert p.drawdown_pct == (peak - p.equity) / peak * 100
    m = compute_metrics(st)
    assert m["trades"] == len(st.trades) and m["candles"] == 400


# =========================================================================== #
# Critères et verdict
# =========================================================================== #


def fake(oos, bench, stress_ret, windows_ret):
    base = {
        "trades": 40,
        "win_rate_pct": 50.0,
        "profit_factor": 1.5,
        "sharpe": 1.2,
        "cagr_pct": 20.0,
        "max_drawdown_pct": "15",
        "total_return_pct": "30",
    }
    o = {**base, **oos}
    b = {**base, "sharpe": 0.5, "cagr_pct": 10.0, "max_drawdown_pct": "50", **bench}
    r = research.FamilyResult(
        "x", o, b, {"total_return_pct": stress_ret}, {}, [{"test_return_pct": str(x)} for x in windows_ret], [], []
    )
    r.criteria = evaluate_criteria(r, Protocol())
    return r


def test_criteria_all_pass_but_needs_holdout():
    r = fake({}, {}, "5", [1, 2, -1, 3, 4])
    assert all(v["ok"] for v in r.criteria.values())
    r.criteria["8_holdout_other_pairs"] = {"ok": False}
    assert verdict(r) == "Prometteuse"  # 1 à 7 ok mais réserve ratée : pas « Retenue »
    r.criteria["8_holdout_other_pairs"] = {"ok": True}
    assert verdict(r) == "Retenue"


@pytest.mark.parametrize(
    "oos, bench, stress, windows, failed",
    [
        ({"sharpe": 0.9}, {}, "5", [1, 1, 1], "1_sharpe"),
        ({"sharpe": 1.2}, {"sharpe": 1.3}, "5", [1, 1, 1], "1_sharpe"),
        ({"max_drawdown_pct": "20"}, {}, "5", [1, 1, 1], "2_drawdown"),
        ({"profit_factor": 1.3}, {}, "5", [1, 1, 1], "3_profit_factor"),
        ({"trades": 29}, {}, "5", [1, 1, 1], "4_trades"),
        ({"cagr_pct": 2.0}, {}, "5", [1, 1, 1], "5_calmar"),
        ({}, {}, "-0.01", [1, 1, 1], "6_cost_stress"),
        ({}, {}, "5", [1, -1, -1, 1, 1], "7_regularity"),  # 3/5 = 60 % passe ; 2/5 échoue
    ],
)
def test_each_criterion_can_fail(oos, bench, stress, windows, failed):
    if failed == "7_regularity":
        windows = [1, -1, -1, -1, 1]
    r = fake(oos, bench, stress, windows)
    assert [k for k, v in r.criteria.items() if not v["ok"]] == [failed]


def test_verdict_rejected_and_promising():
    r = fake({"sharpe": 0.8, "max_drawdown_pct": "30", "trades": 12}, {}, "5", [1, 1, 1])
    r.criteria["8_holdout_other_pairs"] = {"ok": False}
    assert verdict(r) == "Prometteuse"  # 3, 5, 6, 7 ok et Sharpe > B&H
    r2 = fake({"profit_factor": 1.1}, {}, "5", [1, 1, 1])
    r2.criteria["8_holdout_other_pairs"] = {"ok": False}
    assert verdict(r2) == "Rejetée"


def test_protocol_conformity():
    assert Protocol().conforms()
    assert not replace(Protocol(), train_bars=500).conforms()


# =========================================================================== #
# Protocole complet sur données synthétiques
# =========================================================================== #


SMALL = replace(Protocol(), dev_end=T0 + 900 * DAY, train_bars=300, test_bars=150, step_bars=150)


def datasets():
    btc = random_candles(1100, seed=31)
    return btc, {"ETH/USDT": random_candles(1100, seed=32), "SOL/USDT": random_candles(1000, seed=33)}


def test_run_research_structure_and_holdout_gating(tmp_path):
    btc, others = datasets()
    log = tmp_path / "holdout.md"
    report = run_research(btc, others, cfg(), SMALL, families=["breakout", "pullback"], holdout_log=log)
    assert not report["protocol_conforms"]
    assert report["data"]["dev_candles"] == 900 and report["data"]["holdout_candles"] == 200
    for f in report["families"]:
        assert set(f["criteria"]) == set(research.CRITERIA_LABELS)
        assert f["verdict"] in {"Retenue", "Prometteuse", "Rejetée"}
        passed_1_7 = all(v["ok"] for k, v in f["criteria"].items() if not k.startswith("8"))
        assert (f["holdout"] is not None) == passed_1_7  # réserve consultée SEULEMENT si 1 à 7 remplis
        assert len(f["windows"]) == 4 and len(f["neighbors"]) == len(expand_grid(PHASE3_FAMILIES[f["family"]]["grid"]))
    assert report["conclusion"]
    md = research.render_markdown(report)
    assert "NON CONFORME" in md and "Critères" in md and "buy & hold" in md


def test_holdout_evaluated_once(tmp_path, monkeypatch):
    btc, others = datasets()
    log = tmp_path / "holdout.md"
    monkeypatch.setattr(
        research,
        "evaluate_criteria",
        lambda r, p: {
            k: {"ok": True, "value": "", "threshold": ""} for k in research.CRITERIA_LABELS if not k.startswith("8")
        },
    )
    first = run_research(btc, others, cfg(), SMALL, families=["breakout"], holdout_log=log)
    assert first["families"][0]["holdout"] is not None
    assert "| breakout |" in log.read_text(encoding="utf-8")
    second = run_research(btc, others, cfg(), SMALL, families=["breakout"], holdout_log=log)
    c8 = second["families"][0]["criteria"]["8_holdout_other_pairs"]
    assert not c8["ok"] and "déjà utilisée" in c8["value"] and second["families"][0]["holdout"] is None
    third = run_research(btc, others, cfg(), SMALL, families=["breakout"], holdout_log=log, allow_holdout_rerun=True)
    assert third["families"][0]["holdout"] is not None


def test_run_research_rejects_bad_split():
    btc, others = datasets()
    with pytest.raises(ValueError, match="découpage"):
        run_research(btc, others, cfg(), replace(SMALL, dev_end=T0 + 200 * DAY))
    with pytest.raises(ValueError, match="famille inconnue"):
        run_research(btc, others, cfg(), SMALL, families=["magie"])


def test_cli_research(tmp_path, capsys):
    btc, others = datasets()
    db = tmp_path / "m.duckdb"
    with CandleStore(db) as s:
        for pair, cs in {"BTC/USDT": btc, **others}.items():
            df = pd.DataFrame(
                [[x.ts, float(x.open), float(x.high), float(x.low), float(x.close), 1.0] for x in cs],
                columns=["ts_utc", "open", "high", "low", "close", "volume"],
            )
            s.upsert("bybit", pair, "1d", df, fetched_at=datetime(2026, 1, 1, tzinfo=UTC))
    out = tmp_path / "out" / "backtests"
    conf = tmp_path / "settings.toml"
    conf.write_text(
        (
            '[simulation]\nmode = "paper"\ninitial_capital = "10000"\nstart = 2026-01-05T14:30:00Z\n'
            '[risk]\nsymbol_whitelist = ["AAPL"]\nmax_order_notional = "2500"\n'
            f'[backtest]\noutput_dir = "{out.as_posix()}"\n'
        ),
        encoding="utf-8",
    )
    args = [
        "research",
        "--config",
        str(conf),
        "--db",
        str(db),
        "--families",
        "tsmom_vol",
        "--holdout-log",
        str(tmp_path / "log.md"),
        "--dev-end",
        (T0 + 900 * DAY).isoformat(),
        "--train-bars",
        "300",
        "--test-bars",
        "150",
        "--step-bars",
        "150",
        "--name",
        "r",
    ]
    assert main(args) == 0
    captured = capsys.readouterr()
    assert "NON CONFORME" in captured.err and "tsmom_vol" in captured.out and "buy & hold" in captured.out
    report = json.loads((tmp_path / "out" / "research" / "r" / "research_report.json").read_text(encoding="utf-8"))
    assert report["families"][0]["family"] == "tsmom_vol"
    assert (tmp_path / "out" / "research" / "r" / "research_report.md").is_file()
    assert main(["research", "--config", str(conf), "--db", str(tmp_path / "absent.duckdb")]) == 1
