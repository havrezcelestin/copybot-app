from datetime import timedelta
from decimal import Decimal

import pytest

from copybot.market.price_feed import BarPriceFeed
from copybot.models import Action, Order, Rejection, SizeType
from copybot.models import RejectReason as R
from tests.helpers import T0, H, flat_feed, intent, make_env, place

D = Decimal


@pytest.fixture
def env():
    return make_env(flat_feed([100] * 48))


def accepted(result) -> Order:
    assert isinstance(result, Order), f"refusé : {getattr(result, 'message', result)}"
    return result


def refused(result, reason) -> Rejection:
    assert isinstance(result, Rejection), f"accepté à tort : {result}"
    assert result.reason is reason, result.message
    return result


def buy_and_fill(broker, risk, qty="10", now=T0):
    accepted(place(broker, risk, intent(value=qty), now))
    broker.step(now)


# --- Stop-loss par rapport au prix au moment de l'ordre -------------------- #


def test_stop_below_price_accepted(env):
    _, broker, risk = env
    order = accepted(risk.evaluate(intent(stop="95"), broker, T0))
    assert order.stop_loss == D(95) and order.reference_price == D(100)


@pytest.mark.parametrize("stop", ["100", "100.01", "150"])
def test_stop_at_or_above_price_refused(env, stop):
    _, broker, risk = env
    msg = refused(risk.evaluate(intent(stop=stop), broker, T0), R.INVALID_STOP).message
    assert "prix actuel 100" in msg


def test_stop_checked_against_price_at_decision_time():
    _, broker, risk = make_env(flat_feed([100, 90]))
    accepted(risk.evaluate(intent(stop="95"), broker, T0))  # 95 < 100
    refused(risk.evaluate(intent(stop="95", created_at=T0 + H), broker, T0 + H), R.INVALID_STOP)  # 95 > 90


def test_stop_required_when_configured():
    _, broker, risk = make_env(flat_feed([100]), risk={"require_stop_loss": True})
    refused(risk.evaluate(intent(), broker, T0), R.MISSING_STOP)
    accepted(risk.evaluate(intent(stop="90"), broker, T0))


# --- Conversion des tailles ------------------------------------------------ #


@pytest.mark.parametrize(
    "size_type, value, qty",
    [
        (SizeType.QUANTITY, "10", "10"),
        (SizeType.NOTIONAL, "1000", "10"),
        (SizeType.PERCENT_EQUITY, "5", "5"),  # 5 % de 10 000 = 500 -> 5 actions
        (SizeType.NOTIONAL, "1000.99", "10.0099"),
        (SizeType.QUANTITY, "3.33339", "3.3333"),  # arrondi vers le bas au pas 0.0001
    ],
)
def test_size_conversion(env, size_type, value, qty):
    _, broker, risk = env
    assert accepted(risk.evaluate(intent(size_type=size_type, value=value), broker, T0)).quantity == D(qty)


def test_whole_shares_when_fractional_disabled():
    _, broker, risk = make_env(flat_feed([100]), execution={"allow_fractional": False})
    assert accepted(risk.evaluate(intent(size_type=SizeType.NOTIONAL, value="1099"), broker, T0)).quantity == D(10)
    refused(risk.evaluate(intent(size_type=SizeType.NOTIONAL, value="50"), broker, T0), R.TOO_SMALL)


def test_order_and_position_limits(env):
    _, broker, risk = env
    refused(risk.evaluate(intent(value="30"), broker, T0), R.ORDER_LIMIT)  # 3000 > 2500
    refused(risk.evaluate(intent(value="21"), broker, T0), R.POSITION_LIMIT)  # 2100 > 20 % de 10 000


def test_position_limit_counts_existing_and_pending(env):
    _, broker, risk = env
    buy_and_fill(broker, risk, "15")  # 1500 détenus
    refused(risk.evaluate(intent(value="6"), broker, T0), R.POSITION_LIMIT)  # 1500 + 600 > 2000
    accepted(risk.evaluate(intent(value="5"), broker, T0))


# --- Cash strict : frais et slippage inclus (pas de levier) ---------------- #


def cash_env():
    # 1000 de capital, slippage fixe 10 pb, 1 de frais : prix au pire = 100.10
    return make_env(
        flat_feed([100]),
        simulation={"initial_capital": "1000"},
        execution={"slippage_model": "fixed_bps", "slippage_bps": "10", "fee_per_order": "1"},
        risk={"max_order_notional": "1000", "max_position_pct": "100"},
    )


def test_cash_limit_exact_boundary():
    _, broker, risk = cash_env()
    # 9.98 x 100.10 + 1 = 999.998 <= 1000 : accepté
    order = accepted(risk.evaluate(intent(value="9.98"), broker, T0))
    # 9.99 x 100.10 + 1 = 1000.999 > 1000 : refusé, alors que 9.99 x 100 = 999 « passerait »
    msg = refused(risk.evaluate(intent(value="9.99"), broker, T0), R.INSUFFICIENT_CASH).message
    assert "slippage + frais" in msg
    broker.submit(order)
    broker.step(T0)
    assert broker.cash == D("1000") - (D("9.98") * D("100.1") + 1)
    assert broker.cash >= 0


def test_pending_orders_reserve_cash():
    feed = BarPriceFeed([*flat_feed([100] * 3)._bars["AAPL"], *flat_feed([100] * 3, symbol="MSFT")._bars["MSFT"]])
    _, broker, risk = make_env(
        feed,
        simulation={"initial_capital": "1000"},
        execution={"latency_seconds": 3600},
        risk={"max_order_notional": "1000", "max_position_pct": "100"},
    )
    accepted(place(broker, risk, intent(value="6", signal_id="a")))  # 600 réservés sur AAPL
    assert broker.available_cash == D(400)
    # Autre symbole : pas de limite de position, mais les 600 réservés ne sont plus disponibles.
    refused(risk.evaluate(intent(value="6", symbol="MSFT", signal_id="b"), broker, T0), R.INSUFFICIENT_CASH)
    accepted(risk.evaluate(intent(value="4", symbol="MSFT", signal_id="c"), broker, T0))


# --- Ventes : jamais plus que la position ---------------------------------- #


def test_sell_without_position_refused(env):
    _, broker, risk = env
    refused(risk.evaluate(intent(action=Action.SELL), broker, T0), R.NO_POSITION)


def test_sell_more_than_held_refused(env):
    _, broker, risk = env
    buy_and_fill(broker, risk, "10")
    msg = refused(risk.evaluate(intent(action=Action.SELL, value="10.5"), broker, T0), R.EXCEEDS_HOLDING).message
    assert "10.5" in msg and "10" in msg
    accepted(risk.evaluate(intent(action=Action.SELL, value="10"), broker, T0))


def test_sell_notional_converted_and_checked(env):
    _, broker, risk = env
    buy_and_fill(broker, risk, "10")
    refused(
        risk.evaluate(intent(action=Action.SELL, size_type=SizeType.NOTIONAL, value="1500"), broker, T0),
        R.EXCEEDS_HOLDING,
    )


def test_clip_policy():
    _, broker, risk = make_env(flat_feed([100]), risk={"oversell_policy": "clip"})
    buy_and_fill(broker, risk, "10")
    assert accepted(risk.evaluate(intent(action=Action.SELL, value="25"), broker, T0)).quantity == D(10)


def test_percent_of_position(env):
    _, broker, risk = env
    buy_and_fill(broker, risk, "10")
    order = accepted(
        risk.evaluate(intent(action=Action.SELL, size_type=SizeType.PERCENT_POSITION, value="50"), broker, T0)
    )
    assert order.quantity == D(5)


def test_pending_sell_reduces_sellable():
    _, broker, risk = make_env(flat_feed([100] * 3), execution={"latency_seconds": 3600})
    buy_and_fill(broker, risk, "10")
    broker.step(T0 + 2 * H)
    now = T0 + 2 * H
    accepted(place(broker, risk, intent(action=Action.SELL, value="8", created_at=now, signal_id="s1"), now))
    assert broker.sellable_quantity("AAPL") == D(2)
    refused(
        risk.evaluate(intent(action=Action.SELL, value="8", created_at=now, signal_id="s2"), broker, now),
        R.EXCEEDS_HOLDING,
    )


# --- Autres garde-fous ----------------------------------------------------- #


def test_stale_signal(env):
    _, broker, risk = env
    now = T0 + timedelta(days=1, seconds=1)
    refused(risk.evaluate(intent(created_at=T0), broker, now), R.STALE_SIGNAL)


def test_no_price(env):
    _, broker, risk = env
    refused(risk.evaluate(intent(symbol="MSFT"), broker, T0), R.NO_PRICE)


def test_daily_limit():
    _, broker, risk = make_env(flat_feed([100] * 30), risk={"max_orders_per_day": 2})
    for i in range(2):
        accepted(place(broker, risk, intent(value="1", signal_id=f"s{i}")))
    refused(risk.evaluate(intent(value="1", signal_id="s9"), broker, T0), R.DAILY_LIMIT)
    tomorrow = T0 + timedelta(hours=24)
    accepted(risk.evaluate(intent(value="1", signal_id="s10", created_at=tomorrow), broker, tomorrow))


def test_kill_switch_blocks_buys_but_allows_sells(env):
    _, broker, risk = env
    buy_and_fill(broker, risk, "10")
    broker.kill_switch_active = True
    refused(risk.evaluate(intent(value="1"), broker, T0), R.KILL_SWITCH)
    accepted(risk.evaluate(intent(action=Action.SELL, value="10"), broker, T0))


def test_latency_sets_execution_time():
    _, broker, risk = make_env(flat_feed([100]), execution={"latency_seconds": 90})
    order = accepted(risk.evaluate(intent(), broker, T0))
    assert order.execute_at - order.requested_at == timedelta(seconds=90)
