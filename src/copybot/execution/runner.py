"""Exécuteur (étape A, SIMULATION UNIQUEMENT) : sessions ``dry_run`` et ``paper``.

Principe : l'état d'une session n'est jamais stocké « à côté ». Il est **reconstruit à chaque passage**
en rejouant les bougies depuis le début de la session dans le MÊME moteur que le backtest
(``Backtester``, avec ``decide_on_last=True``), en appliquant pour chaque bougie déjà traitée la décision
**journalisée** (jamais recalculée), et en passant les nouvelles bougies par les contrôles (``gate``).

Conséquences :
- **parité stricte avec le backtest** : en ``paper``, avec des contrôles qui acceptent tout, les trades
  sont identiques à ceux de ``Backtester`` (vérifié par les tests), en un passage ou en plusieurs ;
- **chaque bougie produit un déclencheur journalisé**, même sans action ;
- **divergence = arrêt** : si le rejeu propose une autre action que celle journalisée (code ou données
  modifiés), le passage s'arrête avec une erreur, sans rien écrire (``ExecutionIntegrityError``).

Protection de la réserve finale (protocole v1) : sur les paires et unités de temps du protocole, une
session « rejeu » ne peut pas couvrir la période de réserve (à partir du 1er décembre 2025). Une session
normale ne traite que les bougies qui se clôturent APRÈS sa création.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from copybot import __version__
from copybot.backtest.engine import Backtester, BacktestResult
from copybot.backtest.models import Candle, EnterLong, ExitLong
from copybot.backtest.research import Protocol
from copybot.backtest.strategy import build_strategy
from copybot.data.timeframes import tf_delta
from copybot.execution.gate import ALLOWED_MODES, GateInput, action_kind, evaluate_gate
from copybot.execution.journal import ExecutionJournal, JournalError, canonical

UTC = timezone.utc


class ExecutionIntegrityError(JournalError):
    """Le rejeu ne retrouve pas les décisions journalisées : on s'arrête sans rien écrire."""


def iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat()


def params_hash(strategy: str, params: dict[str, str]) -> str:
    return hashlib.sha256(canonical({"strategy": strategy, "params": params}).encode()).hexdigest()


def action_dict(action: Any) -> dict[str, Any] | None:
    if action is None:
        return None
    return {"type": action_kind(action), **{k: v for k, v in asdict(action).items() if v is not None}}


# --------------------------------------------------------------------------- #
# Sessions, approbations, arrêt d'urgence
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Session:
    id: str
    name: str
    strategy: str
    params: dict[str, str]
    params_hash: str
    exchange: str
    symbol: str
    timeframe: str
    mode: str
    start: datetime
    end: datetime | None
    replay: bool
    initial_capital: Decimal
    costs: dict[str, str]

    @classmethod
    def from_row(cls, r: dict) -> Session:
        import json

        return cls(
            r["id"],
            r["name"],
            r["strategy"],
            json.loads(r["params_json"]),
            r["params_hash"],
            r["exchange"],
            r["symbol"],
            r["timeframe"],
            r["mode"],
            datetime.fromisoformat(r["start_utc"]),
            datetime.fromisoformat(r["end_utc"]) if r["end_utc"] else None,
            bool(r["replay"]),
            Decimal(r["initial_capital"]),
            json.loads(r["costs_json"]),
        )


def protected_series(exchange: str, symbol: str, timeframe: str) -> bool:
    p = Protocol()
    return exchange == p.exchange and timeframe == p.timeframe and symbol in (p.symbol, *p.other_pairs)


def create_session(
    journal: ExecutionJournal,
    *,
    name: str,
    strategy: str,
    params: dict[str, str],
    exchange: str,
    symbol: str,
    timeframe: str,
    mode: str,
    initial_capital: Decimal,
    costs: dict[str, Any],
    actor: str,
    now: datetime,
    replay_from: datetime | None = None,
    replay_to: datetime | None = None,
) -> Session:
    if mode not in ALLOWED_MODES:
        raise JournalError(f"mode {mode!r} refusé : seuls dry_run et paper existent (simulation uniquement)")
    if not name.strip() or not actor.strip():
        raise JournalError("nom de session et auteur obligatoires")
    build_strategy(strategy, params)  # valide nom et paramètres
    step = tf_delta(timeframe)
    if replay_from is not None or replay_to is not None:
        if replay_from is None or replay_to is None or replay_to <= replay_from:
            raise JournalError("un rejeu exige --replay-from et --replay-to (fin après début)")
        dev_end = Protocol().dev_end
        if protected_series(exchange, symbol, timeframe) and replay_to > dev_end:
            raise JournalError(
                f"rejeu jusqu'au {replay_to:%Y-%m-%d} refusé : {exchange} {symbol} {timeframe} est "
                f"protégé par le protocole v1, dont la réserve finale commence le {dev_end:%Y-%m-%d}"
            )
        start, end, replay = replay_from, replay_to, True
    else:
        # Session normale : seulement les bougies qui s'OUVRENT après la création (aucun regard sur le passé).
        epoch = datetime(1970, 1, 1, tzinfo=UTC)
        start, end, replay = epoch + ((now - epoch) // step + 1) * step, None, False
    row = journal.append(
        "sessions",
        {
            "name": name.strip(),
            "strategy": strategy,
            "params_json": params,
            "params_hash": params_hash(strategy, params),
            "exchange": exchange,
            "symbol": symbol,
            "timeframe": timeframe,
            "mode": mode,
            "start_utc": iso(start),
            "end_utc": iso(end) if end else None,
            "replay": replay,
            "initial_capital": str(initial_capital),
            "costs_json": {k: str(v) for k, v in costs.items()},
            "created_by": actor,
            "created_utc": iso(now),
        },
    )
    return Session.from_row(row)


def get_session(journal: ExecutionJournal, name: str) -> Session:
    r = journal.one("SELECT * FROM sessions WHERE name = ?", (name,))
    if r is None:
        raise JournalError(f"session inconnue : {name!r}")
    return Session.from_row(r)


def list_sessions(journal: ExecutionJournal) -> list[Session]:
    return [Session.from_row(r) for r in journal.query("SELECT * FROM sessions ORDER BY seq")]


def approve(
    journal: ExecutionJournal,
    session: Session,
    *,
    actor: str,
    reason: str,
    now: datetime,
    days: int,
    mode: str = "paper",
) -> dict:
    if mode in ("demo", "live"):
        raise JournalError(f"approbation « {mode} » refusée : hors périmètre (étape A, simulation uniquement)")
    if mode != "paper":
        raise JournalError(f"mode d'approbation inconnu : {mode!r}")
    if session.mode != "paper":
        raise JournalError(f"la session {session.name!r} est en {session.mode} : rien à approuver (aucun ordre)")
    if not actor.strip() or not reason.strip():
        raise JournalError("auteur et motif obligatoires pour une approbation")
    return journal.append(
        "approvals",
        {
            "session_id": session.id,
            "action": "approve",
            "strategy": session.strategy,
            "params_hash": session.params_hash,
            "modes_json": ["paper"],
            "verdict_ref": "simulation (paper)",
            "actor": actor,
            "reason": reason,
            "created_utc": iso(now),
            "expires_utc": iso(now + timedelta(days=days)),
        },
    )


def revoke(journal: ExecutionJournal, session: Session, *, actor: str, reason: str, now: datetime) -> dict:
    return journal.append(
        "approvals",
        {
            "session_id": session.id,
            "action": "revoke",
            "strategy": session.strategy,
            "params_hash": session.params_hash,
            "modes_json": [],
            "verdict_ref": None,
            "actor": actor,
            "reason": reason,
            "created_utc": iso(now),
            "expires_utc": None,
        },
    )


def active_approval(journal: ExecutionJournal, session: Session, mode: str, at: datetime) -> dict | None:
    import json

    last = journal.one("SELECT * FROM approvals WHERE session_id = ? ORDER BY seq DESC LIMIT 1", (session.id,))
    if last is None or last["action"] != "approve":
        return None
    if last["params_hash"] != session.params_hash or mode not in json.loads(last["modes_json"]):
        return None
    if datetime.fromisoformat(last["expires_utc"]) <= at:
        return None
    return last


def kill(
    journal: ExecutionJournal,
    *,
    actor: str,
    reason: str,
    now: datetime,
    session: Session | None = None,
    release: bool = False,
) -> dict:
    if not actor.strip() or not reason.strip():
        raise JournalError("auteur et motif obligatoires")
    return journal.append(
        "kill_switch_events",
        {
            "session_id": session.id if session else None,
            "action": "release" if release else "activate",
            "reason": reason,
            "actor": actor,
            "event_utc": iso(now),
        },
    )


def kill_active(journal: ExecutionJournal, session: Session) -> bool:
    for scope in (None, session.id):  # arrêt global puis arrêt propre à la session
        sql = (
            "SELECT action FROM kill_switch_events WHERE session_id IS NULL ORDER BY seq DESC LIMIT 1"
            if scope is None
            else "SELECT action FROM kill_switch_events WHERE session_id = ? ORDER BY seq DESC LIMIT 1"
        )
        r = journal.one(sql, () if scope is None else (scope,))
        if r and r["action"] == "activate":
            return True
    return False


# --------------------------------------------------------------------------- #
# Passage d'exécution
# --------------------------------------------------------------------------- #


@dataclass
class RunReport:
    session: str
    mode: str
    new_triggers: int = 0
    outcomes: Counter = field(default_factory=Counter)
    new_fills: int = 0
    last_candle: datetime | None = None
    equity: Decimal | None = None
    position: Any = None
    pending: dict | None = None
    result: BacktestResult | None = None


def config_hash(limits) -> str:
    return hashlib.sha256(canonical(limits.model_dump(mode="json")).encode()).hexdigest()


def run_session(
    journal: ExecutionJournal, session: Session, candles: list[Candle], *, now: datetime, limits
) -> RunReport:
    """Traite toutes les bougies clôturées depuis le début de la session (rejeu + nouvelles)."""
    report = RunReport(session.name, session.mode)
    if session.mode not in ALLOWED_MODES:
        raise JournalError(f"mode {session.mode!r} refusé (simulation uniquement)")
    if session.end is not None:
        candles = [c for c in candles if c.ts < session.end]
    k = next((i for i, c in enumerate(candles) if c.ts >= session.start), None)
    if k is None or len(candles) < 2:
        return report  # aucune bougie clôturée depuis le début de la session
    step = tf_delta(session.timeframe)

    processed: dict[str, dict] = {}
    for r in journal.query(
        "SELECT t.candle_open_utc, e.action_json, d.effective FROM triggers t "
        "JOIN rule_evaluations e ON e.trigger_id = t.id JOIN decisions d ON d.trigger_id = t.id "
        "WHERE t.session_id = ?",
        (session.id,),
    ):
        processed[r["candle_open_utc"]] = r
    pending_writes: list = []  # écritures des nouveaux déclencheurs, faites seulement si le rejeu est cohérent
    orders_new: dict[str, str] = {}  # bougie de décision -> identifiant d'ordre (nouveaux)
    called: set[int] = set()
    kind = "replay" if session.replay else "live"
    latest_close = candles[-1].close
    hcfg = config_hash(limits)
    costs = {k2: Decimal(v) for k2, v in session.costs.items()}
    bt_holder: dict[str, Backtester] = {}

    def decide(i: int, ctx, action):
        called.add(i)
        c = candles[i]
        key = iso(c.ts)
        act = action_dict(action)
        act_json = canonical(act)
        if key in processed:
            if processed[key]["action_json"] != act_json:
                raise ExecutionIntegrityError(
                    f"divergence à la bougie {key} : journal {processed[key]['action_json']} ≠ rejeu {act_json} "
                    "(code ou données modifiés depuis ; rien n'a été écrit)"
                )
            return action if processed[key]["effective"] else None
        result = bt_holder["bt"].result
        curve = result.equity_curve
        day_ago = c.ts + step - timedelta(days=1)
        day_start = next((p.equity for p in reversed(curve) if p.time <= day_ago), session.initial_capital)
        approval = active_approval(journal, session, session.mode, now)
        kill_now = kill_active(journal, session) or any(w[0] == "kill" for w in pending_writes)
        gate = evaluate_gate(
            GateInput(
                mode=session.mode,
                trigger_kind=kind,
                action=action,
                close=c.close,
                cash=ctx.cash,
                equity=ctx.equity,
                drawdown_pct=curve[-1].drawdown_pct,
                day_start_equity=day_start,
                orders_today=_orders_last_day(journal, session, c.ts, orders_new, step),
                approval=approval,
                kill_switch_active=kill_now,
                now=now,
                candle_close=c.ts + step,
                latest_close=latest_close,
                taker_fee_pct=costs["taker_fee_pct"],
                limits=limits,
            )
        )
        if curve[-1].drawdown_pct >= limits.max_drawdown_pct and not kill_now and session.mode == "paper":
            pending_writes.append(
                ("kill", key, f"drawdown {curve[-1].drawdown_pct:.2f} % ≥ {limits.max_drawdown_pct} % (automatique)")
            )
        snapshot = {"candle": {"open": str(c.open), "high": str(c.high), "low": str(c.low), "close": str(c.close)}}
        for ikey, series in ctx.history._cache.items():
            snapshot[str(ikey)] = None if series[i] is None else str(series[i])
        position = asdict(ctx.position) if ctx.position else None
        pending_writes.append(
            ("decision", key, c, action, act, gate, ctx.cash, ctx.equity, snapshot, position, approval)
        )
        if gate.effective and isinstance(action, (EnterLong, ExitLong)):
            orders_new[key] = "pending"
        return action if gate.effective else None

    bt = Backtester(
        candles,
        build_strategy(session.strategy, session.params),
        timeframe=session.timeframe,
        initial_capital=session.initial_capital,
        taker_fee_pct=costs["taker_fee_pct"],
        maker_fee_pct=costs["maker_fee_pct"],
        slippage_bps=costs["slippage_bps"],
        quantity_step=costs["quantity_step"],
        min_notional=costs["min_notional"],
        close_at_end=False,
        start_index=k,
        decide=decide,
        decide_on_last=True,
    )
    bt_holder["bt"] = bt
    result = bt.run()  # lève ExecutionIntegrityError en cas de divergence : rien n'est encore écrit

    with journal.atomic():
        order_ids = {
            r["candle_open_utc"]: r["id"]
            for r in journal.query("SELECT id, candle_open_utc FROM orders WHERE session_id = ?", (session.id,))
        }
        written_keys: set[str] = set()
        for w in pending_writes:
            if w[0] == "kill":
                journal.append(
                    "kill_switch_events",
                    {
                        "session_id": session.id,
                        "action": "activate",
                        "reason": w[2],
                        "actor": "système",
                        "event_utc": iso(now),
                    },
                )
                continue
            _, key, c, action, act, gate, cash, equity, snapshot, position, approval = w
            oid = _write_trigger(
                journal,
                session,
                key,
                c,
                step,
                kind,
                now,
                hcfg,
                action,
                act,
                gate,
                cash,
                equity,
                snapshot,
                position,
                approval,
                note="",
            )
            written_keys.add(key)
            report.new_triggers += 1
            report.outcomes[gate.outcome] += 1
            if oid:
                order_ids[key] = oid
        # Bougies sans appel à la stratégie (sortie forcée par la durée maximale) : journalisées aussi.
        for i in range(k, len(candles)):
            key = iso(candles[i].ts)
            if i in called or key in processed or key in written_keys:
                continue
            forced = i in result.forced_exits
            note = "sortie forcée : durée maximale atteinte" if forced else "aucune décision"
            exit_action = ExitLong(tag="max_bars") if forced else None
            gate_outcome = evaluate_gate(
                GateInput(
                    mode=session.mode,
                    trigger_kind=kind,
                    action=exit_action,
                    close=candles[i].close,
                    cash=Decimal(0),
                    equity=Decimal(0),
                    drawdown_pct=Decimal(0),
                    day_start_equity=Decimal(0),
                    orders_today=0,
                    approval=None,
                    kill_switch_active=False,
                    now=now,
                    candle_close=candles[i].ts + step,
                    latest_close=latest_close,
                    taker_fee_pct=costs["taker_fee_pct"],
                    limits=limits,
                )
            )
            oid = _write_trigger(
                journal,
                session,
                key,
                candles[i],
                step,
                kind,
                now,
                hcfg,
                exit_action,
                action_dict(exit_action),
                gate_outcome,
                None,
                None,
                {},
                None,
                None,
                note=note,
            )
            report.new_triggers += 1
            report.outcomes[gate_outcome.outcome if not forced else "forced_exit"] += 1
            if oid:
                order_ids[key] = oid
        report.new_fills = _write_fills(journal, session, candles, result, order_ids)

    report.last_candle = candles[-1].ts
    report.equity = result.final_equity
    report.position = bt._view(len(candles) - 1) if bt.pos is not None else None
    report.pending = action_dict(result.pending_action) or (
        {"type": "exit_long", "tag": "max_bars"} if result.pending_forced_exit else None
    )
    report.result = result
    return report


def _orders_last_day(journal, session, ts: datetime, orders_new: dict, step) -> int:
    lo, hi = iso(ts - timedelta(days=1)), iso(ts)  # décisions des dernières 24 h (temps de la simulation)
    n = journal.one(
        "SELECT count(*) AS n FROM orders WHERE session_id = ? AND candle_open_utc > ? AND candle_open_utc <= ?",
        (session.id, lo, hi),
    )["n"]
    return n + sum(1 for k in orders_new if lo < k <= hi)


def _write_trigger(
    journal,
    session,
    key,
    c,
    step,
    kind,
    now,
    hcfg,
    action,
    act,
    gate,
    cash,
    equity,
    snapshot,
    position,
    approval,
    *,
    note: str,
) -> str | None:
    t = journal.append(
        "triggers",
        {
            "session_id": session.id,
            "kind": kind,
            "candle_open_utc": key,
            "candle_close_utc": iso(c.ts + step),
            "mode": session.mode,
            "processed_utc": iso(now),
            "code_version": __version__,
            "config_hash": hcfg,
        },
    )
    e = journal.append(
        "rule_evaluations",
        {
            "trigger_id": t["id"],
            "strategy": session.strategy,
            "params_hash": session.params_hash,
            "action": action_kind(action),
            "action_json": canonical(act),
            "indicators_json": snapshot,
            "cash": cash,
            "equity": equity,
            "position_json": position,
            "note": note,
        },
    )
    d = journal.append(
        "decisions",
        {
            "trigger_id": t["id"],
            "evaluation_id": e["id"],
            "outcome": "approved" if note.startswith("sortie forcée") and session.mode == "paper" else gate.outcome,
            "effective": bool(gate.effective or (note.startswith("sortie forcée") and session.mode == "paper")),
            "mode": session.mode,
            "checks_json": [asdict(x) for x in gate.checks],
            "reasons_json": gate.reasons,
            "approval_id": approval["id"] if approval else None,
        },
    )
    effective = d["effective"] == 1
    if effective and isinstance(action, (EnterLong, ExitLong)):
        o = journal.append(
            "orders",
            {
                "session_id": session.id,
                "decision_id": d["id"],
                "client_order_id": hashlib.sha256(f"{session.id}|{key}|{canonical(act)}".encode()).hexdigest()[:32],
                "kind": "entry" if isinstance(action, EnterLong) else "exit",
                "side": "buy" if isinstance(action, EnterLong) else "sell",
                "action_json": canonical(act),
                "reference_price": str(c.close),
                "mode": session.mode,
                "created_utc": iso(now),
                "candle_open_utc": key,
            },
        )
        return o["id"]
    return None  # pas d'ordre : aucune action, refus, ou relèvement de stop (appliqué au stop existant)


def _write_fills(journal, session, candles, result: BacktestResult, order_ids: dict[str, str]) -> int:
    existing = {r["fill_key"] for r in journal.query("SELECT fill_key FROM fills WHERE session_id = ?", (session.id,))}
    rejected = {
        r["order_id"]
        for r in journal.query(
            "SELECT order_id FROM order_events WHERE event = 'rejected' AND order_id IN "
            "(SELECT id FROM orders WHERE session_id = ?)",
            (session.id,),
        )
    }
    n = 0
    last_entry: str | None = None
    entries = sorted((k, v) for k, v in order_ids.items())
    for fe in result.fill_events:
        decision_key = iso(candles[fe.index - 1].ts) if fe.index > 0 else None
        if fe.reason in ("entry", "signal", "max_bars"):
            order_id = order_ids.get(decision_key)
        else:  # stop / take-profit : ordre lié à l'entrée en cours
            order_id = None
            for k2, v in entries:
                if k2 < iso(fe.time):
                    row = journal.one("SELECT kind FROM orders WHERE id = ?", (v,))
                    if row and row["kind"] == "entry":
                        order_id = v
        if fe.reason == "entry":
            last_entry = order_id
        key = f"{session.id}|{iso(fe.time)}|{fe.side}|{fe.reason}"
        if key in existing:
            continue
        journal.append(
            "fills",
            {
                "session_id": session.id,
                "order_id": order_id or last_entry,
                "fill_key": key,
                "fill_utc": iso(fe.time),
                "side": fe.side,
                "quantity": fe.quantity,
                "price": fe.price,
                "fee": fe.fee,
                "reason": fe.reason,
            },
        )
        if order_id:
            journal.append(
                "order_events",
                {
                    "order_id": order_id,
                    "event": "filled" if fe.reason in ("entry", "signal", "max_bars") else f"bracket_{fe.reason}",
                    "detail": f"{fe.side} {fe.quantity} @ {fe.price}",
                    "event_utc": iso(fe.time),
                },
            )
        n += 1
    for rej in result.rejections:  # refus au moment de l'exécution (ex. stop devenu invalide après un saut de prix)
        idx = next((i for i, c in enumerate(candles) if c.ts == rej.time), None)
        if idx is None or idx == 0:
            continue
        order_id = order_ids.get(iso(candles[idx - 1].ts))
        if order_id and order_id not in rejected:
            journal.append(
                "order_events",
                {
                    "order_id": order_id,
                    "event": "rejected",
                    "detail": f"{rej.reason} : {rej.detail}",
                    "event_utc": iso(rej.time),
                },
            )
            rejected.add(order_id)
    return n
