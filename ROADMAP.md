# Feuille de route : du prototype au bot de trading crypto

> **Version 1.0.0 (30 novembre 2026)** : phases 1 et 2 terminées (la phase 1 attend encore ses 7 jours
> sur VPS), protocole v1 de la phase 3 exécuté (aucune stratégie retenue), brouillon du protocole v2
> dans `docs/phase3_preregistration_v2_draft.md`. Voir `CHANGELOG.md`.

Ce document est la référence du projet, de la phase 0 jusqu'au trading réel. Chaque phase se termine
par une **condition de passage** : si elle n'est pas remplie, on corrige ou on s'arrête. On ne passe
jamais à la suite « pour voir ».

> **Principe directeur :** le bot cherche des situations à **espérance positive**, pas des certitudes.
> Un avantage se prouve sur des données jamais vues, frais compris. Il est possible qu'aucune
> stratégie ne passe la phase 3 : dans ce cas, on s'arrête **sans avoir engagé d'argent**.

---

## Choix de la phase 0 (validés)

| Sujet | Choix | Conséquences |
|---|---|---|
| Marché | **Crypto, au comptant**, via `ccxt` | Marché ouvert 24 h/24, 7 j/7, sans clôture. Paires cotées en stablecoin (ex. `BTC/USDT`). **Pas de futures, pas de marge, pas de levier.** |
| Horizon | **Swing** : positions de plusieurs jours à plusieurs semaines | Bougies de 4 h et d'un jour pour décider, d'une heure pour le suivi. Peu de trades, donc les frais pèsent moins, mais chaque trade compte davantage. |
| Hébergement | **Petit VPS** | Le bot tourne en continu. Il faut un redémarrage automatique, une surveillance et des alertes, et les secrets ne quittent jamais le serveur. |
| Données | **Gratuites** : API publiques des plateformes via `ccxt` | Aucune clé nécessaire pour l'historique. Il faut respecter les limites de requêtes (`enableRateLimit=True`) et vérifier soi-même la qualité. |
| Courtier | **Plateforme existante, avec API et compte démo** | Les phases 5 (démo) et 6 (réel) se feront dessus. Il faudra vérifier qu'elle permet les ordres stop et take-profit liés (OCO) au comptant. Sinon, le bot gérera la sortie lui-même, ce qui est moins sûr : les stops ne seraient plus actifs si le bot s'arrête. |

---

## Garde-fous

### Déjà en place (prototype)
- **Mode simulation imposé** par la config, le pipeline et le courtier fictif.
- **Pas de levier :**
  - le coût d'un ordre est calculé au pire, slippage et frais inclus ;
  - le cash des ordres en attente est réservé ;
  - le cash est revérifié au moment de l'exécution et ne peut jamais devenir négatif.
- **Pas de vente à découvert :** on ne vend jamais plus que ce qu'on détient, et ce contrôle existe à quatre niveaux.
- **Refuser plutôt que deviner :** tout signal ambigu est refusé, avec sa raison.
- **Limites :** taille par position, montant par ordre, nombre d'ordres par jour, arrêt d'urgence en cas de drawdown.
- **Journal d'audit en ajout seul**, et simulations reproductibles grâce à la graine.
- **Configuration protégée :** les clés `leverage`, `margin`, `short`, `api_key`, `secret`, `password` et `token` y sont interdites.

### À ajouter avant tout argent réel
- **Secrets hors du code et de la config :**
  - les clés vont dans un fichier `.env` sur le VPS, ignoré par git, et c'est **vous** qui les saisissez ;
  - sur la plateforme, les clés ont **le retrait désactivé**, la permission de trading au comptant uniquement, et la restriction à l'adresse IP du VPS si elle est proposée.
- **Passage en réel manuel et volontaire :** un réglage plus une confirmation explicite. Par défaut, tout est en démo. Claude ne passe aucun ordre réel lui-même.
- **Sorties enregistrées chez la plateforme :** chaque entrée est accompagnée d'un stop-loss et d'un take-profit. Ils restent actifs même si le VPS tombe.
- **Risque par trade :** la taille de chaque position est calculée pour perdre au plus 0,5 à 1 % du capital si le stop est touché.
- **Limites de perte :** par jour, par semaine et au total, avec arrêt d'urgence.
- **Exposition :** plafond par actif et entre actifs corrélés. En crypto, presque tout est corrélé au bitcoin.
- **Arrêt automatique en cas d'anomalie :** données en retard ou manquantes, plateforme indisponible, écart entre les positions attendues et réelles, erreurs répétées.
- **Rapprochement régulier** des soldes et des ordres ouverts entre le bot et la plateforme.
- **Alertes sur téléphone** (Telegram ou e-mail) pour chaque trade, chaque arrêt et chaque anomalie.

---

## Les 7 phases

### Phase 0 : choix de départ ✅
Marché, horizon, hébergement, données et courtier sont choisis (voir plus haut).
**Condition :** compte démo disponible. ✅

### Phase 1 : vraies données et base de données ✅ *code terminé, validation sur VPS à faire*
**Objectif :** un historique propre, en UTC et vérifié, qui se met à jour tout seul.
- Un client `ccxt` avec `enableRateLimit=True`, de nouvelles tentatives espacées en cas d'erreur réseau ou de limite de requêtes, et **aucune clé** (données publiques uniquement).
- Le téléchargement de l'historique page par page, puis des mises à jour qui reprennent à la dernière bougie connue.
- On n'enregistre jamais une bougie encore en cours.
- Le stockage dans **DuckDB**, un seul fichier `data/market.duckdb` :
  - la clé unique (plateforme, paire, unité de temps, horodatage) empêche les doublons ;
  - une nouvelle écriture remplace l'ancienne bougie au lieu de la dupliquer ;
  - l'export en Parquet reste possible.
- **Contrôles de qualité :**
  - doublons ;
  - horodatages qui ne tombent pas pile sur l'unité de temps ;
  - bougies manquantes ;
  - bougies incohérentes (haut inférieur au corps, prix nuls ou négatifs, volume négatif) ;
  - variations aberrantes, détectées par une méthode robuste aux extrêmes (MAD) ;
  - volume nul ;
  - prix figés.
- **Règle de traitement :**
  - une bougie **invalide** est rejetée et journalisée ;
  - une bougie **suspecte** est conservée mais signalée, car une forte variation peut être réelle en crypto.
- Les commandes `copybot data fetch`, `copybot data status`, `copybot data check` et `copybot data export`.
- Des tests unitaires **sans aucun appel réseau** : une fausse plateforme et le blocage des connexions pendant les tests.

**Avancement :**
- ✅ Code et tests (42 tests sans réseau).
- ✅ Première vraie collecte : BTC/USDT en 1d sur Bybit, depuis le 5 juillet 2021 (1 968 bougies,
  complétude 100 %, aucune erreur). Kraken a été écarté pour l'historique : son API ne fournit que
  les 720 dernières bougies.
- ✅ Automatisation prête : `deploy/update_data.sh`, avec un timer systemd horaire ou cron (voir `deploy/README.md`).
- ⏳ Choisir la plateforme définitive (`[data] exchange`), puis lancer les **7 jours de mises à jour
  automatiques sur le VPS**.

**Condition :**
- plusieurs années d'historique (1 h, 4 h et 1 jour) pour les paires choisies ;
- aucune bougie invalide en base ;
- des trous expliqués ;
- une mise à jour automatique sur le VPS pendant **7 jours sans intervention**.

### Phase 2 : moteur de backtest réaliste ✅ *terminée*

**Avancement :**
- ✅ Moteur bougie par bougie en `Decimal` (`copybot backtest`) :
  - décision à la clôture, exécution à l'ouverture suivante ;
  - stop-loss et take-profit liés ;
  - un saut de prix sous le stop est exécuté au prix d'ouverture ;
  - si le stop et le take-profit sont touchés dans la même bougie, on suppose le stop d'abord ;
  - frais différents pour les ordres au marché et pour le take-profit, slippage ;
  - quantités arrondies vers le bas, montant minimal par ordre, jamais de cash négatif ;
  - taille par fraction du cash ou par risque fixe.
- ✅ Validation : buy & hold sur Bybit BTC/USDT en 1d. Le résultat est **identique au calcul fait à
  la main** (18 124,72 USDT pour 10 000, soit +81,25 % net contre +81,79 % brut), et 37 tests sans réseau.
- ✅ Stop suiveur (relevé seulement après chaque bougie), sortie sur durée maximale, stop et
  take-profit en % du prix réellement obtenu, bougies d'échauffement des indicateurs.
- ✅ Stratégie de contrôle `sma_cross` (croisement de moyennes mobiles) vérifiée de deux façons :
  - **à la main**, sur une série courte dont chaque moyenne est calculée dans le test ;
  - **par une réimplémentation indépendante**, identique au moteur à toutes les décimales sur 3
    séries aléatoires et sur Bybit (réglages 20/50, 10/30 et 50/200).
  - Elle a révélé un vrai bug, corrigé : une entrée était refusée pour un dépassement de 1e-8 dû à
    l'arrondi des frais.
- ✅ Validation en fenêtres glissantes (`copybot walkforward`) :
  - les paramètres sont choisis sur la période d'apprentissage seulement ;
  - les périodes de test se suivent sans se chevaucher, et le capital passe de l'une à l'autre ;
  - la comparaison au buy & hold porte sur les mêmes périodes.
- ✅ Comparaison par périodes (`copybot backtest --periods year|half|quarter|N`).

**Premier constat sur Bybit BTC/USDT 1d (contrôle, pas une stratégie candidate) :**
- grille de 9 réglages, 2 ans d'apprentissage et 6 mois de test, de juillet 2023 à juin 2026 ;
- les réglages retenus gagnaient en moyenne **+117 %** en apprentissage, mais seulement **+6,3 %** en
  test : c'est le signe typique de la suroptimisation ;
- hors échantillon : **+29,7 %** (drawdown maximal 39,6 %) contre **+97,6 %** pour le buy & hold
  (drawdown maximal 51,5 %).
C'est exactement ce que la phase 3 devra éviter.

**Condition de passage :** remplie. Le moteur retrouve exactement des résultats calculés
indépendamment (buy & hold et croisement de moyennes).
- Brancher le courtier fictif, le module de risque et les métriques existants sur les bougies de la base.
- Ajouter :
  - le **take-profit** ;
  - les **ordres liés** (stop et take-profit, le premier touché annule l'autre) ;
  - les **frais réels** de la plateforme (frais « maker » quand l'ordre attend dans le carnet, frais « taker » quand il est exécuté tout de suite) ;
  - le spread ;
  - le slippage.
- Se protéger contre les pièges :
  - utiliser une information du futur (une décision ne voit que les bougies **clôturées**) ;
  - le biais du survivant (paires retirées de la cote) ;
  - la suroptimisation des paramètres.
- Valider en **fenêtres glissantes** : on règle la stratégie sur une période, puis on la teste sur la suivante, qu'elle n'a jamais vue.
- Comparer sur plusieurs périodes et plusieurs tirages, avec l'écart apparié déjà construit.

**Condition :** le moteur retrouve exactement des résultats connus, par exemple acheter et garder, ou une stratégie triviale calculée à la main.

### Phase 3 : recherche de stratégies (la plus importante) ❌ *protocoles v1 et v2 : aucune stratégie retenue*

**Avancement :**
- ✅ Protocole pré-inscrit avant tout test : `docs/phase3_preregistration.md`. Les précisions
  d'implémentation sont en annexe A1, sans aucun changement de règle.
- ✅ Données ETH/USDT et SOL/USDT (Bybit, 1d) téléchargées et contrôlées.
- ✅ Indicateurs en `Decimal` vérifiés à la main et causaux : moyenne mobile, ATR et RSI de Wilder,
  plus haut et plus bas sur N jours, rendement, volatilité réalisée.
- ✅ Stop relevable (`RaiseStop`), qui ne peut que monter.
- ✅ Les 4 familles (`trend_ma`, `breakout`, `pullback`, `tsmom_vol`), soit 19 combinaisons. Pour
  chacune, un test vérifie que modifier tout le futur ne change aucune décision passée.
- ✅ `copybot research` : fenêtres glissantes, courbe enchaînée hors échantillon, coûts doublés,
  combinaisons voisines, comparaison par année, les 8 critères et le verdict. La réserve finale n'est
  consultée qu'une fois par famille, et seulement si les critères 1 à 7 sont remplis.
- ✅ `copybot research` lancé le 29 novembre 2026, protocole conforme
  (`outputs/research/phase3-protocole-v1/research_report.md`).

**Verdict : aucune famille retenue, aucune prometteuse. Les 4 sont rejetées.**

| Hors échantillon (5 juillet 2023 → 24 juin 2025) | Rendement | Drawdown max | Sharpe | Profit factor | Trades |
|---|---|---|---|---|---|
| Buy & hold | +236,1 % | 28,1 % | 1,52 | — | — |
| `trend_ma` | +44,4 % | 31,1 % | 0,67 | 1,44 | 29 |
| `breakout` | +12,5 % | 6,0 % | 1,11 | 2,79 | 12 |
| `pullback` | +7,1 % | 14,7 % | 0,28 | 1,15 | 31 |
| `tsmom_vol` | +78,4 % | 37,3 % | 1,04 | 1,76 | 41 |

- **Critère 1 (Sharpe supérieur au buy & hold) et critère 5 (Calmar) :** aucune famille ne les remplit.
- **Réserve finale : jamais consultée**, aucune famille n'étant éligible. Elle reste donc disponible.
- **Suroptimisation nette :** rendement moyen par fenêtre en apprentissage contre en test,
  de 93 % à 12 % (`trend_ma`), de 109 % à 17 % (`tsmom_vol`), de 36 % à 2 % (`pullback`).
- **Limite majeure :** la période hors échantillon est entièrement haussière. L'avantage attendu
  de ces familles, c'est-à-dire se protéger en marché baissier (2022), n'a pas pu y être mesuré.

**Condition de passage : NON remplie.** On ne passe pas à la phase 4. Les seuils ne sont pas relâchés.

**Protocole v2 multi-cycles : validé et figé le 7 décembre 2026** (`docs/phase3_preregistration_v2.md`).
- **Décisions :** Binance en USDT depuis 2017 ; BTC, ETH et SOL ; les 10 critères du brouillon tels
  quels ; 0,5 % de risque par trade et 1,5 % au total.
- **Mêmes stratégies :** les 4 familles et les 19 combinaisons de la v1, sans changement.
- **Réserve v2 :** 1er décembre 2025 → 30 novembre 2026, jamais consultée.
- **Avancement (section 5) :**
  - ✅ **Étape 1 :** historique Binance collecté (complétude 100 %, aucune erreur) et cohérence avec
    Bybit validée (corrélation ≥ 0,99986, écart médian ≤ 2,03 pb). Voir `docs/results/phase3_v2_data_checks.md`.
  - ✅ **Étape 2 :** moteur de portefeuille multi-actifs (`backtest/portfolio.py`). Règles précisées
    dans l'annexe A1 du protocole, avant tout test. Il est **identique au moteur v1** sur une paire
    (6 stratégies). Les règles du portefeuille sont vérifiées par des calculs faits à la main :
    taille selon le risque, plafond de 1,5 %, plafonds d'exposition, priorité, calendrier. Le
    non-accès au futur est vérifié sur 3 paires.
  - ✅ **Étape 3 :** bootstrap par blocs, Sharpe dégonflé, références, régimes (`backtest/inference.py`,
    `backtest/references.py`). Règles précisées dans l'annexe A2, avant tout test. Le Sharpe dégonflé
    retrouve l'exemple publié (0,9004) ; le bootstrap est vérifié contre un calcul lent et son taux
    de fausse alerte est mesuré (environ 8 % au seuil de 10 %).
  - ✅ **Étape 4 :** `copybot research --protocol v2` (`backtest/research_v2.py`). Déroulement précisé
    dans l'annexe A3, avant toute exécution. La commande refuse de tourner si la pré-inscription a
    changé, et ne lit les bougies de la réserve que si les critères 1 à 9 sont remplis.
- **Recherche v2 lancée le 7 décembre 2026, protocole conforme** (`docs/results/phase3_v2_research_report.md`).

**Verdict v2 : aucune famille retenue, aucune prometteuse. Les 4 sont rejetées. Réserve v2 non lue.**

| Hors échantillon (17 août 2019 → 8 août 2025, 12 périodes) | Rendement | DD max | Sharpe | Profit factor | Trades |
|---|---|---|---|---|---|
| B&H panier | +2 365 % | 81,5 % | 1,11 | — | — |
| `trend_ma` | +23,2 % | 4,6 % | 0,92 | 1,81 | 192 |
| `breakout` | +112,4 % | 6,7 % | 1,49 | 4,43 | 86 |
| `pullback` | −3,2 % | 4,8 % | −0,34 | 0,80 | 155 |
| `tsmom_vol` | +34,5 % | 4,8 % | 1,17 | 2,00 | 295 |

- **Critère 1 (Sharpe contre le panier à volatilité égale) :** aucune famille. `breakout` a un
  Sharpe un peu plus haut que sa référence (1,49 contre 1,40), mais l'écart peut venir du hasard
  (p = 0,34, il faudrait < 0,10).
- **Critère 9 (Sharpe dégonflé ≥ 0,90) :** aucune famille. Le plus proche est `breakout` (0,88).
- **Critère 7 (régimes) :** aucune famille. Les stratégies perdent très peu en marché baissier
  (2 périodes), mais ne prennent pas 30 % du gain du panier en marché haussier (+5 844 % composés).
  Avec 0,5 % de risque par trade, l'exposition reste faible : la règle était hors de portée.
- **Ce qui tient :** drawdowns de 5 à 7 % contre 81 % pour le panier, coûts ×2 et ×3 encore
  positifs, combinaisons stables, sauf pour `pullback`, rejetée sur presque tout.

**Condition de passage : NON remplie.** On ne passe pas à la phase 4. Les seuils ne sont pas relâchés.

**Protocole v3 « recherche large, chaque essai compté » : écrit et figé le 7 décembre 2026**
(`docs/phase3_preregistration_v3.md`).
- Stratégies d'allocation sur le panier BTC, ETH, SOL (`backtest/allocation.py`), registre d'essais
  infalsifiable (`docs/results/phase3_v3_trials.jsonl`), Sharpe dégonflé avec N = tous les essais.
- ✅ Exploration : 58 configurations inscrites ; N = 77 avec les 19 essais v2.
- ✅ Critères F1 à F6 et gel (`docs/phase3_v3_finalists.md`, rapport `docs/results/phase3_v3_report.md`) :
  **un seul finaliste**, `vol_target(base=btc_filter(n=50), target=0.3)` : panier investi seulement
  quand BTC est au-dessus de sa moyenne sur 50 jours, poids réduits si la volatilité dépasse 30 %.
  Sur le développement (17 août 2019 → 30 novembre 2025) : Sharpe 1,76 contre 0,96 pour le panier à
  volatilité égale (p = 0,009), Sharpe dégonflé 0,961, drawdown 32 % contre 85 % pour le panier.
- ✅ **Réserve finale (1er décembre 2025 → 30 novembre 2026) lue une seule fois le 7 décembre 2026**
  (`docs/phase3_v3_holdout_log.md`) : rendement **+6,5 %**, drawdown 18,5 %, Sharpe **0,39**.
  H1 ✓, H2 ✗ (Sharpe < 0,5), H3 ✓, H4 ✓. **Verdict : Rejetée.**
  Sur la même année, le B&H panier perd 41 % (drawdown 50 %) : la protection a fonctionné, mais le
  seuil de Sharpe fixé à l'avance n'est pas atteint, et on ne le relâche pas.

**Verdict v3 : aucune stratégie validée pour la démo.** La réserve v3 est consommée.
- **Familles à tester en swing :**
  - suivi de tendance (croisements et canaux) ;
  - cassure de range ;
  - momentum : acheter les actifs les plus forts parmi les paires suivies ;
  - retour à la moyenne dans les phases sans tendance ;
  - filtre de régime : tendance ou range, volatilité haute ou basse, bitcoin au-dessus ou en dessous de sa moyenne longue.
- **Sorties :** stop-loss et take-profit basés sur la volatilité (ATR), stop suiveur et durée maximale de position.
- **Protocole :**
  - l'hypothèse est écrite **avant** le test ;
  - peu de paramètres ;
  - la période de validation n'est consultée qu'une fois ;
  - au moins 200 trades, sur plusieurs paires et plusieurs régimes de marché.
- **Critères de passage**, mesurés sur des données jamais vues, frais compris :
  - ratio de Sharpe supérieur à 1 ;
  - drawdown maximal inférieur à 15–20 % ;
  - profit factor supérieur à 1,3 ;
  - meilleur qu'acheter et garder le bitcoin, à risque égal.

**Condition :** au moins une stratégie remplit **tous** ces critères. **Sinon : arrêt ou changement d'approche, sans argent engagé.**

**Protocole v4, day trading (8 décembre 2026) : aucune stratégie retenue.** 45 configurations en
bougies 1h et 15m (`docs/phase3_preregistration_v4.md`, rapport `docs/results/phase3_v4_report.md`) :
- le vrai day trading (plages horaires, retour à la moyenne, cassure du jour revendue avant minuit)
  perd presque tout à cause des frais (souvent −70 % à −99 % sur 2019-2025) ;
- le croisement de moyennes horaires avec filtre BTC fait +1 900 % à +2 600 % sur le passé, mais
  échoue au contrôle du hasard (Sharpe dégonflé 0,01 avec 141 essais comptés ; p = 0,065 contre le
  panier à volatilité égale, seuil 0,05) ;
- aucun finaliste : la réserve entrevue n'est pas lue.

**Protocole v5, ordres limites (8 décembre 2026) : aucune stratégie retenue.** Mêmes 45
configurations, ordres limites prudents et frais 0,075 % (`docs/phase3_preregistration_v5.md`) :
- les coûts plus bas changent beaucoup : la cassure du jour revendue avant minuit devient positive
  dans les 12 configurations (médiane +208 % contre +82 % en v4), le retour à la moyenne passe de
  −58 % à +5 % ;
- le croisement de moyennes horaires avec filtre BTC remplit F2 à F6 (p = 0,034) mais échoue au
  Sharpe dégonflé (0,03 pour 0,95 exigé, 186 essais comptés) ;
- aucun finaliste : la réserve entrevue n'est pas lue.

**Challenger en duel (8 décembre 2026), NON VALIDÉ.** Le meilleur essai v5 (`ema_cross` 24/96, 1h,
filtre BTC, ordres limites, 0,075 %) est suivi en argent fictif à côté du finaliste v3, figé, à
partir du 9 décembre 2026 (`copybot paper init --challenger`). Stress-tests sur la période de
développement seulement (`scripts/stress_challenger.py`, `docs/results/challenger_stress.md`) :
diagnostic de ses points faibles, jamais utilisé pour le régler.

**Carnet de bord et évolution sous contrôle (8 décembre 2026).** Chaque ordre fictif est noté avec
sa raison et son résultat ; les problèmes et les bilans de la semaine sont dans l'app. Tous les 91
jours (première revue le 10 mars 2027), `copybot paper review` propose des pistes tirées d'une table
fixe et mesure les règles de promotion (182 jours, 30 allers-retours, P1 à P3) et d'élimination
(E1, E2) : `docs/evolution_protocol.md`. Une piste ne devient un challenger qu'avec l'accord de
l'utilisateur, écrite avant tout essai et comptée dans N.

### Phase 4 : gestion du risque complète ⏳ *fondations en place (simulation)*

**Avancement (étape A du module d'exécution, simulation uniquement) :** `copybot exec` avec
`dry_run` et `paper` :
- contrôles de risque avant ordre : approbation, risque au stop, exposition, ordres et pertes sur
  24 h, drawdown, délai, écart de prix ;
- arrêt d'urgence manuel et automatique ;
- journal SQLite chaîné en ajout seul ;
- parité stricte avec le backtest.

Conception : `docs/EXECUTION_DESIGN_draft.md`. Les étapes B (démo) et C (réel) ne sont pas construites.

- Taille des positions selon le risque (perte maximale fixe si le stop est touché).
- Limites de perte par jour, par semaine et au total ; plafonds d'exposition et de corrélation.
- Arrêts automatiques en cas d'anomalie, et rapprochement des positions avec la plateforme.
- Tests de pannes simulées : coupure réseau, ordre rejeté, données en retard, redémarrage du VPS au milieu d'un trade.

**Condition :** chaque garde-fou est couvert par un test qui le déclenche.

### Suivi sur l'avenir avec de l'argent fictif ✅ *en place depuis le 8 décembre 2026*
- `copybot paper` suit le finaliste v3 figé, `vol_target(base=btc_filter(n=50), target=0.3)`, avec
  100 USDT fictifs à partir du **9 décembre 2026**, sur les vrais prix de clôture de Binance.
- App iPhone (`copybot paper export`, `app/`, GitHub Pages) : solde, courbe, positions, ordres et
  santé du suivi fictif, mise à jour par la tâche quotidienne.
- Gratuit : tâche planifiée Windows (`deploy/windows/`), rattrapage des jours manqués, journal à
  empreintes chaînées jamais réécrit, contrôle dans `doctor`.
- Ce suivi ne valide rien à lui seul : il faudra un protocole écrit à l'avance avant d'en tirer une
  conclusion (au moins 6 à 12 mois).

### Phase 5 : démo sur données réelles (2 à 3 mois minimum)
- Le bot tourne sur le VPS et passe ses ordres sur le **compte démo**.
- Il est relancé automatiquement en cas d'arrêt, envoie des alertes et produit un rapport chaque semaine.
- Comparaison chaque semaine : résultats démo contre résultats attendus du backtest.

**Condition :** des résultats dans la fourchette attendue et aucun incident technique non maîtrisé.

### Phase 6 : réel avec un petit capital (3 mois)
- **Vous** activez le mode réel (réglage plus confirmation), avec un capital que vous pouvez vous permettre de perdre entièrement.
- Des limites strictes, des sorties enregistrées chez la plateforme et des clés sans droit de retrait.

**Condition :** trois mois cohérents avec la phase 5 avant toute augmentation de capital.

### Phase 7 : amélioration continue
- Détection de la dégradation des stratégies : une stratégie qui fonctionnait peut cesser de fonctionner.
- Ajout prudent de nouvelles stratégies.
- Réintégration du copy trading **uniquement** s'il prouve une valeur réelle avec le même protocole.

---

## Résultat visé

Un bot qui, sur le VPS :
1. **met à jour** en continu une base de vraies données crypto vérifiées ;
2. **analyse** le marché à chaque clôture de bougie avec des stratégies validées, et attribue un score aux opportunités ;
3. **n'entre que** si l'opportunité dépasse le seuil **et** si le risque le permet ;
4. **passe un ordre complet** : l'entrée, plus le stop-loss et le take-profit enregistrés chez la plateforme, avec une taille calculée selon le risque ;
5. **se surveille** : il compare réel et attendu, s'arrête seul en cas d'anomalie et vous alerte ;
6. **trace** chaque décision avec sa raison et l'affiche dans le dashboard.

**Durée réaliste :** 4 à 6 mois avant le premier euro réel. C'est voulu : la plupart des traders qui
perdent ont sauté les phases 2, 3 et 5.
