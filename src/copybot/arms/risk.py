"""Module de risque : dernière barrière avant qu'une intention devienne un ordre.

Vérifications, dans l'ordre (la première qui échoue donne la raison du refus) :
 1. signal trop ancien                           -> STALE_SIGNAL
 2. symbole hors de la liste autorisée            -> SYMBOL_NOT_ALLOWED
 3. arrêt d'urgence actif (achats uniquement)     -> KILL_SWITCH
 4. prix disponible                               -> NO_PRICE
 5. stop-loss obligatoire / sous le prix actuel   -> MISSING_STOP / INVALID_STOP
 6. nombre d'ordres du jour                       -> DAILY_LIMIT
 7. conversion de la taille en quantité, arrondie VERS LE BAS
 8. vente : position existante, quantité <= quantité vendable
                                                  -> NO_POSITION / EXCEEDS_HOLDING
 9. montant minimal / maximal d'un ordre          -> TOO_SMALL / ORDER_LIMIT
10. achat : poids maximal d'une position          -> POSITION_LIMIT
11. achat : coût au pire (slippage maximal + frais) <= cash disponible
    (le cash déjà réservé par les ordres en attente est déduit)
                                                  -> INSUFFICIENT_CASH

Le courtier refait la vérification du cash au moment de l'exécution réelle :
si le prix a monté pendant la latence, l'ordre est refusé plutôt que de
rendre le cash négatif. Aucun effet de levier n'est donc possible.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import TYPE_CHECKING

from copybot.arms.slippage import SlippageModel, worst_case_buy_cost
from copybot.models import (
    Action,
    Order,
    Rejection,
    RejectReason,
    SizeType,
    TradeIntent,
)

if TYPE_CHECKING:
    from copybot.arms.paper_broker import PaperBroker
    from copybot.market.price_feed import BarPriceFeed

HUNDRED = Decimal(100)


class RiskManager:
    def __init__(self, settings, feed: BarPriceFeed, slippage: SlippageModel) -> None:
        self.s = settings
        self.feed = feed
        self.slippage = slippage
        ex = settings.execution
        self.step = ex.quantity_step if ex.allow_fractional else Decimal(1)
        self.latency = timedelta(seconds=ex.latency_seconds)

    def evaluate(self, intent: TradeIntent, broker: PaperBroker, now: datetime) -> Order | Rejection:
        risk = self.s.risk

        def reject(reason: RejectReason, message: str) -> Rejection:
            return Rejection(subject_id=intent.id, reason=reason, message=message, at=now)

        # 1. fraîcheur
        age = now - intent.created_at
        if risk.max_signal_age_seconds is not None and age > timedelta(seconds=risk.max_signal_age_seconds):
            return reject(
                RejectReason.STALE_SIGNAL,
                f"signal reçu il y a {age}, au-delà de {risk.max_signal_age_seconds} s",
            )
        # 2. liste autorisée (le parseur l'a déjà vérifiée : défense en profondeur)
        if intent.symbol not in risk.symbol_whitelist:
            return reject(RejectReason.SYMBOL_NOT_ALLOWED, f"{intent.symbol} hors liste")
        # 3. arrêt d'urgence : plus aucune nouvelle position, les ventes restent permises
        if broker.kill_switch_active and intent.action is Action.BUY:
            return reject(
                RejectReason.KILL_SWITCH,
                f"arrêt d'urgence actif (drawdown > {risk.max_drawdown_pct} %) : achats bloqués",
            )
        # 4. prix
        price = self.feed.price_at(intent.symbol, now)
        if price is None:
            return reject(RejectReason.NO_PRICE, f"aucun prix connu pour {intent.symbol} à {now}")
        # 5. stop-loss
        if intent.action is Action.BUY:
            if intent.stop_loss is None and risk.require_stop_loss:
                return reject(RejectReason.MISSING_STOP, "stop-loss obligatoire (risk.require_stop_loss)")
            if intent.stop_loss is not None and intent.stop_loss >= price:
                return reject(
                    RejectReason.INVALID_STOP,
                    f"stop-loss {intent.stop_loss} supérieur ou égal au prix actuel {price} : "
                    "il se déclencherait immédiatement",
                )
        # 6. limite quotidienne
        if broker.orders_on(now.date()) >= risk.max_orders_per_day:
            return reject(RejectReason.DAILY_LIMIT, f"{risk.max_orders_per_day} ordres déjà passés aujourd'hui")

        # 7. quantité
        qty = self._quantity(intent, price, broker, now)

        # 8. ventes : jamais plus que ce qu'on détient
        if intent.action is Action.SELL:
            sellable = broker.sellable_quantity(intent.symbol)
            if sellable <= 0:
                return reject(RejectReason.NO_POSITION, f"aucune position {intent.symbol} à vendre")
            if qty > sellable:
                if risk.oversell_policy == "clip":
                    qty = self._round(sellable)
                else:
                    return reject(
                        RejectReason.EXCEEDS_HOLDING,
                        f"vente de {qty} {intent.symbol} refusée : seulement {sellable} vendable(s)",
                    )

        if qty <= 0:
            return reject(RejectReason.TOO_SMALL, "quantité nulle après arrondi")

        # 9. montants
        notional = qty * price
        if notional < risk.min_order_notional:
            return reject(RejectReason.TOO_SMALL, f"ordre de {notional:.2f} < minimum {risk.min_order_notional}")
        if notional > risk.max_order_notional:
            return reject(
                RejectReason.ORDER_LIMIT,
                f"ordre de {notional:.2f} > maximum {risk.max_order_notional} par ordre",
            )

        if intent.action is Action.BUY:
            # 10. poids de la position
            equity = broker.equity_at(now)
            current = broker.holding(intent.symbol) * price + broker.pending_buy_notional(intent.symbol)
            limit = equity * risk.max_position_pct / HUNDRED
            if current + notional > limit:
                return reject(
                    RejectReason.POSITION_LIMIT,
                    f"{intent.symbol} pèserait {current + notional:.2f} > {risk.max_position_pct} % "
                    f"du capital ({limit:.2f})",
                )
            # 11. cash, au pire cas (pas de levier)
            cost = self.worst_case_cost(qty, price)
            available = broker.available_cash
            if cost > available:
                return reject(
                    RejectReason.INSUFFICIENT_CASH,
                    f"coût maximal {cost:.2f} (slippage + frais inclus) > cash disponible {available:.2f}",
                )

        return Order(
            intent_id=intent.id,
            symbol=intent.symbol,
            action=intent.action,
            quantity=qty,
            reference_price=price,
            stop_loss=intent.stop_loss,
            requested_at=now,
            execute_at=now + self.latency,
        )

    # ------------------------------------------------------------------ #

    def worst_case_cost(self, qty: Decimal, price: Decimal) -> Decimal:
        ex = self.s.execution
        return worst_case_buy_cost(qty, price, self.slippage, ex.fee_per_order, ex.fee_bps)

    def _quantity(self, intent: TradeIntent, price: Decimal, broker: PaperBroker, now: datetime) -> Decimal:
        size = intent.size
        if size.type is SizeType.QUANTITY:
            raw = size.value
        elif size.type is SizeType.NOTIONAL:
            raw = size.value / price
        elif size.type is SizeType.PERCENT_EQUITY:
            raw = broker.equity_at(now) * size.value / HUNDRED / price
        else:  # PERCENT_POSITION
            raw = broker.sellable_quantity(intent.symbol) * size.value / HUNDRED
        return self._round(raw)

    def _round(self, qty: Decimal) -> Decimal:
        return (qty / self.step).to_integral_value(rounding=ROUND_FLOOR) * self.step
