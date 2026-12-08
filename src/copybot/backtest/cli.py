"""Commandes ``copybot backtest`` et ``copybot walkforward`` (phase 2)."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path


def _common(p) -> None:
    p.add_argument("--config", default=None, help="fichier TOML (défaut : config/settings.toml)")
    p.add_argument("--db", default=None, metavar="FICHIER", help="remplace data.db_path")
    p.add_argument("--strategy", default="buy_and_hold", help="buy_and_hold ou sma_cross (défaut : buy_and_hold)")
    p.add_argument(
        "--param",
        action="append",
        default=None,
        metavar="NOM=VALEUR",
        help="paramètre de stratégie, répétable (ex. --param fast=20 --param trailing_stop_pct=10)",
    )
    p.add_argument("--exchange", default=None, help="remplace backtest.exchange")
    p.add_argument("--symbol", default=None, help="remplace backtest.symbol")
    p.add_argument("--timeframe", default=None, help="remplace backtest.timeframe")
    p.add_argument("--start", default=None, metavar="DATE", help="première bougie (ISO, UTC)")
    p.add_argument("--end", default=None, metavar="DATE", help="dernière bougie (ISO, UTC)")
    p.add_argument("--fee-pct", default=None, help="remplace les frais taker ET maker (en %%)")
    p.add_argument("--slippage-bps", default=None, help="remplace backtest.slippage_bps")
    p.add_argument("--name", default=None, help="nom du dossier de résultats")
    p.add_argument("--no-export", action="store_true", help="n'écrit aucun fichier")


def add_backtest_parser(sub) -> None:
    p = sub.add_parser("backtest", help="backtest d'une stratégie sur les vraies bougies de la base (phase 2)")
    _common(p)
    p.add_argument(
        "--periods",
        default=None,
        metavar="DÉCOUPAGE",
        help="compare la stratégie et le buy & hold par période : year, half, quarter ou un nombre de parts",
    )
    p.set_defaults(func=run_backtest_cli)

    w = sub.add_parser(
        "walkforward", help="validation en fenêtres glissantes (paramètres choisis hors période de test)"
    )
    _common(w)
    w.add_argument(
        "--grid",
        action="append",
        default=None,
        metavar="NOM=V1,V2",
        help="valeurs à essayer, répétable (ex. --grid fast=10,20 --grid slow=50,100)",
    )
    w.add_argument("--train-bars", type=int, required=True, help="bougies d'apprentissage par fenêtre")
    w.add_argument("--test-bars", type=int, required=True, help="bougies de test par fenêtre")
    w.add_argument("--step-bars", type=int, default=None, help="décalage entre fenêtres (défaut : = test)")
    w.add_argument("--objective", default="sharpe", help="sharpe, return ou calmar (défaut : sharpe)")
    w.add_argument("--min-trades", type=int, default=1, help="trades minimum en apprentissage (défaut : 1)")
    w.set_defaults(func=run_walkforward_cli)

    r = sub.add_parser(
        "research", help="phase 3 : exécute le protocole pré-inscrit et produit le rapport des 8 critères"
    )
    r.add_argument(
        "--protocol",
        choices=("v1", "v2", "v3", "v4", "v5"),
        default="v1",
        help="v1 : docs/phase3_preregistration.md (défaut) ; v2 et v3 : docs/phase3_preregistration_v2.md, _v3.md",
    )
    r.add_argument(
        "--stage",
        choices=("explore", "finalize", "holdout"),
        default=None,
        help="protocoles v3 à v5 : explore (essais inscrits au registre), finalize (critères et gel), holdout (réserve)",
    )
    r.add_argument("--config", default=None, help="fichier TOML (défaut : config/settings.toml)")
    r.add_argument("--db", default=None, metavar="FICHIER", help="remplace data.db_path")
    r.add_argument("--families", default=None, metavar="LISTE", help="sous-ensemble des familles (défaut : les 4)")
    r.add_argument("--name", default=None, help="nom du dossier de résultats")
    r.add_argument("--no-export", action="store_true", help="n'écrit aucun fichier")
    r.add_argument(
        "--holdout-log",
        default=None,
        metavar="FICHIER",
        help="journal de la réserve finale (défaut : docs/phase3_holdout_log.md)",
    )
    r.add_argument(
        "--allow-holdout-rerun",
        action="store_true",
        help="autorise une 2e évaluation de la réserve (CONTRAIRE au protocole, à éviter)",
    )
    # Modifier ces valeurs rend le rapport « NON CONFORME » (réservé aux tests).
    r.add_argument("--dev-end", default=None, help=argparse.SUPPRESS)
    r.add_argument("--train-bars", type=int, default=None, help=argparse.SUPPRESS)
    r.add_argument("--test-bars", type=int, default=None, help=argparse.SUPPRESS)
    r.add_argument("--step-bars", type=int, default=None, help=argparse.SUPPRESS)
    r.add_argument("--docs-dir", default=None, help=argparse.SUPPRESS)  # tests : dossier des pré-inscriptions
    r.set_defaults(func=run_research_cli)


# --------------------------------------------------------------------------- #


def _date(text: str | None) -> datetime | None:
    if not text:
        return None
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError(f"date sans fuseau horaire : {text!r} (ajoutez Z pour UTC)")
    return t


def _err(msg: str) -> int:
    print(f"ERREUR : {msg}", file=sys.stderr)
    return 1


def _load(args):
    """Renvoie (cfg, bougies, base, paramètres) ou un code d'erreur."""
    from copybot.backtest.report import load_candles
    from copybot.backtest.strategy import build_strategy, parse_params
    from copybot.config import BacktestConfig, load_settings
    from copybot.data.store import CandleStore

    settings = load_settings(args.config)
    overrides = {
        k: v
        for k, v in {
            "exchange": args.exchange,
            "symbol": args.symbol,
            "timeframe": args.timeframe,
            "slippage_bps": args.slippage_bps,
            "taker_fee_pct": args.fee_pct,
            "maker_fee_pct": args.fee_pct,
        }.items()
        if v is not None
    }
    try:
        cfg = BacktestConfig.model_validate({**settings.backtest.model_dump(), **overrides})
        start, end = _date(args.start), _date(args.end)
        params = parse_params(args.param)
        build_strategy(args.strategy, params)  # valide nom et paramètres avant de charger les données
    except ValueError as exc:
        return _err(str(exc))
    db = Path(args.db) if args.db else settings.data.db_path
    if not db.is_file():
        return _err(f"base introuvable {db}. Lancez d'abord : copybot data fetch")
    with CandleStore(db, read_only=True) as store:
        candles = load_candles(store, cfg.exchange, cfg.symbol, cfg.timeframe, start, end)
    if len(candles) < 2:
        return _err(
            f"pas assez de bougies pour {cfg.exchange} {cfg.symbol} {cfg.timeframe} ({len(candles)}). "
            f"Lancez : copybot data fetch --exchange {cfg.exchange} --symbols {cfg.symbol} "
            f"--timeframes {cfg.timeframe}"
        )
    return cfg, candles, db, params


def _out_dir(base: Path, name: str | None, default: str) -> Path | None:
    out = base / (name or f"{datetime.now():%Y%m%d-%H%M%S}-{default}")
    if out.exists():
        _err(f"{out} existe déjà (choisissez un autre --name).")
        return None
    return out


def _slug(cfg) -> str:
    return f"{cfg.exchange}-{cfg.symbol.replace('/', '-')}-{cfg.timeframe}"


def _write_rows(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


# --------------------------------------------------------------------------- #
# backtest
# --------------------------------------------------------------------------- #


def run_backtest_cli(args: argparse.Namespace) -> int:
    from copybot.backtest.engine import Backtester
    from copybot.backtest.metrics import compute_metrics
    from copybot.backtest.report import export_backtest
    from copybot.backtest.strategy import build_strategy
    from copybot.backtest.walkforward import compare_periods

    loaded = _load(args)
    if isinstance(loaded, int):
        return loaded
    cfg, candles, db, params = loaded

    if args.periods:
        try:
            rows = compare_periods(candles, cfg, strategy=args.strategy, params=params, by=args.periods)
        except ValueError as exc:
            return _err(str(exc))
        _print_periods(rows, args.strategy, params, cfg)
        if not args.no_export:
            out = _out_dir(cfg.output_dir, args.name, f"periods-{args.strategy}-{_slug(cfg)}")
            if out is None:
                return 1
            _write_rows(out / "periods.csv", rows)
            (out / "periods.json").write_text(
                json.dumps(
                    {"strategy": args.strategy, "params": params, "by": args.periods, "rows": rows},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            print(f"Résultats : {out.resolve()}")
        return 0

    result = Backtester.from_config(cfg, candles, build_strategy(args.strategy, params)).run()
    m = compute_metrics(result)
    _print(m, cfg, params)
    if not args.no_export:
        out = _out_dir(cfg.output_dir, args.name, f"{args.strategy}-{_slug(cfg)}")
        if out is None:
            return 1
        export_backtest(
            result, out, {"db": str(db), "exchange": cfg.exchange, "symbol": cfg.symbol, "timeframe": cfg.timeframe}
        )
        print(f"Résultats : {out.resolve()}")
    return 0


def _print(m: dict, cfg, params: dict) -> None:
    quote = cfg.symbol.split("/")[1]
    shown = ", ".join(f"{k}={v}" for k, v in params.items())
    print(
        f"Backtest {m['strategy']}{f' ({shown})' if shown else ''} — {cfg.exchange} {cfg.symbol} {cfg.timeframe} — "
        f"{m['start_utc'][:10]} → {m['end_utc'][:10]} ({m['candles']} bougies, {m['years']} ans)"
    )
    print(
        f"Frais taker/maker {cfg.taker_fee_pct} % / {cfg.maker_fee_pct} %, slippage {cfg.slippage_bps} pb, "
        "exécution à l'ouverture suivante"
    )
    print("─" * 72)
    rows = [
        ("Capital initial → final", f"{m['initial_capital']} → {m['final_equity']} {quote}"),
        ("Rendement total (net)", f"{m['total_return_pct']} %"),
        ("Rendement annualisé (CAGR)", f"{m['cagr_pct']} %"),
        ("Drawdown maximal", f"{m['max_drawdown_pct']} %"),
        ("Volatilité annualisée", f"{m['volatility_annual_pct']} %"),
        ("Sharpe / Sortino", f"{m['sharpe']} / {m['sortino']}"),
        ("Trades", f"{m['trades']} (gagnants {m['win_rate_pct']} %, profit factor {m['profit_factor']})"),
        ("Sorties", ", ".join(f"{k} {v}" for k, v in m["exits_by_reason"].items()) or "—"),
        ("Exposition au marché", f"{m['exposure_pct']} % du temps"),
        ("Frais payés", f"{m['total_fees']} {quote}"),
        ("Marché brut (1re exécution possible → dernière clôture)", f"{m['market_gross_return_pct']} %"),
    ]
    for k, v in rows:
        print(f"  {k:<56}{v}")
    if m["rejections"]:
        print(f"  Ordres refusés : {m['rejections_by_reason']}")


def _print_periods(rows: list[dict], strategy: str, params: dict, cfg) -> None:
    shown = ", ".join(f"{k}={v}" for k, v in params.items())
    print(
        f"Comparaison par période — {strategy}{f' ({shown})' if shown else ''} contre buy & hold — "
        f"{cfg.exchange} {cfg.symbol} {cfg.timeframe} (chaque période repart de {cfg.initial_capital})"
    )
    print(
        f"  {'période':<12}{'bougies':>8}{'stratégie':>11}{'DD max':>9}{'trades':>8}"
        f"{'buy & hold':>12}{'DD max':>9}  meilleure ?"
    )
    for r in rows:
        print(
            f"  {r['period']:<12}{r['candles']:>8}{r['return_pct'] + ' %':>11}{r['max_drawdown_pct'] + ' %':>9}"
            f"{r['trades']:>8}{r['benchmark_return_pct'] + ' %':>12}{r['benchmark_max_drawdown_pct'] + ' %':>9}"
            f"  {'oui' if r['beats_benchmark'] else 'non'}"
        )
    beat = sum(r["beats_benchmark"] for r in rows)
    print(f"Stratégie meilleure que le buy & hold sur {beat} période(s) sur {len(rows)}.")


# --------------------------------------------------------------------------- #
# walkforward
# --------------------------------------------------------------------------- #


def run_walkforward_cli(args: argparse.Namespace) -> int:
    from copybot.backtest.walkforward import parse_grid, summarize_walk_forward, walk_forward

    loaded = _load(args)
    if isinstance(loaded, int):
        return loaded
    cfg, candles, db, params = loaded
    try:
        grid = parse_grid(args.grid)
        wf = walk_forward(
            candles,
            cfg,
            strategy=args.strategy,
            grid=grid,
            fixed=params,
            train_bars=args.train_bars,
            test_bars=args.test_bars,
            step_bars=args.step_bars,
            objective=args.objective,
            min_trades=args.min_trades,
        )
    except ValueError as exc:
        return _err(str(exc))
    s = summarize_walk_forward(wf)
    quote = cfg.symbol.split("/")[1]
    print(
        f"Fenêtres glissantes — {args.strategy} — {cfg.exchange} {cfg.symbol} {cfg.timeframe} — "
        f"{s['windows']} fenêtres ({args.train_bars} bougies d'apprentissage, {args.test_bars} de test), "
        f"objectif {args.objective}, {wf.windows[0].candidates} jeu(x) de paramètres"
    )
    print(
        f"  {'#':>3}  {'test du':<11}{'au':<12}{'paramètres retenus':<28}{'appr.':>9}{'test':>9}{'trades':>8}{'B&H':>9}"
    )
    for w in wf.windows:
        chosen = ", ".join(f"{k}={v}" for k, v in (w.params or {}).items() if k in (grid or {})) or (
            "aucun (cash)" if w.params is None else "—"
        )
        train = f"{w.train_metrics['total_return_pct']} %" if w.train_metrics else "—"
        print(
            f"  {w.window.number:>3}  {w.test_from:%Y-%m-%d} {w.test_to:%Y-%m-%d}  {chosen:<28}{train:>9}"
            f"{w.test_metrics['total_return_pct'] + ' %':>9}{w.test_metrics['trades']:>8}"
            f"{w.benchmark_metrics['total_return_pct'] + ' %':>9}"
        )
    print("─" * 72)
    print(f"Hors échantillon ({s['oos_from'][:10]} → {s['oos_to'][:10]}), capital enchaîné de fenêtre en fenêtre :")
    print(
        f"  Stratégie  : {s['initial_capital']} → {s['oos_final_equity']} {quote} ({s['oos_return_pct']} %), "
        f"drawdown max {s['oos_max_drawdown_pct']} %, {s['oos_trades']} trades"
    )
    print(
        f"  Buy & hold : {s['initial_capital']} → {s['benchmark_final_equity']} {quote} "
        f"({s['benchmark_return_pct']} %), drawdown max {s['benchmark_max_drawdown_pct']} %"
    )
    print(f"  Fenêtres où la stratégie bat le buy & hold : {s['windows_beating_benchmark']} / {s['windows']}")
    print(
        f"  Rendement moyen par fenêtre : apprentissage {s['avg_train_return_pct']} % → test "
        f"{s['avg_test_return_pct']} % (un grand écart = suroptimisation)"
    )

    if not args.no_export:
        out = _out_dir(cfg.output_dir, args.name, f"walkforward-{args.strategy}-{_slug(cfg)}")
        if out is None:
            return 1
        rows = [
            {
                "window": w.window.number,
                "train_from": w.train_from.isoformat(),
                "test_from": w.test_from.isoformat(),
                "test_to": w.test_to.isoformat(),
                "params": json.dumps(w.params, ensure_ascii=False),
                "train_score": w.train_score,
                "train_return_pct": w.train_metrics["total_return_pct"] if w.train_metrics else "",
                "test_return_pct": w.test_metrics["total_return_pct"],
                "test_max_drawdown_pct": w.test_metrics["max_drawdown_pct"],
                "test_trades": w.test_metrics["trades"],
                "test_final_equity": str(w.test_result.final_equity),
                "benchmark_return_pct": w.benchmark_metrics["total_return_pct"],
            }
            for w in wf.windows
        ]
        _write_rows(out / "windows.csv", rows)
        (out / "walkforward_summary.json").write_text(
            json.dumps(
                {
                    "summary": s,
                    "grid": grid,
                    "fixed_params": params,
                    "source": {
                        "db": str(db),
                        "exchange": cfg.exchange,
                        "symbol": cfg.symbol,
                        "timeframe": cfg.timeframe,
                    },
                    "windows": rows,
                },
                ensure_ascii=False,
                indent=2,
                default=str,
            ),
            encoding="utf-8",
        )
        print(f"Résultats : {out.resolve()}")
    return 0


# --------------------------------------------------------------------------- #
# research (phase 3)
# --------------------------------------------------------------------------- #

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def run_research_v2_cli(args: argparse.Namespace) -> int:
    """Protocole v2 : refuse de s'exécuter si la pré-inscription a changé ; la réserve n'est lue qu'au besoin."""
    from datetime import timedelta

    from copybot.backtest.report import load_candles
    from copybot.backtest.research_v2 import Engine, ProtocolV2, render_markdown, run_research_v2, save_report
    from copybot.config import load_settings
    from copybot.data.store import CandleStore
    from copybot.doctor import PREREG_V2_SHA256, normalized_sha256

    docs = Path(args.docs_dir) if getattr(args, "docs_dir", None) else PROJECT_ROOT / "docs"
    prereg = docs / "phase3_preregistration_v2.md"
    if not prereg.is_file() or normalized_sha256(prereg) != PREREG_V2_SHA256:
        return _err(
            f"pré-inscription v2 absente ou MODIFIÉE ({prereg}) : exécution refusée. "
            "Une précision se fait par annexe datée, puis mise à jour délibérée de l'empreinte."
        )
    if args.allow_holdout_rerun or any(
        v is not None for v in (args.dev_end, args.train_bars, args.test_bars, args.step_bars)
    ):
        return _err("le protocole v2 n'accepte aucune modification (dates, fenêtres, 2e lecture de la réserve)")
    settings = load_settings(args.config)
    p = ProtocolV2()
    engine = Engine(settings.backtest.quantity_step, settings.backtest.min_notional)
    db = Path(args.db) if args.db else settings.data.db_path
    if not db.is_file():
        return _err(f"base introuvable {db}. Lancez d'abord : copybot data fetch")

    def load(end):
        with CandleStore(db, read_only=True) as store:
            return {
                s: [
                    c
                    for c in load_candles(store, p.exchange, s, p.timeframe, end=end - timedelta(days=1))
                    if c.ts < end
                ]
                for s in p.symbols
            }

    dev = load(p.dev_end)  # AUCUNE bougie de la réserve
    missing = [s for s, cs in dev.items() if len(cs) < 2]
    if missing:
        return _err(
            f"bougies manquantes pour {', '.join(missing)}. Lancez : copybot data fetch --exchange "
            f"{p.exchange} --symbols {','.join(missing)} --timeframes {p.timeframe}"
        )
    families = [f.strip() for f in args.families.split(",")] if args.families else None
    log = Path(args.holdout_log) if args.holdout_log else docs / "phase3_v2_holdout_log.md"
    try:
        report = run_research_v2(
            dev,
            p,
            engine,
            load_holdout=lambda: load(p.holdout_end),
            holdout_log=log,
            families=families,
            progress=lambda m: print(f"  … {m}", flush=True),
        )
    except ValueError as exc:
        return _err(str(exc))

    print()
    print(
        f"Protocole v2 — hors échantillon {report['oos_from']} → {report['oos_to']} "
        f"({report['test_periods']} périodes), réserve finale {'LUE' if report['holdout_read'] else 'non lue'}"
    )
    print(f"  {'famille':<11}{'rendement':>11}{'DD max':>9}{'Sharpe':>8}{'trades':>8}  critères 1-10  verdict")
    fams = report["families"]
    if fams:
        b = fams[0]["basket"]
        print(
            f"  {'B&H panier':<11}{b['return_pct']:>9.2f} %{b['max_drawdown_pct']:>7.2f} %{b['sharpe']:>8.3f}{'—':>8}"
        )
    for f in fams:
        o = f["oos"]
        marks = "".join("✓" if c["ok"] else "✗" for c in f["criteria"].values())
        print(
            f"  {f['family']:<11}{o['return_pct']:>9.2f} %{o['max_drawdown_pct']:>7.2f} %{o['sharpe']:>8.3f}"
            f"{f['trades']:>8}  {marks:<14} {f['verdict']}"
        )
    print()
    print(report["conclusion"])
    if not args.no_export:
        out = _out_dir(settings.backtest.output_dir.parent / "research", args.name, "phase3_v2")
        if out is None:
            return 1
        files = save_report(report, out)
        print(f"Rapport : {files['markdown'].resolve()}")
    else:
        render_markdown(report)
    return 0


def run_research_v3_cli(args: argparse.Namespace) -> int:
    """Protocole v3 : refuse si la pré-inscription a changé ; trois étapes dans l'ordre (explore, finalize, holdout)."""
    from datetime import timedelta

    from copybot.backtest import research_v3 as r3
    from copybot.backtest.report import load_candles
    from copybot.config import load_settings
    from copybot.data.store import CandleStore
    from copybot.doctor import PREREG_V3_SHA256, normalized_sha256

    paths = r3.Paths(Path(args.docs_dir) if args.docs_dir else PROJECT_ROOT / "docs")
    if not paths.prereg.is_file() or normalized_sha256(paths.prereg) != PREREG_V3_SHA256:
        return _err(f"pré-inscription v3 absente ou MODIFIÉE ({paths.prereg}) : exécution refusée.")
    if args.stage is None:
        return _err("protocole v3 : précisez --stage explore, puis finalize, puis holdout")
    if args.allow_holdout_rerun or any(
        v is not None for v in (args.dev_end, args.train_bars, args.test_bars, args.step_bars, args.families)
    ):
        return _err("le protocole v3 n'accepte aucune modification (dates, fenêtres, familles, 2e lecture)")
    settings = load_settings(args.config)
    p = r3.ProtocolV3()
    engine = r3.Engine(settings.backtest.quantity_step, settings.backtest.min_notional)
    db = Path(args.db) if args.db else settings.data.db_path
    if not db.is_file():
        return _err(f"base introuvable {db}. Lancez d'abord : copybot data fetch")

    def load(end):
        with CandleStore(db, read_only=True) as store:
            return {
                s: [
                    c
                    for c in load_candles(store, p.exchange, s, p.timeframe, end=end - timedelta(days=1))
                    if c.ts < end
                ]
                for s in p.symbols
            }

    try:
        if args.stage == "explore":
            recs = r3.explore(load(p.dev_end), p, engine, paths, progress=lambda m: print(f"  … {m}", flush=True))
            print(f"Registre : {len(recs)} essais v3 inscrits ({paths.registry}).")
        elif args.stage == "finalize":
            j = r3.judge(load(p.dev_end), p, engine, paths)
            paths.report.write_text(r3.render_markdown(j, p), encoding="utf-8")
            r3.freeze(j, paths)
            best = sorted(j["rows"], key=lambda x: -x["dsr"])[:5]
            print(f"Essais comptés : {j['n_trials']} ; Sharpe journalier du hasard : {j['sr0_daily']:.4f}")
            for x in best:
                marks = "".join("✓" if v else "✗" for v in x["criteria"].values())
                print(f"  {x['key']:<45} DSR {x['dsr']:.3f}  p {x['p_value']:.3f}  {marks}")
            print("Finalistes gelés : " + (", ".join(j["finalists"]) or "AUCUN — la réserve ne sera pas lue"))
            print(f"Rapport : {paths.report}")
        else:
            out = r3.holdout(load(p.holdout_end), p, engine, paths)
            lines = ["", "## Réserve finale (lue une seule fois)", ""]
            for x in out:
                s = x["stats"]
                marks = " ".join(f"{k} {'✓' if v else '✗'}" for k, v in x["criteria"].items())
                verdict = "VALIDÉE pour la démo" if x["validated"] else "Rejetée"
                msg = (
                    f"`{x['key']}` : rendement {s['return_pct']:.2f} %, Sharpe {s['sharpe']:.3f}, "
                    f"DD max {s['max_drawdown_pct']:.2f} %, volatilité égale {x['vol_matched']['sharpe']:.3f} — "
                    f"{marks} → **{verdict}**"
                )
                print(msg.replace("`", "").replace("**", ""))
                lines.append(f"- {msg}")
            with paths.report.open("a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
    except ValueError as exc:
        return _err(str(exc))
    return 0


def run_research_v4_cli(args: argparse.Namespace) -> int:
    """Protocoles v4 et v5 (day trading) : refuse si la pré-inscription a changé ; explore, finalize, holdout."""
    from datetime import timedelta

    from copybot.backtest import research_v4, research_v5
    from copybot.backtest.report import load_candles
    from copybot.config import load_settings
    from copybot.data.store import CandleStore
    from copybot.doctor import PREREG_V4_SHA256, PREREG_V5_SHA256, normalized_sha256

    v = args.protocol
    r4 = research_v5 if v == "v5" else research_v4
    expected = PREREG_V5_SHA256 if v == "v5" else PREREG_V4_SHA256
    paths = r4.Paths(Path(args.docs_dir) if args.docs_dir else PROJECT_ROOT / "docs")
    if not paths.prereg.is_file() or normalized_sha256(paths.prereg) != expected:
        return _err(f"pré-inscription {v} absente ou MODIFIÉE ({paths.prereg}) : exécution refusée.")
    if args.stage is None:
        return _err(f"protocole {v} : précisez --stage explore, puis finalize, puis holdout")
    if args.allow_holdout_rerun or any(
        x is not None for x in (args.dev_end, args.train_bars, args.test_bars, args.step_bars, args.families)
    ):
        return _err(f"le protocole {v} n'accepte aucune modification (dates, fenêtres, familles, 2e lecture)")
    settings = load_settings(args.config)
    p = research_v5.ProtocolV5() if v == "v5" else research_v4.ProtocolV4()
    engine = r4.Engine(settings.backtest.quantity_step, settings.backtest.min_notional)
    db = Path(args.db) if args.db else settings.data.db_path
    if not db.is_file():
        return _err(f"base introuvable {db}. Lancez d'abord : copybot data fetch")

    def load(end):
        steps = {"1h": timedelta(hours=1), "15m": timedelta(minutes=15), "1d": timedelta(days=1)}
        with CandleStore(db, read_only=True) as store:

            def get(s, tf):
                return [c for c in load_candles(store, p.exchange, s, tf, end=end) if c.ts + steps[tf] <= end]

            return research_v4.Market(
                bars={
                    tf: {s: [c for c in get(s, tf) if c.ts >= p.data_start] for s in p.symbols} for tf in p.timeframes
                },
                daily={s: get(s, "1d") for s in p.symbols},
            )

    try:
        if args.stage == "explore":
            recs = r4.explore(load(p.dev_end), p, engine, paths, progress=lambda m: print(f"  … {m}", flush=True))
            print(f"Registre : {len(recs)} essais {v} inscrits ({paths.registry}).")
        elif args.stage == "finalize":
            j = r4.judge(load(p.dev_end), p, engine, paths)
            paths.report.write_text(r4.render_markdown(j, p), encoding="utf-8")
            r4.freeze(j, paths)
            for x in sorted(j["rows"], key=lambda x: -x["dsr"])[:8]:
                marks = "".join("✓" if v else "✗" for v in x["criteria"].values())
                d = x["data"]
                print(
                    f"  {x['key']:<52} rend. {d['return_pct']:8.1f} %  DSR {x['dsr']:.3f}  p {x['p_value']:.3f}  {marks}"
                )
            print(f"Essais comptés : {j['n_trials']} ; Sharpe journalier du hasard : {j['sr0_daily']:.4f}")
            print("Finalistes gelés : " + (", ".join(j["finalists"]) or "AUCUN — la réserve ne sera pas lue"))
            print(f"Rapport : {paths.report}")
        else:
            out = r4.holdout(load(p.holdout_end), p, engine, paths)
            lines = ["", "## Réserve entrevue (lue une seule fois)", ""]
            for x in out:
                s = x["stats"]
                marks = " ".join(f"{k} {'✓' if v else '✗'}" for k, v in x["criteria"].items())
                verdict = "candidate au suivi fictif" if x["candidate"] else "Rejetée"
                msg = (
                    f"`{x['key']}` : rendement {s['return_pct']:.2f} %, Sharpe {s['sharpe']:.3f}, "
                    f"DD max {s['max_drawdown_pct']:.2f} % — {marks} → **{verdict}**"
                )
                print(msg.replace("`", "").replace("**", ""))
                lines.append(f"- {msg}")
            with paths.report.open("a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
    except ValueError as exc:
        return _err(str(exc))
    return 0


def run_research_cli(args: argparse.Namespace) -> int:
    if getattr(args, "protocol", "v1") in ("v4", "v5"):
        return run_research_v4_cli(args)
    if getattr(args, "protocol", "v1") == "v3":
        return run_research_v3_cli(args)
    if getattr(args, "protocol", "v1") == "v2":
        return run_research_v2_cli(args)
    from dataclasses import replace

    from copybot.backtest.report import load_candles
    from copybot.backtest.research import Protocol, render_markdown, run_research, save_report
    from copybot.config import load_settings
    from copybot.data.store import CandleStore

    settings = load_settings(args.config)
    p = Protocol()
    try:
        changes = {
            k: v
            for k, v in {
                "train_bars": args.train_bars,
                "test_bars": args.test_bars,
                "step_bars": args.step_bars,
                "dev_end": _date(args.dev_end),
            }.items()
            if v is not None
        }
    except ValueError as exc:
        return _err(str(exc))
    p = replace(p, **changes)
    cfg = settings.backtest.model_copy(update={"exchange": p.exchange, "symbol": p.symbol, "timeframe": p.timeframe})
    db = Path(args.db) if args.db else settings.data.db_path
    if not db.is_file():
        return _err(f"base introuvable {db}. Lancez d'abord : copybot data fetch")
    with CandleStore(db, read_only=True) as store:
        btc = load_candles(store, p.exchange, p.symbol, p.timeframe)
        others = {pair: load_candles(store, p.exchange, pair, p.timeframe) for pair in p.other_pairs}
    missing = [pair for pair, cs in {p.symbol: btc, **others}.items() if len(cs) < 2]
    if missing:
        return _err(
            f"bougies manquantes pour {', '.join(missing)}. Lancez : copybot data fetch --exchange "
            f"{p.exchange} --symbols {','.join(missing)} --timeframes {p.timeframe}"
        )
    families = [f.strip() for f in args.families.split(",")] if args.families else None
    log = Path(args.holdout_log) if args.holdout_log else PROJECT_ROOT / "docs" / "phase3_holdout_log.md"
    if not p.conforms():
        print("ATTENTION : valeurs différentes du protocole pré-inscrit → rapport NON CONFORME.", file=sys.stderr)
    try:
        # Le journal de la réserve fait partie du protocole : il est tenu même avec --no-export.
        report = run_research(
            btc,
            others,
            cfg,
            p,
            families=families,
            holdout_log=log,
            allow_holdout_rerun=args.allow_holdout_rerun,
            progress=lambda m: print(f"  … {m}", flush=True),
        )
    except ValueError as exc:
        return _err(str(exc))

    print()
    fams = report["families"]
    oos = fams[0]["walk_forward"] if fams else {}
    print(
        f"Phase 3 — développement {report['data']['first']} → {report['data']['dev_end']}, "
        f"hors échantillon {str(oos.get('oos_from', ''))[:10]} → {str(oos.get('oos_to', ''))[:10]} "
        f"({oos.get('windows', 0)} périodes de test), réserve à partir du {report['data']['holdout_from']}"
    )
    print(
        f"  {'famille':<11}{'rendement':>11}{'DD max':>9}{'Sharpe':>8}{'Sortino':>9}{'PF':>7}{'trades':>8}  "
        f"critères 1-8   verdict"
    )
    if fams:
        b = fams[0]["benchmark"]
        print(
            f"  {'buy & hold':<11}{b['total_return_pct'] + ' %':>11}{b['max_drawdown_pct'] + ' %':>9}"
            f"{str(b['sharpe']):>8}{str(b['sortino']):>9}{'—':>7}{'—':>8}"
        )
    for f in fams:
        o = f["oos"]
        marks = "".join("✓" if c["ok"] else "✗" for c in f["criteria"].values())
        print(
            f"  {f['family']:<11}{o['total_return_pct'] + ' %':>11}{o['max_drawdown_pct'] + ' %':>9}"
            f"{str(o['sharpe']):>8}{str(o['sortino']):>9}{str(o['profit_factor']):>7}{o['trades']:>8}  "
            f"{marks:<14} {f['verdict']}"
        )
    print()
    print(report["conclusion"])
    if not args.no_export:
        out = _out_dir(cfg.output_dir.parent / "research", args.name, "phase3")
        if out is None:
            return 1
        files = save_report(report, out)
        print(f"Rapport : {files['markdown'].resolve()}")
    else:
        render_markdown(report)
    return 0
