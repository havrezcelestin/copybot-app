"""Carnet de bord du suivi FICTIF : chaque ordre avec sa raison, chaque aller-retour avec son résultat,
les problèmes rencontrés et un bilan par semaine. AUCUN ordre réel.

Règles figées dans ``docs/evolution_protocol.md`` (types de problèmes et seuils). Le carnet ne
change rien au calcul des bots : il relit leurs ordres et les bougies clôturées, en ``Decimal``.

Vocabulaire :
- un **aller-retour** commence quand le bot achète une crypto qu'il n'avait pas et se termine quand
  il n'en a plus. Entre les deux, il peut renforcer ou alléger (bot principal) ;
- le résultat d'un aller-retour = ventes − achats − frais (coût moyen pondéré) ;
- le **marché** = acheter et garder BTC, ETH et SOL à parts égales dès le premier jour, sans frais.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from copybot.backtest.models import Candle

UTC = timezone.utc
DAY = timedelta(days=1)
ZERO = Decimal(0)
Q2 = Decimal("0.01")

# Seuils FIGÉS (docs/evolution_protocol.md, section 2) : ne pas modifier sans annexe datée.
BIG_LOSS_PCT = Decimal(-5)  # aller-retour perdant d'au moins 5 % : « grosse perte »
DRAWDOWN_STEPS = (Decimal(10), Decimal(20), Decimal(33))  # paliers de chute depuis le sommet
DRAWDOWN_ALERT = Decimal(33)  # au-delà de la pire chute vue sur le passé : alerte
LAG_DAYS = 30  # fenêtre pour « en retard sur le marché »
LAG_POINTS = Decimal(10)  # retard d'au moins 10 points sur 30 jours
MISSED_RALLY_PCT = Decimal(5)  # semaine où le marché monte d'au moins 5 %…
MISSED_RALLY_CASH = Decimal("0.8")  # … alors que le bot était en cash au moins 80 % du temps
STALE_DAYS = 3  # données en retard

LEVELS = ("info", "attention", "alerte")


def _f(x: Decimal | None, q: Decimal = Q2) -> float | None:
    return None if x is None else float(x.quantize(q))


def _fr(x: Decimal, q: Decimal = Q2) -> str:
    """Nombre pour un texte en français : virgule décimale."""
    return str(x.quantize(q)).replace(".", ",")


@dataclass
class Cycle:
    symbol: str
    opened: datetime
    closed: datetime | None = None
    bought: Decimal = ZERO  # montant total acheté (prix × quantité)
    sold: Decimal = ZERO
    fees: Decimal = ZERO
    orders: int = 0
    qty: Decimal = ZERO
    open_value: Decimal | None = None  # valeur au dernier prix connu si encore ouvert

    @property
    def net(self) -> Decimal:
        end = self.sold + (self.open_value or ZERO)
        return end - self.bought - self.fees

    @property
    def gross(self) -> Decimal:
        return self.sold + (self.open_value or ZERO) - self.bought

    @property
    def net_pct(self) -> Decimal:
        return self.net / self.bought * 100 if self.bought else ZERO


@dataclass
class Entry:
    """Une ligne du carnet : un ordre fictif expliqué."""

    time: datetime
    symbol: str
    side: str
    qty: Decimal
    price: Decimal
    fee: Decimal
    reason: str
    realized: Decimal | None = None  # résultat net réalisé par cette vente (coût moyen), frais compris
    note: str | None = None


@dataclass
class Incident:
    day: date
    level: str
    kind: str
    text: str
    symbol: str | None = None
    amount: Decimal | None = None


@dataclass
class Carnet:
    entries: list[Entry] = field(default_factory=list)
    cycles: list[Cycle] = field(default_factory=list)
    incidents: list[Incident] = field(default_factory=list)
    weeks: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    capital: Decimal = ZERO
    days: list[tuple[date, Decimal]] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Raisons des ordres
# --------------------------------------------------------------------------- #


def btc_above_sma(daily_btc: list[Candle], before: datetime, n: int = 50) -> bool | None:
    """Le BTC clôturait-il au-dessus de sa moyenne de n jours à la dernière journée CLOSE avant ``before`` ?"""
    closes = [c.close for c in daily_btc if c.ts + DAY <= before]
    if len(closes) < n:
        return None
    sma = sum(closes[-n:], ZERO) / n
    return closes[-1] > sma


def main_reason(daily: dict[str, list[Candle]]) -> Callable[[dict, Decimal], str]:
    """Raisons du bot principal (filtre BTC 50 jours + taille selon la volatilité, rééquilibré chaque jour)."""
    btc = daily.get("BTC/USDT", [])

    def reason(o: dict, held_before: Decimal) -> str:
        above = btc_above_sma(btc, o["time"])
        if o["side"] == "buy":
            if held_before:
                return "Rééquilibrage : la crypto est devenue plus calme, le bot augmente un peu sa part."
            if above:
                return "Le BTC est repassé au-dessus de sa moyenne des 50 jours : le bot réinvestit."
            return "Achat de rééquilibrage du bot (part cible relevée)."
        if above is False:
            return "Le BTC est passé sous sa moyenne des 50 jours : le bot se met à l'abri en cash."
        return "Rééquilibrage : la crypto est devenue plus agitée, le bot réduit sa part pour limiter le risque."

    return reason


def challenger_reason(daily: dict[str, list[Candle]]) -> Callable[[dict, Decimal], str]:
    """Raisons du challenger horaire (croisement 24 h / 96 h + filtre BTC 50 jours, ordres limites)."""
    btc = daily.get("BTC/USDT", [])

    def reason(o: dict, held_before: Decimal) -> str:
        decided = o["time"]  # la décision est prise à la clôture de l'heure précédente
        if o["side"] == "buy":
            return (
                "La moyenne des 24 dernières heures est passée au-dessus de celle des 96 heures et le BTC est "
                "au-dessus de sa moyenne des 50 jours : achat limite au prix de clôture, rempli."
            )
        if btc_above_sma(btc, decided) is False:
            return "Le BTC est passé sous sa moyenne des 50 jours : le challenger sort pour se protéger."
        return "La moyenne des 24 heures est repassée sous celle des 96 heures : la hausse s'essouffle, sortie."

    return reason


def market_fallback_cost(hourly: dict[str, list[Candle]]) -> Callable[[dict], Decimal | None]:
    """Pour une vente du challenger : coût d'une sortie au marché (limite non atteinte), sinon None.

    Une vente limite est exécutée au prix de clôture de l'heure de décision ; une vente de secours est
    exécutée à l'ouverture de l'heure suivante (moins le glissement). On compare au prix limite.
    """
    by_sym = {s: {c.ts: c for c in cs} for s, cs in hourly.items()}

    def cost(o: dict) -> Decimal | None:
        if o["side"] != "sell":
            return None
        bars = by_sym.get(o["symbol"], {})
        decision = bars.get(o["time"] - timedelta(hours=1))
        if decision is not None and o["price"] == decision.close:
            return None  # vente limite remplie
        limit_bar = bars.get(o["time"] - timedelta(hours=2))  # heure de décision de la limite non remplie
        if limit_bar is None:
            return None
        return (limit_bar.close - o["price"]) * o["qty"]

    return cost


# --------------------------------------------------------------------------- #
# Construction
# --------------------------------------------------------------------------- #


def market_values(
    daily: dict[str, list[Candle]], symbols: list[str], days: list[date], capital: Decimal
) -> list[Decimal]:
    """Acheter et garder à parts égales, sans frais : valeur à la clôture de chaque jour (veille du 1er jour = capital)."""
    closes = {s: {c.ts.date(): c.close for c in daily.get(s, [])} for s in symbols}
    first = days[0] - DAY
    base = {s: closes[s].get(first) for s in symbols}
    out = []
    for d in days:
        total = ZERO
        for s in symbols:
            p0, p = base[s], closes[s].get(d)
            if p0 is None or p is None:
                return []
            total += capital / len(symbols) * p / p0
        out.append(total)
    return out


def build(
    *,
    capital: Decimal,
    days: list[tuple[date, Decimal]],
    orders: list[dict],
    daily: dict[str, list[Candle]],
    symbols: list[str],
    reason: Callable[[dict, Decimal], str],
    fallback_cost: Callable[[dict], Decimal | None] | None = None,
    basket: list[Decimal] | None = None,
    warnings: list[str] | None = None,
    today: date | None = None,
) -> Carnet:
    carnet = Carnet(capital=capital, days=list(days))
    held: dict[str, Decimal] = {}
    cost: dict[str, Decimal] = {}  # coût moyen total (montant + frais) des quantités détenues
    open_cycles: dict[str, Cycle] = {}
    for o in sorted(orders, key=lambda x: (x["time"], x["side"] != "sell")):
        sym, q, p, fee = o["symbol"], o["qty"], o["price"], o["fee"]
        before = held.get(sym, ZERO)
        e = Entry(o["time"], sym, o["side"], q, p, fee, reason(o, before))
        cyc = open_cycles.get(sym)
        if o["side"] == "buy":
            if cyc is None:
                cyc = open_cycles[sym] = Cycle(sym, o["time"])
            cyc.bought += q * p
            held[sym] = before + q
            cost[sym] = cost.get(sym, ZERO) + q * p + fee
        else:
            if cyc is None or not before:
                raise ValueError(f"vente de {sym} sans position : ordres incohérents")
            share = cost[sym] * q / before
            e.realized = q * p - fee - share
            cost[sym] -= share
            held[sym] = before - q
            cyc.sold += q * p
            if fallback_cost and (c := fallback_cost(o)) is not None:
                e.note = f"Limite pas atteinte : vendu au marché, {_fr(c)} USDT de moins que prévu."
                carnet.incidents.append(Incident(o["time"].date(), "info", "sortie_marche", e.note, sym, c))
        cyc.fees += fee
        cyc.orders += 1
        cyc.qty = held[sym]
        if not held[sym]:
            cyc.closed = o["time"]
            carnet.cycles.append(cyc)
            del open_cycles[sym]
            _cycle_incidents(carnet, cyc)
        carnet.entries.append(e)
    last_day = days[-1][0] if days else None
    for sym, cyc in open_cycles.items():
        price = _close_on(daily.get(sym, []), last_day)
        cyc.open_value = cyc.qty * price if price is not None else None
        carnet.cycles.append(cyc)
    if days:
        mkt = basket if basket is not None else market_values(daily, symbols, [d for d, _ in days], capital)
        _value_incidents(carnet, capital, days, mkt)
        _missed_rallies(carnet, capital, days, mkt, orders, daily)
        carnet.weeks = _weeks(capital, days, mkt, carnet)
    for w in warnings or []:
        carnet.incidents.append(Incident(today or (last_day or date.today()), "attention", "donnees", w))
    carnet.incidents.sort(key=lambda i: (i.day, LEVELS.index(i.level)), reverse=True)
    carnet.stats = _stats(carnet)
    return carnet


def _close_on(cs: list[Candle], d: date | None) -> Decimal | None:
    if d is None:
        return None
    closes = [c.close for c in cs if c.ts.date() <= d]
    return closes[-1] if closes else None


def _cycle_incidents(carnet: Carnet, cyc: Cycle) -> None:
    day = cyc.closed.date()
    if cyc.net >= 0:
        return
    if cyc.gross >= 0:
        carnet.incidents.append(
            Incident(
                day,
                "info",
                "frais",
                f"{cyc.symbol} : gain avant frais, mais les frais "
                f"({_fr(cyc.fees)} USDT) l'ont transformé en perte de {_fr(-cyc.net)} USDT.",
                cyc.symbol,
                cyc.net,
            )
        )
    elif cyc.net_pct <= BIG_LOSS_PCT:
        carnet.incidents.append(
            Incident(
                day,
                "attention",
                "grosse_perte",
                f"{cyc.symbol} : aller-retour perdant de {_fr(-cyc.net_pct)} % ({_fr(-cyc.net)} USDT).",
                cyc.symbol,
                cyc.net,
            )
        )
    # une petite perte (moins de 5 %) est normale pour ce genre de bot : visible dans les allers-retours, pas un problème


def _value_incidents(carnet: Carnet, capital: Decimal, days: list[tuple[date, Decimal]], mkt: list[Decimal]) -> None:
    peak, reached = capital, set()
    for d, v in days:
        if v > peak:
            peak, reached = v, set()
        dd = (1 - v / peak) * 100
        for step in DRAWDOWN_STEPS:
            if dd >= step and step not in reached:
                reached.add(step)
                level = "alerte" if step >= DRAWDOWN_ALERT else "attention"
                more = " C'est autant que la pire chute vue sur le passé." if step >= DRAWDOWN_ALERT else ""
                carnet.incidents.append(
                    Incident(
                        d,
                        level,
                        "chute",
                        f"Le bot est à −{_fr(dd, Decimal('0.1'))} % de son sommet (palier {step} % franchi).{more}",
                        None,
                        dd,
                    )
                )
    if not mkt or len(mkt) != len(days):
        return
    values = [capital] + [v for _, v in days]
    market = [capital] + mkt
    last_flag = None
    for k in range(LAG_DAYS, len(values)):
        bot = (values[k] / values[k - LAG_DAYS] - 1) * 100
        m = (market[k] / market[k - LAG_DAYS] - 1) * 100
        d = days[k - 1][0]
        if m - bot >= LAG_POINTS and (last_flag is None or (d - last_flag).days >= LAG_DAYS):
            last_flag = d
            carnet.incidents.append(
                Incident(
                    d,
                    "attention",
                    "retard_marche",
                    f"Sur 30 jours, le bot fait {_fr(bot, Decimal('0.1'))} % "
                    f"contre {_fr(m, Decimal('0.1'))} % pour le marché : {_fr(m - bot, Decimal('0.1'))} points de retard.",
                    None,
                    m - bot,
                )
            )


def _exposure(
    days: list[tuple[date, Decimal]], orders: list[dict], daily: dict[str, list[Candle]]
) -> dict[date, Decimal]:
    """Part investie (0 à 1) à la clôture de chaque jour, d'après les ordres et les clôtures journalières."""
    closes = {s: {c.ts.date(): c.close for c in cs} for s, cs in daily.items()}
    srt = sorted(orders, key=lambda o: o["time"])
    held: dict[str, Decimal] = {}
    i, out = 0, {}
    for d, v in days:
        end = datetime(d.year, d.month, d.day, tzinfo=UTC) + DAY
        while i < len(srt) and srt[i]["time"] < end:
            o = srt[i]
            held[o["symbol"]] = held.get(o["symbol"], ZERO) + (o["qty"] if o["side"] == "buy" else -o["qty"])
            i += 1
        inv = sum((q * closes.get(s, {}).get(d, ZERO) for s, q in held.items() if q), ZERO)
        out[d] = min(inv / v, Decimal(1)) if v else ZERO
    return out


def _week_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _missed_rallies(carnet, capital, days, mkt, orders, daily) -> None:
    if not mkt or len(mkt) != len(days):
        return
    expo = _exposure(days, orders, daily)
    weeks: dict[date, list[int]] = {}
    for k, (d, _) in enumerate(days):
        weeks.setdefault(_week_of(d), []).append(k)
    for wk, ks in weeks.items():
        if len(ks) < 7:
            continue  # semaine incomplète
        before = mkt[ks[0] - 1] if ks[0] else capital
        m = (mkt[ks[-1]] / before - 1) * 100
        cash = 1 - sum((expo[days[k][0]] for k in ks), ZERO) / len(ks)
        if m >= MISSED_RALLY_PCT and cash >= MISSED_RALLY_CASH:
            carnet.incidents.append(
                Incident(
                    days[ks[-1]][0],
                    "info",
                    "hausse_ratee",
                    f"Semaine du {wk.isoformat()} : le marché a pris "
                    f"{_fr(m, Decimal('0.1'))} % pendant que le bot restait surtout en cash "
                    f"({_fr(cash * 100, Decimal('1'))} % du temps).",
                    None,
                    m,
                )
            )


def _weeks(capital: Decimal, days: list[tuple[date, Decimal]], mkt: list[Decimal], carnet: Carnet) -> list[dict]:
    weeks: dict[date, list[int]] = {}
    for k, (d, _) in enumerate(days):
        weeks.setdefault(_week_of(d), []).append(k)
    out = []
    for wk, ks in sorted(weeks.items(), reverse=True):
        start = days[ks[0] - 1][1] if ks[0] else capital
        end = days[ks[-1]][1]
        bot = (end / start - 1) * 100
        m = None
        if mkt and len(mkt) == len(days):
            m0 = mkt[ks[0] - 1] if ks[0] else capital
            m = (mkt[ks[-1]] / m0 - 1) * 100
        last = wk + 7 * DAY
        orders = [e for e in carnet.entries if wk <= e.time.date() < last]
        closed = [c for c in carnet.cycles if c.closed and wk <= c.closed.date() < last]
        problems = [i for i in carnet.incidents if wk <= i.day < last]
        if m is None:
            verdict = "Pas de comparaison avec le marché."
        elif bot >= m:
            verdict = "Mieux que le marché cette semaine."
        else:
            verdict = "Moins bien que le marché cette semaine."
        out.append(
            {
                "week": wk.isoformat(),
                "days": len(ks),
                "start": _f(start),
                "end": _f(end),
                "return_pct": _f(bot),
                "market_pct": _f(m),
                "orders": len(orders),
                "wins": sum(1 for c in closed if c.net > 0),
                "losses": sum(1 for c in closed if c.net <= 0),
                "fees": _f(sum((e.fee for e in orders), ZERO), Decimal("0.0001")),
                "problems": len(problems),
                "verdict": verdict,
            }
        )
    return out


def _stats(carnet: Carnet) -> dict[str, Any]:
    closed = [c for c in carnet.cycles if c.closed]
    wins = [c for c in closed if c.net > 0]
    losses = [c for c in closed if c.net <= 0]
    gain = sum((c.net for c in wins), ZERO)
    loss = -sum((c.net for c in losses), ZERO)
    fees = sum((e.fee for e in carnet.entries), ZERO)
    by_level = {lvl: sum(1 for i in carnet.incidents if i.level == lvl) for lvl in LEVELS}
    by_kind: dict[str, int] = {}
    for i in carnet.incidents:
        by_kind[i.kind] = by_kind.get(i.kind, 0) + 1
    return {
        "orders": len(carnet.entries),
        "closed": len(closed),
        "open": len(carnet.cycles) - len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": _f(Decimal(len(wins)) / len(closed) * 100) if closed else None,
        "avg_win_pct": _f(sum((c.net_pct for c in wins), ZERO) / len(wins)) if wins else None,
        "avg_loss_pct": _f(sum((c.net_pct for c in losses), ZERO) / len(losses)) if losses else None,
        "profit_factor": _f(gain / loss) if loss else None,
        "best_pct": _f(max(c.net_pct for c in closed)) if closed else None,
        "worst_pct": _f(min(c.net_pct for c in closed)) if closed else None,
        "realized": _f(sum((c.net for c in closed), ZERO)),
        "fees": _f(fees, Decimal("0.0001")),
        "problems": by_level,
        "problem_kinds": by_kind,
    }


# --------------------------------------------------------------------------- #
# Export pour l'app
# --------------------------------------------------------------------------- #

SIDE_FR = {"buy": "achat", "sell": "vente"}


def to_json(carnet: Carnet, *, max_entries: int = 60, max_incidents: int = 60, max_weeks: int = 26) -> dict[str, Any]:
    return {
        "stats": carnet.stats,
        "entries": [
            {
                "time": e.time.astimezone(UTC).isoformat(timespec="minutes"),
                "symbol": e.symbol,
                "side": SIDE_FR[e.side],
                "price": _f(e.price),
                "value": _f(e.qty * e.price),
                "fee": _f(e.fee, Decimal("0.0001")),
                "reason": e.reason,
                "realized": _f(e.realized),
                "note": e.note,
            }
            for e in reversed(carnet.entries[-max_entries:])
        ],
        "cycles": [
            {
                "symbol": c.symbol,
                "opened": c.opened.isoformat(timespec="minutes"),
                "closed": c.closed.isoformat(timespec="minutes") if c.closed else None,
                "net": _f(c.net),
                "net_pct": _f(c.net_pct),
                "fees": _f(c.fees, Decimal("0.0001")),
                "orders": c.orders,
            }
            for c in sorted(carnet.cycles, key=lambda c: c.opened, reverse=True)[:max_entries]
        ],
        "incidents": [
            {
                "day": i.day.isoformat(),
                "level": i.level,
                "kind": i.kind,
                "symbol": i.symbol,
                "text": i.text,
            }
            for i in carnet.incidents[:max_incidents]
        ],
        "weeks": carnet.weeks[:max_weeks],
    }
