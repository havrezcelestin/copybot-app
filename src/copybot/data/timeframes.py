"""Unités de temps des bougies et conversions de dates, toujours en UTC.

Convention ccxt : l'horodatage d'une bougie est son **ouverture**, en millisecondes
depuis l'époque Unix (UTC). Une bougie ``1h`` horodatée 14:00 couvre [14:00, 15:00[ et
n'est **clôturée** qu'à 15:00.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

TIMEFRAME_SECONDS = {
    "1m": 60, "5m": 300, "15m": 900, "30m": 1800,
    "1h": 3600, "2h": 7200, "4h": 14400, "6h": 21600, "8h": 28800, "12h": 43200,
    "1d": 86400,
}


def tf_seconds(timeframe: str) -> int:
    try:
        return TIMEFRAME_SECONDS[timeframe]
    except KeyError:
        raise ValueError(f"unité de temps non prise en charge : {timeframe!r}") from None


def tf_ms(timeframe: str) -> int:
    return tf_seconds(timeframe) * 1000


def tf_delta(timeframe: str) -> timedelta:
    return timedelta(seconds=tf_seconds(timeframe))


def to_ms(t: datetime) -> int:
    if t.tzinfo is None:
        raise ValueError("date sans fuseau horaire refusée (UTC attendu)")
    return int(t.timestamp() * 1000)


def from_ms(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def is_aligned(ms: int, timeframe: str) -> bool:
    """Toutes les unités jusqu'au jour sont alignées sur l'époque Unix en UTC."""
    return ms % tf_ms(timeframe) == 0


def floor_ms(ms: int, timeframe: str) -> int:
    step = tf_ms(timeframe)
    return ms - ms % step


def last_closed_open_ms(now: datetime, timeframe: str) -> int:
    """Ouverture de la dernière bougie **clôturée** à l'instant ``now``."""
    return floor_ms(to_ms(now), timeframe) - tf_ms(timeframe)
