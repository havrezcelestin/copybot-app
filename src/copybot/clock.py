"""Horloge simulée : le temps de la simulation est rejoué, jamais lu sur le PC.

Cela rend chaque simulation reproductible et permet de tester une latence de
45 jours en une fraction de seconde. L'horloge ne recule jamais.
"""

from __future__ import annotations

from datetime import datetime, timedelta


class SimClock:
    def __init__(self, start: datetime) -> None:
        if start.tzinfo is None:
            raise ValueError("l'horloge simulée exige une date avec fuseau horaire")
        self._now = start

    @property
    def now(self) -> datetime:
        return self._now

    def advance_to(self, when: datetime) -> None:
        if when.tzinfo is None:
            raise ValueError("date sans fuseau horaire refusée")
        if when < self._now:
            raise ValueError(f"l'horloge ne peut pas reculer ({when} < {self._now})")
        self._now = when

    def advance_by(self, delta: timedelta) -> None:
        self.advance_to(self._now + delta)
