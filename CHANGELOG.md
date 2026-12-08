# Historique des versions

## Non publié

### Alertes téléphone et petites fonctionnalités de l'app
- `forward/alertes.py` et `copybot paper alerts` : alertes ntfy sur les seules nouveautés (ordres,
  problèmes importants, bilan de la semaine, record, duel, revue, données en retard), au plus 6 par
  jour, jamais deux fois ; rien n'est envoyé sans `--send` ni sans le secret `NTFY_TOPIC`. Le cloud
  prévient aussi si le suivi du jour échoue.
- App : « Depuis ta dernière visite », simulateur « Et si j'avais mis… » (fictif), bouton de
  partage du résumé, prochaine mise à jour, état et historique des notifications, petit lexique.

### Suivi fictif dans le cloud GitHub (plus besoin du PC)
- `deploy/cloud/` : travail quotidien GitHub Actions (`suivi.yml`, `suivi.sh`), mise en ligne
  (`mettre_en_ligne.ps1`) et recopie des journaux sur le PC (`recuperer_etat.ps1`).
- `COPYBOT_BINANCE_MARKET_DATA=1` : Binance au comptant via `data-api.binance.vision` (adresse
  « données publiques seulement »), pour les serveurs américains. Bougies et journaux vérifiés
  identiques à ceux calculés sur le PC ; versions des bibliothèques figées.
- App : audit (bug de date du challenger, contraste, accessibilité, CSP) et nouvelles vues.

### Carnet de bord et évolution sous contrôle
- `docs/evolution_protocol.md`, figé avant le premier jour du duel (empreinte contrôlée par `doctor`) :
  types de problèmes et seuils, revue tous les 91 jours, pistes tirées d'une table fixe, règles de
  promotion et d'élimination des challengers. Le système propose, une personne décide : rien n'est
  changé automatiquement, argent fictif uniquement.
- `forward/carnet.py` : chaque ordre fictif avec sa raison, allers-retours (coût moyen pondéré,
  `Decimal`), problèmes (grosse perte, frais, vente au marché, chute, retard sur le marché, hausse
  ratée, données), bilans par semaine, statistiques. Ne touche pas au calcul des bots.
- `forward/evolution.py` et `copybot paper review` : revue écrite dans `data/forward/revues/`.
- App : onglet « Carnet » (bot principal ou challenger, compte à rebours de la revue, règles du
  duel, pistes, problèmes, semaines, ordres expliqués).

### Challenger horaire en duel (NON VALIDÉ)
- `forward/challenger.py` et `copybot paper init --challenger` : le meilleur essai v5 suivi en argent
  fictif à côté du finaliste v3 (journal à empreintes chaînées, jours vérifiés à chaque mise à jour,
  chauffe fixe pour un calcul déterministe). `doctor` contrôle aussi ce journal.
- App : carte duel (deux courbes, qui mène, derniers ordres du challenger).
- Tâche quotidienne : télécharge aussi les bougies 1h.
- `scripts/stress_challenger.py` → `docs/results/challenger_stress.md` : années, pire passage,
  bootstrap, une crypto à la fois, frais, réglages voisins, filtre BTC, exécution plus dure, date de
  départ. Période de développement seulement ; diagnostic, pas de réglage.

### Protocole v5 : day trading avec ordres limites
- Pré-inscription figée avant tout essai (`docs/phase3_preregistration_v5.md`) : ordres limites
  exécutés seulement si le prix passe strictement au-delà, sinon annulés (entrée) ou vendus au marché
  (sortie) ; frais 0,075 % (Binance avec BNB). Moteur `backtest/intraday_limit.py`.
- Verdict : 45 essais, **aucun finaliste** (186 essais comptés). Le meilleur, croisement de moyennes
  horaires avec filtre BTC, remplit F2 à F6 (p = 0,034) mais échoue au Sharpe dégonflé (0,03).

### Protocole v4 : day trading et nouvelles idées
- Pré-inscription figée avant tout essai (`docs/phase3_preregistration_v4.md`) ; annexe A1 : le
  registre v3 compte 58 essais (et non 77), N = 141 conservé, le choix le plus sévère.
- Historique Binance 1h et 15m depuis 2019 ; moteur intraday (`backtest/intraday.py`, comptabilité en
  `Decimal`, exécution à l'ouverture suivante) ; `copybot research --protocol v4` ; contrôle `doctor`.
- Verdict : 45 essais, **aucun finaliste**. Le day trading au comptant est détruit par les frais ;
  le croisement de moyennes horaires avec filtre BTC brille sur le passé mais échoue au contrôle du
  hasard (DSR 0,01, p = 0,065). Réserve entrevue non lue.
- App : bilans semaine / mois / début, records, barres mensuelles bot contre marché.

### App iPhone du suivi fictif
- `copybot paper export` (`forward/export.py`) écrit `status.json` : solde, courbe contre « acheter et
  garder », positions, signal du jour expliqué, ordres fictifs, santé du journal. Garde-fou : rien
  n'est écrit si la valeur finale diffère du journal.
- `app/` : app web installable sur iPhone (thème sombre, hors ligne, aucun CDN, aucune clé).
- `deploy/windows/publier_app.ps1` : publication sur GitHub Pages, appelée par la tâche quotidienne.
- `run_allocation` accepte `on_order` (rappel par ordre, résultats identiques, testé). Conséquence :
  l'empreinte du code figée avec le finaliste v3 ne correspond plus (réserve finale déjà lue, aucun
  effet sur le verdict) ; le suivi fictif a été réinitialisé avant son premier jour (début le 9 décembre 2026).

### Protocole v2 (en cours)
- Pré-inscription validée et figée le 7 décembre 2026 (`docs/phase3_preregistration_v2.md`), avec
  l'annexe A1 sur les règles du moteur de portefeuille. Son empreinte est contrôlée par `doctor`.
- Étape 1 : historique Binance depuis 2017 et contrôle de cohérence avec Bybit (`copybot data compare`).
- Étape 2 : moteur de portefeuille multi-actifs (`backtest/portfolio.py`) :
  - taille selon le risque (0,5 %), risque ouvert plafonné à 1,5 %, plafonds d'exposition ;
  - priorité BTC, puis ETH, puis SOL ; calendrier commun aux paires ;
  - identique au moteur v1 sur une seule paire.
- Étape 3 : statistiques et références (`backtest/inference.py`, `backtest/references.py`), règles
  précisées dans l'annexe A2 avant tout test :
  - bootstrap par blocs apparié (critère 1), vérifié contre un calcul lent jour par jour, et dont
    le taux de fausse alerte sans avantage réel est mesuré (environ 8 % au seuil de 10 %) ;
  - Sharpe dégonflé (critère 9), qui retrouve l'exemple publié par Bailey et López de Prado (0,9004) ;
  - B&H panier rééquilibré chaque mois avec les mêmes coûts, version à volatilité égale, régimes.
- Étape 4 : `copybot research --protocol v2` (`backtest/research_v2.py`), déroulement précisé dans
  l'annexe A3 avant toute exécution :
  - refus si la pré-inscription a changé ou si une valeur du protocole est modifiée ;
  - les bougies de la réserve ne sont lues que si les critères 1 à 9 sont remplis, une fois par famille.
- Recherche v2 lancée le 7 décembre 2026 : **les 4 familles sont rejetées**, la réserve v2 n'a pas
  été lue (`docs/results/phase3_v2_research_report.md`).

### Suivi fictif sur l'avenir
- `copybot paper init|update|status` (`forward/`) : suivi quotidien d'une stratégie figée avec de
  l'argent fictif, rattrapage des jours manqués, journal à empreintes chaînées, arrêt si un jour déjà
  inscrit change (données corrigées ou code modifié), alerte si les données sont en retard.
- Tâche planifiée Windows gratuite (`deploy/windows/`) et contrôle « Suivi fictif » dans `doctor`.
- Suivi démarré le 8 décembre 2026 : finaliste v3, 100 USDT fictifs, début le 9 décembre 2026.

### Protocole v3 (en cours)
- Pré-inscription figée le 7 décembre 2026 (`docs/phase3_preregistration_v3.md`) : recherche large,
  chaque essai compté dans un registre à empreintes chaînées (`backtest/trials.py`).
- Moteur d'allocation et 7 familles déclarées (`backtest/allocation.py`), étapes `explore`, `finalize`
  et `holdout` de `copybot research --protocol v3` (`backtest/research_v3.py`), contrôles `doctor`.
- 58 essais (77 avec la v2) ; un finaliste gelé : `vol_target(base=btc_filter(n=50), target=0.3)`.
  Réserve finale lue une seule fois (déc. 2025 → nov. 2026) : +6,5 %, Sharpe 0,39 < 0,5 → **Rejetée**
  (le panier perd 41 % sur la même année).

### Module d'exécution, étape A (SIMULATION UNIQUEMENT)
- `copybot exec` : sessions `dry_run` (par défaut) et `paper`, approbations (paper seulement, avec
  auteur, motif et expiration), contrôles de risque (`execution/gate.py`), arrêt d'urgence manuel et
  automatique.
- Journal `data/execution.sqlite` :
  - SQLite en WAL, **en ajout seul** (déclencheurs SQL anti-modification et anti-suppression) ;
  - **chaînage SHA-256** vérifié ligne à ligne (`copybot exec verify`, `copybot doctor`).
- Chaque bougie est journalisée : déclencheur, évaluation (valeurs des indicateurs), décision (chaque
  contrôle), ordre, exécutions.
- **Parité stricte avec le moteur de backtest**, testée pour 6 stratégies, en un passage et en plusieurs.
- **Protection de la réserve finale v1 :** aucun rejeu de sa période sur les séries du protocole.
- **Moteur :** point de décision optionnel `decide`, relevé `fill_events`, `decide_on_last` ;
  comportement par défaut inchangé.
- **Aucun adaptateur de courtier :** modes `demo` et `live` hors périmètre et refusés.
- 551 tests.

## 1.0.0 — 30 novembre 2026

Première version stable. Simulation uniquement : aucun ordre réel, aucune clé de courtier.

### Données (phase 1)
- Collecte incrémentale de bougies réelles via ccxt (API publiques, `enableRateLimit=True`,
  nouvelles tentatives espacées, aucune clé), stockage DuckDB en UTC, écriture idempotente.
- Contrôles de qualité : erreurs (bougie rejetée) et avertissements (trou, variation extrême,
  volume nul, prix figé). Correction : affichage d'une variation extrême avec son signe.
- **Nouveau :** `CandleStore.integrity()` (doublons, valeurs manquantes, bougies impossibles,
  alignement des horodatages).
- **Nouveau :** journal structuré `copybot data fetch --json` et `copybot data check --json`.
- Déploiement : `deploy/update_data.sh` (verrou `flock`, journal JSON, diagnostic final), timer
  systemd horaire, exemple cron.

### Moteur de backtest (phase 2)
- Moteur bougie par bougie en `Decimal` :
  - exécution à l'ouverture suivante, frais différents pour les ordres au marché et le
    take-profit, slippage ;
  - stop-loss et take-profit liés, stop suiveur monotone, sortie sur durée maximale ;
  - taille par fraction du cash ou par risque fixe, bougies d'échauffement.
- Validation : buy & hold et `sma_cross` identiques à des calculs faits à la main et à une
  réimplémentation indépendante. Correction : dépassement de 1e-8 du cash dû à l'arrondi des frais.
- Fenêtres glissantes et comparaison par période.

### Recherche (phase 3)
- Indicateurs causaux en `Decimal`, `RaiseStop`, et les 4 familles pré-inscrites (19 combinaisons).
- `copybot research` : courbe enchaînée hors échantillon, 8 critères, verdict, réserve à usage unique.
- **Verdict v1 : les 4 familles sont rejetées.** Réserve finale intacte, seuils inchangés.
- **Brouillon** du protocole v2 multi-cycles (`docs/phase3_preregistration_v2_draft.md`), non validé.

### Outils et qualité
- **Nouveau :** `copybot doctor` (diagnostic global, `--json`, code 1 en cas d'échec), qui contrôle
  notamment l'empreinte SHA-256 de la pré-inscription v1.
- **Nouveau :** `copybot --version`. Messages d'erreur harmonisés (« ERREUR : … », sans trace Python).
  Sortie coupée par le lecteur (par exemple `| head`) gérée proprement.
- Linter et formateur `ruff` configurés ; tout le code est conforme.
- 499 tests, sans réseau.
- Documentation : README v1.0, `docs/ARCHITECTURE.md`. Le README du prototype de copy trading est
  archivé dans `docs/PROTOTYPE_COPY_TRADING.md`.

## 0.x — prototype

Prototype éducatif de copy trading sur signaux fictifs, étude de l'impact de la latence et modèle
« source informée ». Voir `docs/PROTOTYPE_COPY_TRADING.md`.
