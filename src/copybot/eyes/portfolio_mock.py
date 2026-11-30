"""Connecteur simulé « portefeuille à copier » : différences entre instantanés.

Imite un portefeuille publié périodiquement avec retard (style rapport
trimestriel). Chaque instantané donne le **poids** (en % de son capital) de
chaque position ; le reste est du cash. Le portefeuille et ses chiffres sont
**fictifs**.

Format (JSON) ::

    {"portfolio": "Fonds fictif Alpha",
     "snapshots": [
       {"as_of": "2026-01-09T21:00:00Z", "published_at": "2026-02-23T14:00:00Z",
        "weights": {"AAPL": "15", "MSFT": "12"}}
     ]}

Règles de copie entre deux instantanés consécutifs (poids avant -> après) :
- nouvelle position ou poids en hausse -> ACHAT de (après - avant) % de NOTRE capital ;
- poids en baisse                      -> VENTE de (1 - après/avant) x 100 % de NOTRE position ;
- position sortie (poids 0)            -> VENTE de 100 % de notre position ;
- écart inférieur au seuil             -> rien (bruit filtré).
Dans un même instantané, les ventes sont émises avant les achats.
Le premier instantané sert de référence ; avec ``mirror_initial`` il déclenche
aussi l'achat de toutes ses positions.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path

from copybot.eyes.base import SignalSource, SourceError, parse_time
from copybot.models import RawSignal, SourceKind

HUNDRED = Decimal(100)
PCT_STEP = Decimal("0.01")


@dataclass(frozen=True)
class Snapshot:
    as_of: datetime
    published_at: datetime
    weights: dict[str, Decimal]  # symbole tel que publié -> poids en %


@dataclass(frozen=True)
class WeightChange:
    symbol: str
    before: Decimal
    after: Decimal

    @property
    def delta(self) -> Decimal:
        return self.after - self.before


def diff_snapshots(before: dict[str, Decimal], after: dict[str, Decimal], min_change: Decimal) -> list[WeightChange]:
    changes = []
    for symbol in sorted(set(before) | set(after)):
        b, a = before.get(symbol, Decimal(0)), after.get(symbol, Decimal(0))
        if a == b:
            continue
        # Une sortie complète passe toujours, même sous le seuil.
        if abs(a - b) < min_change and a != 0:
            continue
        changes.append(WeightChange(symbol, b, a))
    return changes


class PortfolioMockSource(SignalSource):
    kind = SourceKind.PORTFOLIO

    def __init__(
        self,
        name: str,
        path: str | Path,
        *,
        min_weight_change_pct: Decimal = Decimal("0.5"),
        mirror_initial: bool = True,
    ) -> None:
        super().__init__(name, path)
        self.min_change = Decimal(min_weight_change_pct)
        self.mirror_initial = mirror_initial
        self.portfolio_name = ""

    def snapshots(self) -> list[Snapshot]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise SourceError(f"{self.path.name} : JSON invalide ({exc})") from exc
        if not isinstance(data, dict) or not isinstance(data.get("snapshots"), list):
            raise SourceError(f"{self.path.name} : clé « snapshots » (liste) attendue")
        self.portfolio_name = str(data.get("portfolio", ""))

        snaps = []
        for i, item in enumerate(data["snapshots"]):
            where = f"{self.path.name} instantané n°{i + 1}"
            as_of = parse_time(item.get("as_of"), f"{where} as_of")
            published = parse_time(item.get("published_at"), f"{where} published_at")
            if published < as_of:
                raise SourceError(f"{where} : published_at précède as_of")
            raw = item.get("weights")
            if not isinstance(raw, dict):
                raise SourceError(f"{where} : « weights » (objet symbole -> %) attendu")
            weights: dict[str, Decimal] = {}
            for sym, w in raw.items():
                try:
                    value = Decimal(str(w))
                except InvalidOperation as exc:
                    raise SourceError(f"{where} : poids illisible pour {sym} : {w!r}") from exc
                if not value.is_finite() or value < 0:
                    raise SourceError(f"{where} : poids invalide pour {sym} : {w!r}")
                key = sym.strip().upper()
                if key in weights:
                    raise SourceError(f"{where} : symbole {key} en double")
                if value > 0:
                    weights[key] = value
            total = sum(weights.values(), Decimal(0))
            if total > HUNDRED:
                raise SourceError(f"{where} : somme des poids {total} % > 100 % (pas de levier)")
            snaps.append(Snapshot(as_of, published, weights))

        snaps.sort(key=lambda s: s.as_of)
        for a, b in zip(snaps, snaps[1:]):
            if a.as_of == b.as_of:
                raise SourceError(f"{self.path.name} : deux instantanés à la même date {a.as_of}")
            if b.published_at < a.published_at:
                raise SourceError(f"{self.path.name} : instantané {b.as_of} publié avant le précédent")
        return snaps

    def _read(self) -> list[RawSignal]:
        snaps = self.snapshots()
        signals: list[RawSignal] = []
        previous: dict[str, Decimal] = {}
        for k, snap in enumerate(snaps):
            if k == 0 and not self.mirror_initial:
                previous = snap.weights
                continue
            changes = diff_snapshots(previous, snap.weights, self.min_change)
            # Ventes d'abord : elles libèrent du cash pour les achats du même instantané.
            changes.sort(key=lambda c: (c.delta > 0, c.symbol))
            signals.extend(self._signal(snap, c) for c in changes)
            previous = snap.weights
        return signals

    def _signal(self, snap: Snapshot, change: WeightChange) -> RawSignal:
        if change.delta > 0:
            payload = {"action": "BUY", "percent": _pct(change.delta)}
        else:
            sold = HUNDRED if change.after == 0 else (1 - change.after / change.before) * HUNDRED
            payload = {"action": "SELL", "percent": _pct(sold)}
        payload.update(
            symbol=change.symbol,
            portfolio=self.portfolio_name,
            weight_before=str(change.before),
            weight_after=str(change.after),
        )
        return RawSignal(
            source=self.name,
            kind=self.kind,
            event_at=snap.as_of,
            received_at=snap.published_at,
            payload=payload,
        )


def _pct(value: Decimal) -> str:
    return str(value.quantize(PCT_STEP, rounding=ROUND_HALF_EVEN))
