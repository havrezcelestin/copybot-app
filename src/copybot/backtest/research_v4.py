"""Phase 3, protocole v4 : day trading et nouvelles idées (docs/phase3_preregistration_v4.md).

Mêmes trois étapes que v3, chacune refusée si la précédente n'est pas faite :
``explore`` (registre infalsifiable), ``finalize`` (F1 à F6, N = 19 + 77 + essais v4, gel),
``holdout`` (réserve entrevue, une seule fois, rien n'est lu sans finaliste).
"""

from __future__ import annotations

import hashlib
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from copybot.backtest import intraday
from copybot.backtest.inference import (
    daily_returns,
    dsr_from_stats,
    expected_max_sharpe,
    paired_block_bootstrap,
    sharpe,
)
from copybot.backtest.intraday import IntradayResult, run_intraday, v4_candidates
from copybot.backtest.models import Candle
from copybot.backtest.references import basket_buy_and_hold, vol_matched
from copybot.backtest.research_v3 import Paths as PathsV3
from copybot.backtest.research_v3 import stats, v2_daily_sharpes
from copybot.backtest.trials import TrialRegistry

UTC = timezone.utc
DAY = timedelta(days=1)
HUNDRED = Decimal(100)
MIN_DAILY_HISTORY = 200  # une paire est utilisable à partir de sa 201e bougie journalière


@dataclass(frozen=True)
class ProtocolV4:
    exchange: str = "binance"
    symbols: tuple[str, ...] = ("BTC/USDT", "ETH/USDT", "SOL/USDT")
    timeframes: tuple[str, ...] = ("1h", "15m")
    data_start: datetime = datetime(2019, 1, 1, tzinfo=UTC)
    measure_start: datetime = datetime(2019, 7, 1, tzinfo=UTC)
    second_half: datetime = datetime(2022, 9, 15, tzinfo=UTC)
    dev_end: datetime = datetime(2025, 12, 1, tzinfo=UTC)
    holdout_end: datetime = datetime(2026, 12, 1, tzinfo=UTC)
    initial_capital: Decimal = Decimal(10000)
    fee_pct: Decimal = Decimal("0.1")
    slippage_bps: Decimal = Decimal(5)
    stress: int = 3
    v2_trials: int = 19
    v3_trials: int = 58  # registre v3 réel (annexe A1)
    n_declared_extra: int = 19  # N écrit = 19 + 77 + v4 : 19 de plus que les essais réels (annexe A1)
    min_dsr: float = 0.95
    max_p_value: float = 0.05
    max_dd_pct: float = 35.0
    max_dd_vs_basket: float = 0.60
    min_orders: int = 200
    max_finalists: int = 3
    holdout_min_sharpe: float = 0.5
    holdout_max_dd_pct: float = 35.0

    def conforms(self) -> bool:
        return self == ProtocolV4()


@dataclass(frozen=True)
class Engine:
    quantity_step: Decimal = Decimal("0.000001")
    min_notional: Decimal = Decimal(5)


@dataclass(frozen=True)
class Paths:
    docs: Path

    @property
    def prereg(self) -> Path:
        return self.docs / "phase3_preregistration_v4.md"

    @property
    def registry(self) -> Path:
        return self.docs / "results" / "phase3_v4_trials.jsonl"

    @property
    def finalists(self) -> Path:
        return self.docs / "phase3_v4_finalists.md"

    @property
    def holdout_log(self) -> Path:
        return self.docs / "phase3_v4_holdout_log.md"

    @property
    def report(self) -> Path:
        return self.docs / "results" / "phase3_v4_report.md"


@dataclass
class Market:
    """Bougies nécessaires : intraday par unité de temps, et journalières (régime, amplitude, panier)."""

    bars: dict[str, dict[str, list[Candle]]]  # timeframe -> paire -> bougies
    daily: dict[str, list[Candle]]


def code_sha256() -> str:
    text = Path(intraday.__file__).read_text(encoding="utf-8").replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def candidates_by_key() -> dict[str, intraday.Intraday]:
    out = {}
    for c in v4_candidates():
        if c.key() in out:
            raise ValueError(f"configuration en double dans la grille : {c.key()}")
        out[c.key()] = c
    return out


def usable_from(daily: dict[str, list[Candle]]) -> dict[str, datetime]:
    return {s: cs[MIN_DAILY_HISTORY].ts for s, cs in daily.items() if len(cs) > MIN_DAILY_HISTORY}


def run(m: Market, strategy, p: ProtocolV4, engine: Engine, *, start, end, mult: int = 1) -> IntradayResult:
    return run_intraday(
        m.bars[strategy.timeframe],
        m.daily,
        strategy,
        start=start,
        end=end,
        initial_capital=p.initial_capital,
        fee_pct=p.fee_pct * mult,
        slippage_bps=p.slippage_bps * mult,
        quantity_step=engine.quantity_step,
        min_notional=engine.min_notional,
        usable_from=usable_from(m.daily),
    )


def basket_values(m: Market, p: ProtocolV4, engine: Engine, *, start, end) -> list[Decimal]:
    b = basket_buy_and_hold(
        m.daily,
        start=start,
        end=end - DAY,
        initial_capital=p.initial_capital,
        taker_fee_pct=p.fee_pct,
        slippage_bps=p.slippage_bps,
        quantity_step=engine.quantity_step,
        asset_starts=usable_from(m.daily),
    )
    return [p.initial_capital, *b.values]


def half_sharpes(res: IntradayResult, split: datetime) -> tuple[float, float]:
    rets = daily_returns(res.values)
    marks = res.days[1:]
    first = [r for r, t in zip(rets, marks) if t <= split]
    second = [r for r, t in zip(rets, marks) if t > split]
    return sharpe(first), sharpe(second)


def _check(m: Market, p: ProtocolV4, end: datetime) -> None:
    for tf, by in m.bars.items():
        for s in p.symbols:
            cs = by.get(s, [])
            if len(cs) < 2:
                raise ValueError(f"bougies {tf} manquantes pour {s}")
            if any(c.ts + intraday.TF[tf] > end for c in cs):
                raise ValueError(f"{s} {tf} : des bougies postérieures au {end.date()} ont été fournies")
    for s in p.symbols:
        if any(c.ts + DAY > end for c in m.daily.get(s, [])):
            raise ValueError(f"{s} 1d : des bougies postérieures au {end.date()} ont été fournies")


# --------------------------------------------------------------------------- #
# 1. Exploration
# --------------------------------------------------------------------------- #


def evaluate_trial(m: Market, strategy, p: ProtocolV4, engine: Engine) -> dict[str, Any]:
    res = run(m, strategy, p, engine, start=p.measure_start, end=p.dev_end)
    stressed = run(m, strategy, p, engine, start=p.measure_start, end=p.dev_end, mult=p.stress)
    h1, h2 = half_sharpes(res, p.second_half)
    return {
        "family": strategy.family,
        "params": strategy.params(),
        **stats(res.values),
        "orders": res.orders,
        "fees": str(res.fees),
        "return_x3_pct": float((stressed.values[-1] / stressed.values[0] - 1) * HUNDRED),
        "sharpe_half1": h1,
        "sharpe_half2": h2,
    }


def explore(m: Market, p: ProtocolV4, engine: Engine, paths: Paths, progress=None) -> list[dict[str, Any]]:
    if paths.finalists.is_file():
        raise ValueError("finalistes déjà gelés : le registre est fermé, aucun essai ne peut être ajouté")
    _check(m, p, p.dev_end)
    reg = TrialRegistry(paths.registry)
    done = reg.keys()
    for key, strategy in candidates_by_key().items():
        if key in done:
            continue
        if progress:
            progress(f"essai {len(done) + 1}/{len(candidates_by_key())} : {key}")
        reg.append(key, evaluate_trial(m, strategy, p, engine))
        done.add(key)
    return reg.verify()


# --------------------------------------------------------------------------- #
# 2. Critères F1 à F6 et gel
# --------------------------------------------------------------------------- #


def earlier_daily_sharpes(paths: Paths, p: ProtocolV4) -> list[float]:
    v3 = PathsV3(paths.docs)
    from copybot.backtest.research_v3 import ProtocolV3

    out = v2_daily_sharpes(v3, ProtocolV3())
    recs = TrialRegistry(v3.registry).verify()
    if len(recs) != p.v3_trials:
        raise ValueError(f"{len(recs)} essais v3 trouvés au lieu de {p.v3_trials}")
    return out + [r["data"]["daily_sharpe"] for r in recs]


def judge(m: Market, p: ProtocolV4, engine: Engine, paths: Paths) -> dict[str, Any]:
    _check(m, p, p.dev_end)
    records = TrialRegistry(paths.registry).verify()
    if not records:
        raise ValueError("registre vide : lancez d'abord l'exploration")
    trials = earlier_daily_sharpes(paths, p) + [r["data"]["daily_sharpe"] for r in records]
    # Annexe A1 : N = 19 + 77 + essais v4 (chiffre écrit, le plus sévère) ; V sur les essais réels.
    n_trials, var = len(trials) + p.n_declared_extra, statistics.variance(trials)
    sr0 = expected_max_sharpe(var, n_trials)
    strategies = candidates_by_key()
    basket = basket_values(m, p, engine, start=p.measure_start, end=p.dev_end)
    bstats = stats(basket)
    rows = []
    for r in records:
        d = r["data"]
        res = run(m, strategies[r["key"]], p, engine, start=p.measure_start, end=p.dev_end)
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
                "criteria": crit,
                "passed": all(crit.values()),
            }
        )
    eligible = sorted((x for x in rows if x["passed"]), key=lambda x: (-x["dsr"], x["n"]))
    return {
        "n_trials": n_trials,
        "v4_trials": len(records),
        "trials_variance": var,
        "sr0_daily": sr0,
        "registry_head": records[-1]["hash"],
        "code_sha256": code_sha256(),
        "basket": bstats,
        "rows": rows,
        "finalists": [x["key"] for x in eligible[: p.max_finalists]],
    }


def freeze(j: dict[str, Any], paths: Paths) -> None:
    if paths.finalists.is_file():
        raise ValueError("finalistes déjà gelés")
    lines = [
        "# Protocole v4 : finalistes gelés",
        "",
        f"Gel du {datetime.now(UTC):%Y-%m-%d %H:%M} (UTC), AVANT toute lecture de la réserve entrevue.",
        "",
        f"- Essais comptés : **{j['n_trials']}** (19 + 77 + {j['v4_trials']}, annexe A1 ; essais réels : 19 v2, 58 v3, {j['v4_trials']} v4).",
        f"- Dernier maillon du registre : `{j['registry_head']}`",
        f"- Empreinte du code des stratégies (`backtest/intraday.py`) : `{j['code_sha256']}`",
        "",
    ]
    if j["finalists"]:
        lines += ["## Finalistes", ""] + [f"- `{k}`" for k in j["finalists"]]
    else:
        lines += [
            "## Aucun finaliste",
            "",
            "Aucune configuration ne remplit F1 à F6 : **la réserve entrevue n'est pas lue**.",
        ]
    paths.finalists.write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_freeze(paths: Paths) -> dict[str, Any]:
    text = paths.finalists.read_text(encoding="utf-8")

    def after(label):
        return next(x for x in text.splitlines() if x.startswith(label)).split("`")[-2]

    return {
        "registry_head": after("- Dernier maillon du registre"),
        "code_sha256": after("- Empreinte du code"),
        "finalists": [x.split("`")[1] for x in text.splitlines() if x.startswith("- `")],
    }


# --------------------------------------------------------------------------- #
# 3. Réserve entrevue (une seule fois)
# --------------------------------------------------------------------------- #


def holdout(m: Market, p: ProtocolV4, engine: Engine, paths: Paths) -> list[dict[str, Any]]:
    if not paths.finalists.is_file():
        raise ValueError("finalistes non gelés : la réserve ne peut pas être lue")
    fz = read_freeze(paths)
    if TrialRegistry(paths.registry).head() != fz["registry_head"]:
        raise ValueError("le registre a changé depuis le gel : réserve refusée")
    if code_sha256() != fz["code_sha256"]:
        raise ValueError("le code des stratégies a changé depuis le gel : réserve refusée")
    if not fz["finalists"]:
        raise ValueError("aucun finaliste : la réserve n'est pas lue (section 6, point 2)")
    _check(m, p, p.holdout_end)
    log = paths.holdout_log
    used = log.read_text(encoding="utf-8") if log.is_file() else ""
    strategies = candidates_by_key()
    basket = basket_values(m, p, engine, start=p.dev_end, end=p.holdout_end)
    out = []
    for key in fz["finalists"]:
        if f"| `{key}` |" in used:
            raise ValueError(f"{key} : réserve déjà utilisée (voir {log.name})")
        res = run(m, strategies[key], p, engine, start=p.dev_end, end=p.holdout_end)
        st = stats(res.values)
        vm = stats(vol_matched(basket, res.values, p.initial_capital).values)
        crit = {
            "R1": st["return_pct"] > 0,
            "R2": st["sharpe"] >= p.holdout_min_sharpe,
            "R3": st["max_drawdown_pct"] <= p.holdout_max_dd_pct,
            "R4": st["sharpe"] > vm["sharpe"],
        }
        out.append({"key": key, "stats": st, "vol_matched": vm, "criteria": crit, "candidate": all(crit.values())})
    if not log.is_file():
        log.write_text(
            "# Protocole v4 : journal de la réserve entrevue\n\n"
            "Une seule évaluation par finaliste (section 6). Ce n'est pas une preuve (section 0).\n\n"
            "| date (UTC) | finaliste | rendement | Sharpe | DD max | Sharpe vol. égale | candidate au suivi |\n"
            "|---|---|---|---|---|---|---|\n",
            encoding="utf-8",
        )
    with log.open("a", encoding="utf-8") as fh:
        for x in out:
            s = x["stats"]
            fh.write(
                f"| {datetime.now(UTC):%Y-%m-%d %H:%M} | `{x['key']}` | {s['return_pct']:.2f} % | {s['sharpe']:.3f} | "
                f"{s['max_drawdown_pct']:.2f} % | {x['vol_matched']['sharpe']:.3f} | {'oui' if x['candidate'] else 'non'} |\n"
            )
    return out


# --------------------------------------------------------------------------- #
# Rapport
# --------------------------------------------------------------------------- #


def render_markdown(j: dict[str, Any], p: ProtocolV4) -> str:
    rows = sorted(j["rows"], key=lambda x: -x["dsr"])
    b = j["basket"]
    lines = [
        "# Phase 3, protocole v4 (day trading et nouvelles idées) : rapport de l'exploration",
        "",
        f"Généré le {datetime.now(UTC):%Y-%m-%d %H:%M} (UTC). Protocole : `docs/phase3_preregistration_v4.md`.",
        "" if p.conforms() else "\n> ⚠️ **NON CONFORME AU PROTOCOLE PRÉ-INSCRIT.**\n",
        f"- Période de mesure : {p.measure_start.date()} → {(p.dev_end - DAY).date()}, Binance 1h et 15m, "
        "BTC, ETH, SOL, frais 0,1 % et slippage 5 pb.",
        f"- Essais comptés : **{j['n_trials']}** (19 + 77 + {j['v4_trials']}, annexe A1). Sharpe journalier que le "
        f"hasard seul atteindrait au mieux : {j['sr0_daily']:.4f}.",
        f"- B&H panier : rendement {b['return_pct']:.1f} %, Sharpe {b['sharpe']:.2f}, DD max {b['max_drawdown_pct']:.1f} %.",
        "",
        "| essai | rendement | Sharpe | DD max | ordres | coûts ×3 | DSR | p | F1-F6 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for x in rows:
        d = x["data"]
        marks = "".join("✓" if v else "✗" for v in x["criteria"].values())
        lines.append(
            f"| `{x['key']}` | {d['return_pct']:.1f} % | {d['sharpe']:.2f} | {d['max_drawdown_pct']:.1f} % | "
            f"{d['orders']} | {d['return_x3_pct']:.1f} % | {x['dsr']:.3f} | {x['p_value']:.3f} | {marks} |"
        )
    fin = j["finalists"]
    lines += [
        "",
        "## Conclusion",
        "",
        ("Finalistes gelés : " + ", ".join(f"`{k}`" for k in fin) + ".")
        if fin
        else "**Aucun finaliste** : aucune configuration ne remplit F1 à F6. La réserve entrevue n'est pas lue.",
        "",
        "Rappel : même une finaliste qui passerait la réserve entrevue ne serait qu'une **candidate au suivi "
        "fictif** sur l'avenir, jamais une stratégie validée.",
    ]
    return "\n".join(lines) + "\n"
