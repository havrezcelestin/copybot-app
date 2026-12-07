"""Module d'exécution, étape A (SIMULATION UNIQUEMENT) : journal chaîné en ajout seul, contrôles,
sessions dry_run / paper, parité stricte avec le moteur de backtest. AUCUN appel réseau."""

import json
import socket
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pandas as pd
import pytest

from copybot.backtest import Backtester, EnterLong, ExitLong, RaiseStop
from copybot.backtest.research import Protocol
from copybot.backtest.strategy import build_strategy
from copybot.cli import main
from copybot.config import ExecConfig
from copybot.data.store import CandleStore
from copybot.execution import runner as R
from copybot.execution.gate import GateInput, evaluate_gate
from copybot.execution.journal import TABLES, ExecutionJournal, JournalError
from tests.test_phase3 import random_candles

D = Decimal
UTC = timezone.utc
COSTS = {
    "taker_fee_pct": D("0.1"),
    "maker_fee_pct": D("0.1"),
    "slippage_bps": D(5),
    "quantity_step": D("0.00000001"),
    "min_notional": D(0),
}
PERMISSIVE = ExecConfig(
    require_stop_loss=False,
    max_risk_per_trade_pct=100,
    max_orders_per_day=1000,
    max_daily_loss_pct=100,
    max_drawdown_pct=100,
)
CANDLES = random_candles(600, seed=21)
K = 250
NOW = CANDLES[-1].ts + timedelta(days=2)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("appel réseau interdit pendant les tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def session(j, strategy="trend_ma", params=None, mode="paper", approve=True, start=K, name="s", now=NOW):
    s = R.create_session(
        j,
        name=name,
        strategy=strategy,
        params=params or {},
        exchange="test",
        symbol="AAA/USDT",
        timeframe="1d",
        mode=mode,
        initial_capital=D(10000),
        costs=COSTS,
        actor="test",
        now=now,
        replay_from=CANDLES[start].ts,
        replay_to=CANDLES[-1].ts + timedelta(days=1),
    )
    if approve and mode == "paper":
        R.approve(j, s, actor="test", reason="test de parité", now=now, days=30)
    return s


def reference(strategy, params, candles=CANDLES):
    return Backtester(
        candles,
        build_strategy(strategy, params),
        timeframe="1d",
        initial_capital=D(10000),
        close_at_end=False,
        start_index=K,
        decide_on_last=True,
        **COSTS,
    ).run()


# =========================================================================== #
# Journal : WAL, ajout seul, chaînage
# =========================================================================== #


def test_journal_is_wal_and_append_only(tmp_path):
    j = ExecutionJournal(tmp_path / "e.sqlite")
    assert j.journal_mode == "wal"
    s = session(j, "trend_ma", {"n": "100", "k": "2.5"})
    R.run_session(j, s, CANDLES, now=NOW, limits=PERMISSIVE)
    R.kill(j, actor="x", reason="remplir la table", now=NOW)
    for table in ["journal", *TABLES]:
        assert j.count(table) > 0, f"{table} vide : le test ne prouverait rien"
        for sql in (f"UPDATE {table} SET seq = seq", f"DELETE FROM {table}"):
            with pytest.raises(sqlite3.DatabaseError, match="ajout seul"):
                j.con.execute(sql)
    assert j.verify().ok


def test_verify_detects_tampering_even_without_triggers():
    j = ExecutionJournal()
    session(j)
    R.run_session(j, R.get_session(j, "s"), CANDLES[:300], now=NOW, limits=PERMISSIVE)
    assert j.verify().ok
    j.con.execute("DROP TRIGGER decisions_no_update")
    j.con.execute("UPDATE decisions SET outcome = 'approved' WHERE outcome = 'no_action'")
    v = j.verify()
    assert not v.ok and "decisions" in v.detail


def test_verify_detects_rewritten_payload_and_deleted_row():
    j = ExecutionJournal()
    session(j)
    j.con.execute("DROP TRIGGER journal_no_update")
    j.con.execute("UPDATE journal SET payload = replace(payload, 'trend_ma', 'autre') WHERE seq = 1")
    assert "altéré" in j.verify().detail
    j2 = ExecutionJournal()
    session(j2)
    j2.con.execute("DROP TRIGGER sessions_no_delete")
    j2.con.execute("DELETE FROM sessions")
    assert "manquante" in j2.verify().detail


def test_atomic_rolls_back_everything():
    j = ExecutionJournal()
    with pytest.raises(RuntimeError), j.atomic():
        j.append("kill_switch_events", {"action": "activate", "reason": "x", "actor": "y", "event_utc": "z"})
        raise RuntimeError("panne au milieu")
    assert j.count("journal") == 0 and j.count("kill_switch_events") == 0 and j.verify().ok


def test_journal_rejects_unknown_and_duplicates_and_readonly(tmp_path):
    j = ExecutionJournal(tmp_path / "e.sqlite")
    with pytest.raises(JournalError):
        j.append("inconnue", {})
    with pytest.raises(JournalError, match="colonnes"):
        j.append("fills", {"pirate": 1})
    session(j)
    with pytest.raises(JournalError, match="refusée"):
        session(j)  # nom de session unique
    j.close()
    ro = ExecutionJournal(tmp_path / "e.sqlite", read_only=True)
    with pytest.raises(JournalError, match="lecture seule"):
        ro.append("kill_switch_events", {"action": "activate", "reason": "x", "actor": "y", "event_utc": "z"})
    assert ro.verify().ok


def test_booleans_stored_as_integers():
    """Régression : « effective » stocké en texte valait '0', donc VRAI au rejeu."""
    j = ExecutionJournal()
    s = session(j, approve=False)
    R.run_session(j, s, CANDLES[:300], now=NOW, limits=PERMISSIVE)
    types = {r["t"] for r in j.query("SELECT DISTINCT typeof(effective) AS t FROM decisions")}
    assert types == {"integer"}


# =========================================================================== #
# Contrôles (gate)
# =========================================================================== #


def gate_input(**kw):
    base = dict(
        mode="paper",
        trigger_kind="live",
        action=EnterLong(fraction=D("0.1"), stop_loss_pct=D(5)),
        close=D(100),
        cash=D(10000),
        equity=D(10000),
        drawdown_pct=D(0),
        day_start_equity=D(10000),
        orders_today=0,
        approval={"id": "a1"},
        kill_switch_active=False,
        now=datetime(2026, 1, 2, 0, 30, tzinfo=UTC),
        candle_close=datetime(2026, 1, 2, tzinfo=UTC),
        latest_close=D(100),
        taker_fee_pct=D("0.1"),
        limits=ExecConfig(),
    )
    base.update(kw)
    return GateInput(**base)


def test_gate_baseline_approves():
    g = evaluate_gate(gate_input())
    assert g.outcome == "approved" and g.effective and not g.reasons
    assert {c.name for c in g.checks} >= {"approbation", "risque au stop", "délai de décision", "écart de prix"}


@pytest.mark.parametrize(
    "change, failed",
    [
        (dict(approval=None), "approbation"),
        (dict(kill_switch_active=True), "arrêt d'urgence"),
        (dict(drawdown_pct=D(30)), "drawdown"),
        (dict(action=EnterLong(fraction=D("0.1"))), "stop obligatoire"),
        (dict(action=EnterLong(fraction=D(1), stop_loss_pct=D(5))), "risque au stop"),  # ~5 % > 1 %
        (dict(orders_today=4), "ordres du jour"),
        (dict(equity=D(9000), cash=D(9000)), "perte du jour"),  # −10 % depuis 24 h
        (dict(now=datetime(2026, 1, 2, 5, tzinfo=UTC)), "délai de décision"),  # 5 h > 120 min
        (dict(latest_close=D(120)), "écart de prix"),
    ],
)
def test_gate_each_check_refuses(change, failed):
    g = evaluate_gate(gate_input(**change))
    assert g.outcome == "refused" and not g.effective and failed in g.reasons


def test_gate_exposure_limit():
    g = evaluate_gate(
        gate_input(action=EnterLong(fraction=D("0.5"), stop_loss_pct=D(1)), limits=ExecConfig(max_position_pct=20))
    )
    assert "exposition" in g.reasons


@pytest.mark.parametrize("action", [ExitLong(), RaiseStop(D(95))])
def test_risk_reducing_actions_always_allowed(action):
    g = evaluate_gate(gate_input(action=action, approval=None, kill_switch_active=True, drawdown_pct=D(90)))
    assert g.outcome == "approved" and g.effective


@pytest.mark.parametrize("mode", ["demo", "live", "real"])
def test_gate_refuses_non_simulation_modes(mode):
    g = evaluate_gate(gate_input(mode=mode))
    assert g.outcome == "refused" and "MODE_NOT_ALLOWED" in g.reasons and not g.effective


def test_gate_dry_run_never_executes():
    ok = evaluate_gate(gate_input(mode="dry_run"))
    ko = evaluate_gate(gate_input(mode="dry_run", approval=None))
    assert ok.outcome == ko.outcome == "dry_run" and not ok.effective and not ko.effective
    assert ok.would_pass and not ko.would_pass and "REFUS: approbation" in ko.reasons


def test_gate_no_action_and_unknown():
    assert evaluate_gate(gate_input(action=None)).outcome == "no_action"
    assert evaluate_gate(gate_input(action="acheter")).reasons == ["UNKNOWN_ACTION"]


# =========================================================================== #
# Sessions, approbations, protection de la réserve
# =========================================================================== #


@pytest.mark.parametrize("mode", ["demo", "live", "LIVE", ""])
def test_no_real_mode_session(mode):
    with pytest.raises(JournalError, match="simulation"):
        session(ExecutionJournal(), mode=mode)


def test_approval_rules():
    j = ExecutionJournal()
    s = session(j, approve=False)
    for mode in ("demo", "live"):
        with pytest.raises(JournalError, match="hors périmètre"):
            R.approve(j, s, actor="x", reason="y", now=NOW, days=30, mode=mode)
    with pytest.raises(JournalError, match="motif"):
        R.approve(j, s, actor="x", reason=" ", now=NOW, days=30)
    with pytest.raises(JournalError, match="rien à approuver"):
        R.approve(j, session(j, mode="dry_run", name="d"), actor="x", reason="y", now=NOW, days=30)
    R.approve(j, s, actor="x", reason="y", now=NOW, days=2)
    assert R.active_approval(j, s, "paper", NOW + timedelta(days=1))
    assert R.active_approval(j, s, "paper", NOW + timedelta(days=3)) is None  # expirée
    assert R.active_approval(j, s, "live", NOW) is None
    R.revoke(j, s, actor="x", reason="fin", now=NOW)
    assert R.active_approval(j, s, "paper", NOW) is None


def test_reserve_protected_for_protocol_series():
    p = Protocol()
    j = ExecutionJournal()
    kwargs = dict(
        strategy="trend_ma",
        params={},
        exchange=p.exchange,
        timeframe=p.timeframe,
        mode="paper",
        initial_capital=D(10000),
        costs=COSTS,
        actor="x",
        now=NOW,
    )
    for i, sym in enumerate((p.symbol, *p.other_pairs)):
        with pytest.raises(JournalError, match="réserve finale"):
            R.create_session(
                j,
                name=f"r{i}",
                symbol=sym,
                replay_from=datetime(2025, 6, 1, tzinfo=UTC),
                replay_to=datetime(2025, 12, 15, tzinfo=UTC),
                **kwargs,
            )
    ok = R.create_session(
        j, name="avant", symbol=p.symbol, replay_from=datetime(2024, 1, 1, tzinfo=UTC), replay_to=p.dev_end, **kwargs
    )
    assert ok.replay and ok.end == p.dev_end
    with pytest.raises(JournalError, match="replay"):
        R.create_session(j, name="incomplet", symbol=p.symbol, replay_from=datetime(2024, 1, 1, tzinfo=UTC), **kwargs)


def test_forward_session_starts_at_next_candle_and_ignores_past():
    j = ExecutionJournal()
    now = datetime(2026, 11, 30, 17, 0, tzinfo=UTC)
    s = R.create_session(
        j,
        name="f",
        strategy="trend_ma",
        params={},
        exchange="bybit",
        symbol="BTC/USDT",
        timeframe="1d",
        mode="paper",
        initial_capital=D(10000),
        costs=COSTS,
        actor="x",
        now=now,
    )
    assert s.start == datetime(2026, 12, 1, tzinfo=UTC) and not s.replay
    past = [replace(c, ts=c.ts.replace(year=2026) - timedelta(days=400)) for c in CANDLES[:300]]
    rep = R.run_session(j, s, past, now=now, limits=ExecConfig())
    assert rep.new_triggers == 0 and j.count("triggers") == 0


# =========================================================================== #
# Parité stricte avec le moteur de backtest
# =========================================================================== #

PARITY = [
    ("trend_ma", {"n": "100", "k": "2.5"}),
    ("breakout", {"n": "20", "stop_atr": "2"}),
    ("pullback", {"rsi_threshold": "30", "max_bars": "5"}),
    ("tsmom_vol", {"lookback": "30"}),
    ("sma_cross", {"fast": "10", "slow": "30", "trailing_stop_pct": "8", "max_bars": "20"}),
    ("buy_and_hold", {}),
]


@pytest.mark.parametrize("strategy, params", PARITY, ids=[p[0] for p in PARITY])
@pytest.mark.parametrize("chunks", [[600], [K + 1, K + 2, 333, 470, 599, 600]], ids=["1 passage", "6 passages"])
def test_strict_parity_with_backtester(strategy, params, chunks):
    ref = reference(strategy, params)
    j = ExecutionJournal()
    s = session(j, strategy, params)
    for n in chunks:
        rep = R.run_session(j, s, CANDLES[:n], now=NOW, limits=PERMISSIVE)
    res = rep.result
    assert res.trades == ref.trades and ref.fill_events  # au moins une exécution (buy & hold ne vend jamais)
    assert res.fill_events == ref.fill_events
    assert res.equity_curve == ref.equity_curve and res.final_equity == ref.final_equity
    assert rep.position == ref.open_position and res.pending_action == ref.pending_action
    # le journal reflète EXACTEMENT les exécutions du moteur
    fills = j.query("SELECT side, quantity, price, fee, reason FROM fills ORDER BY fill_utc, side")
    expected = sorted(
        [("buy", str(t.quantity), str(t.entry_price), str(t.entry_fee), "entry", t.entry_time) for t in ref.trades]
        + [
            ("sell", str(t.quantity), str(t.exit_price), str(t.exit_fee), t.exit_reason, t.exit_time)
            for t in ref.trades
        ],
        key=lambda x: (x[5], x[0]),
    )
    if ref.open_position:
        assert len(fills) == len(expected) + 1
        fills = fills[:-1]
    assert [tuple(f.values()) for f in fills] == [e[:5] for e in expected]
    # un déclencheur par bougie, aucun doublon, chaîne intacte
    assert j.count("triggers") == len(CANDLES) - K
    assert j.count("triggers") == j.count("decisions") == j.count("rule_evaluations")
    assert j.verify().ok


def test_refusals_are_replayed_as_refusals():
    """Les décisions refusées restent refusées au rejeu, quel que soit le découpage des passages."""
    results = []
    for chunks in ([600], [300, 301, 450, 600]):
        j = ExecutionJournal()
        s = session(j, "trend_ma", {"n": "100", "k": "2.5"})
        for n in chunks:
            rep = R.run_session(j, s, CANDLES[:n], now=NOW, limits=ExecConfig())  # 1 % de risque : entrées refusées
        refused = j.one("SELECT count(*) AS n FROM decisions WHERE outcome = 'refused'")["n"]
        results.append((rep.result.trades, refused))
        assert j.count("fills") == 0 and j.count("orders") == 0
    assert results[0] == results[1] and results[0][1] > 10


def test_unapproved_paper_session_never_enters():
    j = ExecutionJournal()
    s = session(j, "buy_and_hold", approve=False)
    rep = R.run_session(j, s, CANDLES, now=NOW, limits=PERMISSIVE)
    assert rep.result.trades == [] and j.count("fills") == 0
    reasons = json.loads(j.one("SELECT reasons_json FROM decisions WHERE outcome = 'refused'")["reasons_json"])
    assert "approbation" in reasons


def test_dry_run_logs_everything_and_never_trades():
    j = ExecutionJournal()
    s = session(j, "trend_ma", {"n": "100", "k": "2.5"}, mode="dry_run")
    rep = R.run_session(j, s, CANDLES, now=NOW, limits=PERMISSIVE)
    assert rep.result.trades == [] and rep.position is None
    assert j.count("orders") == 0 and j.count("fills") == 0 and j.count("triggers") == len(CANDLES) - K
    outcomes = {r["outcome"] for r in j.query("SELECT DISTINCT outcome FROM decisions")}
    assert outcomes == {"no_action", "dry_run"}
    row = j.one("SELECT checks_json, effective FROM decisions WHERE outcome = 'dry_run'")
    assert row["effective"] == 0 and json.loads(row["checks_json"])


def test_manual_kill_switch_blocks_entries():
    j = ExecutionJournal()
    s = session(j, "buy_and_hold")
    R.kill(j, actor="x", reason="test", now=NOW)
    R.run_session(j, s, CANDLES, now=NOW, limits=PERMISSIVE)
    assert j.count("fills") == 0
    R.kill(j, actor="x", reason="fin du test", now=NOW, release=True)
    assert not R.kill_active(j, s)


def test_automatic_kill_switch_on_drawdown():
    j = ExecutionJournal()
    s = session(j, "trend_ma", {"n": "100", "k": "3.5"})
    R.run_session(j, s, CANDLES, now=NOW, limits=PERMISSIVE.model_copy(update={"max_drawdown_pct": D("0.5")}))
    ev = j.query("SELECT actor, reason FROM kill_switch_events")
    assert ev and ev[0]["actor"] == "système" and "automatique" in ev[0]["reason"]
    assert R.kill_active(j, s)


def test_divergence_stops_without_writing():
    j = ExecutionJournal()
    s = session(j, "trend_ma", {"n": "100", "k": "2.5"})
    R.run_session(j, s, CANDLES[:400], now=NOW, limits=PERMISSIVE)
    before = j.count("journal")
    f = D("1.5")  # les bougies 300 à 399, déjà traitées, sont « révisées » : les décisions changent
    altered = [
        replace(c, open=c.open * f, high=c.high * f, low=c.low * f, close=c.close * f) if 300 <= i < 400 else c
        for i, c in enumerate(CANDLES[:450])
    ]
    with pytest.raises(R.ExecutionIntegrityError, match="divergence"):
        R.run_session(j, s, altered, now=NOW, limits=PERMISSIVE)
    assert j.count("journal") == before and j.verify().ok


def test_rerun_is_idempotent():
    j = ExecutionJournal()
    s = session(j, "trend_ma", {"n": "100", "k": "2.5"})
    R.run_session(j, s, CANDLES, now=NOW, limits=PERMISSIVE)
    n = j.count("journal")
    rep = R.run_session(j, s, CANDLES, now=NOW, limits=PERMISSIVE)
    assert rep.new_triggers == 0 and rep.new_fills == 0 and j.count("journal") == n


# =========================================================================== #
# Commandes « copybot exec » et doctor
# =========================================================================== #


@pytest.fixture
def cli_env(tmp_path):
    db = tmp_path / "m.duckdb"
    df = pd.DataFrame(
        [[c.ts, float(c.open), float(c.high), float(c.low), float(c.close), 1.0] for c in CANDLES],
        columns=["ts_utc", "open", "high", "low", "close", "volume"],
    )
    with CandleStore(db) as s:
        s.upsert("test", "AAA/USDT", "1d", df, fetched_at=NOW)
    conf = tmp_path / "settings.toml"
    conf.write_text(
        (
            '[simulation]\nmode = "paper"\ninitial_capital = "10000"\nstart = 2026-01-05T14:30:00Z\n'
            '[risk]\nsymbol_whitelist = ["AAPL"]\nmax_order_notional = "2500"\n'
            '[backtest]\nexchange = "test"\nsymbol = "AAA/USDT"\n'
            f'[exec]\ndb_path = "{(tmp_path / "exec.sqlite").as_posix()}"\nrequire_stop_loss = false\n'
            'max_risk_per_trade_pct = "100"\nmax_daily_loss_pct = "100"\nmax_drawdown_pct = "100"\n'
            'max_decision_delay_minutes = 10080\nmax_price_deviation_pct = "100"\n'
        ),
        encoding="utf-8",
    )
    return ["exec", "--config", str(conf), "--db", str(db)], tmp_path


def test_cli_full_cycle(cli_env, capsys):
    base, tmp = cli_env
    frm, to = CANDLES[K].ts.date().isoformat() + "T00:00:00Z", CANDLES[-1].ts.date().isoformat() + "T00:00:00Z"
    assert (
        main(
            [
                *base,
                "create",
                "--name",
                "p1",
                "--strategy",
                "trend_ma",
                "--param",
                "n=100",
                "--param",
                "k=2.5",
                "--mode",
                "paper",
                "--by",
                "moi",
                "--replay-from",
                frm,
                "--replay-to",
                to,
            ]
        )
        == 0
    )
    assert "SIMULATION" in capsys.readouterr().out
    assert main([*base, "approve", "--name", "p1", "--by", "moi", "--reason", "essai", "--mode", "live"]) == 1
    assert "hors périmètre" in capsys.readouterr().err
    assert main([*base, "approve", "--name", "p1", "--by", "moi", "--reason", "essai"]) == 0
    capsys.readouterr()
    assert main([*base, "run"]) == 0
    out = capsys.readouterr().out
    assert "p1 [paper]" in out and "exécution(s) simulée(s)" in out
    assert main([*base, "status"]) == 0
    assert "approuvée" in capsys.readouterr().out
    assert main([*base, "log", "--name", "p1", "--limit", "5", "--json"]) == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert len(lines) == 5 and {"outcome", "checks_json", "reasons_json"} <= set(lines[0])
    assert main([*base, "kill", "--by", "moi", "--reason", "test"]) == 0
    assert main([*base, "release", "--by", "moi", "--reason", "test"]) == 0
    assert main([*base, "verify"]) == 0
    assert "OK" in capsys.readouterr().out
    assert main([*base, "create", "--name", "x", "--strategy", "trend_ma", "--mode", "live", "--by", "moi"]) == 1
    assert "simulation" in capsys.readouterr().err


def test_doctor_flags_tampered_execution_journal(cli_env, capsys):
    from copybot.doctor import FAIL, OK, check_execution

    base, tmp = cli_env
    path = tmp / "exec.sqlite"
    assert check_execution(path)[0].status == OK  # pas encore de journal
    main(
        [
            *base,
            "create",
            "--name",
            "d1",
            "--strategy",
            "buy_and_hold",
            "--by",
            "moi",
            "--replay-from",
            CANDLES[K].ts.isoformat(),
            "--replay-to",
            CANDLES[-1].ts.isoformat(),
        ]
    )
    main([*base, "run"])
    checks = check_execution(path)
    assert [c.status for c in checks] == [OK, OK]
    con = sqlite3.connect(path)
    con.execute("DROP TRIGGER decisions_no_update")
    con.execute("UPDATE decisions SET outcome = 'approved'")
    con.commit()
    con.close()
    assert check_execution(path)[0].status == FAIL
    assert main([*base, "verify"]) == 1
