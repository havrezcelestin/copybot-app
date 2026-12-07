"""Moteur de backtest réaliste, bougie par bougie, au comptant, sans levier.

Déroulement pour chaque bougie i (ouverture → clôture) :
1. **Ouverture** : l'action décidée à la clôture précédente est exécutée au prix
   d'ouverture, slippage défavorable inclus (ordre au marché, frais « taker »).
2. **Pendant la bougie** : si une position est ouverte, on vérifie le stop-loss et le
   take-profit, enregistrés comme un ordre lié (le premier touché annule l'autre) :
   - ouverture déjà sous le stop (saut de prix) → vente au prix d'ouverture, pire que le stop ;
   - ouverture déjà au-dessus du take-profit → vente au prix d'ouverture (ordre limite
     exécuté au meilleur prix disponible) ;
   - stop ET take-profit dans la même bougie → on suppose le **stop d'abord** (hypothèse
     prudente : les bougies ne disent pas lequel a été touché en premier) ;
   - stop : ordre au marché déclenché → slippage + frais taker ;
     take-profit : ordre limite → exécuté à son prix, sans slippage, frais « maker ».
3. **Clôture** : le stop suiveur est relevé avec le plus haut de la bougie (après les
   contrôles : on ne sait pas si le plus haut est venu avant ou après le plus bas) ; le
   capital est valorisé au prix de clôture ; si la durée maximale est atteinte, une sortie
   au marché est programmée pour l'ouverture suivante ; sinon la stratégie reçoit la bougie
   clôturée et l'historique (jamais le futur) et peut renvoyer une action.

Bougies d'échauffement : avec ``start_index = k``, les k premières bougies servent
seulement d'historique (calcul des indicateurs) ; le capital et les trades commencent à la
bougie k. Les fenêtres glissantes et les comparaisons par période s'en servent.

Garde-fous : jamais de cash négatif (le coût frais compris doit tenir dans le cash),
pas de vente à découvert (on ne vend que la position détenue), une seule position à
la fois, quantités arrondies VERS LE BAS au pas de la paire, montant minimal par ordre.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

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

Q8 = Decimal("0.00000001")  # précision des prix et montants (8 décimales)
BPS = Decimal(10_000)


@dataclass
class _Position:
    quantity: Decimal
    entry_price: Decimal
    entry_fee: Decimal
    entry_time: datetime
    entry_index: int
    stop_loss: Decimal | None  # niveau courant (relevé par le stop suiveur)
    take_profit: Decimal | None
    tag: str
    initial_stop: Decimal | None = None
    trailing_pct: Decimal | None = None
    highest: Decimal = Decimal(0)
    max_bars: int | None = None


@dataclass
class BacktestResult:
    strategy: dict
    settings: dict
    timeframe: str
    candles: int
    start: datetime  # ouverture de la 1re bougie
    end: datetime  # clôture de la dernière bougie
    reference_open: Decimal  # ouverture de la 2e bougie : 1re exécution possible (décision à la 1re clôture)
    last_close: Decimal
    initial_capital: Decimal
    trades: list[Trade] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)
    equity_curve: list[EquityPoint] = field(default_factory=list)
    open_position: PositionView | None = None
    fill_events: list[FillEvent] = field(default_factory=list)
    forced_exits: list[int] = field(default_factory=list)  # bougies où la durée maximale a imposé une sortie
    pending_action: Action | None = None  # action décidée à la dernière bougie, pas encore exécutée
    pending_forced_exit: bool = False

    @property
    def final_equity(self) -> Decimal:
        return self.equity_curve[-1].equity


class Backtester:
    def __init__(
        self,
        candles: list[Candle],
        strategy: Strategy,
        *,
        timeframe: str,
        initial_capital: Decimal = Decimal(10000),
        taker_fee_pct: Decimal = Decimal("0.1"),
        maker_fee_pct: Decimal = Decimal("0.1"),
        slippage_bps: Decimal = Decimal(5),
        quantity_step: Decimal = Decimal("0.000001"),
        min_notional: Decimal = Decimal(5),
        close_at_end: bool = True,
        start_index: int = 0,
        decide: Callable[[int, Context, Action | None], Action | None] | None = None,
        decide_on_last: bool = False,
    ) -> None:
        if len(candles) < 2:
            raise ValueError("au moins 2 bougies sont nécessaires")
        last_allowed = len(candles) - (1 if decide_on_last else 2)
        if not 0 <= start_index <= last_allowed:
            raise ValueError("start_index doit laisser au moins 2 bougies à trader")
        for a, b in zip(candles, candles[1:]):
            if b.ts <= a.ts:
                raise ValueError(f"bougies non triées ou en double autour de {b.ts}")
        if initial_capital <= 0 or quantity_step <= 0:
            raise ValueError("capital et pas de quantité doivent être positifs")
        self.candles = candles
        self.strategy = strategy
        self.timeframe = timeframe
        self.step = tf_delta(timeframe)
        self.initial_capital = Decimal(initial_capital)
        self.taker = Decimal(taker_fee_pct) / HUNDRED
        self.maker = Decimal(maker_fee_pct) / HUNDRED
        self.slip = Decimal(slippage_bps) / BPS
        self.qstep = Decimal(quantity_step)
        self.min_notional = Decimal(min_notional)
        self.close_at_end = close_at_end
        self.start_index = start_index
        # Point de décision optionnel : reçoit chaque action proposée par la stratégie et renvoie
        # celle à appliquer (ou None). Sert au module d'exécution (contrôles, journal). Par défaut :
        # l'action de la stratégie telle quelle, ce qui laisse le backtest inchangé.
        self.decide = decide
        # En exécution réelle ou simulée, la dernière bougie clôturée est justement celle sur laquelle
        # il faut décider (l'ordre partira à l'ouverture suivante, pas encore connue).
        self.decide_on_last = decide_on_last
        self.result: BacktestResult | None = None

    @classmethod
    def from_config(
        cls,
        cfg,
        candles: list[Candle],
        strategy: Strategy,
        *,
        start_index: int = 0,
        initial_capital: Decimal | None = None,
    ) -> Backtester:
        return cls(
            candles,
            strategy,
            timeframe=cfg.timeframe,
            initial_capital=cfg.initial_capital if initial_capital is None else initial_capital,
            taker_fee_pct=cfg.taker_fee_pct,
            maker_fee_pct=cfg.maker_fee_pct,
            slippage_bps=cfg.slippage_bps,
            quantity_step=cfg.quantity_step,
            min_notional=cfg.min_notional,
            close_at_end=cfg.close_at_end,
            start_index=start_index,
        )

    def settings(self) -> dict:
        return {
            "timeframe": self.timeframe,
            "initial_capital": str(self.initial_capital),
            "taker_fee_pct": str(self.taker * HUNDRED),
            "maker_fee_pct": str(self.maker * HUNDRED),
            "slippage_bps": str(self.slip * BPS),
            "quantity_step": str(self.qstep),
            "min_notional": str(self.min_notional),
            "close_at_end": self.close_at_end,
            "execution": "décision à la clôture, exécution à l'ouverture suivante",
            "intrabar": "stop avant take-profit si les deux sont touchés dans la même bougie",
        }

    # ------------------------------------------------------------- Prix --- #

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

    def run(self) -> BacktestResult:
        self.strategy.reset()
        candles, k = self.candles, self.start_index
        first, last = candles[k], candles[-1]
        result = BacktestResult(
            strategy=self.strategy.describe(),
            settings=self.settings(),
            timeframe=self.timeframe,
            candles=len(candles) - k,
            start=first.ts,
            end=last.ts + self.step,
            reference_open=candles[min(k + 1, len(candles) - 1)].open,
            last_close=last.close,
            initial_capital=self.initial_capital,
        )
        self.result = result
        self.cash = self.initial_capital
        self.pos: _Position | None = None
        self.peak = self.initial_capital
        result.equity_curve.append(EquityPoint(first.ts, self.cash, Decimal(0), self.cash, Decimal(0), False))
        pending: Action | None = None
        cache: dict = {}  # séries d'indicateurs, calculées une fois pour ce backtest

        for i in range(k, len(candles)):
            c = candles[i]
            if pending is not None:
                self._execute(pending, c, i, result)
                pending = None
            if self.pos is not None:
                self._check_exits(c, i, result)
            if self.pos is not None:
                self._raise_trailing_stop(c)
            self._mark(c, result)
            # À la dernière bougie, plus aucune ouverture pour exécuter (sauf en exécution : decide_on_last).
            if i < len(candles) - 1 or self.decide_on_last:
                p = self.pos
                if p is not None and p.max_bars is not None and i - p.entry_index + 1 >= p.max_bars:
                    pending = _MAX_BARS_EXIT  # durée maximale atteinte : sortie à l'ouverture suivante
                    result.forced_exits.append(i)
                    continue
                ctx = Context(
                    i,
                    c,
                    History(candles, i + 1, cache),
                    self._view(i),
                    self.cash,
                    result.equity_curve[-1].equity,
                    self.timeframe,
                )
                action = self.strategy.on_candle(ctx)
                if self.decide is not None:
                    action = self.decide(i, ctx, action)
                if isinstance(action, RaiseStop):  # effet immédiat, pour les bougies suivantes
                    self._raise_stop(action, c, result)
                else:
                    pending = action

        result.pending_forced_exit = pending is _MAX_BARS_EXIT
        result.pending_action = None if pending is _MAX_BARS_EXIT else pending
        if self.pos is not None:
            if self.close_at_end:
                self._close(
                    self._sell_price(last.close), self.taker, last.ts + self.step, len(candles) - 1, "end", result
                )
                result.equity_curve.pop()
                self._mark(last, result)
            else:
                result.open_position = self._view(len(candles) - 1)
        return result

    # --------------------------------------------------------- Exécution --- #

    def _execute(self, action: Action, c: Candle, i: int, result: BacktestResult) -> None:
        if action is _MAX_BARS_EXIT:
            self._close(self._sell_price(c.open), self.taker, c.ts, i, "max_bars", result)
            return
        if isinstance(action, ExitLong):
            if self.pos is None:
                result.rejections.append(Rejection(c.ts, "NO_POSITION", "sortie demandée sans position"))
                return
            self._close(self._sell_price(c.open), self.taker, c.ts, i, "signal", result)
            return
        if not isinstance(action, EnterLong):
            raise TypeError(f"action inconnue : {action!r}")
        if self.pos is not None:
            result.rejections.append(Rejection(c.ts, "ALREADY_IN_POSITION", "une seule position à la fois"))
            return

        price = self._buy_price(c.open)
        stop, tp = action.stop_loss, action.take_profit
        if action.stop_loss_pct is not None:
            stop = (price * (1 - action.stop_loss_pct / HUNDRED)).quantize(Q8, rounding=ROUND_FLOOR)
        if action.take_profit_pct is not None:
            tp = (price * (1 + action.take_profit_pct / HUNDRED)).quantize(Q8, rounding=ROUND_CEILING)
        if stop is not None and stop >= price:
            result.rejections.append(
                Rejection(c.ts, "INVALID_STOP", f"stop {stop} ≥ prix d'entrée {price} : il se déclencherait aussitôt")
            )
            return
        if tp is not None and tp <= price:
            result.rejections.append(
                Rejection(c.ts, "INVALID_TAKE_PROFIT", f"take-profit {tp} ≤ prix d'entrée {price}")
            )
            return

        unit_cost = price * (1 + self.taker)  # coût d'une unité, frais compris
        max_qty = self.cash / unit_cost
        if action.fraction is not None:
            qty = self.cash * action.fraction / unit_cost
        else:  # risque fixe : perte ≈ risk_fraction × capital si le stop est touché
            risk_per_unit = price - stop
            qty = self.cash * action.risk_fraction / risk_per_unit
        qty = self._floor_qty(min(qty, max_qty))
        notional = qty * price
        fee = self._fee(notional, self.taker)
        # Les frais sont arrondis au 1e-8 SUPÉRIEUR : avec un pas de quantité très fin, le coût
        # peut dépasser le cash d'une fraction de centime. On retire alors un pas, autant que nécessaire.
        while qty > 0 and notional + fee > self.cash:
            qty -= self.qstep
            notional = qty * price
            fee = self._fee(notional, self.taker)
        if qty <= 0 or notional < self.min_notional:
            result.rejections.append(
                Rejection(c.ts, "TOO_SMALL", f"ordre de {notional:.2f} < minimum {self.min_notional}")
            )
            return
        if notional + fee > self.cash:  # ne doit pas arriver (quantité plafonnée) : garde-fou
            result.rejections.append(Rejection(c.ts, "INSUFFICIENT_CASH", f"coût {notional + fee} > cash {self.cash}"))
            return
        self.cash -= notional + fee
        result.fill_events.append(FillEvent(c.ts, i, "buy", qty, price, fee, "entry"))
        self.pos = _Position(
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

    def _check_exits(self, c: Candle, i: int, result: BacktestResult) -> None:
        p = self.pos
        sl, tp = p.stop_loss, p.take_profit
        entered_now = p.entry_index == i
        # Saut de prix à l'ouverture (seulement si la position existait déjà avant cette bougie).
        if not entered_now:
            if sl is not None and c.open <= sl:
                self._close(self._sell_price(c.open), self.taker, c.ts, i, self._stop_reason(), result)
                return
            if tp is not None and c.open >= tp:
                self._close(c.open.quantize(Q8, rounding=ROUND_FLOOR), self.maker, c.ts, i, "take_profit", result)
                return
        if sl is not None and c.low <= sl:  # prioritaire si les deux sont touchés (prudence)
            self._close(self._sell_price(sl), self.taker, c.ts, i, self._stop_reason(), result)
        elif tp is not None and c.high >= tp:
            self._close(tp, self.maker, c.ts, i, "take_profit", result)

    def _raise_stop(self, action: RaiseStop, c: Candle, result: BacktestResult) -> None:
        p = self.pos
        if p is None:
            result.rejections.append(Rejection(c.ts, "NO_POSITION", "relèvement de stop sans position"))
            return
        level = action.stop_loss.quantize(Q8, rounding=ROUND_FLOOR)
        if p.stop_loss is None or level > p.stop_loss:  # un stop ne descend jamais
            p.stop_loss = level

    def _stop_reason(self) -> str:
        p = self.pos
        return "trailing_stop" if p.stop_loss != p.initial_stop else "stop_loss"

    def _raise_trailing_stop(self, c: Candle) -> None:
        """Relève le stop suiveur avec le plus haut de la bougie qui vient de se terminer."""
        p = self.pos
        p.highest = max(p.highest, c.high)
        if p.trailing_pct is None:
            return
        level = (p.highest * (1 - p.trailing_pct / HUNDRED)).quantize(Q8, rounding=ROUND_FLOOR)
        if p.stop_loss is None or level > p.stop_loss:
            p.stop_loss = level

    def _close(
        self, price: Decimal, fee_rate: Decimal, when: datetime, i: int, reason: str, result: BacktestResult
    ) -> None:
        p = self.pos
        notional = p.quantity * price
        fee = self._fee(notional, fee_rate)
        result.fill_events.append(FillEvent(when, i, "sell", p.quantity, price, fee, reason))
        self.cash += notional - fee
        if self.cash < 0:  # invariant : jamais de cash négatif
            raise AssertionError(f"cash négatif ({self.cash})")
        result.trades.append(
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
            )
        )
        self.pos = None

    def _mark(self, c: Candle, result: BacktestResult) -> None:
        value = self.pos.quantity * c.close if self.pos else Decimal(0)
        equity = self.cash + value
        self.peak = max(self.peak, equity)
        dd = (self.peak - equity) / self.peak * HUNDRED
        result.equity_curve.append(EquityPoint(c.ts + self.step, self.cash, value, equity, dd, self.pos is not None))

    def _view(self, i: int) -> PositionView | None:
        p = self.pos
        if p is None:
            return None
        return PositionView(p.quantity, p.entry_price, p.entry_time, p.stop_loss, p.take_profit, i - p.entry_index + 1)


_MAX_BARS_EXIT = object()  # sortie interne programmée par la durée maximale


def run_backtest(
    candles: list[Candle], strategy: Strategy, cfg, *, start_index: int = 0, initial_capital: Decimal | None = None
) -> BacktestResult:
    return Backtester.from_config(
        cfg, candles, strategy, start_index=start_index, initial_capital=initial_capital
    ).run()
