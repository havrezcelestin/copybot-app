"""Données de DÉMONSTRATION pour vérifier l'app (captures, audit) : rien n'est publié.

Simule les deux suivis fictifs comme s'ils avaient démarré le 1er juin 2025, avec des bougies
coupées au 30 novembre 2025 (période de développement : la réserve entrevue n'est jamais lue).

Usage : python scripts/demo_app.py [DOSSIER]   (défaut : outputs/app-demo)
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from copybot.backtest.report import load_candles  # noqa: E402
from copybot.data.store import CandleStore  # noqa: E402
from copybot.forward import challenger as ch  # noqa: E402
from copybot.forward import cli as fcli  # noqa: E402
from copybot.forward import tracker as tr  # noqa: E402
from copybot.forward.export import build_status_and_carnet, challenger_status, write_status  # noqa: E402

UTC = timezone.utc
CUT = datetime(2025, 12, 1, tzinfo=UTC)  # fin de la période de développement (exclue)
NOW = datetime(2025, 5, 31, 12, tzinfo=UTC)


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "outputs" / "app-demo"
    with CandleStore(ROOT / "data" / "market.duckdb", read_only=True) as st:
        daily = {
            s: [c for c in load_candles(st, "binance", s, "1d") if c.ts + timedelta(days=1) <= CUT] for s in tr.SYMBOLS
        }
        hourly = {
            s: [
                c
                for c in load_candles(st, "binance", s, "1h", start=datetime(2025, 4, 1, tzinfo=UTC))
                if c.ts + timedelta(hours=1) <= CUT
            ]
            for s in tr.SYMBOLS
        }
    assert (
        max(c.ts for cs in daily.values() for c in cs) < CUT and max(c.ts for cs in hourly.values() for c in cs) < CUT
    )
    end = CUT + timedelta(hours=6)
    with tempfile.TemporaryDirectory() as tmp:
        paths = tr.Paths(Path(tmp) / "forward")
        tr.init(paths, now=NOW)
        tr.update(paths, daily, now=end)
        cpaths = ch.Paths(paths.root / "challenger")
        ch.init(cpaths, now=NOW)
        csnap, _ = ch.update(cpaths, hourly, daily, now=end)
        csnap.hourly = hourly
        status, main_carnet = build_status_and_carnet(paths, daily, now=end, published_by="DÉMO (données 2025)")
        status["challenger"] = challenger_status(csnap, daily)
        status["carnet"] = fcli._carnets(main_carnet, csnap, daily, end)[0]
    status["generated_utc"] = datetime.now(UTC).isoformat(timespec="seconds")  # l'app ne la croit pas « en retard »
    shutil.copytree(ROOT / "app", out, dirs_exist_ok=True)
    write_status(status, out)
    print(
        f"Démo prête dans {out} : {status['summary']['days']} jours, {len(status['orders'])} ordres principal, "
        f"{status['challenger']['summary']['orders']} ordres challenger."
    )
    json.dumps(status)


if __name__ == "__main__":
    main()
