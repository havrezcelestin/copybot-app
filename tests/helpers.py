"""Outils partagés par les tests : configuration et prix construits à la main."""

import copy
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from copybot.arms.paper_broker import PaperBroker
from copybot.arms.risk import RiskManager
from copybot.arms.slippage import SlippageModel
from copybot.config import settings_from_dict
from copybot.market.price_feed import Bar, BarPriceFeed
from copybot.models import Action, Size, SizeType, SourceKind, TradeIntent

T0 = datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)
H = timedelta(hours=1)
D = Decimal

BASE_CONFIG = {
    "simulation": {"mode": "paper", "seed": 42, "initial_capital": "10000", "start": "2026-01-05T14:30:00Z"},
    "execution": {
        "latency_seconds": 0,
        "slippage_model": "none",
        "slippage_bps": "0",
        "fee_per_order": "0",
        "fee_bps": "0",
    },
    "risk": {
        "symbol_whitelist": ["AAPL", "MSFT", "TSLA"],
        "max_order_notional": "2500",
        "max_position_pct": "20",
        "min_order_notional": "1",
        "max_signal_age_seconds": 86400,
    },
}


def make_settings(**sections):
    """make_settings(execution={"latency_seconds": 60}, risk={...}) : fusionne avec la base."""
    data = copy.deepcopy(BASE_CONFIG)
    for section, values in sections.items():
        data.setdefault(section, {}).update(values)
    return settings_from_dict(data)


def bar(t, o, h=None, low=None, c=None, symbol="AAPL"):
    o = D(str(o))
    c = D(str(c)) if c is not None else o
    h = D(str(h)) if h is not None else max(o, c)
    low = D(str(low)) if low is not None else min(o, c)
    return Bar(symbol, t, o, h, low, c)


def flat_feed(prices, symbol="AAPL", start=T0, step=H):
    """Une barre par heure ; chaque prix est à la fois open/high/low/close."""
    return BarPriceFeed(bar(start + i * step, p, symbol=symbol) for i, p in enumerate(prices))


def make_env(feed, **sections):
    settings = make_settings(**sections)
    slip = SlippageModel.from_settings(settings)
    broker = PaperBroker(settings, feed, slip)
    risk = RiskManager(settings, feed, slip)
    return settings, broker, risk


def intent(
    action=Action.BUY,
    size_type=SizeType.QUANTITY,
    value="10",
    symbol="AAPL",
    stop=None,
    created_at=T0,
    signal_id="sig_test",
):
    return TradeIntent(
        signal_id=signal_id,
        source_kind=SourceKind.CHANNEL,
        action=action,
        symbol=symbol,
        size=Size(type=size_type, value=D(str(value))),
        stop_loss=D(str(stop)) if stop is not None else None,
        created_at=created_at,
    )


def place(broker, risk, it, now=T0):
    """Évalue une intention ; si acceptée, la soumet au courtier. Renvoie le résultat."""
    result = risk.evaluate(it, broker, now)
    if hasattr(result, "execute_at"):
        broker.submit(result)
    return result
