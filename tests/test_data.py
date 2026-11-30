"""Tests de la phase 1 (données crypto). AUCUN appel réseau : les connexions sont bloquées."""

import math
import random
import socket
import types
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

pytest.importorskip("duckdb")

from copybot.cli import main  # noqa: E402
from copybot.config import ConfigError, DataConfig, load_settings, settings_from_dict  # noqa: E402
from copybot.data import (  # noqa: E402
    CandleStore,
    CcxtClient,
    DataSourceError,
    check_availability,
    check_series,
    ingest_all,
    ingest_series,
    validate_raw,
)
from copybot.data import cli as data_cli  # noqa: E402
from copybot.data.timeframes import from_ms, is_aligned, last_closed_open_ms, tf_ms, to_ms  # noqa: E402

UTC = timezone.utc
START = datetime(2024, 1, 1, tzinfo=UTC)
H_MS = 3_600_000


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Toute tentative de connexion pendant ces tests échoue immédiatement."""

    def refuse(*args, **kwargs):
        raise RuntimeError("appel réseau interdit pendant les tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def test_network_guard_is_active():
    with pytest.raises(RuntimeError, match="réseau interdit"):
        socket.create_connection(("example.com", 443))


# --------------------------------------------------------------------------- #
# Fausse plateforme
# --------------------------------------------------------------------------- #


def make_rows(start=START, n=100, tf_ms_=H_MS, price=100.0, seed=1):
    rng = random.Random(seed)
    rows, p = [], price
    t0 = to_ms(start)
    for i in range(n):
        o = p
        c = o * math.exp(rng.gauss(0, 0.01))
        h, low = max(o, c) * 1.002, min(o, c) * 0.998
        rows.append(
            [t0 + i * tf_ms_, round(o, 2), round(h, 2), round(low, 2), round(c, 2), round(rng.uniform(1, 50), 4)]
        )
        p = c
    return rows


class FakeExchange:
    """Imite ``fetch_ohlcv`` : renvoie les bougies d'ouverture >= since, au plus ``limit``."""

    def __init__(self, series=None, *, id="fakex", markets=None, timeframes=("1h", "4h", "1d"), spot=True):
        self.id = id
        self.series = series or {}
        self.calls = []
        self._markets = markets if markets is not None else {s for s, _ in self.series} or {"BTC/USDT"}
        self._tfs = set(timeframes)
        self._spot = spot

    def fetch_ohlcv(self, symbol, timeframe, since, limit):
        self.calls.append((symbol, timeframe, since, limit))
        rows = [r for r in self.series.get((symbol, timeframe), []) if r[0] >= since]
        return [list(r) for r in rows[:limit]]

    def symbols(self):
        return set(self._markets)

    def timeframes(self):
        return self._tfs

    def spot_symbol(self, symbol):
        return self._spot


@pytest.fixture
def store():
    with CandleStore() as s:  # base en mémoire
        yield s


# --------------------------------------------------------------------------- #
# Temps et validation
# --------------------------------------------------------------------------- #


def test_timeframes_utc():
    assert tf_ms("4h") == 4 * H_MS
    assert is_aligned(to_ms(START), "1d") and not is_aligned(to_ms(START) + 1000, "1h")
    now = datetime(2024, 1, 1, 15, 30, tzinfo=UTC)
    assert from_ms(last_closed_open_ms(now, "1h")) == datetime(2024, 1, 1, 14, tzinfo=UTC)
    assert from_ms(last_closed_open_ms(now, "1d")) == datetime(2023, 12, 31, tzinfo=UTC)
    with pytest.raises(ValueError):
        to_ms(datetime(2024, 1, 1))
    with pytest.raises(ValueError):
        tf_ms("3h")


def test_validate_raw_ok():
    ts = to_ms(START)
    assert validate_raw([ts, 1, 2, 0.5, 1.5, 10], "1h") == ((ts, 1.0, 2.0, 0.5, 1.5, 10.0), "")
    assert validate_raw([ts, 1, 1, 1, 1, 0], "1h")[0] is not None  # volume nul : valide (signalé plus tard)


@pytest.mark.parametrize(
    "row, reason",
    [
        ([1], "format"),
        ([to_ms(START) + 1, 1, 2, 0.5, 1.5, 1], "aligné"),
        ([to_ms(START), 0, 2, 0.5, 1.5, 1], "nul ou négatif"),
        ([to_ms(START), 1, 2, -1, 1.5, 1], "nul ou négatif"),
        ([to_ms(START), 1, 2, 0.5, 1.5, -1], "volume négatif"),
        ([to_ms(START), 1, 1.2, 0.5, 1.5, 1], "incohérente"),  # haut sous la clôture
        ([to_ms(START), 1, 2, 1.2, 1.5, 1], "incohérente"),  # bas au-dessus de l'ouverture
        ([to_ms(START), None, 2, 0.5, 1.5, 1], "manquant"),
        ([to_ms(START), "x", 2, 0.5, 1.5, 1], "illisible"),
        ([to_ms(START), float("nan"), 2, 0.5, 1.5, 1], "non fini"),
        (["2024", 1, 2, 0.5, 1.5, 1], "horodatage invalide"),
    ],
)
def test_validate_raw_rejects(row, reason):
    candle, why = validate_raw(row, "1h")
    assert candle is None and reason in why


# --------------------------------------------------------------------------- #
# Stockage DuckDB
# --------------------------------------------------------------------------- #


def frame(rows):
    df = pd.DataFrame(rows, columns=["ts_ms", "open", "high", "low", "close", "volume"])
    df.insert(0, "ts_utc", pd.to_datetime(df.pop("ts_ms"), unit="ms", utc=True))
    return df


def test_upsert_is_idempotent_and_utc(store):
    rows = make_rows(n=10)
    now = START + timedelta(days=2)
    r = store.upsert("fakex", "BTC/USDT", "1h", frame(rows), now)
    assert (r.inserted, r.updated) == (10, 0)
    changed = [list(r) for r in rows[5:]]
    changed[0][4] = changed[0][4] * 1.01  # la plateforme corrige une bougie
    changed[0][2] = max(changed[0][2], changed[0][4])
    r = store.upsert("fakex", "BTC/USDT", "1h", frame(changed), now)
    assert (r.inserted, r.updated) == (0, 5)
    df = store.load("fakex", "BTC/USDT", "1h")
    assert len(df) == 10 and df["ts_utc"].is_unique
    assert str(df["ts_utc"].dt.tz) == "UTC" and df["ts_utc"].iloc[0] == pd.Timestamp(START)
    assert df["close"].iloc[5] == pytest.approx(changed[0][4])
    assert store.last_open("fakex", "BTC/USDT", "1h") == START + timedelta(hours=9)
    assert store.last_open("fakex", "ETH/USDT", "1h") is None


def test_upsert_refuses_duplicate_batch(store):
    rows = make_rows(n=3)
    with pytest.raises(ValueError, match="doublons"):
        store.upsert("fakex", "BTC/USDT", "1h", frame(rows + rows[:1]), START)


def test_store_file_persistence_and_export(tmp_path):
    db = tmp_path / "m.duckdb"
    with CandleStore(db) as s:
        s.upsert("fakex", "BTC/USDT", "1h", frame(make_rows(n=24)), START)
    with CandleStore(db, read_only=True) as s:
        cov = s.coverage()
        assert list(cov["candles"]) == [24]
        files = s.export_parquet(tmp_path / "pq")
    assert [f.name for f in files] == ["BTC-USDT_1h.parquet"]
    import duckdb

    back = duckdb.sql(f"SELECT count(*), min(ts_utc) FROM '{files[0].as_posix()}'").fetchall()[0]
    assert back[0] == 24 and back[1] == START.replace(tzinfo=None)


# --------------------------------------------------------------------------- #
# Ingestion
# --------------------------------------------------------------------------- #


def test_full_backfill_paginates_and_skips_open_candle(store):
    rows = make_rows(n=2500)
    ex = FakeExchange({("BTC/USDT", "1h"): rows})
    now = START + timedelta(hours=2499, minutes=30)  # la bougie de 2499 h est encore en cours
    r = ingest_series(ex, store, "BTC/USDT", "1h", history_start=START, page_limit=1000, now=now)
    assert r.inserted == 2499 and r.skipped_open == 1 and r.rejected == 0
    assert r.requests == 3 and [c[2] for c in ex.calls] == [
        to_ms(START),
        to_ms(START) + 1000 * H_MS,
        to_ms(START) + 2000 * H_MS,
    ]
    assert r.last == START + timedelta(hours=2498)
    assert len(store.runs()) == 1


def test_incremental_update_resumes_after_last_candle(store):
    rows = make_rows(n=100)
    ex = FakeExchange({("BTC/USDT", "1h"): rows})
    ingest_series(ex, store, "BTC/USDT", "1h", history_start=START, now=START + timedelta(hours=50))
    ex.calls.clear()
    r = ingest_series(ex, store, "BTC/USDT", "1h", history_start=START, now=START + timedelta(hours=60))
    assert ex.calls[0][2] == to_ms(START + timedelta(hours=50))  # reprend juste après la dernière connue
    assert r.inserted == 10 and r.updated == 0
    again = ingest_series(ex, store, "BTC/USDT", "1h", history_start=START, now=START + timedelta(hours=60))
    assert again.up_to_date and again.requests == 0


def test_invalid_rows_rejected_and_logged(store):
    rows = make_rows(n=20)
    rows[3] = [rows[3][0], 10, 5, 1, 8, 1]  # haut sous l'ouverture
    rows[7] = [rows[7][0], None, 1, 1, 1, 1]
    ex = FakeExchange({("BTC/USDT", "1h"): rows})
    r = ingest_series(ex, store, "BTC/USDT", "1h", history_start=START, now=START + timedelta(hours=30))
    assert r.rejected == 2 and r.inserted == 18
    assert set(r.rejection_reasons) == {"bougie incohérente", "open manquant"}
    rej = store.rejected()
    assert len(rej) == 2 and set(rej["symbol"]) == {"BTC/USDT"}
    assert check_series(store.load("fakex", "BTC/USDT", "1h"), "1h").ok  # rien d'invalide en base


def test_duplicates_in_response_merged_last_wins(store):
    rows = make_rows(n=10)
    dup = list(rows[4])
    dup[4] = dup[4] + 0.5
    dup[2] = max(dup[2], dup[4])
    ex = FakeExchange({("BTC/USDT", "1h"): rows[:5] + [dup] + rows[5:]})
    r = ingest_series(ex, store, "BTC/USDT", "1h", history_start=START, now=START + timedelta(hours=20))
    assert r.duplicates_in_response == 1 and r.inserted == 10
    assert store.load("fakex", "BTC/USDT", "1h")["close"].iloc[4] == pytest.approx(dup[4])


def test_pair_listed_after_history_start(store):
    listing = START + timedelta(days=200)
    ex = FakeExchange({("NEW/USDT", "1d"): make_rows(start=listing, n=30, tf_ms_=24 * H_MS)})
    r = ingest_series(
        ex, store, "NEW/USDT", "1d", history_start=START, page_limit=100, now=listing + timedelta(days=40)
    )
    assert r.inserted == 30 and r.first == listing
    assert r.requests <= 5  # les fenêtres vides sont sautées


def test_exchange_gap_is_kept_and_flagged(store):
    rows = make_rows(n=48)
    rows = rows[:20] + rows[26:]  # 6 heures de maintenance
    ex = FakeExchange({("BTC/USDT", "1h"): rows})
    ingest_series(ex, store, "BTC/USDT", "1h", history_start=START, now=START + timedelta(hours=50))
    rep = check_series(store.load("fakex", "BTC/USDT", "1h"), "1h")
    assert rep.ok and rep.counts == {"gap": 1} and rep.missing_candles == 6
    gap = rep.issues[0]
    assert gap.start == START + timedelta(hours=20) and gap.end == START + timedelta(hours=25)
    assert rep.completeness_pct == pytest.approx(100 * 42 / 48)


class StuckExchange(FakeExchange):
    """Renvoie toujours la même vieille page : la boucle doit s'arrêter."""

    def fetch_ohlcv(self, symbol, timeframe, since, limit):
        self.calls.append(since)
        return make_rows(n=5)


def test_no_progress_page_stops_loop(store):
    ex = StuckExchange()
    r = ingest_series(
        ex, store, "BTC/USDT", "1h", history_start=START + timedelta(days=10), now=START + timedelta(days=20)
    )
    assert r.requests == 1 and r.inserted == 0


def test_max_requests_guard(store):
    ex = FakeExchange({})  # que des pages vides
    with pytest.raises(DataSourceError, match="requêtes"):
        ingest_series(
            ex,
            store,
            "BTC/USDT",
            "1h",
            history_start=START,
            page_limit=10,
            now=START + timedelta(days=365),
            max_requests=5,
        )


def test_ingest_all_and_availability(store):
    ex = FakeExchange({("BTC/USDT", "1h"): make_rows(n=30), ("BTC/USDT", "4h"): make_rows(n=10, tf_ms_=4 * H_MS)})
    results = ingest_all(ex, store, ["BTC/USDT"], ["1h", "4h"], history_start=START, now=START + timedelta(days=3))
    assert [(r.timeframe, r.inserted) for r in results] == [("1h", 30), ("4h", 10)]
    assert check_availability(ex, ["BTC/USDT"], ["1h"]) == []
    problems = check_availability(ex, ["XYZ/USDT"], ["3d"])
    assert any("XYZ/USDT" in p for p in problems) and any("3d" in p for p in problems)
    assert "comptant" in check_availability(FakeExchange(spot=False), ["BTC/USDT"], ["1h"])[0]


# --------------------------------------------------------------------------- #
# Client ccxt (module ccxt simulé : aucun réseau)
# --------------------------------------------------------------------------- #


def fake_ccxt(behaviour):
    class BaseError(Exception):
        pass

    class ExchangeError(BaseError):
        pass

    class BadSymbol(ExchangeError):
        pass

    class NetworkError(BaseError):
        pass

    class RateLimitExceeded(NetworkError):
        pass

    class fakex:  # noqa: N801 - nom ccxt
        last = None

        def __init__(self, config):
            self.config = config
            self.apiKey = config.get("apiKey")
            self.secret = None
            self.has = {"fetchOHLCV": True}
            self.timeframes = {"1h": "1h", "1d": "1d"}
            self.calls = 0
            fakex.last = self

        def load_markets(self):
            return {"BTC/USDT": {"spot": True}, "BTC/USDT:USDT": {"spot": False, "type": "swap"}}

        def fetch_ohlcv(self, symbol, timeframe, since, limit):
            self.calls += 1
            return behaviour(self.calls, ns)

    ns = types.SimpleNamespace(
        BaseError=BaseError,
        ExchangeError=ExchangeError,
        BadSymbol=BadSymbol,
        NetworkError=NetworkError,
        RateLimitExceeded=RateLimitExceeded,
        fakex=fakex,
    )
    return ns


def test_ccxt_client_rate_limit_and_no_keys():
    mod = fake_ccxt(lambda n, ns: [[0, 1, 1, 1, 1, 1]])
    client = CcxtClient("fakex", ccxt_module=mod, sleep=lambda s: None)
    assert mod.fakex.last.config == {"enableRateLimit": True}  # aucune clé transmise
    assert client.symbols() == {"BTC/USDT", "BTC/USDT:USDT"}
    assert client.spot_symbol("BTC/USDT") and not client.spot_symbol("BTC/USDT:USDT")
    assert client.timeframes() == {"1h", "1d"}


def test_ccxt_client_retries_with_backoff():
    def behaviour(n, ns):
        if n <= 2:
            raise ns.RateLimitExceeded("429")
        return [[0, 1, 1, 1, 1, 1]]

    sleeps = []
    client = CcxtClient("fakex", ccxt_module=fake_ccxt(behaviour), sleep=sleeps.append, base_delay=1.0)
    assert client.fetch_ohlcv("BTC/USDT", "1h", 0, 10) == [[0, 1, 1, 1, 1, 1]]
    assert sleeps == [1.0, 2.0]


def test_ccxt_client_gives_up_after_max_retries():
    def behaviour(n, ns):
        raise ns.NetworkError("timeout")

    sleeps = []
    client = CcxtClient(
        "fakex", ccxt_module=fake_ccxt(behaviour), sleep=sleeps.append, max_retries=3, base_delay=10, max_delay=25
    )
    with pytest.raises(DataSourceError, match="4 essais"):
        client.fetch_ohlcv("BTC/USDT", "1h", 0, 10)
    assert sleeps == [10, 20, 25]  # exponentiel, plafonné


def test_ccxt_client_non_retryable_error():
    def behaviour(n, ns):
        raise ns.BadSymbol("paire inconnue")

    sleeps = []
    client = CcxtClient("fakex", ccxt_module=fake_ccxt(behaviour), sleep=sleeps.append)
    with pytest.raises(DataSourceError, match="refusé"):
        client.fetch_ohlcv("XYZ/USDT", "1h", 0, 10)
    assert sleeps == []


def test_ccxt_client_refuses_keys_and_unknown_exchange():
    mod = fake_ccxt(lambda n, ns: [])
    original = mod.fakex.__init__

    def with_key(self, config):
        original(self, {**config, "apiKey": "cle-de-test"})

    mod.fakex.__init__ = with_key
    with pytest.raises(DataSourceError, match="clé d'API"):
        CcxtClient("fakex", ccxt_module=mod)
    with pytest.raises(DataSourceError, match="inconnue"):
        CcxtClient("nexistepas", ccxt_module=fake_ccxt(lambda n, ns: []))


def test_real_ccxt_object_creation_needs_no_network():
    pytest.importorskip("ccxt")
    client = CcxtClient("binance")  # le réseau est bloqué : la création ne doit faire aucun appel
    assert client.exchange.enableRateLimit is True
    assert not client.exchange.apiKey and not client.exchange.secret


# --------------------------------------------------------------------------- #
# Contrôles de qualité d'une série
# --------------------------------------------------------------------------- #


def test_clean_series_has_no_issue():
    rep = check_series(frame(make_rows(n=500)), "1h")
    assert rep.ok and rep.issues == [] and rep.completeness_pct == 100


def test_quality_detects_errors():
    rows = make_rows(n=50)
    rows.append(list(rows[10]))  # doublon
    rows.append([rows[20][0] + 60_000, 1, 1, 1, 1, 1])  # non aligné
    rows[30] = [rows[30][0], 10, 5, 1, 8, 1]  # incohérente
    rep = check_series(frame(rows), "1h")
    assert not rep.ok
    assert {"duplicate", "misaligned", "invalid_ohlc"} <= set(rep.counts)


def test_quality_outliers_zero_volume_and_stale():
    rows = make_rows(n=200)
    o = rows[100][1]
    rows[100] = [rows[100][0], o, o * 1.6, o * 0.99, o * 1.5, 10]  # +50 % en une heure
    for i in range(150, 160):  # 10 bougies figées sans volume
        rows[i] = [rows[i][0], 99.0, 99.0, 99.0, 99.0, 0.0]
    rep = check_series(frame(rows), "1h")
    assert rep.ok  # uniquement des avertissements
    outliers = [i for i in rep.issues if i.kind == "outlier"]
    assert outliers and outliers[0].start == START + timedelta(hours=100) and "+50.0 %" in outliers[0].detail
    assert rep.counts["zero_volume"] == 10
    stale = [i for i in rep.issues if i.kind == "stale"]
    assert len(stale) == 1 and stale[0].start == START + timedelta(hours=150) and "10 bougies" in stale[0].detail


def test_normal_volatility_is_not_flagged():
    rows = make_rows(n=300, seed=7)  # variations ~1 % : rien d'aberrant
    assert not [i for i in check_series(frame(rows), "1h").issues if i.kind == "outlier"]


def test_empty_series():
    rep = check_series(pd.DataFrame(columns=["ts_utc", "open", "high", "low", "close", "volume"]), "1h")
    assert rep.candles == 0 and rep.ok and rep.completeness_pct == 100


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #


def test_data_config_defaults_and_validation():
    d = load_settings().data
    assert d.symbols == ["BTC/USDT", "ETH/USDT"] and d.history_start.tzinfo is not None
    assert DataConfig(symbols=["btc/usdt"]).symbols == ["BTC/USDT"]
    for bad in (["BTC/USDT:USDT"], ["BTCUSDT"], ["BTC/USDT", "BTC/USDT"]):
        with pytest.raises(ValueError):
            DataConfig(symbols=bad)
    with pytest.raises(ValueError):
        DataConfig(timeframes=["3h"])


def test_data_config_refuses_keys():
    data = load_settings().model_dump(mode="json")
    data["data"]["api_key"] = "x"
    with pytest.raises(ConfigError, match="interdites"):
        settings_from_dict(data)


# --------------------------------------------------------------------------- #
# Commandes « copybot data »
# --------------------------------------------------------------------------- #


def test_cli_fetch_status_check_export(tmp_path, monkeypatch, capsys):
    now = datetime.now(UTC)
    start = (now - timedelta(days=3)).replace(minute=0, second=0, microsecond=0)
    ex = FakeExchange(
        {
            ("BTC/USDT", "1h"): make_rows(start=start, n=80),
            ("ETH/USDT", "1h"): make_rows(start=start, n=80, price=3000, seed=2),
        }
    )
    monkeypatch.setattr(data_cli, "_make_client", lambda exchange, retries: ex)
    db = tmp_path / "m.duckdb"
    base = ["data", "--db", str(db)]

    assert main(base + ["fetch", "--timeframes", "1h", "--since", start.isoformat()]) == 0
    out = capsys.readouterr().out
    assert "fakex BTC/USDT 1h" in out and "fakex ETH/USDT 1h" in out and "Bougies en cours ignorées" in out

    assert main(base + ["status"]) == 0
    out = capsys.readouterr().out
    assert "100.00 %" in out and "BTC/USDT" in out

    assert main(base + ["check"]) == 0
    assert "OK" in capsys.readouterr().out

    assert main(base + ["export", "--out", str(tmp_path / "pq")]) == 0
    assert len(list((tmp_path / "pq").rglob("*.parquet"))) == 2

    # une bougie impossible insérée à la main (hors ingestion) est détectée
    import duckdb

    con = duckdb.connect(str(db))
    con.execute("UPDATE candles SET high = low / 2 WHERE ts_utc = (SELECT min(ts_utc) FROM candles)").fetchall()
    con.close()
    capsys.readouterr()
    assert main(base + ["check"]) == 1
    assert "invalid_ohlc" in capsys.readouterr().out


def test_cli_fetch_unknown_pair(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(data_cli, "_make_client", lambda exchange, retries: FakeExchange())
    assert main(["data", "--db", str(tmp_path / "m.duckdb"), "fetch", "--symbols", "XYZ/USDT"]) == 1
    assert "introuvable" in capsys.readouterr().err


def test_cli_status_without_db(tmp_path, capsys):
    assert main(["data", "--db", str(tmp_path / "absent.duckdb"), "status"]) == 1
    assert "copybot data fetch" in capsys.readouterr().err
