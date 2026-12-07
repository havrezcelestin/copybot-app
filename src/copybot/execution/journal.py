"""Journal d'exécution : SQLite (WAL), en AJOUT SEUL, avec chaînage d'empreintes.

Deux niveaux de protection :
1. **Déclencheurs SQL** : toute modification (UPDATE) ou suppression (DELETE) est refusée par la base,
   sur toutes les tables.
2. **Chaînage SHA-256** : chaque écriture passe par la table ``journal`` ; une ligne contient
   l'empreinte de la précédente : ``row_hash = SHA-256(prev_hash + contenu canonique)``. Le contenu
   de chaque table métier (déclencheurs, évaluations, décisions, ordres…) est recopié dans le journal
   chaîné. ``verify()`` recalcule toute la chaîne ET compare chaque ligne métier à sa copie : une
   altération (y compris par quelqu'un qui supprimerait les déclencheurs SQL) est détectée.

Limite assumée : quelqu'un qui réécrirait TOUTE la chaîne depuis le début ne serait pas détecté par
la chaîne seule. Pour s'en prémunir, l'empreinte de tête (``head()``) peut être relevée et conservée
ailleurs (rapport, journal système).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

GENESIS = "0" * 64
UTC = timezone.utc

# Tables métier et leurs colonnes (hors « seq », ajouté automatiquement). Tout est TEXT ou INTEGER :
# les montants sont stockés en texte exact (Decimal), les dates en ISO 8601 UTC.
TABLES: dict[str, list[str]] = {
    "sessions": [
        "id",
        "name",
        "strategy",
        "params_json",
        "params_hash",
        "exchange",
        "symbol",
        "timeframe",
        "mode",
        "start_utc",
        "end_utc",
        "replay",
        "initial_capital",
        "costs_json",
        "created_by",
        "created_utc",
    ],
    "approvals": [
        "id",
        "session_id",
        "action",
        "strategy",
        "params_hash",
        "modes_json",
        "verdict_ref",
        "actor",
        "reason",
        "created_utc",
        "expires_utc",
    ],
    "triggers": [
        "id",
        "session_id",
        "kind",
        "candle_open_utc",
        "candle_close_utc",
        "mode",
        "processed_utc",
        "code_version",
        "config_hash",
    ],
    "rule_evaluations": [
        "id",
        "trigger_id",
        "strategy",
        "params_hash",
        "action",
        "action_json",
        "indicators_json",
        "cash",
        "equity",
        "position_json",
        "note",
    ],
    "decisions": [
        "id",
        "trigger_id",
        "evaluation_id",
        "outcome",
        "effective",
        "mode",
        "checks_json",
        "reasons_json",
        "approval_id",
    ],
    "orders": [
        "id",
        "session_id",
        "decision_id",
        "client_order_id",
        "kind",
        "side",
        "action_json",
        "reference_price",
        "mode",
        "created_utc",
        "candle_open_utc",
    ],
    "order_events": ["id", "order_id", "event", "detail", "event_utc"],
    "fills": ["id", "session_id", "order_id", "fill_key", "fill_utc", "side", "quantity", "price", "fee", "reason"],
    "kill_switch_events": ["id", "session_id", "action", "reason", "actor", "event_utc"],
}

UNIQUE = {
    "sessions": ["UNIQUE (name)"],
    "triggers": ["UNIQUE (session_id, candle_open_utc)"],
    "orders": ["UNIQUE (client_order_id)"],
    "fills": ["UNIQUE (fill_key)"],
}

INTEGER_COLUMNS = {"replay", "effective"}  # booléens stockés en 0/1 entiers (jamais en texte : "0" serait « vrai »)


class JournalError(RuntimeError):
    """Écriture refusée ou journal incohérent."""


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex


def to_text(value: Any) -> Any:
    """Normalise une valeur pour le stockage : str/int/None uniquement (contenu identique au journal)."""
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, (dict, list, tuple)):
        return canonical(value)
    return str(value)


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=_default)


def _default(o: Any) -> Any:
    if isinstance(o, Decimal):
        return str(o)
    if isinstance(o, datetime):
        return o.astimezone(UTC).isoformat()
    return str(o)


def _hash(prev: str, payload: str) -> str:
    return hashlib.sha256((prev + payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    rows: int
    head: str
    detail: str


class ExecutionJournal:
    def __init__(self, path: str | Path | None = None, *, read_only: bool = False) -> None:
        self.path = Path(path) if path is not None else None
        if self.path is None:
            target, uri = ":memory:", False
        elif read_only:
            if not self.path.is_file():
                raise JournalError(f"journal introuvable : {self.path}")
            target, uri = f"file:{self.path.as_posix()}?mode=ro", True
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            target, uri = str(self.path), False
        self.con = sqlite3.connect(target, uri=uri, isolation_level=None, timeout=30)
        self.con.row_factory = sqlite3.Row
        self.read_only = read_only
        self._depth = 0
        if not read_only:
            self.journal_mode = self.con.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            self.con.execute("PRAGMA synchronous=FULL")
            self.con.execute("PRAGMA foreign_keys=ON")
            self._create_schema()
        else:
            self.journal_mode = self.con.execute("PRAGMA journal_mode").fetchone()[0]

    def close(self) -> None:
        self.con.close()

    def __enter__(self) -> ExecutionJournal:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------ Schéma --- #

    def _create_schema(self) -> None:
        stmts = [
            """CREATE TABLE IF NOT EXISTS journal (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts_utc TEXT NOT NULL, table_name TEXT NOT NULL, record_id TEXT NOT NULL,
                        payload TEXT NOT NULL, prev_hash TEXT NOT NULL, row_hash TEXT NOT NULL UNIQUE)"""
        ]
        for table, cols in TABLES.items():
            defs = ["seq INTEGER NOT NULL UNIQUE REFERENCES journal(seq)"]
            defs += [f"{c} {'INTEGER' if c in INTEGER_COLUMNS else 'TEXT'}" for c in cols]
            defs += UNIQUE.get(table, [])
            stmts.append(f"CREATE TABLE IF NOT EXISTS {table} ({', '.join(defs)})")
        for table in ["journal", *TABLES]:
            for op in ("UPDATE", "DELETE"):
                stmts.append(
                    f"CREATE TRIGGER IF NOT EXISTS {table}_no_{op.lower()} BEFORE {op} ON {table} "
                    f"BEGIN SELECT RAISE(ABORT, 'journal en ajout seul : {op} interdit sur {table}'); END"
                )
        for stmt in stmts:
            self.con.execute(stmt)

    # ---------------------------------------------------------- Écriture --- #

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Regroupe plusieurs écritures : tout ou rien."""
        if self.read_only:
            raise JournalError("journal ouvert en lecture seule")
        if self._depth == 0:
            self.con.execute("BEGIN IMMEDIATE")
        self._depth += 1
        try:
            yield
        except BaseException:
            self._depth -= 1
            if self._depth == 0:
                self.con.execute("ROLLBACK")
            raise
        self._depth -= 1
        if self._depth == 0:
            self.con.execute("COMMIT")

    def append(self, table: str, record: dict[str, Any]) -> dict[str, Any]:
        if table not in TABLES:
            raise JournalError(f"table inconnue : {table}")
        cols = TABLES[table]
        unknown = set(record) - set(cols)
        if unknown:
            raise JournalError(f"colonnes inconnues pour {table} : {sorted(unknown)}")
        row = {c: to_text(record.get(c)) for c in cols}
        if not row.get("id"):
            row["id"] = new_id()
        payload = canonical({"table": table, "record": row})
        with self.atomic():
            prev = self.head()
            h = _hash(prev, payload)
            cur = self.con.execute(
                "INSERT INTO journal (ts_utc, table_name, record_id, payload, prev_hash, row_hash) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (utc_now(), table, row["id"], payload, prev, h),
            )
            seq = cur.lastrowid
            try:
                self.con.execute(
                    f"INSERT INTO {table} (seq, {', '.join(cols)}) VALUES (?, {', '.join('?' * len(cols))})",
                    (seq, *[row[c] for c in cols]),
                )
            except sqlite3.IntegrityError as exc:
                raise JournalError(f"écriture refusée dans {table} : {exc}") from exc
        return {**row, "seq": seq}

    # ----------------------------------------------------------- Lecture --- #

    def head(self) -> str:
        r = self.con.execute("SELECT row_hash FROM journal ORDER BY seq DESC LIMIT 1").fetchone()
        return r[0] if r else GENESIS

    def query(self, sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.con.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
        r = self.con.execute(sql, params).fetchone()
        return dict(r) if r else None

    def count(self, table: str) -> int:
        if table not in TABLES and table != "journal":
            raise JournalError(f"table inconnue : {table}")
        return self.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def verify(self) -> VerifyResult:
        """Recalcule toute la chaîne et compare chaque ligne métier à sa copie dans le journal."""
        prev, n = GENESIS, 0
        for r in self.con.execute("SELECT * FROM journal ORDER BY seq"):
            n += 1
            if r["prev_hash"] != prev:
                return VerifyResult(False, n, prev, f"chaîne rompue au n°{r['seq']} (empreinte précédente)")
            if _hash(prev, r["payload"]) != r["row_hash"]:
                return VerifyResult(False, n, prev, f"contenu altéré au n°{r['seq']} (empreinte)")
            data = json.loads(r["payload"])
            table, record = data["table"], data["record"]
            if r["table_name"] != table or table not in TABLES:
                return VerifyResult(False, n, prev, f"table incohérente au n°{r['seq']}")
            row = self.con.execute(f"SELECT * FROM {table} WHERE seq = ?", (r["seq"],)).fetchone()
            if row is None:
                return VerifyResult(False, n, prev, f"ligne {table} manquante pour le n°{r['seq']}")
            actual = {c: row[c] for c in TABLES[table]}
            if actual != record:
                return VerifyResult(False, n, prev, f"ligne {table} modifiée (n°{r['seq']})")
            prev = r["row_hash"]
        orphans = sum(
            self.con.execute(f"SELECT count(*) FROM {t} WHERE seq NOT IN (SELECT seq FROM journal)").fetchone()[0]
            for t in TABLES
        )
        if orphans:
            return VerifyResult(False, n, prev, f"{orphans} ligne(s) métier sans entrée de journal")
        return VerifyResult(True, n, prev, f"{n} écritures, chaîne intacte")
