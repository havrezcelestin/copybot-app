"""Suivi fictif dans le cloud (GitHub Actions) : fichiers, garde-fous et adresse Binance « données publiques ».

Aucun appel réseau : on vérifie les fichiers et la configuration du client, pas GitHub lui-même.
"""

import re
from importlib.metadata import version
from pathlib import Path

import pytest

from copybot.data import exchange as ex

ROOT = Path(__file__).resolve().parents[1]
CLOUD = ROOT / "deploy" / "cloud"


def test_cloud_files_exist_and_are_ascii():
    for name in ("suivi.sh", "suivi.yml", "mettre_en_ligne.ps1", "recuperer_etat.ps1", "requirements.txt"):
        assert (CLOUD / name).is_file(), name
    for name in ("suivi.sh", "suivi.yml", "mettre_en_ligne.ps1", "recuperer_etat.ps1"):
        text = (CLOUD / name).read_text(encoding="utf-8")
        assert all(ord(c) < 128 for c in text), name  # PowerShell 5.1 et bash : pas de surprise d'encodage


def test_workflow_is_minimal_and_secret_free():
    wf = (CLOUD / "suivi.yml").read_text(encoding="utf-8")
    assert re.search(r'cron: "\d+ \d+ \* \* \*"', wf) and "workflow_dispatch" in wf
    perms = re.search(r"^permissions:\n((?:  .*\n)+)", wf, re.M).group(1)
    assert perms.strip().startswith("contents: write") and perms.count(":") == 1  # rien d'autre que le contenu
    # un seul secret, facultatif : le sujet ntfy des alertes ; pas de code venu d'ailleurs
    assert set(re.findall(r"secrets\.(\w+)", wf)) <= {"NTFY_TOPIC"} and "pull_request" not in wf
    assert "ref: moteur" in wf and "ref: etat" in wf and "ref: main" in wf
    assert "requirements.txt" in wf and "--no-deps" in wf


def test_cloud_script_never_force_pushes_and_uses_public_data_host():
    sh = (CLOUD / "suivi.sh").read_text(encoding="utf-8")
    assert "set -euo pipefail" in sh and "COPYBOT_BINANCE_MARKET_DATA=1" in sh
    assert "--force" not in sh and "push -f" not in sh and "+HEAD" not in sh
    assert "paper update" in sh and "paper export" in sh
    # alertes après l'export ; un échec d'envoi ne bloque pas la publication de l'app
    assert sh.index("paper export") < sh.index("paper alerts") and '--send' in sh and '|| echo' in sh
    assert "! -name .github" in sh  # le travail quotidien n'efface jamais son propre fichier
    ps = (CLOUD / "mettre_en_ligne.ps1").read_text(encoding="utf-8")
    assert "--force" not in ps and "jamais remplaces" in ps  # la branche etat n'est jamais ecrasee


def test_pinned_versions_match_this_machine():
    """Le cloud doit calculer comme le PC qui a vérifié l'égalité des résultats."""
    pins = dict(
        line.split("==")
        for line in (CLOUD / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if "==" in line and not line.startswith("#")
    )
    assert {"numpy", "pandas", "duckdb", "ccxt"} <= set(pins)
    for pkg, v in pins.items():
        assert version(pkg) == v.strip(), pkg


def test_market_data_host_only_with_env(monkeypatch):
    pytest.importorskip("ccxt")
    monkeypatch.delenv(ex.MARKET_DATA_ENV, raising=False)
    normal = ex.CcxtClient("binance").exchange
    assert normal.urls["api"]["public"].startswith("https://api.binance.com")
    monkeypatch.setenv(ex.MARKET_DATA_ENV, "1")
    cloud = ex.CcxtClient("binance").exchange
    assert cloud.urls["api"]["public"] == "https://data-api.binance.vision/api/v3"
    assert cloud.options["fetchMarkets"]["types"] == ["spot"]
    assert not cloud.apiKey and not cloud.secret
    other = ex.CcxtClient("bybit").exchange  # les autres plateformes ne changent pas
    assert "binance.vision" not in str(other.urls["api"])


def test_local_publication_steps_aside_once_cloud_is_on():
    ps = (ROOT / "deploy" / "windows" / "publier_app.ps1").read_text(encoding="utf-8")
    assert ".github\\workflows\\suivi.yml" in ps and "Rien n'est publie depuis ce PC" in ps
