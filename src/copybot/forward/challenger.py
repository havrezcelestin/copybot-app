"""Suivi FICTIF d'un challenger horaire NON VALIDÉ (protocole v5 : meilleur essai, rejeté au Sharpe dégonflé).

Même principe que ``tracker.py`` : stratégie, capital et date de début figés à l'initialisation ;
le portefeuille est rejoué depuis le début à chaque mise à jour (déterministe : l'historique de
chauffe commence à une date FIXE, inscrite dans la configuration) ; journal à empreintes chaînées
jamais réécrit. Exécution par ordres limites (``intraday_limit.py``), frais 0,075 %. AUCUN ordre réel.

Choix déclaré (après avoir vu les résultats v5, donc sans valeur de preuve) : parmi les trois
croisements de moyennes avec filtre BTC qui remplissent F2 à F6, la configuration du MILIEU
(24/96), moins exposée qu'un extrême au hasard d'un seul réglage.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from copybot.backtest import intraday, intraday_limit
from copybot.backtest.intraday import v4_candidates
from copybot.backtest.intraday_limit import run_intraday_limit
from copybot.backtest.models import Candle
from copybot.backtest.research_v2 import max_drawdown_pct
from copybot.backtest.trials import RegistryError, TrialRegistry
from copybot.forward.tracker import ForwardError

UTC = timezone.utc
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
DEFAULT_CHALLENGER = "ema_cross(fast=24, slow=96, tf=1h, regime=oui)"
SYMBOLS = ("BTC/USDT", "ETH/USDT", "SOL/USDT")
WARMUP_DAYS = 30


def code_sha256() -> str:
    h = hashlib.sha256()
    for mod in (intraday, intraday_limit):
        h.update(Path(mod.__file__).read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8"))
    return h.hexdigest()


def strategy_from_key(key: str) -> intraday.Intraday:
    for c in v4_candidates():
        if c.key() == key:
            return c
    raise ForwardError(f"stratégie horaire inconnue : {key!r}")


@dataclass(frozen=True)
class ChallengerConfig:
    strategy: str
    start: str
    history_from: str  # début FIXE des bougies horaires utilisées (chauffe des moyennes)
    capital: str
    fee_pct: str
    slippage_bps: str
    quantity_step: str
    min_notional: str
    exchange: str
    symbols: list[str]
    code_sha256: str
    created_utc: str
    note: str

    @property
    def start_dt(self) -> datetime:
        return datetime.fromisoformat(self.start).replace(tzinfo=UTC)

    @property
    def history_dt(self) -> datetime:
        return datetime.fromisoformat(self.history_from).replace(tzinfo=UTC)


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def config(self) -> Path:
        return self.root / "challenger.json"

    @property
    def journal(self) -> Path:
        return self.root / "journal.jsonl"


def init(
    paths: Paths, *, now: datetime, strategy: str = DEFAULT_CHALLENGER, capital: Decimal = Decimal(100)
) -> ChallengerConfig:
    if paths.config.is_file() or paths.journal.is_file():
        raise ForwardError(f"un challenger existe déjà dans {paths.root} : il n'est jamais écrasé")
    if capital <= 0:
        raise ForwardError("le capital fictif doit être > 0")
    strat = strategy_from_key(strategy)
    if strat.timeframe != "1h":
        raise ForwardError("seules les stratégies en bougies d'une heure sont suivies")
    start = (now.astimezone(UTC) + DAY).date()
    cfg = ChallengerConfig(
        strategy=strategy,
        start=start.isoformat(),
        history_from=(start - timedelta(days=WARMUP_DAYS)).isoformat(),
        capital=str(capital),
        fee_pct="0.075",
        slippage_bps="5",
        quantity_step="0.000001",
        min_notional="5",
        exchange="binance",
        symbols=list(SYMBOLS),
        code_sha256=code_sha256(),
        created_utc=now.astimezone(UTC).isoformat(timespec="seconds"),
        note="ESSAI NON VALIDÉ : meilleur essai du protocole v5, rejeté au Sharpe dégonflé.",
    )
    paths.root.mkdir(parents=True, exist_ok=True)
    paths.config.write_text(json.dumps(asdict(cfg), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg


def load_config(paths: Paths) -> ChallengerConfig | None:
    if not paths.config.is_file():
        return None
    return ChallengerConfig(**json.loads(paths.config.read_text(encoding="utf-8")))


@dataclass
class ChallengerSnapshot:
    config: ChallengerConfig
    days: list[dict[str, Any]]
    holdings: dict[str, Decimal]
    cash: Decimal
    orders: list[dict]
    fees: Decimal
    last_bar: dict[str, str]

    @property
    def started(self) -> bool:
        return bool(self.days)


def compute(
    cfg: ChallengerConfig, hourly: dict[str, list[Candle]], daily: dict[str, list[Candle]]
) -> ChallengerSnapshot:
    if code_sha256() != cfg.code_sha256:
        raise ForwardError(
            "le code du moteur horaire a changé depuis le début du challenger : résultats non comparables"
        )
    missing = [s for s in cfg.symbols if not hourly.get(s) or not daily.get(s)]
    if missing:
        raise ForwardError(f"bougies horaires ou journalières manquantes pour {', '.join(missing)}")
    bars = {s: [c for c in hourly[s] if c.ts >= cfg.history_dt] for s in cfg.symbols}
    # dernier jour UTC complet pour TOUTES les paires (bougie de 23 h close)
    ends = [(cs[-1].ts + HOUR).replace(hour=0, minute=0, second=0, microsecond=0) for cs in bars.values()]
    end = min(ends)
    last = {s: cs[-1].ts.isoformat(timespec="minutes") for s, cs in bars.items()}
    capital = Decimal(cfg.capital)
    if end - cfg.start_dt < 2 * DAY:
        return ChallengerSnapshot(cfg, [], {}, capital, [], Decimal(0), last)
    seen: list[dict] = []
    res = run_intraday_limit(
        bars,
        {s: [c for c in cs if c.ts + DAY <= end] for s, cs in daily.items()},
        strategy_from_key(cfg.strategy),
        start=cfg.start_dt,
        end=end,
        initial_capital=capital,
        fee_pct=Decimal(cfg.fee_pct),
        slippage_bps=Decimal(cfg.slippage_bps),
        quantity_step=Decimal(cfg.quantity_step),
        min_notional=Decimal(cfg.min_notional),
        usable_from={s: cfg.history_dt for s in cfg.symbols},
        on_order=seen.append,
    )
    holdings: dict[str, Decimal] = {}
    cash = capital
    for o in seen:
        sign = 1 if o["side"] == "buy" else -1
        holdings[o["symbol"]] = holdings.get(o["symbol"], Decimal(0)) + sign * o["qty"]
        cash -= sign * o["qty"] * o["price"] + o["fee"]
    holdings = {s: q for s, q in holdings.items() if q}
    days = [
        {"date": (res.days[k] - DAY).date().isoformat(), "value": str(res.values[k])} for k in range(1, len(res.values))
    ]
    return ChallengerSnapshot(cfg, days, holdings, cash, seen, res.fees, last)


def update(
    paths: Paths, hourly: dict[str, list[Candle]], daily: dict[str, list[Candle]], *, now: datetime
) -> tuple[ChallengerSnapshot, int] | None:
    cfg = load_config(paths)
    if cfg is None:
        return None
    snap = compute(cfg, hourly, daily)
    reg = TrialRegistry(paths.journal)
    try:
        recorded = reg.verify()
    except RegistryError as exc:
        raise ForwardError(f"journal du challenger ALTÉRÉ : {exc}") from exc
    by_date = {d["date"]: d for d in snap.days}
    for rec in recorded:
        cur = by_date.get(rec["key"])
        if cur is None:
            raise ForwardError(f"challenger : {rec['key']} est inscrit mais n'est plus calculable (données manquantes)")
        if cur != rec["data"]:
            raise ForwardError(f"challenger : {rec['key']} diffère du journal ; rien n'est réécrit")
    known = {r["key"] for r in recorded}
    added = 0
    for d in snap.days:
        if d["date"] not in known:
            reg.append(d["date"], d, now=now)
            added += 1
    return snap, added


def summary(snap: ChallengerSnapshot) -> dict[str, Any]:
    cap = Decimal(snap.config.capital)
    if not snap.started:
        return {"started": False, "capital": cap}
    values = [cap] + [Decimal(d["value"]) for d in snap.days]
    return {
        "started": True,
        "days": len(snap.days),
        "value": values[-1],
        "return_pct": (values[-1] / cap - 1) * 100,
        "max_drawdown_pct": max_drawdown_pct(values),
        "orders": len(snap.orders),
        "fees": snap.fees,
    }
