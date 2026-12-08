"""Carnet de bord et évolution sous contrôle (docs/evolution_protocol.md). Aucun appel réseau, aucun ordre réel."""

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from copybot.backtest.models import Candle
from copybot.forward import carnet as cn
from copybot.forward import evolution as ev
from copybot.forward import tracker as tr
from tests.test_forward import NOW, T0, data, no_network  # noqa: F401 (fixture réseau)

D = Decimal
UTC = timezone.utc
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
ROOT = Path(__file__).resolve().parents[1]
SYMS = ["BTC/USDT", "ETH/USDT", "SOL/USDT"]


def t(day: int, hour: int = 0) -> datetime:
    return datetime(2027, 1, 1, tzinfo=UTC) + day * DAY + hour * HOUR


def order(day, sym, side, qty, price, fee, hour=0):
    return {"time": t(day, hour), "symbol": sym, "side": side, "qty": D(qty), "price": D(price), "fee": D(fee)}


def flat_daily(n=80, prices=None, start=None):
    """Bougies journalières plates (ou selon ``prices`` : {jour: prix}) pour les trois paires."""
    start = start or t(-60)
    out = {}
    for s in SYMS:
        cs = []
        for k in range(n):
            p = D((prices or {}).get((s, k), (prices or {}).get(k, 100)))
            cs.append(Candle(start + k * DAY, p, p, p, p, D(1)))
        out[s] = cs
    return out


def days_of(values, first=0):
    return [((t(first + k)).date(), D(v)) for k, v in enumerate(values)]


def reason(o, held):
    return "raison"


def build(**kw):
    base = dict(capital=D(100), days=[], orders=[], daily=flat_daily(), symbols=SYMS, reason=reason)
    base.update(kw)
    return cn.build(**base)


# --------------------------------------------------------------------------- #
# Allers-retours et résultats (Decimal exact)
# --------------------------------------------------------------------------- #


def test_round_trip_result_is_exact_decimal():
    c = build(orders=[order(1, "BTC/USDT", "buy", 1, 100, "0.1"), order(3, "BTC/USDT", "sell", 1, 110, "0.11")])
    (cyc,) = c.cycles
    assert cyc.closed == t(3) and cyc.net == D("9.79") and cyc.fees == D("0.21")
    sell = c.entries[1]
    assert sell.realized == D("9.79")  # 110 − 0,11 − (100 + 0,1)
    assert c.stats["wins"] == 1 and c.stats["closed"] == 1 and c.stats["open"] == 0


def test_partial_sells_use_weighted_average_cost():
    orders = [
        order(1, "ETH/USDT", "buy", 2, 100, 0),
        order(2, "ETH/USDT", "buy", 2, 120, 0),
        order(3, "ETH/USDT", "sell", 2, 130, 0),  # coût moyen 110 : +40
        order(4, "ETH/USDT", "sell", 2, 100, 0),  # −20
    ]
    c = build(orders=orders)
    assert [e.realized for e in c.entries[2:]] == [D(40), D(-20)]
    (cyc,) = c.cycles
    assert cyc.net == D(20) and cyc.orders == 4 and sum(e.realized for e in c.entries[2:]) == cyc.net


def test_open_position_valued_at_last_close():
    daily = flat_daily(prices={k: 100 if k < 62 else 150 for k in range(80)})
    c = build(orders=[order(1, "SOL/USDT", "buy", 1, 100, 0)], days=days_of([100, 100, 125]), daily=daily)
    (cyc,) = c.cycles
    assert cyc.closed is None and cyc.open_value == D(150) and cyc.net == D(50)
    assert c.stats["open"] == 1 and c.stats["closed"] == 0


def test_sell_without_position_is_refused():
    import pytest

    with pytest.raises(ValueError, match="sans position"):
        build(orders=[order(1, "BTC/USDT", "sell", 1, 100, 0)])


# --------------------------------------------------------------------------- #
# Problèmes (types et seuils figés)
# --------------------------------------------------------------------------- #


def kinds(c):
    return [i.kind for i in c.incidents]


def test_small_loss_is_not_a_problem_big_loss_and_fees_are():
    orders = [
        order(1, "BTC/USDT", "buy", 1, 100, 0),
        order(2, "BTC/USDT", "sell", 1, 99, 0),  # −1 % : normal
        order(3, "ETH/USDT", "buy", 1, 100, 0),
        order(4, "ETH/USDT", "sell", 1, 94, 0),  # −6 % : grosse perte
        order(5, "SOL/USDT", "buy", 1, 100, "0.3"),
        order(6, "SOL/USDT", "sell", 1, "100.2", "0.3"),  # +0,2 avant frais, −0,4 après
    ]
    c = build(orders=orders)
    assert sorted(kinds(c)) == ["frais", "grosse_perte"]
    big = next(i for i in c.incidents if i.kind == "grosse_perte")
    assert big.level == "attention" and "6,00 %" in big.text  # virgule décimale française


def test_drawdown_steps_once_per_peak_and_alert_at_33():
    values = [100, 89, 95, 79, 120, 108, 66]  # −11 %, −21 %, nouveau sommet, −10 %, −45 %
    c = build(days=days_of(values))
    falls = sorted((i.day, i.level) for i in c.incidents if i.kind == "chute")
    d = [x for x, _ in days_of(values)]
    assert falls == sorted(
        [
            (d[1], "attention"),
            (d[3], "attention"),
            (d[5], "attention"),
            (d[6], "attention"),
            (d[6], "alerte"),
        ]
    )


def test_lagging_market_flagged_at_most_once_per_30_days():
    n = 70
    bot = [100] * n
    market = [D(100) + D(k) for k in range(1, n + 1)]  # +30 % sur 30 jours au début
    c = build(days=days_of(bot), basket=market)
    lags = [i for i in c.incidents if i.kind == "retard_marche"]
    assert len(lags) == 2 and (lags[0].day - lags[1].day).days >= 30


def test_missed_rally_needs_full_week_in_cash():
    # 2027-01-04 est un lundi : 7 jours complets, marché +6 %, bot en cash
    first = (date(2027, 1, 4) - date(2027, 1, 1)).days
    days = days_of([100] * 7, first=first)
    market = [D(100) + D(k) for k in range(1, 8)]
    c = build(days=days, basket=market)
    assert kinds(c) == ["hausse_ratee"]
    # même semaine, mais le bot est investi tout le temps : pas de problème
    daily = flat_daily()
    invested = build(days=days, basket=market, daily=daily, orders=[order(first - 1, "BTC/USDT", "buy", 1, 100, 0)])
    assert "hausse_ratee" not in kinds(invested)


def test_market_fallback_sale_is_noted_with_its_cost():
    bars = [Candle(t(0, h), D(100), D(110), D(99), D(100 + h), D(1)) for h in range(6)]
    hourly = {"BTC/USDT": bars}
    cost = cn.market_fallback_cost(hourly)
    limit_fill = order(0, "BTC/USDT", "sell", 2, 102, 0, hour=3)  # = clôture de 2 h : limite remplie
    fallback = order(0, "BTC/USDT", "sell", 2, 101, 0, hour=4)  # limite (clôture de 2 h = 102) ratée
    assert cost(limit_fill) is None
    assert cost(fallback) == D(2)
    c = build(
        orders=[order(0, "BTC/USDT", "buy", 2, 100, 0, hour=1), fallback],
        fallback_cost=cost,
    )
    (inc,) = [i for i in c.incidents if i.kind == "sortie_marche"]
    assert inc.amount == D(2) and c.entries[-1].note


def test_stale_data_warning_becomes_problem():
    c = build(warnings=["BTC/USDT : dernière bougie close il y a 5 jours"], today=date(2027, 2, 1))
    assert kinds(c) == ["donnees"] and c.incidents[0].level == "attention"


def test_weeks_summary():
    first = (date(2027, 1, 4) - date(2027, 1, 1)).days
    days = days_of([101, 102, 103, 104, 105, 106, 110, 99], first=first)
    market = [D(100)] * 8
    orders = [order(first, "BTC/USDT", "buy", 1, 100, "0.1"), order(first + 2, "BTC/USDT", "sell", 1, 104, "0.1")]
    c = build(days=days, basket=market, orders=orders)
    w2, w1 = c.weeks
    assert w1["week"] == "2027-01-04" and w1["days"] == 7 and w1["return_pct"] == 10.0 and w1["orders"] == 2
    assert w1["wins"] == 1 and w1["verdict"].startswith("Mieux")
    assert w2["week"] == "2027-01-11" and w2["return_pct"] == -10.0 and w2["verdict"].startswith("Moins")


def test_to_json_is_serializable_and_most_recent_first():
    orders = [order(k, "BTC/USDT", "buy" if k % 2 == 0 else "sell", 1, 100 + k, 0) for k in range(10)]
    j = cn.to_json(build(orders=orders, days=days_of([100] * 10)), max_entries=4)
    json.dumps(j)
    assert len(j["entries"]) == 4 and j["entries"][0]["time"] > j["entries"][-1]["time"]
    assert {e["side"] for e in j["entries"]} <= {"achat", "vente"}


def test_main_bot_reasons_follow_btc_filter():
    rising = flat_daily(prices={k: 100 + k for k in range(80)})
    falling = flat_daily(prices={k: 200 - k for k in range(80)})
    o_buy, o_sell = order(5, "ETH/USDT", "buy", 1, 100, 0), order(5, "ETH/USDT", "sell", 1, 100, 0)
    assert "au-dessus" in cn.main_reason(rising)(o_buy, D(0))
    assert "Rééquilibrage" in cn.main_reason(rising)(o_buy, D(1))
    assert "sous sa moyenne" in cn.main_reason(falling)(o_sell, D(1))
    assert "agitée" in cn.main_reason(rising)(o_sell, D(1))


# --------------------------------------------------------------------------- #
# Évolution sous contrôle
# --------------------------------------------------------------------------- #


def test_review_calendar():
    assert ev.reviews(date(2026, 12, 8)) == (None, date(2027, 3, 10))
    assert ev.reviews(date(2027, 3, 9)) == (None, date(2027, 3, 10))
    assert ev.reviews(date(2027, 3, 10)) == (date(2027, 3, 10), date(2027, 6, 9))
    assert ev.reviews(date(2027, 7, 1)) == (date(2027, 6, 9), date(2027, 9, 8))


def bot(name, values, closed=0):
    c = cn.Carnet()
    c.stats = {"closed": closed}
    return ev.Bot(name, D(100), days_of(values), c)


def test_duel_too_early_then_promotion():
    n = ev.MIN_DAYS
    main = bot("p", [100] * n)
    chal = bot("c", [101] * (n - 1) + [120], closed=ev.MIN_CYCLES)
    market = [D(110)] * n
    early = ev.duel(bot("p", [100] * 10), bot("c", [120] * 10, closed=50), market)
    assert early["status"].startswith("trop tôt") and all(c["ok"] is None for c in early["criteria"][1:])
    res = ev.duel(main, chal, market)
    assert res["status"].startswith("promotion possible")
    assert [c["ok"] for c in res["criteria"]] == [True, True, True, True]
    few = ev.duel(main, bot("c", [101] * (n - 1) + [120], closed=ev.MIN_CYCLES - 1), market)
    assert few["status"].startswith("trop tôt")


def test_duel_elimination_rules():
    crash = ev.duel(bot("p", [100] * 5), bot("c", [100, 60, 49, 55, 60], closed=3), None)
    assert crash["status"].startswith("éliminé") and crash["elimination"][0]["ok"] is True
    n = ev.MIN_DAYS
    lag = ev.duel(bot("p", [100] * n), bot("c", [100] * (n - 1) + [85], closed=40), [D(110)] * n)
    assert lag["status"].startswith("éliminé") and lag["elimination"][1]["ok"] is True
    ok = ev.duel(bot("p", [100] * n), bot("c", [100] * (n - 1) + [95], closed=40), [D(110)] * n)
    assert not ok["status"].startswith("éliminé")


def test_pistes_come_from_fixed_table_and_change_nothing():
    c = cn.Carnet()
    c.incidents = [cn.Incident(date(2027, 1, k), "info", "frais", "x") for k in range(1, 4)] + [
        cn.Incident(date(2027, 1, 5), "info", "sortie_marche", "y"),
        cn.Incident(date(2027, 1, 6), "alerte", "chute", "z"),
    ]
    p = ev.pistes({"c": c})
    assert [x["kind"] for x in p] == ["frais", "chute"]  # même piste pour frais et sortie_marche : une seule fois
    assert p[0]["piste"] == ev.PISTES["frais"]
    st = ev.status(bot("p", [100] * 3), None, None, date(2027, 1, 7))
    assert st["duel"] is None and "rien n'est changé" in st["rule"]


def test_protocol_thresholds_match_code():
    text = (ROOT / "docs" / "evolution_protocol.md").read_text(encoding="utf-8")
    for needle in (
        "au moins 5 %",
        "10 %, puis 20 %",
        "au moins 33 %",
        "au moins 10 points",
        "au moins 5 %",
        "au moins 80 %",
        "91 jours",
        "**182 jours**",
        "**30 allers-retours terminés**",
        "atteint 50 %",
        "**2 nouveaux challengers par revue**",
    ):
        assert needle in text, needle
    assert cn.BIG_LOSS_PCT == -5 and cn.DRAWDOWN_STEPS == (10, 20, 33) and cn.LAG_POINTS == 10
    assert cn.MISSED_RALLY_PCT == 5 and cn.MISSED_RALLY_CASH == D("0.8") and ev.REVIEW_EVERY.days == 91
    assert ev.MIN_DAYS == 182 and ev.MIN_CYCLES == 30 and ev.ELIM_DD == 50


def test_protocol_fingerprint_is_checked_by_doctor():
    from copybot import doctor

    text = (ROOT / "docs" / "evolution_protocol.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == doctor.EVOLUTION_SHA256


# --------------------------------------------------------------------------- #
# Bout en bout : export de l'app et revue
# --------------------------------------------------------------------------- #


def test_export_includes_logbook_consistent_with_orders(tmp_path):
    from copybot.forward.export import build_status_and_carnet

    paths = tr.Paths(tmp_path / "forward")
    tr.init(paths, now=NOW)
    tr.update(paths, data(360), now=T0 + 360 * DAY)
    st, c = build_status_and_carnet(paths, data(360), now=T0 + 360 * DAY)
    assert len(c.entries) == len(st["orders"]) == st["summary"]["orders"]
    assert abs(float(sum((e.fee for e in c.entries), D(0))) - st["summary"]["fees"]) < 0.01
    assert all(e.reason for e in c.entries)
    assert c.days[-1][1] == D(tr.compute(tr.load_config(paths), data(360), now=NOW).days[-1]["value"])
    json.dumps(cn.to_json(c))


def test_paper_export_and_review_cli(tmp_path, monkeypatch):
    from copybot.forward import cli as fcli

    paths = tr.Paths(tmp_path / "forward")
    tr.init(paths, now=NOW)
    monkeypatch.setattr(fcli, "_load", lambda args, cfg: data(330))

    class FixedNow(datetime):
        @classmethod
        def now(cls, tz=None):
            return T0 + 330 * DAY

    monkeypatch.setattr(fcli, "datetime", FixedNow)
    tr.update(paths, data(330), now=T0 + 330 * DAY)
    out = tmp_path / "app"
    args = type(
        "A", (), {"dir": str(paths.root), "paper_command": "export", "out": str(out), "config": None, "db": None}
    )
    assert fcli.run_paper(args) == 0
    st = json.loads((out / "status.json").read_text(encoding="utf-8"))
    assert set(st["carnet"]) == {"main", "evolution"} and st["carnet"]["evolution"]["duel"] is None
    assert len(st["carnet"]["main"]["entries"]) == min(60, st["summary"]["orders"])
    args.paper_command = "review"
    assert fcli.run_paper(args) == 0
    (review,) = (paths.root / "revues").glob("*.md")
    assert "Cette revue ne change rien" in review.read_text(encoding="utf-8")
