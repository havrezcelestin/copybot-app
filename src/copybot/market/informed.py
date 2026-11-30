"""Modèle pédagogique de « source informée ».

Par défaut, les prix simulés sont une marche aléatoire : les signaux copiés ne
prédisent rien, et le retard ne coûte donc rien en moyenne. Ce module simule
l'inverse : une source qui **sait** quelque chose.

Après chaque trade d'origine (``event_at`` d'un signal, ou son heure de
réception pour un canal en temps réel), le prix du symbole reçoit une dérive
supplémentaire dans le sens du trade :

    facteur(t) = exp( sens × A × (1 − e^(−(t − t0) / τ)) )   pour t ≥ t0
    avec A = avantage total, τ = demi-vie / ln 2, sens = +1 (achat) ou −1 (vente)

Juste après le trade d'origine, rien n'a encore bougé ; la moitié de
l'avantage est acquise après une demi-vie ; à long terme, le prix est décalé
de A. Copier avec un retard ``d`` ne capture donc plus que ≈ A × e^(−d/τ).
Les effets de plusieurs signaux sur un même symbole s'additionnent.

C'est un modèle jouet, pour rendre visible le coût du retard. Il ne décrit
aucun marché réel.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from copybot.market.price_feed import CENT, Bar, BarPriceFeed
from copybot.models import Action, RawSignal

DAY_SECONDS = 86_400


@dataclass(frozen=True)
class InformedEvent:
    symbol: str
    time: datetime  # moment du trade d'origine
    direction: int  # +1 achat, −1 vente
    signal_id: str


def events_from_signals(signals: Iterable[RawSignal], parser) -> list[InformedEvent]:
    """Un événement par signal valide (doublons ignorés), daté du trade d'origine."""
    events: dict[str, InformedEvent] = {}
    for sig in signals:
        if sig.id in events:
            continue
        result = parser.parse(sig)
        if not result.ok:
            continue
        intent = result.intent
        events[sig.id] = InformedEvent(
            symbol=intent.symbol,
            time=sig.event_at or sig.received_at,
            direction=1 if intent.action is Action.BUY else -1,
            signal_id=sig.id,
        )
    return sorted(events.values(), key=lambda e: (e.time, e.symbol, e.signal_id))


def informed_factor(t: datetime, events: Iterable[InformedEvent], alpha: float, tau_seconds: float) -> float:
    exponent = 0.0
    for e in events:
        if t >= e.time:
            elapsed = (t - e.time).total_seconds()
            exponent += e.direction * alpha * (1 - math.exp(-elapsed / tau_seconds))
    return math.exp(exponent)


class InformedPriceFeed(BarPriceFeed):
    """Prix de base × facteur des sources informées (calculé à la clôture de chaque barre)."""

    def __init__(
        self, base: BarPriceFeed, events: Iterable[InformedEvent], *, alpha_pct: Decimal, half_life_days: Decimal
    ) -> None:
        if alpha_pct <= 0 or half_life_days <= 0:
            raise ValueError("alpha_pct et half_life_days doivent être positifs")
        self.events = list(events)
        self.alpha = float(alpha_pct) / 100
        self.tau_seconds = float(half_life_days) * DAY_SECONDS / math.log(2)
        by_symbol: dict[str, list[InformedEvent]] = {}
        for e in self.events:
            by_symbol.setdefault(e.symbol, []).append(e)

        bars: list[Bar] = []
        for symbol in base.symbols:
            evs = by_symbol.get(symbol, [])
            for bar in base.bars(symbol):
                if not evs or bar.time < evs[0].time:
                    bars.append(bar)
                    continue
                f = informed_factor(bar.time, evs, self.alpha, self.tau_seconds)
                bars.append(Bar(symbol, bar.time, *(_scale(p, f) for p in (bar.open, bar.high, bar.low, bar.close))))
        super().__init__(bars)


def informed_feed_from_settings(base: BarPriceFeed, settings, signals: Iterable[RawSignal]) -> BarPriceFeed:
    """Enveloppe ``base`` si ``market.informed_signals`` est activé ; sinon le renvoie tel quel."""
    m = settings.market
    if not m.informed_signals:
        return base
    from copybot.parser.text_parser import SignalParser

    events = events_from_signals(signals, SignalParser.from_settings(settings))
    return InformedPriceFeed(base, events, alpha_pct=m.informed_alpha_pct, half_life_days=m.informed_half_life_days)


def _scale(price: Decimal, factor: float) -> Decimal:
    return max((price * Decimal(repr(factor))).quantize(CENT), CENT)
