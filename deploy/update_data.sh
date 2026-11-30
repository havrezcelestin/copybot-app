#!/usr/bin/env bash
# Mise à jour incrémentale de data/market.duckdb, puis contrôle de qualité et diagnostic.
#
# - Ne télécharge que les bougies CLÔTURÉES depuis la dernière connue (idempotent :
#   relancer le script ne crée jamais de doublon).
# - flock empêche deux mises à jour simultanées (DuckDB n'accepte qu'un seul écrivain).
# - Journal structuré : une ligne JSON par série (fetch, check), lisible par journald/jq.
# - Erreurs réseau ccxt : nouvelles tentatives espacées dans le client ; si elles échouent,
#   le script s'arrête avec un code non nul (systemd marque le service en échec).
# - Code de sortie non nul si la collecte échoue, si le contrôle trouve une bougie impossible,
#   ou si le diagnostic signale un ÉCHEC (base corrompue, protocole modifié…).
#
# Usage : deploy/update_data.sh            (utilise config/settings.toml, section [data])
#         COPYBOT_DIR=/opt/copybot deploy/update_data.sh

set -euo pipefail

COPYBOT_DIR="${COPYBOT_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
COPYBOT="$COPYBOT_DIR/.venv/bin/copybot"
LOCK="${COPYBOT_LOCK:-/tmp/copybot-data.lock}"
export PYTHONUTF8=1

log() { printf '{"ts":"%s","event":"%s","detail":"%s"}\n' "$(date -u +%FT%TZ)" "$1" "${2:-}"; }

cd "$COPYBOT_DIR"

if [[ ! -x "$COPYBOT" ]]; then
    log error "copybot introuvable : $COPYBOT (installer le venv, voir deploy/README.md)"
    exit 1
fi

exec 9>"$LOCK"
if ! flock -n 9; then
    log skipped "mise à jour déjà en cours"
    exit 0
fi

log start "mise à jour des données"
"$COPYBOT" data fetch --json
"$COPYBOT" data check --json --details 5
"$COPYBOT" doctor --json > /dev/null || { log error "copybot doctor signale un échec (lancer : copybot doctor)"; exit 1; }
log end "mise à jour terminée"
