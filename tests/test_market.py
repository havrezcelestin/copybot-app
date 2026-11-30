from decimal import Decimal

import pytest

from copybot.arms.slippage import SlippageModel, adverse_price, compute_fees
from copybot.config import load_settings
from copybot.market.price_feed import Bar, CsvPriceFeed, SyntheticPriceFeed, price_feed_from_settings
from copybot.models import Action
from tests.helpers import BASE_CONFIG, T0, H, bar, flat_feed, make_settings

D = Decimal


def synth(symbols=("AAPL", "MSFT"), seed=42, **kw):
    kw.setdefault("horizon_days", 10)
    return SyntheticPriceFeed(symbols, T0, seed=seed, **kw)


def bars_of(feed, symbol):
    return feed.bars_between(symbol, T0 - H, T0 + 10_000 * H)


# --- Prix synthétiques ----------------------------------------------------- #


def test_same_seed_same_prices():
    assert bars_of(synth(seed=7), "AAPL") == bars_of(synth(seed=7), "AAPL")


def test_different_seed_different_prices():
    assert bars_of(synth(seed=7), "AAPL") != bars_of(synth(seed=8), "AAPL")


def test_symbol_prices_independent_of_other_symbols():
    alone = bars_of(synth(symbols=["AAPL"]), "AAPL")
    with_others = bars_of(synth(symbols=["TSLA", "AAPL", "MSFT"]), "AAPL")
    assert alone == with_others


def test_synthetic_bars_are_consistent():
    feed = synth(horizon_days=30, gap_probability=0.05, initial_prices={"AAPL": D("190")})
    bars = bars_of(feed, "AAPL")
    assert len(bars) == 30 * 24 + 1
    assert bars[0].close == D("190.00")
    for b in bars:  # Bar valide déjà high/low à la construction
        assert b.low > 0 and b.low <= min(b.open, b.close) and b.high >= max(b.open, b.close)
        assert b.close == b.close.quantize(D("0.01"))


def test_gaps_are_generated():
    bars = bars_of(synth(gap_probability=1.0, gap_max_pct=8.0), "AAPL")
    gaps = sum(1 for a, b in zip(bars, bars[1:]) if abs(b.open - a.close) / a.close > D("0.005"))
    assert gaps > len(bars) // 2


def test_from_default_settings():
    feed = price_feed_from_settings(load_settings())
    assert feed.price_at("AAPL", T0) == D("190.00")
    assert set(feed.symbols) == {"AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "TSLA", "SPY"}


# --- Requêtes de prix ------------------------------------------------------ #


def test_price_at_uses_last_closed_bar():
    feed = flat_feed([100, 110, 120])
    assert feed.price_at("AAPL", T0 - H) is None
    assert feed.price_at("AAPL", T0) == D(100)
    assert feed.price_at("AAPL", T0 + H / 2) == D(100)  # barre suivante pas encore close
    assert feed.price_at("AAPL", T0 + H) == D(110)
    assert feed.price_at("AAPL", T0 + 99 * H) == D(120)
    assert feed.price_at("MSFT", T0) is None


def test_bars_between_is_half_open():
    feed = flat_feed([100, 110, 120])
    assert [b.close for b in feed.bars_between("AAPL", T0, T0 + 2 * H)] == [D(110), D(120)]


def test_invalid_bar_refused():
    with pytest.raises(ValueError):
        Bar("AAPL", T0, D(100), D(99), D(98), D(100))  # high < open
    with pytest.raises(ValueError):
        bar(T0, 0)


# --- CSV ------------------------------------------------------------------- #


def test_csv_feed(tmp_path):
    f = tmp_path / "prices.csv"
    f.write_text(
        "time,symbol,open,high,low,close\n"
        "2026-01-05T14:30:00Z,aapl,100,101,99,100.5\n"
        "2026-01-05T15:30:00Z,AAPL,100.5,102,100,101\n",
        encoding="utf-8",
    )
    feed = CsvPriceFeed(f)
    assert feed.price_at("AAPL", T0 + H) == D(101)


def test_csv_feed_errors(tmp_path):
    f = tmp_path / "bad.csv"
    f.write_text("time,symbol,open,high,low,close\n2026-01-05T14:30:00Z,AAPL,100,90,80,95\n", encoding="utf-8")
    with pytest.raises(ValueError, match="ligne 2"):
        CsvPriceFeed(f)
    f.write_text("time,symbol,close\n", encoding="utf-8")
    with pytest.raises(ValueError, match="colonnes manquantes"):
        CsvPriceFeed(f)


# --- Slippage et frais ----------------------------------------------------- #


def test_fixed_slippage_always_adverse():
    m = SlippageModel("fixed_bps", D(10))
    assert m.apply(Action.BUY, D(100)) == D("100.1000")
    assert m.apply(Action.SELL, D(100)) == D("99.9000")


def test_adverse_rounding_direction():
    assert adverse_price(Action.BUY, D("33.33333"), D(0)) == D("33.3334")
    assert adverse_price(Action.SELL, D("33.33337"), D(0)) == D("33.3333")


def test_random_slippage_reproducible_and_bounded():
    a = [SlippageModel("random_bps", D(5), seed=1).draw_bps() for _ in range(1)]
    m1, m2, m3 = (SlippageModel("random_bps", D(5), seed=s) for s in (1, 1, 2))
    s1 = [m1.draw_bps() for _ in range(200)]
    s2 = [m2.draw_bps() for _ in range(200)]
    s3 = [m3.draw_bps() for _ in range(200)]
    assert s1 == s2 and s1 != s3 and a[0] == s1[0]
    assert all(D(0) <= x <= D(10) for x in s1)
    assert m1.max_bps == D(10)


def test_fees():
    assert compute_fees(D(1000), D(1), D(10)) == D("2.00")
    assert compute_fees(D("333.33"), D(0), D(1)) == D("0.04")  # arrondi au centime supérieur


def test_settings_reject_csv_without_file():
    from copybot.config import ConfigError

    with pytest.raises(ConfigError, match="csv_file"):
        make_settings(market={"source": "csv"})
    assert BASE_CONFIG["simulation"]["mode"] == "paper"
