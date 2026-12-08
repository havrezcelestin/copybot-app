"""Phase 3, protocole v5 : day trading avec ordres limites (docs/phase3_preregistration_v5.md).

Mêmes données, mêmes 45 configurations et mêmes critères que v4 ; seules l'exécution (ordres limites,
``intraday_limit.py``) et les frais (0,075 %) changent. Trois étapes : explore, finalize, holdout.
"""

from __future__ import annotations

import hashlib
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from copybot.backtest import intraday, intraday_limit
from copybot.backtest import research_v4 as r4
from copybot.backtest.inference import daily_returns, dsr_from_stats, expected_max_sharpe, paired_block_bootstrap
from copybot.backtest.intraday import IntradayResult
from copybot.backtest.intraday_limit import run_intraday_limit
from copybot.backtest.references import basket_buy_and_hold, vol_matched
from copybot.backtest.research_v3 import stats
from copybot.backtest.trials import TrialRegistry

UTC = timezone.utc
HUNDRED = Decimal(100)
Market = r4.Market
Engine = r4.Engine


@dataclass(frozen=True)
class ProtocolV5(r4.ProtocolV4):
    fee_pct: Decimal = Decimal("0.075")
    v4_trials: int = 45

    def conforms(self) -> bool:
        return self == ProtocolV5()


@dataclass(frozen=True)
class Paths:
    docs: Path

    @property
    def prereg(self) -> Path:
        return self.docs / "phase3_preregistration_v5.md"

    @property
    def registry(self) -> Path:
        return self.docs / "results" / "phase3_v5_trials.jsonl"

    @property
    def finalists(self) -> Path:
        return self.docs / "phase3_v5_finalists.md"

    @property
    def holdout_log(self) -> Path:
        return self.docs / "phase3_v5_holdout_log.md"

    @property
    def report(self) -> Path:
        return self.docs / "results" / "phase3_v5_report.md"


def code_sha256() -> str:
    h = hashlib.sha256()
    for mod in (intraday, intraday_limit):
        h.update(Path(mod.__file__).read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8"))
    return h.hexdigest()


candidates_by_key = r4.candidates_by_key


def run(m: Market, strategy, p: ProtocolV5, engine: Engine, *, start, end, mult: int = 1) -> IntradayResult:
    return run_intraday_limit(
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
        usable_from=r4.usable_from(m.daily),
    )


def basket_values(m: Market, p: ProtocolV5, engine: Engine, *, start, end) -> list[Decimal]:
    b = basket_buy_and_hold(
        m.daily,
        start=start,
        end=end - r4.DAY,
        initial_capital=p.initial_capital,
        taker_fee_pct=p.fee_pct,
        slippage_bps=p.slippage_bps,
        quantity_step=engine.quantity_step,
        asset_starts=r4.usable_from(m.daily),
    )
    return [p.initial_capital, *b.values]


def evaluate_trial(m: Market, strategy, p: ProtocolV5, engine: Engine) -> dict[str, Any]:
    res = run(m, strategy, p, engine, start=p.measure_start, end=p.dev_end)
    stressed = run(m, strategy, p, engine, start=p.measure_start, end=p.dev_end, mult=p.stress)
    h1, h2 = r4.half_sharpes(res, p.second_half)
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


def explore(m: Market, p: ProtocolV5, engine: Engine, paths: Paths, progress=None) -> list[dict[str, Any]]:
    if paths.finalists.is_file():
        raise ValueError("finalistes déjà gelés : le registre est fermé, aucun essai ne peut être ajouté")
    r4._check(m, p, p.dev_end)
    reg = TrialRegistry(paths.registry)
    done = reg.keys()
    cands = candidates_by_key()
    for key, strategy in cands.items():
        if key in done:
            continue
        if progress:
            progress(f"essai {len(done) + 1}/{len(cands)} : {key}")
        reg.append(key, evaluate_trial(m, strategy, p, engine))
        done.add(key)
    return reg.verify()


def earlier_daily_sharpes(paths: Paths, p: ProtocolV5) -> list[float]:
    out = r4.earlier_daily_sharpes(r4.Paths(paths.docs), p)
    recs = TrialRegistry(r4.Paths(paths.docs).registry).verify()
    if len(recs) != p.v4_trials:
        raise ValueError(f"{len(recs)} essais v4 trouvés au lieu de {p.v4_trials}")
    return out + [r["data"]["daily_sharpe"] for r in recs]


def judge(m: Market, p: ProtocolV5, engine: Engine, paths: Paths) -> dict[str, Any]:
    r4._check(m, p, p.dev_end)
    records = TrialRegistry(paths.registry).verify()
    if not records:
        raise ValueError("registre vide : lancez d'abord l'exploration")
    trials = earlier_daily_sharpes(paths, p) + [r["data"]["daily_sharpe"] for r in records]
    # N = 19 + 77 + 45 + essais v5 (section 4) ; V sur les essais réellement inscrits.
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
        "v4_trials": len(records),  # nom de champ partagé avec le rendu v4 : ici, essais v5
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
        "# Protocole v5 : finalistes gelés",
        "",
        f"Gel du {datetime.now(UTC):%Y-%m-%d %H:%M} (UTC), AVANT toute lecture de la réserve entrevue.",
        "",
        f"- Essais comptés : **{j['n_trials']}** (19 + 77 + 45 + {j['v4_trials']}).",
        f"- Dernier maillon du registre : `{j['registry_head']}`",
        f"- Empreinte du code (`backtest/intraday.py` + `backtest/intraday_limit.py`) : `{j['code_sha256']}`",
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


def holdout(m: Market, p: ProtocolV5, engine: Engine, paths: Paths) -> list[dict[str, Any]]:
    if not paths.finalists.is_file():
        raise ValueError("finalistes non gelés : la réserve ne peut pas être lue")
    fz = r4.read_freeze(paths)
    if TrialRegistry(paths.registry).head() != fz["registry_head"]:
        raise ValueError("le registre a changé depuis le gel : réserve refusée")
    if code_sha256() != fz["code_sha256"]:
        raise ValueError("le code des stratégies a changé depuis le gel : réserve refusée")
    if not fz["finalists"]:
        raise ValueError("aucun finaliste : la réserve n'est pas lue (section 5)")
    r4._check(m, p, p.holdout_end)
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
            "# Protocole v5 : journal de la réserve entrevue\n\n"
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


def render_markdown(j: dict[str, Any], p: ProtocolV5) -> str:
    text = r4.render_markdown(j, p)
    text = text.replace(
        "protocole v4 (day trading et nouvelles idées)", "protocole v5 (day trading avec ordres limites)"
    )
    text = text.replace("docs/phase3_preregistration_v4.md", "docs/phase3_preregistration_v5.md")
    text = text.replace(
        "frais 0,1 % et slippage 5 pb", "ordres limites, frais 0,075 % (slippage 5 pb sur les ventes de secours)"
    )
    text = text.replace(f"(19 + 77 + {j['v4_trials']}, annexe A1)", f"(19 + 77 + 45 + {j['v4_trials']})")
    return text
