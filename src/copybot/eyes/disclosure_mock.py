"""Connecteur simulé « déclarations publiques décalées ».

Imite des déclarations de transactions publiées avec retard (le trade a lieu à
``trade_date``, le public l'apprend à ``disclosed_at``, parfois 45 jours plus
tard ou davantage). Les déclarants des données d'exemple sont **fictifs**.

Format (JSON) ::

    {"disclosures": [
      {"filer": "Déclarant fictif A", "symbol": "NVDA", "transaction": "purchase",
       "trade_date": "2026-01-06T15:00:00Z", "disclosed_at": "2026-02-20T14:00:00Z",
       "amount_range": "1 001 - 15 000 USD"}
    ]}

``transaction`` : ``purchase``, ``sale_full`` (vente totale) ou ``sale_partial``.

Comme le montant déclaré n'est qu'une fourchette, on ne le copie pas : chaque
achat déclaré devient un achat d'un montant fixe (``disclosure_copy_notional``),
une vente totale devient la vente de 100 % de notre position, une vente
partielle la vente de ``disclosure_partial_sale_pct`` % de notre position.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from copybot.eyes.base import SignalSource, SourceError, parse_time
from copybot.models import RawSignal, SourceKind

TRANSACTIONS = ("purchase", "sale_full", "sale_partial")


class DisclosureMockSource(SignalSource):
    kind = SourceKind.DISCLOSURE

    def __init__(
        self,
        name: str,
        path: str | Path,
        *,
        copy_notional: Decimal = Decimal(500),
        partial_sale_pct: Decimal = Decimal(50),
    ) -> None:
        super().__init__(name, path)
        if copy_notional <= 0 or not (0 < partial_sale_pct <= 100):
            raise ValueError("copy_notional > 0 et 0 < partial_sale_pct <= 100 requis")
        self.copy_notional = Decimal(copy_notional)
        self.partial_sale_pct = Decimal(partial_sale_pct)

    def _read(self) -> list[RawSignal]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise SourceError(f"{self.path.name} : JSON invalide ({exc})") from exc
        items = data.get("disclosures") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise SourceError(f"{self.path.name} : clé « disclosures » (liste) attendue")

        signals = []
        for i, item in enumerate(items):
            where = f"{self.path.name} déclaration n°{i + 1}"
            if not isinstance(item, dict):
                raise SourceError(f"{where} : objet attendu")
            trade_date = parse_time(item.get("trade_date"), f"{where} trade_date")
            disclosed_at = parse_time(item.get("disclosed_at"), f"{where} disclosed_at")
            if disclosed_at < trade_date:
                raise SourceError(f"{where} : disclosed_at précède trade_date")
            tx = item.get("transaction")
            if tx not in TRANSACTIONS:
                raise SourceError(f"{where} : transaction {tx!r} inconnue (attendu {TRANSACTIONS})")

            payload: dict[str, str] = {"symbol": str(item.get("symbol", "")).strip()}
            if tx == "purchase":
                payload.update(action="BUY", notional=str(self.copy_notional))
            else:
                pct = Decimal(100) if tx == "sale_full" else self.partial_sale_pct
                payload.update(action="SELL", percent=str(pct))
            # Métadonnées gardées pour l'audit (ignorées par le parseur).
            payload.update(
                filer=str(item.get("filer", "")),
                transaction=tx,
                amount_range=str(item.get("amount_range", "")),
            )
            signals.append(
                RawSignal(
                    source=self.name,
                    kind=self.kind,
                    event_at=trade_date,
                    received_at=disclosed_at,
                    payload=payload,
                )
            )
        return signals
