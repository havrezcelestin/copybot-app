"""Phase 3 : les 4 familles de stratégies swing pré-inscrites (docs/phase3_preregistration.md).

Règles communes (fixées a priori) :
- décision à la clôture journalière, exécution à l'ouverture suivante ; achat seulement, sans levier ;
- ATR de Wilder sur 20 jours ;
- un stop exprimé en « k × ATR » est converti en % de la clôture de décision
  (k × ATR / clôture × 100), puis appliqué au prix d'entrée RÉELLEMENT obtenu (annexe A1) ;
- stops suiveurs : k × ATR sous le plus haut atteint depuis l'entrée, relevés à chaque clôture
  par ``RaiseStop`` (un stop ne descend jamais) ;
- les entrées dépendent d'un ÉTAT (« la clôture est au-dessus de… ») : après une sortie,
  la stratégie peut revenir dès la clôture suivante si les conditions sont réunies (annexe A1).

Chaque indicateur est lu via ``ctx.history.indicator`` : jamais au-delà de la bougie courante.
"""

from __future__ import annotations

from decimal import Decimal

from copybot.backtest import indicators as ind
from copybot.backtest.models import Action, EnterLong, ExitLong, RaiseStop
from copybot.backtest.strategy import Context, Strategy

ATR_N = 20
HUNDRED = Decimal(100)
MAX_STOP_PCT = Decimal(99)


def _closes(candles):
    return [c.close for c in candles]


def _atr(ctx: Context):
    return ctx.history.indicator(("atr", ATR_N), lambda c: ind.atr_wilder(c, ATR_N))[-1]


def _sma(ctx: Context, n: int):
    return ctx.history.indicator(("sma", n), lambda c: ind.sma(_closes(c), n))


def _stop_pct(mult: Decimal, atr: Decimal, close: Decimal) -> Decimal:
    return min(mult * atr / close * HUNDRED, MAX_STOP_PCT)


def _highest_since_entry(ctx: Context) -> Decimal:
    first = ctx.index - ctx.position.bars_held + 1
    return max(ctx.history[k].high for k in range(first, ctx.index + 1))


def _trail(ctx: Context, mult: Decimal, atr: Decimal) -> Action | None:
    level = _highest_since_entry(ctx) - mult * atr
    return RaiseStop(level) if level > 0 else None


class _Swing(Strategy):
    PARAMS: dict = {}

    def describe(self) -> dict:
        return {"name": self.name, "params": {k: str(getattr(self, k)) for k in self.PARAMS}}


class TrendMA(_Swing):
    """A. Suivi de tendance filtré par la pente de la moyenne mobile."""

    name = "trend_ma"
    PARAMS = {"n": int, "k": Decimal}
    SLOPE = 20

    def __init__(self, n: int = 150, k: Decimal = Decimal(3)) -> None:
        if n < 2 or Decimal(k) <= 0:
            raise ValueError("n ≥ 2 et k > 0")
        self.n, self.k = n, Decimal(k)

    def on_candle(self, ctx: Context) -> Action | None:
        i = ctx.index
        if i < self.n - 1 + self.SLOPE:
            return None
        sma = _sma(ctx, self.n)
        atr, close, s = _atr(ctx), ctx.candle.close, sma[i]
        if ctx.position is None:
            if close > s and s > sma[i - self.SLOPE]:
                return EnterLong(fraction=Decimal(1), stop_loss_pct=_stop_pct(self.k, atr, close), tag="trend_up")
            return None
        if close < s:
            return ExitLong(tag="below_ma")
        return _trail(ctx, self.k, atr)


class Breakout(_Swing):
    """B. Cassure du plus haut des N jours précédents ; 1 % du capital risqué par trade."""

    name = "breakout"
    PARAMS = {"n": int, "stop_atr": Decimal}
    RISK = Decimal("0.01")

    def __init__(self, n: int = 20, stop_atr: Decimal = Decimal(2)) -> None:
        if n < 2 or Decimal(stop_atr) <= 0:
            raise ValueError("n ≥ 2 et stop_atr > 0")
        self.n, self.stop_atr = n, Decimal(stop_atr)
        self.exit_n = n // 2  # 55 → 27 (arrondi inférieur, annexe A1)

    def on_candle(self, ctx: Context) -> Action | None:
        i = ctx.index
        if i < max(self.n, ATR_N - 1):
            return None
        close = ctx.candle.close
        if ctx.position is None:
            hh = ctx.history.indicator(("hh", self.n), lambda c: ind.highest_previous([x.high for x in c], self.n))[i]
            if close > hh:
                return EnterLong(
                    risk_fraction=self.RISK, stop_loss_pct=_stop_pct(self.stop_atr, _atr(ctx), close), tag="breakout"
                )
            return None
        ll = ctx.history.indicator(("ll", self.exit_n), lambda c: ind.lowest_previous([x.low for x in c], self.exit_n))[
            i
        ]
        if ll is not None and close < ll:
            return ExitLong(tag="below_low")
        return None


class Pullback(_Swing):
    """C. Achat d'un repli (RSI 3 bas) seulement au-dessus de la moyenne 200 jours."""

    name = "pullback"
    PARAMS = {"rsi_threshold": Decimal, "max_bars": int}
    TREND_N, RSI_N, EXIT_N, STOP_ATR = 200, 3, 5, Decimal("2.5")

    def __init__(self, rsi_threshold: Decimal = Decimal(20), max_bars: int = 10) -> None:
        if not (0 < Decimal(rsi_threshold) < 100) or max_bars < 1:
            raise ValueError("0 < rsi_threshold < 100 et max_bars ≥ 1")
        self.rsi_threshold, self.max_bars = Decimal(rsi_threshold), max_bars

    def on_candle(self, ctx: Context) -> Action | None:
        i = ctx.index
        if i < self.TREND_N - 1:
            return None
        close = ctx.candle.close
        if ctx.position is None:
            trend = _sma(ctx, self.TREND_N)[i]
            rsi = ctx.history.indicator(("rsi", self.RSI_N), lambda c: ind.rsi_wilder(_closes(c), self.RSI_N))[i]
            if close > trend and rsi < self.rsi_threshold:
                return EnterLong(
                    fraction=Decimal(1),
                    stop_loss_pct=_stop_pct(self.STOP_ATR, _atr(ctx), close),
                    max_bars=self.max_bars,
                    tag="pullback",
                )
            return None
        if close > _sma(ctx, self.EXIT_N)[i]:
            return ExitLong(tag="above_sma5")
        return None


class TsmomVol(_Swing):
    """D. Momentum en série temporelle, taille inversement proportionnelle à la volatilité."""

    name = "tsmom_vol"
    PARAMS = {"lookback": int}
    VOL_N, TARGET_VOL, TRAIL_ATR = 30, Decimal("0.40"), Decimal(3)

    def __init__(self, lookback: int = 60) -> None:
        if lookback < 1:
            raise ValueError("lookback ≥ 1")
        self.lookback = lookback

    def on_candle(self, ctx: Context) -> Action | None:
        i = ctx.index
        if i < max(self.lookback, self.VOL_N, ATR_N - 1):
            return None
        roc = ctx.history.indicator(("roc", self.lookback), lambda c: ind.rate_of_change(_closes(c), self.lookback))[i]
        atr, close = _atr(ctx), ctx.candle.close
        if ctx.position is None:
            if roc > 0:
                vol = ctx.history.indicator(
                    ("vol", self.VOL_N), lambda c: ind.realized_volatility(_closes(c), self.VOL_N)
                )[i]
                fraction = Decimal(1) if vol <= 0 else min(Decimal(1), self.TARGET_VOL / vol)
                fraction = fraction.quantize(Decimal("0.0001"))
                if fraction <= 0:
                    return None
                return EnterLong(fraction=fraction, stop_loss_pct=_stop_pct(self.TRAIL_ATR, atr, close), tag="tsmom")
            return None
        if roc <= 0:
            return ExitLong(tag="momentum_off")
        return _trail(ctx, self.TRAIL_ATR, atr)


SWING_STRATEGIES = {cls.name: cls for cls in (TrendMA, Breakout, Pullback, TsmomVol)}

# Grilles et réglages par défaut, tels que pré-inscrits (19 combinaisons au total).
PHASE3_FAMILIES: dict[str, dict] = {
    "trend_ma": {"grid": {"n": ["100", "150", "200"], "k": ["2.5", "3.5"]}, "default": {"n": "150", "k": "3"}},
    "breakout": {"grid": {"n": ["20", "55"], "stop_atr": ["2", "3"]}, "default": {"n": "20", "stop_atr": "2"}},
    "pullback": {
        "grid": {"rsi_threshold": ["10", "20", "30"], "max_bars": ["5", "10"]},
        "default": {"rsi_threshold": "20", "max_bars": "10"},
    },
    "tsmom_vol": {"grid": {"lookback": ["30", "60", "90"]}, "default": {"lookback": "60"}},
}
