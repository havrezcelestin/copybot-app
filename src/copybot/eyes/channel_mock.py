"""Connecteur simulé « canal » : messages texte horodatés, comme un canal de signaux.

Format du fichier (une ligne par message) ::

    # commentaire
    2026-01-05T15:00:00Z | 🚀 Achat $NVDA 1000 $ SL 120

Le message est transmis tel quel au parseur (``payload`` = texte brut). Un
canal est en temps réel : ``event_at`` est inconnu (None). Un même message
publié deux fois produit le même identifiant de signal (doublon détectable).
"""

from __future__ import annotations

from copybot.eyes.base import SignalSource, SourceError, parse_time
from copybot.models import RawSignal, SourceKind


class ChannelMockSource(SignalSource):
    kind = SourceKind.CHANNEL

    def _read(self) -> list[RawSignal]:
        signals: list[RawSignal] = []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        for n, line in enumerate(lines, start=1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            where = f"{self.path.name} ligne {n}"
            if "|" not in line:
                raise SourceError(f"{where} : format attendu « date | message »")
            stamp, message = line.split("|", 1)
            signals.append(
                RawSignal(
                    source=self.name,
                    kind=self.kind,
                    received_at=parse_time(stamp, where),
                    payload=message.strip(),
                )
            )
        return signals
