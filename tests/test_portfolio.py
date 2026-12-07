"""Moteur de portefeuille multi-actifs (protocole v2, section 2 et annexe A1). AUCUN appel réseau."""

import socket
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from copybot.backtest import Backtester, Candle, EnterLong, ExitLong, Strategy
from copybot.backtest.metrics import compute_metrics
from copybot.backtest.portfolio import V2_LIMITS, PortfolioBacktester, PortfolioLimits
from copybot.backtest.strategy import build_strategy
from tests.test_phase3 import random_candles

D = Decimal
UTC = timezone.utc
T0 = datetime(2024, 1, 1, tzinfo=UTC)
DAY = timedelta(days=1)
ZERO_COSTS = dict(
    taker_fee_pct=D(0), maker_fee_pct=D(0), slippage_bps=D(0), quantity_step=D("0.00000001"), min_notional=D(0)
)
COSTS = dict(
    taker_fee_pct=D("0.1"), maker_fee_pct=D("0.05"), slippage_bps=D(5), quantity_step=D("0.00000001"), min_notional=D(0)
)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("appel réseau interdit pendant les tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def flat(n, price=100, start=T0, skip=()):
    p = D(str(price))
    return [Candle(start + i * DAY, p, p, p, p, D(1)) for i in range(n) if i not in skip]


class Scripted(Strategy):
    name = "scripted"

    def __init__(self, actions):
        self.actions, self.seen = actions, []

    def reset(self):
        self.seen = []

    def on_candle(self, ctx):
        self.seen.append((ctx.candle.ts, ctx.cash, ctx.equity))
        return self.actions.get(ctx.candle.ts)


def scripted(plan):
    """plan : {symbole: {jour: action}} → fabrique de stratégies."""
    made = {}

    def factory(sym):
        made[sym] = Scripted({T0 + d * DAY: a for d, a in plan.get(sym, {}).items()})
        return made[sym]

    factory.made = made
    return factory


def entries(result):
    return [(f.symbol, f.fill.time, f.fill.quantity, f.fill.price) for f in result.fills if f.fill.reason == "entry"]


def reasons(result):
    return [(x.symbol, x.rejection.reason) for x in result.rejections]


# =========================================================================== #
# Parité avec le moteur v1 sur une seule paire
# =========================================================================== #

STRATS = [
    ("trend_ma", {"n": "100", "k": "2.5"}),
    ("breakout", {"n": "20", "stop_atr": "2"}),
    ("pullback", {"rsi_threshold": "30", "max_bars": "5"}),
    ("tsmom_vol", {"lookback": "30"}),
    ("sma_cross", {"fast": "10", "slow": "30", "trailing_stop_pct": "8", "max_bars": "20"}),
    ("buy_and_hold", {}),
]


@pytest.mark.parametrize("close_at_end", [True, False])
@pytest.mark.parametrize("strategy, params", STRATS, ids=[s for s, _ in STRATS])
def test_single_pair_identical_to_v1_engine(strategy, params, close_at_end):
    cs = random_candles(700, seed=21)
    ref = Backtester(
        cs,
        build_strategy(strategy, params),
        timeframe="1d",
        initial_capital=D(10000),
        close_at_end=close_at_end,
        start_index=200,
        **COSTS,
    ).run()
    pf = PortfolioBacktester(
        {"AAA/USDT": cs},
        lambda s: build_strategy(strategy, params),
        timeframe="1d",
        initial_capital=D(10000),
        close_at_end=close_at_end,
        start=cs[200].ts,
        **COSTS,
    ).run()
    r = pf.as_backtest_result()
    assert r.trades == ref.trades and r.fill_events == ref.fill_events
    assert r.equity_curve == ref.equity_curve and r.final_equity == ref.final_equity
    assert [x.rejection for x in pf.rejections] == ref.rejections
    assert compute_metrics(r)["total_return_pct"] == compute_metrics(ref)["total_return_pct"]


# =========================================================================== #
# Règles du portefeuille : calculs faits à la main
# =========================================================================== #


def run(candles, plan, limits=V2_LIMITS, costs=ZERO_COSTS, **kw):
    factory = scripted(plan)
    res = PortfolioBacktester(
        candles, factory, timeframe="1d", initial_capital=D(10000), limits=limits, close_at_end=False, **costs, **kw
    ).run()
    return res, factory


def test_risk_sizing_hand_calculation():
    # Capital 10 000, entrée à 100, stop à 5 % (95) → 0,5 % × 10 000 / (100 − 95) = 10 unités ; risque 50.
    enter = EnterLong(fraction=D(1), stop_loss_pct=D(5))
    res, _ = run(
        {"BTC/USDT": flat(5), "ETH/USDT": flat(5)},
        {"BTC/USDT": {0: enter}, "ETH/USDT": {0: enter}},
        priority=["BTC/USDT", "ETH/USDT"],
    )
    assert entries(res) == [("BTC/USDT", T0 + DAY, D(10), D(100)), ("ETH/USDT", T0 + DAY, D(10), D(100))]
    last = res.curve[-1]
    assert last.cash == D(8000) and last.open_risk == D(100) and last.exposure == D(2000) and last.positions == 2
    assert res.max_open_risk_seen == D("0.01")


def test_open_risk_limit_refuses_fourth_entry():
    # 3 × 50 = 150 = 1,5 % : accepté (≤) ; la 4e entrée porterait le risque à 2 % : REFUSÉE (pas réduite).
    syms = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT"]
    enter = EnterLong(fraction=D(1), stop_loss_pct=D(5))
    res, _ = run({s: flat(5) for s in syms}, {s: {0: enter} for s in syms}, priority=syms)
    assert [e[0] for e in entries(res)] == syms[:3]
    assert reasons(res) == [("XRP/USDT", "OPEN_RISK_LIMIT")]
    assert res.max_open_risk_seen == D("0.015")


def test_priority_decides_who_gets_the_last_slot():
    syms = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT"]
    enter = EnterLong(fraction=D(1), stop_loss_pct=D(5))
    res, _ = run({s: flat(5) for s in syms}, {s: {0: enter} for s in syms}, priority=list(reversed(syms)))
    assert [e[0] for e in entries(res)] == ["XRP/USDT", "SOL/USDT", "ETH/USDT"]
    assert reasons(res) == [("BTC/USDT", "OPEN_RISK_LIMIT")]


def test_pair_exposure_cap_reduces_quantity():
    # Stop serré (0,5 %) : 50 / 0,5 = 100 unités = 10 000 (100 %) → réduit à 50 % : 50 unités, risque 25.
    res, _ = run({"BTC/USDT": flat(5)}, {"BTC/USDT": {0: EnterLong(fraction=D(1), stop_loss_pct=D("0.5"))}})
    assert entries(res) == [("BTC/USDT", T0 + DAY, D(50), D(100))]
    assert res.curve[-1].open_risk == D(25) and not res.rejections


def test_total_exposure_cap_then_too_small():
    syms = ["BTC/USDT", "ETH/USDT", "SOL/USDT"]
    tight = EnterLong(fraction=D(1), stop_loss_pct=D("0.5"))
    res, _ = run({s: flat(5) for s in syms}, {s: {0: tight} for s in syms}, priority=syms)
    assert [(e[0], e[2]) for e in entries(res)] == [("BTC/USDT", D(50)), ("ETH/USDT", D(50))]  # 2 × 50 % = 100 %
    assert reasons(res) == [("SOL/USDT", "TOO_SMALL")]
    assert res.curve[-1].cash == 0 and res.curve[-1].exposure == D(10000)


def test_risk_sizing_requires_a_stop():
    res, _ = run({"BTC/USDT": flat(5)}, {"BTC/USDT": {0: EnterLong(fraction=D(1))}})
    assert entries(res) == [] and reasons(res) == [("BTC/USDT", "NO_STOP")]


def test_reference_equity_is_decision_close_value():
    # BTC passe de 100 à 120 avant la décision d'ETH : le capital de référence inclut ce gain.
    btc = flat(2) + [Candle(T0 + (2 + i) * DAY, D(120), D(120), D(120), D(120), D(1)) for i in range(4)]
    plan = {
        "BTC/USDT": {0: EnterLong(fraction=D(1), stop_loss_pct=D(5))},
        "ETH/USDT": {2: EnterLong(fraction=D(1), stop_loss_pct=D(5))},
    }
    res, _ = run({"BTC/USDT": btc, "ETH/USDT": flat(6)}, plan, priority=["BTC/USDT", "ETH/USDT"])
    # capital à la clôture du jour 2 : 9 000 de cash + 10 × 120 = 10 200 → 0,5 % = 51 → 51 / 5 = 10,2 unités
    assert entries(res)[1] == ("ETH/USDT", T0 + 3 * DAY, D("10.2"), D(100))


def test_exits_before_entries_free_cash():
    # Taille « stratégie » : BTC engage tout le cash. Au jour 3, BTC sort ET ETH entre à la même ouverture :
    # la sortie passe d'abord, ETH dispose donc de tout le cash.
    limits = PortfolioLimits()
    plan = {"BTC/USDT": {0: EnterLong(fraction=D(1)), 2: ExitLong()}, "ETH/USDT": {2: EnterLong(fraction=D(1))}}
    res, _ = run({"ETH/USDT": flat(6), "BTC/USDT": flat(6)}, plan, limits=limits, priority=["ETH/USDT", "BTC/USDT"])
    assert entries(res) == [("BTC/USDT", T0 + DAY, D(100), D(100)), ("ETH/USDT", T0 + 3 * DAY, D(100), D(100))]
    assert not res.rejections


def test_calendar_union_late_asset_and_gaps():
    # SOL commence au jour 3 ; ETH n'a pas de bougie le jour 2 : son ordre attend sa bougie suivante.
    sol = flat(4, start=T0 + 3 * DAY)
    eth = flat(7, skip={2})
    plan = {
        "ETH/USDT": {1: EnterLong(fraction=D(1), stop_loss_pct=D(5))},
        "SOL/USDT": {3: EnterLong(fraction=D(1), stop_loss_pct=D(5))},
    }
    res, factory = run({"ETH/USDT": eth, "SOL/USDT": sol}, plan, priority=["ETH/USDT", "SOL/USDT"])
    assert entries(res) == [("ETH/USDT", T0 + 3 * DAY, D(10), D(100)), ("SOL/USDT", T0 + 4 * DAY, D(10), D(100))]
    assert [t for t, _, _ in factory.made["SOL/USDT"].seen][0] == T0 + 3 * DAY  # jamais appelée avant sa 1re bougie
    assert [p.time for p in res.curve][:3] == [T0, T0 + DAY, T0 + 2 * DAY]


def test_asset_start_delays_trading():
    plan = {
        "SOL/USDT": {0: EnterLong(fraction=D(1), stop_loss_pct=D(5)), 4: EnterLong(fraction=D(1), stop_loss_pct=D(5))}
    }
    res, factory = run({"SOL/USDT": flat(7)}, plan, asset_starts={"SOL/USDT": T0 + 4 * DAY})
    assert entries(res) == [("SOL/USDT", T0 + 5 * DAY, D(10), D(100))]
    assert factory.made["SOL/USDT"].seen[0][0] == T0 + 4 * DAY


# =========================================================================== #
# Non-accès au futur, invariants, déterminisme
# =========================================================================== #


def three_assets(seed=41, n=800):
    return {
        "BTC/USDT": random_candles(n, seed=seed),
        "ETH/USDT": random_candles(n, seed=seed + 1, price=50.0),
        "SOL/USDT": random_candles(n - 150, seed=seed + 2, start=T0 + 150 * DAY, price=20.0),
    }


class Recorder(Strategy):
    def __init__(self, inner, log, sym):
        self.inner, self.log, self.sym = inner, log, sym
        self.name = inner.name

    def reset(self):
        self.inner.reset()

    def on_candle(self, ctx):
        a = self.inner.on_candle(ctx)
        self.log.append((self.sym, ctx.candle.ts, a))
        return a


@pytest.mark.parametrize("strategy, params", STRATS[:4], ids=[s for s, _ in STRATS[:4]])
def test_portfolio_never_sees_the_future(strategy, params):
    data = three_assets()
    cutoff = T0 + 600 * DAY
    altered = {
        s: [
            c if c.ts <= cutoff else replace(c, open=c.open * 3, high=c.high * 3, low=c.low * 3, close=c.close * 3)
            for c in cs
        ]
        for s, cs in data.items()
    }
    logs, results = [], []
    for d in (data, altered):
        log = []
        res = PortfolioBacktester(
            d,
            lambda s, log=log: Recorder(build_strategy(strategy, params), log, s),
            timeframe="1d",
            initial_capital=D(10000),
            limits=V2_LIMITS,
            start=T0 + 250 * DAY,
            **COSTS,
        ).run()
        logs.append([x for x in log if x[1] <= cutoff])
        results.append([f for f in res.fills if f.fill.time <= cutoff])
    assert logs[0] == logs[1] and results[0] == results[1]
    assert any(a is not None for _, _, a in logs[0])


@pytest.mark.parametrize("strategy, params", STRATS[:4], ids=[s for s, _ in STRATS[:4]])
def test_v2_invariants_on_random_portfolio(strategy, params):
    res = PortfolioBacktester(
        three_assets(),
        lambda s: build_strategy(strategy, params),
        timeframe="1d",
        initial_capital=D(10000),
        limits=V2_LIMITS,
        start=T0 + 250 * DAY,
        **COSTS,
    ).run()
    assert all(p.cash >= 0 for p in res.curve)
    assert res.max_open_risk_seen <= D("0.015")
    assert all(isinstance(p.equity, Decimal) for p in res.curve)
    assert res.final_equity == D(10000) + sum(t.trade.pnl for t in res.trades)  # tout est liquidé à la fin
    symbols = {t.symbol for t in res.trades}
    assert symbols <= {"BTC/USDT", "ETH/USDT", "SOL/USDT"} and res.trades


def test_deterministic():
    def go():
        return PortfolioBacktester(
            three_assets(),
            lambda s: build_strategy("trend_ma", {"n": "100", "k": "2.5"}),
            timeframe="1d",
            initial_capital=D(10000),
            limits=V2_LIMITS,
            start=T0 + 250 * DAY,
            **COSTS,
        ).run()

    a, b = go(), go()
    assert a.trades == b.trades and a.curve == b.curve and a.rejections == b.rejections


def test_invalid_configurations():
    with pytest.raises(ValueError):
        PortfolioLimits(sizing="kelly")
    with pytest.raises(ValueError):
        PortfolioLimits(sizing="risk")
    with pytest.raises(ValueError):
        PortfolioLimits(max_total_exposure=D(2))  # pas de levier
    with pytest.raises(ValueError, match="priorité"):
        PortfolioBacktester({"A/USDT": flat(3)}, lambda s: Scripted({}), timeframe="1d", priority=["B/USDT"])
    assert V2_LIMITS.risk_per_trade == D("0.005") and V2_LIMITS.max_open_risk == D("0.015")
    assert V2_LIMITS.max_pair_exposure == D("0.5") and V2_LIMITS.max_total_exposure == D(1)
