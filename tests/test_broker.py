from decimal import Decimal

import pytest

from copybot.arms.paper_broker import PaperBroker
from copybot.arms.risk import RiskManager
from copybot.arms.slippage import SlippageModel
from copybot.market.price_feed import BarPriceFeed, SyntheticPriceFeed
from copybot.models import Action, Fill, Order, Rejection, SizeType
from copybot.models import RejectReason as R
from tests.helpers import T0, H, bar, flat_feed, intent, make_env, make_settings, place

D = Decimal


def only_fill(events) -> Fill:
    fills = [e for e in events if isinstance(e, Fill)]
    assert len(fills) == 1, events
    return fills[0]


# --- Latence, slippage, frais ---------------------------------------------- #


def test_execution_uses_price_after_latency():
    _, broker, risk = make_env(
        flat_feed([100, 110]),
        execution={"latency_seconds": 3600, "slippage_model": "fixed_bps", "slippage_bps": "10", "fee_per_order": "1"},
    )
    order = place(broker, risk, intent(value="10"))
    assert broker.step(T0 + H / 2) == []  # pas encore exécuté
    fill = only_fill(broker.step(T0 + H))
    assert fill.price == D("110.1100")  # 110 + 10 pb
    assert fill.reference_price == D(100)
    assert fill.cost_vs_reference_bps == D("1011")  # 10,11 % payé en plus à cause du retard
    assert fill.filled_at == order.execute_at
    assert broker.cash == D(10000) - D("1101.10") - D(1)
    assert broker.reserved_cash == 0


def test_sell_slippage_and_realized_pnl():
    _, broker, risk = make_env(flat_feed([100, 120]), execution={"slippage_model": "fixed_bps", "slippage_bps": "10"})
    place(broker, risk, intent(value="10"))
    broker.step(T0)
    now = T0 + H
    broker.step(now)
    place(broker, risk, intent(action=Action.SELL, value="10", created_at=now), now)
    fill = only_fill(broker.step(now))
    assert fill.price == D("119.8800")
    pos = broker.positions["AAPL"]
    assert not pos.is_open and pos.realized_pnl == (D("119.88") - D("100.1")) * 10


def test_cash_rechecked_at_execution_after_price_jump():
    _, broker, risk = make_env(
        flat_feed([100, 200]),
        simulation={"initial_capital": "1000"},
        execution={"latency_seconds": 3600},
        risk={"max_order_notional": "1000", "max_position_pct": "100"},
    )
    assert isinstance(place(broker, risk, intent(value="9")), Order)  # 900 au prix de décision
    events = broker.step(T0 + H)  # le prix a doublé pendant la latence : 1800 > 1000
    assert len(events) == 1 and isinstance(events[0], Rejection)
    assert events[0].reason is R.INSUFFICIENT_CASH and "latence" in events[0].message
    assert broker.cash == D(1000) and broker.available_cash == D(1000)
    assert broker.fills == []


def test_broker_refuses_oversell_even_without_risk_module():
    settings, broker, risk = make_env(flat_feed([100]))
    place(broker, risk, intent(value="5"))
    broker.step(T0)
    rogue = Order(
        intent_id="x",
        symbol="AAPL",
        action=Action.SELL,
        quantity=D(6),
        reference_price=D(100),
        requested_at=T0,
        execute_at=T0,
    )
    with pytest.raises(ValueError, match="vendable"):
        broker.submit(rogue)
    assert broker.holding("AAPL") == D(5)


def test_broker_refuses_unaffordable_order_without_risk_module():
    _, broker, _ = make_env(flat_feed([100]))
    rogue = Order(
        intent_id="x",
        symbol="AAPL",
        action=Action.BUY,
        quantity=D(101),
        reference_price=D(100),
        requested_at=T0,
        execute_at=T0,
    )
    with pytest.raises(ValueError, match="cash"):
        broker.submit(rogue)


def test_broker_requires_paper_mode():
    settings = make_settings()
    object.__setattr__(settings.simulation, "mode", "live")  # contourne volontairement la validation
    with pytest.raises(RuntimeError):
        PaperBroker(settings, flat_feed([100]), SlippageModel("none", D(0)))


# --- Stop-loss : déclenchement et saut de prix ----------------------------- #


def stop_env(next_bar, latency=0):
    feed = BarPriceFeed([bar(T0, 100), next_bar])
    return make_env(feed, execution={"latency_seconds": latency})


def test_stop_triggered_intrabar_fills_at_stop():
    _, broker, risk = stop_env(bar(T0 + H, 99, h=100, low=94, c=97))
    place(broker, risk, intent(value="10", stop="95"))
    broker.step(T0)
    fill = only_fill(broker.step(T0 + H))
    assert (fill.action, fill.price, fill.quantity, fill.filled_at) == (Action.SELL, D(95), D(10), T0 + H)
    assert not broker.positions["AAPL"].is_open


def test_stop_gap_fills_at_worse_open_price():
    _, broker, risk = stop_env(bar(T0 + H, 90, h=91, low=88, c=89))  # ouverture sous le stop
    place(broker, risk, intent(value="10", stop="95"))
    broker.step(T0)
    fill = only_fill(broker.step(T0 + H))
    assert fill.price == D(90)  # pas 95 : le saut de prix coûte 5 par action
    assert fill.reference_price == D(95)
    assert fill.cost_vs_reference_bps > 500
    assert broker.positions["AAPL"].realized_pnl == D(-100)


def test_stop_gap_with_slippage():
    feed = BarPriceFeed([bar(T0, 100), bar(T0 + H, 90, h=91, low=88, c=89)])
    _, broker, risk = make_env(feed, execution={"slippage_model": "fixed_bps", "slippage_bps": "10"})
    place(broker, risk, intent(value="10", stop="95"))
    broker.step(T0)
    assert only_fill(broker.step(T0 + H)).price == D("89.9100")


def test_stop_not_triggered_above_stop():
    _, broker, risk = stop_env(bar(T0 + H, 99, h=100, low=95.01, c=97))
    place(broker, risk, intent(value="10", stop="95"))
    broker.step(T0)
    assert broker.step(T0 + H) == []
    assert broker.positions["AAPL"].quantity == D(10)


def test_stop_armed_only_after_fill():
    # Le creux à 90 a lieu PENDANT la latence, avant l'exécution : il ne doit pas compter.
    feed = BarPriceFeed([bar(T0, 100), bar(T0 + H, 92, low=90, c=99), bar(T0 + 2 * H, 99), bar(T0 + 3 * H, 99, low=98)])
    _, broker, risk = make_env(feed, execution={"latency_seconds": 7200})
    place(broker, risk, intent(value="10", stop="95"))
    events = broker.step(T0 + 3 * H)
    assert [e.action for e in events if isinstance(e, Fill)] == [Action.BUY]
    assert broker.positions["AAPL"].quantity == D(10)


def test_stop_has_no_latency_and_cancels_pending_sell():
    # La vente du signal (latence 1 h) arriverait à T0+3h ; le stop part dès la barre de T0+2h.
    feed = BarPriceFeed([bar(T0, 100), bar(T0 + H, 100), bar(T0 + 2 * H, 93, low=92, c=93), bar(T0 + 3 * H, 93)])
    _, broker, risk = make_env(feed, execution={"latency_seconds": 3600})
    place(broker, risk, intent(value="10", stop="95"))
    broker.step(T0 + H)  # achat exécuté à 100
    now = T0 + H
    place(broker, risk, intent(action=Action.SELL, value="10", created_at=now, signal_id="s"), now)
    events = broker.step(T0 + 3 * H)
    fills = [e for e in events if isinstance(e, Fill)]
    assert len(fills) == 1 and fills[0].price == D(93) and fills[0].filled_at == T0 + 2 * H
    assert broker.pending_orders == [] and broker.holding("AAPL") == 0


# --- Arrêt d'urgence (drawdown maximal) ------------------------------------ #


def kill_env(prices):
    return make_env(
        flat_feed(prices),
        risk={"max_order_notional": "10000", "max_position_pct": "100", "max_drawdown_pct": "25"},
    )


def test_kill_switch_triggers_at_max_drawdown():
    _, broker, risk = kill_env([100, 80, 70, 100])
    place(broker, risk, intent(value="90"))  # 9000 investis sur 10 000
    broker.step(T0)
    broker.step(T0 + H)  # 80 : équité 8200, drawdown 18 %
    assert not broker.kill_switch_active
    broker.step(T0 + 2 * H)  # 70 : équité 7300, drawdown 27 %
    assert broker.kill_switch_active and broker.kill_switch_at == T0 + 2 * H
    assert broker.equity_curve[-1].drawdown_pct == D(27)

    now = T0 + 2 * H
    r = risk.evaluate(intent(value="1", created_at=now), broker, now)
    assert isinstance(r, Rejection) and r.reason is R.KILL_SWITCH
    assert isinstance(risk.evaluate(intent(action=Action.SELL, value="90", created_at=now), broker, now), Order)

    broker.step(T0 + 3 * H)  # le prix remonte : l'arrêt reste actif
    assert broker.kill_switch_active


def test_no_kill_switch_below_threshold():
    _, broker, risk = kill_env([100, 80])
    place(broker, risk, intent(value="90"))
    broker.step(T0 + H)
    assert not broker.kill_switch_active
    assert broker.equity_curve[-1].equity == D(8200)


# --- Reproductibilité d'une simulation complète ---------------------------- #


def run_sim(seed):
    settings = make_settings(
        simulation={"seed": seed},
        execution={"slippage_model": "random_bps", "slippage_bps": "8", "fee_per_order": "1", "latency_seconds": 1800},
        risk={"max_signal_age_seconds": 10**9},
    )
    feed = SyntheticPriceFeed(settings.risk.symbol_whitelist, T0, seed=seed, horizon_days=5, gap_probability=0.05)
    slip = SlippageModel.from_settings(settings)
    broker, risk = PaperBroker(settings, feed, slip), RiskManager(settings, feed, slip)
    for i in range(0, 100, 4):
        now = T0 + i * H
        broker.step(now)
        for sym in ("AAPL", "MSFT", "TSLA"):
            action = Action.BUY if (i // 4) % 3 else Action.SELL
            size = (SizeType.NOTIONAL, "500") if action is Action.BUY else (SizeType.PERCENT_POSITION, "50")
            it = intent(
                action=action, size_type=size[0], value=size[1], symbol=sym, created_at=now, signal_id=f"{sym}{i}"
            )
            place(broker, risk, it, now)
        assert broker.cash >= 0
    broker.step(T0 + 100 * H)
    return broker


def test_full_run_is_reproducible():
    a, b, c = run_sim(42), run_sim(42), run_sim(43)
    assert len(a.fills) > 20
    assert [(f.id, f.price, f.fees) for f in a.fills] == [(f.id, f.price, f.fees) for f in b.fills]
    assert a.equity_curve == b.equity_curve
    assert [f.price for f in a.fills] != [f.price for f in c.fills]
    assert all(p.cash >= 0 for p in a.equity_curve)
