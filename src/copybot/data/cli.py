"""Sous-commandes ``copybot data …`` (phase 1).

Option ``--json`` (fetch, check) : une ligne JSON par événement sur la sortie standard, sans
texte humain. C'est le format recommandé pour les journaux (systemd/journald, cron).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from copybot.config import load_settings


def add_data_parser(sub) -> None:
    p = sub.add_parser("data", help="collecte et contrôle des vraies données crypto (phase 1)")
    p.add_argument("--config", default=None, help="fichier TOML (défaut : config/settings.toml)")
    p.add_argument("--db", default=None, metavar="FICHIER", help="remplace data.db_path")
    dsub = p.add_subparsers(dest="data_command", required=True)

    f = dsub.add_parser("fetch", help="télécharge l'historique puis les nouvelles bougies clôturées")
    f.add_argument("--exchange", default=None, help="remplace data.exchange (identifiant ccxt)")
    f.add_argument("--symbols", default=None, metavar="LISTE", help="ex. BTC/USDT,ETH/USDT")
    f.add_argument("--timeframes", default=None, metavar="LISTE", help="ex. 1h,4h,1d")
    f.add_argument("--since", default=None, metavar="DATE", help="début si la série est vide (ISO, UTC)")
    f.add_argument("--json", action="store_true", help="journal structuré : une ligne JSON par série")
    f.set_defaults(data_func=_fetch)

    s = dsub.add_parser("status", help="couverture de la base : séries, périodes, complétude")
    s.set_defaults(data_func=_status)

    c = dsub.add_parser("check", help="contrôles de qualité (doublons, trous, aberrations…)")
    c.add_argument("--details", type=int, default=10, metavar="N", help="problèmes détaillés par série")
    c.add_argument("--json", action="store_true", help="journal structuré : une ligne JSON par série")
    c.set_defaults(data_func=_check)

    k = dsub.add_parser("compare", help="cohérence des rendements entre deux plateformes (protocole v2)")
    k.add_argument("--exchange-a", required=True, help="ex. binance")
    k.add_argument("--exchange-b", required=True, help="ex. bybit")
    k.add_argument("--symbols", required=True, metavar="LISTE", help="ex. BTC/USDT,ETH/USDT")
    k.add_argument("--timeframe", default="1d")
    k.add_argument("--start", default=None, metavar="DATE", help="début (ISO, UTC)")
    k.add_argument("--end", default=None, metavar="DATE", help="fin exclue (ISO, UTC)")
    k.set_defaults(data_func=_compare)

    e = dsub.add_parser("export", help="exporte chaque série en Parquet")
    e.add_argument("--out", default=None, metavar="DOSSIER", help="défaut : data/parquet à côté de la base")
    e.set_defaults(data_func=_export)


def run_data(args: argparse.Namespace) -> int:
    from copybot.data.exchange import DataSourceError

    try:
        return args.data_func(args)
    except (DataSourceError, ValueError) as exc:  # ValueError : paire, date ou paramètre invalide
        print(f"ERREUR : {_one_line(exc)}", file=sys.stderr)
        return 1


def _one_line(exc: Exception) -> str:
    """Message d'erreur lisible sur une ligne (les erreurs pydantic sont résumées)."""
    errors = getattr(exc, "errors", None)
    if callable(errors):
        try:
            return " ; ".join(f"{'.'.join(map(str, e['loc']))} : {e['msg'].removeprefix('Value error, ')}"
                              for e in errors())
        except (TypeError, KeyError):
            pass
    return " ".join(x.strip() for x in str(exc).splitlines() if x.strip())


def _emit(event: str, **fields) -> None:
    """Une ligne JSON (journal structuré)."""
    record = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **fields}
    print(json.dumps(record, ensure_ascii=False, default=str), flush=True)


# --------------------------------------------------------------------------- #


def _settings_and_db(args):
    settings = load_settings(args.config)
    db = Path(args.db) if args.db else settings.data.db_path
    return settings, db


def _split(text: str | None) -> list[str] | None:
    return [x.strip() for x in text.split(",") if x.strip()] if text else None


def _fmt(t) -> str:
    return "—" if t is None else t.strftime("%Y-%m-%d %H:%M")


def _make_client(exchange: str, max_retries: int):
    from copybot.data.exchange import CcxtClient

    return CcxtClient(exchange, max_retries=max_retries)


def _fetch(args: argparse.Namespace) -> int:
    from copybot.config import DataConfig
    from copybot.data.ingest import check_availability, ingest_all
    from copybot.data.store import CandleStore

    settings, db = _settings_and_db(args)
    d = settings.data
    overrides = {k: v for k, v in {
        "exchange": args.exchange, "symbols": _split(args.symbols), "timeframes": _split(args.timeframes),
        "history_start": args.since,
    }.items() if v is not None}
    if overrides:
        d = DataConfig.model_validate({**d.model_dump(), **overrides})

    client = _make_client(d.exchange, d.max_retries)
    problems = check_availability(client, d.symbols, d.timeframes)
    if problems:
        for p in problems:
            print(f"ERREUR : {p}", file=sys.stderr)
        return 1

    if not args.json:
        print(f"Collecte {d.exchange} — {', '.join(d.symbols)} — {', '.join(d.timeframes)} "
              f"(depuis {_fmt(d.history_start)} UTC si série vide) → {db}")
    interactive = sys.stdout.isatty() and not args.json  # progression : vrai terminal seulement
    with CandleStore(db) as store:
        def progress(r):
            print(f"  … {r.label} : {r.inserted + r.updated} bougies, jusqu'au {_fmt(r.last)}", end="\r", flush=True)

        results = ingest_all(client, store, d.symbols, d.timeframes, history_start=d.history_start,
                             page_limit=d.page_limit, progress=progress if interactive else None)
    if interactive:
        print(" " * 100, end="\r")
    if args.json:
        for r in results:
            _emit("ingest", exchange=r.exchange, symbol=r.symbol, timeframe=r.timeframe, requests=r.requests,
                  inserted=r.inserted, updated=r.updated, rejected=r.rejected, skipped_open=r.skipped_open,
                  first=r.first, last=r.last, up_to_date=r.up_to_date, rejection_reasons=r.rejection_reasons)
        return 0
    print(f"  {'série':<28}{'requêtes':>9}{'nouvelles':>11}{'mises à jour':>14}{'rejetées':>10}  période")
    for r in results:
        period = "déjà à jour" if r.up_to_date else f"{_fmt(r.first)} → {_fmt(r.last)}"
        print(f"  {r.label:<28}{r.requests:>9}{r.inserted:>11}{r.updated:>14}{r.rejected:>10}  {period}")
        for reason, n in r.rejection_reasons.items():
            print(f"      rejet : {reason} ({n})")
    print("Bougies en cours ignorées : elles seront enregistrées une fois clôturées.")
    print("Contrôle de qualité : copybot data check")
    return 0


def _open_read(db: Path):
    from copybot.data.store import CandleStore

    if not db.is_file():
        print(f"ERREUR : base introuvable {db}. Lancez d'abord : copybot data fetch", file=sys.stderr)
        return None
    return CandleStore(db, read_only=True)


def _status(args: argparse.Namespace) -> int:
    from copybot.data.quality import check_series

    settings, db = _settings_and_db(args)
    store = _open_read(db)
    if store is None:
        return 1
    with store:
        cov = store.coverage()
        if cov.empty:
            print("Base vide.")
            return 0
        print(f"Base : {db}")
        print(f"  {'série':<28}{'bougies':>9}  {'première (UTC)':<17} {'dernière (UTC)':<17} {'complétude':>10}")
        for row in cov.itertuples():
            rep = check_series(store.load(row.exchange, row.symbol, row.timeframe), row.timeframe)
            label = f"{row.exchange} {row.symbol} {row.timeframe}"
            print(f"  {label:<28}{row.candles:>9}  {_fmt(rep.first):<17} {_fmt(rep.last):<17} "
                  f"{rep.completeness_pct:>9.2f} %")
    return 0


def _check(args: argparse.Namespace) -> int:
    from copybot.data.quality import check_series

    settings, db = _settings_and_db(args)
    d = settings.data
    store = _open_read(db)
    if store is None:
        return 1
    errors = 0
    with store:
        series = store.series()
        if not series:
            if args.json:
                _emit("quality_summary", series=0, errors=0)
            else:
                print("Base vide.")
            return 0
        for exchange, symbol, tf in series:
            rep = check_series(store.load(exchange, symbol, tf), tf, robust_z=float(d.outlier_robust_z),
                               min_move_pct=float(d.outlier_min_move_pct), stale_min=d.stale_min_candles)
            errors += not rep.ok
            if args.json:
                _emit("quality", exchange=exchange, symbol=symbol, timeframe=tf, candles=rep.candles,
                      first=rep.first, last=rep.last, completeness_pct=round(rep.completeness_pct, 4), ok=rep.ok,
                      counts=rep.counts, issues=[{"kind": i.kind, "severity": i.severity, "start": i.start,
                                                  "end": i.end, "detail": i.detail} for i in rep.issues[: args.details]])
                continue
            status = "OK" if rep.ok else "ERREURS"
            counts = ", ".join(f"{k} {v}" for k, v in rep.counts.items()) or "aucun problème"
            print(f"{exchange} {symbol} {tf} — {rep.candles} bougies, complétude {rep.completeness_pct:.2f} % "
                  f"— {status} ({counts})")
            for issue in rep.issues[: args.details]:
                when = _fmt(issue.start) if issue.start == issue.end else f"{_fmt(issue.start)} → {_fmt(issue.end)}"
                print(f"    [{issue.severity}] {issue.kind:<12} {when}  {issue.detail}")
            if len(rep.issues) > args.details:
                print(f"    … {len(rep.issues) - args.details} autre(s) (--details N pour en voir plus)")
        rejected = store.rejected()
        if args.json:
            _emit("quality_summary", series=len(series), errors=errors, rejected_logged=len(rejected),
                  integrity=store.integrity())
            return 1 if errors else 0
        if not rejected.empty:
            print(f"Bougies rejetées à l'ingestion (journal) : {len(rejected)}")
    print("Erreurs = bougies impossibles (ne devraient jamais être en base). "
          "Avertissements = trous, variations extrêmes, volume nul, prix figés : à examiner, pas à supprimer.")
    return 1 if errors else 0


def _export(args: argparse.Namespace) -> int:
    settings, db = _settings_and_db(args)
    store = _open_read(db)
    if store is None:
        return 1
    out = Path(args.out) if args.out else db.parent / "parquet"
    with store:
        files = store.export_parquet(out)
    for f in files:
        print(f"  {f}")
    print(f"{len(files)} fichier(s) Parquet écrit(s) dans {out.resolve()} ({datetime.now():%H:%M:%S}).")
    return 0


def _compare(args: argparse.Namespace) -> int:
    from copybot.data.consistency import V2_MAX_MEDIAN_DIFF_BPS, V2_MIN_CORRELATION, compare_series

    def date(text):
        if not text:
            return None
        t = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if t.tzinfo is None:
            raise ValueError(f"date sans fuseau horaire : {text!r} (ajoutez Z pour UTC)")
        return t

    _, db = _settings_and_db(args)
    start, end = date(args.start), date(args.end)
    store = _open_read(db)
    if store is None:
        return 1
    failed = 0
    print(f"Cohérence {args.exchange_a} / {args.exchange_b} ({args.timeframe}) — seuils : corrélation ≥ "
          f"{V2_MIN_CORRELATION}, écart médian < {V2_MAX_MEDIAN_DIFF_BPS:g} pb")
    with store:
        for sym in _split(args.symbols) or []:
            a = store.load(args.exchange_a, sym, args.timeframe)
            b = store.load(args.exchange_b, sym, args.timeframe)
            if a.empty or b.empty:
                print(f"  {sym:<10} ÉCHEC : série absente sur {args.exchange_a if a.empty else args.exchange_b}")
                failed += 1
                continue
            r = compare_series(a, b, sym, start=start, end=end)
            failed += not r.passed
            if r.correlation is None:
                print(f"  {sym:<10} ÉCHEC : pas assez de jours communs ({r.days})")
                continue
            print(f"  {sym:<10} {'OK   ' if r.passed else 'ÉCHEC'} {r.days} rendements communs "
                  f"({r.first:%Y-%m-%d} → {r.last:%Y-%m-%d}) : corrélation {r.correlation:.5f}, "
                  f"écart médian {r.median_abs_diff_bps:.2f} pb, écart moyen des clôtures {r.mean_close_gap_pct:.3f} %")
    return 1 if failed else 0
