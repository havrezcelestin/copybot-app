"""Stratégies : interface et stratégies de référence.

Une stratégie reçoit un ``Context`` à la **clôture** de chaque bougie et renvoie au plus
une action (``EnterLong``, ``ExitLong`` ou ``None``). L'action s'exécute à l'ouverture
de la bougie suivante : décider sur une clôture et exécuter au même prix serait
impossible en réalité (et gonflerait les résultats).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from copybot.backtest.models import Action, Candle, EnterLong, ExitLong, History, PositionView


@dataclass(frozen=True)
class Context:
    index: int
    candle: Candle  # bougie qui vient de se clôturer
    history: History  # toutes les bougies clôturées jusqu'ici (la dernière = candle)
    position: PositionView | None
    cash: Decimal
    equity: Decimal
    timeframe: str


class Strategy:
    name = "base"

    def reset(self) -> None:
        """Appelé avant chaque backtest (une stratégie peut être réutilisée)."""

    def on_candle(self, ctx: Context) -> Action | None:  # pragma: no cover - interface
        raise NotImplementedError

    def describe(self) -> dict:
        return {"name": self.name}


class BuyAndHold(Strategy):
    """Référence : tout acheter dès la première décision possible, ne jamais vendre.

    Achat à l'ouverture de la 2e bougie (décision à la clôture de la 1re) ; la position est
    liquidée à la fin si ``close_at_end`` est activé, pour obtenir un résultat net de frais.
    """

    name = "buy_and_hold"

    def __init__(self) -> None:
        self.entered = False

    def reset(self) -> None:
        self.entered = False

    def on_candle(self, ctx: Context) -> Action | None:
        if ctx.position is None and not self.entered:
            self.entered = True
            return EnterLong(fraction=Decimal(1), tag="buy_and_hold")
        return None


class SmaCross(Strategy):
    """Contrôle : croisement de deux moyennes mobiles simples des clôtures (achat seulement).

    - Achat quand la moyenne courte passe AU-DESSUS de la longue (croisement entre la bougie
      précédente et celle qui vient de se clôturer), si l'on n'a pas de position.
    - Vente quand elle repasse EN DESSOUS, si l'on a une position.
    - Sorties facultatives : stop et take-profit en % du prix d'entrée, stop suiveur, durée maximale.

    Volontairement simple pour être vérifiable à la main : ce n'est PAS une stratégie
    supposée gagner, c'est un contrôle du moteur.
    """

    name = "sma_cross"
    PARAMS = {
        "fast": int,
        "slow": int,
        "fraction": Decimal,
        "stop_loss_pct": Decimal,
        "take_profit_pct": Decimal,
        "trailing_stop_pct": Decimal,
        "max_bars": int,
    }

    def __init__(
        self,
        fast: int = 20,
        slow: int = 50,
        fraction: Decimal = Decimal(1),
        stop_loss_pct: Decimal | None = None,
        take_profit_pct: Decimal | None = None,
        trailing_stop_pct: Decimal | None = None,
        max_bars: int | None = None,
    ) -> None:
        if not (1 <= fast < slow):
            raise ValueError("il faut 1 ≤ fast < slow")
        self.fast, self.slow, self.fraction = fast, slow, Decimal(fraction)
        self.exits = dict(
            stop_loss_pct=stop_loss_pct,
            take_profit_pct=take_profit_pct,
            trailing_stop_pct=trailing_stop_pct,
            max_bars=max_bars,
        )
        EnterLong(fraction=self.fraction, **self.exits)  # valide les paramètres dès la création

    @staticmethod
    def sma(closes: list[Decimal], n: int, end: int) -> Decimal:
        """Moyenne des n clôtures se terminant à l'index ``end`` (inclus)."""
        window = closes[end - n + 1 : end + 1]
        return sum(window, Decimal(0)) / n

    def on_candle(self, ctx: Context) -> Action | None:
        if len(ctx.history) < self.slow + 1:  # il faut la bougie précédente pour voir un croisement
            return None
        closes = ctx.history.closes(self.slow + 1)
        last = len(closes) - 1
        fast_now, slow_now = self.sma(closes, self.fast, last), self.sma(closes, self.slow, last)
        fast_prev, slow_prev = self.sma(closes, self.fast, last - 1), self.sma(closes, self.slow, last - 1)
        crossed_up = fast_prev <= slow_prev and fast_now > slow_now
        crossed_down = fast_prev >= slow_prev and fast_now < slow_now
        if ctx.position is None and crossed_up:
            return EnterLong(fraction=self.fraction, tag="sma_cross_up", **self.exits)
        if ctx.position is not None and crossed_down:
            return ExitLong(tag="sma_cross_down")
        return None

    def describe(self) -> dict:
        params = {"fast": self.fast, "slow": self.slow, "fraction": str(self.fraction)}
        params.update({k: (str(v) if v is not None else None) for k, v in self.exits.items()})
        return {"name": self.name, "params": params}


STRATEGIES: dict[str, type[Strategy]] = {
    BuyAndHold.name: BuyAndHold,
    SmaCross.name: SmaCross,
}

# Familles de la phase 3 (importées ici pour être disponibles partout par leur nom).
from copybot.backtest.swing import SWING_STRATEGIES  # noqa: E402

STRATEGIES.update(SWING_STRATEGIES)


def build_strategy(name: str, params: dict[str, str] | None = None) -> Strategy:
    """Crée une stratégie à partir de son nom et de paramètres texte (« fast=20 »)."""
    if name not in STRATEGIES:
        raise ValueError(f"stratégie inconnue {name!r} (disponibles : {', '.join(STRATEGIES)})")
    cls = STRATEGIES[name]
    allowed = getattr(cls, "PARAMS", {})
    kwargs = {}
    for key, raw in (params or {}).items():
        if key not in allowed:
            raise ValueError(f"paramètre inconnu {key!r} pour {name} (acceptés : {', '.join(allowed) or 'aucun'})")
        try:
            kwargs[key] = allowed[key](str(raw))
        except (ValueError, ArithmeticError) as exc:
            raise ValueError(f"valeur invalide pour {key} : {raw!r}") from exc
    return cls(**kwargs)


def parse_params(items: list[str] | None) -> dict[str, str]:
    """[« fast=20 », « slow=50 »] -> {"fast": "20", "slow": "50"}."""
    out = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"paramètre attendu au format nom=valeur : {item!r}")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out
