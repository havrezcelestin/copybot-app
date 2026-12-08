"""Suivi sur l'avenir avec de l'argent fictif (copybot paper). AUCUN appel réseau, aucun ordre réel."""

import json
import re
import socket
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from copybot.backtest.allocation import run_allocation
from copybot.backtest.models import Candle
from copybot.cli import main
from copybot.data.store import CandleStore
from copybot.doctor import FAIL, OK, WARN, check_forward
from copybot.forward import tracker as tr
from tests.test_phase3 import random_candles

D = Decimal
UTC = timezone.utc
T0 = datetime(2026, 1, 1, tzinfo=UTC)
DAY = timedelta(days=1)
NOW = T0 + 300 * DAY + timedelta(hours=5)  # init : le suivi commence le lendemain (jour 301)
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("appel réseau interdit pendant les tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def data(days):
    full = {
        "BTC/USDT": random_candles(400, seed=21, start=T0),
        "ETH/USDT": random_candles(400, seed=22, start=T0, price=50.0),
        "SOL/USDT": random_candles(400, seed=23, start=T0, price=10.0),
    }
    return {s: cs[:days] for s, cs in full.items()}


@pytest.fixture
def paths(tmp_path):
    return tr.Paths(tmp_path / "forward")


def test_init_freezes_and_never_overwrites(paths):
    cfg = tr.init(paths, now=NOW)
    assert cfg.start == (T0 + 301 * DAY).date().isoformat()  # demain : aucune bougie déjà connue
    assert cfg.strategy == tr.DEFAULT_STRATEGY and cfg.capital == "100" and cfg.code_sha256 == tr.code_sha256()
    assert json.loads(paths.config.read_text(encoding="utf-8"))["strategy"] == tr.DEFAULT_STRATEGY
    with pytest.raises(tr.ForwardError, match="jamais écrasé"):
        tr.init(paths, now=NOW)


def test_init_rejects_bad_values(tmp_path):
    with pytest.raises(tr.ForwardError, match="capital"):
        tr.init(tr.Paths(tmp_path / "a"), now=NOW, capital=D(0))
    with pytest.raises(tr.ForwardError, match="inconnue"):
        tr.init(tr.Paths(tmp_path / "b"), now=NOW, strategy="magie(n=1)")
    with pytest.raises(tr.ForwardError, match="aucun suivi"):
        tr.load_config(tr.Paths(tmp_path / "c"))


def test_not_started_before_two_closes(paths):
    tr.init(paths, now=NOW)
    snap, added = tr.update(paths, data(302), now=T0 + 302 * DAY)
    assert not snap.started and added == 0
    assert "pas encore commencé" in paths.report.read_text(encoding="utf-8")


def test_update_catches_up_and_matches_direct_replay(paths):
    cfg = tr.init(paths, now=NOW)
    snap, added = tr.update(paths, data(320), now=T0 + 320 * DAY)
    assert (
        added == 19
        and snap.days[0]["date"] == cfg.start
        and snap.days[-1]["date"] == (T0 + 319 * DAY).date().isoformat()
    )
    direct = run_allocation(
        data(320),
        tr.strategy_from_key(cfg.strategy),
        start=cfg.start_dt,
        end=T0 + 320 * DAY,
        initial_capital=D(100),
        fee_pct=D("0.1"),
        slippage_bps=D(5),
        quantity_step=D("0.000001"),
        min_notional=D(5),
    )
    assert [d["value"] for d in snap.days] == [str(v) for v in direct.values[1:]]
    # Rien de nouveau : rien n'est ajouté. PC éteint 30 jours : tout est rattrapé d'un coup.
    assert tr.update(paths, data(320), now=T0 + 320 * DAY)[1] == 0
    snap2, added2 = tr.update(paths, data(350), now=T0 + 350 * DAY)
    assert added2 == 30 and snap2.days[:19] == snap.days
    assert tr.summary(snap2)["days"] == 49
    report = paths.report.read_text(encoding="utf-8")
    assert "FICTIF" in report and "Acheter et garder" in report


def test_past_days_are_never_rewritten(paths):
    tr.init(paths, now=NOW)
    tr.update(paths, data(330), now=T0 + 330 * DAY)
    before = paths.journal.read_text(encoding="utf-8")
    revised = data(330)
    c = revised["BTC/USDT"][310]
    revised["BTC/USDT"][310] = Candle(c.ts, c.open, c.high * 2, c.low, c.close * 2, c.volume)  # donnée « corrigée »
    with pytest.raises(tr.ForwardError, match="diffère du journal"):
        tr.update(paths, revised, now=T0 + 330 * DAY)
    assert paths.journal.read_text(encoding="utf-8") == before
    with pytest.raises(tr.ForwardError, match="n'est plus calculable"):
        tr.update(paths, data(315), now=T0 + 330 * DAY)  # données tronquées


def test_tampered_journal_or_changed_code_stops_tracking(paths, monkeypatch):
    tr.init(paths, now=NOW)
    tr.update(paths, data(310), now=T0 + 310 * DAY)
    lines = paths.journal.read_text(encoding="utf-8").splitlines()
    data_line = json.loads(lines[0])
    data_line["data"]["value"] = "999"
    paths.journal.write_text(json.dumps(data_line) + "\n" + "\n".join(lines[1:]) + "\n", encoding="utf-8")
    with pytest.raises(tr.ForwardError, match="ALTÉRÉ"):
        tr.update(paths, data(310), now=T0 + 310 * DAY)
    monkeypatch.setattr(tr, "code_sha256", lambda: "autre")
    with pytest.raises(tr.ForwardError, match="code des stratégies a changé"):
        tr.compute(tr.load_config(paths), data(310), now=T0 + 310 * DAY)


def test_stale_and_missing_data_are_reported(paths):
    cfg = tr.init(paths, now=NOW)
    snap = tr.compute(cfg, data(320), now=T0 + 330 * DAY)
    assert len(snap.warnings) == 3 and "il y a 10 jours" in snap.warnings[0]
    partial = data(320)
    del partial["SOL/USDT"]
    with pytest.raises(tr.ForwardError, match="manquantes"):
        tr.compute(cfg, partial, now=T0 + 320 * DAY)
    # Une paire en retard : seules les dates connues pour TOUTES les paires sont jugées.
    lag = data(320)
    lag["ETH/USDT"] = lag["ETH/USDT"][:315]
    assert tr.compute(cfg, lag, now=T0 + 320 * DAY).days[-1]["date"] == (T0 + 314 * DAY).date().isoformat()


def test_cli_paper(tmp_path, capsys):
    db = tmp_path / "m.duckdb"
    with CandleStore(db) as s:
        for pair, cs in data(330).items():
            df = pd.DataFrame(
                [[x.ts, float(x.open), float(x.high), float(x.low), float(x.close), 1.0] for x in cs],
                columns=["ts_utc", "open", "high", "low", "close", "volume"],
            )
            s.upsert("binance", pair, "1d", df, fetched_at=datetime(2026, 1, 1, tzinfo=UTC))
    d = str(tmp_path / "fw")
    assert main(["paper", "status", "--dir", d, "--db", str(db)]) == 1
    assert "aucun suivi" in capsys.readouterr().err
    assert main(["paper", "init", "--dir", d, "--capital", "abc"]) == 1
    assert main(["paper", "init", "--dir", d]) == 0
    cfg = tr.load_config(tr.Paths(Path(d)))
    # La date de début est « demain » : on la ramène dans les données de test pour vérifier la suite.
    p = Path(d) / "suivi.json"
    raw = json.loads(p.read_text(encoding="utf-8"))
    raw["start"] = (T0 + 301 * DAY).date().isoformat()
    p.write_text(json.dumps(raw), encoding="utf-8")
    assert cfg.strategy == tr.DEFAULT_STRATEGY
    assert main(["paper", "update", "--dir", d, "--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "nouveau(x) jour(s)" in out and "FICTIF" in out and "ATTENTION" in out  # données de test anciennes
    assert main(["paper", "status", "--dir", d, "--db", str(db)]) == 0
    assert main(["paper", "init", "--dir", d]) == 1


def test_windows_scripts_are_ascii_and_safe():
    folder = ROOT / "deploy" / "windows"
    for name in ("suivi_quotidien.ps1", "installer_tache.ps1", "desinstaller_tache.ps1", "publier_app.ps1"):
        text = (folder / name).read_text(encoding="utf-8")
        assert text.isascii(), f"{name} : PowerShell 5.1 lit mal les accents sans BOM"
    daily = (folder / "suivi_quotidien.ps1").read_text(encoding="utf-8")
    assert "paper update" in daily and "data fetch" in daily
    assert not re.search(r"\bexec\b", daily) and "api_key" not in daily.lower()  # aucun ordre, aucune clé


def test_doctor_forward_check(paths):
    assert check_forward(paths.root)[0].status == OK  # aucun suivi
    tr.init(paths, now=NOW)
    assert check_forward(paths.root, now=T0 + 302 * DAY)[0].status == OK
    assert check_forward(paths.root, now=T0 + 320 * DAY)[0].status == WARN  # jamais mis à jour
    tr.update(paths, data(320), now=T0 + 320 * DAY)
    c = check_forward(paths.root, now=T0 + 321 * DAY)[0]
    assert c.status == OK and "19 jours inscrits" in c.detail
    assert check_forward(paths.root, now=T0 + 340 * DAY)[0].status == WARN  # tâche planifiée arrêtée ?
    paths.journal.write_text(
        paths.journal.read_text(encoding="utf-8").replace('"value":"', '"value":"9'), encoding="utf-8"
    )
    assert check_forward(paths.root, now=T0 + 321 * DAY)[0].status == FAIL


# ---------------------------------------------------------------------- app téléphone (status.json)


def test_on_order_callback_changes_nothing():
    kw = dict(
        start=T0 + 250 * DAY,
        end=T0 + 330 * DAY,
        initial_capital=D(100),
        fee_pct=D("0.1"),
        slippage_bps=D(5),
        quantity_step=D("0.000001"),
        min_notional=D(5),
    )
    strat = tr.strategy_from_key(tr.DEFAULT_STRATEGY)
    seen = []
    a = run_allocation(data(330), strat, **kw)
    b = run_allocation(data(330), strat, on_order=seen.append, **kw)
    assert a.values == b.values and a.holdings == b.holdings and a.cash == b.cash and a.fees == b.fees
    assert len(seen) == a.orders > 0
    assert sum((o["fee"] for o in seen), D(0)) == a.fees
    assert {o["side"] for o in seen} <= {"buy", "sell"} and all(o["qty"] > 0 for o in seen)


def test_export_status_before_start(paths):
    from copybot.forward.export import build_status

    tr.init(paths, now=NOW)
    st = build_status(paths, data(301), now=NOW)
    assert st["fictitious"] is True and st["started"] is False and st["summary"] is None
    assert st["curve"] == [] and st["orders"] == [] and st["cash"] == 100.0
    assert st["signal"]["text"] and "btc" in st["signal"]


def test_export_status_matches_journal(paths, tmp_path):
    from copybot.forward.export import build_status, write_status

    tr.init(paths, now=NOW)
    snap, _ = tr.update(paths, data(340), now=T0 + 340 * DAY)
    st = build_status(paths, data(340), now=T0 + 340 * DAY)
    s = tr.summary(snap)
    assert st["started"] and st["summary"]["days"] == s["days"] == len(st["curve"])
    assert st["curve"][-1]["value"] == float(D(snap.days[-1]["value"]).quantize(D("0.01")))
    assert st["health"]["journal"] == {"ok": True, "days": s["days"], "detail": "chaîne d'empreintes intacte"}
    total = sum(p["value"] for p in st["positions"]) + st["cash"]
    assert abs(total - st["summary"]["value"]) < 0.05  # arrondis au centime seulement
    assert len(st["orders"]) == snap.orders
    assert [o["date"] for o in st["orders"]] == sorted((o["date"] for o in st["orders"]), reverse=True)
    assert all(o["side"] in ("achat", "vente") for o in st["orders"])
    text = json.dumps(st, ensure_ascii=False)
    assert "api_key" not in text and "secret" not in text
    out = write_status(st, tmp_path / "app")
    assert json.loads(out.read_text(encoding="utf-8")) == st and not out.with_suffix(".tmp").exists()


def test_export_refuses_when_journal_disagrees(paths, monkeypatch):
    from copybot.forward import export

    tr.init(paths, now=NOW)
    tr.update(paths, data(320), now=T0 + 320 * DAY)
    real = export.run_allocation

    def off_by_one_cent(*a, **k):
        res = real(*a, **k)
        res.values[-1] += D("0.01")
        return res

    monkeypatch.setattr(export, "run_allocation", off_by_one_cent)
    with pytest.raises(tr.ForwardError, match="rien n'est publié"):
        export.build_status(paths, data(320), now=T0 + 320 * DAY)


def test_app_files_are_self_contained():
    app = ROOT / "app"
    for name in ("index.html", "app.js", "sw.js", "manifest.webmanifest", "icons/apple-touch-icon.png"):
        assert (app / name).is_file(), name
    manifest = json.loads((app / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["display"] == "standalone" and manifest["start_url"] == "./"
    for name in ("index.html", "app.js", "sw.js"):
        text = (app / name).read_text(encoding="utf-8")
        assert not re.search(r"https?://", text.replace("http://www.w3.org/2000/svg", "")), name  # aucun CDN
        assert "api_key" not in text and 'localStorage.setItem("key' not in text


def test_app_security_and_accessibility_basics():
    html = (ROOT / "app" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "app" / "app.js").read_text(encoding="utf-8")
    csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', html)
    assert csp and "script-src 'self'" in csp.group(1) and "connect-src 'self'" in csp.group(1)
    assert "<script>" not in html and "onclick=" not in html  # aucun script en ligne (bloqué par la CSP)
    assert 'aria-live="polite"' in html and 'aria-label="Sections"' in html and "prefers-reduced-motion" in html
    assert ":focus-visible" in html
    for ident in re.findall(r'\$\("([A-Za-z]+)"\)', js):  # chaque élément utilisé par l'app existe
        assert f'id="{ident}"' in html, ident
    assert "eval(" not in js and "new Function" not in js
