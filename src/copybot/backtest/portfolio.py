"""Moteur de portefeuille multi-actifs (protocole v2, section 2 et annexe A1).

Plusieurs paires, un seul capital, au comptant, sans levier ni vente à découvert. Chaque paire a sa
propre instance de stratégie, qui ne voit QUE ses propres bougies clôturées. Les règles d'exécution
sont celles du moteur v1 (``engine.py``) :
- décision à la clôture, exécution à l'ouverture suivante ;
- stop et take-profit liés ; un saut de prix sous le stop est exécuté à l'ouverture ;
- stop d'abord si le stop et le take-profit sont touchés dans la même bougie ;
- stop suiveur relevé après la bougie ; durée maximale ; ``RaiseStop``.

Par bougie (date) du calendrier commun, dans l'ordre de priorité des paires :
1. sorties en attente (signal, durée maximale), au prix d'ouverture ;
2. entrées en attente, au prix d'ouverture (taille, plafonds, risque ouvert) ;
3. stops et take-profits dans la bougie, puis relèvement des stops suiveurs ;
4. valorisation du portefeuille à la clôture (dernière clôture connue de chaque paire) ;
5. décisions des stratégies (sauf à la dernière date : plus d'ouverture pour exécuter).

Taille :
- ``sizing="strategy"`` : la taille demandée par la stratégie (``fraction`` ou ``risk_fraction``
  du cash), exactement comme le moteur v1. Sur une seule paire et sans plafonds, les résultats sont
  identiques à la décimale près (vérifié par les tests).
- ``sizing="risk"`` : quantité = ``risk_per_trade`` × capital de référence / (entrée − stop).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from copybot.backtest.engine import BPS, Q8, BacktestResult, _Position
from copybot.backtest.models import (
    HUNDRED,
    Action,
    Candle,
    EnterLong,
    EquityPoint,
    ExitLong,
    FillEvent,
    History,
    PositionView,
    RaiseStop,
    Rejection,
    Trade,
)
from copybot.backtest.strategy import Context, Strategy
from copybot.data.timeframes import tf_delta

_FORCED = object()  # sortie programmée par la durée maximale


@dataclass(frozen=True)
class PortfolioLimits:
    sizing: str = "strategy"  # "strategy" (comme v1) ou "risk"
    risk_per_trade: Decimal | None = None  # ex. 0.005 = 0,5 % du capital de référence
    max_open_risk: Decimal | None = None  # ex. 0.015 = 1,5 %
    max_pair_exposure: Decimal = Decimal(1)  # part du capital de référence sur une paire
    max_total_exposure: Decimal = Decimal(1)  # part du capital de référence au total

    def __post_init__(self) -> None:
        if self.sizing not in ("strategy", "risk"):
            raise ValueError("sizing doit valoir « strategy » ou « risk »")
        if self.sizing == "risk" and (self.risk_per_trade is None or not (0 < self.risk_per_trade <= Decimal("0.1"))):
            raise ValueError("sizing « risk » exige 0 < risk_per_trade ≤ 0,1")
        if self.max_open_risk is not None and not (0 < self.max_open_risk <= 1):
            raise ValueError("max_open_risk doit être dans ]0, 1]")
        for name in ("max_pair_exposure", "max_total_exposure"):
            if not (0 < getattr(self, name) <= 1):
                raise ValueError(f"{name} doit être dans ]0, 1] (pas de levier)")


# Valeurs du protocole v2 (section 0 et section 2).
V2_LIMITS = PortfolioLimits(
    sizing="risk",
    risk_per_trade=Decimal("0.005"),
    max_open_risk=Decimal("0.015"),
    max_pair_exposure=Decimal("0.5"),
    max_total_exposure=Decimal(1),
)


@dataclass(frozen=True)
class AssetTrade:
    symbol: str
    trade: Trade


@dataclass(frozen=True)
class AssetRejection:
    symbol: str
    rejection: Rejection


@dataclass(frozen=True)
class AssetFill:
    symbol: str
    fill: FillEvent


@dataclass(frozen=True)
class PortfolioPoint:
    time: datetime  # clôture de la date (ou début du backtest pour le premier point)
    cash: Decimal
    positions_value: Decimal
    equity: Decimal
    drawdown_pct: Decimal
    open_risk: Decimal  # somme des pertes possibles si chaque stop est touché (vs prix d'entrée)
    exposure: Decimal  # somme des positions au prix d'entrée
    positions: int


@dataclass
class PortfolioResult:
    strategy: dict
    settings: dict
    timeframe: str
    symbols: list[str]
    start: datetime
    end: datetime
    initial_capital: Decimal
    trades: list[AssetTrade] = field(default_factory=list)
    rejections: list[AssetRejection] = field(default_factory=list)
    fills: list[AssetFill] = field(default_factory=list)
    curve: list[PortfolioPoint] = field(default_factory=list)
    open_positions: dict[str, PositionView] = field(default_factory=dict)
    max_open_risk_seen: Decimal = Decimal(0)  # plus haut risque ouvert / capital de référence, juste après une entrée

    @property
    def final_equity(self) -> Decimal:
        return self.curve[-1].equity

    def as_backtest_result(self) -> BacktestResult:
        """Vue compatible avec ``compute_metrics`` (rendement, Sharpe, drawdown, trades…)."""
        r = BacktestResult(
            strategy=self.strategy,
            settings=self.settings,
            timeframe=self.timeframe,
            candles=len(self.curve) - 1,
            start=self.start,
            end=self.end,
            reference_open=Decimal(1),
            last_close=Decimal(1),
            initial_capital=self.initial_capital,
            trades=[t.trade for t in self.trades],
            rejections=[x.rejection for x in self.rejections],
            equity_curve=[
                EquityPoint(p.time, p.cash, p.positions_value, p.equity, p.drawdown_pct, p.positions > 0)
                for p in self.curve
            ],
            fill_events=[f.fill for f in self.fills],
        )
        return r


@dataclass
class _Book:
    symbol: str
    candles: list[Candle]
    strategy: Strategy
    start_index: int
    index: dict[datetime, int] = field(default_factory=dict)
    cache: dict = field(default_factory=dict)
    pos: _Position | None = None
    pending: Action | object | None = None
    pending_equity: Decimal = Decimal(0)
    last_close: Decimal | None = None


class PortfolioBacktester:
    def __init__(
        self,
        candles: dict[str, list[Candle]],
        strategy_factory: Callable[[str], Strategy],
        *,
        timeframe: str,
        initial_capital: Decimal = Decimal(10000),
        taker_fee_pct: Decimal = Decimal("0.1"),
        maker_fee_pct: Decimal = Decimal("0.1"),
        slippage_bps: Decimal = Decimal(5),
        quantity_step: Decimal = Decimal("0.000001"),
        min_notional: Decimal = Decimal(5),
        close_at_end: bool = True,
        start: datetime | None = None,
        asset_starts: dict[str, datetime] | None = None,
        priority: list[str] | None = None,
        limits: PortfolioLimits = PortfolioLimits(),
    ) -> None:
        if not candles:
            raise ValueError("au moins une paire est nécessaire")
        order = list(priority) if priority else list(candles)
        if sorted(order) != sorted(candles):
            raise ValueError("l'ordre de priorité doit contenir exactement les paires fournies")
        if initial_capital <= 0 or quantity_step <= 0:
            raise ValueError("capital et pas de quantité doivent être positifs")
        for sym, cs in candles.items():
            for a, b in zip(cs, cs[1:]):
                if b.ts <= a.ts:
                    raise ValueError(f"{sym} : bougies non triées ou en double autour de {b.ts}")
        self.candles = candles
        self.factory = strategy_factory
        self.timeframe = timeframe
        self.step = tf_delta(timeframe)
        self.initial_capital = Decimal(initial_capital)
        self.taker = Decimal(taker_fee_pct) / HUNDRED
        self.maker = Decimal(maker_fee_pct) / HUNDRED
        self.slip = Decimal(slippage_bps) / BPS
        self.qstep = Decimal(quantity_step)
        self.min_notional = Decimal(min_notional)
        self.close_at_end = close_at_end
        self.start = start
        self.asset_starts = asset_starts or {}
        self.priority = order
        self.limits = limits

    # ------------------------------------------------------------- Prix --- #
    # Mêmes formules et mêmes arrondis que le moteur v1.

    def _buy_price(self, price: Decimal) -> Decimal:
        return (price * (1 + self.slip)).quantize(Q8, rounding=ROUND_CEILING)

    def _sell_price(self, price: Decimal) -> Decimal:
        return (price * (1 - self.slip)).quantize(Q8, rounding=ROUND_FLOOR)

    @staticmethod
    def _fee(notional: Decimal, rate: Decimal) -> Decimal:
        return (notional * rate).quantize(Q8, rounding=ROUND_CEILING)

    def _floor_qty(self, qty: Decimal) -> Decimal:
        return (qty / self.qstep).to_integral_value(rounding=ROUND_FLOOR) * self.qstep

    # ------------------------------------------------------------ Boucle --- #

    def run(self) -> PortfolioResult:
        books: list[_Book] = []
        for sym in self.priority:
            cs = self.candles[sym]
            first_allowed = max(filter(None, [self.start, self.asset_starts.get(sym)]), default=None)
            start_index = next((i for i, c in enumerate(cs) if first_allowed is None or c.ts >= first_allowed), len(cs))
            strategy = self.factory(sym)
            strategy.reset()
            books.append(_Book(sym, cs, strategy, start_index, {c.ts: i for i, c in enumerate(cs)}))
        timeline = sorted({c.ts for b in books for c in b.candles if self.start is None or c.ts >= self.start})
        if len(timeline) < 2:
            raise ValueError("au moins 2 dates sont nécessaires")
        self.books = books
        result = PortfolioResult(
            strategy={
                "name": books[0].strategy.describe().get("name"),
                "per_symbol": {b.symbol: b.strategy.describe() for b in books},
            },
            settings=self.settings(),
            timeframe=self.timeframe,
            symbols=list(self.priority),
            start=timeline[0],
            end=timeline[-1] + self.step,
            initial_capital=self.initial_capital,
        )
        self.cash = self.initial_capital
        self.peak = self.initial_capital
        for b in books:  # dernière clôture connue avant le début (valorisation)
            before = [c for c in b.candles if c.ts < timeline[0]]
            b.last_close = before[-1].close if before else None
        result.curve.append(
            PortfolioPoint(timeline[0], self.cash, Decimal(0), self.cash, Decimal(0), Decimal(0), Decimal(0), 0)
        )

        for ti, t in enumerate(timeline):
            bars = {b.symbol: b.index[t] for b in books if t in b.index}
            # 1. sorties, puis 2. entrées, à l'ouverture (ordre de priorité)
            for b in books:
                if b.symbol in bars and b.pending is not None and not isinstance(b.pending, EnterLong):
                    self._exit_pending(b, bars[b.symbol], result)
            for b in books:
                if b.symbol in bars and isinstance(b.pending, EnterLong):
                    self._enter(b, bars[b.symbol], result)
            # 3. stops / take-profits dans la bougie, puis stops suiveurs
            for b in books:
                if b.symbol in bars and b.pos is not None:
                    i = bars[b.symbol]
                    self._check_exits(b, b.candles[i], i, result)
                    if b.pos is not None:
                        self._raise_trailing(b, b.candles[i])
            # 4. valorisation
            for b in books:
                if b.symbol in bars:
                    b.last_close = b.candles[bars[b.symbol]].close
            self._mark(t + self.step, result)
            # 5. décisions (pas à la dernière date)
            if ti < len(timeline) - 1:
                equity = result.curve[-1].equity
                for b in books:
                    i = bars.get(b.symbol)
                    if i is None or i < b.start_index:
                        continue
                    p = b.pos
                    if p is not None and p.max_bars is not None and i - p.entry_index + 1 >= p.max_bars:
                        b.pending = _FORCED
                        continue
                    ctx = Context(
                        i,
                        b.candles[i],
                        History(b.candles, i + 1, b.cache),
                        self._view(b, i),
                        self.cash,
                        equity,
                        self.timeframe,
                    )
                    action = b.strategy.on_candle(ctx)
                    if isinstance(action, RaiseStop):
                        self._raise_stop(b, action, b.candles[i], result)
                    elif action is not None:
                        b.pending, b.pending_equity = action, equity

        if self.close_at_end and any(b.pos is not None for b in books):
            for b in books:
                if b.pos is not None:
                    last = b.candles[-1]
                    self._close(
                        b,
                        self._sell_price(last.close),
                        self.taker,
                        last.ts + self.step,
                        len(b.candles) - 1,
                        "end",
                        result,
                    )
            result.curve.pop()
            self._mark(timeline[-1] + self.step, result)
        for b in books:
            if b.pos is not None:
                result.open_positions[b.symbol] = self._view(b, len(b.candles) - 1)
        return result

    def settings(self) -> dict:
        lim = self.limits
        return {
            "timeframe": self.timeframe,
            "initial_capital": str(self.initial_capital),
            "taker_fee_pct": str(self.taker * HUNDRED),
            "maker_fee_pct": str(self.maker * HUNDRED),
            "slippage_bps": str(self.slip * BPS),
            "quantity_step": str(self.qstep),
            "min_notional": str(self.min_notional),
            "close_at_end": self.close_at_end,
            "priority": self.priority,
            "sizing": lim.sizing,
            "risk_per_trade": str(lim.risk_per_trade) if lim.risk_per_trade is not None else None,
            "max_open_risk": str(lim.max_open_risk) if lim.max_open_risk is not None else None,
            "max_pair_exposure": str(lim.max_pair_exposure),
            "max_total_exposure": str(lim.max_total_exposure),
        }

    # --------------------------------------------------------- Exécution --- #

    def _reject(self, b: _Book, c: Candle, reason: str, detail: str, result: PortfolioResult) -> None:
        result.rejections.append(AssetRejection(b.symbol, Rejection(c.ts, reason, detail)))

    def _exit_pending(self, b: _Book, i: int, result: PortfolioResult) -> None:
        action, b.pending = b.pending, None
        c = b.candles[i]
        if action is _FORCED:
            self._close(b, self._sell_price(c.open), self.taker, c.ts, i, "max_bars", result)
            return
        if not isinstance(action, ExitLong):
            raise TypeError(f"action inconnue : {action!r}")
        if b.pos is None:
            self._reject(b, c, "NO_POSITION", "sortie demandée sans position", result)
            return
        self._close(b, self._sell_price(c.open), self.taker, c.ts, i, "signal", result)

    def _open_risk(self) -> Decimal:
        total = Decimal(0)
        for b in self.books:
            p = b.pos
            if p is not None:
                stop = p.stop_loss if p.stop_loss is not None else Decimal(0)
                total += p.quantity * max(Decimal(0), p.entry_price - stop)
        return total

    def _exposure(self) -> Decimal:
        return sum((b.pos.quantity * b.pos.entry_price for b in self.books if b.pos is not None), Decimal(0))

    def _enter(self, b: _Book, i: int, result: PortfolioResult) -> None:
        action: EnterLong = b.pending
        ref_equity = b.pending_equity
        b.pending = None
        c = b.candles[i]
        if b.pos is not None:
            self._reject(b, c, "ALREADY_IN_POSITION", "une seule position par paire", result)
            return
        price = self._buy_price(c.open)
        stop, tp = action.stop_loss, action.take_profit
        if action.stop_loss_pct is not None:
            stop = (price * (1 - action.stop_loss_pct / HUNDRED)).quantize(Q8, rounding=ROUND_FLOOR)
        if action.take_profit_pct is not None:
            tp = (price * (1 + action.take_profit_pct / HUNDRED)).quantize(Q8, rounding=ROUND_CEILING)
        if stop is not None and stop >= price:
            self._reject(
                b, c, "INVALID_STOP", f"stop {stop} ≥ prix d'entrée {price} : il se déclencherait aussitôt", result
            )
            return
        if tp is not None and tp <= price:
            self._reject(b, c, "INVALID_TAKE_PROFIT", f"take-profit {tp} ≤ prix d'entrée {price}", result)
            return

        lim = self.limits
        unit_cost = price * (1 + self.taker)
        if lim.sizing == "risk":
            if stop is None:
                self._reject(b, c, "NO_STOP", "taille selon le risque : un stop est obligatoire", result)
                return
            qty = lim.risk_per_trade * ref_equity / (price - stop)
        elif action.fraction is not None:  # comme le moteur v1
            qty = self.cash * action.fraction / unit_cost
        else:
            qty = self.cash * action.risk_fraction / (price - stop)
        caps = [self.cash / unit_cost]
        if lim.max_pair_exposure < 1 or lim.sizing == "risk":
            caps.append(lim.max_pair_exposure * ref_equity / price)
        if lim.max_total_exposure < 1 or lim.sizing == "risk":
            caps.append(max(Decimal(0), lim.max_total_exposure * ref_equity - self._exposure()) / price)
        qty = self._floor_qty(min([qty, *caps]))
        notional = qty * price
        fee = self._fee(notional, self.taker)
        while qty > 0 and notional + fee > self.cash:  # frais arrondis au 1e-8 supérieur (comme v1)
            qty -= self.qstep
            notional = qty * price
            fee = self._fee(notional, self.taker)
        if qty <= 0 or notional < self.min_notional:
            self._reject(b, c, "TOO_SMALL", f"ordre de {notional:.2f} < minimum {self.min_notional}", result)
            return
        if notional + fee > self.cash:  # garde-fou (ne doit pas arriver)
            self._reject(b, c, "INSUFFICIENT_CASH", f"coût {notional + fee} > cash {self.cash}", result)
            return
        if lim.max_open_risk is not None:
            new_risk = qty * (price - stop) if stop is not None else notional
            total = self._open_risk() + new_risk
            if total > lim.max_open_risk * ref_equity:
                self._reject(
                    b,
                    c,
                    "OPEN_RISK_LIMIT",
                    f"risque ouvert {total:.2f} > {lim.max_open_risk * HUNDRED} % de {ref_equity:.2f}",
                    result,
                )
                return
        self.cash -= notional + fee
        result.fills.append(AssetFill(b.symbol, FillEvent(c.ts, i, "buy", qty, price, fee, "entry")))
        b.pos = _Position(
            qty,
            price,
            fee,
            c.ts,
            i,
            stop,
            tp,
            action.tag,
            initial_stop=stop,
            trailing_pct=action.trailing_stop_pct,
            highest=price,
            max_bars=action.max_bars,
        )
        if lim.max_open_risk is not None and ref_equity > 0:
            result.max_open_risk_seen = max(result.max_open_risk_seen, self._open_risk() / ref_equity)

    def _check_exits(self, b: _Book, c: Candle, i: int, result: PortfolioResult) -> None:
        p = b.pos
        sl, tp = p.stop_loss, p.take_profit
        if p.entry_index != i:  # saut de prix à l'ouverture (position déjà ouverte avant cette bougie)
            if sl is not None and c.open <= sl:
                self._close(b, self._sell_price(c.open), self.taker, c.ts, i, self._stop_reason(b), result)
                return
            if tp is not None and c.open >= tp:
                self._close(b, c.open.quantize(Q8, rounding=ROUND_FLOOR), self.maker, c.ts, i, "take_profit", result)
                return
        if sl is not None and c.low <= sl:  # le stop d'abord si les deux sont touchés (prudence)
            self._close(b, self._sell_price(sl), self.taker, c.ts, i, self._stop_reason(b), result)
        elif tp is not None and c.high >= tp:
            self._close(b, tp, self.maker, c.ts, i, "take_profit", result)

    @staticmethod
    def _stop_reason(b: _Book) -> str:
        return "trailing_stop" if b.pos.stop_loss != b.pos.initial_stop else "stop_loss"

    def _raise_stop(self, b: _Book, action: RaiseStop, c: Candle, result: PortfolioResult) -> None:
        p = b.pos
        if p is None:
            self._reject(b, c, "NO_POSITION", "relèvement de stop sans position", result)
            return
        level = action.stop_loss.quantize(Q8, rounding=ROUND_FLOOR)
        if p.stop_loss is None or level > p.stop_loss:
            p.stop_loss = level

    def _raise_trailing(self, b: _Book, c: Candle) -> None:
        p = b.pos
        p.highest = max(p.highest, c.high)
        if p.trailing_pct is None:
            return
        level = (p.highest * (1 - p.trailing_pct / HUNDRED)).quantize(Q8, rounding=ROUND_FLOOR)
        if p.stop_loss is None or level > p.stop_loss:
            p.stop_loss = level

    def _close(
        self, b: _Book, price: Decimal, fee_rate: Decimal, when: datetime, i: int, reason: str, result: PortfolioResult
    ) -> None:
        p = b.pos
        notional = p.quantity * price
        fee = self._fee(notional, fee_rate)
        result.fills.append(AssetFill(b.symbol, FillEvent(when, i, "sell", p.quantity, price, fee, reason)))
        self.cash += notional - fee
        if self.cash < 0:
            raise AssertionError(f"cash négatif ({self.cash})")
        result.trades.append(
            AssetTrade(
                b.symbol,
                Trade(
                    entry_time=p.entry_time,
                    entry_price=p.entry_price,
                    quantity=p.quantity,
                    entry_fee=p.entry_fee,
                    exit_time=when,
                    exit_price=price,
                    exit_fee=fee,
                    exit_reason=reason,
                    stop_loss=p.initial_stop,
                    take_profit=p.take_profit,
                    bars_held=i - p.entry_index + 1,
                    tag=p.tag,
                    final_stop=p.stop_loss,
                ),
            )
        )
        b.pos = None

    def _mark(self, when: datetime, result: PortfolioResult) -> None:
        value = sum((b.pos.quantity * b.last_close for b in self.books if b.pos is not None), Decimal(0))
        equity = self.cash + value
        self.peak = max(self.peak, equity)
        dd = (self.peak - equity) / self.peak * HUNDRED
        result.curve.append(
            PortfolioPoint(
                when,
                self.cash,
                value,
                equity,
                dd,
                self._open_risk(),
                self._exposure(),
                sum(b.pos is not None for b in self.books),
            )
        )

    @staticmethod
    def _view(b: _Book, i: int) -> PositionView | None:
        p = b.pos
        if p is None:
            return None
        return PositionView(p.quantity, p.entry_price, p.entry_time, p.stop_loss, p.take_profit, i - p.entry_index + 1)
