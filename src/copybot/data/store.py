"""Stockage des bougies dans DuckDB (un seul fichier local).

Tables :
- ``candles`` : une ligne par bougie ; clé unique (plateforme, paire, unité, ouverture).
  Écrire deux fois la même bougie la **remplace** (jamais de doublon en base).
  ``ts_utc`` est l'heure d'**ouverture** de la bougie, en UTC (stockée sans fuseau,
  par convention toujours UTC ; relue en datetime « aware » UTC).
- ``rejected_candles`` : bougies invalides refusées à l'ingestion, avec la raison (audit).
- ``ingest_runs`` : historique de chaque collecte (audit).

Les prix arrivent de la plateforme en nombres à virgule flottante (JSON) ; ils sont
stockés en DOUBLE tels quels, sans arrondi supplémentaire.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS candles (
    exchange   VARCHAR   NOT NULL,
    symbol     VARCHAR   NOT NULL,
    timeframe  VARCHAR   NOT NULL,
    ts_utc     TIMESTAMP NOT NULL,
    open       DOUBLE    NOT NULL,
    high       DOUBLE    NOT NULL,
    low        DOUBLE    NOT NULL,
    close      DOUBLE    NOT NULL,
    volume     DOUBLE    NOT NULL,
    fetched_at TIMESTAMP NOT NULL,
    PRIMARY KEY (exchange, symbol, timeframe, ts_utc)
);
CREATE TABLE IF NOT EXISTS rejected_candles (
    exchange VARCHAR, symbol VARCHAR, timeframe VARCHAR,
    raw VARCHAR, reason VARCHAR, rejected_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS ingest_runs (
    run_at TIMESTAMP, exchange VARCHAR, symbol VARCHAR, timeframe VARCHAR,
    from_utc TIMESTAMP, to_utc TIMESTAMP,
    requests INTEGER, received INTEGER, inserted INTEGER, updated INTEGER,
    rejected INTEGER, skipped_open INTEGER
);
"""

COLUMNS = ["ts_utc", "open", "high", "low", "close", "volume"]


@dataclass(frozen=True)
class UpsertResult:
    inserted: int
    updated: int


def _naive_utc(t: datetime) -> datetime:
    if t.tzinfo is None:
        raise ValueError("date sans fuseau horaire refusée (UTC attendu)")
    return t.astimezone(timezone.utc).replace(tzinfo=None)


class CandleStore:
    def __init__(self, path: str | Path | None = None, *, read_only: bool = False) -> None:
        import duckdb  # noqa: PLC0415

        self.path = Path(path) if path is not None else None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        target = str(self.path) if self.path is not None else ":memory:"
        self.con = duckdb.connect(target, read_only=read_only)
        if not read_only:
            for statement in filter(str.strip, SCHEMA.split(";")):
                self._run(statement)

    def _run(self, sql: str, params: list | None = None) -> list[tuple]:
        """Exécute et lit tout le résultat (DuckDB ≥ 2 l'exige avant la requête suivante)."""
        return self.con.execute(sql, params or []).fetchall()

    def close(self) -> None:
        self.con.close()

    def __enter__(self) -> CandleStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------ Écriture --- #

    def upsert(self, exchange: str, symbol: str, timeframe: str, candles: pd.DataFrame,
               fetched_at: datetime) -> UpsertResult:
        """``candles`` : colonnes ts_utc (datetime UTC aware), open, high, low, close, volume."""
        if candles.empty:
            return UpsertResult(0, 0)
        df = candles[COLUMNS].copy()
        df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True).dt.tz_localize(None)
        if df["ts_utc"].duplicated().any():
            raise ValueError("doublons d'horodatage dans le lot à écrire")
        df.insert(0, "exchange", exchange)
        df.insert(1, "symbol", symbol)
        df.insert(2, "timeframe", timeframe)
        df["fetched_at"] = _naive_utc(fetched_at)
        self.con.register("incoming", df)
        try:
            existing = self._run(
                "SELECT count(*) FROM candles c JOIN incoming i USING (exchange, symbol, timeframe, ts_utc)"
            )[0][0]
            self._run("""
                INSERT INTO candles SELECT exchange, symbol, timeframe, ts_utc, open, high, low, close,
                                           volume, fetched_at FROM incoming
                ON CONFLICT (exchange, symbol, timeframe, ts_utc) DO UPDATE SET
                    open = excluded.open, high = excluded.high, low = excluded.low,
                    close = excluded.close, volume = excluded.volume, fetched_at = excluded.fetched_at
            """)
        finally:
            self.con.unregister("incoming")
        return UpsertResult(inserted=len(df) - existing, updated=existing)

    def log_rejections(self, exchange: str, symbol: str, timeframe: str,
                       rejected: list[tuple[str, str]], at: datetime) -> None:
        for raw, reason in rejected:
            self._run("INSERT INTO rejected_candles VALUES (?, ?, ?, ?, ?, ?)",
                      [exchange, symbol, timeframe, raw, reason, _naive_utc(at)])

    def log_run(self, *, run_at: datetime, exchange: str, symbol: str, timeframe: str,
                from_utc: datetime | None, to_utc: datetime | None, requests: int, received: int,
                inserted: int, updated: int, rejected: int, skipped_open: int) -> None:
        self._run(
            "INSERT INTO ingest_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [_naive_utc(run_at), exchange, symbol, timeframe,
             _naive_utc(from_utc) if from_utc else None, _naive_utc(to_utc) if to_utc else None,
             requests, received, inserted, updated, rejected, skipped_open],
        )

    # ------------------------------------------------------------- Lecture --- #

    def last_open(self, exchange: str, symbol: str, timeframe: str) -> datetime | None:
        rows = self._run(
            "SELECT max(ts_utc) FROM candles WHERE exchange=? AND symbol=? AND timeframe=?",
            [exchange, symbol, timeframe],
        )
        value = rows[0][0] if rows else None
        return value.replace(tzinfo=timezone.utc) if value is not None else None

    def load(self, exchange: str, symbol: str, timeframe: str,
             start: datetime | None = None, end: datetime | None = None) -> pd.DataFrame:
        sql = ("SELECT ts_utc, open, high, low, close, volume FROM candles "
               "WHERE exchange=? AND symbol=? AND timeframe=?")
        params: list[object] = [exchange, symbol, timeframe]
        if start is not None:
            sql += " AND ts_utc >= ?"
            params.append(_naive_utc(start))
        if end is not None:
            sql += " AND ts_utc <= ?"
            params.append(_naive_utc(end))
        df = self.con.execute(sql + " ORDER BY ts_utc", params).df()
        if not df.empty:
            df["ts_utc"] = pd.to_datetime(df["ts_utc"]).dt.tz_localize("UTC")
        return df

    def series(self) -> list[tuple[str, str, str]]:
        return [tuple(r) for r in self._run(
            "SELECT DISTINCT exchange, symbol, timeframe FROM candles ORDER BY 1, 2, 3")]

    def coverage(self) -> pd.DataFrame:
        df = self.con.execute("""
            SELECT exchange, symbol, timeframe, count(*) AS candles,
                   min(ts_utc) AS first_utc, max(ts_utc) AS last_utc, max(fetched_at) AS last_fetch_utc
            FROM candles GROUP BY 1, 2, 3 ORDER BY 1, 2, 3
        """).df()
        return df

    def rejected(self) -> pd.DataFrame:
        return self.con.execute("SELECT * FROM rejected_candles ORDER BY rejected_at").df()

    def runs(self) -> pd.DataFrame:
        return self.con.execute("SELECT * FROM ingest_runs ORDER BY run_at").df()

    def integrity(self) -> dict:
        """Contrôle d'intégrité de la base (lecture seule, sans réseau).

        Vérifie la présence des tables, puis compte les anomalies qui ne devraient JAMAIS exister
        en base : clés en double, valeurs manquantes, bougies impossibles (prix ≤ 0, volume < 0,
        haut sous le corps, bas au-dessus), horodatages non alignés sur leur unité de temps.
        """
        from copybot.data.timeframes import TIMEFRAME_SECONDS

        tables = {r[0] for r in self._run("SELECT table_name FROM information_schema.tables")}
        missing = sorted({"candles", "rejected_candles", "ingest_runs"} - tables)
        if missing:
            return {"ok": False, "missing_tables": missing}
        one = lambda sql: self._run(sql)[0][0]  # noqa: E731
        duplicates = one("""SELECT count(*) FROM (SELECT exchange, symbol, timeframe, ts_utc FROM candles
                            GROUP BY ALL HAVING count(*) > 1)""")
        nulls = one("""SELECT count(*) FROM candles WHERE open IS NULL OR high IS NULL OR low IS NULL
                       OR close IS NULL OR volume IS NULL""")
        invalid = one("""SELECT count(*) FROM candles WHERE least(open, high, low, close) <= 0 OR volume < 0
                         OR high < greatest(open, close) OR low > least(open, close)""")
        misaligned, unknown_tf = 0, []
        for (tf,) in self._run("SELECT DISTINCT timeframe FROM candles"):
            if tf not in TIMEFRAME_SECONDS:
                unknown_tf.append(tf)
                continue
            misaligned += self._run(
                "SELECT count(*) FROM candles WHERE timeframe = ? AND epoch(ts_utc)::BIGINT % ? <> 0",
                [tf, TIMEFRAME_SECONDS[tf]],
            )[0][0]
        result = {
            "candles": one("SELECT count(*) FROM candles"),
            "series": one("SELECT count(*) FROM (SELECT DISTINCT exchange, symbol, timeframe FROM candles)"),
            "duplicates": duplicates,
            "nulls": nulls,
            "invalid_ohlc": invalid,
            "misaligned": misaligned,
            "unknown_timeframes": unknown_tf,
            "rejected_logged": one("SELECT count(*) FROM rejected_candles"),
            "ingest_runs": one("SELECT count(*) FROM ingest_runs"),
        }
        result["ok"] = not (duplicates or nulls or invalid or misaligned or unknown_tf)
        return result

    def export_parquet(self, out_dir: str | Path) -> list[Path]:
        """Un fichier Parquet par série : ``<plateforme>/<BASE-COTATION>_<unité>.parquet``."""
        out = Path(out_dir)
        files = []
        for exchange, symbol, timeframe in self.series():
            target = out / exchange / f"{symbol.replace('/', '-')}_{timeframe}.parquet"
            target.parent.mkdir(parents=True, exist_ok=True)
            # COPY n'accepte pas de paramètres liés : littéraux échappés (valeurs issues de la base).
            self._run(
                f"COPY (SELECT ts_utc, open, high, low, close, volume FROM candles "
                f"WHERE exchange={_lit(exchange)} AND symbol={_lit(symbol)} AND timeframe={_lit(timeframe)} "
                f"ORDER BY ts_utc) TO {_lit(str(target))} (FORMAT PARQUET)"
            )
            files.append(target)
        return files


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"
