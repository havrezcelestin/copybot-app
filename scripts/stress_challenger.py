"""Stress-tests du challenger horaire (diagnostic, PAS une sélection).

Uniquement sur la période de développement (1er juillet 2019 → 30 novembre 2025) : la réserve
entrevue n'est jamais lue. Le challenger reste figé quoi qu'il arrive ici : les variantes servent à
voir si le résultat tient quand on bouge un peu les hypothèses, pas à choisir un meilleur réglage.

Usage : python scripts/stress_challenger.py   →  docs/results/challenger_stress.md
"""

from __future__ import annotations

import statistics
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from copybot.backtest import intraday as it  # noqa: E402
from copybot.backtest import intraday_limit as il  # noqa: E402
from copybot.backtest import research_v4 as r4  # noqa: E402
from copybot.backtest import research_v5 as r5  # noqa: E402
from copybot.backtest.inference import daily_returns, sharpe  # noqa: E402
from copybot.backtest.report import load_candles  # noqa: E402
from copybot.backtest.research_v2 import max_drawdown_pct  # noqa: E402
from copybot.data.store import CandleStore  # noqa: E402

UTC = timezone.utc
DAY = timedelta(days=1)
P = r5.ProtocolV5()
ENGINE = r5.Engine()
BASE = it.Intraday("ema_cross", "1h", (("fast", 24), ("slow", 96)), True)
OUT = ROOT / "docs" / "results" / "challenger_stress.md"


def load() -> r4.Market:
    with CandleStore(ROOT / "data" / "market.duckdb", read_only=True) as st:
        hourly = {
            s: [c for c in load_candles(st, "binance", s, "1h", start=P.data_start) if c.ts + timedelta(hours=1) <= P.dev_end]
            for s in P.symbols
        }
        daily = {s: [c for c in load_candles(st, "binance", s, "1d") if c.ts + DAY <= P.dev_end] for s in P.symbols}
    r4._check(r4.Market({"1h": hourly}, daily), P, P.dev_end)  # garde-fou : rien après le 30 novembre 2025
    return r4.Market({"1h": hourly}, daily)


def run(m, strat=BASE, *, fee=P.fee_pct, start=P.measure_start, end=P.dev_end, symbols=None, engine=il.run_intraday_limit):
    bars = m.bars["1h"] if symbols is None else {s: m.bars["1h"][s] for s in symbols}
    return engine(
        bars,
        m.daily,
        strat,
        start=start,
        end=end,
        initial_capital=P.initial_capital,
        fee_pct=fee,
        slippage_bps=P.slippage_bps,
        quantity_step=ENGINE.quantity_step,
        min_notional=ENGINE.min_notional,
        usable_from=r4.usable_from(m.daily),
    )


def line(res) -> tuple[float, float, float, float]:
    v = res.values
    years = (len(v) - 1) / 365.25
    ret = float(v[-1] / v[0] - 1) * 100
    cagr = (float(v[-1] / v[0]) ** (1 / years) - 1) * 100
    return ret, cagr, float(max_drawdown_pct(v)), sharpe(daily_returns(v))


def fmt(res) -> str:
    ret, cagr, dd, sh = line(res)
    return f"{ret:+,.0f} % | {cagr:+.1f} % | −{dd:.1f} % | {sh:.2f} | {res.orders}"


class Delayed(it.Intraday):
    """Même règle, signaux exécutés une bougie plus tard (latence d'une heure)."""

    def signals(self, bars, daily, regime):
        s = super().signals(bars, daily, regime)
        sh = lambda a: np.concatenate([[False], a[:-1]])  # noqa: E731
        return it.Signals(sh(s.enter), sh(s.exit), s.max_hold, s.flat_at_day_end)


def strict_fill_engine(gap: Decimal):
    """Ordre limite exécuté seulement si le prix passe la limite d'au moins ``gap`` (file d'attente pessimiste)."""

    def engine(bars, daily, strat, **kw):
        # ouverture et clôture restent vraies ; seuls les extrêmes, qui décident des exécutions, sont rognés
        fixed = {
            s: [
                replace(c, low=min(c.low * (1 + gap), c.open, c.close), high=max(c.high * (1 - gap), c.open, c.close))
                for c in cs
            ]
            for s, cs in bars.items()
        }
        return il.run_intraday_limit(fixed, daily, strat, **kw)

    return engine


def yearly(res, basket):
    rows = []
    by_year: dict[int, list[int]] = {}
    for k, d in enumerate(res.days):
        by_year.setdefault((d - DAY).year, []).append(k)
    for y, ks in sorted(by_year.items()):
        a, b = max(ks[0] - 1, 0), ks[-1]
        if b <= a:
            continue
        bot = float(res.values[b] / res.values[a] - 1) * 100
        mkt = float(basket[b] / basket[a] - 1) * 100
        dd = float(max_drawdown_pct(res.values[a : b + 1]))
        rows.append(f"| {y} | {bot:+.1f} % | {mkt:+.1f} % | −{dd:.1f} % |")
    return rows


def worst_drawdown(res):
    v = [float(x) for x in res.values]
    peak_i, best = 0, (0.0, 0, 0)
    for i, x in enumerate(v):
        if x > v[peak_i]:
            peak_i = i
        dd = 1 - x / v[peak_i]
        if dd > best[0]:
            best = (dd, peak_i, i)
    dd, a, b = best
    rec = next((j for j in range(b, len(v)) if v[j] >= v[a]), None)
    d = lambda k: (res.days[k] - DAY).date()  # noqa: E731
    return dd * 100, d(a), d(b), (d(rec) if rec else None), ((rec - a) if rec else None)


def one_year_odds(res, draws=5000, seed=7):
    """Bootstrap par blocs de 30 jours : distribution du rendement sur 365 jours."""
    r = np.array(daily_returns(res.values))
    rng = np.random.default_rng(seed)
    n, block, out = len(r), 30, []
    for _ in range(draws):
        idx = np.concatenate([np.arange(s, s + block) % n for s in rng.integers(0, n, 13)])[:365]
        out.append((np.prod(1 + r[idx]) - 1) * 100)
    out = np.array(out)
    return float(np.mean(out < 0) * 100), float(np.percentile(out, 5)), float(np.median(out)), float(np.percentile(out, 95))


def main() -> None:
    m = load()
    base = run(m)
    basket = r5.basket_values(m, P, ENGINE, start=P.measure_start, end=P.dev_end)
    L = [
        "# Challenger horaire : stress-tests et points faibles",
        "",
        f"Généré le {datetime.now(UTC):%Y-%m-%d %H:%M} (UTC) par `scripts/stress_challenger.py`.",
        "",
        "**Diagnostic, pas une sélection.** Période de développement seulement (1er juillet 2019 → "
        "30 novembre 2025) ; la réserve entrevue n'est pas lue. Le challenger reste figé "
        f"(`{BASE.key()}`, ordres limites, frais 0,075 %), quels que soient les résultats ci-dessous.",
        "",
        "Colonnes : rendement total | par an | pire chute | Sharpe | ordres.",
        "",
        "## 1. Référence",
        "",
        "| | rendement | par an | pire chute | Sharpe | ordres |",
        "|---|---|---|---|---|---|",
        f"| challenger | {fmt(base)} |",
        f"| acheter et garder | {float(basket[-1] / basket[0] - 1) * 100:+,.0f} % | | −{float(max_drawdown_pct(basket)):.1f} % | "
        f"{sharpe(daily_returns(basket)):.2f} | |",
        "",
        "## 2. Année par année",
        "",
        "| année | challenger | acheter et garder | pire chute dans l'année |",
        "|---|---|---|---|",
        *yearly(base, basket),
        "",
    ]
    dd, a, b, rec, length = worst_drawdown(base)
    L += [
        "## 3. Pire passage",
        "",
        f"- Pire chute : **−{dd:.1f} %**, du sommet du {a} au creux du {b}.",
        f"- Retour au sommet : {rec} ({length} jours après le sommet)." if rec else "- Pas encore revenu au sommet.",
        "",
    ]
    loss, p5, med, p95 = one_year_odds(base)
    L += [
        "## 4. Une année au hasard (bootstrap par blocs de 30 jours, 5 000 tirages)",
        "",
        f"- Probabilité de finir une année en perte : **{loss:.0f} %**.",
        f"- 1 année sur 20 fait pire que **{p5:+.0f} %** ; médiane {med:+.0f} % ; 1 sur 20 fait mieux que {p95:+.0f} %.",
        "- Ces chiffres supposent que l'avenir ressemble à 2019-2025, ce qui n'est pas garanti.",
        "",
        "## 5. Une seule crypto à la fois (tout le capital dessus)",
        "",
        "| crypto | rendement | par an | pire chute | Sharpe | ordres |",
        "|---|---|---|---|---|---|",
    ]
    for s in P.symbols:
        L.append(f"| {s} | {fmt(run(m, symbols=[s]))} |")
    L += ["", "## 6. Frais (le point le plus sensible)", "", "| frais par ordre | rendement | par an | pire chute | Sharpe | ordres |", "|---|---|---|---|---|---|"]
    for f in ("0", "0.05", "0.075", "0.1", "0.15", "0.2", "0.3"):
        L.append(f"| {f} % | {fmt(run(m, fee=Decimal(f)))} |")
    L += ["", "## 7. Réglages voisins (le résultat tient-il si on bouge un peu ?)", "", "| rapide / lente | rendement | par an | pire chute | Sharpe | ordres |", "|---|---|---|---|---|---|"]
    for f, s in ((12, 48), (16, 64), (20, 80), (24, 96), (30, 120), (36, 144), (48, 192), (24, 72), (24, 144)):
        L.append(f"| {f} / {s} | {fmt(run(m, it.Intraday('ema_cross', '1h', (('fast', f), ('slow', s)), True)))} |")
    L += ["", "## 8. Filtre BTC", "", "| moyenne du filtre | rendement | par an | pire chute | Sharpe | ordres |", "|---|---|---|---|---|---|"]
    keep = it.REGIME_SMA
    try:
        for n in (30, 40, 50, 75, 100, 200):
            it.REGIME_SMA = n
            L.append(f"| {n} jours | {fmt(run(m))} |")
    finally:
        it.REGIME_SMA = keep
    L.append(f"| sans filtre | {fmt(run(m, it.Intraday('ema_cross', '1h', (('fast', 24), ('slow', 96)), False)))} |")
    L += [
        "",
        "## 9. Exécution plus difficile",
        "",
        "| hypothèse | rendement | par an | pire chute | Sharpe | ordres |",
        "|---|---|---|---|---|---|",
        f"| ordres au marché (0,1 % + 5 pb, comme v4) | {fmt(run(m, fee=Decimal('0.1'), engine=it.run_intraday))} |",
        f"| signal exécuté 1 heure plus tard | {fmt(run(m, Delayed('ema_cross', '1h', (('fast', 24), ('slow', 96)), True)))} |",
        f"| limite exécutée seulement si dépassée de 0,05 % | {fmt(run(m, engine=strict_fill_engine(Decimal('0.0005'))))} |",
        f"| limite exécutée seulement si dépassée de 0,2 % | {fmt(run(m, engine=strict_fill_engine(Decimal('0.002'))))} |",
        "",
        "## 10. Date de départ",
        "",
        "| départ (jusqu'au 30 nov. 2025) | rendement | par an | pire chute | Sharpe | ordres |",
        "|---|---|---|---|---|---|",
    ]
    for y in (2019, 2020, 2021, 2022, 2023, 2024):
        start = datetime(y, 7, 1, tzinfo=UTC)
        L.append(f"| 1er juillet {y} | {fmt(run(m, start=start))} |")
    OUT.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"Rapport : {OUT}")
    _ = statistics  # noqa


if __name__ == "__main__":
    main()
