"""Courtier fictif (paper trading) : le seul « bras » de ce prototype.

Il ne fait aucun appel réseau et ne connaît aucun courtier réel. Il :
- garde le cash, les positions et les ordres en attente (latence) ;
- exécute les ordres au prix du marché **à l'heure d'exécution** (décision +
  latence), plus le slippage défavorable et les frais ;
- refait la vérification du cash à l'exécution : si le prix a monté pendant la
  latence et que le cash ne suffit plus, l'ordre est refusé (jamais de cash
  négatif, donc jamais de levier) ;
- refuse toute vente supérieure à la position (pas de vente à découvert) ;
- surveille les stop-loss barre par barre. Si une barre s'ouvre déjà sous le
  stop (saut de prix), la vente se fait à l'ouverture, pire que le stop ;
  sinon elle se fait au stop. Le slippage s'applique dans les deux cas ;
- suit le capital et déclenche l'arrêt d'urgence si le drawdown dépasse le
  seuil (l'arrêt est définitif pour la simulation).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from copybot.arms.slippage import SlippageModel, compute_fees, worst_case_buy_cost
from copybot.market.price_feed import BarPriceFeed
from copybot.models import Action, Fill, Order, Position, Rejection, RejectReason

HUNDRED = Decimal(100)


@dataclass(frozen=True)
class EquityPoint:
    time: datetime
    cash: Decimal
    positions_value: Decimal
    equity: Decimal
    drawdown_pct: Decimal


@dataclass(frozen=True)
class _Pending:
    order: Order
    reserved_cash: Decimal  # BUY : coût maximal réservé ; SELL : 0


class PaperBroker:
    def __init__(self, settings, feed: BarPriceFeed, slippage: SlippageModel) -> None:
        if settings.simulation.mode != "paper":  # défense en profondeur
            raise RuntimeError("PaperBroker n'accepte que le mode simulation")
        self.s = settings
        self.feed = feed
        self.slippage = slippage
        self.cash: Decimal = settings.simulation.initial_capital
        self.positions: dict[str, Position] = {}
        self.fills: list[Fill] = []
        self.rejections: list[Rejection] = []
        self.equity_curve: list[EquityPoint] = []
        self.kill_switch_active = False
        self.kill_switch_at: datetime | None = None
        self.now: datetime = settings.simulation.start
        self._pending: list[_Pending] = []
        self._orders_per_day: dict[date, int] = {}
        self._stop_armed_at: dict[str, datetime] = {}
        self._peak_equity: Decimal = self.cash
        self._record_equity(self.now)

    # ------------------------------------------------------- Lecture d'état --- #

    @property
    def reserved_cash(self) -> Decimal:
        return sum((p.reserved_cash for p in self._pending), Decimal(0))

    @property
    def available_cash(self) -> Decimal:
        return self.cash - self.reserved_cash

    @property
    def pending_orders(self) -> list[Order]:
        return [p.order for p in self._pending]

    def holding(self, symbol: str) -> Decimal:
        pos = self.positions.get(symbol)
        return pos.quantity if pos else Decimal(0)

    def sellable_quantity(self, symbol: str) -> Decimal:
        """Quantité détenue moins les ventes déjà en attente (pas de double vente)."""
        pending = sum(
            (p.order.quantity for p in self._pending if p.order.symbol == symbol and p.order.action is Action.SELL),
            Decimal(0),
        )
        return self.holding(symbol) - pending

    def pending_buy_notional(self, symbol: str) -> Decimal:
        return sum(
            (
                p.order.quantity * p.order.reference_price
                for p in self._pending
                if p.order.symbol == symbol and p.order.action is Action.BUY
            ),
            Decimal(0),
        )

    def orders_on(self, day: date) -> int:
        return self._orders_per_day.get(day, 0)

    def _mark_price(self, symbol: str, t: datetime) -> Decimal:
        price = self.feed.price_at(symbol, t)
        return price if price is not None else self.positions[symbol].avg_cost

    def positions_value(self, t: datetime) -> Decimal:
        return sum(
            (p.quantity * self._mark_price(s, t) for s, p in self.positions.items() if p.is_open),
            Decimal(0),
        )

    def equity_at(self, t: datetime) -> Decimal:
        return self.cash + self.positions_value(t)

    # ------------------------------------------------------------ Actions --- #

    def submit(self, order: Order) -> None:
        """Enregistre un ordre validé par le module de risque.

        Pour un achat, le coût maximal (slippage au pire + frais) est réservé sur
        le cash : deux ordres en attente ne peuvent pas dépenser le même argent.
        """
        if order.requested_at < self.now:
            raise ValueError("ordre daté dans le passé de la simulation")
        reserved = Decimal(0)
        if order.action is Action.SELL:
            if order.quantity > self.sellable_quantity(order.symbol):
                raise ValueError("vente supérieure à la quantité vendable (refusée par le courtier)")
        else:
            ex = self.s.execution
            reserved = worst_case_buy_cost(
                order.quantity, order.reference_price, self.slippage, ex.fee_per_order, ex.fee_bps
            )
            if reserved > self.available_cash:
                raise ValueError("cash insuffisant pour réserver cet ordre")
        day = order.requested_at.date()
        self._orders_per_day[day] = self._orders_per_day.get(day, 0) + 1
        self._pending.append(_Pending(order, reserved))

    def step(self, until: datetime) -> list[Fill | Rejection]:
        """Fait avancer le marché jusqu'à ``until`` : ordres échus et stop-loss,
        dans l'ordre chronologique ; puis valorise le portefeuille."""
        if until < self.now:
            raise ValueError("le courtier ne peut pas revenir en arrière")
        events: list[Fill | Rejection] = []
        while True:
            next_order = min(
                (p for p in self._pending if p.order.execute_at <= until),
                key=lambda p: p.order.execute_at,
                default=None,
            )
            next_stop = self._next_stop(until)
            if next_order is None and next_stop is None:
                break
            # à heure égale, le stop passe d'abord (il protège la position)
            if next_stop is not None and (next_order is None or next_stop[0] <= next_order.order.execute_at):
                t, symbol, exec_price = next_stop
                self.now = max(self.now, t)
                events.append(self._execute_stop(symbol, t, exec_price))
            else:
                self._pending.remove(next_order)
                self.now = max(self.now, next_order.order.execute_at)
                events.append(self._execute(next_order.order))
            self._record_equity(self.now)
        self.now = until
        self._record_equity(until)
        return events

    # -------------------------------------------------------- Exécution --- #

    def _execute(self, order: Order) -> Fill | Rejection:
        t = order.execute_at
        market = self.feed.price_at(order.symbol, t)
        if market is None:
            return self._reject(order.id, RejectReason.NO_PRICE, f"aucun prix pour {order.symbol} à {t}", t)

        price = self.slippage.apply(order.action, market)
        notional = order.quantity * price
        fees = compute_fees(notional, self.s.execution.fee_per_order, self.s.execution.fee_bps)

        if order.action is Action.BUY:
            if notional + fees > self.cash:
                return self._reject(
                    order.id,
                    RejectReason.INSUFFICIENT_CASH,
                    f"à l'exécution, coût {notional + fees:.2f} > cash {self.cash:.2f} "
                    f"(prix passé de {order.reference_price} à {market} pendant la latence)",
                    t,
                )
        elif order.quantity > self.holding(order.symbol):
            return self._reject(
                order.id,
                RejectReason.EXCEEDS_HOLDING,
                f"vente de {order.quantity} > détenu {self.holding(order.symbol)}",
                t,
            )

        fill = Fill(
            order_id=order.id,
            symbol=order.symbol,
            action=order.action,
            quantity=order.quantity,
            price=price,
            reference_price=order.reference_price,
            fees=fees,
            filled_at=t,
        )
        self._apply(fill)
        if order.action is Action.BUY and order.stop_loss is not None:
            pos = self.positions[order.symbol]
            pos.stop_loss = order.stop_loss
            self._stop_armed_at[order.symbol] = t
        return fill

    def _next_stop(self, until: datetime) -> tuple[datetime, str, Decimal] | None:
        """Premier stop-loss déclenché dans ``(armé, until]``, tous symboles confondus."""
        best: tuple[datetime, str, Decimal] | None = None
        for symbol, pos in self.positions.items():
            if not pos.is_open or pos.stop_loss is None:
                continue
            after = max(self._stop_armed_at.get(symbol, self.now), self.now)
            for bar in self.feed.bars_between(symbol, after, until):
                if bar.low <= pos.stop_loss:
                    # Saut de prix : la barre s'ouvre déjà sous le stop -> prix d'ouverture.
                    trigger_price = bar.open if bar.open <= pos.stop_loss else pos.stop_loss
                    if best is None or (bar.time, symbol) < best[:2]:
                        best = (bar.time, symbol, trigger_price)
                    break
        return best

    def _execute_stop(self, symbol: str, t: datetime, trigger_price: Decimal) -> Fill:
        pos = self.positions[symbol]
        qty = pos.quantity
        # Les ventes en attente sur ce symbole deviennent sans objet.
        self._pending = [p for p in self._pending if not (p.order.symbol == symbol and p.order.action is Action.SELL)]
        order = Order(
            intent_id=f"stop:{symbol}:{t.isoformat()}",
            symbol=symbol,
            action=Action.SELL,
            quantity=qty,
            reference_price=pos.stop_loss,  # coût mesuré par rapport au stop prévu
            requested_at=t,
            execute_at=t,
        )
        price = self.slippage.apply(Action.SELL, trigger_price)
        notional = qty * price
        fill = Fill(
            order_id=order.id,
            symbol=symbol,
            action=Action.SELL,
            quantity=qty,
            price=price,
            reference_price=order.reference_price,
            fees=compute_fees(notional, self.s.execution.fee_per_order, self.s.execution.fee_bps),
            filled_at=t,
        )
        self._apply(fill)
        self._stop_armed_at.pop(symbol, None)
        return fill

    def _apply(self, fill: Fill) -> None:
        pos = self.positions.setdefault(fill.symbol, Position(symbol=fill.symbol))
        pos.apply_fill(fill)  # lève une erreur si vente > position
        self.cash += fill.cash_delta
        if self.cash < 0:  # ne doit jamais arriver : invariant anti-levier
            raise AssertionError(f"cash négatif ({self.cash}) : invariant violé")
        self.fills.append(fill)

    def _reject(self, subject: str, reason: RejectReason, message: str, t: datetime) -> Rejection:
        r = Rejection(subject_id=subject, reason=reason, message=message, at=t)
        self.rejections.append(r)
        return r

    # ------------------------------------------------------ Suivi capital --- #

    def _record_equity(self, t: datetime) -> None:
        pv = self.positions_value(t)
        equity = self.cash + pv
        self._peak_equity = max(self._peak_equity, equity)
        dd = (self._peak_equity - equity) / self._peak_equity * HUNDRED if self._peak_equity > 0 else Decimal(0)
        point = EquityPoint(t, self.cash, pv, equity, dd)
        if self.equity_curve and self.equity_curve[-1].time == t:
            self.equity_curve[-1] = point
        else:
            self.equity_curve.append(point)
        if not self.kill_switch_active and dd >= self.s.risk.max_drawdown_pct:
            self.kill_switch_active = True
            self.kill_switch_at = t
