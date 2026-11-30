import copy
from decimal import Decimal

import pytest

from copybot.cli import main
from copybot.config import DEFAULT_CONFIG_PATH, ConfigError, load_settings, settings_from_dict

BASE = {
    "simulation": {"mode": "paper", "initial_capital": "10000", "start": "2026-01-05T14:30:00Z"},
    "risk": {"symbol_whitelist": ["aapl", "MSFT"], "max_order_notional": "2500"},
}


def _cfg(**overrides):
    data = copy.deepcopy(BASE)
    for dotted, value in overrides.items():
        section, key = dotted.split("__")
        data.setdefault(section, {})[key] = value
    return data


def test_default_settings_file_is_valid():
    s = load_settings(DEFAULT_CONFIG_PATH)
    assert s.simulation.mode == "paper"
    assert s.simulation.initial_capital == Decimal("10000")
    assert s.sources.channel_file.is_absolute()


def test_minimal_config_and_defaults():
    s = settings_from_dict(_cfg())
    assert s.risk.symbol_whitelist == ["AAPL", "MSFT"]
    assert s.risk.oversell_policy == "reject"
    assert s.execution.latency_seconds == 0


@pytest.mark.parametrize("mode", ["live", "real", "PAPER", None])
def test_only_paper_mode_allowed(mode):
    with pytest.raises(ConfigError, match="paper"):
        settings_from_dict(_cfg(simulation__mode=mode))


@pytest.mark.parametrize("key", ["risk__max_leverage", "execution__margin", "risk__allow_short", "simulation__api_key"])
def test_forbidden_keys(key):
    with pytest.raises(ConfigError, match="interdites"):
        settings_from_dict(_cfg(**{key: 1}))


def test_unknown_key_refused():
    with pytest.raises(ConfigError, match="latnecy"):
        settings_from_dict(_cfg(execution__latnecy_seconds=5))


def test_negative_latency_refused():
    with pytest.raises(ConfigError):
        settings_from_dict(_cfg(execution__latency_seconds=-1))


def test_order_cap_cannot_exceed_capital():
    with pytest.raises(ConfigError):
        settings_from_dict(_cfg(risk__max_order_notional="50000"))


def test_start_requires_timezone():
    with pytest.raises(ConfigError):
        settings_from_dict(_cfg(simulation__start="2026-01-05T14:30:00"))


def test_cli_check_config(capsys):
    assert main(["check-config"]) == 0
    assert "SIMULATION" in capsys.readouterr().out


def test_cli_check_config_bad_file(tmp_path, capsys):
    bad = tmp_path / "bad.toml"
    bad.write_text('[simulation]\nmode = "live"\n', encoding="utf-8")
    assert main(["check-config", "--config", str(bad)]) == 1
    assert "paper" in capsys.readouterr().err
