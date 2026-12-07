"""Phase 3, protocole v2 : exécution de la pré-inscription multi-cycles (docs/phase3_preregistration_v2.md).

Annexes appliquées : A1 (moteur de portefeuille), A2 (statistiques, références), A3 (déroulement).

Pour chaque famille, sur la période de développement seulement :
1. fenêtres glissantes du portefeuille (paramètres choisis sur l'apprentissage, ≥ 10 trades) ;
2. références sur les mêmes périodes : B&H panier, B&H panier à volatilité égale, régimes ;
3. coûts ×2 et ×3 (toute la procédure refaite) ; combinaisons figées (stabilité, Sharpe dégonflé) ;
4. critères 1 à 9 ; critère 10 (réserve finale) SEULEMENT si 1 à 9 sont remplis, une seule fois
   par famille. Les bougies de la réserve ne sont lues qu'à ce moment-là (``load_holdout``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from copybot.backtest.inference import (
    V2_MAX_P_VALUE,
    V2_MIN_DSR,
    V2_TRIALS,
    daily_returns,
    deflated_sharpe,
    moments,
    paired_block_bootstrap,
    sharpe,
)
from copybot.backtest.models import Candle
from copybot.backtest.portfolio import V2_LIMITS, PortfolioBacktester, PortfolioResult
from copybot.backtest.references import basket_buy_and_hold, period_return, regime_check, vol_matched
from copybot.backtest.strategy import build_strategy
from copybot.backtest.swing import PHASE3_FAMILIES
from copybot.backtest.walkforward import _Flat, expand_grid, make_windows

UTC = timezone.utc
HUNDRED = Decimal(100)
YEAR_DAYS = 365.25


@dataclass(frozen=True)
class ProtocolV2:
    """Valeurs pré-inscrites (sections 0 à 4 et annexe A3). Toute autre valeur rend le rapport NON CONFORME."""

    exchange: str = "binance"
    symbols: tuple[str, ...] = ("BTC/USDT", "ETH/USDT", "SOL/USDT")  # aussi l'ordre de priorité
    timeframe: str = "1d"
    dev_end: datetime = datetime(2025, 12, 1, tzinfo=UTC)  # 1re date de la réserve finale
    holdout_end: datetime = datetime(2026, 12, 1, tzinfo=UTC)  # exclue
    initial_capital: Decimal = Decimal(10000)
    train_bars: int = 730
    test_bars: int = 182
    step_bars: int = 182
    min_train_trades: int = 10
    fee_pct: Decimal = Decimal("0.1")
    slippage_bps: Decimal = Decimal(5)
    stress_multipliers: tuple[int, ...] = (2, 3)
    max_dd_vs_basket: Decimal = Decimal("0.60")
    max_dd_pct: Decimal = Decimal(35)
    min_profit_factor: float = 1.2
    min_trades: int = 100
    min_stable_share: Decimal = Decimal(2) / Decimal(3)
    min_holdout_sharpe: float = 0.5

    def conforms(self) -> bool:
        return self == ProtocolV2()


@dataclass(frozen=True)
class Costs:
    fee_pct: Decimal
    slippage_bps: Decimal

    def times(self, k: int) -> Costs:
        return Costs(self.fee_pct * k, self.slippage_bps * k)


@dataclass(frozen=True)
class Engine:
    """Réglages techniques venant de config/settings.toml (annexe A3, point 4)."""

    quantity_step: Decimal = Decimal("0.000001")
    min_notional: Decimal = Decimal(5)


# --------------------------------------------------------------------------- #
# Un passage du portefeuille
# --------------------------------------------------------------------------- #


def run_portfolio(
    candles: dict[str, list[Candle]],
    family: str,
    params: dict[str, str] | None,
    *,
    pairs: list[str],
    start: datetime,
    end: datetime,
    capital: Decimal,
    costs: Costs,
    engine: Engine,
) -> PortfolioResult:
    """Portefeuille sur [start, end[ : l'historique avant ``start`` sert aux indicateurs, rien après ``end``."""
    data = {s: [c for c in candles[s] if c.ts < end] for s in pairs}
    factory = (lambda _s: build_strategy(family, params)) if params is not None else (lambda _s: _Flat())
    return PortfolioBacktester(
        data,
        factory,
        timeframe="1d",
        initial_capital=capital,
        taker_fee_pct=costs.fee_pct,
        maker_fee_pct=costs.fee_pct,
        slippage_bps=costs.slippage_bps,
        quantity_step=engine.quantity_step,
        min_notional=engine.min_notional,
        close_at_end=True,
        start=start,
        priority=pairs,
        limits=V2_LIMITS,
    ).run()


def curve_values(r: PortfolioResult) -> list[Decimal]:
    return [p.equity for p in r.curve]


def choose_params(
    candles, family, *, pairs, start, end, capital, costs, engine, min_trades
) -> tuple[dict[str, str] | None, float | None, int | None]:
    """Règle d'apprentissage : meilleur Sharpe du portefeuille avec ≥ ``min_trades`` ; à égalité, le premier."""
    best = None
    for combo in expand_grid(PHASE3_FAMILIES[family]["grid"]):
        r = run_portfolio(
            candles, family, combo, pairs=pairs, start=start, end=end, capital=capital, costs=costs, engine=engine
        )
        if len(r.trades) < min_trades:
            continue
        score = sharpe(daily_returns(curve_values(r)))
        if best is None or score > best[1]:
            best = (combo, score, len(r.trades))
    return best if best else (None, None, None)


# --------------------------------------------------------------------------- #
# Fenêtres glissantes du portefeuille
# --------------------------------------------------------------------------- #


@dataclass
class Period:
    number: int
    train_from: datetime
    test_from: datetime
    test_to: datetime  # dernière date de test (incluse)
    pairs: list[str]
    params: dict[str, str] | None
    train_sharpe: float | None
    train_trades: int | None
    result: PortfolioResult
    values: list[Decimal]
    basket_values: list[Decimal] | None = None


def calendar(candles: dict[str, list[Candle]], end: datetime) -> list[datetime]:
    return sorted({c.ts for cs in candles.values() for c in cs if c.ts < end})


def walk_forward_v2(
    candles: dict[str, list[Candle]],
    family: str,
    p: ProtocolV2,
    costs: Costs,
    engine: Engine,
    *,
    fixed: dict[str, str] | None = None,
    with_basket: bool = False,
) -> list[Period]:
    """Fenêtres glissantes (annexe A3, points 1 à 3). ``fixed`` : combinaison figée, sans sélection ni minimum."""
    dates = calendar(candles, p.dev_end)
    windows = make_windows(len(dates), p.train_bars, p.test_bars, p.step_bars)
    capital = basket_capital = p.initial_capital
    out: list[Period] = []
    for w in windows:
        train_from, test_from = dates[w.train_start], dates[w.test_start]
        test_to = dates[w.test_end - 1]
        end = dates[w.test_end] if w.test_end < len(dates) else p.dev_end
        pairs = [s for s in p.symbols if candles.get(s) and candles[s][0].ts <= train_from]
        if fixed is None:
            params, score, n = choose_params(
                candles,
                family,
                pairs=pairs,
                start=train_from,
                end=test_from,
                capital=p.initial_capital,
                costs=costs,
                engine=engine,
                min_trades=p.min_train_trades,
            )
        else:
            params, score, n = fixed, None, None
        test = run_portfolio(
            candles, family, params, pairs=pairs, start=test_from, end=end, capital=capital, costs=costs, engine=engine
        )
        values = curve_values(test)
        period = Period(w.number, train_from, test_from, test_to, pairs, params, score, n, test, values)
        if with_basket:
            basket = basket_buy_and_hold(
                {s: candles[s] for s in pairs},
                start=test_from,
                end=test_to,
                initial_capital=basket_capital,
                taker_fee_pct=costs.fee_pct,
                slippage_bps=costs.slippage_bps,
                quantity_step=engine.quantity_step,
            )
            period.basket_values = [basket_capital, *basket.values]
            if len(period.basket_values) != len(values):
                raise ValueError(f"période {w.number} : calendriers du panier et du portefeuille différents")
            basket_capital = basket.final_equity
        capital = test.final_equity
        out.append(period)
    return out


def stitch(chunks: list[list[Decimal]]) -> list[Decimal]:
    """Courbes de périodes enchaînées : le 1er point d'une période est le dernier de la précédente."""
    out = list(chunks[0])
    for c in chunks[1:]:
        out.extend(c[1:])
    return out


def max_drawdown_pct(values: list[Decimal]) -> Decimal:
    peak, worst = values[0], Decimal(0)
    for v in values:
        peak = max(peak, v)
        worst = max(worst, (peak - v) / peak * HUNDRED)
    return worst


def curve_stats(values: list[Decimal]) -> dict[str, Any]:
    rets = daily_returns(values)
    years = len(rets) / YEAR_DAYS
    growth = float(values[-1] / values[0])
    cagr = (growth ** (1 / years) - 1) * 100 if years > 0 and growth > 0 else None
    dd = max_drawdown_pct(values)
    return {
        "return_pct": float((values[-1] / values[0] - 1) * HUNDRED),
        "cagr_pct": cagr,
        "max_drawdown_pct": float(dd),
        "sharpe": sharpe(rets),
        "calmar": cagr / float(dd) if cagr is not None and dd > 0 else None,
        "days": len(rets),
    }


def profit_factor(periods: list[Period]) -> tuple[float | None, int]:
    pnl = [t.trade.pnl for x in periods for t in x.result.trades]
    win = sum((v for v in pnl if v > 0), Decimal(0))
    loss = -sum((v for v in pnl if v <= 0), Decimal(0))
    if not pnl:
        return None, 0
    return (float(win / loss) if loss > 0 else float("inf")), len(pnl)


# --------------------------------------------------------------------------- #
# Étude d'une famille
# --------------------------------------------------------------------------- #


@dataclass
class FamilyStudy:
    family: str
    periods: list[Period]
    strategy_values: list[Decimal]
    basket_values: list[Decimal]
    vol_matched_values: list[Decimal]
    stress: dict[int, list[Decimal]]
    frozen: dict[str, dict[str, Any]]  # combinaison → statistiques hors échantillon
    criteria: dict[str, dict[str, Any]] = field(default_factory=dict)
    holdout: dict[str, Any] | None = None
    verdict: str = ""


def combo_key(combo: dict[str, str]) -> str:
    return ", ".join(f"{k}={v}" for k, v in combo.items())


def study_family(candles, family: str, p: ProtocolV2, engine: Engine, progress=None) -> FamilyStudy:
    base = Costs(p.fee_pct, p.slippage_bps)
    say = progress or (lambda _m: None)
    say(f"{family} : fenêtres glissantes et références")
    periods = walk_forward_v2(candles, family, p, base, engine, with_basket=True)
    strat = stitch([x.values for x in periods])
    basket = stitch([x.basket_values for x in periods])
    vm_chunks, vm_capital = [], p.initial_capital
    for x in periods:
        vm = vol_matched(x.basket_values, x.values, vm_capital)
        vm_chunks.append(vm.values)
        vm_capital = vm.values[-1]
    stress = {}
    for k in p.stress_multipliers:
        say(f"{family} : coûts ×{k}")
        stress[k] = stitch([x.values for x in walk_forward_v2(candles, family, p, base.times(k), engine)])
    frozen = {}
    for combo in expand_grid(PHASE3_FAMILIES[family]["grid"]):
        say(f"{family} : combinaison figée {combo_key(combo)}")
        fx = walk_forward_v2(candles, family, p, base, engine, fixed=combo)
        values = stitch([x.values for x in fx])
        st = curve_stats(values)
        mean, sd, _, _ = moments(daily_returns(values)) if st["sharpe"] != 0 else (0.0, 0.0, 0.0, 0.0)
        frozen[combo_key(combo)] = {
            "params": combo,
            "return_pct": st["return_pct"],
            "sharpe": st["sharpe"],
            "daily_sharpe": mean / sd if sd > 0 else 0.0,
            "max_drawdown_pct": st["max_drawdown_pct"],
            "trades": sum(len(x.result.trades) for x in fx),
        }
    return FamilyStudy(family, periods, strat, basket, stitch(vm_chunks), stress, frozen)


def evaluate(study: FamilyStudy, p: ProtocolV2, trial_sharpes: list[float]) -> dict[str, dict[str, Any]]:
    """Critères 1 à 9 (section 4 et annexes A2, A3)."""
    s, b = curve_stats(study.strategy_values), curve_stats(study.basket_values)
    rs, rv = daily_returns(study.strategy_values), daily_returns(study.vol_matched_values)
    boot = paired_block_bootstrap(rs, rv)
    pf, n_trades = profit_factor(study.periods)
    regimes = regime_check([(period_return(x.values), period_return(x.basket_values)) for x in study.periods])
    stable = sum(v["return_pct"] > 0 for v in study.frozen.values())
    dsr = deflated_sharpe(rs, trial_sharpes, n_trials=V2_TRIALS) if len(set(rs)) > 1 else None
    dd_limit = min(Decimal(str(b["max_drawdown_pct"])) * p.max_dd_vs_basket, p.max_dd_pct)

    def crit(ok, value, threshold):
        return {"ok": bool(ok), "value": value, "threshold": threshold}

    def r3(x):
        return None if x is None else round(x, 3)

    return {
        "1_sharpe_vs_vol_matched": crit(
            boot.passed,
            f"Sharpe {r3(boot.strategy_sharpe)} contre {r3(boot.reference_sharpe)} (p = {boot.p_value:.4f})",
            f"> B&H panier à volatilité égale, p < {V2_MAX_P_VALUE}",
        ),
        "2_drawdown": crit(
            Decimal(str(s["max_drawdown_pct"])) <= dd_limit,
            f"{s['max_drawdown_pct']:.2f} % (panier {b['max_drawdown_pct']:.2f} %)",
            f"≤ 60 % du panier et ≤ {p.max_dd_pct} %",
        ),
        "3_profit_factor": crit(
            pf is not None and pf > p.min_profit_factor, f"{r3(pf)} sur {n_trades} trades", f"> {p.min_profit_factor}"
        ),
        "4_trades": crit(n_trades >= p.min_trades, f"{n_trades}", f"≥ {p.min_trades}"),
        "5_calmar": crit(
            s["calmar"] is not None and (b["calmar"] is None or s["calmar"] > b["calmar"]),
            f"{r3(s['calmar'])} (panier {r3(b['calmar'])})",
            "> B&H panier",
        ),
        "6_cost_stress": crit(
            all(v[-1] > v[0] for v in study.stress.values()),
            ", ".join(f"×{k} : {float((v[-1] / v[0] - 1) * HUNDRED):.2f} %" for k, v in study.stress.items()),
            "> 0 % avec coûts ×2 et ×3",
        ),
        "7_regimes": crit(
            regimes.passed,
            "; ".join(
                f"{x.regime} {x.periods} pér. : {float(x.strategy_return * HUNDRED):.1f} % "
                f"(panier {float(x.basket_return * HUNDRED):.1f} %)"
                for x in regimes.summaries.values()
            )
            + f" — {regimes.reason}",
            "baissier : perte < 50 % du panier ; haussier : ≥ 30 % de son gain",
        ),
        "8_stability": crit(
            Decimal(stable) / Decimal(len(study.frozen)) >= p.min_stable_share,
            f"{stable}/{len(study.frozen)} combinaisons positives",
            "≥ 2/3",
        ),
        "9_deflated_sharpe": crit(
            dsr is not None and dsr.passed,
            f"{dsr.dsr:.4f} (SR jour {dsr.sharpe:.4f}, SR0 {dsr.sr0:.4f})" if dsr else "indéfini (aucun rendement)",
            f"≥ {V2_MIN_DSR}",
        ),
    }


def verdict(criteria: dict[str, dict[str, Any]]) -> str:
    ok = {k.split("_")[0]: v["ok"] for k, v in criteria.items()}
    if all(ok.get(str(i)) for i in range(1, 11)):
        return "Retenue"
    if all(ok.get(i) for i in ("1", "3", "5", "6", "8")):
        return "Prometteuse"
    return "Rejetée"


# --------------------------------------------------------------------------- #
# Critère 10 : réserve finale (une seule fois par famille)
# --------------------------------------------------------------------------- #


def holdout_check(all_candles, family: str, p: ProtocolV2, engine: Engine) -> dict[str, Any]:
    base = Costs(p.fee_pct, p.slippage_bps)
    dates = calendar(all_candles, p.dev_end)
    train_from = dates[-p.train_bars]
    pairs = [s for s in p.symbols if all_candles.get(s) and all_candles[s][0].ts <= train_from]
    params, score, n = choose_params(
        all_candles,
        family,
        pairs=pairs,
        start=train_from,
        end=p.dev_end,
        capital=p.initial_capital,
        costs=base,
        engine=engine,
        min_trades=p.min_train_trades,
    )
    if params is None:
        return {"ok": False, "params": None, "detail": "aucune combinaison n'atteint 10 trades en apprentissage"}
    r = run_portfolio(
        all_candles,
        family,
        params,
        pairs=pairs,
        start=p.dev_end,
        end=p.holdout_end,
        capital=p.initial_capital,
        costs=base,
        engine=engine,
    )
    st = curve_stats(curve_values(r))
    return {
        "ok": st["return_pct"] > 0 and st["sharpe"] > p.min_holdout_sharpe,
        "params": params,
        "from": r.start.date().isoformat(),
        "to": r.curve[-1].time.date().isoformat(),
        "return_pct": round(st["return_pct"], 2),
        "sharpe": round(st["sharpe"], 3),
        "max_drawdown_pct": round(st["max_drawdown_pct"], 2),
        "trades": len(r.trades),
    }


def holdout_already_used(log: Path, family: str) -> bool:
    return log.is_file() and f"| {family} |" in log.read_text(encoding="utf-8")


def log_holdout(log: Path, family: str, h: dict[str, Any]) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    if not log.is_file():
        log.write_text(
            "# Protocole v2 : journal d'utilisation de la réserve finale\n\n"
            "Chaque famille n'est évaluée qu'UNE fois sur la réserve (critère 10, annexe A3 point 9).\n\n"
            "| date (UTC) | famille | paramètres figés | rendement | Sharpe | trades | critère 10 |\n"
            "|---|---|---|---|---|---|---|\n",
            encoding="utf-8",
        )
    with log.open("a", encoding="utf-8") as fh:
        fh.write(
            f"| {datetime.now(UTC):%Y-%m-%d %H:%M} | {family} | {h.get('params')} | {h.get('return_pct', '—')} % | "
            f"{h.get('sharpe', '—')} | {h.get('trades', '—')} | {'oui' if h['ok'] else 'non'} |\n"
        )


# --------------------------------------------------------------------------- #
# Protocole complet
# --------------------------------------------------------------------------- #


def run_research_v2(
    dev_candles: dict[str, list[Candle]],
    p: ProtocolV2,
    engine: Engine,
    *,
    load_holdout: Callable[[], dict[str, list[Candle]]] | None = None,
    holdout_log: Path | None = None,
    families: list[str] | None = None,
    progress=None,
) -> dict[str, Any]:
    """``dev_candles`` ne doit contenir AUCUNE bougie de la réserve : c'est vérifié."""
    for s, cs in dev_candles.items():
        if any(c.ts >= p.dev_end for c in cs):
            raise ValueError(f"{s} : des bougies de la réserve finale ont été fournies pour le développement")
    missing = [s for s in p.symbols if len(dev_candles.get(s, [])) < 2]
    if missing:
        raise ValueError(f"bougies manquantes pour {', '.join(missing)}")
    chosen = families or list(PHASE3_FAMILIES)
    for f in chosen:
        if f not in PHASE3_FAMILIES:
            raise ValueError(f"famille inconnue {f!r} (pré-inscrites : {', '.join(PHASE3_FAMILIES)})")

    # Les 19 combinaisons figées sont nécessaires au Sharpe dégonflé : toutes les familles sont étudiées.
    studies = {f: study_family(dev_candles, f, p, engine, progress) for f in PHASE3_FAMILIES}
    trial_sharpes = [v["daily_sharpe"] for s in studies.values() for v in s.frozen.values()]
    if len(trial_sharpes) != V2_TRIALS:
        raise ValueError(f"{len(trial_sharpes)} combinaisons au lieu de {V2_TRIALS}")

    results = []
    holdout_candles = None
    for f in chosen:
        st = studies[f]
        st.criteria = evaluate(st, p, trial_sharpes)
        if all(v["ok"] for v in st.criteria.values()):
            if holdout_log is not None and holdout_already_used(holdout_log, f):
                st.criteria["10_holdout"] = {
                    "ok": False,
                    "value": "réserve déjà utilisée pour cette famille (voir journal)",
                    "threshold": "une seule évaluation",
                }
            elif load_holdout is None:
                st.criteria["10_holdout"] = {"ok": False, "value": "réserve non fournie", "threshold": "—"}
            else:
                if progress:
                    progress(f"{f} : critères 1 à 9 remplis → évaluation UNIQUE de la réserve finale")
                holdout_candles = holdout_candles or load_holdout()
                h = holdout_check(holdout_candles, f, p, engine)
                st.holdout = h
                if holdout_log is not None:
                    log_holdout(holdout_log, f, h)
                st.criteria["10_holdout"] = {
                    "ok": h["ok"],
                    "value": f"{h.get('return_pct')} % (Sharpe {h.get('sharpe')}, {h.get('trades')} trades)",
                    "threshold": f"> 0 % et Sharpe > {p.min_holdout_sharpe}",
                }
        else:
            st.criteria["10_holdout"] = {
                "ok": False,
                "value": "non évaluée",
                "threshold": "seulement si 1 à 9 sont remplis",
            }
        st.verdict = verdict(st.criteria)
        results.append(st)

    retained = [s.family for s in results if s.verdict == "Retenue"]
    promising = [s.family for s in results if s.verdict == "Prometteuse"]
    if retained:
        conclusion = f"Retenue(s) : {', '.join(retained)}. Prochaine étape : phase 4, sans argent réel."
    elif promising:
        conclusion = (
            f"Aucune famille retenue. Prometteuse(s), à suivre SANS argent réel : {', '.join(promising)}. "
            "Les seuils ne seront pas relâchés."
        )
    else:
        conclusion = (
            "Aucune famille ne tient la route hors échantillon selon le protocole v2 pré-inscrit. "
            "Conclusion honnête : pas de stratégie candidate ; on ne relâche pas les seuils."
        )
    return build_report(results, studies, p, dev_candles, conclusion, holdout_read=holdout_candles is not None)


def build_report(results, studies, p, dev_candles, conclusion, *, holdout_read: bool) -> dict[str, Any]:
    first = results[0].periods if results else []
    fams = []
    for s in results:
        fams.append(
            {
                "family": s.family,
                "oos": curve_stats(s.strategy_values),
                "basket": curve_stats(s.basket_values),
                "vol_matched": curve_stats(s.vol_matched_values),
                "trades": sum(len(x.result.trades) for x in s.periods),
                "stress": {f"x{k}": float((v[-1] / v[0] - 1) * HUNDRED) for k, v in s.stress.items()},
                "periods": [
                    {
                        "number": x.number,
                        "test_from": x.test_from.date().isoformat(),
                        "test_to": x.test_to.date().isoformat(),
                        "pairs": x.pairs,
                        "params": x.params,
                        "train_sharpe": None if x.train_sharpe is None else round(x.train_sharpe, 3),
                        "train_trades": x.train_trades,
                        "test_return_pct": float(period_return(x.values) * HUNDRED),
                        "test_trades": len(x.result.trades),
                        "basket_return_pct": float(period_return(x.basket_values) * HUNDRED),
                    }
                    for x in s.periods
                ],
                "frozen": list(s.frozen.values()),
                "criteria": s.criteria,
                "holdout": s.holdout,
                "verdict": s.verdict,
            }
        )
    return {
        "generated_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "protocol": {k: (str(v) if isinstance(v, (Decimal, datetime)) else v) for k, v in p.__dict__.items()},
        "protocol_conforms": p.conforms(),
        "data": {
            s: {"first": cs[0].ts.date().isoformat(), "last": cs[-1].ts.date().isoformat(), "candles": len(cs)}
            for s, cs in dev_candles.items()
        },
        "oos_from": first[0].test_from.date().isoformat() if first else None,
        "oos_to": first[-1].test_to.date().isoformat() if first else None,
        "test_periods": len(first),
        "holdout_read": holdout_read,
        "families": fams,
        "conclusion": conclusion,
    }


# --------------------------------------------------------------------------- #
# Rapport
# --------------------------------------------------------------------------- #

LABELS = {
    "1_sharpe_vs_vol_matched": "1. Sharpe contre panier à volatilité égale",
    "2_drawdown": "2. Drawdown maximal",
    "3_profit_factor": "3. Profit factor",
    "4_trades": "4. Trades",
    "5_calmar": "5. Calmar",
    "6_cost_stress": "6. Coûts ×2 et ×3",
    "7_regimes": "7. Régimes",
    "8_stability": "8. Stabilité",
    "9_deflated_sharpe": "9. Sharpe dégonflé",
    "10_holdout": "10. Réserve finale",
}


def _f(x, nd=2):
    return "—" if x is None else f"{x:.{nd}f}"


def render_markdown(report: dict[str, Any]) -> str:
    fams = report["families"]
    lines = ["# Phase 3, protocole v2 : rapport de validation", ""]
    if not report["protocol_conforms"]:
        lines += ["> ⚠️ **NON CONFORME AU PROTOCOLE PRÉ-INSCRIT** : ce rapport ne peut pas servir de verdict.", ""]
    lines += [
        f"Généré le {report['generated_utc']} (UTC). Protocole : `docs/phase3_preregistration_v2.md` "
        "(annexes A1 à A3).",
        "",
        "- Données de développement (Binance, 1d) : "
        + ", ".join(f"{s} {d['first']} → {d['last']} ({d['candles']} bougies)" for s, d in report["data"].items())
        + ".",
        f"- Hors échantillon : {report['oos_from']} → {report['oos_to']}, {report['test_periods']} périodes de test "
        "de 182 jours, capital enchaîné, frais et slippage compris.",
        f"- Réserve finale (déc. 2025 → nov. 2026) : {'LUE pour au moins une famille' if report['holdout_read'] else 'non lue'}.",
        "",
        "## Conclusion",
        "",
        f"**{report['conclusion']}**",
        "",
        "## Résultats hors échantillon (portefeuille BTC, ETH, SOL)",
        "",
        "| | Rendement | CAGR | DD max | Sharpe | Calmar | Trades | Coûts ×2 | Coûts ×3 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    if fams:  # le panier est le même pour toutes les familles ; la volatilité égale est donnée par famille
        b = fams[0]["basket"]
        lines.append(
            f"| **B&H panier** | {_f(b['return_pct'])} % | {_f(b['cagr_pct'])} % | {_f(b['max_drawdown_pct'])} % | "
            f"{_f(b['sharpe'], 3)} | {_f(b['calmar'], 3)} | — | — | — |"
        )
    for f in fams:
        o = f["oos"]
        lines.append(
            f"| {f['family']} | {_f(o['return_pct'])} % | {_f(o['cagr_pct'])} % | {_f(o['max_drawdown_pct'])} % | "
            f"{_f(o['sharpe'], 3)} | {_f(o['calmar'], 3)} | {f['trades']} | {_f(f['stress']['x2'])} % | "
            f"{_f(f['stress']['x3'])} % |"
        )
    lines += [
        "",
        "## Critères (✅ rempli, ❌ non rempli)",
        "",
        "| Critère | Seuil | " + " | ".join(f["family"] for f in fams) + " |",
        "|---|---|" + "---|" * len(fams),
    ]
    for key, label in LABELS.items():
        if not fams:
            break
        cells = [f"{'✅' if f['criteria'][key]['ok'] else '❌'} {f['criteria'][key]['value']}" for f in fams]
        lines.append(f"| {label} | {fams[0]['criteria'][key]['threshold']} | " + " | ".join(cells) + " |")
    if fams:
        lines.append("| **Verdict** | | " + " | ".join(f"**{f['verdict']}**" for f in fams) + " |")
    for f in fams:
        vm = f["vol_matched"]
        lines += [
            "",
            f"## {f['family']}",
            "",
            f"Référence à volatilité égale : rendement {_f(vm['return_pct'])} %, Sharpe {_f(vm['sharpe'], 3)}, "
            f"DD max {_f(vm['max_drawdown_pct'])} %.",
            "",
            "| # | Test | Paires | Paramètres | Sharpe appr. | Trades appr. | Test | Trades | Panier |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for x in f["periods"]:
            lines.append(
                f"| {x['number']} | {x['test_from']} → {x['test_to']} | {len(x['pairs'])} | {x['params']} | "
                f"{_f(x['train_sharpe'], 3)} | {x['train_trades'] if x['train_trades'] is not None else '—'} | "
                f"{_f(x['test_return_pct'])} % | {x['test_trades']} | {_f(x['basket_return_pct'])} % |"
            )
        lines += [
            "",
            "Combinaisons figées sur toutes les périodes de test :",
            "",
            "| Paramètres | Rendement | Sharpe | DD max | Trades |",
            "|---|---|---|---|---|",
        ]
        for n in f["frozen"]:
            lines.append(
                f"| {n['params']} | {_f(n['return_pct'])} % | {_f(n['sharpe'], 3)} | {_f(n['max_drawdown_pct'])} % | "
                f"{n['trades']} |"
            )
        if f["holdout"]:
            lines += ["", f"Réserve finale (évaluation unique) : `{json.dumps(f['holdout'], ensure_ascii=False)}`"]
    lines += [
        "",
        "## Limites",
        "",
        "- BTC, ETH et SOL sont très corrélées : la diversification est faible.",
        "- Biais du survivant : ces actifs existent encore et ont réussi.",
        "- Même réussi, ce protocole ne garantit aucun résultat futur.",
        "",
    ]
    return "\n".join(lines)


def save_report(report: dict[str, Any], out: Path) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    md, js = out / "research_v2_report.md", out / "research_v2_report.json"
    md.write_text(render_markdown(report), encoding="utf-8")
    js.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return {"markdown": md, "json": js}


__all__ = ["Costs", "Engine", "ProtocolV2", "run_research_v2", "save_report"]
