"""Commandes ``copybot exec …`` : module d'exécution, SIMULATION UNIQUEMENT (dry_run, paper).

Aucune de ces commandes ne peut passer un ordre réel : ce code ne contient aucun adaptateur de courtier.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

UTC = timezone.utc


def add_exec_parser(sub) -> None:
    p = sub.add_parser("exec", help="module d'exécution SIMULÉ (dry_run, paper) : sessions, contrôles, journal chaîné")
    p.add_argument("--config", default=None, help="fichier TOML (défaut : config/settings.toml)")
    p.add_argument("--journal", default=None, metavar="FICHIER", help="remplace exec.db_path")
    p.add_argument("--db", default=None, metavar="FICHIER", help="base des bougies (remplace data.db_path)")
    es = p.add_subparsers(dest="exec_command", required=True, metavar="SOUS-COMMANDE")

    c = es.add_parser("create", help="crée une session (dry_run par défaut)")
    c.add_argument("--name", required=True)
    c.add_argument("--strategy", required=True)
    c.add_argument("--param", action="append", default=None, metavar="NOM=VALEUR")
    c.add_argument("--mode", default=None, help="dry_run (défaut) ou paper ; tout autre mode est refusé")
    c.add_argument("--exchange", default=None)
    c.add_argument("--symbol", default=None)
    c.add_argument("--timeframe", default=None)
    c.add_argument("--capital", default=None, help="capital fictif (défaut : backtest.initial_capital)")
    c.add_argument("--by", required=True, help="auteur (journalisé)")
    c.add_argument("--replay-from", default=None, metavar="DATE", help="rejeu historique : début (UTC)")
    c.add_argument("--replay-to", default=None, metavar="DATE", help="rejeu historique : fin exclue (UTC)")
    c.set_defaults(exec_func=_create)

    a = es.add_parser("approve", help="approuve une session paper (simulation) ; demo/live : refusé")
    a.add_argument("--name", required=True)
    a.add_argument("--by", required=True)
    a.add_argument("--reason", required=True)
    a.add_argument("--mode", default="paper")
    a.set_defaults(exec_func=_approve)

    r = es.add_parser("revoke", help="révoque l'approbation d'une session")
    r.add_argument("--name", required=True)
    r.add_argument("--by", required=True)
    r.add_argument("--reason", required=True)
    r.set_defaults(exec_func=_revoke)

    u = es.add_parser("run", help="traite les bougies clôturées (une passe) pour une ou toutes les sessions")
    u.add_argument("--name", default=None, help="une seule session (défaut : toutes)")
    u.set_defaults(exec_func=_run)

    s = es.add_parser("status", help="état des sessions : mode, approbation, arrêt d'urgence, dernière décision")
    s.set_defaults(exec_func=_status)

    g = es.add_parser("log", help="derniers déclencheurs avec action, décision et raisons")
    g.add_argument("--name", default=None)
    g.add_argument("--limit", type=int, default=20)
    g.add_argument("--json", action="store_true")
    g.set_defaults(exec_func=_log)

    for name, release in (("kill", False), ("release", True)):
        k = es.add_parser(
            name, help="arrêt d'urgence : bloque les entrées" if not release else "lève l'arrêt d'urgence"
        )
        k.add_argument("--name", default=None, help="une session (défaut : arrêt global)")
        k.add_argument("--by", required=True)
        k.add_argument("--reason", required=True)
        k.set_defaults(exec_func=_kill, release=release)

    v = es.add_parser("verify", help="vérifie la chaîne d'empreintes et l'ajout seul du journal")
    v.set_defaults(exec_func=_verify)


def run_exec(args: argparse.Namespace) -> int:
    from copybot.execution.journal import JournalError

    try:
        return args.exec_func(args)
    except (JournalError, ValueError) as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return 1


# --------------------------------------------------------------------------- #


def _ctx(args, *, read_only: bool = False):
    from copybot.config import load_settings
    from copybot.execution.journal import ExecutionJournal

    settings = load_settings(args.config)
    path = Path(args.journal) if args.journal else settings.exec.db_path
    return settings, ExecutionJournal(path, read_only=read_only)


def _date(text: str | None) -> datetime | None:
    if not text:
        return None
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError(f"date sans fuseau horaire : {text!r} (ajoutez Z pour UTC)")
    return t


def _create(args) -> int:
    from decimal import Decimal

    from copybot.backtest.strategy import parse_params
    from copybot.execution.runner import create_session

    settings, j = _ctx(args)
    b = settings.backtest
    with j:
        s = create_session(
            j,
            name=args.name,
            strategy=args.strategy,
            params=parse_params(args.param),
            exchange=args.exchange or b.exchange,
            symbol=(args.symbol or b.symbol).upper(),
            timeframe=args.timeframe or b.timeframe,
            mode=args.mode or settings.exec.default_mode,
            initial_capital=Decimal(args.capital) if args.capital else b.initial_capital,
            costs={
                "taker_fee_pct": b.taker_fee_pct,
                "maker_fee_pct": b.maker_fee_pct,
                "slippage_bps": b.slippage_bps,
                "quantity_step": b.quantity_step,
                "min_notional": b.min_notional,
            },
            actor=args.by,
            now=datetime.now(UTC),
            replay_from=_date(args.replay_from),
            replay_to=_date(args.replay_to),
        )
    kind = "rejeu" if s.replay else "à partir de la prochaine bougie"
    print(
        f"Session {s.name!r} créée : {s.strategy} {s.params or ''} sur {s.exchange} {s.symbol} {s.timeframe}, "
        f"mode {s.mode} (SIMULATION), {kind} ({s.start:%Y-%m-%d %H:%M} UTC)."
    )
    if s.mode == "paper":
        print("Aucune entrée ne sera simulée sans approbation : copybot exec approve --name ... --by ... --reason ...")
    return 0


def _approve(args) -> int:
    from copybot.execution.runner import approve, get_session

    settings, j = _ctx(args)
    with j:
        a = approve(
            j,
            get_session(j, args.name),
            actor=args.by,
            reason=args.reason,
            now=datetime.now(UTC),
            days=settings.exec.approval_days,
            mode=args.mode,
        )
    print(f"Session {args.name!r} approuvée pour le mode paper (simulation) jusqu'au {a['expires_utc'][:10]}.")
    return 0


def _revoke(args) -> int:
    from copybot.execution.runner import get_session, revoke

    _, j = _ctx(args)
    with j:
        revoke(j, get_session(j, args.name), actor=args.by, reason=args.reason, now=datetime.now(UTC))
    print(f"Approbation de {args.name!r} révoquée : plus aucune entrée (les sorties restent possibles).")
    return 0


def _kill(args) -> int:
    from copybot.execution.runner import get_session, kill

    _, j = _ctx(args)
    with j:
        session = get_session(j, args.name) if args.name else None
        kill(j, actor=args.by, reason=args.reason, now=datetime.now(UTC), session=session, release=args.release)
    scope = f"la session {args.name!r}" if args.name else "toutes les sessions"
    print(f"Arrêt d'urgence {'levé' if args.release else 'ACTIVÉ'} pour {scope}.")
    return 0


def _load_candles(settings, db_arg, session):
    from copybot.backtest.report import load_candles
    from copybot.data.store import CandleStore

    db = Path(db_arg) if db_arg else settings.data.db_path
    if not db.is_file():
        raise ValueError(f"base des bougies introuvable {db} : copybot data fetch")
    with CandleStore(db, read_only=True) as store:
        return load_candles(store, session.exchange, session.symbol, session.timeframe)


def _run(args) -> int:
    from copybot.execution.runner import get_session, list_sessions, run_session

    settings, j = _ctx(args)
    now = datetime.now(UTC)
    code = 0
    with j:
        sessions = [get_session(j, args.name)] if args.name else list_sessions(j)
        if not sessions:
            print("Aucune session. Créez-en une : copybot exec create --name ... --strategy ... --by ...")
            return 0
        for s in sessions:
            try:
                rep = run_session(j, s, _load_candles(settings, args.db, s), now=now, limits=settings.exec)
            except Exception as exc:  # une session en erreur n'empêche pas les autres ; code 1 au final
                print(f"ERREUR : session {s.name!r} : {exc}", file=sys.stderr)
                code = 1
                continue
            outcomes = ", ".join(f"{k} {v}" for k, v in sorted(rep.outcomes.items())) or "rien de nouveau"
            pos = (
                f"position {rep.position.quantity} @ {rep.position.entry_price}" if rep.position else "aucune position"
            )
            last = f"{rep.last_candle:%Y-%m-%d}" if rep.last_candle else "aucune bougie depuis le début"
            print(
                f"{s.name} [{s.mode}] : {rep.new_triggers} nouveau(x) déclencheur(s) ({outcomes}), "
                f"{rep.new_fills} exécution(s) simulée(s) ; dernière bougie {last} ; {pos}"
                + (f" ; capital {rep.equity:.2f}" if rep.equity is not None else "")
                + (f" ; en attente : {rep.pending['type']}" if rep.pending else "")
            )
    return code


def _status(args) -> int:
    from copybot.execution.runner import active_approval, kill_active, list_sessions

    _, j = _ctx(args)
    now = datetime.now(UTC)
    with j:
        sessions = list_sessions(j)
        if not sessions:
            print("Aucune session.")
            return 0
        print(f"Journal : {j.path} ({j.journal_mode}), {j.count('journal')} écritures")
        for s in sessions:
            appr = active_approval(j, s, "paper", now) if s.mode == "paper" else None
            last = j.one(
                "SELECT t.candle_open_utc, d.outcome FROM triggers t JOIN decisions d ON d.trigger_id = t.id "
                "WHERE t.session_id = ? ORDER BY t.seq DESC LIMIT 1",
                (s.id,),
            )
            n = j.one("SELECT count(*) AS n FROM triggers WHERE session_id = ?", (s.id,))["n"]
            fills = j.one("SELECT count(*) AS n FROM fills WHERE session_id = ?", (s.id,))["n"]
            approval = (
                ("approuvée jusqu'au " + appr["expires_utc"][:10])
                if appr
                else ("sans objet (dry_run)" if s.mode == "dry_run" else "NON approuvée (entrées refusées)")
            )
            print(
                f"  {s.name} : {s.strategy} {s.params or ''} {s.exchange} {s.symbol} {s.timeframe}, mode {s.mode}, "
                f"{approval}, arrêt d'urgence {'ACTIF' if kill_active(j, s) else 'inactif'}, {n} déclencheur(s), "
                f"{fills} exécution(s) simulée(s)"
                + (f", dernière bougie {last['candle_open_utc'][:10]} → {last['outcome']}" if last else "")
            )
    return 0


def _log(args) -> int:
    from copybot.execution.runner import get_session

    _, j = _ctx(args)
    with j:
        where, params = "", ()
        if args.name:
            where, params = "WHERE t.session_id = ?", (get_session(j, args.name).id,)
        rows = j.query(
            "SELECT s.name AS session, t.candle_open_utc, t.kind, e.action, e.note, d.outcome, d.effective, "
            "d.reasons_json, d.checks_json FROM triggers t JOIN sessions s ON s.id = t.session_id "
            "JOIN rule_evaluations e ON e.trigger_id = t.id JOIN decisions d ON d.trigger_id = t.id "
            f"{where} ORDER BY t.seq DESC LIMIT ?",
            (*params, args.limit),
        )
    if args.json:
        for r in reversed(rows):
            print(
                json.dumps(
                    {**r, "reasons_json": json.loads(r["reasons_json"]), "checks_json": json.loads(r["checks_json"])},
                    ensure_ascii=False,
                )
            )
        return 0
    for r in reversed(rows):
        reasons = ", ".join(json.loads(r["reasons_json"]))
        print(
            f"{r['candle_open_utc'][:10]} {r['session']:<14} {r['action']:<11} → {r['outcome']:<9}"
            f"{' (appliquée)' if r['effective'] else ''}{' : ' + reasons if reasons else ''}"
            f"{' — ' + r['note'] if r['note'] else ''}"
        )
    return 0


def _verify(args) -> int:
    _, j = _ctx(args, read_only=True)
    with j:
        v = j.verify()
    print(f"{'OK' if v.ok else 'ÉCHEC'} : {v.detail} ; empreinte de tête {v.head[:16]}…")
    return 0 if v.ok else 1
