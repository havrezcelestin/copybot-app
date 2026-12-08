"""Suivi sur l'avenir, avec de l'argent FICTIF, d'une stratégie d'allocation figée. AUCUN ordre réel.

Principe :
- ``init`` fige la stratégie, le capital fictif et la date de début (le lendemain : uniquement des
  bougies qui n'existent pas encore), plus l'empreinte du code des stratégies ;
- ``update`` relit les bougies clôturées de la base locale et rejoue le portefeuille fictif depuis
  le début. Le calcul est déterministe : les jours où le PC était éteint sont rattrapés tels quels ;
- chaque jour est inscrit dans un journal à empreintes chaînées. Un jour déjà inscrit n'est jamais
  réécrit : si le nouveau calcul diffère (données corrigées, code modifié), le suivi s'arrête et le dit.

Aucun appel réseau ici : les bougies sont téléchargées par ``copybot data fetch``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from copybot.backtest import allocation
from copybot.backtest.allocation import run_allocation, v3_candidates
from copybot.backtest.models import Candle
from copybot.backtest.references import basket_buy_and_hold
from copybot.backtest.research_v2 import max_drawdown_pct
from copybot.backtest.trials import RegistryError, TrialRegistry

UTC = timezone.utc
DAY = timedelta(days=1)
DEFAULT_STRATEGY = "vol_target(base=btc_filter(n=50), target=0.3)"
SYMBOLS = ("BTC/USDT", "ETH/USDT", "SOL/USDT")
MAX_STALE_DAYS = 3  # au-delà, le suivi signale des données en retard


class ForwardError(ValueError):
    pass


def code_sha256() -> str:
    text = Path(allocation.__file__).read_text(encoding="utf-8").replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def strategy_from_key(key: str) -> allocation.Allocation:
    for c in v3_candidates():
        if c.key() == key:
            return c
    raise ForwardError(f"stratégie inconnue : {key!r}")


@dataclass(frozen=True)
class ForwardConfig:
    strategy: str
    start: str  # date ISO (UTC) de la première ouverture suivie
    capital: str
    fee_pct: str
    slippage_bps: str
    quantity_step: str
    min_notional: str
    exchange: str
    symbols: list[str]
    code_sha256: str
    created_utc: str

    @property
    def start_dt(self) -> datetime:
        return datetime.fromisoformat(self.start).replace(tzinfo=UTC)


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def config(self) -> Path:
        return self.root / "suivi.json"

    @property
    def journal(self) -> Path:
        return self.root / "journal.jsonl"

    @property
    def report(self) -> Path:
        return self.root / "rapport.md"


def init(
    paths: Paths,
    *,
    now: datetime,
    strategy: str = DEFAULT_STRATEGY,
    capital: Decimal = Decimal(100),
    fee_pct: Decimal = Decimal("0.1"),
    slippage_bps: Decimal = Decimal(5),
    quantity_step: Decimal = Decimal("0.000001"),
    min_notional: Decimal = Decimal(5),
    exchange: str = "binance",
) -> ForwardConfig:
    """Démarre un suivi. Refuse d'écraser un suivi existant (on ne recommence pas après avoir vu un résultat)."""
    if paths.config.is_file() or paths.journal.is_file():
        raise ForwardError(f"un suivi existe déjà dans {paths.root} : il n'est jamais écrasé")
    if capital <= 0:
        raise ForwardError("le capital fictif doit être > 0")
    strategy_from_key(strategy)
    start = (now.astimezone(UTC) + DAY).date()  # demain : aucune bougie déjà connue n'est jugée
    cfg = ForwardConfig(
        strategy=strategy,
        start=start.isoformat(),
        capital=str(capital),
        fee_pct=str(fee_pct),
        slippage_bps=str(slippage_bps),
        quantity_step=str(quantity_step),
        min_notional=str(min_notional),
        exchange=exchange,
        symbols=list(SYMBOLS),
        code_sha256=code_sha256(),
        created_utc=now.astimezone(UTC).isoformat(timespec="seconds"),
    )
    paths.root.mkdir(parents=True, exist_ok=True)
    paths.config.write_text(json.dumps(asdict(cfg), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg


def load_config(paths: Paths) -> ForwardConfig:
    if not paths.config.is_file():
        raise ForwardError(f"aucun suivi dans {paths.root} : lancez d'abord « copybot paper init »")
    return ForwardConfig(**json.loads(paths.config.read_text(encoding="utf-8")))


@dataclass
class Snapshot:
    config: ForwardConfig
    days: list[dict[str, Any]]  # une ligne par clôture suivie
    holdings: dict[str, Decimal]
    cash: Decimal
    orders: int
    fees: Decimal
    last_candle: dict[str, str]
    warnings: list[str]

    @property
    def started(self) -> bool:
        return bool(self.days)


def compute(cfg: ForwardConfig, candles: dict[str, list[Candle]], *, now: datetime) -> Snapshot:
    """Rejoue le portefeuille fictif depuis le début du suivi (déterministe)."""
    if code_sha256() != cfg.code_sha256:
        raise ForwardError("le code des stratégies a changé depuis le début du suivi : résultats non comparables")
    missing = [s for s in cfg.symbols if not candles.get(s)]
    if missing:
        raise ForwardError(f"bougies manquantes pour {', '.join(missing)} : lancez « copybot data fetch »")
    start, capital = cfg.start_dt, Decimal(cfg.capital)
    last = {s: candles[s][-1].ts for s in cfg.symbols}
    warnings = []
    for s, t in last.items():
        age = (now - (t + DAY)).days  # une bougie journalière se clôt 1 jour après son ouverture
        if age > MAX_STALE_DAYS:
            warnings.append(f"{s} : dernière bougie close il y a {age} jours (lancez « copybot data fetch »)")
    common_end = min(last.values()) + DAY  # on ne juge que les dates connues pour TOUTES les paires
    dates = sorted({c.ts for cs in candles.values() for c in cs if start <= c.ts < common_end})
    empty = Snapshot(cfg, [], {}, capital, 0, Decimal(0), {s: t.date().isoformat() for s, t in last.items()}, warnings)
    if len(dates) < 2:
        return empty
    strat = strategy_from_key(cfg.strategy)
    kw = dict(
        initial_capital=capital,
        fee_pct=Decimal(cfg.fee_pct),
        slippage_bps=Decimal(cfg.slippage_bps),
        quantity_step=Decimal(cfg.quantity_step),
        min_notional=Decimal(cfg.min_notional),
    )
    res = run_allocation(candles, strat, start=start, end=common_end, **kw)
    starts = {s: cs[allocation.V3_MIN_HISTORY].ts for s, cs in candles.items() if len(cs) > allocation.V3_MIN_HISTORY}
    basket = basket_buy_and_hold(
        {s: [c for c in cs if c.ts < common_end] for s, cs in candles.items()},
        start=start,
        end=common_end - DAY,
        initial_capital=capital,
        taker_fee_pct=Decimal(cfg.fee_pct),
        slippage_bps=Decimal(cfg.slippage_bps),
        quantity_step=Decimal(cfg.quantity_step),
        asset_starts=starts,
    )
    bvals = [capital, *basket.values]
    if len(bvals) != len(res.values):
        raise ForwardError("calendriers de la stratégie et du panier différents : données incomplètes")
    days = []
    for k in range(1, len(res.values)):
        days.append(
            {
                "date": res.times[k].date().isoformat(),
                "value": str(res.values[k]),
                "basket_value": str(bvals[k]),
            }
        )
    return Snapshot(
        cfg,
        days,
        res.holdings,
        res.cash,
        res.orders,
        res.fees,
        {s: t.date().isoformat() for s, t in last.items()},
        warnings,
    )


def update(paths: Paths, candles: dict[str, list[Candle]], *, now: datetime) -> tuple[Snapshot, int]:
    """Inscrit les nouveaux jours ; vérifie que les jours déjà inscrits n'ont pas changé. Renvoie (état, ajoutés)."""
    cfg = load_config(paths)
    snap = compute(cfg, candles, now=now)
    reg = TrialRegistry(paths.journal)
    try:
        recorded = reg.verify()
    except RegistryError as exc:
        raise ForwardError(f"journal du suivi ALTÉRÉ : {exc}") from exc
    by_date = {d["date"]: d for d in snap.days}
    for rec in recorded:
        now_day = by_date.get(rec["key"])
        if now_day is None:
            raise ForwardError(f"{rec['key']} est inscrit au journal mais n'est plus calculable : données manquantes")
        if now_day != rec["data"]:
            raise ForwardError(
                f"{rec['key']} : le nouveau calcul diffère du journal ({rec['data']['value']} → {now_day['value']}). "
                "Données corrigées ou code modifié : le suivi s'arrête, rien n'est réécrit."
            )
    known = {r["key"] for r in recorded}
    added = 0
    for d in snap.days:
        if d["date"] not in known:
            reg.append(d["date"], d, now=now)
            added += 1
    paths.report.write_text(render(snap), encoding="utf-8")
    return snap, added


def summary(snap: Snapshot) -> dict[str, Any]:
    cap = Decimal(snap.config.capital)
    if not snap.started:
        return {"started": False, "capital": cap}
    values = [cap] + [Decimal(d["value"]) for d in snap.days]
    basket = [cap] + [Decimal(d["basket_value"]) for d in snap.days]
    return {
        "started": True,
        "capital": cap,
        "days": len(snap.days),
        "first": snap.days[0]["date"],
        "last": snap.days[-1]["date"],
        "value": values[-1],
        "return_pct": (values[-1] / cap - 1) * 100,
        "max_drawdown_pct": max_drawdown_pct(values),
        "basket_value": basket[-1],
        "basket_return_pct": (basket[-1] / cap - 1) * 100,
        "basket_max_drawdown_pct": max_drawdown_pct(basket),
    }


def _m(x: Decimal) -> str:
    return f"{x.quantize(Decimal('0.01'))}"


def render(snap: Snapshot) -> str:
    s = summary(snap)
    cfg = snap.config
    lines = [
        "# Suivi avec de l'argent FICTIF",
        "",
        "Aucun argent réel, aucune plateforme, aucune clé. Le bot rejoue chaque jour la stratégie figée "
        "sur les vrais prix de clôture de Binance.",
        "",
        f"- Stratégie figée : `{cfg.strategy}`",
        f"- Début : {cfg.start} (UTC), capital fictif : {cfg.capital} USDT, frais {cfg.fee_pct} %, "
        f"slippage {cfg.slippage_bps} pb",
        "- Dernières bougies : " + ", ".join(f"{k} {v}" for k, v in snap.last_candle.items()),
        "",
    ]
    if snap.warnings:
        lines += ["## ⚠️ Attention", ""] + [f"- {w}" for w in snap.warnings] + [""]
    if not s["started"]:
        lines += ["Le suivi n'a pas encore commencé : il faut au moins 2 clôtures après la date de début.", ""]
        return "\n".join(lines)
    lines += [
        f"## Après {s['days']} jours ({s['first']} → {s['last']})",
        "",
        "| | Valeur | Rendement | Pire chute |",
        "|---|---|---|---|",
        f"| **Bot (fictif)** | {_m(s['value'])} | {_m(s['return_pct'])} % | {_m(s['max_drawdown_pct'])} % |",
        f"| Acheter et garder BTC, ETH, SOL | {_m(s['basket_value'])} | {_m(s['basket_return_pct'])} % | "
        f"{_m(s['basket_max_drawdown_pct'])} % |",
        "",
        f"Positions fictives : {', '.join(f'{k} {v}' for k, v in snap.holdings.items()) or 'aucune (tout en cash)'} ; "
        f"cash {_m(snap.cash)} USDT ; {snap.orders} ordres fictifs ; frais simulés {_m(snap.fees)} USDT.",
        "",
        "Rappel : quelques semaines ou quelques mois ne prouvent rien. Il faut au moins 6 à 12 mois.",
        "",
    ]
    return "\n".join(lines)
