"""Tests du moteur de backtest (phase 2). AUCUN appel réseau : les connexions sont bloquées."""

import json
import socket
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

import pandas as pd
import pytest

pytest.importorskip("duckdb")

from copybot.backtest import Backtester, BuyAndHold, Candle, EnterLong, ExitLong, Strategy  # noqa: E402
from copybot.backtest.metrics import compute_metrics  # noqa: E402
from copybot.backtest.report import export_backtest, load_candles  # noqa: E402
from copybot.cli import main  # noqa: E402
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


def candles(*ohlc, start=T0, step=DAY):
    """candles((o, h, l, c), …) ; un seul nombre = bougie plate."""
    out = []
    for i, x in enumerate(ohlc):
        o, h, low, c = (x, x, x, x) if not isinstance(x, tuple) else x
        out.append(Candle(start + i * step, D(str(o)), D(str(h)), D(str(low)), D(str(c)), D(1)))
    return out


class Scripted(Strategy):
    """Renvoie l'action prévue pour l'index de bougie donné ; enregistre ce qu'elle a vu."""

    name = "scripted"

    def __init__(self, actions):
        self.actions = actions
        self.seen = []

    def reset(self):
        self.seen = []

    def on_candle(self, ctx):
        self.seen.append(ctx)
        return self.actions.get(ctx.index)


def bt(cs, strategy, **kw):
    params = dict(
        timeframe="1d",
        initial_capital=D(10000),
        taker_fee_pct=D(0),
        maker_fee_pct=D(0),
        slippage_bps=D(0),
        quantity_step=D("0.000001"),
        min_notional=D(0),
    )
    params.update(kw)
    return Backtester(cs, strategy, **params).run()


# --------------------------------------------------------------------------- #
# Buy & hold : validation analytique exacte
# --------------------------------------------------------------------------- #


def expected_buy_and_hold(cs, capital, taker, slip_bps, step):
    """Calcul à la main, indépendant du moteur."""
    fee, slip = taker / 100, slip_bps / 10000
    buy = (cs[1].open * (1 + slip)).quantize(Q8, rounding=ROUND_CEILING)
    qty = (capital / (buy * (1 + fee)) / step).to_integral_value(rounding=ROUND_FLOOR) * step
    cost = qty * buy + (qty * buy * fee).quantize(Q8, rounding=ROUND_CEILING)
    sell = (cs[-1].close * (1 - slip)).quantize(Q8, rounding=ROUND_FLOOR)
    proceeds = qty * sell - (qty * sell * fee).quantize(Q8, rounding=ROUND_CEILING)
    return capital - cost + proceeds


@pytest.mark.parametrize("fee, slip", [(D(0), D(0)), (D("0.1"), D(5)), (D("0.075"), D(20))])
def test_buy_and_hold_matches_hand_calculation(fee, slip):
    cs = candles((100, 102, 99, 101), (101.5, 110, 100, 108), (108, 125, 107, 120), (120, 121, 115, 118))
    r = bt(cs, BuyAndHold(), taker_fee_pct=fee, maker_fee_pct=fee, slippage_bps=slip)
    assert r.final_equity == expected_buy_and_hold(cs, D(10000), fee, slip, D("0.000001"))
    [t] = r.trades
    assert t.entry_time == cs[1].ts and t.exit_reason == "end"
    assert isinstance(t.pnl, Decimal) and r.final_equity == D(10000) + t.pnl


def test_buy_and_hold_without_costs_equals_market():
    cs = candles(100, 200, 250, 300)
    r = bt(cs, BuyAndHold(), quantity_step=D("0.00000001"))
    assert r.final_equity == pytest.approx(D(10000) * 300 / 200, rel=D("1e-9"))
    m = compute_metrics(r)
    assert D(m["total_return_pct"]) == D(m["market_gross_return_pct"]) == D("50.00")


def test_buy_and_hold_keeps_position_open_when_asked():
    cs = candles(100, 100, 120)
    r = bt(cs, BuyAndHold(), close_at_end=False)
    assert r.trades == [] and r.open_position is not None
    assert r.final_equity == D(12000)


# --------------------------------------------------------------------------- #
# Pas d'accès au futur, exécution à l'ouverture suivante
# --------------------------------------------------------------------------- #


def test_strategy_sees_only_closed_candles_and_fills_next_open():
    cs = candles((100, 105, 95, 104), (110, 112, 108, 111), 111, 111)
    s = Scripted({0: EnterLong(fraction=D(1))})
    r = bt(cs, s, slippage_bps=D(10))
    for ctx in s.seen:
        assert len(ctx.history) == ctx.index + 1 and ctx.history[-1] == ctx.candle
        with pytest.raises(IndexError, match="futur"):
            ctx.history[ctx.index + 1]
        assert ctx.history[:] == cs[: ctx.index + 1]
    assert len(s.seen) == len(cs) - 1  # pas de décision à la dernière bougie (rien pour l'exécuter)
    [t] = r.trades
    assert t.entry_time == cs[1].ts
    assert t.entry_price == D("110.11")  # ouverture SUIVANTE (110), pas la clôture vue (104), + 10 pb


def test_context_reports_position_and_cash():
    cs = candles(100, 100, 100, 100)
    s = Scripted({0: EnterLong(fraction=D("0.5"), stop_loss=D(90))})
    bt(cs, s)
    assert s.seen[0].position is None and s.seen[0].cash == D(10000)
    p = s.seen[1].position
    assert p.quantity == D(50) and p.stop_loss == D(90) and p.bars_held == 1
    assert s.seen[1].cash == D(5000) and s.seen[1].equity == D(10000)


# --------------------------------------------------------------------------- #
# Stop-loss / take-profit
# --------------------------------------------------------------------------- #


def one_trade(cs, action, **kw):
    r = bt(cs, Scripted({0: action}), **kw)
    assert len(r.trades) == 1, r.rejections
    return r, r.trades[0]


def test_stop_loss_intrabar_with_slippage_and_taker_fee():
    cs = candles(100, 100, (98, 99, 89, 95), 95)
    r, t = one_trade(
        cs,
        EnterLong(fraction=D(1), stop_loss=D(90), take_profit=D(120)),
        taker_fee_pct=D("0.1"),
        maker_fee_pct=D("0.02"),
        slippage_bps=D(10),
    )
    assert t.exit_reason == "stop_loss" and t.exit_time == cs[2].ts
    assert t.exit_price == D("89.91")  # 90 − 10 pb
    assert t.exit_fee == (t.quantity * D("89.91") * D("0.001")).quantize(Q8, rounding=ROUND_CEILING)


def test_stop_gap_fills_at_worse_open():
    cs = candles(100, 100, (85, 86, 80, 84), 84)
    _, t = one_trade(cs, EnterLong(fraction=D(1), stop_loss=D(90)))
    assert t.exit_reason == "stop_loss" and t.exit_price == D(85)  # pas 90 : le saut coûte 5


def test_take_profit_is_limit_order_with_maker_fee():
    cs = candles(100, 100, (105, 121, 104, 118), 118)
    _, t = one_trade(
        cs,
        EnterLong(fraction=D(1), stop_loss=D(90), take_profit=D(120)),
        taker_fee_pct=D("0.1"),
        maker_fee_pct=D("0.02"),
        slippage_bps=D(10),
    )
    assert t.exit_reason == "take_profit" and t.exit_price == D(120)  # prix limite exact, sans slippage
    assert t.exit_fee == (t.quantity * D(120) * D("0.0002")).quantize(Q8, rounding=ROUND_CEILING)


def test_take_profit_gap_up_fills_at_open():
    cs = candles(100, 100, (130, 135, 128, 131), 131)
    _, t = one_trade(cs, EnterLong(fraction=D(1), take_profit=D(120)))
    assert t.exit_reason == "take_profit" and t.exit_price == D(130)


def test_stop_and_take_profit_same_candle_assumes_stop_first():
    cs = candles(100, 100, (100, 125, 85, 110), 110)
    _, t = one_trade(cs, EnterLong(fraction=D(1), stop_loss=D(90), take_profit=D(120)))
    assert t.exit_reason == "stop_loss" and t.exit_price == D(90)


def test_stop_can_trigger_on_entry_candle():
    cs = candles(100, (100, 101, 88, 95), 95)
    _, t = one_trade(cs, EnterLong(fraction=D(1), stop_loss=D(90)))
    assert t.exit_reason == "stop_loss" and t.exit_time == cs[1].ts and t.bars_held == 1


def test_no_exit_when_levels_not_touched():
    cs = candles(100, 100, (100, 119, 91, 110), 110)
    r = bt(cs, Scripted({0: EnterLong(fraction=D(1), stop_loss=D(90), take_profit=D(120))}), close_at_end=False)
    assert r.trades == [] and r.open_position.quantity == D(100)


@pytest.mark.parametrize(
    "action, reason",
    [
        (EnterLong(fraction=D(1), stop_loss=D(100)), "INVALID_STOP"),  # stop au prix d'entrée
        (EnterLong(fraction=D(1), stop_loss=D(150)), "INVALID_STOP"),
        (EnterLong(fraction=D(1), take_profit=D(100)), "INVALID_TAKE_PROFIT"),
    ],
)
def test_invalid_levels_rejected(action, reason):
    r = bt(candles(100, 100, 100), Scripted({0: action}))
    assert r.trades == [] and [x.reason for x in r.rejections] == [reason]


# --------------------------------------------------------------------------- #
# Taille, cash, garde-fous
# --------------------------------------------------------------------------- #


def test_risk_fraction_sizing_loses_about_risk_at_stop():
    cs = candles(100, 100, (100, 100, 90, 92), 92)
    r, t = one_trade(cs, EnterLong(risk_fraction=D("0.01"), stop_loss=D(90)))
    assert t.quantity == D(10)  # 1 % de 10 000 = 100 ; 100 / (100 − 90) = 10 unités
    assert t.pnl == D(-100)


def test_full_fraction_never_exceeds_cash():
    cs = candles(100, 100, 100)
    r = bt(cs, Scripted({0: EnterLong(fraction=D(1))}), taker_fee_pct=D("0.1"), slippage_bps=D(50), close_at_end=False)
    assert all(p.cash >= 0 for p in r.equity_curve)
    assert r.equity_curve[-1].cash < D("0.02")  # presque tout investi, sans jamais passer sous zéro


def test_quantity_rounded_down_and_min_notional():
    cs = candles(30000, 30000, 30000)
    r = bt(
        cs,
        Scripted({0: EnterLong(fraction=D(1))}),
        initial_capital=D(100),
        quantity_step=D("0.001"),
        close_at_end=False,
    )
    assert r.open_position.quantity == D("0.003")  # 100 / 30 000 = 0,00333… → 0,003
    tiny = bt(
        cs,
        Scripted({0: EnterLong(fraction=D("0.01"))}),
        initial_capital=D(100),
        quantity_step=D("0.000001"),
        min_notional=D(5),
    )
    assert [x.reason for x in tiny.rejections] == ["TOO_SMALL"]


def test_exit_signal_and_invalid_sequences():
    cs = candles(100, 100, 110, 120, 120)
    s = Scripted({0: ExitLong(), 1: EnterLong(fraction=D(1)), 2: EnterLong(fraction=D(1)), 3: ExitLong()})
    r = bt(cs, s, slippage_bps=D(10))
    assert [x.reason for x in r.rejections] == ["NO_POSITION", "ALREADY_IN_POSITION"]
    [t] = r.trades
    assert t.exit_reason == "signal" and t.exit_time == cs[4].ts and t.exit_price == D("119.88")


def test_equity_identity_and_decimal_everywhere():
    cs = candles(100, (101, 104, 99, 103), (103, 104, 92, 95), (95, 99, 94, 98), (98, 112, 97, 111), 111)
    s = Scripted({0: EnterLong(fraction=D(1), stop_loss=D(93)), 3: EnterLong(fraction=D("0.8"), take_profit=D(110))})
    r = bt(cs, s, taker_fee_pct=D("0.1"), maker_fee_pct=D("0.05"), slippage_bps=D(5))
    assert [t.exit_reason for t in r.trades] == ["stop_loss", "take_profit"]
    assert r.final_equity == D(10000) + sum(t.pnl for t in r.trades)
    for p in r.equity_curve:
        assert all(isinstance(v, Decimal) for v in (p.cash, p.position_value, p.equity, p.drawdown_pct))
        assert p.cash >= 0


def test_deterministic():
    cs = candles(100, (101, 104, 99, 103), (103, 104, 92, 95), 98, 111)
    a = bt(cs, BuyAndHold(), taker_fee_pct=D("0.1"), slippage_bps=D(5))
    b = bt(cs, BuyAndHold(), taker_fee_pct=D("0.1"), slippage_bps=D(5))
    assert a.trades == b.trades and a.equity_curve == b.equity_curve


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(fraction=None),
        dict(fraction=D(0)),
        dict(fraction=D("1.5")),
        dict(fraction=D(1), risk_fraction=D("0.01"), stop_loss=D(1)),
        dict(risk_fraction=D("0.01")),
        dict(risk_fraction=D("0.5"), stop_loss=D(1)),
        dict(fraction=D(1), stop_loss=D(-1)),
    ],
)
def test_invalid_actions(kwargs):
    with pytest.raises(ValueError):
        EnterLong(**kwargs)


def test_invalid_inputs():
    with pytest.raises(ValueError):
        bt(candles(100), BuyAndHold())
    cs = candles(100, 101)
    with pytest.raises(ValueError, match="triées"):
        bt([cs[1], cs[0]], BuyAndHold())
    with pytest.raises(ValueError):
        Candle(T0, D(10), D(9), D(8), D(10))  # haut sous l'ouverture


# --------------------------------------------------------------------------- #
# Métriques
# --------------------------------------------------------------------------- #


def test_metrics_drawdown_and_trades():
    cs = candles(100, 100, 150, 75, 120)
    r = bt(cs, BuyAndHold())
    m = compute_metrics(r)
    assert D(m["max_drawdown_pct"]) == D("50.00")  # 15 000 → 7 500
    assert D(m["total_return_pct"]) == D("20.00") and m["trades"] == 1 and m["win_rate_pct"] == 100
    assert m["exposure_pct"] == 80.0  # en position à 4 clôtures sur 5
    assert m["sharpe"] is not None and m["volatility_annual_pct"] > 0


def test_metrics_flat_strategy():
    class Nothing(Strategy):
        name = "nothing"

        def on_candle(self, ctx):
            return None

    m = compute_metrics(bt(candles(100, 110, 120), Nothing()))
    assert D(m["total_return_pct"]) == 0 and m["sharpe"] is None and m["trades"] == 0
    assert D(m["market_gross_return_pct"]) == D("9.09")  # 110 → 120


def test_profit_factor():
    cs = candles(100, 100, (100, 100, 90, 95), 95, (95, 120, 95, 118), 118)
    s = Scripted({0: EnterLong(fraction=D(1), stop_loss=D(90)), 3: EnterLong(fraction=D(1), take_profit=D(110))})
    m = compute_metrics(bt(cs, s))
    assert m["trades"] == 2 and m["win_rate_pct"] == 50.0
    assert m["exits_by_reason"] == {"stop_loss": 1, "take_profit": 1}
    # perte : 100 unités de 100 à 90 = −1 000 ; gain : 9 000 / 95 = 94,74 unités de 95 à 110 = +1 421
    assert m["profit_factor"] == pytest.approx((110 - 95) * (9000 / 95) / 1000, rel=1e-3)


# --------------------------------------------------------------------------- #
# Base de données, exports et CLI (sans réseau)
# --------------------------------------------------------------------------- #


def fill_store(path, n=60, exchange="bybit", symbol="BTC/USDT"):
    rows = []
    price = 30000.0
    for i in range(n):
        o = price
        c = o * (1.01 if i % 3 else 0.985)
        rows.append(
            [T0 + i * DAY, round(o, 2), round(max(o, c) * 1.005, 2), round(min(o, c) * 0.995, 2), round(c, 2), 123.456]
        )
        price = c
    df = pd.DataFrame(rows, columns=["ts_utc", "open", "high", "low", "close", "volume"])
    with CandleStore(path) as s:
        s.upsert(exchange, symbol, "1d", df, fetched_at=T0 + n * DAY)
    return rows


def test_load_candles_exact_decimals(tmp_path):
    rows = fill_store(tmp_path / "m.duckdb", n=5)
    with CandleStore(tmp_path / "m.duckdb", read_only=True) as s:
        cs = load_candles(s, "bybit", "BTC/USDT", "1d")
    assert len(cs) == 5 and cs[0].ts == T0 and cs[0].ts.tzinfo is not None
    assert cs[1].open == D(repr(rows[1][1])) and isinstance(cs[1].close, Decimal)


def test_export(tmp_path):
    cs = candles(100, 100, (100, 100, 90, 95), 95)
    r = bt(cs, Scripted({0: EnterLong(fraction=D(1), stop_loss=D(91))}))
    files = export_backtest(r, tmp_path / "out", {"exchange": "test"})
    summary = json.loads(files["summary"].read_text(encoding="utf-8"))
    assert summary["metrics"]["trades"] == 1 and summary["source"] == {"exchange": "test"}
    assert files["trades"].read_bytes().startswith(b"\xef\xbb\xbf")
    trades = pd.read_csv(files["trades"], encoding="utf-8-sig")
    assert trades["exit_reason"].tolist() == ["stop_loss"]
    assert len(pd.read_csv(files["equity"], encoding="utf-8-sig")) == len(r.equity_curve)


def test_cli_backtest(tmp_path, capsys):
    db = tmp_path / "m.duckdb"
    fill_store(db)
    out_base = tmp_path / "bt"
    cfg = tmp_path / "settings.toml"
    cfg.write_text(
        (
            '[simulation]\nmode = "paper"\ninitial_capital = "10000"\nstart = 2026-01-05T14:30:00Z\n'
            '[risk]\nsymbol_whitelist = ["AAPL"]\nmax_order_notional = "2500"\n'
            f'[backtest]\noutput_dir = "{out_base.as_posix()}"\n'
        ),
        encoding="utf-8",
    )
    assert main(["backtest", "--config", str(cfg), "--db", str(db), "--name", "bh"]) == 0
    out = capsys.readouterr().out
    assert "buy_and_hold" in out and "Rendement total (net)" in out and "Marché brut" in out
    summary = json.loads((out_base / "bh" / "backtest_summary.json").read_text(encoding="utf-8"))
    assert summary["metrics"]["candles"] == 60 and summary["metrics"]["trades"] == 1
    # même nom = refus ; stratégie inconnue ; série absente ; base absente
    assert main(["backtest", "--config", str(cfg), "--db", str(db), "--name", "bh"]) == 1
    assert main(["backtest", "--config", str(cfg), "--db", str(db), "--strategy", "magie"]) == 1
    assert main(["backtest", "--config", str(cfg), "--db", str(db), "--symbol", "ETH/USDT", "--no-export"]) == 1
    assert main(["backtest", "--config", str(cfg), "--db", str(tmp_path / "x.duckdb")]) == 1
    err = capsys.readouterr().err
    assert "existe déjà" in err and "magie" in err and "pas assez de bougies" in err and "introuvable" in err
