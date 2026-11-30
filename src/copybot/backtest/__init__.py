"""Phase 2 : moteur de backtest réaliste (Decimal, frais, slippage, stop-loss / take-profit liés)."""

from copybot.backtest.engine import Backtester, BacktestResult, run_backtest
from copybot.backtest.models import Candle, EnterLong, ExitLong, History, RaiseStop, Trade
from copybot.backtest.strategy import STRATEGIES, BuyAndHold, Context, Strategy

__all__ = [
    "STRATEGIES",
    "BacktestResult",
    "Backtester",
    "BuyAndHold",
    "Candle",
    "Context",
    "EnterLong",
    "ExitLong",
    "History",
    "RaiseStop",
    "Strategy",
    "Trade",
    "run_backtest",
]
