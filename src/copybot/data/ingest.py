"""Collecte des bougies : historique complet puis mises à jour incrémentales.

Pour chaque série (plateforme, paire, unité de temps) :
1. Point de départ : la bougie qui suit la dernière connue en base, sinon ``history_start``.
2. Pagination : ``fetch_ohlcv(since, limit)`` jusqu'à la dernière bougie **clôturée**.
   La bougie en cours n'est jamais enregistrée (elle changerait encore).
3. Chaque bougie brute est validée ; les invalides sont rejetées et journalisées,
   les doublons d'une même réponse sont fusionnés (la dernière version l'emporte).
4. Écriture idempotente (remplacement en cas de conflit) et journal de la collecte.

Garde-fous de pagination : une page vide fait sauter la fenêtre (paire pas encore
cotée, maintenance) ; une page qui ne fait pas avancer le curseur arrête la boucle
au lieu de tourner indéfiniment ; un nombre maximal de requêtes borne la collecte.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

import pandas as pd

from copybot.data.exchange import DataSourceError, ExchangeClient
from copybot.data.quality import validate_raw
from copybot.data.store import CandleStore
from copybot.data.timeframes import from_ms, last_closed_open_ms, tf_ms, to_ms


@dataclass
class IngestResult:
    exchange: str
    symbol: str
    timeframe: str
    requests: int = 0
    received: int = 0
    inserted: int = 0
    updated: int = 0
    rejected: int = 0
    skipped_open: int = 0  # bougies encore en cours, ignorées
    duplicates_in_response: int = 0
    first: datetime | None = None
    last: datetime | None = None
    up_to_date: bool = False
    rejection_reasons: dict[str, int] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"{self.exchange} {self.symbol} {self.timeframe}"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def check_availability(client: ExchangeClient, symbols: list[str], timeframes: list[str]) -> list[str]:
    """Problèmes bloquants avant collecte : paire ou unité de temps non proposée."""
    problems = []
    available, tfs = client.symbols(), client.timeframes()
    for s in symbols:
        if s not in available:
            problems.append(f"paire {s} introuvable sur {client.id}")
        elif hasattr(client, "spot_symbol") and not client.spot_symbol(s):
            problems.append(f"{s} n'est pas un marché au comptant sur {client.id}")
    for tf in timeframes:
        if tfs and tf not in tfs:
            problems.append(f"unité de temps {tf} non proposée par {client.id}")
    return problems


def ingest_series(
    client: ExchangeClient,
    store: CandleStore,
    symbol: str,
    timeframe: str,
    *,
    history_start: datetime,
    page_limit: int = 1000,
    now: datetime | None = None,
    max_requests: int = 100_000,
    progress: Callable[[IngestResult], None] | None = None,
) -> IngestResult:
    now = now or utc_now()
    step = tf_ms(timeframe)
    result = IngestResult(client.id, symbol, timeframe)

    last = store.last_open(client.id, symbol, timeframe)
    cursor = to_ms(last) + step if last is not None else to_ms(history_start)
    cursor -= cursor % step  # aligné sur l'unité de temps
    last_closed = last_closed_open_ms(now, timeframe)
    if cursor > last_closed:
        result.up_to_date = True
        _log(store, result, now, None, None)
        return result
    from_ts = from_ms(cursor)

    while cursor <= last_closed:
        if result.requests >= max_requests:
            raise DataSourceError(f"{result.label} : plus de {max_requests} requêtes, collecte interrompue")
        raw = client.fetch_ohlcv(symbol, timeframe, since=cursor, limit=page_limit)
        result.requests += 1
        if not raw:
            cursor += page_limit * step  # aucune bougie dans cette fenêtre : on avance
            continue
        result.received += len(raw)

        rows: dict[int, tuple] = {}
        rejected: list[tuple[str, str]] = []
        max_seen = cursor - step
        for row in raw:
            candle, reason = validate_raw(row, timeframe)
            if candle is None:
                rejected.append((json.dumps(row, default=str)[:500], reason))
                key = reason.split(" :")[0].split(" (")[0]
                result.rejection_reasons[key] = result.rejection_reasons.get(key, 0) + 1
                continue
            ts = candle[0]
            max_seen = max(max_seen, ts)
            if ts < cursor:
                continue  # déjà couverte (certaines plateformes renvoient un peu avant « since »)
            if ts > last_closed:
                result.skipped_open += 1  # bougie encore en cours
                continue
            if ts in rows:
                result.duplicates_in_response += 1
            rows[ts] = candle

        result.rejected += len(rejected)
        store.log_rejections(client.id, symbol, timeframe, rejected, now)
        if rows:
            df = pd.DataFrame(sorted(rows.values()), columns=["ts_ms", "open", "high", "low", "close", "volume"])
            df.insert(0, "ts_utc", pd.to_datetime(df.pop("ts_ms"), unit="ms", utc=True))
            up = store.upsert(client.id, symbol, timeframe, df, fetched_at=now)
            result.inserted += up.inserted
            result.updated += up.updated
            first, lastc = df["ts_utc"].iloc[0].to_pydatetime(), df["ts_utc"].iloc[-1].to_pydatetime()
            result.first = first if result.first is None else min(result.first, first)
            result.last = lastc if result.last is None else max(result.last, lastc)

        if max_seen < cursor:
            break  # la page ne fait pas avancer le curseur : on s'arrête plutôt que boucler
        cursor = max_seen + step
        if progress:
            progress(result)

    _log(store, result, now, from_ts, from_ms(min(cursor - step, last_closed)))
    return result


def _log(store: CandleStore, r: IngestResult, now: datetime, from_ts, to_ts) -> None:
    store.log_run(run_at=now, exchange=r.exchange, symbol=r.symbol, timeframe=r.timeframe,
                  from_utc=from_ts, to_utc=to_ts, requests=r.requests, received=r.received,
                  inserted=r.inserted, updated=r.updated, rejected=r.rejected, skipped_open=r.skipped_open)


def ingest_all(client: ExchangeClient, store: CandleStore, symbols: list[str], timeframes: list[str], *,
               history_start: datetime, page_limit: int = 1000, now: datetime | None = None,
               progress: Callable[[IngestResult], None] | None = None) -> list[IngestResult]:
    now = now or utc_now()
    return [
        ingest_series(client, store, s, tf, history_start=history_start, page_limit=page_limit, now=now,
                      progress=progress)
        for s in symbols for tf in timeframes
    ]
