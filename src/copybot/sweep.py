"""Comparaison de l'impact du retard : plusieurs simulations identiques, une seule
variable qui change.

Deux sortes de retard sont étudiées :
- la **latence d'exécution** (``execution.latency_seconds``) : délai entre la
  décision du bot et l'exécution de l'ordre ;
- le **retard de la source** : une déclaration publiée 45 jours après le trade,
  un portefeuille publié 45 jours après sa date. Le scénario contrefactuel
  ``sans décalage de source`` fait comme si chaque signal avait été reçu au
  moment du trade d'origine (``event_at``) : il montre ce que la copie aurait
  donné sans ce retard, et donc ce que le retard coûte.

Tout le reste est identique d'un scénario à l'autre : même graine, mêmes prix
simulés (calculés une seule fois), mêmes signaux, mêmes garde-fous.
"""

from __future__ import annotations

import csv
import json
import re
import statistics
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from copybot.config import settings_from_dict
from copybot.eyes import SignalSource, sources_from_settings
from copybot.market.informed import informed_feed_from_settings
from copybot.market.price_feed import price_feed_from_settings
from copybot.models import RawSignal
from copybot.pipeline import run_simulation
from copybot.tracking.export import CSV_ENCODING, export_run
from copybot.tracking.ledger import Ledger
from copybot.tracking.metrics import compute_metrics

DEFAULT_LATENCIES = "0,1h,4h,1d,7d,30d"
_UNITS = {"s": 1, "m": 60, "min": 60, "h": 3600, "d": 86400, "j": 86400}
SOURCE_KINDS = ("CHANNEL", "DISCLOSURE", "PORTFOLIO")


def parse_duration(text: str) -> int:
    """« 0 », « 90 », « 90s », « 15m », « 4h », « 1d » / « 1j » -> secondes."""
    m = re.fullmatch(r"\s*(\d+)\s*(s|min|m|h|d|j)?\s*", text.lower())
    if not m:
        raise ValueError(f"durée illisible : {text!r} (exemples : 0, 90s, 15m, 4h, 1d)")
    return int(m.group(1)) * _UNITS[m.group(2) or "s"]


def parse_durations(text: str) -> list[int]:
    values = [parse_duration(part) for part in text.split(",") if part.strip()]
    if not values:
        raise ValueError("liste de latences vide")
    return list(dict.fromkeys(values))  # sans doublon, ordre conservé


def format_duration(seconds: int) -> str:
    if seconds == 0:
        return "0"
    for unit, size in (("j", 86400), ("h", 3600), ("min", 60)):
        if seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


@dataclass(frozen=True)
class Scenario:
    latency_seconds: int
    instant_source: bool = False  # True : contrefactuel sans retard de source

    @property
    def label(self) -> str:
        lat = format_duration(self.latency_seconds)
        return f"sans-decalage-source-lat{lat}" if self.instant_source else f"lat{lat}"

    @property
    def short(self) -> str:
        lat = format_duration(self.latency_seconds)
        return f"{lat} · trade d'origine" if self.instant_source else f"{lat} · publication"

    @property
    def description(self) -> str:
        lat = format_duration(self.latency_seconds)
        src = "copie au moment du trade d'origine" if self.instant_source else "copie à la publication"
        return f"latence {lat}, {src}"


class WithoutSourceLag(SignalSource):
    """Enveloppe un connecteur : chaque signal est « reçu » à son ``event_at``.

    Contrefactuel pédagogique uniquement : en réalité, personne ne connaît une
    déclaration avant sa publication.
    """

    def __init__(self, inner: SignalSource) -> None:
        super().__init__(inner.name, inner.path)
        self.inner = inner
        self.kind = inner.kind

    def _read(self) -> list[RawSignal]:
        out = []
        for sig in self.inner.load():
            if sig.event_at is None or sig.event_at == sig.received_at:
                out.append(sig)
            else:
                out.append(sig.model_copy(update={"received_at": sig.event_at}))
        return out


def _with_latency(settings, latency: int):
    data = settings.model_dump(mode="json")
    data["execution"]["latency_seconds"] = latency
    return settings_from_dict(data)


def run_sweep(settings, scenarios: list[Scenario], out_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Lance chaque scénario ; écrit ses exports dans ``out_dir/<label>/`` si demandé."""
    if not scenarios:
        raise ValueError("aucun scénario")
    # Mêmes prix pour tous les scénarios. En mode « source informée », l'effet des trades
    # d'origine dépend de leur date (event_at), pas de la publication ni de la latence :
    # il est donc calculé une fois, à partir des signaux réels.
    feed = price_feed_from_settings(settings)
    if settings.market.informed_signals:
        signals = [sig for src in sources_from_settings(settings) for sig in src.load()]
        feed = informed_feed_from_settings(feed, settings, signals)
    out = Path(out_dir) if out_dir is not None else None
    rows = []
    for sc in scenarios:
        s = _with_latency(settings, sc.latency_seconds)
        sources = sources_from_settings(s)
        if sc.instant_source:
            sources = [WithoutSourceLag(src) for src in sources]
        run_dir = out / sc.label if out is not None else None
        ledger = Ledger(run_dir / "journal.jsonl") if run_dir is not None else Ledger()
        with ledger:
            result = run_simulation(s, ledger=ledger, feed=feed, sources=sources)
        if run_dir is not None:
            export_run(result, run_dir)
        rows.append(_row(sc, compute_metrics(result), run_dir))
    if out is not None:
        write_comparison(rows, out)
    return rows


def _row(sc: Scenario, m: dict[str, Any], run_dir: Path | None) -> dict[str, Any]:
    c = m["counts"]
    row = {
        "scenario": sc.label,
        "description": sc.description,
        "short": sc.short,
        "latency_seconds": sc.latency_seconds,
        "latency": format_duration(sc.latency_seconds),
        "source_lag": "supprimé (contrefactuel)" if sc.instant_source else "réel (publication)",
        "informed": "oui" if m["informed_signals"] else "non",
        "final_equity": m["final_equity"],
        "total_return_pct": m["total_return_pct"],
        "realized_pnl": m["realized_pnl"],
        "unrealized_pnl": m["unrealized_pnl"],
        "total_fees": m["total_fees"],
        "max_drawdown_pct": m["max_drawdown_pct"],
        "kill_switch": "oui" if m["kill_switch_at"] else "non",
        "orders": c["orders"],
        "fills": c["fills"],
        "stop_loss_fills": c["stop_loss_fills"],
        "pending_orders_at_end": c["pending_orders_at_end"],
        "rejections": c["rejections"],
        "rejections_by_reason": json.dumps(c["rejections_by_reason"], ensure_ascii=False),
        "avg_execution_cost_bps": m["avg_execution_cost_bps"],
    }
    for kind in SOURCE_KINDS:
        row[f"delay_cost_bps_{kind.lower()}"] = m["delay_cost_bps_by_source"].get(kind)
    row["run_dir"] = run_dir.name if run_dir is not None else None
    return row


def write_comparison(rows: list[dict[str, Any]], out_dir: str | Path) -> tuple[Path, Path]:
    out = Path(out_dir)
    csv_path, json_path = out / "comparison.csv", out / "comparison.json"
    _write_rows(rows, csv_path, json_path)
    return csv_path, json_path


def default_scenarios(latencies: list[int], with_instant_source: bool = True) -> list[Scenario]:
    scenarios = [Scenario(lat) for lat in latencies]
    if with_instant_source:
        scenarios.insert(0, Scenario(0, instant_source=True))
    return scenarios


# --------------------------------------------------------------------------- #
# Plusieurs graines : distinguer un effet réel du hasard d'un seul tirage
# --------------------------------------------------------------------------- #


def parse_seeds(text: str) -> list[int]:
    """« 42,43,50 » ou « 42-51 » (bornes incluses)."""
    seeds: list[int] = []
    for part in (p.strip() for p in text.split(",") if p.strip()):
        m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if b < a or b - a > 999:
                raise ValueError(f"plage de graines invalide : {part!r}")
            seeds.extend(range(a, b + 1))
        elif part.isdigit():
            seeds.append(int(part))
        else:
            raise ValueError(f"graine illisible : {part!r}")
    if not seeds:
        raise ValueError("liste de graines vide")
    return list(dict.fromkeys(seeds))


def _with_seed(settings, seed: int):
    data = settings.model_dump(mode="json")
    data["simulation"]["seed"] = seed
    return settings_from_dict(data)


def run_multi_seed(
    settings,
    scenarios: list[Scenario],
    seeds: list[int],
    out_dir: str | Path | None = None,
    *,
    keep_runs: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Lance la comparaison pour chaque graine ; renvoie (lignes détaillées, agrégats par scénario).

    Par défaut, seuls ``comparison.*`` (une ligne par graine et scénario) et
    ``aggregate.*`` sont écrits ; ``keep_runs`` garde aussi chaque simulation
    complète dans ``seed-<n>/<scénario>/`` (environ 350 Ko chacune).
    """
    out = Path(out_dir) if out_dir is not None else None
    detailed: list[dict[str, Any]] = []
    for seed in seeds:
        run_out = out / f"seed-{seed}" if (out is not None and keep_runs) else None
        rows = run_sweep(_with_seed(settings, seed), scenarios, run_out)
        if run_out is not None:
            (run_out / "comparison.csv").unlink()  # le tableau global suffit
            (run_out / "comparison.json").unlink()
        for r in rows:
            detailed.append({"seed": seed, **r})
    aggregate = aggregate_rows(detailed)
    if out is not None:
        write_comparison(detailed, out)
        _write_rows(aggregate, out / "aggregate.csv", out / "aggregate.json")
    return detailed, aggregate


def _stats(values: list[Decimal]) -> dict[str, str]:
    if not values:
        return {"mean": "", "std": "", "min": "", "max": ""}
    floats = [float(v) for v in values]
    std = statistics.stdev(floats) if len(floats) > 1 else 0.0
    return {
        "mean": f"{statistics.fmean(floats):.2f}",
        "std": f"{std:.2f}",
        "min": f"{min(floats):.2f}",
        "max": f"{max(floats):.2f}",
    }


BASELINE = "lat0"  # référence des écarts appariés : latence 0, copie à la publication


def aggregate_rows(detailed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Statistiques par scénario, plus l'écart de rendement APPARIÉ avec la référence.

    Apparié = même graine, donc mêmes prix : l'écart isole l'effet du retard du
    hasard commun. « t » = moyenne / (écart-type / √n) ; |t| < 2 signifie que
    l'écart n'est pas distinguable du bruit avec ce nombre de graines.
    """
    by_scenario: dict[str, list[dict[str, Any]]] = {}
    for r in detailed:
        by_scenario.setdefault(r["scenario"], []).append(r)
    base_key = BASELINE if BASELINE in by_scenario else next(iter(by_scenario))
    baseline = {r["seed"]: Decimal(r["total_return_pct"]) for r in by_scenario[base_key]}
    out = []
    for scenario, rows in by_scenario.items():
        first = rows[0]
        agg: dict[str, Any] = {
            "scenario": scenario,
            "short": first["short"],
            "description": first["description"],
            "latency_seconds": first["latency_seconds"],
            "latency": first["latency"],
            "source_lag": first["source_lag"],
            "informed": first.get("informed", "non"),
            "seeds": len(rows),
        }
        for key in ("total_return_pct", "max_drawdown_pct"):
            for stat, v in _stats([Decimal(r[key]) for r in rows]).items():
                agg[f"{key}_{stat}"] = v
        agg["fills_mean"] = f"{statistics.fmean(r['fills'] for r in rows):.1f}"
        agg["rejections_mean"] = f"{statistics.fmean(r['rejections'] for r in rows):.1f}"
        agg["kill_switch_runs"] = sum(r["kill_switch"] == "oui" for r in rows)
        for kind in SOURCE_KINDS:
            key = f"delay_cost_bps_{kind.lower()}"
            vals = [Decimal(r[key]) for r in rows if r.get(key) not in (None, "")]
            st = _stats(vals)
            agg[f"{key}_mean"] = st["mean"]
            agg[f"{key}_std"] = st["std"]
        diffs = [float(Decimal(r["total_return_pct"]) - baseline[r["seed"]]) for r in rows if r["seed"] in baseline]
        agg["baseline"] = base_key
        if len(diffs) > 1 and scenario != base_key:
            mean, std = statistics.fmean(diffs), statistics.stdev(diffs)
            agg["return_diff_vs_baseline_mean"] = f"{mean:.2f}"
            agg["return_diff_vs_baseline_std"] = f"{std:.2f}"
            agg["return_diff_vs_baseline_t"] = f"{mean / (std / len(diffs) ** 0.5):.2f}" if std > 0 else ""
        else:
            agg["return_diff_vs_baseline_mean"] = "0.00" if scenario == base_key else ""
            agg["return_diff_vs_baseline_std"] = ""
            agg["return_diff_vs_baseline_t"] = ""
        out.append(agg)
    return out


def _write_rows(rows: list[dict[str, Any]], csv_path: Path, json_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding=CSV_ENCODING, newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows({k: ("" if v is None else v) for k, v in r.items()} for r in rows)
    json_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
