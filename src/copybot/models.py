"""Modèles de données partagés par tous les modules.

Principes :
- Tous les montants, prix et quantités sont des ``Decimal`` (pas d'erreurs
  d'arrondi des floats sur le cash).
- Toutes les dates sont « timezone-aware » (UTC conseillé) : une date sans
  fuseau horaire est refusée.
- Les événements (signal, intention, ordre, exécution, refus) sont immuables :
  une fois créés, on ne les modifie plus. Le journal reste donc fiable.
- Les identifiants sont déterministes (empreinte du contenu) : deux simulations
  identiques produisent exactement les mêmes identifiants.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any, ClassVar

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

# Symbole boursier : 1 à 10 caractères, commence par une lettre (ex. AAPL, BRK.B).
SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")


def normalize_symbol(value: str) -> str:
    """Met un symbole en majuscules, retire un éventuel « $ » et le valide."""
    symbol = value.strip().upper().lstrip("$")
    if not SYMBOL_RE.match(symbol):
        raise ValueError(f"symbole invalide : {value!r}")
    return symbol


def make_id(prefix: str, *parts: Any) -> str:
    """Identifiant déterministe : préfixe + 12 caractères d'empreinte SHA-256."""
    blob = json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False)
    return f"{prefix}_{hashlib.sha256(blob.encode()).hexdigest()[:12]}"


# --------------------------------------------------------------------------- #
# Énumérations
# --------------------------------------------------------------------------- #


class Action(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class SizeType(StrEnum):
    QUANTITY = "QUANTITY"  # « 10 actions »
    NOTIONAL = "NOTIONAL"  # « 1000 $ »
    PERCENT_EQUITY = "PERCENT_EQUITY"  # achat : « 5 % » = 5 % du capital
    PERCENT_POSITION = "PERCENT_POSITION"  # vente : « 50 % » = moitié de la position


class SourceKind(StrEnum):
    CHANNEL = "CHANNEL"  # message texte type canal / flux
    DISCLOSURE = "DISCLOSURE"  # déclaration publique publiée avec retard
    PORTFOLIO = "PORTFOLIO"  # instantané d'un portefeuille à copier
    SYSTEM = "SYSTEM"  # généré par le bot lui-même (ex. stop-loss déclenché)


class RejectReason(StrEnum):
    PARSE_ERROR = "PARSE_ERROR"
    AMBIGUOUS = "AMBIGUOUS"  # formulation vague ou contradictoire
    MISSING_ACTION = "MISSING_ACTION"
    MISSING_SYMBOL = "MISSING_SYMBOL"
    MISSING_SIZE = "MISSING_SIZE"
    INVALID_SIZE = "INVALID_SIZE"
    SHORT_NOT_ALLOWED = "SHORT_NOT_ALLOWED"  # garde-fou anti-vente à découvert
    DUPLICATE = "DUPLICATE"
    STALE_SIGNAL = "STALE_SIGNAL"
    SYMBOL_NOT_ALLOWED = "SYMBOL_NOT_ALLOWED"
    NO_PRICE = "NO_PRICE"
    INVALID_STOP = "INVALID_STOP"
    MISSING_STOP = "MISSING_STOP"
    INSUFFICIENT_CASH = "INSUFFICIENT_CASH"  # garde-fou anti-levier
    NO_POSITION = "NO_POSITION"  # garde-fou anti-vente à découvert
    EXCEEDS_HOLDING = "EXCEEDS_HOLDING"  # garde-fou anti-vente à découvert
    POSITION_LIMIT = "POSITION_LIMIT"
    ORDER_LIMIT = "ORDER_LIMIT"
    DAILY_LIMIT = "DAILY_LIMIT"
    KILL_SWITCH = "KILL_SWITCH"
    TOO_SMALL = "TOO_SMALL"


# --------------------------------------------------------------------------- #
# Base commune
# --------------------------------------------------------------------------- #


class _Event(BaseModel):
    """Base des événements : immuable, champs inconnus interdits."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = ""

    def _id_parts(self) -> tuple[Any, ...]:  # pragma: no cover - surchargé
        raise NotImplementedError

    ID_PREFIX: ClassVar[str] = "evt"

    @model_validator(mode="after")
    def _fill_id(self):
        if not self.id:
            object.__setattr__(self, "id", make_id(self.ID_PREFIX, *self._id_parts()))
        return self


# --------------------------------------------------------------------------- #
# Signaux et intentions
# --------------------------------------------------------------------------- #


class RawSignal(_Event):
    """Signal brut tel que lu par « les yeux », avant toute interprétation.

    ``event_at`` : moment où le trade d'origine a eu lieu (si connu).
    ``received_at`` : moment où notre bot le voit. L'écart entre les deux est
    le retard de la source (ex. une déclaration publique publiée 30 jours après).
    """

    ID_PREFIX: ClassVar[str] = "sig"

    source: str = Field(min_length=1)  # ex. "channel:demo", "disclosure:exemple"
    kind: SourceKind
    received_at: AwareDatetime
    event_at: AwareDatetime | None = None
    payload: str | dict[str, Any]

    def _id_parts(self):
        # received_at est exclu : le même message vu deux fois = doublon.
        return (self.source, self.kind, self.event_at, self.payload)

    @model_validator(mode="after")
    def _check_times(self):
        if self.event_at is not None and self.event_at > self.received_at:
            raise ValueError("event_at ne peut pas être postérieur à received_at")
        return self

    @property
    def source_lag(self) -> timedelta | None:
        """Retard propre à la source (None si la date d'origine est inconnue)."""
        return None if self.event_at is None else self.received_at - self.event_at


class Size(BaseModel):
    """Taille demandée par un signal, dans l'une des trois unités possibles."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    type: SizeType
    value: Decimal = Field(gt=0)

    @model_validator(mode="after")
    def _check_percent(self):
        if self.type in (SizeType.PERCENT_EQUITY, SizeType.PERCENT_POSITION) and self.value > 100:
            raise ValueError("un pourcentage du capital ne peut pas dépasser 100 %")
        return self


class TradeIntent(_Event):
    """Signal interprété et validé : ce que la source « veut » faire.

    Ce n'est pas encore un ordre : le module de risque peut encore le refuser
    ou le transformer (conversion de la taille en quantité, plafonds).
    """

    ID_PREFIX: ClassVar[str] = "int"

    signal_id: str = Field(min_length=1)
    source_kind: SourceKind
    action: Action
    symbol: str
    size: Size
    stop_loss: Decimal | None = Field(default=None, gt=0)
    created_at: AwareDatetime
    raw_text: str | None = None  # texte d'origine, gardé pour l'audit

    def _id_parts(self):
        return (self.signal_id, self.action, self.symbol, self.size, self.stop_loss)

    @field_validator("symbol")
    @classmethod
    def _symbol(cls, v: str) -> str:
        return normalize_symbol(v)

    @model_validator(mode="after")
    def _stop_only_on_buy(self):
        # Sans vente à découvert, un stop-loss ne protège qu'une position longue :
        # il n'a de sens que sur un achat.
        if self.stop_loss is not None and self.action is Action.SELL:
            raise ValueError("un stop-loss n'est accepté que sur un ordre BUY")
        if self.size.type is SizeType.PERCENT_POSITION and self.action is not Action.SELL:
            raise ValueError("une taille en % de la position n'a de sens que pour une vente")
        if self.size.type is SizeType.PERCENT_EQUITY and self.action is not Action.BUY:
            raise ValueError("une taille en % du capital n'est utilisée que pour un achat")
        return self


# --------------------------------------------------------------------------- #
# Ordres, exécutions, refus
# --------------------------------------------------------------------------- #


class Order(_Event):
    """Ordre accepté par le module de risque, avec une quantité exacte.

    ``reference_price`` : prix observé au moment de la décision.
    ``execute_at`` : moment où il sera exécuté (décision + latence simulée).
    """

    ID_PREFIX: ClassVar[str] = "ord"

    intent_id: str = Field(min_length=1)
    symbol: str
    action: Action
    quantity: Decimal = Field(gt=0)
    reference_price: Decimal = Field(gt=0)
    stop_loss: Decimal | None = Field(default=None, gt=0)
    requested_at: AwareDatetime
    execute_at: AwareDatetime

    def _id_parts(self):
        return (self.intent_id, self.requested_at)

    @field_validator("symbol")
    @classmethod
    def _symbol(cls, v: str) -> str:
        return normalize_symbol(v)

    @model_validator(mode="after")
    def _check(self):
        if self.execute_at < self.requested_at:
            raise ValueError("execute_at ne peut pas précéder requested_at")
        if self.stop_loss is not None and self.action is Action.SELL:
            raise ValueError("un stop-loss n'est accepté que sur un ordre BUY")
        return self

    @property
    def latency(self) -> timedelta:
        return self.execute_at - self.requested_at


class Fill(_Event):
    """Exécution simulée d'un ordre (toujours complète dans ce prototype)."""

    ID_PREFIX: ClassVar[str] = "fil"

    order_id: str = Field(min_length=1)
    symbol: str
    action: Action
    quantity: Decimal = Field(gt=0)
    price: Decimal = Field(gt=0)  # prix réellement obtenu (latence + slippage)
    reference_price: Decimal = Field(gt=0)  # prix au moment de la décision
    fees: Decimal = Field(ge=0)
    filled_at: AwareDatetime

    def _id_parts(self):
        return (self.order_id,)

    @property
    def notional(self) -> Decimal:
        return self.quantity * self.price

    @property
    def cash_delta(self) -> Decimal:
        """Variation du cash : négative pour un achat, positive pour une vente."""
        if self.action is Action.BUY:
            return -(self.notional + self.fees)
        return self.notional - self.fees

    @property
    def cost_vs_reference_bps(self) -> Decimal:
        """Coût du retard + slippage en points de base (positif = défavorable)."""
        diff = (self.price - self.reference_price) / self.reference_price * 10_000
        return diff if self.action is Action.BUY else -diff


class Rejection(_Event):
    """Signal ou intention refusé, avec une raison lisible (pour l'audit)."""

    ID_PREFIX: ClassVar[str] = "rej"

    subject_id: str = Field(min_length=1)  # id du signal ou de l'intention
    reason: RejectReason
    message: str
    at: AwareDatetime

    def _id_parts(self):
        return (self.subject_id, self.reason, self.at)


# --------------------------------------------------------------------------- #
# Position (seul objet mutable)
# --------------------------------------------------------------------------- #


class Position(BaseModel):
    """Position longue détenue sur un symbole.

    Le coût moyen inclut les frais d'achat. Une vente supérieure à la quantité
    détenue lève une erreur : c'est une seconde barrière anti-vente à découvert,
    en plus du module de risque.
    """

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    symbol: str
    quantity: Decimal = Field(default=Decimal(0), ge=0)
    avg_cost: Decimal = Field(default=Decimal(0), ge=0)
    stop_loss: Decimal | None = Field(default=None, gt=0)
    realized_pnl: Decimal = Decimal(0)

    @field_validator("symbol")
    @classmethod
    def _symbol(cls, v: str) -> str:
        return normalize_symbol(v)

    @property
    def is_open(self) -> bool:
        return self.quantity > 0

    def market_value(self, price: Decimal) -> Decimal:
        return self.quantity * price

    def unrealized_pnl(self, price: Decimal) -> Decimal:
        return (price - self.avg_cost) * self.quantity

    def apply_fill(self, fill: Fill) -> Decimal:
        """Met à jour la position ; renvoie le PnL réalisé par cette exécution."""
        if fill.symbol != self.symbol:
            raise ValueError(f"exécution {fill.symbol} appliquée à la position {self.symbol}")

        if fill.action is Action.BUY:
            total_cost = self.avg_cost * self.quantity + fill.notional + fill.fees
            self.quantity += fill.quantity
            self.avg_cost = total_cost / self.quantity
            return Decimal(0)

        if fill.quantity > self.quantity:
            raise ValueError(
                f"vente à découvert interdite : vente de {fill.quantity} {self.symbol}, détenu {self.quantity}"
            )
        realized = (fill.price - self.avg_cost) * fill.quantity - fill.fees
        self.quantity -= fill.quantity
        self.realized_pnl += realized
        if self.quantity == 0:
            self.avg_cost = Decimal(0)
            self.stop_loss = None
        return realized


__all__ = [
    "Action",
    "Fill",
    "Order",
    "Position",
    "RawSignal",
    "RejectReason",
    "Rejection",
    "Size",
    "SizeType",
    "SourceKind",
    "TradeIntent",
    "make_id",
    "normalize_symbol",
]
