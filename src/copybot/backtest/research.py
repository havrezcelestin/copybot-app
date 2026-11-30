"""Phase 3 : exécution du protocole pré-inscrit (docs/phase3_preregistration.md).

Pour chaque famille :
1. fenêtres glissantes sur la période de développement (paramètres choisis sur l'apprentissage) ;
2. métriques sur la COURBE ENCHAÎNÉE hors échantillon et sur TOUS les trades de test ;
3. comparaison par année avec les paramètres par défaut ;
4. coûts doublés ; 5. stabilité (paramètres retenus, combinaisons voisines) ; 6. écart apprentissage/test ;
7. critère 8 (réserve finale BTC + ETH/SOL) SEULEMENT si les critères 1 à 7 sont remplis,
   et une seule fois par famille (journal docs/phase3_holdout_log.md).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from copybot.backtest.engine import BacktestResult, run_backtest
from copybot.backtest.metrics import compute_metrics
from copybot.backtest.models import HUNDRED, Candle
from copybot.backtest.strategy import build_strategy
from copybot.backtest.swing import PHASE3_FAMILIES
from copybot.backtest.walkforward import (
    compare_periods,
    expand_grid,
    objective_value,
    summarize_walk_forward,
    walk_forward,
)

UTC = timezone.utc


@dataclass(frozen=True)
class Protocol:
    """Valeurs pré-inscrites. Toute autre valeur rend le rapport « NON CONFORME »."""

    exchange: str = "bybit"
    symbol: str = "BTC/USDT"
    timeframe: str = "1d"
    dev_end: datetime = datetime(2025, 12, 1, tzinfo=UTC)  # 1re bougie de la réserve finale
    train_bars: int = 730
    test_bars: int = 180
    step_bars: int = 180
    objective: str = "sharpe"
    min_train_trades: int = 3
    stress_fee_pct: Decimal = Decimal("0.2")
    stress_slippage_bps: Decimal = Decimal(15)
    other_pairs: tuple[str, ...] = ("ETH/USDT", "SOL/USDT")
    # Critères (section 4)
    min_sharpe: float = 1.0
    max_drawdown_pct: float = 20.0
    min_profit_factor: float = 1.3
    min_trades: int = 30
    min_positive_windows: float = 0.6
    min_holdout_sharpe: float = 0.5

    def conforms(self) -> bool:
        return self == Protocol()


# --------------------------------------------------------------------------- #
# Courbe enchaînée hors échantillon
# --------------------------------------------------------------------------- #


def stitch(results: list[BacktestResult], name: str) -> BacktestResult:
    """Enchaîne les backtests des périodes de test (capital déjà transmis de l'un à l'autre)."""
    if not results:
        raise ValueError("aucune période à enchaîner")
    first, last = results[0], results[-1]
    raw = list(first.equity_curve)
    for r in results[1:]:
        raw.extend(r.equity_curve[1:])  # le 1er point d'une période = le dernier de la précédente
    curve, peak = [], raw[0].equity
    for p in raw:  # drawdown recalculé sur toute la courbe enchaînée
        peak = max(peak, p.equity)
        curve.append(replace(p, drawdown_pct=(peak - p.equity) / peak * HUNDRED))
    return BacktestResult(
        strategy={"name": name, "params": "walk-forward"},
        settings=first.settings,
        timeframe=first.timeframe,
        candles=sum(r.candles for r in results),
        start=first.start,
        end=last.end,
        reference_open=first.reference_open,
        last_close=last.last_close,
        initial_capital=first.initial_capital,
        trades=[t for r in results for t in r.trades],
        rejections=[x for r in results for x in r.rejections],
        equity_curve=curve,
    )


def calmar(m: dict[str, Any]) -> float | None:
    dd = float(m["max_drawdown_pct"])
    if m["cagr_pct"] is None:
        return None
    return m["cagr_pct"] / dd if dd > 0 else None


def _pf(m: dict[str, Any]) -> float | None:
    if m["profit_factor"] is not None:
        return m["profit_factor"]
    return float("inf") if m["trades"] and m["win_rate_pct"] == 100 else None


# --------------------------------------------------------------------------- #
# Étude d'une famille
# --------------------------------------------------------------------------- #


@dataclass
class FamilyResult:
    family: str
    oos: dict[str, Any]
    benchmark: dict[str, Any]
    oos_cost_stress: dict[str, Any]
    walk_forward: dict[str, Any]
    windows: list[dict[str, Any]]
    neighbors: list[dict[str, Any]]
    per_year: list[dict[str, Any]]
    criteria: dict[str, dict[str, Any]] = field(default_factory=dict)
    holdout: dict[str, Any] | None = None
    verdict: str = ""


def _wf(candles, cfg, family, grid, p: Protocol):
    return walk_forward(
        candles,
        cfg,
        strategy=family,
        grid=grid,
        train_bars=p.train_bars,
        test_bars=p.test_bars,
        step_bars=p.step_bars,
        objective=p.objective,
        min_trades=p.min_train_trades,
    )


def study_family(family: str, dev: list[Candle], cfg, p: Protocol) -> FamilyResult:
    spec = PHASE3_FAMILIES[family]
    wf = _wf(dev, cfg, family, spec["grid"], p)
    oos = compute_metrics(stitch([w.test_result for w in wf.windows], family))
    bench = compute_metrics(stitch([w.benchmark_result for w in wf.windows], "buy_and_hold"))

    stress_cfg = cfg.model_copy(
        update={
            "taker_fee_pct": p.stress_fee_pct,
            "maker_fee_pct": p.stress_fee_pct,
            "slippage_bps": p.stress_slippage_bps,
        }
    )
    wf_stress = _wf(dev, stress_cfg, family, spec["grid"], p)
    stress = compute_metrics(stitch([w.test_result for w in wf_stress.windows], family))

    neighbors = []
    for combo in expand_grid(spec["grid"]):
        single = {k: [v] for k, v in combo.items()}
        wfn = walk_forward(
            dev,
            cfg,
            strategy=family,
            grid=single,
            train_bars=p.train_bars,
            test_bars=p.test_bars,
            step_bars=p.step_bars,
            objective=p.objective,
            min_trades=0,
        )
        m = compute_metrics(stitch([w.test_result for w in wfn.windows], family))
        neighbors.append(
            {
                "params": combo,
                "oos_return_pct": m["total_return_pct"],
                "sharpe": m["sharpe"],
                "max_drawdown_pct": m["max_drawdown_pct"],
                "trades": m["trades"],
            }
        )

    windows = [
        {
            "window": w.window.number,
            "test_from": w.test_from.date().isoformat(),
            "test_to": w.test_to.date().isoformat(),
            "params": w.params,
            "train_return_pct": w.train_metrics["total_return_pct"] if w.train_metrics else None,
            "test_return_pct": w.test_metrics["total_return_pct"],
            "test_trades": w.test_metrics["trades"],
            "benchmark_return_pct": w.benchmark_metrics["total_return_pct"],
        }
        for w in wf.windows
    ]

    per_year = compare_periods(dev, cfg, strategy=family, params=spec["default"], by="year")
    res = FamilyResult(family, oos, bench, stress, summarize_walk_forward(wf), windows, neighbors, per_year)
    res.criteria = evaluate_criteria(res, p)
    return res


def evaluate_criteria(r: FamilyResult, p: Protocol) -> dict[str, dict[str, Any]]:
    o, b = r.oos, r.benchmark
    positive = sum(float(w["test_return_pct"]) > 0 for w in r.windows)
    pf = _pf(o)
    c_o, c_b = calmar(o), calmar(b)

    def crit(ok: bool, value: str, seuil: str) -> dict[str, Any]:
        return {"ok": bool(ok), "value": value, "threshold": seuil}

    return {
        "1_sharpe": crit(
            o["sharpe"] is not None
            and o["sharpe"] > p.min_sharpe
            and (b["sharpe"] is None or o["sharpe"] > b["sharpe"]),
            f"{o['sharpe']} (B&H {b['sharpe']})",
            f"> {p.min_sharpe} et > B&H",
        ),
        "2_drawdown": crit(
            float(o["max_drawdown_pct"]) < p.max_drawdown_pct, f"{o['max_drawdown_pct']} %", f"< {p.max_drawdown_pct} %"
        ),
        "3_profit_factor": crit(pf is not None and pf > p.min_profit_factor, f"{pf}", f"> {p.min_profit_factor}"),
        "4_trades": crit(o["trades"] >= p.min_trades, f"{o['trades']}", f"≥ {p.min_trades}"),
        "5_calmar": crit(c_o is not None and (c_b is None or c_o > c_b), f"{_r(c_o)} (B&H {_r(c_b)})", "> B&H"),
        "6_cost_stress": crit(
            float(r.oos_cost_stress["total_return_pct"]) > 0,
            f"{r.oos_cost_stress['total_return_pct']} %",
            "> 0 % avec coûts doublés",
        ),
        "7_regularity": crit(
            positive / len(r.windows) >= p.min_positive_windows,
            f"{positive}/{len(r.windows)} périodes positives",
            f"≥ {p.min_positive_windows:.0%}",
        ),
    }


def _r(x):
    return None if x is None else round(x, 3)


def verdict(r: FamilyResult) -> str:
    c = r.criteria
    first7 = all(c[k]["ok"] for k in c if not k.startswith("8"))
    if first7 and c.get("8_holdout_other_pairs", {}).get("ok"):
        return "Retenue"
    sharpe_beats = r.oos["sharpe"] is not None and (
        r.benchmark["sharpe"] is None or r.oos["sharpe"] > r.benchmark["sharpe"]
    )
    if all(c[k]["ok"] for k in ("3_profit_factor", "5_calmar", "6_cost_stress", "7_regularity")) and sharpe_beats:
        return "Prometteuse"
    return "Rejetée"


# --------------------------------------------------------------------------- #
# Critère 8 : réserve finale et autres paires (une seule fois)
# --------------------------------------------------------------------------- #


def frozen_params(family: str, dev: list[Candle], cfg, p: Protocol) -> dict[str, str] | None:
    """Paramètres choisis sur les `train_bars` dernières bougies de développement (même règle qu'une fenêtre)."""
    spec = PHASE3_FAMILIES[family]
    best = None
    start = max(0, len(dev) - p.train_bars)
    for combo in expand_grid(spec["grid"]):
        m = compute_metrics(run_backtest(dev, build_strategy(family, combo), cfg, start_index=start))
        if m["trades"] < p.min_train_trades:
            continue
        score = objective_value(m, p.objective)
        if best is None or score > best[0]:
            best = (score, combo)
    return best[1] if best else None


def holdout_check(
    family: str, btc: list[Candle], dev_len: int, others: dict[str, list[Candle]], cfg, p: Protocol
) -> dict[str, Any]:
    params = frozen_params(family, btc[:dev_len], cfg, p)
    if params is None:
        return {"ok": False, "params": None, "detail": "aucun paramètre ne passe le filtre d'apprentissage"}
    hold = compute_metrics(run_backtest(btc, build_strategy(family, params), cfg, start_index=dev_len))
    pairs = {}
    for pair, cs in others.items():
        m = compute_metrics(run_backtest(cs, build_strategy(family, params), cfg))
        pairs[pair] = {
            "return_pct": m["total_return_pct"],
            "sharpe": m["sharpe"],
            "trades": m["trades"],
            "max_drawdown_pct": m["max_drawdown_pct"],
        }
    ok = (
        float(hold["total_return_pct"]) > 0
        and hold["sharpe"] is not None
        and hold["sharpe"] > p.min_holdout_sharpe
        and len(pairs) == len(p.other_pairs)
        and all(float(v["return_pct"]) > 0 for v in pairs.values())
    )
    return {
        "ok": ok,
        "params": params,
        "holdout": {
            "from": btc[dev_len].ts.date().isoformat(),
            "return_pct": hold["total_return_pct"],
            "sharpe": hold["sharpe"],
            "trades": hold["trades"],
            "max_drawdown_pct": hold["max_drawdown_pct"],
        },
        "other_pairs": pairs,
        "trades_holdout_and_other_pairs": hold["trades"] + sum(v["trades"] for v in pairs.values()),
    }


def holdout_already_used(log: Path, family: str) -> bool:
    return log.is_file() and f"| {family} |" in log.read_text(encoding="utf-8")


def log_holdout(log: Path, family: str, result: dict[str, Any]) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    if not log.is_file():
        log.write_text(
            "# Phase 3 : journal d'utilisation de la réserve finale\n\n"
            "Chaque famille n'est évaluée qu'UNE fois sur la réserve (protocole, étape 7).\n\n"
            "| date (UTC) | famille | paramètres figés | réserve BTC | autres paires | critère 8 |\n"
            "|---|---|---|---|---|---|\n",
            encoding="utf-8",
        )
    h = result.get("holdout") or {}
    pairs = ", ".join(f"{k} {v['return_pct']} %" for k, v in (result.get("other_pairs") or {}).items())
    with log.open("a", encoding="utf-8") as fh:
        fh.write(
            f"| {datetime.now(UTC):%Y-%m-%d %H:%M} | {family} | {result.get('params')} | "
            f"{h.get('return_pct', '—')} % (Sharpe {h.get('sharpe', '—')}) | {pairs or '—'} | "
            f"{'oui' if result['ok'] else 'non'} |\n"
        )


# --------------------------------------------------------------------------- #
# Protocole complet
# --------------------------------------------------------------------------- #


def run_research(
    btc: list[Candle],
    others: dict[str, list[Candle]],
    cfg,
    p: Protocol,
    *,
    families: list[str] | None = None,
    holdout_log: Path | None = None,
    allow_holdout_rerun: bool = False,
    progress=None,
) -> dict[str, Any]:
    dev_len = sum(1 for c in btc if c.ts < p.dev_end)
    dev = btc[:dev_len]
    if dev_len < p.train_bars + p.test_bars or dev_len >= len(btc) - 1:
        raise ValueError("découpage impossible : pas assez de bougies en développement ou en réserve")
    results: list[FamilyResult] = []
    for family in families or list(PHASE3_FAMILIES):
        if family not in PHASE3_FAMILIES:
            raise ValueError(f"famille inconnue {family!r} (pré-inscrites : {', '.join(PHASE3_FAMILIES)})")
        if progress:
            progress(f"{family} : fenêtres glissantes, coûts doublés, voisins, années…")
        r = study_family(family, dev, cfg, p)
        if all(v["ok"] for v in r.criteria.values()):
            if holdout_log is not None and holdout_already_used(holdout_log, family) and not allow_holdout_rerun:
                r.criteria["8_holdout_other_pairs"] = {
                    "ok": False,
                    "value": "réserve déjà utilisée pour cette famille (voir journal)",
                    "threshold": "une seule évaluation",
                }
            else:
                if progress:
                    progress(f"{family} : critères 1 à 7 remplis → évaluation UNIQUE de la réserve finale")
                h = holdout_check(family, btc, dev_len, others, cfg, p)
                r.holdout = h
                if holdout_log is not None:
                    log_holdout(holdout_log, family, h)
                hd = h.get("holdout") or {}
                r.criteria["8_holdout_other_pairs"] = {
                    "ok": h["ok"],
                    "value": f"réserve {hd.get('return_pct')} % (Sharpe {hd.get('sharpe')}), "
                    + ", ".join(f"{k} {v['return_pct']} %" for k, v in (h.get("other_pairs") or {}).items()),
                    "threshold": f"réserve > 0 % et Sharpe > {p.min_holdout_sharpe} ; ETH et SOL > 0 %",
                }
        else:
            r.criteria["8_holdout_other_pairs"] = {
                "ok": False,
                "value": "non évalué",
                "threshold": "évalué seulement si 1 à 7 sont remplis",
            }
        r.verdict = verdict(r)
        results.append(r)

    retained = [r.family for r in results if r.verdict == "Retenue"]
    promising = [r.family for r in results if r.verdict == "Prometteuse"]
    if retained:
        conclusion = f"Retenue(s) pour la phase 4 : {', '.join(retained)}."
    elif promising:
        conclusion = (
            f"Aucune famille retenue. Prometteuse(s), à étudier SANS argent réel : {', '.join(promising)}. "
            "Les seuils ne seront pas relâchés."
        )
    else:
        conclusion = (
            "Aucune famille ne tient la route hors échantillon selon le protocole pré-inscrit. "
            "Conclusion honnête : pas de stratégie candidate à ce stade ; on ne relâche pas les seuils."
        )
    return {
        "generated_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "protocol": {k: (str(v) if isinstance(v, (Decimal, datetime)) else v) for k, v in p.__dict__.items()},
        "protocol_conforms": p.conforms(),
        "data": {
            "symbol": p.symbol,
            "first": btc[0].ts.date().isoformat(),
            "dev_end": dev[-1].ts.date().isoformat(),
            "holdout_from": btc[dev_len].ts.date().isoformat(),
            "last": btc[-1].ts.date().isoformat(),
            "dev_candles": dev_len,
            "holdout_candles": len(btc) - dev_len,
        },
        "families": [r.__dict__ for r in results],
        "conclusion": conclusion,
    }


# --------------------------------------------------------------------------- #
# Rapport
# --------------------------------------------------------------------------- #

CRITERIA_LABELS = {
    "1_sharpe": "1. Sharpe",
    "2_drawdown": "2. Drawdown max",
    "3_profit_factor": "3. Profit factor",
    "4_trades": "4. Trades",
    "5_calmar": "5. Calmar",
    "6_cost_stress": "6. Coûts doublés",
    "7_regularity": "7. Régularité",
    "8_holdout_other_pairs": "8. Réserve + autres paires",
}


def render_markdown(report: dict[str, Any]) -> str:
    fams = report["families"]
    d = report["data"]
    lines = ["# Phase 3 : rapport de validation des stratégies", ""]
    if not report["protocol_conforms"]:
        lines += [
            "> ⚠️ **NON CONFORME AU PROTOCOLE PRÉ-INSCRIT** : des valeurs ont été modifiées. "
            "Ce rapport ne peut pas servir de verdict.",
            "",
        ]
    lines += [
        f"Généré le {report['generated_utc']} (UTC). Protocole : `docs/phase3_preregistration.md`.",
        "",
        f"- Données : Bybit {d['symbol']} 1d, développement {d['first']} → {d['dev_end']} "
        f"({d['dev_candles']} bougies), réserve {d['holdout_from']} → {d['last']} ({d['holdout_candles']} bougies).",
        (
            f"- Période hors échantillon (périodes de test enchaînées) : "
            f"{str(fams[0]['walk_forward']['oos_from'])[:10]} → {str(fams[0]['walk_forward']['oos_to'])[:10]}, "
            f"{fams[0]['walk_forward']['windows']} périodes."
            if fams
            else "- Aucune famille étudiée."
        ),
        "- Tous les chiffres sont **hors échantillon** (périodes de test des fenêtres glissantes, capital "
        "enchaîné), frais et slippage compris, comparés au buy & hold sur les mêmes périodes.",
        "",
        "## Conclusion",
        "",
        f"**{report['conclusion']}**",
        "",
        "## Comparaison hors échantillon",
        "",
        "| | Rendement | CAGR | DD max | Sharpe | Sortino | Profit factor | Trades | Exposition | Coûts doublés |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    b = fams[0]["benchmark"] if fams else None
    if b:
        lines.append(
            f"| **buy & hold** | {b['total_return_pct']} % | {b['cagr_pct']} % | {b['max_drawdown_pct']} % | "
            f"{b['sharpe']} | {b['sortino']} | — | 1 par période | {b['exposure_pct']} % | — |"
        )
    for f in fams:
        o = f["oos"]
        lines.append(
            f"| {f['family']} | {o['total_return_pct']} % | {o['cagr_pct']} % | {o['max_drawdown_pct']} % | "
            f"{o['sharpe']} | {o['sortino']} | {o['profit_factor']} | {o['trades']} | {o['exposure_pct']} % | "
            f"{f['oos_cost_stress']['total_return_pct']} % |"
        )
    lines += [
        "",
        "## Critères (✅ rempli, ❌ non rempli)",
        "",
        "| Critère | " + " | ".join(f["family"] for f in fams) + " |",
        "|---|" + "---|" * len(fams),
    ]
    for key, label in CRITERIA_LABELS.items():
        cells = []
        for f in fams:
            c = f["criteria"][key]
            cells.append(f"{'✅' if c['ok'] else '❌'} {c['value']}")
        lines.append(f"| {label} (seuil : {fams[0]['criteria'][key]['threshold']}) | " + " | ".join(cells) + " |")
    lines.append("| **Verdict** | " + " | ".join(f"**{f['verdict']}**" for f in fams) + " |")
    for f in fams:
        w = f["walk_forward"]
        lines += [
            "",
            f"## {f['family']}",
            "",
            f"Rendement moyen par fenêtre : apprentissage {w['avg_train_return_pct']} % → test "
            f"{w['avg_test_return_pct']} % (un grand écart = suroptimisation).",
            "",
            "| # | Test | Paramètres retenus | Apprentissage | Test | Trades | Buy & hold |",
            "|---|---|---|---|---|---|---|",
        ]
        for x in f["windows"]:
            lines.append(
                f"| {x['window']} | {x['test_from']} → {x['test_to']} | {x['params']} | "
                f"{x['train_return_pct']} % | {x['test_return_pct']} % | {x['test_trades']} | "
                f"{x['benchmark_return_pct']} % |"
            )
        lines += [
            "",
            "Combinaisons voisines (chacune figée sur toutes les périodes de test) :",
            "",
            "| Paramètres | Rendement | Sharpe | DD max | Trades |",
            "|---|---|---|---|---|",
        ]
        for n in f["neighbors"]:
            lines.append(
                f"| {n['params']} | {n['oos_return_pct']} % | {n['sharpe']} | {n['max_drawdown_pct']} % | {n['trades']} |"
            )
        lines += [
            "",
            "Par année (paramètres par défaut, période de développement) :",
            "",
            "| Année | Stratégie | DD max | Trades | Buy & hold | Meilleure ? |",
            "|---|---|---|---|---|---|",
        ]
        for y in f["per_year"]:
            lines.append(
                f"| {y['period']} | {y['return_pct']} % | {y['max_drawdown_pct']} % | {y['trades']} | "
                f"{y['benchmark_return_pct']} % | {'oui' if y['beats_benchmark'] else 'non'} |"
            )
        if f["holdout"]:
            lines += [
                "",
                f"Réserve finale et autres paires (évaluation unique) : `{json.dumps(f['holdout'], ensure_ascii=False)}`",
            ]
    lines += [
        "",
        "## Limites",
        "",
        "- Une seule paire principale, environ 4,4 ans de développement et un seul cycle de marché.",
        "- 19 combinaisons testées : un bon résultat isolé peut être dû au hasard.",
        "- Le seuil de 200 trades toutes paires confondues reste exigé avant la phase 5.",
        "",
    ]
    return "\n".join(lines)


def save_report(report: dict[str, Any], out: Path) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    md, js = out / "research_report.md", out / "research_report.json"
    md.write_text(render_markdown(report), encoding="utf-8")
    js.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return {"markdown": md, "json": js}


__all__ = ["Protocol", "run_research", "save_report", "stitch"]
