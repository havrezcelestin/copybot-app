from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from copybot.clock import SimClock
from copybot.models import (
    Action,
    Fill,
    Order,
    Position,
    RawSignal,
    Size,
    SizeType,
    SourceKind,
    TradeIntent,
)

T0 = datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)
D = Decimal


def _fill(action, qty, price, fees="0", ref=None, order="ord_x"):
    return Fill(
        order_id=order,
        symbol="AAPL",
        action=action,
        quantity=D(qty),
        price=D(price),
        reference_price=D(ref or price),
        fees=D(fees),
        filled_at=T0,
    )


# --- RawSignal ------------------------------------------------------------- #


def test_signal_id_is_deterministic_and_ignores_received_at():
    a = RawSignal(source="channel:demo", kind=SourceKind.CHANNEL, received_at=T0, payload="BUY AAPL 10")
    b = RawSignal(
        source="channel:demo",
        kind=SourceKind.CHANNEL,
        received_at=T0 + timedelta(hours=1),
        payload="BUY AAPL 10",
    )
    assert a.id == b.id and a.id.startswith("sig_")


def test_signal_requires_timezone():
    with pytest.raises(ValidationError):
        RawSignal(source="x", kind=SourceKind.CHANNEL, received_at=datetime(2026, 1, 5), payload="x")


def test_signal_event_after_reception_refused():
    with pytest.raises(ValidationError):
        RawSignal(
            source="x",
            kind=SourceKind.DISCLOSURE,
            received_at=T0,
            event_at=T0 + timedelta(days=1),
            payload={},
        )


def test_signal_source_lag():
    s = RawSignal(
        source="disclosure:demo",
        kind=SourceKind.DISCLOSURE,
        received_at=T0,
        event_at=T0 - timedelta(days=30),
        payload={"symbol": "MSFT"},
    )
    assert s.source_lag == timedelta(days=30)


def test_signal_is_immutable():
    s = RawSignal(source="x", kind=SourceKind.CHANNEL, received_at=T0, payload="x")
    with pytest.raises(ValidationError):
        s.payload = "y"


# --- Size / TradeIntent ---------------------------------------------------- #


@pytest.mark.parametrize("value", ["0", "-5"])
def test_size_must_be_positive(value):
    with pytest.raises(ValidationError):
        Size(type=SizeType.QUANTITY, value=D(value))


def test_percent_size_capped_at_100():
    with pytest.raises(ValidationError):
        Size(type=SizeType.PERCENT_EQUITY, value=D("150"))


def _intent(**kw):
    base = dict(
        signal_id="sig_1",
        source_kind=SourceKind.CHANNEL,
        action=Action.BUY,
        symbol="$aapl",
        size=Size(type=SizeType.NOTIONAL, value=D("1000")),
        created_at=T0,
    )
    base.update(kw)
    return TradeIntent(**base)


def test_intent_normalizes_symbol():
    assert _intent().symbol == "AAPL"


def test_intent_invalid_symbol():
    with pytest.raises(ValidationError):
        _intent(symbol="12$%")


def test_stop_loss_refused_on_sell():
    with pytest.raises(ValidationError):
        _intent(action=Action.SELL, stop_loss=D("150"))


def test_unknown_field_refused():
    with pytest.raises(ValidationError):
        _intent(leverage=3)


# --- Order / Fill ---------------------------------------------------------- #


def test_order_cannot_execute_before_request():
    with pytest.raises(ValidationError):
        Order(
            intent_id="int_1",
            symbol="AAPL",
            action=Action.BUY,
            quantity=D(1),
            reference_price=D(100),
            requested_at=T0,
            execute_at=T0 - timedelta(seconds=1),
        )


def test_fill_cash_delta_and_cost():
    buy = _fill(Action.BUY, "10", "101", fees="1", ref="100")
    assert buy.cash_delta == D("-1011")
    assert buy.cost_vs_reference_bps == D(100)  # payé 1 % plus cher
    sell = _fill(Action.SELL, "10", "99", fees="1", ref="100")
    assert sell.cash_delta == D("989")
    assert sell.cost_vs_reference_bps == D(100)  # vendu 1 % moins cher


# --- Position -------------------------------------------------------------- #


def test_position_buy_sell_realized_pnl():
    p = Position(symbol="AAPL")
    p.apply_fill(_fill(Action.BUY, "10", "100", fees="1", order="o1"))
    assert p.avg_cost == D("100.1")
    realized = p.apply_fill(_fill(Action.SELL, "4", "110", fees="1", order="o2"))
    assert realized == D("38.6")  # (110 - 100.1) * 4 - 1
    assert p.quantity == D(6)


def test_position_refuses_short_sale():
    p = Position(symbol="AAPL")
    p.apply_fill(_fill(Action.BUY, "5", "100", order="o1"))
    with pytest.raises(ValueError, match="découvert"):
        p.apply_fill(_fill(Action.SELL, "6", "100", order="o2"))
    assert p.quantity == D(5)


def test_position_closed_resets_cost_and_stop():
    p = Position(symbol="AAPL", stop_loss=D(90))
    p.apply_fill(_fill(Action.BUY, "5", "100", order="o1"))
    p.apply_fill(_fill(Action.SELL, "5", "100", order="o2"))
    assert not p.is_open and p.avg_cost == 0 and p.stop_loss is None


# --- Clock ----------------------------------------------------------------- #


def test_clock_never_goes_back():
    c = SimClock(T0)
    c.advance_by(timedelta(minutes=5))
    with pytest.raises(ValueError):
        c.advance_to(T0)
