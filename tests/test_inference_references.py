"""Statistiques et références du protocole v2 (étape 3, annexe A2). Cas au résultat connu. AUCUN appel réseau."""

import math
import random
import socket
import statistics
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from copybot.backtest.inference import (
    PERIODS_PER_YEAR,
    daily_returns,
    deflated_sharpe,
    dsr_from_stats,
    expected_max_sharpe,
    moments,
    paired_block_bootstrap,
    sharpe,
)
from copybot.backtest.models import Candle
from copybot.backtest.references import (
    BEAR,
    BULL,
    NEUTRAL,
    basket_buy_and_hold,
    classify_regime,
    period_return,
    regime_check,
    vol_matched,
)

D = Decimal
UTC = timezone.utc
T0 = datetime(2024, 1, 1, tzinfo=UTC)
DAY = timedelta(days=1)
NO_COSTS = dict(taker_fee_pct=D(0), slippage_bps=D(0))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("appel réseau interdit pendant les tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def gauss_returns(n, seed, mu=0.0, sd=0.02):
    rng = random.Random(seed)
    return [rng.gauss(mu, sd) for _ in range(n)]


# --------------------------------------------------------------------------- Sharpe et rendements


def test_daily_returns_and_sharpe_by_hand():
    assert daily_returns([D(100), D(110), D(99)]) == pytest.approx([0.10, -0.10])
    rets = [0.01, -0.01, 0.02, 0.0]
    # moyenne 0,005 ; écarts 0,005 −0,015 0,015 −0,005 → variance (2,5+22,5+22,5+2,5)e-5 / 4 = 1,25e-4
    assert sharpe(rets) == pytest.approx(0.005 / math.sqrt(1.25e-4) * math.sqrt(365.25))
    assert sharpe([0.01, 0.01, 0.01]) == 0.0
    with pytest.raises(ValueError):
        daily_returns([D(100), D(0)])
    with pytest.raises(ValueError):
        sharpe([0.01])


# --------------------------------------------------------------------------- bootstrap


def naive_bootstrap_p(x, y, block, draws, seed):
    """Même tirage, mais en reconstruisant chaque série jour par jour (référence lente)."""
    n = len(x)
    k = -(-n // block)
    lengths = [block] * (k - 1) + [n - block * (k - 1)]
    rng = random.Random(seed)
    d = sharpe(x) - sharpe(y)
    count = 0
    for _ in range(draws):
        idx = []
        for length in lengths:
            a = rng.randrange(n)
            idx += [(a + j) % n for j in range(length)]
        d_star = sharpe([x[i] for i in idx]) - sharpe([y[i] for i in idx])
        count += d_star - d >= d - 1e-12
    return (1 + count) / (draws + 1)


def test_bootstrap_matches_slow_reference():
    x, y = gauss_returns(95, 1, mu=0.002), gauss_returns(95, 2)
    fast = paired_block_bootstrap(x, y, block=30, draws=300, seed=7)
    assert fast.p_value == pytest.approx(naive_bootstrap_p(x, y, 30, 300, 7), abs=1e-12)
    assert fast.n == 95 and fast.block == 30


def test_bootstrap_identical_series_is_pure_chance():
    x = gauss_returns(400, 3)
    r = paired_block_bootstrap(x, x)
    assert r.observed_diff == 0 and r.p_value == 1.0 and not r.passed


def test_bootstrap_clear_edge_passes_and_worse_fails():
    ref = gauss_returns(2000, 4, mu=0.0003)
    better = [0.5 * r + 0.002 for r in ref]  # moitié du risque, rendement nettement supérieur
    good = paired_block_bootstrap(better, ref)
    assert good.observed_diff > 0 and good.p_value < 0.01 and good.passed
    bad = paired_block_bootstrap(ref, better)
    assert bad.observed_diff < 0 and bad.p_value > 0.5 and not bad.passed


def test_bootstrap_false_alarm_rate_without_edge():
    """Sans avantage réel, le test ne doit conclure « pas dû au hasard » qu'environ 1 fois sur 10 au seuil 10 %.
    (Une seule simulation ne prouve rien : on en fait 200. Taux mesuré : 8 %.)"""
    ps = [
        paired_block_bootstrap(gauss_returns(500, 1000 + i), gauss_returns(500, 5000 + i), draws=500).p_value
        for i in range(200)
    ]
    rate = sum(p < 0.10 for p in ps) / len(ps)
    assert 0.03 <= rate <= 0.17


def test_bootstrap_is_deterministic_and_validates_inputs():
    x, y = gauss_returns(200, 8, mu=0.001), gauss_returns(200, 9)
    assert paired_block_bootstrap(x, y) == paired_block_bootstrap(x, y)
    assert paired_block_bootstrap(x, y).draws == 5000 and paired_block_bootstrap(x, y).seed == 42
    assert paired_block_bootstrap(x[:10], y[:10], block=30).block == 10  # bloc plus long que la série
    with pytest.raises(ValueError):
        paired_block_bootstrap(x, y[:-1])
    with pytest.raises(ValueError):
        paired_block_bootstrap([0.1], [0.1])


# --------------------------------------------------------------------------- Sharpe dégonflé


def test_dsr_reproduces_published_example():
    """Bailey et López de Prado (2014) : SR annualisé 2,5, T = 1 250 jours, asymétrie −3, kurtosis 10,
    100 essais, variance des Sharpe annualisés 0,5 (250 jours par an) → DSR ≈ 0,9004."""
    sr = 2.5 / math.sqrt(250)
    sr0 = expected_max_sharpe(0.5 / 250, 100)
    assert dsr_from_stats(sr, sr0, -3, 10, 1250) == pytest.approx(0.9004, abs=5e-5)


def test_expected_max_sharpe_by_hand():
    # Φ⁻¹(1 − 1/19) ≈ 1,6199 ; Φ⁻¹(1 − 1/(19 e)) ≈ 2,0667 ; γ ≈ 0,5772
    assert expected_max_sharpe(1.0, 19) == pytest.approx(0.42278 * 1.61985 + 0.57722 * 2.06674, abs=1e-3)
    assert expected_max_sharpe(4.0, 19) == pytest.approx(2 * expected_max_sharpe(1.0, 19))
    assert expected_max_sharpe(0.3, 1) == 0.0 and expected_max_sharpe(0.0, 19) == 0.0
    with pytest.raises(ValueError):
        expected_max_sharpe(-1, 19)


def test_dsr_on_returns():
    rets = gauss_returns(1500, 10, mu=0.002, sd=0.02)
    mean, sd, skew, kurt = moments(rets)
    assert mean == pytest.approx(statistics.fmean(rets)) and sd == pytest.approx(statistics.pstdev(rets))
    trials = [0.01, 0.02, 0.03, 0.04]
    r = deflated_sharpe(rets, trials)
    assert r.n_trials == 19 and r.t == 1500 and r.trials_variance == pytest.approx(statistics.variance(trials))
    assert r.sharpe == pytest.approx(mean / sd)
    assert r.dsr == pytest.approx(dsr_from_stats(r.sharpe, r.sr0, skew, kurt, 1500))
    # Plus d'essais ou plus de dispersion entre essais → Sharpe dégonflé plus faible.
    assert deflated_sharpe(rets, [0.0, 0.2]).dsr < r.dsr
    assert deflated_sharpe(rets, trials, n_trials=100).dsr < r.dsr


def test_dsr_equal_to_benchmark_is_half_and_no_edge_fails():
    assert dsr_from_stats(0.1, 0.1, 0.0, 3.0, 500) == pytest.approx(0.5)
    noise = gauss_returns(1000, 11, mu=0.0)
    assert not deflated_sharpe(noise, [0.0, 0.05, -0.05]).passed
    with pytest.raises(ValueError):
        deflated_sharpe([0.01] * 10, [0.0, 0.1])  # rendements constants
    with pytest.raises(ValueError):
        deflated_sharpe(noise, [0.1])


# --------------------------------------------------------------------------- B&H panier


def series(prices, start=T0, skip=()):
    out = []
    for i, p in enumerate(prices):
        if i in skip:
            continue
        p = D(str(p))
        out.append(Candle(start + i * DAY, p, p, p, p, D(1)))
    return out


def test_basket_equal_parts_and_monthly_rebalance_by_hand():
    # 31 jours de janvier puis 2 jours de février. A passe de 100 à 200 le 2 janvier ; B reste à 50.
    a = series([100] + [200] * 32)
    b = series([50] * 33)
    r = basket_buy_and_hold({"A": a, "B": b}, start=T0, end=T0 + 32 * DAY, initial_capital=D(10000), **NO_COSTS)
    # 1er janvier : 5 000 → 50 A, 5 000 → 100 B. Fin janvier : 50 × 200 + 100 × 50 = 15 000.
    assert r.curve[0].equity == D(10000) and r.curve[30].equity == D(15000)
    # 1er février : cible 7 500 chacun → on garde 37,5 A (vente de 12,5) et on achète 50 B.
    assert r.rebalances == 2 and r.holdings == {"A": D("37.5"), "B": D(150)}
    assert r.cash == 0 and r.final_equity == D(15000) and r.fees == 0


def test_basket_costs_are_prudent_and_cash_never_negative():
    a = series([100] * 40)
    costs = dict(initial_capital=D(10000), taker_fee_pct=D("0.1"), slippage_bps=D(5))
    r = basket_buy_and_hold({"A": a}, start=T0, end=T0 + 30 * DAY, **costs)
    price = D("100.05")  # 100 × (1 + 5 pb)
    qty = r.holdings["A"]
    # Quantité maximale telle que prix × q + 0,1 % de frais ≤ 10 000, au pas de 1e-8.
    assert qty * price * D("1.001") <= D(10000) < (qty + D("0.00001")) * price * D("1.001")
    assert r.cash >= 0 and r.fees > 0
    assert r.final_equity == r.cash + qty * 100 < D(10000)  # les coûts sont payés
    feb = basket_buy_and_hold({"A": a}, start=T0, end=T0 + 39 * DAY, **costs)
    assert feb.rebalances == 2 and feb.cash >= 0 and feb.holdings["A"] >= qty  # le reste de cash est réinvesti


def test_basket_new_pair_waits_next_month_and_asset_starts():
    a = series([100] * 40)
    late = series([10] * 40, skip=range(0, 10))  # B n'existe qu'à partir du 11 janvier
    r = basket_buy_and_hold({"A": a, "B": late}, start=T0, end=T0 + 20 * DAY, initial_capital=D(1000), **NO_COSTS)
    assert r.holdings == {"A": D(10)}  # B n'entre pas avant février
    r2 = basket_buy_and_hold({"A": a, "B": late}, start=T0, end=T0 + 39 * DAY, initial_capital=D(1000), **NO_COSTS)
    assert r2.holdings == {"A": D(5), "B": D(50)}
    # Début d'échange fixé au 15 février pour B : il n'entre qu'en mars, donc pas dans la période.
    r3 = basket_buy_and_hold(
        {"A": a, "B": late},
        start=T0,
        end=T0 + 39 * DAY,
        initial_capital=D(1000),
        asset_starts={"B": T0 + 45 * DAY},
        **NO_COSTS,
    )
    assert r3.holdings == {"A": D(10)}


def test_basket_missing_candle_on_rebalance_day_keeps_last_close():
    a = series([100] * 40)
    b = series([50] * 31 + [60] * 9, skip={31})  # pas de bougie B le 1er février
    r = basket_buy_and_hold({"A": a, "B": b}, start=T0, end=T0 + 39 * DAY, initial_capital=D(1000), **NO_COSTS)
    # 1er février : B absent → seul A est échangé ; B (10 unités) est valorisé à sa dernière clôture (50).
    feb1 = r.curve[31]
    assert feb1.equity == D(1000)
    assert r.holdings["B"] == D(10)
    assert r.final_equity == r.cash + r.holdings["A"] * 100 + D(10) * 60


def test_basket_calendar_bounds_and_errors():
    a = series([100] * 10)
    r = basket_buy_and_hold({"A": a}, start=T0 + 3 * DAY, end=T0 + 5 * DAY, initial_capital=D(100), **NO_COSTS)
    assert [p.time for p in r.curve] == [T0 + 3 * DAY, T0 + 4 * DAY, T0 + 5 * DAY]
    with pytest.raises(ValueError):
        basket_buy_and_hold({"A": a}, start=T0 + 50 * DAY, end=T0 + 60 * DAY, initial_capital=D(100), **NO_COSTS)
    with pytest.raises(ValueError):
        basket_buy_and_hold({"A": a}, start=T0, end=T0 + DAY, initial_capital=D(0), **NO_COSTS)


def test_basket_no_lookahead():
    rng = random.Random(12)
    prices = [100.0]
    for _ in range(119):
        prices.append(round(prices[-1] * math.exp(rng.gauss(0, 0.03)), 4))
    a, b = series(prices), series([p / 3 for p in prices[::-1]])
    kw = dict(start=T0, end=T0 + 119 * DAY, initial_capital=D(10000), taker_fee_pct=D("0.1"), slippage_bps=D(5))
    base = basket_buy_and_hold({"A": a, "B": b}, **kw)
    cut = T0 + 70 * DAY
    future = {s: [c if c.ts <= cut else Candle(c.ts, c.open * 3, c.high * 3, c.low * 3, c.close * 3, c.volume)
                  for c in cs] for s, cs in {"A": a, "B": b}.items()}  # fmt: skip
    altered = basket_buy_and_hold(future, **kw)
    assert [p for p in base.curve if p.time <= cut] == [p for p in altered.curve if p.time <= cut]


# --------------------------------------------------------------------------- volatilité égale et régimes


def test_vol_matched_by_hand():
    basket = [D(100), D(110), D(99), D("108.9")]  # +10 %, −10 %, +10 %
    strategy = [D(1000), D(1050), D("997.5"), D("1047.375")]  # +5 %, −5 %, +5 % : moitié de la volatilité
    r = vol_matched(basket, strategy, D(1000))
    assert r.weight == D("0.5")
    assert r.values == [D(1000), D(1050), D(995), D("1044.5")]
    wild = vol_matched(basket, [D(100), D(130), D(80), D(120)], D(500))
    assert wild.weight == 1 and wild.values == [D(500), D(550), D(495), D("544.5")]
    flat = vol_matched([D(100)] * 4, strategy, D(1000))
    assert flat.weight == 0 and flat.values == [D(1000)] * 4
    with pytest.raises(ValueError):
        vol_matched(basket, strategy[:3], D(1000))


def test_regime_classification_bounds():
    assert classify_regime(D("-0.2001")) == BEAR
    assert classify_regime(D("-0.20")) == NEUTRAL == classify_regime(D("0.20")) == classify_regime(D(0))
    assert classify_regime(D("0.2001")) == BULL
    assert period_return([D(100), D(80)]) == D("-0.2")


def test_regime_check_by_hand():
    ok = regime_check([(D("-0.10"), D("-0.30")), (D("0.20"), D("0.50")), (D("0.01"), D("0.05"))])
    assert ok.passed and ok.summaries[NEUTRAL].passed is None and ok.summaries[NEUTRAL].periods == 1
    # Deux périodes baissières composées : panier 0,7 × 0,7 − 1 = −51 % ; stratégie 0,8 × 0,9 − 1 = −28 %.
    # Règle : −28 % > 0,5 × −51 % = −25,5 % ? Non → critère 7 non rempli.
    bad = regime_check([(D("-0.20"), D("-0.30")), (D("-0.10"), D("-0.30")), (D("0.40"), D("0.50"))])
    assert bad.summaries[BEAR].basket_return == D("-0.51") and bad.summaries[BEAR].strategy_return == D("-0.28")
    assert not bad.passed and "baissier" in bad.reason
    # Haussier : il faut au moins 30 % du gain du panier (0,15 sur 0,50 : rempli tout juste).
    assert regime_check([(D(0), D("-0.5")), (D("0.15"), D("0.50"))]).passed
    assert not regime_check([(D(0), D("-0.5")), (D("0.1499"), D("0.50"))]).passed
    missing = regime_check([(D("0.3"), D("0.5")), (D("0.1"), D("0.1"))])
    assert not missing.passed and "aucune période" in missing.reason and "baissier" in missing.reason


def test_periods_per_year_matches_metrics():
    from copybot.backtest.metrics import YEAR_SECONDS

    assert PERIODS_PER_YEAR == YEAR_SECONDS / 86400
