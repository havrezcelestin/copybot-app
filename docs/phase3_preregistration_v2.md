# Phase 3 — Protocole v2 multi-cycles : PRÉ-INSCRIPTION

**Validé le 7 décembre 2026, AVANT tout téléchargement de l'historique long et AVANT tout test.**
Ce document fige les données, le portefeuille, la méthode, les critères et les verdicts. Toute
précision ultérieure sera ajoutée **en annexe datée**, sans réécrire le texte ci-dessous et sans
jamais modifier un seuil. Son empreinte est contrôlée par `copybot doctor` et par les tests.

Il prend la suite du protocole v1 (`docs/phase3_preregistration.md`), qui reste inchangé et dont la
réserve finale n'a jamais été consultée. Il part du brouillon `docs/phase3_preregistration_v2_draft.md`.

---

## 0. Décisions prises le 7 décembre 2026

| Sujet | Décision |
|---|---|
| Source de l'historique long | **Binance au comptant, en USDT** (accès vérifié : BTC et ETH depuis le 17 août 2017, SOL depuis le 11 août 2020) |
| Paires | **BTC/USDT, ETH/USDT, SOL/USDT** (SOL est gardée) |
| Critères | les **10 critères** du brouillon, **tels quels** |
| Risque | **0,5 %** du capital par trade, **1,5 %** de risque ouvert au total, **≤ 50 %** du capital sur une paire |

**Biais déclarés :** le chercheur connaît le verdict v1, la phase 1 (exploration des données Bybit)
et l'histoire du marché crypto depuis 2017. Trois protections sont prévues : une réserve calendaire
jamais touchée, des critères relatifs à une référence de même risque, et une correction pour tests
multiples.

**Ce que ce protocole n'est pas :**
- **aucune nouvelle famille, aucun nouveau paramètre :** les 4 familles et les 19 combinaisons de
  la v1 sont reprises **à l'identique** (`src/copybot/backtest/swing.py`, `PHASE3_FAMILIES`) ;
- **aucun réglage par paire :** une même famille utilise les mêmes paramètres pour les 3 paires.

## 1. Données

| Rôle | Contenu |
|---|---|
| **Développement** | Binance, 1d, **17 août 2017 (SOL : 11 août 2020) → 30 novembre 2025** inclus |
| **Réserve finale v2** | **1er décembre 2025 → 30 novembre 2026** inclus, toutes paires et **toutes plateformes** confondues. Évaluée **une seule fois par famille**, et seulement si les critères 1 à 9 sont remplis |
| **Après le 30 novembre 2026** | Non utilisé par ce protocole (réservé au suivi « en avant ») |

**Contrôles de données, faits AVANT tout test de stratégie :**
1. **Qualité** (contrôles de la phase 1) : aucune bougie impossible, trous de plus de 3 jours expliqués.
2. **Cohérence avec Bybit**, la plateforme d'exécution envisagée. Sur la période commune 5 juillet
   2021 → 30 novembre 2025 (développement seulement), pour chaque paire, il faut :
   - une corrélation des rendements journaliers logarithmiques **≥ 0,99** ;
   - un écart médian absolu entre les rendements journaliers **< 10 points de base**.

   Si une paire échoue, elle est **exclue avant tout test**. Si BTC échoue, le protocole s'arrête.

## 2. Portefeuille multi-paires avec risque agrégé

- **Capital commun :** 10 000 USDT fictifs, au comptant, **sans levier ni vente à découvert**.
- **Signaux indépendants par paire,** avec la même famille et les mêmes paramètres partout.
- **Taille :** chaque entrée risque **0,5 %** du capital total (valeur du portefeuille à la clôture
  de décision) entre le prix d'entrée et le stop. Une entrée sans stop est refusée.
- **Risque ouvert total ≤ 1,5 %** : la somme, sur les positions ouvertes, de la perte possible si
  chaque stop est touché. Une entrée qui ferait dépasser ce plafond est **refusée**, pas réduite.
- **Exposition :** ≤ **100 %** du capital au total et ≤ **50 %** sur une même paire (valeur au prix
  d'entrée). Une entrée qui dépasse est **réduite** jusqu'à la limite, puis refusée si elle tombe
  sous le montant minimal.
- **Priorité fixée à l'avance :** si plusieurs entrées sont décidées à la même clôture, elles sont
  traitées dans l'ordre **BTC, puis ETH, puis SOL**.
- **Entrée d'une paire :** une paire n'est tradée qu'après 200 bougies d'échauffement, plus une
  fenêtre d'apprentissage complète (SOL : à partir de fin 2022 environ).
- **Exécution :** mêmes règles que le moteur v1 :
  - décision à la clôture, exécution à l'ouverture suivante ;
  - stop et take-profit liés, avec le stop d'abord si les deux sont touchés dans la même bougie ;
  - stop suiveur monotone, durée maximale.

> **Prérequis :** un **moteur de portefeuille multi-actifs**, validé comme celui de la phase 2
> avant toute exécution du protocole. Ses résultats sur une seule paire doivent être **identiques**
> au moteur v1 (avec la même règle de taille) ; il faut aussi des calculs faits à la main, une
> vérification du non-accès au futur et des tests des plafonds de risque.

## 3. Validation hors échantillon

- **Fenêtres glissantes sur le portefeuille :**
  - 730 bougies d'apprentissage, 182 de test, décalage de 182 ;
  - sans chevauchement, capital enchaîné ;
  - première période de test vers août 2019.
- **Choix des paramètres :** sur l'apprentissage seulement, selon le **Sharpe du portefeuille**,
  avec au moins **10 trades** toutes paires confondues. À égalité, la première combinaison de la
  grille l'emporte.
- **Références**, calculées sur exactement les mêmes périodes :
  - **B&H panier** : parts égales des paires disponibles, rééquilibré le premier jour de chaque mois,
    avec les mêmes frais ;
  - **B&H panier à volatilité égale** : B&H panier × w + cash × (1 − w), avec w = volatilité
    annualisée de la stratégie / celle du B&H panier, plafonné à 1, et calculé **sur la même période
    de test**.
- **Régimes de marché,** définis par le B&H panier sur chaque période de test :
  - **baissier** si le rendement est inférieur à −20 % ;
  - **haussier** s'il est supérieur à +20 % ;
  - **neutre** sinon.
- **Coûts :** 0,1 % de frais et 5 points de base de slippage. Tests de résistance à **×2 et ×3**.

## 4. Critères (tous hors échantillon, sur le portefeuille, frais compris)

| # | Critère | Seuil |
|---|---|---|
| 1 | Sharpe | supérieur à celui du **B&H panier à volatilité égale**, avec une probabilité que ce soit dû au hasard **< 10 %** (bootstrap par blocs de 30 jours sur les rendements journaliers appariés, 5 000 tirages, graine 42) |
| 2 | Drawdown maximal | ≤ **60 %** de celui du B&H panier, **et** ≤ **35 %** en absolu |
| 3 | Profit factor (tous les trades) | > **1,2** |
| 4 | Nombre de trades, toutes paires | ≥ **100** hors échantillon (≥ 200 réserve comprise avant toute phase 5) |
| 5 | Calmar (CAGR / drawdown maximal) | supérieur à celui du B&H panier |
| 6 | Coûts ×2 et ×3 | rendement hors échantillon > 0 **dans les deux cas** |
| 7 | Comportement par régime | en régime **baissier** : perte < 50 % de celle du B&H panier ; en régime **haussier** : au moins 30 % de son gain. Chaque règle porte sur l'ensemble des périodes de ce régime, et doit exister au moins une période de chaque régime |
| 8 | Stabilité | au moins **2/3** des combinaisons de la famille, chacune figée sur toutes les périodes de test, ont un rendement hors échantillon positif |
| 9 | Tests multiples | **Sharpe dégonflé** (Bailey et López de Prado) **≥ 0,90**, avec 19 essais et la variance des Sharpe des 19 combinaisons |
| 10 | Réserve finale v2 | rendement > 0 et Sharpe > 0,5 sur le portefeuille, **une seule évaluation**, seulement si 1 à 9 sont remplis |

**Verdicts :**
- **Retenue** : les 10 critères sont remplis.
- **Prometteuse** : 1, 3, 5, 6 et 8 sont remplis.
- **Rejetée** : tous les autres cas.

Si aucune famille n'est retenue, la conclusion sera écrite telle quelle, comme en v1, sans assouplir
les seuils ni chercher d'autres paramètres.

## 5. Travaux nécessaires avant l'exécution (dans cet ordre)

1. Collecte de l'historique Binance, contrôle de qualité et de cohérence avec Bybit (section 1).
2. Moteur de portefeuille multi-actifs et ses tests (section 2).
3. Bootstrap par blocs, Sharpe dégonflé, références (panier, volatilité égale) et régimes, avec
   des tests sur des cas dont le résultat est connu.
4. `copybot research --protocol v2`, qui refuse de s'exécuter si l'empreinte de ce fichier ne
   correspond pas.

## 6. Limites connues

- Les 3 paires sont très corrélées : la diversification est faible.
- Biais du survivant : on ne teste que des actifs qui existent encore et ont réussi.
- Le développement se fait sur Binance et l'exécution envisagée sur Bybit, d'où le contrôle de
  cohérence (section 1).
- Même réussi, ce protocole ne garantit aucun résultat futur.

---

## Annexes (précisions datées)

### A1 — 7 décembre 2026 : règles précises du moteur de portefeuille (étape 2, avant tout test)

Aucun seuil, aucune famille et aucune donnée n'a été changé. Les points ci-dessous précisent la
section 2 telle que le moteur (`src/copybot/backtest/portfolio.py`) l'applique. Aucune stratégie
n'avait été testée sur les données v2 au moment de les écrire.

1. **Capital de référence.** Le « capital total » d'une entrée est la valeur du portefeuille
   (cash + positions à leur dernière clôture) à la clôture où la décision est prise.
2. **Taille.** Quantité = 0,5 % × capital de référence / (prix d'entrée obtenu − stop). Le stop en %
   est appliqué au prix d'entrée obtenu, comme en v1. La quantité est arrondie au pas inférieur.
3. **Risque ouvert d'une position** = quantité × max(0 ; prix d'entrée − stop **courant**). Une
   position dont le stop suiveur est passé au-dessus du prix d'entrée a un risque nul.
4. **Ordre des contrôles d'une entrée, à l'exécution :**
   1. pas de position déjà ouverte sur la paire ;
   2. stop présent et sous le prix ;
   3. taille selon le risque ;
   4. réduction aux plafonds d'exposition (50 % par paire, 100 % au total, mesurés au prix
      d'entrée et rapportés au capital de référence), puis au cash disponible, frais compris ;
   5. montant minimal ;
   6. **refus** si le risque ouvert total, entrée comprise, dépasse 1,5 % du capital de référence.
5. **Une même ouverture :** toutes les **sorties** sont exécutées avant toutes les **entrées**,
   chacune dans l'ordre de priorité BTC, ETH, SOL. Ensuite, les stops et take-profits de la bougie
   sont vérifiés paire par paire, dans le même ordre.
6. **Calendrier.** Le temps du portefeuille est l'union des dates des paires. Une paire sans bougie
   à une date garde sa dernière clôture pour la valorisation. Une action en attente sur cette paire
   s'exécute à sa prochaine bougie.
7. **Validation du moteur.** En mode de taille « stratégie » (la taille demandée par la stratégie,
   comme en v1) et sans plafonds, ses résultats sur une seule paire sont **identiques à la décimale
   près** à ceux du moteur v1. C'est vérifié par les tests pour les 6 stratégies.

### A2 — 7 décembre 2026 : règles précises des statistiques et des références (étape 3, avant tout test)

Aucun seuil, aucune famille et aucune donnée n'a été changé. Les points ci-dessous précisent les
sections 3 et 4 telles que le code (`backtest/inference.py`, `backtest/references.py`) les applique.
Aucune stratégie n'avait été testée sur les données v2 au moment de les écrire.

1. **Rendements journaliers.** Rendements simples de la courbe de valeur, d'une clôture à la
   suivante, sur les périodes de test mises bout à bout (capital enchaîné).
2. **Sharpe annualisé** = moyenne / écart-type (de population) × √365,25, comme dans `metrics.py`.
3. **Bootstrap du critère 1.**
   - Bootstrap **circulaire** par blocs fixes de 30 jours ; les **mêmes** blocs sont tirés pour la
     stratégie et pour sa référence (rendements appariés).
   - 5 000 tirages ; débuts de blocs tirés avec `random.Random(42)` de Python.
   - Statistique : d = Sharpe(stratégie) − Sharpe(référence). Probabilité que ce soit dû au
     hasard : p = (1 + nombre de tirages où d* − d ≥ d) / (5 000 + 1) (test centré, unilatéral).
   - Critère 1 rempli si d > 0 **et** p < 0,10.
4. **Sharpe dégonflé (critère 9)**, formule de Bailey et López de Prado (2014) :
   - Sharpe **journalier, non annualisé**, de la famille sur ses rendements hors échantillon ;
   - asymétrie et kurtosis (non excédentaire) de ces rendements, moments de population ;
   - T = nombre de rendements journaliers ; N = 19 essais ;
   - V = variance **d'échantillon** des Sharpe journaliers des 19 combinaisons, chacune figée sur
     toutes les périodes de test ;
   - SR0 = √V × ((1 − γ) Φ⁻¹(1 − 1/N) + γ Φ⁻¹(1 − 1/(N e))), γ = 0,5772… (Euler) ; SR0 = 0 si N = 1 ;
   - DSR = Φ((SR − SR0) √(T − 1) / √(1 − asymétrie × SR + (kurtosis − 1) / 4 × SR²)).
5. **B&H panier.**
   - Paires disponibles un jour donné : celles qui ont une bougie ce jour-là et dont le début
     d'échange est atteint (le même que pour la stratégie).
   - Achat à parts égales à l'ouverture de la première bougie de la période, puis rééquilibrage à
     l'ouverture de la première bougie de chaque mois. Une nouvelle paire entre au rééquilibrage
     suivant.
   - Mêmes coûts que la stratégie (frais taker, slippage, arrondis prudents) ; ventes avant achats ;
     les achats sont réduits si le cash ne suffit pas.
   - Valorisation à la clôture (dernière clôture connue si une paire n'a pas de bougie ce jour-là).
6. **B&H panier à volatilité égale**, sur chaque période de test :
   - w = volatilité de la stratégie / volatilité du B&H panier sur cette période, plafonné à 1
     (w = 0 si la volatilité du panier est nulle) ;
   - valeur = capital de début × (w × panier / panier de début + 1 − w) : la part en cash ne
     rapporte rien et ne coûte rien ; capital enchaîné d'une période à l'autre.
7. **Régimes (critère 7).** Le régime d'une période est donné par le rendement du B&H panier sur
   cette période. Pour un régime, les rendements des périodes sont **composés** (produit des
   1 + r) pour la stratégie et pour le panier. Baissier : rendement stratégie > 0,5 × rendement
   panier. Haussier : rendement stratégie ≥ 0,3 × rendement panier. S'il manque un régime
   baissier ou haussier, le critère 7 n'est pas rempli.

### A3 — 7 décembre 2026 : déroulement de la recherche v2 (étape 4, avant toute exécution)

Aucun seuil, aucune famille et aucune donnée n'a été changé. Les points ci-dessous précisent les
sections 2 à 4 telles que `copybot research --protocol v2` (`backtest/research_v2.py`) les applique.
Aucune stratégie n'avait été lancée sur les données v2 au moment de les écrire.

1. **Fenêtres.** Elles sont découpées sur le calendrier du portefeuille (union des dates des
   paires) de la période de développement : 730 dates d'apprentissage, 182 de test, décalage de 182.
2. **Entrée d'une paire.** Une paire prend part à une fenêtre (apprentissage et test) si elle a une
   bougie à la date de début de l'apprentissage. Son échauffement de 200 bougies se fait donc
   **dans** cette première fenêtre d'apprentissage, exactement comme BTC dans la première fenêtre
   (et comme en v1) : les indicateurs n'existent pas avant. La même règle s'applique aux 3 paires ;
   SOL entre ainsi dans la période de test qui commence vers août 2022.
3. **Chaque période** (apprentissage ou test) est un passage du moteur de portefeuille avec les
   limites v2 : l'historique antérieur sert aux indicateurs, les positions sont fermées à la fin
   de la période (comme en v1), le capital de test est enchaîné. Si aucune combinaison n'atteint
   10 trades en apprentissage, la période de test reste en cash.
4. **Coûts.** Base : frais 0,1 % (taker et maker), slippage 5 pb. ×2 : 0,2 % et 10 pb. ×3 : 0,3 % et
   15 pb. Le pas de quantité et le montant minimal viennent de `config/settings.toml`. Avec des
   coûts ×2 ou ×3, toute la procédure est refaite, choix des paramètres compris (comme en v1).
5. **Calmar** = CAGR / drawdown maximal, sur les courbes hors échantillon mises bout à bout
   (années de 365,25 jours), pour la stratégie et pour le B&H panier.
6. **Profit factor** = gains bruts / pertes brutes de tous les trades hors échantillon, toutes
   paires. Sans aucune perte, il est infini (rempli s'il y a au moins un trade).
7. **Stabilité (critère 8).** Chaque combinaison de la famille est figée sur toutes les périodes de
   test (même règle d'entrée des paires, capital enchaîné, aucun minimum de trades). Le critère est
   rempli si (combinaisons au rendement positif) / (combinaisons de la famille) ≥ 2/3.
8. **Sharpe dégonflé (critère 9).** SR = Sharpe journalier de la courbe hors échantillon de la
   famille (paramètres choisis fenêtre par fenêtre). V = variance d'échantillon des Sharpe
   journaliers des **19** combinaisons figées (point 7, toutes familles confondues).
9. **Réserve finale (critère 10).** Les paramètres sont choisis avec la règle d'apprentissage sur
   les 730 dernières dates de développement. Le portefeuille est lancé du 1er décembre 2025 au
   30 novembre 2026 avec 10 000 USDT ; l'historique antérieur sert aux indicateurs.
   **Les bougies de la réserve ne sont pas lues** tant que les critères 1 à 9 ne sont pas tous
   remplis. Chaque évaluation est inscrite dans `docs/phase3_v2_holdout_log.md`, et une famille
   déjà inscrite n'est jamais réévaluée.
