"""Objets du backtest : bougies, actions de stratégie, trades, points de capital.

Tous les prix, quantités et montants sont des ``Decimal``. Les bougies venant de la base
(nombres à virgule flottante) sont converties par leur représentation décimale la plus
courte (``Decimal(repr(x))``) : 67250.5 devient exactement Decimal("67250.5").
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import overload

HUNDRED = Decimal(100)


def to_decimal(x) -> Decimal:
    if isinstance(x, Decimal):
        return x
    if isinstance(x, int):
        return Decimal(x)
    return Decimal(repr(float(x)))


@dataclass(frozen=True)
class Candle:
    ts: datetime  # heure d'OUVERTURE, UTC
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        if self.ts.tzinfo is None:
            raise ValueError("bougie sans fuseau horaire")
        if min(self.open, self.high, self.low, self.close) <= 0 or self.volume < 0:
            raise ValueError(f"bougie invalide à {self.ts}")
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close):
            raise ValueError(f"bougie incohérente (haut/bas) à {self.ts}")


class History(Sequence[Candle]):
    """Vue en lecture seule des bougies **déjà clôturées** : la stratégie ne peut pas voir le futur."""

    __slots__ = ("_cache", "_data", "_end")

    def __init__(self, data: list[Candle], end: int, cache: dict | None = None) -> None:
        self._data, self._end = data, end
        self._cache = {} if cache is None else cache

    def __len__(self) -> int:
        return self._end

    @overload
    def __getitem__(self, i: int) -> Candle: ...

    @overload
    def __getitem__(self, i: slice) -> list[Candle]: ...

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [self._data[k] for k in range(*i.indices(self._end))]
        if i < 0:
            i += self._end
        if not 0 <= i < self._end:
            raise IndexError("bougie hors de l'historique disponible (pas d'accès au futur)")
        return self._data[i]

    def __iter__(self) -> Iterator[Candle]:
        return (self._data[k] for k in range(self._end))

    def closes(self, n: int | None = None) -> list[Decimal]:
        start = 0 if n is None else max(0, self._end - n)
        return [self._data[k].close for k in range(start, self._end)]

    def indicator(self, key: tuple, compute: Callable[[list[Candle]], list]) -> IndicatorView:
        """Série d'indicateur calculée une fois par backtest, lisible seulement jusqu'à la bougie courante.

        ``compute`` doit être causal (valeur i calculée avec les bougies ≤ i) : c'est le cas de
        toutes les fonctions de ``copybot.backtest.indicators``, et c'est vérifié par les tests.
        """
        if key not in self._cache:
            self._cache[key] = compute(self._data)
        return IndicatorView(self._cache[key], self._end)


class IndicatorView:
    """Accès en lecture à une série d'indicateur, limité aux bougies déjà clôturées."""

    __slots__ = ("_end", "_values")

    def __init__(self, values: list, end: int) -> None:
        self._values, self._end = values, end

    def __len__(self) -> int:
        return self._end

    def __getitem__(self, i: int):
        if i < 0:
            i += self._end
        if not 0 <= i < self._end:
            raise IndexError("valeur d'indicateur hors de l'historique disponible (pas d'accès au futur)")
        return self._values[i]


# --------------------------------------------------------------------------- #
# Actions renvoyées par une stratégie
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class EnterLong:
    """Acheter à l'ouverture de la bougie suivante.

    Taille (une seule des deux) :
    - ``fraction`` : part du cash à engager (1 = tout, frais compris) ;
    - ``risk_fraction`` : part du capital à risquer si le stop est touché
      (ex. 0.01 = 1 %) ; exige un stop.
    Sorties (toutes facultatives, posées ensemble ; la première touchée l'emporte) :
    - ``stop_loss`` / ``take_profit`` : prix absolus ;
    - ``stop_loss_pct`` / ``take_profit_pct`` : en % du prix d'entrée RÉELLEMENT obtenu
      (connu seulement à l'exécution : évite de viser un prix devenu invalide) ;
    - ``trailing_stop_pct`` : stop suiveur à X % sous le plus haut atteint depuis l'entrée ;
      il ne fait que monter, et n'est relevé qu'APRÈS chaque bougie (pas d'accès au futur) ;
    - ``max_bars`` : sortie au marché à l'ouverture suivante après N bougies détenues.
    """

    fraction: Decimal | None = None
    risk_fraction: Decimal | None = None
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    stop_loss_pct: Decimal | None = None
    take_profit_pct: Decimal | None = None
    trailing_stop_pct: Decimal | None = None
    max_bars: int | None = None
    tag: str = ""

    def __post_init__(self) -> None:
        if (self.fraction is None) == (self.risk_fraction is None):
            raise ValueError("indiquer exactement une taille : fraction OU risk_fraction")
        if self.fraction is not None and not (0 < self.fraction <= 1):
            raise ValueError("fraction doit être dans ]0, 1]")
        if self.stop_loss is not None and self.stop_loss_pct is not None:
            raise ValueError("stop_loss OU stop_loss_pct, pas les deux")
        if self.take_profit is not None and self.take_profit_pct is not None:
            raise ValueError("take_profit OU take_profit_pct, pas les deux")
        if self.risk_fraction is not None:
            if not (0 < self.risk_fraction <= Decimal("0.1")):
                raise ValueError("risk_fraction doit être dans ]0, 0.1] (au plus 10 % du capital risqué)")
            if self.stop_loss is None and self.stop_loss_pct is None:
                raise ValueError("risk_fraction exige un stop (stop_loss ou stop_loss_pct)")
        for name in ("stop_loss", "take_profit"):
            v = getattr(self, name)
            if v is not None and v <= 0:
                raise ValueError(f"{name} doit être positif")
        for name in ("stop_loss_pct", "trailing_stop_pct"):
            v = getattr(self, name)
            if v is not None and not (0 < v < 100):
                raise ValueError(f"{name} doit être dans ]0, 100[")
        if self.take_profit_pct is not None and self.take_profit_pct <= 0:
            raise ValueError("take_profit_pct doit être positif")
        if self.max_bars is not None and (isinstance(self.max_bars, bool) or self.max_bars < 1):
            raise ValueError("max_bars doit être un entier ≥ 1")


@dataclass(frozen=True)
class ExitLong:
    """Vendre toute la position à l'ouverture de la bougie suivante."""

    tag: str = ""


@dataclass(frozen=True)
class RaiseStop:
    """Relever le stop de la position ouverte, avec effet dès la bougie suivante.

    Un stop ne peut que MONTER : une valeur inférieure ou égale au stop actuel est ignorée.
    Sert aux stops suiveurs calculés par la stratégie (ex. k × ATR sous le plus haut).
    """

    stop_loss: Decimal

    def __post_init__(self) -> None:
        if self.stop_loss <= 0:
            raise ValueError("stop_loss doit être positif")


Action = EnterLong | ExitLong | RaiseStop


# --------------------------------------------------------------------------- #
# Résultats
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PositionView:
    quantity: Decimal
    entry_price: Decimal
    entry_time: datetime
    stop_loss: Decimal | None
    take_profit: Decimal | None
    bars_held: int


@dataclass(frozen=True)
class Trade:
    entry_time: datetime
    entry_price: Decimal  # prix obtenu (slippage inclus)
    quantity: Decimal
    entry_fee: Decimal
    exit_time: datetime
    exit_price: Decimal
    exit_fee: Decimal
    exit_reason: str  # stop_loss, trailing_stop, take_profit, signal, max_bars, end
    stop_loss: Decimal | None  # stop initial
    take_profit: Decimal | None
    bars_held: int
    tag: str = ""
    final_stop: Decimal | None = None  # niveau du stop à la sortie (différent si stop suiveur)

    @property
    def cost(self) -> Decimal:
        return self.quantity * self.entry_price + self.entry_fee

    @property
    def proceeds(self) -> Decimal:
        return self.quantity * self.exit_price - self.exit_fee

    @property
    def pnl(self) -> Decimal:
        return self.proceeds - self.cost

    @property
    def return_pct(self) -> Decimal:
        return self.pnl / self.cost * HUNDRED

    @property
    def fees(self) -> Decimal:
        return self.entry_fee + self.exit_fee


@dataclass(frozen=True)
class FillEvent:
    """Exécution unitaire relevée par le moteur (entrée ou sortie), dans l'ordre chronologique."""

    time: datetime
    index: int  # index de la bougie où l'exécution a lieu
    side: str  # "buy" ou "sell"
    quantity: Decimal
    price: Decimal
    fee: Decimal
    reason: str  # entry, signal, stop_loss, trailing_stop, take_profit, max_bars, end


@dataclass(frozen=True)
class Rejection:
    time: datetime
    reason: str
    detail: str


@dataclass(frozen=True)
class EquityPoint:
    time: datetime  # clôture de la bougie (ou début du backtest pour le premier point)
    cash: Decimal
    position_value: Decimal
    equity: Decimal
    drawdown_pct: Decimal
    in_position: bool
