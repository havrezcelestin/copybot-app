#!/usr/bin/env bash
# Suivi quotidien FICTIF dans le cloud (GitHub Actions). AUCUN ordre reel, aucune cle, aucun compte.
# Appele par .github/workflows/suivi.yml (branche main du depot de l'app), avec trois dossiers :
#   moteur/  le code (branche moteur)
#   etat/    les journaux du suivi (branche etat) : forward/suivi.json, forward/journal.jsonl, ...
#   site/    l'app publiee sur GitHub Pages (branche main)
# Etapes : bougies publiques Binance -> nouveaux jours inscrits au journal -> app mise a jour.
# Un jour deja inscrit n'est jamais reecrit : si le calcul differe, le suivi s'arrete (echec visible).
set -euo pipefail

WS="${GITHUB_WORKSPACE:?}"
STATE="$WS/etat/forward"
DB="${RUNNER_TEMP:-/tmp}/market.duckdb"
OUT="${RUNNER_TEMP:-/tmp}/app"
SYMBOLS="BTC/USDT,ETH/USDT,SOL/USDT"
export COPYBOT_BINANCE_MARKET_DATA=1  # adresse Binance " donnees publiques " (serveurs americains)
export PYTHONIOENCODING=utf-8

cd "$WS/moteur"
copybot data --db "$DB" fetch --exchange binance --symbols "$SYMBOLS" --timeframes 1d --since 2017-01-01T00:00:00+00:00
if [ -f "$STATE/challenger/challenger.json" ]; then
  HFROM=$(python -c "import json,sys; print(json.load(open(sys.argv[1]))['history_from'])" "$STATE/challenger/challenger.json")
  copybot data --db "$DB" fetch --exchange binance --symbols "$SYMBOLS" --timeframes 1h --since "${HFROM}T00:00:00+00:00"
fi
copybot paper update --dir "$STATE" --db "$DB"
copybot paper export --dir "$STATE" --db "$DB" --out "$OUT"
# Alertes telephone (ntfy) : seulement si le secret NTFY_TOPIC existe ; un echec d'envoi ne bloque pas l'app
OWNER="${GITHUB_REPOSITORY%%/*}"
APP_URL="https://${OWNER,,}.github.io/${GITHUB_REPOSITORY#*/}/"
copybot paper alerts --dir "$STATE" --status "$OUT/status.json" --send --app-url "$APP_URL" || echo "Alertes non envoyees."

# Journaux : branche etat (ajout seulement, jamais de reecriture forcee)
cd "$WS/etat"
git config user.name "copybot"
git config user.email "copybot@localhost"
git add -A
if ! git diff --cached --quiet; then
  git commit -q -m "Suivi fictif du $(date -u +%F)"
  git push -q origin HEAD:etat
fi

# App : branche main (on garde .github et .git, on remplace le reste par la nouvelle version)
cd "$WS/site"
git config user.name "copybot"
git config user.email "copybot@localhost"
find . -mindepth 1 -maxdepth 1 ! -name .git ! -name .github -exec rm -rf {} +
cp -R "$OUT"/. .
touch .nojekyll
git add -A
if ! git diff --cached --quiet; then
  git commit -q -m "App : suivi fictif du $(date -u +%F)"
  git push -q origin HEAD:main
fi
echo "Suivi fictif a jour, app publiee."
