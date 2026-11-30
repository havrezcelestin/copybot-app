"""Coûts d'exécution simulés : slippage (toujours défavorable) et frais.

- ``none`` : aucun slippage.
- ``fixed_bps`` : on paie toujours ``bps`` de plus à l'achat, on reçoit ``bps``
  de moins à la vente.
- ``random_bps`` : slippage tiré uniformément dans ``[0, 2 x bps]`` (moyenne =
  ``bps``) avec un générateur dédié initialisé par la graine : reproductible.

Les prix sont arrondis au 1/10 000 dans le sens défavorable ; les frais sont
arrondis au centime supérieur.
"""

from __future__ import annotations

import random
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from copybot.models import Action

PRICE_STEP = Decimal("0.0001")
CENT = Decimal("0.01")
BPS = Decimal(10_000)


class SlippageModel:
    def __init__(self, model: str, bps: Decimal, seed: int = 0) -> None:
        if model not in ("none", "fixed_bps", "random_bps"):
            raise ValueError(f"modèle de slippage inconnu : {model}")
        if bps < 0:
            raise ValueError("le slippage ne peut pas être négatif")
        self.model = model
        self.bps = Decimal(bps)
        self._rng = random.Random(seed)

    @classmethod
    def from_settings(cls, settings) -> SlippageModel:
        ex = settings.execution
        return cls(ex.slippage_model, ex.slippage_bps, seed=settings.simulation.seed)

    @property
    def max_bps(self) -> Decimal:
        """Pire slippage possible (sert à réserver assez de cash à l'avance)."""
        return {"none": Decimal(0), "fixed_bps": self.bps, "random_bps": 2 * self.bps}[self.model]

    def draw_bps(self) -> Decimal:
        if self.model == "none":
            return Decimal(0)
        if self.model == "fixed_bps":
            return self.bps
        return Decimal(repr(round(self._rng.uniform(0, 2 * float(self.bps)), 4)))

    def apply(self, action: Action, price: Decimal) -> Decimal:
        return adverse_price(action, price, self.draw_bps())


def adverse_price(action: Action, price: Decimal, bps: Decimal) -> Decimal:
    if action is Action.BUY:
        return (price * (1 + bps / BPS)).quantize(PRICE_STEP, rounding=ROUND_CEILING)
    return (price * (1 - bps / BPS)).quantize(PRICE_STEP, rounding=ROUND_FLOOR)


def compute_fees(notional: Decimal, fee_per_order: Decimal, fee_bps: Decimal) -> Decimal:
    return (fee_per_order + notional * fee_bps / BPS).quantize(CENT, rounding=ROUND_CEILING)


def worst_case_buy_cost(
    qty: Decimal, price: Decimal, slippage: SlippageModel, fee_per_order: Decimal, fee_bps: Decimal
) -> Decimal:
    """Coût maximal d'un achat : slippage au pire + frais. Sert à réserver le cash."""
    notional = qty * adverse_price(Action.BUY, price, slippage.max_bps)
    return notional + compute_fees(notional, fee_per_order, fee_bps)
