import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from copybot.config import load_settings
from copybot.eyes import (
    ChannelMockSource,
    DisclosureMockSource,
    PortfolioMockSource,
    SourceError,
    sources_from_settings,
)
from copybot.eyes.portfolio_mock import diff_snapshots
from copybot.market.price_feed import price_feed_from_settings
from copybot.models import RejectReason as R
from copybot.models import SizeType, SourceKind
from copybot.parser.text_parser import SignalParser

D = Decimal
SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"
SETTINGS = load_settings()
PARSER = SignalParser.from_settings(SETTINGS)


def parse_all(signals):
    return [PARSER.parse(s) for s in signals]


def reason_of(result):
    return None if result.ok else result.rejection.reason


# =========================================================================== #
# Canal texte
# =========================================================================== #


@pytest.fixture(scope="module")
def channel():
    return ChannelMockSource("channel:demo", SAMPLES / "channel_signals.txt").load()


# Résultat attendu du PARSEUR pour chaque message (None = intention valide).
# Les refus du module de risque seront vérifiés avec le pipeline (étape 5).
EXPECTED_CHANNEL = [
    None,
    None,
    None,
    R.AMBIGUOUS,
    None,
    None,
    R.SHORT_NOT_ALLOWED,
    R.SYMBOL_NOT_ALLOWED,
    None,
    None,
    None,
    None,
    R.AMBIGUOUS,
    None,
    None,
    None,
    R.AMBIGUOUS,
    R.INVALID_STOP,
    None,
    None,
    None,
    R.INVALID_SIZE,
    None,
    None,
    None,
]


def test_channel_sample_loads(channel):
    assert len(channel) == 25
    assert all(s.kind is SourceKind.CHANNEL and s.event_at is None for s in channel)
    assert [s.received_at for s in channel] == sorted(s.received_at for s in channel)
    assert channel[0].payload == "🚀 Achat $NVDA 1000 $ SL 120"


def test_channel_sample_parser_outcomes(channel):
    assert [reason_of(r) for r in parse_all(channel)] == EXPECTED_CHANNEL


def test_channel_duplicate_has_same_id(channel):
    assert channel[0].id == channel[1].id
    assert channel[0].received_at != channel[1].received_at
    assert len({s.id for s in channel}) == 24


def test_channel_sample_covers_all_size_types(channel):
    types = {r.intent.size.type for r in parse_all(channel) if r.ok}
    assert types == set(SizeType)


def write(tmp_path, name, content):
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    return p


def test_channel_ignores_comments_and_blanks(tmp_path):
    p = write(tmp_path, "c.txt", "# titre\n\n   \n2026-01-05T15:00:00+01:00 | BUY AAPL 1 action | note\n")
    [sig] = ChannelMockSource("c", p).load()
    assert sig.payload == "BUY AAPL 1 action | note"  # seul le premier « | » sépare
    assert sig.received_at == datetime(2026, 1, 5, 14, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "line, match",
    [
        ("BUY AAPL 1 action", "format attendu"),
        ("2026-01-05T15:00:00 | BUY AAPL 1 action", "fuseau"),
        ("hier | BUY AAPL 1 action", "illisible"),
        (" | BUY AAPL 1 action", "manquante"),
    ],
)
def test_channel_errors_give_line_number(tmp_path, line, match):
    p = write(tmp_path, "c.txt", "# ok\n" + line + "\n")
    with pytest.raises(SourceError, match=match) as exc:
        ChannelMockSource("c", p).load()
    assert "ligne 2" in str(exc.value)


def test_missing_file(tmp_path):
    with pytest.raises(SourceError, match="introuvable"):
        ChannelMockSource("c", tmp_path / "absent.txt").load()


# =========================================================================== #
# Déclarations décalées
# =========================================================================== #


@pytest.fixture(scope="module")
def disclosures():
    return DisclosureMockSource("disclosure:demo", SAMPLES / "disclosures.json").load()


def test_disclosure_sample_lags(disclosures):
    assert len(disclosures) == 12
    lags = [s.source_lag.days for s in disclosures]
    assert sorted(set(lags)) == [2, 15, 18, 30, 45, 74]
    assert lags.count(45) == 6
    assert all(s.source_lag.seconds == 3600 for s in disclosures)  # trade 15:00, publication 16:00 à J+n
    assert all(s.kind is SourceKind.DISCLOSURE for s in disclosures)


def test_disclosure_lag_matches_documented_value(disclosures):
    raw = json.loads((SAMPLES / "disclosures.json").read_text(encoding="utf-8"))["disclosures"]
    documented = {(d["symbol"], d["trade_date"]): d["_lag_days"] for d in raw}
    for s in disclosures:
        key = (s.payload["symbol"], s.event_at.isoformat().replace("+00:00", "Z"))
        assert documented[key] == s.source_lag.days


def test_disclosure_mapping(disclosures):
    results = parse_all(disclosures)
    by = {
        (s.payload["symbol"], s.payload["transaction"], s.event_at.date().isoformat()): r
        for s, r in zip(disclosures, results)
    }
    buy = by[("NVDA", "purchase", "2026-01-06")].intent
    assert (buy.size.type, buy.size.value) == (SizeType.NOTIONAL, D(500))
    full = by[("NVDA", "sale_full", "2026-02-24")].intent
    assert (full.size.type, full.size.value) == (SizeType.PERCENT_POSITION, D(100))
    part = by[("MSFT", "sale_partial", "2026-02-03")].intent
    assert (part.size.type, part.size.value) == (SizeType.PERCENT_POSITION, D(50))
    assert reason_of(by[("GME", "purchase", "2026-01-20")]) is R.SYMBOL_NOT_ALLOWED
    assert sum(r.ok for r in results) == 11


def test_disclosure_metadata_kept_for_audit(disclosures):
    s = disclosures[0]
    assert "fictif" in s.payload["filer"] or "fictive" in s.payload["filer"]
    assert s.payload["amount_range"]


def test_disclosure_custom_sizing():
    [first, *_] = DisclosureMockSource(
        "d", SAMPLES / "disclosures.json", copy_notional=D(250), partial_sale_pct=D(25)
    ).load()
    assert first.payload["notional"] == "250"


def _disc(tmp_path, **override):
    item = {
        "symbol": "AAPL",
        "transaction": "purchase",
        "trade_date": "2026-01-06T15:00:00Z",
        "disclosed_at": "2026-02-20T14:00:00Z",
    }
    item.update(override)
    return write(tmp_path, "d.json", json.dumps({"disclosures": [item]}))


@pytest.mark.parametrize(
    "override, match",
    [
        ({"disclosed_at": "2026-01-01T00:00:00Z"}, "précède"),
        ({"transaction": "gift"}, "inconnue"),
        ({"trade_date": "2026-01-06"}, "fuseau"),
        ({"disclosed_at": None}, "manquante"),
    ],
)
def test_disclosure_errors(tmp_path, override, match):
    with pytest.raises(SourceError, match=match):
        DisclosureMockSource("d", _disc(tmp_path, **override)).load()


def test_disclosure_bad_file(tmp_path):
    with pytest.raises(SourceError, match="JSON"):
        DisclosureMockSource("d", write(tmp_path, "d.json", "{oops")).load()
    with pytest.raises(SourceError, match="disclosures"):
        DisclosureMockSource("d", write(tmp_path, "d.json", "[]")).load()


# =========================================================================== #
# Portefeuille : différences entre instantanés
# =========================================================================== #


@pytest.fixture(scope="module")
def portfolio():
    return PortfolioMockSource("portfolio:demo", SAMPLES / "portfolio_snapshots.json").load()


def summary(signals):
    return [
        (s.received_at.date().isoformat(), s.payload["action"], s.payload["symbol"], s.payload["percent"])
        for s in signals
    ]


def test_portfolio_sample_diffs(portfolio):
    assert summary(portfolio) == [
        # 1er instantané : copie initiale
        ("2026-02-23", "BUY", "AAPL", "15.00"),
        ("2026-02-23", "BUY", "BRK.B", "8.00"),
        ("2026-02-23", "BUY", "MSFT", "12.00"),
        ("2026-02-23", "BUY", "NVDA", "10.00"),
        ("2026-02-23", "BUY", "SPY", "20.00"),
        # 1 -> 2 : AAPL +0,3 pt ignoré (bruit) ; ventes avant achats
        ("2026-03-23", "SELL", "NVDA", "50.00"),
        ("2026-03-23", "BUY", "MSFT", "6.00"),
        ("2026-03-23", "BUY", "TSLA", "6.00"),
        # 2 -> 3
        ("2026-04-20", "SELL", "AAPL", "34.64"),
        ("2026-04-20", "SELL", "BRK.B", "100.00"),
        ("2026-04-20", "SELL", "NVDA", "100.00"),
        ("2026-04-20", "BUY", "AMZN", "7.00"),
        ("2026-04-20", "BUY", "SPY", "2.00"),
        # 3 -> 4
        ("2026-05-18", "SELL", "MSFT", "100.00"),
        ("2026-05-18", "BUY", "GOOGL", "9.00"),
        ("2026-05-18", "BUY", "TSLA", "6.00"),
    ]


def test_portfolio_signals_are_delayed_45_days(portfolio):
    assert {s.source_lag for s in portfolio} == {timedelta(days=44, hours=17)}  # 21:00 -> 14:00 J+45
    assert all(s.kind is SourceKind.PORTFOLIO for s in portfolio)


def test_portfolio_signals_parse(portfolio):
    results = parse_all(portfolio)
    refused = [(s.payload["symbol"], reason_of(r)) for s, r in zip(portfolio, results) if not r.ok]
    assert refused == [("BRK.B", R.SYMBOL_NOT_ALLOWED), ("BRK.B", R.SYMBOL_NOT_ALLOWED)]
    sell = next(
        r.intent
        for s, r in zip(portfolio, results)
        if s.payload["symbol"] == "AAPL" and r.ok and r.intent.action == "SELL"
    )
    assert (sell.size.type, sell.size.value) == (SizeType.PERCENT_POSITION, D("34.64"))


def test_portfolio_without_initial_mirror():
    sigs = PortfolioMockSource("p", SAMPLES / "portfolio_snapshots.json", mirror_initial=False).load()
    assert len(sigs) == 11 and sigs[0].received_at.date().isoformat() == "2026-03-23"


def test_portfolio_threshold_filters_noise():
    sigs = PortfolioMockSource("p", SAMPLES / "portfolio_snapshots.json", min_weight_change_pct=D("0.2")).load()
    assert ("2026-03-23", "BUY", "AAPL", "0.30") in summary(sigs)


def test_diff_exit_always_emitted_even_below_threshold():
    changes = diff_snapshots({"AAPL": D("0.1"), "MSFT": D(5)}, {"MSFT": D("5.1")}, D("0.5"))
    assert [(c.symbol, c.before, c.after) for c in changes] == [("AAPL", D("0.1"), D(0))]


def _snaps(tmp_path, snapshots):
    return write(tmp_path, "p.json", json.dumps({"portfolio": "test", "snapshots": snapshots}))


S1 = {"as_of": "2026-01-09T21:00:00Z", "published_at": "2026-02-23T14:00:00Z", "weights": {"AAPL": "10"}}


@pytest.mark.parametrize(
    "snapshots, match",
    [
        ([{**S1, "weights": {"AAPL": "60", "MSFT": "41"}}], "100 %"),
        ([{**S1, "weights": {"AAPL": "-5"}}], "invalide"),
        ([{**S1, "weights": {"AAPL": "abc"}}], "illisible"),
        ([{**S1, "weights": {"aapl": "5", "AAPL": "5"}}], "double"),
        ([{**S1, "published_at": "2026-01-01T00:00:00Z"}], "précède"),
        ([S1, dict(S1)], "même date"),
        ([S1, {**S1, "as_of": "2026-02-06T21:00:00Z", "published_at": "2026-02-10T00:00:00Z"}], "avant le précédent"),
    ],
)
def test_portfolio_validation(tmp_path, snapshots, match):
    with pytest.raises(SourceError, match=match):
        PortfolioMockSource("p", _snaps(tmp_path, snapshots)).load()


def test_portfolio_snapshots_sorted_by_date(tmp_path):
    s2 = {"as_of": "2026-02-06T21:00:00Z", "published_at": "2026-03-23T14:00:00Z", "weights": {}}
    sigs = PortfolioMockSource("p", _snaps(tmp_path, [s2, S1])).load()
    assert summary(sigs) == [("2026-02-23", "BUY", "AAPL", "10.00"), ("2026-03-23", "SELL", "AAPL", "100.00")]


# =========================================================================== #
# Ensemble : cohérence avec la configuration et les prix simulés
# =========================================================================== #


def test_sources_from_settings():
    sources = sources_from_settings(SETTINGS)
    assert [type(s).__name__ for s in sources] == ["ChannelMockSource", "DisclosureMockSource", "PortfolioMockSource"]
    signals = [sig for src in sources for sig in src.load()]
    assert len(signals) == 25 + 12 + 16
    for sig in signals:
        sig.model_dump_json()  # sérialisable pour le journal (étape 5)


def test_all_sample_signals_inside_price_horizon():
    start = SETTINGS.simulation.start
    end = start + timedelta(days=SETTINGS.market.horizon_days)
    for src in sources_from_settings(SETTINGS):
        for sig in src.load():
            assert start <= sig.received_at < end
            if sig.event_at is not None:
                assert start <= sig.event_at  # permet de comparer « copie immédiate » vs « copie décalée »


def test_sample_scenarios_match_simulated_prices():
    """Les refus « risque » annoncés dans channel_signals.txt tiennent avec la graine 42."""
    feed = price_feed_from_settings(SETTINGS)
    t = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))  # noqa: E731
    p = feed.price_at
    assert p("NVDA", t("2026-01-05T15:00:00Z")) > 120  # stop 120 valide
    assert p("AAPL", t("2026-01-05T16:10:00Z")) > 175
    assert 5 * p("MSFT", t("2026-01-06T18:20:00Z")) > 2000  # POSITION_LIMIT
    assert 225 < p("TSLA", t("2026-01-09T15:00:00Z")) < 300  # SL 300 refusé, SL 225 accepté
    assert p("GOOGL", t("2026-01-20T15:00:00Z")) > 160
    assert p("AAPL", t("2026-02-16T15:00:00Z")) > 170
    assert p("SPY", t("2026-03-16T15:00:00Z")) > 520


def test_no_sources_configured():
    from tests.helpers import make_settings

    assert sources_from_settings(make_settings()) == []
