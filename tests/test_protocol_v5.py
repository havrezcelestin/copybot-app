"""Protocole v5 : exécution par ordres limites, garde-fous."""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from copybot.backtest import intraday as it
from copybot.backtest import research_v5 as r5
from copybot.backtest.intraday_limit import run_intraday_limit
from copybot.backtest.models import Candle
from copybot.doctor import PREREG_V5_SHA256, normalized_sha256
from tests.test_protocol_v4 import DAY, KW, T0, market, no_network, to_daily  # noqa: F401

D = Decimal
H = timedelta(hours=1)
ROOT = Path(__file__).resolve().parents[1]
KW5 = {**KW, "fee_pct": D("0.075")}


def sim(bars, daily, strat, **extra):
    return run_intraday_limit(
        bars, daily, strat, start=T0 + 60 * DAY, end=T0 + 120 * DAY, usable_from={s: T0 for s in bars}, **KW5, **extra
    )


def test_prereg_v5_frozen_and_counts():
    assert normalized_sha256(ROOT / "docs" / "phase3_preregistration_v5.md") == PREREG_V5_SHA256
    p = r5.ProtocolV5()
    assert p.conforms() and p.fee_pct == D("0.075") and p.min_orders == 200
    assert p.v2_trials + p.v3_trials + p.v4_trials + 45 + p.n_declared_extra == 186
    assert len(r5.candidates_by_key()) == 45


def test_limit_fills_only_when_price_trades_through():
    bars, daily = market()
    seen = []
    sim(bars, daily, it.Intraday("ema_cross", "1h", (("fast", 12), ("slow", 48)), False), on_order=seen.append)
    assert seen
    by = {s: {c.ts: (i, c) for i, c in enumerate(cs)} for s, cs in bars.items()}
    slip = D(1) - D(5) / 10000
    for o in seen:
        i, c = by[o["symbol"]][o["time"]]
        prev = bars[o["symbol"]][i - 1]
        if o["side"] == "buy":
            assert o["price"] == prev.close and c.low < prev.close  # limite = clôture précédente, franchie
        elif o["price"] == prev.close:
            assert c.high > prev.close  # vente limite franchie
        else:  # vente de secours au marché : la limite de la bougie précédente n'a pas été franchie
            before = bars[o["symbol"]][i - 2]
            assert o["price"] == c.open * slip and not (prev.high > before.close)
        assert o["fee"] == o["qty"] * o["price"] * D("0.00075")


def test_no_look_ahead_limit():
    for strat in (
        it.Intraday("donchian", "1h", (("n", 24),), True),
        it.Intraday("vol_breakout", "1h", (("k", "0.5"),), False),
    ):
        bars, daily = market()
        a = sim(bars, daily, strat)
        cut = T0 + 90 * DAY
        bars2 = {
            s: [c if c.ts < cut else Candle(c.ts, c.open * 2, c.high * 2, c.low * 2, c.close * 2, c.volume) for c in cs]
            for s, cs in bars.items()
        }
        b = sim(bars2, {s: to_daily(x) for s, x in bars2.items()}, strat)
        k = a.days.index(cut)
        assert a.values[: k + 1] == b.values[: k + 1]


def test_unfilled_buy_is_cancelled():
    """Un marché qui ne fait que monter (plus bas toujours au-dessus de la clôture précédente) : aucun achat."""
    cs, p = [], 100.0
    for i in range(24 * 120):
        o = p * 1.001  # ouverture en hausse : le plus bas reste au-dessus de la clôture précédente
        c = o * 1.001
        cs.append(Candle(T0 + i * H, D(f"{o:.6f}"), D(f"{c:.6f}"), D(f"{o:.6f}"), D(f"{c:.6f}"), D(1)))
        p = float(D(f"{c:.6f}"))
    bars = {"BTC/USDT": cs, "ETH/USDT": cs, "SOL/USDT": cs}
    daily = {s: to_daily(cs) for s in bars}
    res = sim(bars, daily, it.Intraday("always", "1h", (), False))
    assert res.orders == 0 and abs(res.values[-1] - D(10000)) < D("1e-20")  # 10000/3 × 3 en Decimal


def test_signals_unchanged_from_v4():
    bars, daily = market(days=40)
    b = it.Bars(bars["BTC/USDT"], H)
    s = it.Intraday("rsi_revert", "1h", (("n", 2), ("x", 20)), False).signals(
        b, daily["BTC/USDT"], np.zeros(len(b.ts), bool)
    )
    assert s.max_hold == it.RSI_MAX_HOLD


def test_cli_refuses_modified_v5_prereg(tmp_path, capsys):
    from copybot.cli import main

    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "phase3_preregistration_v5.md").write_text("modifié", encoding="utf-8")
    assert main(["research", "--protocol", "v5", "--stage", "explore", "--docs-dir", str(docs)]) == 1
    assert "MODIFIÉE" in capsys.readouterr().err


def test_holdout_refused_without_freeze(tmp_path):
    with pytest.raises(ValueError, match="non gelés"):
        r5.holdout(r5.Market(bars={}, daily={}), r5.ProtocolV5(), r5.Engine(), r5.Paths(tmp_path))
