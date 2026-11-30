"""Fin de la phase 2 : stop suiveur, durée maximale, échauffement, stratégie de contrôle,
fenêtres glissantes et comparaison par périodes. AUCUN appel réseau."""

import json
import random
import socket
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

import pandas as pd
import pytest

pytest.importorskip("duckdb")

from copybot.backtest import Backtester, BuyAndHold, Candle, EnterLong, Strategy  # noqa: E402
from copybot.backtest import strategy as strategy_module  # noqa: E402
from copybot.backtest.strategy import SmaCross, build_strategy, parse_params  # noqa: E402
from copybot.backtest.walkforward import (  # noqa: E402
    compare_periods,
    expand_grid,
    make_windows,
    objective_value,
    parse_grid,
    split_periods,
    summarize_walk_forward,
    walk_forward,
)
from copybot.cli import main  # noqa: E402
from copybot.config import BacktestConfig  # noqa: E402
from copybot.data.store import CandleStore  # noqa: E402

D = Decimal
UTC = timezone.utc
T0 = datetime(2024, 1, 1, tzinfo=UTC)
DAY = timedelta(days=1)
Q8 = D("0.00000001")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("appel réseau interdit pendant les tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def candles(*ohlc, start=T0):
    out = []
    for i, x in enumerate(ohlc):
        o, h, low, c = (x, x, x, x) if not isinstance(x, tuple) else x
        out.append(Candle(start + i * DAY, D(str(o)), D(str(h)), D(str(low)), D(str(c)), D(1)))
    return out


def random_candles(n, seed=1, start=T0, price=100.0, drift=0.0005, vol=0.03):
    rng = random.Random(seed)
    out, p = [], price
    for i in range(n):
        o = p
        c = o * (1 + rng.gauss(drift, vol))
        h, low = max(o, c) * (1 + abs(rng.gauss(0, vol / 2))), min(o, c) * (1 - abs(rng.gauss(0, vol / 2)))
        out.append(Candle(start + i * DAY, *(D(f"{x:.2f}") for x in (o, h, low, c)), D(1)))
        p = c
    return out


class Scripted(Strategy):
    name = "scripted"

    def __init__(self, actions):
        self.actions, self.seen = actions, []

    def reset(self):
        self.seen = []

    def on_candle(self, ctx):
        self.seen.append(ctx.index)
        return self.actions.get(ctx.index)


def bt(cs, strategy, **kw):
    params = dict(
        timeframe="1d",
        initial_capital=D(10000),
        taker_fee_pct=D(0),
        maker_fee_pct=D(0),
        slippage_bps=D(0),
        quantity_step=D("0.00000001"),
        min_notional=D(0),
    )
    params.update(kw)
    return Backtester(cs, strategy, **params).run()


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


# =========================================================================== #
# Stop suiveur
# =========================================================================== #


def test_trailing_stop_follows_highs_and_exits():
    cs = candles(100, (100, 110, 99, 108), (108, 120, 100, 118), (117, 118, 107, 110), 110)
    r = bt(cs, Scripted({0: EnterLong(fraction=D(1), trailing_stop_pct=D(10))}))
    [t] = r.trades
    # après la bougie 1 : plus haut 110 → stop 99 ; après la bougie 2 : plus haut 120 → stop 108
    assert t.exit_reason == "trailing_stop" and t.exit_time == cs[3].ts
    assert t.exit_price == D(108) and t.final_stop == D(108) and t.stop_loss is None


def test_trailing_stop_ignores_same_candle_high():
    # bougie 2 : plus haut 130 et plus bas 105. Relever le stop pendant la bougie (130 × 0,9 = 117)
    # ferait sortir à tort : on ne sait pas si le plus haut est venu avant le plus bas.
    cs = candles(100, (100, 101, 99, 100), (106, 130, 105, 128), (128, 129, 120, 125), 125)
    r = bt(cs, Scripted({0: EnterLong(fraction=D(1), trailing_stop_pct=D(10))}), close_at_end=False)
    # après la bougie 1 : stop 90,9 (plus haut 101) ; la bougie 2 descend à 105 > 90,9 : pas de sortie ;
    # le stop passe ensuite à 117 ; la bougie 3 descend à 120 > 117 : pas de sortie.
    assert r.trades == []
    assert r.open_position.stop_loss == D(117)  # le plus haut reste 130 (129 < 130)


def test_trailing_stop_combined_with_initial_stop_never_decreases():
    cs = candles(100, (100, 102, 99, 101), (101, 101, 97, 98), (98, 99, 97, 97.5), 97.5)
    r = bt(cs, Scripted({0: EnterLong(fraction=D(1), stop_loss=D(95), trailing_stop_pct=D(5))}), close_at_end=False)
    # stop initial 95 ; trailing après bougie 1 : 102 × 0,95 = 96,9 > 95 → 96,9 ; il ne redescend jamais
    assert r.trades == [] and r.open_position.stop_loss == D("96.9")
    r2 = bt(
        candles(100, (100, 102, 99, 101), (101, 101, 96, 98), 98),
        Scripted({0: EnterLong(fraction=D(1), stop_loss=D(95), trailing_stop_pct=D(5))}),
    )
    assert r2.trades[0].exit_reason == "trailing_stop" and r2.trades[0].exit_price == D("96.9")


def test_trailing_stop_gap_fills_at_open():
    cs = candles(100, (100, 120, 99, 118), (100, 101, 95, 96), 96)  # stop 108 ; ouverture à 100
    r = bt(cs, Scripted({0: EnterLong(fraction=D(1), trailing_stop_pct=D(10))}))
    assert r.trades[0].exit_reason == "trailing_stop" and r.trades[0].exit_price == D(100)


# =========================================================================== #
# Niveaux en % du prix obtenu, durée maximale
# =========================================================================== #


def test_pct_levels_use_actual_fill_price():
    cs = candles(100, (200, 200, 200, 200), 200)  # gros saut : un stop absolu calculé sur 100 serait faux
    r = bt(
        cs,
        Scripted({0: EnterLong(fraction=D(1), stop_loss_pct=D(5), take_profit_pct=D(10))}),
        slippage_bps=D(10),
        close_at_end=False,
    )
    p = r.open_position
    assert p.entry_price == D("200.2")
    assert p.stop_loss == (D("200.2") * D("0.95")).quantize(Q8, rounding=ROUND_FLOOR)
    assert p.take_profit == (D("200.2") * D("1.1")).quantize(Q8, rounding=ROUND_CEILING)


def test_risk_fraction_with_pct_stop():
    cs = candles(100, 100, (100, 100, 90, 92), 92)
    r = bt(cs, Scripted({0: EnterLong(risk_fraction=D("0.02"), stop_loss_pct=D(10))}))
    t = r.trades[0]
    assert t.quantity == D(20) and t.pnl == D(-200)  # 2 % de 10 000 = 200 ; 200 / (100 − 90)


def test_max_bars_exits_next_open():
    cs = candles(100, 100, 101, 102, 103, 104, 105)
    s = Scripted({0: EnterLong(fraction=D(1), max_bars=3)})
    r = bt(cs, s)
    [t] = r.trades
    assert t.exit_reason == "max_bars" and t.exit_time == cs[4].ts and t.exit_price == D(103)
    assert 3 not in s.seen  # la sortie forcée remplace la décision de la stratégie à cette clôture
    assert t.bars_held == 4  # bougies 1, 2, 3 détenues + bougie 4 de sortie à l'ouverture


def test_stop_before_max_bars():
    cs = candles(100, 100, (100, 100, 90, 92), 92, 92, 92)
    r = bt(cs, Scripted({0: EnterLong(fraction=D(1), stop_loss=D(95), max_bars=4)}))
    assert r.trades[0].exit_reason == "stop_loss"


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(fraction=D(1), stop_loss=D(90), stop_loss_pct=D(5)),
        dict(fraction=D(1), take_profit=D(110), take_profit_pct=D(5)),
        dict(fraction=D(1), stop_loss_pct=D(0)),
        dict(fraction=D(1), stop_loss_pct=D(100)),
        dict(fraction=D(1), trailing_stop_pct=D(0)),
        dict(fraction=D(1), take_profit_pct=D(-1)),
        dict(fraction=D(1), max_bars=0),
        dict(fraction=D(1), max_bars=True),
    ],
)
def test_invalid_new_options(kwargs):
    with pytest.raises(ValueError):
        EnterLong(**kwargs)


# =========================================================================== #
# Échauffement (start_index)
# =========================================================================== #


def test_start_index_warmup():
    cs = candles(*range(100, 110))
    seen = []

    class Spy(BuyAndHold):
        def on_candle(self, ctx):
            seen.append(len(ctx.history))
            return super().on_candle(ctx)

    r = bt(cs, Spy(), start_index=4)
    assert seen[0] == 5  # l'historique contient l'échauffement
    assert r.equity_curve[0].time == cs[4].ts and r.candles == 6
    assert r.trades[0].entry_time == cs[5].ts and r.reference_open == cs[5].open
    with pytest.raises(ValueError):
        bt(cs, BuyAndHold(), start_index=9)


# =========================================================================== #
# Stratégie de contrôle : croisement de moyennes, vérifié À LA MAIN
# =========================================================================== #


def test_sma_cross_hand_calculation():
    # i : clôture | SMA2 | SMA3   | décision (comparée à la bougie précédente)
    # 0 : 10
    # 1 : 10
    # 2 : 10      | 10   | 10
    # 3 : 9       | 9,5  | 9,667  | 2 passe sous 3 mais aucune position : rien
    # 4 : 8       | 8,5  | 9      | rien
    # 5 : 9       | 8,5  | 8,667  | rien
    # 6 : 11      | 10   | 9,333  | 8,5 ≤ 8,667 puis 10 > 9,333 : CROISEMENT HAUSSIER → achat à l'ouverture 7
    # 7 : 12      | 11,5 | 10,667 | rien (en position)
    # 8 : 11      | 11,5 | 11,333 | rien
    # 9 : 9       | 10   | 10,667 | 11,5 ≥ 11,333 puis 10 < 10,667 : CROISEMENT BAISSIER → vente à l'ouverture 10
    # 10 : 8 ; 11 : 8
    cs = candles(10, 10, 10, 9, 8, 9, 11, (11.5, 12, 11.5, 12), 11, 9, (8.5, 8.5, 8, 8), 8)
    r = bt(cs, SmaCross(fast=2, slow=3), initial_capital=D(1150), taker_fee_pct=D("0.1"), slippage_bps=D(10))
    [t] = r.trades
    buy = D("11.5") * D("1.001")  # ouverture 7 + 10 pb = 11,5115
    qty = (D(1150) / (buy * D("1.001"))).quantize(Q8, rounding=ROUND_FLOOR)
    sell = D("8.5") * D("0.999")  # ouverture 10 − 10 pb = 8,4915
    expected = (
        D(1150)
        - qty * buy
        - (qty * buy * D("0.001")).quantize(Q8, rounding=ROUND_CEILING)
        + qty * sell
        - (qty * sell * D("0.001")).quantize(Q8, rounding=ROUND_CEILING)
    )
    assert (t.entry_time, t.exit_time, t.exit_reason) == (cs[7].ts, cs[10].ts, "signal")
    assert (t.entry_price, t.quantity, t.exit_price) == (buy, qty, sell)
    assert r.final_equity == expected


def independent_sma_cross(cs, fast, slow, capital, fee_pct, slip_bps, step=Q8):
    """Réimplémentation séparée (sans le moteur) : signaux puis calcul du cash, trade par trade."""
    closes = [c.close for c in cs]

    def sma(n, i):
        return sum(closes[i - n + 1 : i + 1], D(0)) / n

    fee, slip = fee_pct / 100, slip_bps / 10000
    cash, qty, trades = capital, None, 0
    for i in range(slow, len(cs) - 1):
        f0, s0, f1, s1 = sma(fast, i - 1), sma(slow, i - 1), sma(fast, i), sma(slow, i)
        nxt = cs[i + 1].open
        if qty is None and f0 <= s0 and f1 > s1:
            buy = (nxt * (1 + slip)).quantize(Q8, rounding=ROUND_CEILING)
            qty = (cash / (buy * (1 + fee)) / step).to_integral_value(rounding=ROUND_FLOOR) * step
            while qty * buy + (qty * buy * fee).quantize(Q8, rounding=ROUND_CEILING) > cash:
                qty -= step  # règle : le coût, frais arrondis compris, ne dépasse jamais le cash
            cash -= qty * buy + (qty * buy * fee).quantize(Q8, rounding=ROUND_CEILING)
            assert cash >= 0
        elif qty is not None and f0 >= s0 and f1 < s1:
            sell = (nxt * (1 - slip)).quantize(Q8, rounding=ROUND_FLOOR)
            cash += qty * sell - (qty * sell * fee).quantize(Q8, rounding=ROUND_CEILING)
            qty, trades = None, trades + 1
    if qty is not None:  # liquidation finale à la dernière clôture
        sell = (cs[-1].close * (1 - slip)).quantize(Q8, rounding=ROUND_FLOOR)
        cash += qty * sell - (qty * sell * fee).quantize(Q8, rounding=ROUND_CEILING)
        trades += 1
    return cash, trades


@pytest.mark.parametrize("seed, fast, slow", [(1, 5, 20), (2, 10, 30), (3, 3, 8)])
def test_sma_cross_matches_independent_implementation(seed, fast, slow):
    cs = random_candles(600, seed=seed)
    r = bt(cs, SmaCross(fast=fast, slow=slow), taker_fee_pct=D("0.1"), slippage_bps=D(5))
    expected, n = independent_sma_cross(cs, fast, slow, D(10000), D("0.1"), D(5))
    assert len(r.trades) == n and n >= 5
    assert r.final_equity == expected


def test_full_fraction_entry_never_rejected_for_rounding():
    """Bug trouvé par la réimplémentation : frais arrondis au 1e-8 supérieur → coût > cash de 1e-8."""
    cs = random_candles(600, seed=1)
    r = bt(cs, SmaCross(fast=5, slow=20), taker_fee_pct=D("0.1"), slippage_bps=D(5))
    assert not [x for x in r.rejections if x.reason == "INSUFFICIENT_CASH"]
    assert all(p.cash >= 0 for p in r.equity_curve)


def test_build_strategy_and_params():
    s = build_strategy("sma_cross", parse_params(["fast=5", "slow=10", "trailing_stop_pct=8", "max_bars=30"]))
    assert s.describe()["params"]["trailing_stop_pct"] == "8" and s.exits["max_bars"] == 30
    for bad in ({"fast": "x"}, {"inconnu": "1"}, {"fast": "10", "slow": "5"}, {"stop_loss_pct": "150"}):
        with pytest.raises(ValueError):
            build_strategy("sma_cross", bad)
    with pytest.raises(ValueError):
        build_strategy("magie")
    with pytest.raises(ValueError):
        parse_params(["fast"])


# =========================================================================== #
# Fenêtres glissantes
# =========================================================================== #


def test_make_windows():
    ws = make_windows(100, 40, 20)
    assert [(w.train_start, w.test_start, w.test_end) for w in ws] == [(0, 40, 60), (20, 60, 80), (40, 80, 100)]
    assert [(w.test_start, w.test_end) for w in make_windows(100, 40, 20, step_bars=30)] == [(40, 60), (70, 90)]
    with pytest.raises(ValueError):
        make_windows(100, 40, 20, step_bars=10)  # tests superposés
    with pytest.raises(ValueError):
        make_windows(50, 40, 20)


def test_grid_helpers():
    grid = parse_grid(["fast=5,10", "slow=20"])
    assert expand_grid(grid, {"max_bars": "9"}) == [
        {"max_bars": "9", "fast": "5", "slow": "20"},
        {"max_bars": "9", "fast": "10", "slow": "20"},
    ]
    assert expand_grid({}) == [{}]
    m = {"sharpe": None, "total_return_pct": "5", "max_drawdown_pct": "10", "cagr_pct": 20.0}
    assert objective_value(m, "sharpe") == float("-inf") and objective_value(m, "return") == 5.0
    assert objective_value(m, "calmar") == 2.0
    with pytest.raises(ValueError):
        objective_value(m, "chance")


class Mode(Strategy):
    """Test : mode=long achète et garde, mode=flat ne fait rien."""

    name = "mode"
    PARAMS = {"mode": str}

    def __init__(self, mode="long"):
        self.mode, self.done = mode, False

    def reset(self):
        self.done = False

    def on_candle(self, ctx):
        if self.mode == "long" and not self.done:
            self.done = True
            return EnterLong(fraction=D(1))
        return None


@pytest.fixture
def mode_strategy(monkeypatch):
    monkeypatch.setitem(strategy_module.STRATEGIES, "mode", Mode)


def test_walk_forward_never_peeks_at_test_period(mode_strategy):
    # Apprentissage : marché en baisse (rester en cash est meilleur) ; test : forte hausse.
    # Un choix qui « tricherait » en regardant le test choisirait « long ».
    prices = [100 - i for i in range(40)] + [60 + 3 * i for i in range(20)]
    cs = candles(*prices)
    wf = walk_forward(
        cs,
        cfg(),
        strategy="mode",
        grid={"mode": ["long", "flat"]},
        train_bars=40,
        test_bars=20,
        objective="return",
        min_trades=0,
    )
    [w] = wf.windows
    assert w.params == {"mode": "flat"}
    assert w.test_metrics["trades"] == 0 and float(w.benchmark_metrics["total_return_pct"]) > 50


def test_walk_forward_chains_capital_and_summarizes(mode_strategy):
    cs = random_candles(160, seed=5)
    wf = walk_forward(cs, cfg(), strategy="mode", grid={"mode": ["long"]}, train_bars=60, test_bars=25)
    assert len(wf.windows) == 4
    for prev, nxt in zip(wf.windows, wf.windows[1:]):
        assert nxt.test_result.initial_capital == prev.test_result.final_equity
        assert nxt.benchmark_result.initial_capital == prev.benchmark_result.final_equity
        assert nxt.test_from > prev.test_from
    s = summarize_walk_forward(wf)
    assert s["oos_final_equity"] == str(wf.final_equity.quantize(D("0.01")))
    assert s["windows"] == 4 and s["oos_trades"] == 4
    # « long » = buy & hold : mêmes résultats hors échantillon que la référence
    assert s["oos_return_pct"] == s["benchmark_return_pct"]


def test_walk_forward_without_qualifying_params_stays_in_cash():
    cs = random_candles(120, seed=6)
    wf = walk_forward(
        cs,
        cfg(),
        strategy="sma_cross",
        grid={"fast": ["2"], "slow": ["3"]},
        train_bars=60,
        test_bars=30,
        min_trades=10_000,
    )
    assert all(w.params is None for w in wf.windows)
    assert wf.final_equity == D(10000)
    assert summarize_walk_forward(wf)["windows_without_params"] == 2


def test_walk_forward_sma_grid_runs():
    cs = random_candles(400, seed=7)
    wf = walk_forward(
        cs,
        cfg(),
        strategy="sma_cross",
        grid={"fast": ["5", "10"], "slow": ["20", "40"]},
        train_bars=200,
        test_bars=100,
        objective="sharpe",
    )
    assert len(wf.windows) == 2 and wf.windows[0].candidates == 4
    assert all(w.params is None or set(w.params) == {"fast", "slow"} for w in wf.windows)


# =========================================================================== #
# Comparaison par périodes
# =========================================================================== #


def test_split_periods():
    cs = random_candles(792, start=datetime(2023, 11, 1, tzinfo=UTC))  # jusqu'au 31/12/2025
    years = split_periods(cs, "year")
    assert [p[0] for p in years] == ["2023", "2024", "2025"]
    assert sum(b - a for _, a, b in years) == 792 and years[1][2] - years[1][1] == 366
    assert [p[0] for p in split_periods(cs, "quarter")][:3] == ["2023-T4", "2024-T1", "2024-T2"]
    assert [p[0] for p in split_periods(cs, "half")][:2] == ["2023-S2", "2024-S1"]
    parts = split_periods(cs, "4")
    assert len(parts) == 4 and parts[-1][2] == 792
    with pytest.raises(ValueError):
        split_periods(cs, "decade")


def test_compare_periods_independent_runs():
    cs = random_candles(792, start=datetime(2023, 11, 1, tzinfo=UTC))
    rows = compare_periods(cs, cfg(), strategy="buy_and_hold", by="year")
    assert [r["period"] for r in rows] == ["2023", "2024", "2025"]
    for r in rows:  # buy & hold contre lui-même : identique
        assert r["return_pct"] == r["benchmark_return_pct"] and not r["beats_benchmark"]
    # chaque période repart du même capital, avec échauffement (la SMA voit l'historique antérieur)
    sma_rows = compare_periods(cs, cfg(), strategy="sma_cross", params={"fast": "5", "slow": "60"}, by="year")
    assert sma_rows[1]["trades"] >= 1


# =========================================================================== #
# CLI (base temporaire, sans réseau)
# =========================================================================== #


@pytest.fixture
def cli_env(tmp_path):
    cs = random_candles(500, seed=11, start=datetime(2023, 1, 1, tzinfo=UTC))
    df = pd.DataFrame(
        [[c.ts, float(c.open), float(c.high), float(c.low), float(c.close), 1.0] for c in cs],
        columns=["ts_utc", "open", "high", "low", "close", "volume"],
    )
    db = tmp_path / "m.duckdb"
    with CandleStore(db) as s:
        s.upsert("bybit", "BTC/USDT", "1d", df, fetched_at=datetime(2025, 1, 1, tzinfo=UTC))
    out = tmp_path / "bt"
    conf = tmp_path / "settings.toml"
    conf.write_text(
        (
            '[simulation]\nmode = "paper"\ninitial_capital = "10000"\nstart = 2026-01-05T14:30:00Z\n'
            '[risk]\nsymbol_whitelist = ["AAPL"]\nmax_order_notional = "2500"\n'
            f'[backtest]\noutput_dir = "{out.as_posix()}"\n'
        ),
        encoding="utf-8",
    )
    return ["--config", str(conf), "--db", str(db)], out


def test_cli_sma_backtest_and_periods(cli_env, capsys):
    base, out = cli_env
    assert (
        main(
            [
                "backtest",
                *base,
                "--strategy",
                "sma_cross",
                "--param",
                "fast=5",
                "--param",
                "slow=20",
                "--param",
                "trailing_stop_pct=8",
                "--name",
                "sma",
            ]
        )
        == 0
    )
    text = capsys.readouterr().out
    assert "sma_cross (fast=5, slow=20, trailing_stop_pct=8)" in text and "Sorties" in text
    summary = json.loads((out / "sma" / "backtest_summary.json").read_text(encoding="utf-8"))
    assert summary["strategy"]["params"]["trailing_stop_pct"] == "8"

    assert (
        main(
            [
                "backtest",
                *base,
                "--strategy",
                "sma_cross",
                "--param",
                "fast=5",
                "--param",
                "slow=20",
                "--periods",
                "year",
                "--name",
                "per",
            ]
        )
        == 0
    )
    text = capsys.readouterr().out
    assert "2023" in text and "2024" in text and "période(s) sur" in text
    assert len(pd.read_csv(out / "per" / "periods.csv", encoding="utf-8-sig")) == 2


def test_cli_walkforward(cli_env, capsys):
    base, out = cli_env
    assert (
        main(
            [
                "walkforward",
                *base,
                "--strategy",
                "sma_cross",
                "--grid",
                "fast=5,10",
                "--grid",
                "slow=30",
                "--train-bars",
                "200",
                "--test-bars",
                "100",
                "--name",
                "wf",
            ]
        )
        == 0
    )
    text = capsys.readouterr().out
    assert "Hors échantillon" in text and "Buy & hold" in text and "suroptimisation" in text
    summary = json.loads((out / "wf" / "walkforward_summary.json").read_text(encoding="utf-8"))
    assert summary["summary"]["windows"] == 3 and summary["grid"] == {"fast": ["5", "10"], "slow": ["30"]}
    assert len(pd.read_csv(out / "wf" / "windows.csv", encoding="utf-8-sig")) == 3


@pytest.mark.parametrize(
    "args, message",
    [
        (["backtest", "--strategy", "sma_cross", "--param", "fast=x"], "invalide"),
        (["backtest", "--strategy", "sma_cross", "--param", "taille=3"], "inconnu"),
        (["backtest", "--periods", "decade", "--no-export"], "découpage"),
        (
            [
                "walkforward",
                "--strategy",
                "sma_cross",
                "--grid",
                "fast=5",
                "--train-bars",
                "5000",
                "--test-bars",
                "10",
                "--no-export",
            ],
            "pas assez",
        ),
        (
            [
                "walkforward",
                "--strategy",
                "sma_cross",
                "--train-bars",
                "100",
                "--test-bars",
                "50",
                "--objective",
                "chance",
                "--no-export",
            ],
            "objectif",
        ),
    ],
)
def test_cli_errors(cli_env, capsys, args, message):
    base, _ = cli_env
    assert main([args[0], *base, *args[1:]]) == 1
    assert message in capsys.readouterr().err
