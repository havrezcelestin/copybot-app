"""Interface commune des connecteurs (« les yeux »).

Un connecteur lit une source (ici toujours un fichier local simulé) et renvoie
des ``RawSignal`` triés par heure de réception (à heure égale, dans l'ordre
de la source). Il n'interprète pas les
signaux : c'est le rôle du parseur. Aucun connecteur ne fait d'appel réseau.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path
from typing import ClassVar

from copybot.models import RawSignal, SourceKind


class SourceError(ValueError):
    """Fichier de source mal formé (le message indique où)."""


class SignalSource(ABC):
    kind: ClassVar[SourceKind]

    def __init__(self, name: str, path: str | Path) -> None:
        self.name = name
        self.path = Path(path)

    def load(self) -> list[RawSignal]:
        if not self.path.is_file():
            raise SourceError(f"{self.name} : fichier introuvable {self.path}")
        # Tri stable : à heure égale, l'ordre de la source est conservé.
        return sorted(self._read(), key=lambda s: s.received_at)

    @abstractmethod
    def _read(self) -> list[RawSignal]: ...

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.name!r}, {self.path.name!r})"


def parse_time(value: object, where: str) -> datetime:
    """Date ISO 8601 obligatoirement avec fuseau horaire (« Z » accepté)."""
    if not isinstance(value, str) or not value.strip():
        raise SourceError(f"{where} : date manquante")
    try:
        t = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise SourceError(f"{where} : date illisible {value!r}") from exc
    if t.tzinfo is None:
        raise SourceError(f"{where} : date sans fuseau horaire {value!r} (ajoutez Z ou +01:00)")
    return t
