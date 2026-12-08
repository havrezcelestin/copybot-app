"""Version 1.0 : intégrité DuckDB, journal JSON, messages d'erreur, ``copybot doctor``,
protection du protocole v1. AUCUN appel réseau."""

import json
import shutil
import socket
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from copybot import __version__
from copybot.backtest.research import Protocol
from copybot.cli import main
from copybot.data import cli as data_cli
from copybot.data.store import CandleStore
from copybot.doctor import (
    FAIL,
    OK,
    PREREG_V1_SHA256,
    PREREG_V1_THRESHOLDS,
    PREREG_V2_SHA256,
    WARN,
    check_protocol_v2,
    normalized_sha256,
    run_doctor,
)

ROOT = Path(__file__).resolve().parents[1]
UTC = timezone.utc
NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)
DAY = timedelta(days=1)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("appel réseau interdit pendant les tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def frame(n, last_open, price=100.0):
    rows = []
    for i in range(n):
        t = last_open - (n - 1 - i) * DAY
        o = price * (1 + 0.001 * i)
        rows.append([t, o, o * 1.01, o * 0.99, o * 1.002, 10.0])
    return pd.DataFrame(rows, columns=["ts_utc", "open", "high", "low", "close", "volume"])


def make_db(path, last_open=datetime(2026, 11, 29, tzinfo=UTC), pairs=("BTC/USDT", "ETH/USDT", "SOL/USDT")):
    with CandleStore(path) as s:
        for k, pair in enumerate(pairs):
            s.upsert("bybit", pair, "1d", frame(60, last_open, 100.0 * (k + 1)), fetched_at=NOW)
    return path


# --------------------------------------------------------------------------- #
# Version et messages
# --------------------------------------------------------------------------- #


def test_version(capsys):
    assert __version__ == "1.0.0"
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0 and capsys.readouterr().out.strip() == "copybot 1.0.0"


def test_invalid_pair_gives_clean_error(tmp_path, capsys):
    assert main(["data", "--db", str(tmp_path / "m.duckdb"), "fetch", "--symbols", "BTCUSDT"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("ERREUR : symbols : paire invalide") and "Traceback" not in err


def test_missing_db_message_is_harmonized(tmp_path, capsys):
    assert main(["data", "--db", str(tmp_path / "absent.duckdb"), "status"]) == 1
    assert capsys.readouterr().err.startswith("ERREUR : base introuvable")


# --------------------------------------------------------------------------- #
# Intégrité DuckDB
# --------------------------------------------------------------------------- #


def test_integrity_ok_and_detects_corruption(tmp_path):
    db = make_db(tmp_path / "m.duckdb")
    with CandleStore(db, read_only=True) as s:
        ok = s.integrity()
    assert ok["ok"] and ok["candles"] == 180 and ok["series"] == 3 and ok["duplicates"] == 0
    con = duckdb.connect(str(db))
    con.execute(
        "UPDATE candles SET high = low / 2 WHERE symbol = 'BTC/USDT' AND ts_utc = (SELECT min(ts_utc) FROM candles)"
    ).fetchall()
    con.execute(
        "INSERT INTO candles SELECT exchange, symbol, timeframe, ts_utc + INTERVAL 1 HOUR, open, high, low, "
        "close, volume, fetched_at FROM candles WHERE symbol = 'ETH/USDT' LIMIT 1"
    ).fetchall()
    con.close()
    with CandleStore(db, read_only=True) as s:
        bad = s.integrity()
    assert not bad["ok"] and bad["invalid_ohlc"] == 1 and bad["misaligned"] == 1


def test_integrity_missing_tables(tmp_path):
    db = tmp_path / "vide.duckdb"
    duckdb.connect(str(db)).close()
    with CandleStore(db, read_only=True) as s:
        res = s.integrity()
    assert not res["ok"] and "candles" in res["missing_tables"]


# --------------------------------------------------------------------------- #
# Journal JSON (fetch, check)
# --------------------------------------------------------------------------- #


class FakeExchange:
    id = "fakex"

    def __init__(self, rows):
        self.rows = rows

    def fetch_ohlcv(self, symbol, timeframe, since, limit):
        return [r for r in self.rows if r[0] >= since][:limit]

    def symbols(self):
        return {"BTC/USDT"}

    def timeframes(self):
        return {"1d"}

    def spot_symbol(self, symbol):
        return True


def test_fetch_and_check_json(tmp_path, monkeypatch, capsys):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    rows = [[int((start + i * DAY).timestamp() * 1000), 100, 101, 99, 100.5, 5] for i in range(30)]
    monkeypatch.setattr(data_cli, "_make_client", lambda exchange, retries: FakeExchange(rows))
    db = tmp_path / "m.duckdb"
    args = [
        "data",
        "--db",
        str(db),
        "fetch",
        "--json",
        "--symbols",
        "BTC/USDT",
        "--timeframes",
        "1d",
        "--since",
        start.isoformat(),
    ]
    assert main(args) == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert [x["event"] for x in lines] == ["ingest"] and lines[0]["inserted"] == 30 and "ts" in lines[0]

    assert main(["data", "--db", str(db), "check", "--json"]) == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert [x["event"] for x in lines] == ["quality", "quality_summary"]
    assert lines[0]["ok"] and lines[1]["errors"] == 0 and lines[1]["integrity"]["ok"]


# --------------------------------------------------------------------------- #
# Doctor
# --------------------------------------------------------------------------- #


@pytest.fixture
def env(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    shutil.copy(ROOT / "docs" / "phase3_preregistration.md", docs / "phase3_preregistration.md")
    shutil.copy(ROOT / "docs" / "phase3_preregistration_v2.md", docs / "phase3_preregistration_v2.md")
    shutil.copy(ROOT / "docs" / "phase3_preregistration_v3.md", docs / "phase3_preregistration_v3.md")
    shutil.copy(ROOT / "docs" / "phase3_preregistration_v4.md", docs / "phase3_preregistration_v4.md")
    shutil.copy(ROOT / "docs" / "phase3_preregistration_v5.md", docs / "phase3_preregistration_v5.md")
    shutil.copy(ROOT / "docs" / "evolution_protocol.md", docs / "evolution_protocol.md")
    outputs = tmp_path / "outputs"
    (outputs / "run1").mkdir(parents=True)
    records = [{"seq": 1, "type": "run_start"}, {"seq": 2, "type": "signal"}, {"seq": 3, "type": "run_end"}]
    (outputs / "run1" / "journal.jsonl").write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
    research = outputs / "research" / "v1"
    research.mkdir(parents=True)
    (research / "research_report.json").write_text(
        json.dumps(
            {
                "protocol_conforms": True,
                "generated_utc": "2026-11-29T08:45:30+00:00",
                "families": [{"family": "trend_ma", "verdict": "Rejetée"}],
            }
        ),
        encoding="utf-8",
    )
    conf = tmp_path / "settings.toml"
    conf.write_text(
        (
            '[simulation]\nmode = "paper"\ninitial_capital = "10000"\nstart = 2026-01-05T14:30:00Z\n'
            '[risk]\nsymbol_whitelist = ["AAPL"]\nmax_order_notional = "2500"\n'
            f'[backtest]\noutput_dir = "{(outputs / "backtests").as_posix()}"\n'
            f'[output]\ndirectory = "{outputs.as_posix()}"\n'
        ),
        encoding="utf-8",
    )
    db = make_db(tmp_path / "m.duckdb")
    return {"conf": str(conf), "db": db, "docs": docs, "outputs": outputs}


def run(env, **kw):
    checks = run_doctor(
        env["conf"],
        kw.get("db", env["db"]),
        now=kw.get("now", NOW),
        docs=env["docs"],
        outputs=env["outputs"],
        forward_dir=env["docs"].parent / "forward",
    )
    return {(c.section, c.name): c for c in checks}


def test_doctor_all_green(env):
    checks = run(env)
    assert checks[("Base de données", "intégrité")].status == OK
    for pair in ("BTC/USDT", "ETH/USDT", "SOL/USDT"):
        c = checks[("Données", f"bybit {pair} 1d")]
        assert c.status == OK and "à jour" in c.detail
    assert checks[("Journaux", "journal.jsonl")].status == OK
    assert checks[("Protocole v1", "pré-inscription")].status == OK
    assert checks[("Protocole v1", "seuils du code")].status == OK
    assert "INTACTE" in checks[("Protocole v1", "réserve finale")].detail
    assert "trend_ma Rejetée" in checks[("Protocole v1", "dernier verdict")].detail
    assert not [c for c in checks.values() if c.status == FAIL]


def test_doctor_freshness_levels(env):
    lag1 = run(env, now=NOW + DAY)
    assert lag1[("Données", "bybit BTC/USDT 1d")].status == WARN
    lag5 = run(env, now=NOW + 5 * DAY)
    assert lag5[("Données", "bybit BTC/USDT 1d")].status == FAIL


def test_doctor_detects_modified_preregistration(env):
    path = env["docs"] / "phase3_preregistration.md"
    path.write_text(path.read_text(encoding="utf-8").replace("**> 1,0**", "**> 0,8**"), encoding="utf-8")
    c = run(env)[("Protocole v1", "pré-inscription")]
    assert c.status == FAIL and "MODIFIÉE" in c.detail


def test_doctor_holdout_log_and_bad_journal(env):
    (env["docs"] / "phase3_holdout_log.md").write_text(
        "| date | famille |\n|---|---|\n| 2026-12-01 10:00 | breakout | x |\n| 2026-12-02 10:00 | breakout | x |\n",
        encoding="utf-8",
    )
    (env["outputs"] / "run1" / "journal.jsonl").write_text(
        '{"seq": 1, "type": "run_start"}\nnot json\n', encoding="utf-8"
    )
    checks = run(env)
    reserve = checks[("Protocole v1", "réserve finale")]
    assert reserve.status == WARN and "PLUSIEURS FOIS" in reserve.detail
    assert checks[("Journaux", "journal.jsonl")].status == FAIL


def test_doctor_missing_db(env, tmp_path):
    checks = run(env, db=tmp_path / "absent.duckdb")
    assert checks[("Base de données", "absent.duckdb")].status == FAIL


def test_doctor_cli_json(env, capsys):
    code = main(["doctor", "--config", env["conf"], "--db", str(env["db"]), "--json"])
    out = json.loads(capsys.readouterr().out)
    assert code in (0, 1) and set(out) == {"ok", "counts", "checks"}
    assert code == (0 if out["ok"] else 1)


# --------------------------------------------------------------------------- #
# Protection du protocole v1 (dans le dépôt réel)
# --------------------------------------------------------------------------- #


def test_preregistration_v1_untouched():
    assert normalized_sha256(ROOT / "docs" / "phase3_preregistration.md") == PREREG_V1_SHA256


def test_protocol_thresholds_match_preregistration():
    p = Protocol()
    assert {k: getattr(p, k) for k in PREREG_V1_THRESHOLDS} == PREREG_V1_THRESHOLDS
    assert p.conforms()


def test_v2_draft_is_separate_and_not_executable():
    draft = ROOT / "docs" / "phase3_preregistration_v2_draft.md"
    assert draft.is_file()
    text = draft.read_text(encoding="utf-8")
    assert "BROUILLON" in text and "réserve" in text


# --------------------------------------------------------------------------- #
# Déploiement
# --------------------------------------------------------------------------- #


def test_update_script_syntax():
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash indisponible")
    script = (ROOT / "deploy" / "update_data.sh").as_posix()
    proc = subprocess.run([bash, "-n", script], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    text = (ROOT / "deploy" / "update_data.sh").read_text(encoding="utf-8")
    assert "flock -n" in text and "--json" in text and "doctor" in text and "set -euo pipefail" in text


def test_preregistration_v2_frozen_and_guarded(tmp_path):
    path = ROOT / "docs" / "phase3_preregistration_v2.md"
    assert normalized_sha256(path) == PREREG_V2_SHA256
    text = path.read_text(encoding="utf-8")
    assert "PRÉ-INSCRIPTION" in text and "Binance" in text and "0,5 %" in text and "**≥ 0,90**" in text
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "phase3_preregistration_v2.md").write_text(text.replace("> **1,2**", "> **1,0**"), encoding="utf-8")
    checks = {c.name: c for c in check_protocol_v2(docs)}
    assert checks["pré-inscription"].status == FAIL and "MODIFIÉE" in checks["pré-inscription"].detail
    assert "INTACTE" in checks["réserve finale"].detail
