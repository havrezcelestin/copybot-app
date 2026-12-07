"""Phase 3, protocole v3 : recherche large, chaque essai compté (docs/phase3_preregistration_v3.md).

Trois étapes, dans cet ordre, chacune refusée si la précédente n'est pas faite :
1. ``explore``  : chaque configuration de la grille est lancée sur le développement et inscrite au
   registre infalsifiable (``trials.py``) ;
2. ``finalize`` : critères F1 à F6 pour chaque essai (N = 19 essais v2 + tous les essais v3), au plus
   3 finalistes, gel dans ``docs/phase3_v3_finalists.md`` (aucun essai ne peut plus être ajouté) ;
3. ``holdout``  : chaque finaliste est lancé UNE fois sur la réserve ; rien n'est lu s'il n'y en a aucun.
"""

from __future__ import annotations

import hashlib
import json
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from copybot.backtest import allocation
from copybot.backtest.allocation import AllocationResult, run_allocation, v3_candidates
from copybot.backtest.inference import (
    daily_returns,
    dsr_from_stats,
    expected_max_sharpe,
    moments,
    paired_block_bootstrap,
    sharpe,
)
from copybot.backtest.models import Candle
from copybot.backtest.references import basket_buy_and_hold, vol_matched
from copybot.backtest.research_v2 import max_drawdown_pct
from copybot.backtest.trials import TrialRegistry

UTC = timezone.utc
HUNDRED = Decimal(100)
YEAR_DAYS = 365.25


@dataclass(frozen=True)
class ProtocolV3:
    exchange: str = "binance"
    symbols: tuple[str, ...] = ("BTC/USDT", "ETH/USDT", "SOL/USDT")
    timeframe: str = "1d"
    measure_start: datetime = datetime(2019, 8, 17, tzinfo=UTC)
    second_half: datetime = datetime(2022, 10, 9, tzinfo=UTC)
    dev_end: datetime = datetime(2025, 12, 1, tzinfo=UTC)
    holdout_end: datetime = datetime(2026, 12, 1, tzinfo=UTC)
    initial_capital: Decimal = Decimal(10000)
    fee_pct: Decimal = Decimal("0.1")
    slippage_bps: Decimal = Decimal(5)
    stress: int = 3
    v2_trials: int = 19
    min_dsr: float = 0.95
    max_p_value: float = 0.05
    max_dd_pct: float = 35.0
    max_dd_vs_basket: float = 0.60
    min_orders: int = 50
    max_finalists: int = 3
    holdout_min_sharpe: float = 0.5
    holdout_max_dd_pct: float = 35.0

    def conforms(self) -> bool:
        return self == ProtocolV3()


@dataclass(frozen=True)
class Engine:
    quantity_step: Decimal = Decimal("0.000001")
    min_notional: Decimal = Decimal(5)


@dataclass(frozen=True)
class Paths:
    docs: Path

    @property
    def prereg(self) -> Path:
        return self.docs / "phase3_preregistration_v3.md"

    @property
    def registry(self) -> Path:
        return self.docs / "results" / "phase3_v3_trials.jsonl"

    @property
    def finalists(self) -> Path:
        return self.docs / "phase3_v3_finalists.md"

    @property
    def holdout_log(self) -> Path:
        return self.docs / "phase3_v3_holdout_log.md"

    @property
    def v2_report(self) -> Path:
        return self.docs / "results" / "phase3_v2_research_report.json"

    @property
    def report(self) -> Path:
        return self.docs / "results" / "phase3_v3_report.md"


def code_sha256() -> str:
    """Empreinte du code des stratégies et du moteur d'allocation (gelée avec les finalistes)."""
    text = Path(allocation.__file__).read_text(encoding="utf-8").replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def candidates_by_key() -> dict[str, allocation.Allocation]:
    out = {}
    for c in v3_candidates():
        if c.key() in out:
            raise ValueError(f"configuration en double dans la grille : {c.key()}")
        out[c.key()] = c
    return out


def asset_starts(candles: dict[str, list[Candle]]) -> dict[str, datetime]:
    """Date de la 201e bougie de chaque paire (paire utilisable, section 2)."""
    return {s: cs[allocation.V3_MIN_HISTORY].ts for s, cs in candles.items() if len(cs) > allocation.V3_MIN_HISTORY}


def run(candles, strategy, p: ProtocolV3, engine: Engine, *, start, end, mult: int = 1) -> AllocationResult:
    return run_allocation(
        candles,
        strategy,
        start=start,
        end=end,
        initial_capital=p.initial_capital,
        fee_pct=p.fee_pct * mult,
        slippage_bps=p.slippage_bps * mult,
        quantity_step=engine.quantity_step,
        min_notional=engine.min_notional,
    )


def basket_values(candles, p: ProtocolV3, engine: Engine, *, start, end) -> list[Decimal]:
    b = basket_buy_and_hold(
        candles,
        start=start,
        end=end - timedelta(days=1),
        initial_capital=p.initial_capital,
        taker_fee_pct=p.fee_pct,
        slippage_bps=p.slippage_bps,
        quantity_step=engine.quantity_step,
        asset_starts=asset_starts(candles),
    )
    return [p.initial_capital, *b.values]


def stats(values: list[Decimal]) -> dict[str, Any]:
    rets = daily_returns(values)
    years = len(rets) / YEAR_DAYS
    growth = float(values[-1] / values[0])
    flat = len(set(rets)) <= 1
    mean, sd, skew, kurt = (0.0, 0.0, 0.0, 3.0) if flat else moments(rets)
    return {
        "return_pct": float((values[-1] / values[0] - 1) * HUNDRED),
        "cagr_pct": (growth ** (1 / years) - 1) * 100 if years > 0 and growth > 0 else None,
        "max_drawdown_pct": float(max_drawdown_pct(values)),
        "sharpe": sharpe(rets),
        "daily_sharpe": mean / sd if sd > 0 else 0.0,
        "skewness": skew,
        "kurtosis": kurt,
        "days": len(rets),
    }


def half_sharpes(res: AllocationResult, split: datetime) -> tuple[float, float]:
    rets = daily_returns(res.values)
    times = res.times[1:]  # rendement k : clôture de la date times[k]
    first = [r for r, t in zip(rets, times) if t < split]
    second = [r for r, t in zip(rets, times) if t >= split]
    return sharpe(first), sharpe(second)


# --------------------------------------------------------------------------- #
# 1. Exploration
# --------------------------------------------------------------------------- #


def evaluate_trial(dev, strategy, p: ProtocolV3, engine: Engine) -> dict[str, Any]:
    res = run(dev, strategy, p, engine, start=p.measure_start, end=p.dev_end)
    stressed = run(dev, strategy, p, engine, start=p.measure_start, end=p.dev_end, mult=p.stress)
    h1, h2 = half_sharpes(res, p.second_half)
    return {
        "family": strategy.family,
        "params": strategy.params(),
        **stats(res.values),
        "orders": res.orders,
        "return_x3_pct": float((stressed.values[-1] / stressed.values[0] - 1) * HUNDRED),
        "sharpe_half1": h1,
        "sharpe_half2": h2,
    }


def explore(dev, p: ProtocolV3, engine: Engine, paths: Paths, progress=None) -> list[dict[str, Any]]:
    if paths.finalists.is_file():
        raise ValueError("finalistes déjà gelés : le registre est fermé, aucun essai ne peut être ajouté")
    _check_dev(dev, p)
    reg = TrialRegistry(paths.registry)
    done = reg.keys()
    for key, strategy in candidates_by_key().items():
        if key in done:
            continue
        if progress:
            progress(f"essai {len(done) + 1} : {key}")
        reg.append(key, evaluate_trial(dev, strategy, p, engine))
        done.add(key)
    return reg.verify()


def _check_dev(dev, p: ProtocolV3) -> None:
    for s, cs in dev.items():
        if any(c.ts >= p.dev_end for c in cs):
            raise ValueError(f"{s} : des bougies de la réserve finale ont été fournies pour le développement")
    missing = [s for s in p.symbols if len(dev.get(s, [])) < 2]
    if missing:
        raise ValueError(f"bougies manquantes pour {', '.join(missing)}")


# --------------------------------------------------------------------------- #
# 2. Critères F1 à F6 et gel des finalistes
# --------------------------------------------------------------------------- #


def v2_daily_sharpes(paths: Paths, p: ProtocolV3) -> list[float]:
    rep = json.loads(paths.v2_report.read_text(encoding="utf-8"))
    out = [x["daily_sharpe"] for f in rep["families"] for x in f["frozen"]]
    if len(out) != p.v2_trials:
        raise ValueError(f"{len(out)} essais v2 trouvés au lieu de {p.v2_trials}")
    return out


def judge(dev, p: ProtocolV3, engine: Engine, paths: Paths) -> dict[str, Any]:
    reg = TrialRegistry(paths.registry)
    records = reg.verify()
    if not records:
        raise ValueError("registre vide : lancez d'abord l'exploration")
    trials = v2_daily_sharpes(paths, p) + [r["data"]["daily_sharpe"] for r in records]
    n_trials, var = len(trials), statistics.variance(trials)
    sr0 = expected_max_sharpe(var, n_trials)
    strategies = candidates_by_key()
    basket = basket_values(dev, p, engine, start=p.measure_start, end=p.dev_end)
    bstats = stats(basket)
    rows = []
    for r in records:
        d = r["data"]
        res = run(dev, strategies[r["key"]], p, engine, start=p.measure_start, end=p.dev_end)
        if len(res.values) != len(basket):
            raise ValueError(f"{r['key']} : calendriers de la stratégie et du panier différents")
        vm = vol_matched(basket, res.values, p.initial_capital)
        boot = paired_block_bootstrap(daily_returns(res.values), daily_returns(vm.values))
        try:
            dsr = dsr_from_stats(d["daily_sharpe"], sr0, d["skewness"], d["kurtosis"], d["days"])
        except ValueError:
            dsr = 0.0
        dd_limit = min(p.max_dd_pct, p.max_dd_vs_basket * bstats["max_drawdown_pct"])
        crit = {
            "F1": dsr >= p.min_dsr,
            "F2": boot.observed_diff > 0 and boot.p_value < p.max_p_value,
            "F3": d["max_drawdown_pct"] <= dd_limit,
            "F4": d["return_x3_pct"] > 0,
            "F5": d["sharpe_half1"] > 0 and d["sharpe_half2"] > 0,
            "F6": d["orders"] >= p.min_orders,
        }
        rows.append(
            {
                "n": r["n"],
                "key": r["key"],
                "data": d,
                "dsr": dsr,
                "p_value": boot.p_value,
                "vol_matched_sharpe": boot.reference_sharpe,
                "vol_matched_weight": str(vm.weight),
                "criteria": crit,
                "passed": all(crit.values()),
            }
        )
    eligible = sorted((x for x in rows if x["passed"]), key=lambda x: (-x["dsr"], x["n"]))
    return {
        "n_trials": n_trials,
        "v3_trials": len(records),
        "trials_variance": var,
        "sr0_daily": sr0,
        "registry_head": records[-1]["hash"],
        "code_sha256": code_sha256(),
        "basket": bstats,
        "rows": rows,
        "finalists": [x["key"] for x in eligible[: p.max_finalists]],
    }


def freeze(judgement: dict[str, Any], paths: Paths) -> None:
    if paths.finalists.is_file():
        raise ValueError("finalistes déjà gelés")
    fin = judgement["finalists"]
    lines = [
        "# Protocole v3 : finalistes gelés",
        "",
        f"Gel du {datetime.now(UTC):%Y-%m-%d %H:%M} (UTC), AVANT toute lecture de la réserve finale.",
        "",
        f"- Essais comptés : **{judgement['n_trials']}** (19 v2 + {judgement['v3_trials']} v3).",
        f"- Dernier maillon du registre : `{judgement['registry_head']}`",
        f"- Empreinte du code des stratégies (`backtest/allocation.py`) : `{judgement['code_sha256']}`",
        "",
    ]
    if fin:
        lines += ["## Finalistes", ""] + [f"- `{k}`" for k in fin]
    else:
        lines += [
            "## Aucun finaliste",
            "",
            "Aucune configuration ne remplit F1 à F6 : **la réserve finale n'est pas lue**.",
        ]
    paths.finalists.write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_freeze(paths: Paths) -> dict[str, Any]:
    text = paths.finalists.read_text(encoding="utf-8")

    def after(label):
        line = next(x for x in text.splitlines() if x.startswith(label))
        return line.split("`")[-2]  # dernière valeur entre accents graves de la ligne

    return {
        "registry_head": after("- Dernier maillon du registre"),
        "code_sha256": after("- Empreinte du code"),
        "finalists": [x.split("`")[1] for x in text.splitlines() if x.startswith("- `")],
    }


# --------------------------------------------------------------------------- #
# 3. Réserve finale (une seule fois)
# --------------------------------------------------------------------------- #


def holdout(all_candles, p: ProtocolV3, engine: Engine, paths: Paths) -> list[dict[str, Any]]:
    if not paths.finalists.is_file():
        raise ValueError("finalistes non gelés : la réserve ne peut pas être lue")
    fz = read_freeze(paths)
    if TrialRegistry(paths.registry).head() != fz["registry_head"]:
        raise ValueError("le registre a changé depuis le gel : réserve refusée")
    if code_sha256() != fz["code_sha256"]:
        raise ValueError("le code des stratégies a changé depuis le gel : réserve refusée")
    if not fz["finalists"]:
        raise ValueError("aucun finaliste : la réserve n'est pas lue (section 5, point 3)")
    log = paths.holdout_log
    used = log.read_text(encoding="utf-8") if log.is_file() else ""
    strategies = candidates_by_key()
    out = []
    basket = basket_values(all_candles, p, engine, start=p.dev_end, end=p.holdout_end)
    for key in fz["finalists"]:
        if f"| `{key}` |" in used:
            raise ValueError(f"{key} : réserve déjà utilisée (voir {log.name})")
        res = run(all_candles, strategies[key], p, engine, start=p.dev_end, end=p.holdout_end)
        st = stats(res.values)
        vm = stats(vol_matched(basket, res.values, p.initial_capital).values)
        crit = {
            "H1": st["return_pct"] > 0,
            "H2": st["sharpe"] >= p.holdout_min_sharpe,
            "H3": st["max_drawdown_pct"] <= p.holdout_max_dd_pct,
            "H4": st["sharpe"] > vm["sharpe"],
        }
        out.append({"key": key, "stats": st, "vol_matched": vm, "criteria": crit, "validated": all(crit.values())})
    if not log.is_file():
        log.write_text(
            "# Protocole v3 : journal de la réserve finale\n\n"
            "Une seule évaluation par finaliste (section 5).\n\n"
            "| date (UTC) | finaliste | rendement | Sharpe | DD max | Sharpe vol. égale | validée |\n"
            "|---|---|---|---|---|---|---|\n",
            encoding="utf-8",
        )
    with log.open("a", encoding="utf-8") as fh:
        for x in out:
            s = x["stats"]
            fh.write(
                f"| {datetime.now(UTC):%Y-%m-%d %H:%M} | `{x['key']}` | {s['return_pct']:.2f} % | {s['sharpe']:.3f} | "
                f"{s['max_drawdown_pct']:.2f} % | {x['vol_matched']['sharpe']:.3f} | {'oui' if x['validated'] else 'non'} |\n"
            )
    return out


# --------------------------------------------------------------------------- #
# Rapport
# --------------------------------------------------------------------------- #


def render_markdown(j: dict[str, Any], p: ProtocolV3) -> str:
    rows = sorted(j["rows"], key=lambda x: -x["dsr"])
    b = j["basket"]
    lines = [
        "# Phase 3, protocole v3 : rapport de l'exploration",
        "",
        f"Généré le {datetime.now(UTC):%Y-%m-%d %H:%M} (UTC). Protocole : `docs/phase3_preregistration_v3.md`.",
        "" if p.conforms() else "\n> ⚠️ **NON CONFORME AU PROTOCOLE PRÉ-INSCRIT.**\n",
        f"- Période de mesure : {p.measure_start.date()} → {(p.dev_end - timedelta(days=1)).date()}, Binance 1d, "
        "BTC, ETH, SOL, frais 0,1 % et slippage 5 pb.",
        f"- Essais comptés : **{j['n_trials']}** (19 v2 + {j['v3_trials']} v3). Sharpe journalier que le hasard "
        f"seul atteindrait en moyenne avec autant d'essais : **{j['sr0_daily']:.4f}** "
        f"(≈ {j['sr0_daily'] * YEAR_DAYS**0.5:.2f} annualisé).",
        f"- B&H panier : rendement {b['return_pct']:.1f} %, Sharpe {b['sharpe']:.3f}, DD max {b['max_drawdown_pct']:.1f} %.",
        "",
        "## Finalistes",
        "",
        ("Finalistes gelés : " + ", ".join(f"`{k}`" for k in j["finalists"]))
        if j["finalists"]
        else "**Aucune configuration ne remplit F1 à F6. La réserve finale n'est pas lue.**",
        "",
        "## Tous les essais (classés par Sharpe dégonflé)",
        "",
        "| # | Configuration | Rendement | DD max | Sharpe | Vol. égale | p | DSR | ×3 | Moitiés | Ordres | F1-F6 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for x in rows:
        d = x["data"]
        marks = "".join("✓" if v else "✗" for v in x["criteria"].values())
        lines.append(
            f"| {x['n']} | `{x['key']}` | {d['return_pct']:.1f} % | {d['max_drawdown_pct']:.1f} % | {d['sharpe']:.3f} | "
            f"{x['vol_matched_sharpe']:.3f} | {x['p_value']:.3f} | {x['dsr']:.3f} | {d['return_x3_pct']:.1f} % | "
            f"{d['sharpe_half1']:.2f} / {d['sharpe_half2']:.2f} | {d['orders']} | {marks} |"
        )
    lines += [
        "",
        "F1 Sharpe dégonflé ≥ 0,95 · F2 Sharpe > volatilité égale (p < 0,05) · F3 DD ≤ 35 % et ≤ 60 % du panier · "
        "F4 rendement > 0 avec coûts ×3 · F5 Sharpe > 0 dans chaque moitié · F6 ≥ 50 ordres.",
        "",
    ]
    return "\n".join(lines)
