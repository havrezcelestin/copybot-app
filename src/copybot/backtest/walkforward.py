"""Validation en fenêtres glissantes (« walk-forward ») et comparaison par périodes.

Fenêtres glissantes
-------------------
L'historique est découpé en fenêtres successives ::

    |---- apprentissage ----|-- test --|
               |---- apprentissage ----|-- test --|
                          |---- apprentissage ----|-- test --|

Pour chaque fenêtre :
1. chaque jeu de paramètres de la grille est backtesté sur la période d'**apprentissage** ;
2. le meilleur selon l'objectif (Sharpe par défaut), avec un nombre minimal de trades,
   est retenu, **sans jamais regarder la période de test** ;
3. il est appliqué à la période de **test**, que la stratégie n'a jamais vue.
   Les bougies qui précèdent servent d'échauffement des indicateurs, sans trader.

Les périodes de test se suivent sans se chevaucher et le capital passe de l'une à la
suivante : leur enchaînement donne une courbe de capital « hors échantillon », la seule
qui compte pour juger une stratégie. On la compare au buy & hold sur exactement les mêmes
périodes. Un grand écart entre résultats d'apprentissage et de test signale une
suroptimisation.

Comparaison par périodes
------------------------
L'historique est découpé par année, semestre, trimestre ou en N parts égales. La stratégie
et le buy & hold sont backtestés indépendamment sur chaque période (même capital de départ),
pour voir si un résultat global ne dépend que d'une seule période favorable.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from copybot.backtest.engine import BacktestResult, run_backtest
from copybot.backtest.metrics import compute_metrics
from copybot.backtest.models import HUNDRED, Candle
from copybot.backtest.strategy import BuyAndHold, build_strategy

OBJECTIVES = ("sharpe", "return", "calmar")


# --------------------------------------------------------------------------- #
# Grille de paramètres
# --------------------------------------------------------------------------- #


def parse_grid(items: list[str] | None) -> dict[str, list[str]]:
    """[« fast=10,20 », « slow=50,100 »] -> {"fast": ["10", "20"], "slow": ["50", "100"]}."""
    grid: dict[str, list[str]] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"grille attendue au format nom=v1,v2 : {item!r}")
        k, v = item.split("=", 1)
        values = [x.strip() for x in v.split(",") if x.strip()]
        if not values:
            raise ValueError(f"aucune valeur pour {k!r}")
        grid[k.strip()] = values
    return grid


def expand_grid(grid: dict[str, list[str]], fixed: dict[str, str] | None = None) -> list[dict[str, str]]:
    keys = list(grid)
    combos = [dict(zip(keys, values)) for values in itertools.product(*(grid[k] for k in keys))] or [{}]
    return [{**(fixed or {}), **c} for c in combos]


def objective_value(m: dict[str, Any], objective: str) -> float:
    if objective == "sharpe":
        return m["sharpe"] if m["sharpe"] is not None else -math.inf
    if objective == "return":
        return float(m["total_return_pct"])
    if objective == "calmar":
        dd = float(m["max_drawdown_pct"])
        cagr = m["cagr_pct"]
        if cagr is None:
            return -math.inf
        return cagr / dd if dd > 0 else (math.inf if cagr > 0 else -math.inf)
    raise ValueError(f"objectif inconnu {objective!r} (possibles : {', '.join(OBJECTIVES)})")


# --------------------------------------------------------------------------- #
# Fenêtres glissantes
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Window:
    number: int
    train_start: int  # index de la 1re bougie d'apprentissage
    test_start: int  # = fin (exclue) de l'apprentissage
    test_end: int  # fin exclue du test


def make_windows(n: int, train_bars: int, test_bars: int, step_bars: int | None = None) -> list[Window]:
    if train_bars < 2 or test_bars < 2:
        raise ValueError("apprentissage et test doivent contenir au moins 2 bougies")
    step = step_bars or test_bars
    if step < test_bars:
        raise ValueError("le pas ne peut pas être plus petit que le test (fenêtres de test superposées)")
    windows, start, k = [], 0, 1
    while start + train_bars + test_bars <= n:
        windows.append(Window(k, start, start + train_bars, start + train_bars + test_bars))
        start += step
        k += 1
    if not windows:
        raise ValueError(f"pas assez de bougies ({n}) pour {train_bars} d'apprentissage + {test_bars} de test")
    return windows


@dataclass
class WindowResult:
    window: Window
    train_from: datetime
    test_from: datetime
    test_to: datetime
    params: dict[str, str] | None  # None : aucun jeu n'a atteint le nombre minimal de trades
    train_score: float | None
    train_metrics: dict[str, Any] | None
    test_metrics: dict[str, Any]
    benchmark_metrics: dict[str, Any]
    test_result: BacktestResult
    benchmark_result: BacktestResult
    candidates: int


@dataclass
class WalkForwardResult:
    strategy: str
    objective: str
    min_trades: int
    train_bars: int
    test_bars: int
    initial_capital: Decimal
    windows: list[WindowResult] = field(default_factory=list)

    @property
    def final_equity(self) -> Decimal:
        return self.windows[-1].test_result.final_equity

    @property
    def benchmark_final_equity(self) -> Decimal:
        return self.windows[-1].benchmark_result.final_equity


class _Flat(BuyAndHold):
    """Aucune action : utilisée quand aucun paramètre ne passe le filtre (on reste en cash)."""

    name = "flat"

    def on_candle(self, ctx):
        return None


def walk_forward(
    candles: list[Candle],
    cfg,
    *,
    strategy: str,
    grid: dict[str, list[str]],
    fixed: dict[str, str] | None = None,
    train_bars: int,
    test_bars: int,
    step_bars: int | None = None,
    objective: str = "sharpe",
    min_trades: int = 1,
) -> WalkForwardResult:
    if objective not in OBJECTIVES:
        raise ValueError(f"objectif inconnu {objective!r} (possibles : {', '.join(OBJECTIVES)})")
    combos = expand_grid(grid, fixed)
    for params in combos:  # erreurs de paramètres signalées avant tout calcul
        build_strategy(strategy, params)
    windows = make_windows(len(candles), train_bars, test_bars, step_bars)
    out = WalkForwardResult(strategy, objective, min_trades, train_bars, test_bars, cfg.initial_capital)
    capital = bench_capital = cfg.initial_capital

    for w in windows:
        train_slice = candles[: w.test_start]  # jamais une bougie de la période de test
        best: tuple[float, dict[str, str], dict[str, Any]] | None = None
        for params in combos:
            r = run_backtest(train_slice, build_strategy(strategy, params), cfg, start_index=w.train_start)
            m = compute_metrics(r)
            if m["trades"] < min_trades:
                continue
            score = objective_value(m, objective)
            if best is None or score > best[0]:  # à égalité, le premier jeu de la grille l'emporte
                best = (score, params, m)

        test_slice = candles[: w.test_end]
        chosen = build_strategy(strategy, best[1]) if best else _Flat()
        test = run_backtest(test_slice, chosen, cfg, start_index=w.test_start, initial_capital=capital)
        bench = run_backtest(test_slice, BuyAndHold(), cfg, start_index=w.test_start, initial_capital=bench_capital)
        capital, bench_capital = test.final_equity, bench.final_equity
        out.windows.append(
            WindowResult(
                window=w,
                train_from=candles[w.train_start].ts,
                test_from=candles[w.test_start].ts,
                test_to=test.end,
                params=best[1] if best else None,
                train_score=best[0] if best else None,
                train_metrics=best[2] if best else None,
                test_metrics=compute_metrics(test),
                benchmark_metrics=compute_metrics(bench),
                test_result=test,
                benchmark_result=bench,
                candidates=len(combos),
            )
        )
    return out


def summarize_walk_forward(r: WalkForwardResult) -> dict[str, Any]:
    """Synthèse hors échantillon : capital enchaîné, drawdown, comparaison au buy & hold."""
    curve = [p.equity for w in r.windows for p in w.test_result.equity_curve]
    bench_curve = [p.equity for w in r.windows for p in w.benchmark_result.equity_curve]

    def max_dd(values):
        peak, worst = values[0], Decimal(0)
        for v in values:
            peak = max(peak, v)
            worst = max(worst, (peak - v) / peak * HUNDRED)
        return worst

    test_returns = [float(w.test_metrics["total_return_pct"]) for w in r.windows]
    train_returns = [float(w.train_metrics["total_return_pct"]) for w in r.windows if w.train_metrics]
    beat = sum(
        float(w.test_metrics["total_return_pct"]) > float(w.benchmark_metrics["total_return_pct"]) for w in r.windows
    )
    trades = sum(w.test_metrics["trades"] for w in r.windows)
    q = Decimal("0.01")
    return {
        "strategy": r.strategy,
        "objective": r.objective,
        "windows": len(r.windows),
        "train_bars": r.train_bars,
        "test_bars": r.test_bars,
        "oos_from": r.windows[0].test_from.isoformat(),
        "oos_to": r.windows[-1].test_to.isoformat(),
        "initial_capital": str(r.initial_capital),
        "oos_final_equity": str(r.final_equity.quantize(q)),
        "oos_return_pct": str(((r.final_equity / r.initial_capital - 1) * HUNDRED).quantize(q)),
        "oos_max_drawdown_pct": str(max_dd(curve).quantize(q)),
        "oos_trades": trades,
        "benchmark_final_equity": str(r.benchmark_final_equity.quantize(q)),
        "benchmark_return_pct": str(((r.benchmark_final_equity / r.initial_capital - 1) * HUNDRED).quantize(q)),
        "benchmark_max_drawdown_pct": str(max_dd(bench_curve).quantize(q)),
        "windows_beating_benchmark": beat,
        "avg_train_return_pct": round(sum(train_returns) / len(train_returns), 2) if train_returns else None,
        "avg_test_return_pct": round(sum(test_returns) / len(test_returns), 2),
        "windows_without_params": sum(w.params is None for w in r.windows),
    }


# --------------------------------------------------------------------------- #
# Comparaison par périodes
# --------------------------------------------------------------------------- #


def _period_key(t: datetime, by: str) -> str:
    if by == "year":
        return f"{t.year}"
    if by == "half":
        return f"{t.year}-S{1 if t.month <= 6 else 2}"
    if by == "quarter":
        return f"{t.year}-T{(t.month - 1) // 3 + 1}"
    raise ValueError(f"découpage inconnu {by!r} (year, half, quarter ou un nombre de parts)")


def split_periods(candles: list[Candle], by: str) -> list[tuple[str, int, int]]:
    """Liste de (libellé, index de début, index de fin exclu)."""
    n = len(candles)
    if by.isdigit():
        parts = int(by)
        if parts < 1 or n // parts < 2:
            raise ValueError("trop de parts pour le nombre de bougies")
        bounds = [round(i * n / parts) for i in range(parts + 1)]
        return [(f"part {i + 1}/{parts}", bounds[i], bounds[i + 1]) for i in range(parts)]
    periods, start = [], 0
    for i in range(1, n + 1):
        if i == n or _period_key(candles[i].ts, by) != _period_key(candles[start].ts, by):
            periods.append((_period_key(candles[start].ts, by), start, i))
            start = i
    return [p for p in periods if p[2] - p[1] >= 2]


def compare_periods(
    candles: list[Candle], cfg, *, strategy: str, params: dict[str, str] | None = None, by: str = "year"
) -> list[dict[str, Any]]:
    rows = []
    for label, a, b in split_periods(candles, by):
        sl = candles[:b]  # les bougies précédentes servent d'échauffement, jamais les suivantes
        m = compute_metrics(run_backtest(sl, build_strategy(strategy, params), cfg, start_index=a))
        bh = compute_metrics(run_backtest(sl, BuyAndHold(), cfg, start_index=a))
        rows.append(
            {
                "period": label,
                "from": candles[a].ts.isoformat(),
                "candles": b - a,
                "return_pct": m["total_return_pct"],
                "max_drawdown_pct": m["max_drawdown_pct"],
                "sharpe": m["sharpe"],
                "trades": m["trades"],
                "exposure_pct": m["exposure_pct"],
                "benchmark_return_pct": bh["total_return_pct"],
                "benchmark_max_drawdown_pct": bh["max_drawdown_pct"],
                "beats_benchmark": float(m["total_return_pct"]) > float(bh["total_return_pct"]),
            }
        )
    return rows
