# copybot 1.0

**Recherche et backtest de stratégies swing sur des cryptos au comptant, sur données réelles et avec
un protocole scientifique strict.**

> ⚠️ **Simulation uniquement.** copybot ne passe aucun ordre réel. Il ne contient aucune connexion de
> trading à un courtier et ne lit aucune clé d'API : la collecte utilise les API **publiques** des
> plateformes. Ni levier, ni vente à découvert. Rien ici n'est un conseil d'investissement, et aucun
> résultat passé ne promet un résultat futur.

---

## En bref

| | |
|---|---|
| **Données** | Bougies journalières réelles (Bybit) pour BTC/USDT, ETH/USDT et SOL/USDT, collectées via ccxt dans DuckDB, contrôlées et mises à jour automatiquement (systemd ou cron). |
| **Moteur** | Backtest bougie par bougie en `Decimal` : exécution à l'ouverture suivante, frais et slippage, stop-loss et take-profit liés, stop suiveur monotone, durée maximale, sans levier. |
| **Validation** | Fenêtres glissantes sans chevauchement, comparaison par période, coûts doublés, combinaisons voisines, protocole **pré-inscrit** et réserve finale à usage unique. |
| **Résultat v1** | **4 familles de stratégies testées, 4 rejetées.** Aucune ne bat le buy & hold hors échantillon à risque égal. Voir [Résultats](#résultats-v1--synthèse-honnête). |
| **Qualité** | 551 tests (sans réseau), `ruff` propre, `copybot doctor` pour l'état global. |

## Démarrage rapide

Prérequis : Python ≥ 3.11 (développé avec 3.12).

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[data,dashboard,dev]"

.\.venv\Scripts\copybot.exe doctor                     # diagnostic global
.\.venv\Scripts\copybot.exe data fetch --exchange bybit --symbols BTC/USDT,ETH/USDT,SOL/USDT --timeframes 1d
.\.venv\Scripts\copybot.exe data check                 # qualité des bougies
.\.venv\Scripts\copybot.exe backtest                   # buy & hold de référence
.\.venv\Scripts\copybot.exe research                   # protocole v1 complet (environ 3 minutes)
.\.venv\Scripts\python.exe -m pytest                   # toute la suite de tests
```

Sous macOS ou Linux, remplacez `.\.venv\Scripts\` par `.venv/bin/`. Le déploiement sur VPS
(mise à jour horaire des données) est décrit dans [deploy/README.md](deploy/README.md).

## Commandes

Chaque commande a une aide (`--help`). Codes de retour :
- **0** succès ;
- **1** erreur (message « ERREUR : … » sur la sortie d'erreur) ;
- **2** commande mal formée.

| Commande | Rôle |
|---|---|
| `copybot doctor [--json]` | Diagnostic en une passe : Python et dépendances, configuration, intégrité DuckDB, fraîcheur et qualité de BTC, ETH et SOL, journaux, protocole v1 (empreinte de la pré-inscription, seuils, réserve, dernier verdict). |
| `copybot data fetch [--json]` | Collecte incrémentale des bougies **clôturées** : `--exchange`, `--symbols`, `--timeframes`, `--since`. |
| `copybot data status` | Séries en base, période couverte, complétude. |
| `copybot data check [--json]` | Contrôles de qualité. Erreurs : doublon, alignement, bougie impossible. Avertissements : trou, variation extrême, volume nul, prix figé. |
| `copybot data compare` | Cohérence des rendements entre deux plateformes (corrélation, écart médian) : `--exchange-a`, `--exchange-b`, `--symbols`, `--start`, `--end`. |
| `copybot data export` | Un fichier Parquet par série. |
| `copybot backtest` | Backtest d'une stratégie : `--strategy`, `--param nom=valeur`, `--periods year\|half\|quarter\|N`, `--start`, `--end`, `--fee-pct`, `--slippage-bps`. |
| `copybot walkforward` | Fenêtres glissantes : `--grid nom=v1,v2`, `--train-bars`, `--test-bars`, `--objective sharpe\|return\|calmar`. |
| `copybot research` | Protocoles pré-inscrits : `--protocol v1` (défaut), `v2` (portefeuille multi-cycles) et `v3` (recherche large, `--stage explore\|finalize\|holdout`). Chacun refuse de tourner si sa pré-inscription a changé. |
| `copybot paper init\|update\|status\|export` | **Suivi sur l'avenir avec de l'argent FICTIF** d'une stratégie figée (par défaut le finaliste v3, 100 USDT). Rattrape les jours manqués, journal à empreintes chaînées, jamais réécrit. Aucun ordre, aucune clé. `export` prépare l'app iPhone (`app/` + `status.json`), publiée sur GitHub Pages. Travail quotidien dans le cloud GitHub, PC éteint possible : `deploy/cloud/` (ou tâche planifiée Windows : `deploy/windows/`). `paper init --challenger` ajoute en parallèle un challenger horaire NON VALIDÉ (meilleur essai v5), affiché en duel dans l'app ; ses points faibles : `docs/results/challenger_stress.md`. Carnet de bord (chaque ordre expliqué, problèmes, bilans) et `paper review` : évolution sous contrôle selon `docs/evolution_protocol.md`, rien n'est changé automatiquement. |
| `copybot exec …` | **Module d'exécution SIMULÉ** (`dry_run` par défaut, `paper`) : sessions, approbations, contrôles de risque, arrêt d'urgence, journal SQLite chaîné en ajout seul (`create`, `approve`, `revoke`, `run`, `status`, `log`, `kill`, `release`, `verify`). Aucun ordre réel possible. Voir [docs/EXECUTION_DESIGN_draft.md](docs/EXECUTION_DESIGN_draft.md). |
| `copybot check-config` | Validation de `config/settings.toml`. |
| `copybot run`, `copybot sweep-latency` | Prototype de copy trading sur signaux fictifs (voir [docs/PROTOTYPE_COPY_TRADING.md](docs/PROTOTYPE_COPY_TRADING.md)). |
| `streamlit run dashboard/app.py` | Dashboard local du prototype. |

Stratégies disponibles :
- `buy_and_hold` et `sma_cross`, qui servent de références et de contrôle du moteur ;
- `trend_ma`, `breakout`, `pullback` et `tsmom_vol`, les familles du protocole v1.

## Garanties contre les biais

Chaque garantie est assurée par le code **et** vérifiée par des tests. Le détail se trouve dans
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#5-garanties-contre-les-biais-et-où-elles-sont-testées).

- **Calculs exacts en `Decimal`**, avec des arrondis toujours prudents. Le cash ne devient jamais négatif.
- **Aucun accès au futur :**
  - la stratégie ne voit que les bougies clôturées ;
  - les indicateurs sont causaux, ce qui se vérifie en modifiant le futur ;
  - pour chacune des 19 combinaisons, remplacer tout le futur ne change aucune décision passée.
- **Exécution à l'ouverture suivante,** avec slippage et frais. Le moteur est identique, à toutes
  les décimales, à des calculs faits à la main et à une réimplémentation indépendante.
- **Stop suiveur monotone :** il ne fait que monter, et n'est relevé qu'après la bougie. Si le stop
  et le take-profit sont touchés dans la même bougie, on suppose le stop d'abord.
- **Fenêtres glissantes sans chevauchement :** les paramètres sont choisis sur l'apprentissage
  seulement, et le capital est enchaîné d'une période de test à la suivante.
- **Pré-inscription :**
  - hypothèses, grilles et seuils sont écrits **avant** les tests ;
  - les précisions ne vont qu'en annexe datée ;
  - l'empreinte SHA-256 du protocole est contrôlée par `doctor` et par les tests.
- **Réserve finale à usage unique :** elle n'est consultée que si les critères 1 à 7 sont remplis,
  et chaque consultation est journalisée dans `docs/phase3_holdout_log.md`.

## Résultats v1 : synthèse honnête

Protocole : [docs/phase3_preregistration.md](docs/phase3_preregistration.md).
Rapport complet : [docs/results/phase3_v1_research_report.md](docs/results/phase3_v1_research_report.md)
(copie versionnée de `outputs/research/phase3-protocole-v1/`).

Bybit BTC/USDT en 1d, hors échantillon du 5 juillet 2023 au 24 juin 2025 (4 périodes de test
enchaînées), frais et slippage compris :

| | Rendement | Drawdown max | Sharpe | Profit factor | Trades | Verdict |
|---|---|---|---|---|---|---|
| Buy & hold | +236,1 % | 28,1 % | 1,52 | — | — | référence |
| `trend_ma` (tendance + pente) | +44,4 % | 31,1 % | 0,67 | 1,44 | 29 | Rejetée |
| `breakout` (cassure, 1 % risqué) | +12,5 % | 6,0 % | 1,11 | 2,79 | 12 | Rejetée |
| `pullback` (repli en tendance) | +7,1 % | 14,7 % | 0,28 | 1,15 | 31 | Rejetée |
| `tsmom_vol` (momentum, taille selon la volatilité) | +78,4 % | 37,3 % | 1,04 | 1,76 | 41 | Rejetée |

**Lecture :**
- **Aucune famille ne bat le buy & hold** en Sharpe ni en Calmar (rendement annualisé rapporté au
  drawdown maximal). Elles restent toutes positives avec des coûts doublés.
- **La suroptimisation est nette :** le rendement moyen par fenêtre tombe de 93 % en apprentissage
  à 12 % en test pour `trend_ma`, et de 109 % à 17 % pour `tsmom_vol`.
- **La période de test est entièrement haussière.** L'atout attendu de ces familles, se protéger en
  marché baissier, n'a donc pas pu être mesuré.
- **La réserve finale n'a jamais été consultée,** et les seuils n'ont pas été relâchés.

**Ce verdict est un succès de la méthode, pas un échec du projet :** le protocole a fait exactement
ce qu'il devait faire, à savoir empêcher de prendre pour un avantage ce qui n'en était pas un.

La suite est le **protocole v2 multi-cycles**, **validé et figé le 7 décembre 2026** :
[docs/phase3_preregistration_v2.md](docs/phase3_preregistration_v2.md). Ses contrôles de données
sont faits (`docs/results/phase3_v2_data_checks.md`) ; le moteur de portefeuille reste à construire. Il prévoit un
historique depuis 2017, avec des marchés baissiers dans les périodes de test, un portefeuille
BTC/ETH/SOL avec un risque agrégé, une comparaison à une référence de même volatilité et une
correction pour tests multiples.

## Organisation du dépôt

```
config/settings.toml        configuration commentée (mode paper imposé)
src/copybot/
  data/                     phase 1 : ccxt, ingestion, DuckDB, qualité, intégrité
  backtest/                 phases 2-3 : moteur, indicateurs, stratégies, walk-forward, protocole
  execution/                module d'exécution simulé : contrôles, journal chaîné, sessions dry_run / paper
  doctor.py                 diagnostic global
  cli.py                    commande « copybot »
  eyes/ parser/ arms/ …     prototype de copy trading (signaux fictifs)
dashboard/app.py            dashboard Streamlit du prototype
deploy/                     script de mise à jour, timer systemd, exemple cron
docs/                       architecture, protocoles (v1 figé, brouillon v2), archive du prototype
tests/                      551 tests pytest, sans réseau
ROADMAP.md                  feuille de route et état de chaque phase
CHANGELOG.md                historique des versions
```

Les fichiers générés sont ignorés par git : `data/*.duckdb` (base locale), `outputs/` (résultats)
et `.venv/`.

## Développement

```powershell
.\.venv\Scripts\python.exe -m pytest           # 551 tests, environ 1 minute, aucun appel réseau
.\.venv\Scripts\ruff.exe check .               # lint
.\.venv\Scripts\ruff.exe format --check .      # formatage
.\.venv\Scripts\copybot.exe doctor             # état de l'installation et du protocole
```

Pour ajouter une stratégie, suivez [docs/ARCHITECTURE.md § 7](docs/ARCHITECTURE.md#7-ajouter-une-stratégie-proprement) :
- pré-inscription d'abord ;
- indicateurs causaux ;
- test de non-accès au futur ;
- et seulement ensuite, le protocole.
