"""Commande ``copybot paper`` : suivi sur l'avenir avec de l'argent FICTIF. AUCUN ordre réel, aucune clé."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from copybot.forward import challenger as ch
from copybot.forward import tracker as tr

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DIR = PROJECT_ROOT / "data" / "forward"
APP_DIR = PROJECT_ROOT / "app"  # interface de l'app téléphone (fichiers statiques)
DEFAULT_APP_OUT = PROJECT_ROOT / "outputs" / "app"


def _err(msg: str) -> int:
    print(f"ERREUR : {msg}", file=sys.stderr)
    return 1


def add_paper_parser(sub) -> None:
    p = sub.add_parser("paper", help="suivi sur l'avenir avec de l'argent FICTIF (aucun ordre réel)")
    psub = p.add_subparsers(dest="paper_command", required=True, metavar="ACTION")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dir", default=None, metavar="DOSSIER", help="dossier du suivi (défaut : data/forward)")
    i = psub.add_parser("init", parents=[common], help="démarre un suivi (début : demain, jamais écrasé)")
    i.add_argument("--capital", default="100", help="capital fictif en USDT (défaut : 100)")
    i.add_argument("--strategy", default=tr.DEFAULT_STRATEGY, help=f"stratégie figée (défaut : {tr.DEFAULT_STRATEGY})")
    i.add_argument(
        "--challenger",
        action="store_true",
        help=f"démarre le challenger horaire NON VALIDÉ ({ch.DEFAULT_CHALLENGER}) dans DOSSIER/challenger",
    )
    for name, text in (
        ("update", "rejoue les nouveaux jours et les inscrit au journal"),
        ("status", "affiche l'état"),
        ("export", "prépare l'app téléphone (status.json + interface) dans un dossier"),
        ("review", "revue du carnet de bord : problèmes, pistes, règles de promotion (ne change rien)"),
    ):
        q = psub.add_parser(name, parents=[common], help=text)
        q.add_argument("--config", default=None, help="fichier TOML (défaut : config/settings.toml)")
        q.add_argument("--db", default=None, metavar="FICHIER", help="remplace data.db_path")
        if name == "export":
            q.add_argument("--out", default=None, metavar="DOSSIER", help="dossier de sortie (défaut : outputs/app)")
    a = psub.add_parser(
        "alerts",
        parents=[common],
        help="alertes téléphone (ntfy) sur les nouveautés de status.json ; n'envoie rien sans --send",
    )
    a.add_argument("--status", required=True, metavar="FICHIER", help="status.json produit par « paper export »")
    a.add_argument("--send", action="store_true", help="envoie vraiment (sujet dans la variable NTFY_TOPIC)")
    a.add_argument("--app-url", default=None, metavar="URL", help="adresse de l'app ouverte en touchant l'alerte")
    p.set_defaults(func=run_paper)


def _load(args, cfg: tr.ForwardConfig):
    from copybot.backtest.report import load_candles
    from copybot.config import load_settings
    from copybot.data.store import CandleStore

    settings = load_settings(args.config)
    db = Path(args.db) if args.db else settings.data.db_path
    if not db.is_file():
        raise tr.ForwardError(f"base introuvable {db} : lancez « copybot data fetch »")
    with CandleStore(db, read_only=True) as store:
        return {s: load_candles(store, cfg.exchange, s, "1d") for s in cfg.symbols}


def _load_hourly(args, cfg: ch.ChallengerConfig):
    from copybot.backtest.report import load_candles
    from copybot.config import load_settings
    from copybot.data.store import CandleStore

    settings = load_settings(args.config)
    db = Path(args.db) if args.db else settings.data.db_path
    with CandleStore(db, read_only=True) as store:
        hourly = {s: load_candles(store, cfg.exchange, s, "1h", start=cfg.history_dt) for s in cfg.symbols}
        daily = {s: load_candles(store, cfg.exchange, s, "1d") for s in cfg.symbols}
    return hourly, daily


def _challenger(args, paths: tr.Paths, now: datetime, *, write: bool):
    cpaths = ch.Paths(paths.root / "challenger")
    cfg = ch.load_config(cpaths)
    if cfg is None:
        return None
    hourly, daily = _load_hourly(args, cfg)
    if write:
        snap, added = ch.update(cpaths, hourly, daily, now=now)
        print(f"Challenger (NON VALIDÉ) : {added} nouveau(x) jour(s) inscrit(s).")
    else:
        snap = ch.compute(cfg, hourly, daily)
    snap.hourly = hourly  # pour le carnet de bord (raisons et ventes au marché)
    s = ch.summary(snap)
    q = Decimal("0.01")
    if s["started"]:
        print(
            f"Challenger {cfg.strategy} : {s['value'].quantize(q)} USDT ({s['return_pct'].quantize(q)} %), "
            f"pire chute {s['max_drawdown_pct'].quantize(q)} %, {s['orders']} ordres fictifs"
        )
    else:
        print(f"Challenger {cfg.strategy} : pas encore commencé (début {cfg.start}).")
    return snap


def _carnets(main_carnet, csnap, candles, now: datetime) -> tuple[dict, str]:
    """Bloc « carnet » de status.json (carnets des deux bots + évolution) et texte de la revue."""
    from copybot.forward import carnet as cn
    from copybot.forward import evolution as ev
    from copybot.forward.export import challenger_carnet

    out: dict = {"main": cn.to_json(main_carnet)}
    carnets = {"Bot principal": main_carnet}
    chal = None
    market = None
    if csnap is not None:
        c = challenger_carnet(csnap, getattr(csnap, "hourly", {}), candles, now=now)
        out["challenger"] = cn.to_json(c)
        carnets["Challenger"] = c
        chal = ev.Bot("Challenger", c.capital, c.days, c)
        if c.days:
            market = cn.market_values(candles, list(csnap.config.symbols), [d for d, _ in c.days], c.capital) or None
    main = ev.Bot("Bot principal", main_carnet.capital, main_carnet.days, main_carnet)
    status = ev.status(main, chal, market, now.date())
    out["evolution"] = status
    return out, ev.render_review(status, carnets, now.date())


def _print(snap: tr.Snapshot) -> None:
    s = tr.summary(snap)
    print(f"Stratégie figée : {snap.config.strategy} — argent FICTIF, aucun ordre réel")
    print(f"Début du suivi : {snap.config.start} ; capital fictif : {snap.config.capital} USDT")
    for w in snap.warnings:
        print(f"ATTENTION : {w}")
    if not s["started"]:
        print("Pas encore commencé : il faut au moins 2 clôtures après la date de début.")
        return
    q = Decimal("0.01")
    print(
        f"Après {s['days']} jours ({s['first']} → {s['last']}) : bot {s['value'].quantize(q)} USDT "
        f"({s['return_pct'].quantize(q)} %, pire chute {s['max_drawdown_pct'].quantize(q)} %) ; "
        f"acheter et garder {s['basket_value'].quantize(q)} USDT ({s['basket_return_pct'].quantize(q)} %)"
    )


def _alerts(args, paths: tr.Paths, now: datetime) -> int:
    import os

    from copybot.forward import alertes as al

    status = Path(args.status)
    if not status.is_file():
        return _err(f"status.json introuvable : {status}")
    if args.app_url and not args.app_url.startswith("https://"):
        return _err("--app-url doit commencer par https://")
    try:
        msgs, sent = al.run(status, paths.root / al.MEMORY_FILE, now=now, do_send=args.send, click=args.app_url)
    except (OSError, ValueError) as exc:  # réseau ou sujet invalide : le suivi, lui, est déjà à jour
        return _err(f"alertes non envoyées : {exc}")
    for m in msgs:
        print(f"- {m.title} : {m.body}")
    if not msgs:
        print("Rien d'important aujourd'hui : aucune alerte.")
    if not args.send:
        print("(essai : rien n'est envoyé ; ajoutez --send)")
    elif not os.environ.get("NTFY_TOPIC", "").strip():
        print("Notifications désactivées (pas de NTFY_TOPIC) : rien n'est envoyé, les nouveautés sont notées.")
    else:
        print(f"{sent} alerte(s) envoyée(s).")
    return 0


def run_paper(args: argparse.Namespace) -> int:
    paths = tr.Paths(Path(args.dir) if args.dir else DEFAULT_DIR)
    now = datetime.now(timezone.utc)
    try:
        if args.paper_command == "init":
            try:
                capital = Decimal(args.capital)
            except InvalidOperation:
                return _err(f"capital invalide : {args.capital!r}")
            if args.challenger:
                c = ch.init(ch.Paths(paths.root / "challenger"), now=now, capital=capital)
                print(f"Challenger FICTIF NON VALIDÉ créé : {c.strategy}, {c.capital} USDT, début le {c.start}.")
                print("Il faut aussi les bougies d'une heure : copybot data fetch --timeframes 1d,1h")
                return 0
            cfg = tr.init(paths, now=now, strategy=args.strategy, capital=capital)
            print(f"Suivi FICTIF créé dans {paths.root} : {cfg.strategy}, {cfg.capital} USDT, début le {cfg.start}.")
            print("Chaque jour : copybot data fetch, puis copybot paper update (ou la tâche planifiée).")
            return 0
        if args.paper_command == "alerts":
            return _alerts(args, paths, now)
        cfg = tr.load_config(paths)
        candles = _load(args, cfg)
        if args.paper_command == "export":
            import shutil

            from copybot.forward.export import build_status_and_carnet, write_status

            out = Path(args.out) if args.out else DEFAULT_APP_OUT
            status, main_carnet = build_status_and_carnet(paths, candles, now=now)
            csnap = _challenger(args, paths, now, write=False)
            if csnap is not None:
                from copybot.forward.export import challenger_status

                status["challenger"] = challenger_status(csnap, candles)
            status["carnet"] = _carnets(main_carnet, csnap, candles, now)[0]
            shutil.copytree(APP_DIR, out, dirs_exist_ok=True)  # interface d'abord, données ensuite
            write_status(status, out)
            print(f"App prête dans {out} (status.json du {status['generated_utc']}).")
            return 0
        if args.paper_command == "review":
            from copybot.forward.export import build_status_and_carnet

            _, main_carnet = build_status_and_carnet(paths, candles, now=now)
            csnap = _challenger(args, paths, now, write=False)
            _, text = _carnets(main_carnet, csnap, candles, now)
            out = paths.root / "revues" / f"{now.date().isoformat()}.md"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            print(text)
            print(f"Revue écrite dans {out}")
            return 0
        if args.paper_command == "update":
            snap, added = tr.update(paths, candles, now=now)
            print(f"{added} nouveau(x) jour(s) inscrit(s) au journal. Rapport : {paths.report}")
        else:
            snap = tr.compute(cfg, candles, now=now)
        _print(snap)
        _challenger(args, paths, now, write=args.paper_command == "update")
        return 0
    except tr.ForwardError as exc:
        return _err(str(exc))
