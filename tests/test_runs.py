from pathlib import Path

import pandas as pd
import pytest

from copybot.config import load_settings
from copybot.pipeline import run_simulation
from copybot.tracking.export import export_run
from copybot.tracking.ledger import Ledger
from copybot.tracking.runs import (
    RunLoadError,
    is_run_dir,
    list_runs,
    load_run,
    rejections_by_stage_reason,
)


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    base = tmp_path_factory.mktemp("outputs")
    run_dir = base / "demo"
    with Ledger(run_dir / "journal.jsonl") as led:
        res = run_simulation(load_settings(), ledger=led)
    export_run(res, run_dir)
    return base, run_dir, res


def test_list_runs(exported, tmp_path):
    base, run_dir, _ = exported
    (base / "pas-une-simulation").mkdir(exist_ok=True)
    runs = list_runs(base)
    assert [r.name for r in runs] == ["demo"]
    assert "graine 42" in runs[0].label and "latence 0 s" in runs[0].label
    assert [r.name for r in list_runs(run_dir)] == ["demo"]  # le dossier de simulation lui-même
    assert list_runs(tmp_path / "absent") == []


def test_load_run_types(exported):
    _, run_dir, res = exported
    run = load_run(run_dir)
    assert run.summary["mode"] == "paper"
    assert len(run.equity) == len(res.broker.equity_curve)
    assert str(run.equity["time"].dtype).startswith("datetime64") and run.equity["time"].dt.tz is not None
    assert pd.api.types.is_float_dtype(run.equity["equity"])
    assert len(run.orders) == len(res.orders) and len(run.fills) == len(res.fills)
    assert len(run.rejections) == len(res.rejections)
    assert run.orders["fill_price"].isna().sum() == (run.orders["status"] != "FILLED").sum()
    assert run.journal_lines > len(res.fills)
    assert "Vente AMZN 1000 €" in set(run.rejections["raw_signal"])  # accents intacts


def test_rejection_table(exported):
    _, run_dir, res = exported
    table = rejections_by_stage_reason(load_run(run_dir).rejections)
    assert table["count"].sum() == len(res.rejections)
    assert list(table["count"]) == sorted(table["count"], reverse=True)
    assert set(table["stage"]) <= {"ingestion", "parser", "risk", "broker"}
    assert rejections_by_stage_reason(pd.DataFrame()).empty


def test_load_errors(tmp_path):
    with pytest.raises(RunLoadError, match="introuvable"):
        load_run(tmp_path / "absent")
    (tmp_path / "summary.json").write_text("{}", encoding="utf-8")
    assert not is_run_dir(tmp_path)
    with pytest.raises(RunLoadError, match="equity_curve.csv"):
        load_run(tmp_path)


def test_optional_files_missing(exported, tmp_path):
    _, run_dir, _ = exported
    for name in ("summary.json", "equity_curve.csv"):
        (tmp_path / name).write_bytes((run_dir / name).read_bytes())
    run = load_run(tmp_path)
    assert run.orders.empty and run.fills.empty and run.journal_lines == 0


def test_dashboard_runs_headless(exported):
    """Exécute le script du dashboard sans navigateur et vérifie qu'il n'y a pas d'erreur."""
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    base, _, _ = exported
    app = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
    at = AppTest.from_file(str(app), default_timeout=60)
    at.run()
    at.sidebar.text_input[0].set_value(str(base)).run()
    assert not at.exception, at.exception
    assert at.title[0].value == "Suivi de la simulation"
    assert [m.label for m in at.metric][:2] == ["Capital final", "PnL réalisé"]
    assert len(at.tabs) == 5


def test_dashboard_without_runs(tmp_path):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    app = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
    at = AppTest.from_file(str(app), default_timeout=60)
    at.run()
    at.sidebar.text_input[0].set_value(str(tmp_path)).run()
    assert not at.exception
    assert at.title[0].value == "Aucune simulation trouvée"
