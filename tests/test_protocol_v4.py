"""Protocole v4 (day trading) : moteur intraday, grille, garde-fous."""

import random
import socket
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from copybot.backtest import intraday as it
from copybot.backtest import research_v4 as r4
from copybot.backtest.models import Candle
from copybot.doctor import PREREG_V4_SHA256, normalized_sha256

D = Decimal
UTC = timezone.utc
T0 = datetime(2024, 1, 1, tzinfo=UTC)
H = timedelta(hours=1)
DAY = timedelta(days=1)
ROOT = Path(__file__).resolve().parents[1]
KW = dict(
    initial_capital=D(10000),
    fee_pct=D("0.1"),
    slippage_bps=D(5),
    quantity_step=D("0.000001"),
    min_notional=D(5),
)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise RuntimeError("appel réseau interdit pendant les tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def hourly(days, seed, price=100.0, step=H):
    rnd = random.Random(seed)
    out, p = [], price
    n = int(days * DAY / step)
    for i in range(n):
        o = p
        c = max(0.01, o * (1 + rnd.gauss(0.0002, 0.01)))
        hi, lo = max(o, c) * (1 + abs(rnd.gauss(0, 0.003))), min(o, c) * (1 - abs(rnd.gauss(0, 0.003)))
        out.append(Candle(T0 + i * step, D(f"{o:.4f}"), D(f"{hi:.4f}"), D(f"{lo:.4f}"), D(f"{c:.4f}"), D(1)))
        p = c
    return out


def to_daily(bars):
    by = {}
    for c in bars:
        by.setdefault(c.ts.date(), []).append(c)
    return [
        Candle(
            datetime(d.year, d.month, d.day, tzinfo=UTC),
            cs[0].open,
            max(x.high for x in cs),
            min(x.low for x in cs),
            cs[-1].close,
            D(1),
        )
        for d, cs in sorted(by.items())
    ]


def market(days=120, step=H):
    bars = {
        s: hourly(days, seed, price, step)
        for s, seed, price in (("BTC/USDT", 1, 100), ("ETH/USDT", 2, 50), ("SOL/USDT", 3, 10))
    }
    return bars, {s: to_daily(b) for s, b in bars.items()}


def sim(bars, daily, strat, start=T0 + 60 * DAY, end=T0 + 120 * DAY, **extra):
    return it.run_intraday(bars, daily, strat, start=start, end=end, usable_from={s: T0 for s in bars}, **KW, **extra)


def test_grid_has_45_unique_configurations():
    keys = [c.key() for c in it.v4_candidates()]
    assert len(keys) == 45 == len(set(keys))
    assert len(r4.candidates_by_key()) == 45


def test_prereg_v4_is_frozen():
    assert normalized_sha256(ROOT / "docs" / "phase3_preregistration_v4.md") == PREREG_V4_SHA256
    p = r4.ProtocolV4()
    assert p.conforms() and p.min_orders == 200
    assert p.v2_trials + p.v3_trials + p.n_declared_extra == 19 + 77  # annexe A1 : N écrit conservé


@pytest.mark.parametrize("key", [c.key() for c in it.v4_candidates() if c.timeframe == "1h"])
def test_no_look_ahead(key):
    """Changer les prix APRÈS le jour J ne change aucune valeur jusqu'au jour J."""
    strat = r4.candidates_by_key()[key]
    bars, daily = market()
    a = sim(bars, daily, strat)
    cut = T0 + 90 * DAY
    bars2 = {
        s: [c if c.ts < cut else Candle(c.ts, c.open * 3, c.high * 3, c.low * 3, c.close * 3, c.volume) for c in cs]
        for s, cs in bars.items()
    }
    daily2 = {s: to_daily(b) for s, b in bars2.items()}
    b = sim(bars2, daily2, strat)
    k = a.days.index(cut)
    assert a.values[: k + 1] == b.values[: k + 1]
    assert all(isinstance(v, Decimal) for v in a.values)


def test_always_is_buy_and_hold():
    bars, daily = market()
    seen = []
    res = sim(bars, daily, it.Intraday("always", "1h", (), False), on_order=seen.append)
    assert res.orders == 3 and all(o["side"] == "buy" for o in seen)
    assert {o["time"] for o in seen} == {T0 + 60 * DAY}  # ouverture de la première bougie mesurée
    final = res.values[-1]
    last = {s: [c for c in cs if c.ts < T0 + 120 * DAY][-1].close for s, cs in bars.items()}
    manual = sum((o["qty"] * last[o["symbol"]] for o in seen), D(0))
    cash = sum((D(10000) / 3 - o["qty"] * o["price"] - o["fee"] for o in seen), D(0))
    assert final == manual + cash


def test_vol_breakout_never_holds_overnight():
    bars, daily = market()
    seen = []
    sim(bars, daily, it.Intraday("vol_breakout", "1h", (("k", "0.3"),), False), on_order=seen.append)
    assert seen
    by_sym = {}
    for o in seen:
        by_sym.setdefault(o["symbol"], []).append(o)
    for orders in by_sym.values():
        for buy, sell in zip(orders[::2], orders[1::2]):
            assert buy["side"] == "buy" and sell["side"] == "sell"
            assert sell["time"] <= datetime.combine(buy["time"].date() + DAY, datetime.min.time(), UTC)


def test_rsi_time_stop_and_signals_executed_next_open():
    bars, daily = market()
    seen = []
    sim(bars, daily, it.Intraday("rsi_revert", "1h", (("n", 2), ("x", 20)), False), on_order=seen.append)
    by_sym = {}
    for o in seen:
        by_sym.setdefault(o["symbol"], []).append(o)
    for orders in by_sym.values():
        for buy, sell in zip(orders[::2], orders[1::2]):
            assert timedelta(hours=1) <= sell["time"] - buy["time"] <= timedelta(hours=it.RSI_MAX_HOLD)
    opens = {(s, c.ts): c.open for s, cs in bars.items() for c in cs}
    for o in seen:  # prix = ouverture de la bougie d'exécution ± slippage
        f = D(1) + D(5) / 10000 if o["side"] == "buy" else D(1) - D(5) / 10000
        assert o["price"] == opens[(o["symbol"], o["time"])] * f


def test_float_signals_match_decimal_reference():
    """Les indicateurs en flottants donnent les mêmes signaux qu'un calcul direct en Decimal."""
    bars, daily = market(days=40)
    cs = bars["BTC/USDT"]
    b = it.Bars(cs, H)
    N = 24
    sig = it.Intraday("donchian", "1h", (("n", N),), False).signals(b, daily["BTC/USDT"], np.zeros(len(cs), bool))
    for i in range(N, len(cs)):
        hi = max(c.high for c in cs[i - N : i])
        lo = min(c.low for c in cs[i - N // 2 : i])
        assert bool(sig.enter[i]) == (cs[i].close > hi) and bool(sig.exit[i]) == (cs[i].close < lo)
    k = D("0.5")
    sig = it.Intraday("vol_breakout", "1h", (("k", "0.5"),), False).signals(
        b, daily["BTC/USDT"], np.zeros(len(cs), bool)
    )
    by_day = {d.ts.date(): d for d in daily["BTC/USDT"]}
    first_open = {}
    for c in cs:
        first_open.setdefault(c.ts.date(), c.open)
    for i, c in enumerate(cs):
        prev = by_day.get(c.ts.date() - DAY)
        last_of_day = i == len(cs) - 1 or cs[i + 1].ts.date() != c.ts.date()
        want = prev is not None and not last_of_day and c.close > first_open[c.ts.date()] + k * (prev.high - prev.low)
        assert bool(sig.enter[i]) == want


def test_regime_uses_only_closed_days():
    bars, daily = market(days=80)
    b = it.Bars(bars["ETH/USDT"], H)
    reg = it.regime_by_bar(b, daily["BTC/USDT"])
    closes = [float(x.close) for x in daily["BTC/USDT"]]
    for i in range(0, len(b.ts), 7):
        close_time = b.ts[i] + H
        closed = [k for k, d in enumerate(daily["BTC/USDT"]) if d.ts + DAY <= close_time]
        if not closed or closed[-1] < it.REGIME_SMA - 1:
            assert not reg[i]
            continue
        j = closed[-1]
        assert bool(reg[i]) == (closes[j] > sum(closes[j - 49 : j + 1]) / 50)


def test_unusable_pair_stays_in_cash():
    bars, daily = market()
    seen = []
    it.run_intraday(
        bars,
        daily,
        it.Intraday("always", "1h", (), False),
        start=T0 + 60 * DAY,
        end=T0 + 120 * DAY,
        usable_from={"BTC/USDT": T0, "ETH/USDT": T0},
        on_order=seen.append,
        **KW,
    )
    assert {o["symbol"] for o in seen} == {"BTC/USDT", "ETH/USDT"}


def test_explore_registers_and_refuses_future_data(tmp_path, monkeypatch):
    bars, daily = market(days=40)
    p = r4.ProtocolV4(measure_start=T0 + 25 * DAY, second_half=T0 + 32 * DAY, dev_end=T0 + 40 * DAY)
    paths = r4.Paths(tmp_path)
    (tmp_path / "results").mkdir()
    small = {k: v for k, v in list(r4.candidates_by_key().items())[:3]}
    monkeypatch.setattr(r4, "candidates_by_key", lambda: small)
    m = r4.Market(bars={"1h": bars, "15m": bars}, daily=daily)
    monkeypatch.setattr(r4, "usable_from", lambda d: {s: T0 for s in d})
    recs = r4.explore(m, p, r4.Engine(), paths)
    assert [r["key"] for r in recs] == list(small)
    assert r4.explore(m, p, r4.Engine(), paths) == recs  # rien n'est refait
    late = r4.ProtocolV4(measure_start=T0 + 25 * DAY, second_half=T0 + 32 * DAY, dev_end=T0 + 30 * DAY)
    with pytest.raises(ValueError, match="postérieures"):
        r4.explore(m, late, r4.Engine(), r4.Paths(tmp_path / "x"))
    paths.finalists.write_text("gel", encoding="utf-8")
    with pytest.raises(ValueError, match="registre est fermé"):
        r4.explore(m, p, r4.Engine(), paths)


def test_holdout_refused_without_freeze_or_finalist(tmp_path):
    paths = r4.Paths(tmp_path)
    m = r4.Market(bars={}, daily={})
    with pytest.raises(ValueError, match="non gelés"):
        r4.holdout(m, r4.ProtocolV4(), r4.Engine(), paths)
    (tmp_path / "results").mkdir()
    r4.freeze(
        {"n_trials": 141, "v4_trials": 45, "registry_head": "0" * 64, "code_sha256": r4.code_sha256(), "finalists": []},
        paths,
    )
    with pytest.raises(ValueError, match="registre a changé|aucun finaliste"):
        r4.holdout(m, r4.ProtocolV4(), r4.Engine(), paths)


def test_cli_refuses_modified_prereg(tmp_path, capsys):
    from copybot.cli import main

    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "phase3_preregistration_v4.md").write_text("modifié", encoding="utf-8")
    assert main(["research", "--protocol", "v4", "--stage", "explore", "--docs-dir", str(docs)]) == 1
    assert "MODIFIÉE" in capsys.readouterr().err
