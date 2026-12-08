"""Challenger horaire NON VALIDÉ du suivi fictif."""

import json
from datetime import timedelta
from decimal import Decimal

import pytest

from copybot.backtest import intraday as it
from copybot.backtest.intraday_limit import run_intraday_limit
from copybot.forward import challenger as ch
from copybot.forward.export import challenger_status
from copybot.forward.tracker import ForwardError
from tests.test_protocol_v4 import DAY, T0, market, no_network  # noqa: F401

D = Decimal
NOW = T0 + 59 * DAY + timedelta(hours=5)  # début du challenger : T0 + 60 jours


@pytest.fixture
def paths(tmp_path):
    return ch.Paths(tmp_path / "challenger")


def test_init_frozen_and_never_overwritten(paths):
    cfg = ch.init(paths, now=NOW)
    assert cfg.start == (T0 + 60 * DAY).date().isoformat()
    assert cfg.history_from == (T0 + 30 * DAY).date().isoformat()  # chauffe FIXE : calcul déterministe
    assert cfg.fee_pct == "0.075" and "NON VALIDÉ" in cfg.note and cfg.strategy == ch.DEFAULT_CHALLENGER
    with pytest.raises(ForwardError, match="jamais écrasé"):
        ch.init(paths, now=NOW)
    with pytest.raises(ForwardError, match="inconnue"):
        ch.init(ch.Paths(paths.root / "x"), now=NOW, strategy="magie(tf=1h)")
    with pytest.raises(ForwardError, match="une heure"):
        ch.init(ch.Paths(paths.root / "y"), now=NOW, strategy="donchian(n=48, tf=15m, regime=oui)")


def test_update_matches_engine_and_catches_up(paths):
    cfg = ch.init(paths, now=NOW)
    bars, daily = market(days=100)
    cut = {s: [c for c in cs if c.ts < T0 + 80 * DAY] for s, cs in bars.items()}
    snap, added = ch.update(paths, cut, daily, now=T0 + 80 * DAY)
    assert (
        added == 20
        and snap.days[0]["date"] == cfg.start
        and snap.days[-1]["date"] == (T0 + 79 * DAY).date().isoformat()
    )
    direct = run_intraday_limit(
        {s: [c for c in cs if c.ts >= cfg.history_dt] for s, cs in cut.items()},
        {s: [c for c in cs if c.ts + DAY <= T0 + 80 * DAY] for s, cs in daily.items()},
        it.Intraday("ema_cross", "1h", (("fast", 24), ("slow", 96)), True),
        start=cfg.start_dt,
        end=T0 + 80 * DAY,
        initial_capital=D(100),
        fee_pct=D("0.075"),
        slippage_bps=D(5),
        quantity_step=D("0.000001"),
        min_notional=D(5),
        usable_from={s: cfg.history_dt for s in cut},
    )
    assert [d["value"] for d in snap.days] == [str(v) for v in direct.values[1:]]
    # plus de données : les jours déjà inscrits sont recalculés à l'identique, les nouveaux s'ajoutent
    snap2, added2 = ch.update(paths, bars, daily, now=T0 + 100 * DAY)
    assert added2 == 20 and snap2.days[:20] == snap.days
    st = challenger_status(snap2, daily)
    assert st["started"] and len(st["curve"]) == 40 and "NON VALIDÉ" in st["note"]
    json.dumps(st)


def test_tampered_challenger_journal_is_refused(paths):
    ch.init(paths, now=NOW)
    bars, daily = market(days=90)
    ch.update(paths, bars, daily, now=T0 + 90 * DAY)
    lines = paths.journal.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[0])
    rec["data"]["value"] = "999"
    paths.journal.write_text(json.dumps(rec) + "\n" + "\n".join(lines[1:]) + "\n", encoding="utf-8")
    with pytest.raises(ForwardError, match="ALTÉRÉ"):
        ch.update(paths, bars, daily, now=T0 + 90 * DAY)


def test_not_started_and_missing(paths):
    cfg = ch.init(paths, now=NOW)
    bars, daily = market(days=61)
    assert not ch.compute(cfg, bars, daily).started
    del bars["SOL/USDT"]
    with pytest.raises(ForwardError, match="manquantes"):
        ch.compute(cfg, bars, daily)
    assert ch.update(ch.Paths(paths.root / "absent"), bars, daily, now=NOW) is None
