"""Cohérence entre plateformes (protocole v2, section 1). AUCUN appel réseau."""

import math
import random
import socket
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from copybot.cli import main
from copybot.data.consistency import compare_series
from copybot.data.store import CandleStore

UTC = timezone.utc
T0 = datetime(2022, 1, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("appel réseau interdit pendant les tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def series(n=300, seed=1, noise=0.0, skip=()):
    rng, rng2, p, rows = random.Random(seed), random.Random(seed + 1000), 100.0, []
    for i in range(n):
        p *= math.exp(rng.gauss(0, 0.03))
        if i not in skip:
            rows.append([T0 + i * timedelta(days=1), p * math.exp(rng2.gauss(0, noise))])
    return pd.DataFrame(rows, columns=["ts_utc", "close"])


def test_identical_series_pass():
    r = compare_series(series(), series(), "BTC/USDT")
    assert r.passed and r.correlation == pytest.approx(1.0) and r.median_abs_diff_bps == 0 and r.days == 299


def test_tiny_noise_passes_large_noise_fails():
    assert compare_series(series(), series(noise=0.0002), "X").passed  # ≈ 2 pb
    bad = compare_series(series(), series(noise=0.01), "X")  # ≈ 100 pb
    assert not bad.passed and bad.median_abs_diff_bps > 10


def test_unrelated_series_fail():
    r = compare_series(series(seed=1), series(seed=2), "X")
    assert not r.passed and abs(r.correlation) < 0.5


def test_window_and_gaps():
    a, b = series(), series(skip={100, 101})
    r = compare_series(a, b, "X", start=T0 + timedelta(days=50), end=T0 + timedelta(days=150))
    assert r.first == T0 + timedelta(days=50) and r.last == T0 + timedelta(days=149)
    assert r.days == 100 - 2 - 2  # 98 jours communs → 97 rendements, moins celui qui enjambe le trou
    assert r.passed


def test_not_enough_common_days():
    r = compare_series(series(n=2), series(n=2), "X")
    assert not r.passed and r.correlation is None


def test_cli_compare(tmp_path, capsys):
    db = tmp_path / "m.duckdb"
    with CandleStore(db) as s:
        for ex, noise in (("a", 0.0), ("b", 0.0001), ("c", 0.02)):
            df = series(noise=noise).assign(
                open=lambda d: d.close, high=lambda d: d.close * 1.01, low=lambda d: d.close * 0.99, volume=1.0
            )
            s.upsert(ex, "BTC/USDT", "1d", df, fetched_at=T0)
    base = ["data", "--db", str(db), "compare", "--symbols", "BTC/USDT"]
    assert main([*base, "--exchange-a", "a", "--exchange-b", "b"]) == 0
    assert "OK" in capsys.readouterr().out
    assert main([*base, "--exchange-a", "a", "--exchange-b", "c"]) == 1
    assert "ÉCHEC" in capsys.readouterr().out
    assert main([*base, "--exchange-a", "a", "--exchange-b", "absente"]) == 1
