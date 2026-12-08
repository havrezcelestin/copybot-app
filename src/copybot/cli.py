"""Ligne de commande ``copybot``.

Commandes :
- ``copybot check-config``  : valide la configuration ;
- ``copybot run``           : lance une simulation complète et exporte les résultats ;
- ``copybot sweep-latency`` : compare plusieurs latences (et la copie sans retard de source) ;
- ``copybot data …``        : collecte et contrôle de vraies données crypto (fetch, status, check, export) ;
- ``copybot backtest``      : backtest réaliste sur les bougies de la base (phase 2) ;
- ``copybot walkforward``   : validation en fenêtres glissantes (phase 2) ;
- ``copybot research``      : protocole pré-inscrit de la phase 3 ;
- ``copybot doctor``        : diagnostic global en une passe ;
- ``copybot exec …``        : module d'exécution SIMULÉ (dry_run, paper), journal chaîné.

Encodage : sous Windows, la console et les redirections utilisent souvent un
encodage historique (cp1252, cp850…) qui casse les accents ou fait planter
Python sur un emoji. ``force_utf8()`` force l'UTF-8 sur stdout/stderr (et la
page de code de la console quand il y en a une) ; les caractères impossibles à
afficher sont remplacés au lieu de provoquer une erreur.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from copybot.config import ConfigError, load_settings
from copybot.eyes import SourceError


def force_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):  # flux déjà fermé ou non reconfigurable
                pass
    if sys.platform == "win32":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            if kernel32.GetConsoleWindow():
                kernel32.SetConsoleOutputCP(65001)
                kernel32.SetConsoleCP(65001)
        except (AttributeError, OSError):
            pass


# --------------------------------------------------------------------------- #
# check-config
# --------------------------------------------------------------------------- #


def _check_config(args: argparse.Namespace) -> int:
    s = load_settings(args.config)
    sim, ex, risk = s.simulation, s.execution, s.risk
    print("Configuration valide — mode SIMULATION (paper), sans levier, sans vente à découvert")
    print(f"  Capital fictif     : {sim.initial_capital} {sim.currency} (graine {sim.seed})")
    print(f"  Début              : {sim.start.isoformat()}")
    print(f"  Latence / slippage : {ex.latency_seconds} s / {ex.slippage_bps} pb ({ex.slippage_model})")
    print(f"  Frais              : {ex.fee_per_order} par ordre + {ex.fee_bps} pb")
    print(f"  Symboles autorisés : {', '.join(risk.symbol_whitelist)}")
    print(
        f"  Limites            : {risk.max_position_pct} % par position, "
        f"{risk.max_order_notional} max par ordre, {risk.max_orders_per_day} ordres/jour"
    )
    print(f"  Arrêt d'urgence    : drawdown > {risk.max_drawdown_pct} %")
    print(
        f"  Prix               : {s.market.source}, {s.market.horizon_days} jours, barres de {s.market.bar_minutes} min"
    )
    return 0


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #


def _with_overrides(settings, latency: int | None, seed: int | None, informed: bool = False):
    from copybot.config import settings_from_dict

    if latency is None and seed is None and not informed:
        return settings
    data = settings.model_dump(mode="json")
    if latency is not None:
        data["execution"]["latency_seconds"] = latency
    if seed is not None:
        data["simulation"]["seed"] = seed
    if informed:
        data["market"]["informed_signals"] = True
    return settings_from_dict(data)


def _informed_note(settings) -> str:
    m = settings.market
    if not m.informed_signals:
        return ""
    return f", source informée (avantage {m.informed_alpha_pct} %, demi-vie {m.informed_half_life_days} j)"


def _run(args: argparse.Namespace) -> int:
    from copybot.pipeline import run_simulation
    from copybot.tracking.export import export_run
    from copybot.tracking.ledger import Ledger
    from copybot.tracking.metrics import compute_metrics

    settings = _with_overrides(load_settings(args.config), args.latency, args.seed, args.informed)
    base = Path(args.output) if args.output else settings.output.directory
    informed_tag = "-informed" if settings.market.informed_signals else ""
    name = args.run_name or (
        f"{datetime.now():%Y%m%d-%H%M%S}-seed{settings.simulation.seed}"
        f"-lat{settings.execution.latency_seconds}s{informed_tag}"
    )
    run_dir = base / name
    if run_dir.exists():
        print(
            f"ERREUR : le dossier {run_dir} existe déjà (le journal n'est jamais écrasé). "
            "Choisissez un autre --run-name.",
            file=sys.stderr,
        )
        return 1

    if not args.quiet:
        print(
            f"Simulation en cours (mode paper, graine {settings.simulation.seed}, "
            f"latence {settings.execution.latency_seconds} s{_informed_note(settings)})…"
        )
    with Ledger(run_dir / "journal.jsonl") as ledger:
        result = run_simulation(settings, ledger=ledger)
    export_run(result, run_dir)
    m = compute_metrics(result)

    if not args.quiet:
        _print_summary(m)
    print(f"Résultats : {run_dir.resolve()}")
    return 0


def _print_summary(m: dict) -> None:
    c, cur = m["counts"], m["currency"]
    print()
    print("Résumé de la simulation (portefeuille fictif)")
    print("─" * 52)
    print(f"  Période             : {m['start'][:10]} → {m['end'][:10]}")
    print(f"  Capital initial     : {m['initial_capital']} {cur}")
    print(f"  Capital final       : {m['final_equity']} {cur}  ({m['total_return_pct']} %)")
    print(f"  PnL réalisé / latent: {m['realized_pnl']} / {m['unrealized_pnl']} {cur}")
    print(f"  Frais payés         : {m['total_fees']} {cur}")
    print(f"  Drawdown maximal    : {m['max_drawdown_pct']} %")
    if m["kill_switch_at"]:
        print(f"  Arrêt d'urgence     : déclenché le {m['kill_switch_at']}")
    if m["avg_execution_cost_bps"] is not None:
        print(f"  Coût moyen d'exécution (retard + slippage) : {m['avg_execution_cost_bps']} pb")
    print(
        f"  Signaux / intentions / ordres / exécutions : "
        f"{c['signals']} / {c['intents']} / {c['orders']} / {c['fills']} "
        f"(dont {c['stop_loss_fills']} stop-loss)"
    )
    if m["win_rate_pct"] is not None:
        print(
            f"  Ventes gagnantes    : {c['winning_sells']} / {c['winning_sells'] + c['losing_sells']} "
            f"({m['win_rate_pct']} %)"
        )
    print(
        f"  Refus ({c['rejections']}) par étape : " + ", ".join(f"{k} {v}" for k, v in c["rejections_by_stage"].items())
    )
    for reason, n in sorted(c["rejections_by_reason"].items(), key=lambda kv: -kv[1]):
        print(f"    - {reason:<20} {n}")
    print()


# --------------------------------------------------------------------------- #
# sweep-latency
# --------------------------------------------------------------------------- #


def _sweep(args: argparse.Namespace) -> int:
    from copybot.sweep import default_scenarios, parse_durations, parse_seeds, run_multi_seed, run_sweep

    try:
        latencies = parse_durations(args.latencies)
        seeds = parse_seeds(args.seeds) if args.seeds else None
    except ValueError as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return 1
    settings = _with_overrides(load_settings(args.config), None, args.seed, args.informed)
    base = Path(args.output) if args.output else settings.output.directory
    tag = f"seeds{seeds[0]}-{seeds[-1]}" if seeds else f"seed{settings.simulation.seed}"
    if settings.market.informed_signals:
        tag += "-informed"
    name = args.run_name or f"{datetime.now():%Y%m%d-%H%M%S}-sweep-{tag}"
    out = base / name
    if out.exists():
        print(f"ERREUR : le dossier {out} existe déjà. Choisissez un autre --run-name.", file=sys.stderr)
        return 1
    scenarios = default_scenarios(latencies, with_instant_source=not args.no_instant_copy)
    cur = settings.simulation.currency
    costs_hdr = "coût retard pb (canal / décl. / portef.)"

    if seeds is None:
        print(
            f"Comparaison de {len(scenarios)} scénarios (mode paper, graine {settings.simulation.seed}"
            f"{_informed_note(settings)})…"
        )
        rows = run_sweep(settings, scenarios, out)
        print()
        print("Impact du retard (mêmes prix, mêmes signaux ; seule la latence change)")
        header = (
            f"  {'latence · copie':<24}{'capital final':>16}{'rend.':>10}{'DD max':>9}"
            f"{'exéc.':>7}{'refus':>7}  {costs_hdr}"
        )
        print(header)
        print("  " + "─" * (len(header) - 2))
        for r in rows:
            costs = " / ".join(r[f"delay_cost_bps_{k}"] or "—" for k in ("channel", "disclosure", "portfolio"))
            print(
                f"  {r['short']:<24}{r['final_equity'] + ' ' + cur:>16}{r['total_return_pct'] + ' %':>10}"
                f"{r['max_drawdown_pct'] + ' %':>9}{r['fills']:>7}{r['rejections']:>7}  {costs}"
            )
        print()
        print("Attention : une seule graine = un seul tirage des prix. Pour séparer l'effet du retard")
        print("du hasard, relancez avec plusieurs graines, par ex. --seeds 42-61.")
    else:
        print(
            f"Comparaison de {len(scenarios)} scénarios × {len(seeds)} graines "
            f"({len(scenarios) * len(seeds)} simulations, mode paper{_informed_note(settings)})…"
        )
        _, agg = run_multi_seed(settings, scenarios, seeds, out, keep_runs=args.keep_runs)
        print()
        print(f"Impact du retard sur {len(seeds)} graines (moyenne ± écart-type)")
        header = (
            f"  {'latence · copie':<24}{'rendement %':>18}{'écart apparié':>26}{'DD max %':>16}  {costs_hdr}, moyennes"
        )
        print(header)
        print("  " + "─" * (len(header) - 2))
        for a in agg:
            costs = " / ".join(a[f"delay_cost_bps_{k}_mean"] or "—" for k in ("channel", "disclosure", "portfolio"))
            ret = f"{a['total_return_pct_mean']} ± {a['total_return_pct_std']}"
            dd = f"{a['max_drawdown_pct_mean']} ± {a['max_drawdown_pct_std']}"
            if a["scenario"] == a["baseline"]:
                diff = "référence"
            elif a["return_diff_vs_baseline_mean"]:
                diff = (
                    f"{a['return_diff_vs_baseline_mean']} ± {a['return_diff_vs_baseline_std']}"
                    f" (t={a['return_diff_vs_baseline_t'] or '—'})"
                )
            else:
                diff = "—"
            print(f"  {a['short']:<24}{ret:>18}{diff:>26}{dd:>16}  {costs}")
        print()
        print("Écart apparié : différence de rendement avec « 0 · publication » pour une même graine")
        print("(mêmes prix). |t| < 2 : écart non distinguable du hasard avec ce nombre de graines.")
    print("Coût du retard : écart moyen entre le prix obtenu et le prix au moment du trade d'origine")
    print("(positif = défavorable). Il additionne le retard de la source, la latence et le slippage.")
    print(f"Résultats : {out.resolve()}")
    return 0


# --------------------------------------------------------------------------- #


def _doctor(args: argparse.Namespace) -> int:
    import json
    from dataclasses import asdict

    from copybot.doctor import print_report, run_doctor, summary

    checks = run_doctor(args.config, args.db)
    if args.json:
        print(json.dumps({**summary(checks), "checks": [asdict(c) for c in checks]}, ensure_ascii=False, indent=2))
    else:
        print_report(checks)
    return 0 if summary(checks)["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    force_utf8()
    from copybot import __version__

    parser = argparse.ArgumentParser(
        prog="copybot",
        description="Recherche et backtest de stratégies crypto, en simulation uniquement "
        "(aucun argent réel, aucun levier, aucune clé de courtier).",
        epilog="Parcours type : copybot doctor → copybot data fetch → copybot data check → "
        "copybot backtest → copybot walkforward → copybot research. "
        "Codes de retour : 0 succès, 1 erreur (message « ERREUR : » sur la sortie d'erreur), "
        "2 commande mal formée.",
    )
    parser.add_argument("--version", action="version", version=f"copybot {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMANDE")

    p = sub.add_parser("check-config", help="valide le fichier de configuration")
    p.add_argument("--config", default=None, help="fichier TOML (défaut : config/settings.toml)")
    p.set_defaults(func=_check_config)

    p = sub.add_parser("run", help="lance une simulation et exporte les résultats")
    p.add_argument("--config", default=None, help="fichier TOML (défaut : config/settings.toml)")
    p.add_argument("--latency", type=int, default=None, metavar="SECONDES", help="remplace execution.latency_seconds")
    p.add_argument("--seed", type=int, default=None, help="remplace simulation.seed")
    p.add_argument("--output", default=None, metavar="DOSSIER", help="dossier parent des résultats")
    p.add_argument("--run-name", default=None, help="nom du dossier de cette simulation")
    p.add_argument("--quiet", action="store_true", help="n'affiche que le chemin des résultats")
    p.add_argument(
        "--informed", action="store_true", help="active le modèle « source informée » (market.informed_signals)"
    )
    p.set_defaults(func=_run)

    p = sub.add_parser("sweep-latency", help="compare l'impact de plusieurs latences d'exécution")
    p.add_argument("--config", default=None, help="fichier TOML (défaut : config/settings.toml)")
    p.add_argument(
        "--latencies",
        default=None,
        metavar="LISTE",
        help="latences séparées par des virgules : 0, 90s, 15m, 4h, 1d… (défaut : 0,1h,4h,1d,7d,30d)",
    )
    p.add_argument(
        "--no-instant-copy",
        action="store_true",
        help="ne pas ajouter le scénario contrefactuel « copie au moment du trade d'origine »",
    )
    p.add_argument("--seed", type=int, default=None, help="remplace simulation.seed")
    p.add_argument(
        "--seeds",
        default=None,
        metavar="LISTE",
        help="répète la comparaison sur plusieurs graines : « 42-61 » ou « 42,43,44 »",
    )
    p.add_argument(
        "--informed", action="store_true", help="active le modèle « source informée » (market.informed_signals)"
    )
    p.add_argument(
        "--keep-runs",
        action="store_true",
        help="avec --seeds : garde aussi chaque simulation complète (≈ 350 Ko chacune)",
    )
    p.add_argument("--output", default=None, metavar="DOSSIER", help="dossier parent des résultats")
    p.add_argument("--run-name", default=None, help="nom du dossier de cette comparaison")
    p.set_defaults(func=_sweep)

    d = sub.add_parser("doctor", help="diagnostic global : environnement, base, fraîcheur, journaux, protocole")
    d.add_argument("--config", default=None, help="fichier TOML (défaut : config/settings.toml)")
    d.add_argument("--db", default=None, metavar="FICHIER", help="remplace data.db_path")
    d.add_argument("--json", action="store_true", help="résultat en JSON")
    d.set_defaults(func=_doctor)

    from copybot.backtest.cli import add_backtest_parser
    from copybot.data.cli import add_data_parser, run_data
    from copybot.execution.cli import add_exec_parser, run_exec

    add_data_parser(sub)
    add_backtest_parser(sub)
    add_exec_parser(sub)
    from copybot.forward.cli import add_paper_parser

    add_paper_parser(sub)
    for name, sp in sub.choices.items():
        if name == "data":
            sp.set_defaults(func=run_data)
        elif name == "exec":
            sp.set_defaults(func=run_exec)

    args = parser.parse_args(argv)
    if args.command == "sweep-latency" and args.latencies is None:
        from copybot.sweep import DEFAULT_LATENCIES

        args.latencies = DEFAULT_LATENCIES
    if getattr(args, "latency", None) is not None and args.latency < 0:
        parser.error("--latency doit être positif ou nul")
    try:
        return args.func(args)
    except (ConfigError, SourceError) as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        if _stdout_closed(exc):  # sortie coupée par le lecteur (ex. « | head ») : pas de trace Python
            return 141
        raise


def _stdout_closed(exc: OSError) -> bool:
    import errno
    import os

    if not isinstance(exc, BrokenPipeError) and exc.errno != errno.EINVAL:
        return False
    try:
        sys.stdout.flush()
        return isinstance(exc, BrokenPipeError)
    except OSError:
        # rediriger vers /dev/null pour que l'arrêt de Python ne relance pas l'erreur
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        return True


if __name__ == "__main__":
    sys.exit(main())
