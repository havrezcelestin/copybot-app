> **Remplacé le 7 décembre 2026** par la version validée et figée : [phase3_preregistration_v2.md](phase3_preregistration_v2.md). Ce brouillon est conservé pour l'historique.

# Phase 3 — Protocole v2 multi-cycles : BROUILLON

> **Statut : BROUILLON, non validé, non exécutable.** Aucun test n'a été lancé selon ce protocole.
> Il ne devient contraignant qu'après votre validation explicite. Il sera alors copié, daté, dans
> `docs/phase3_preregistration_v2.md`, puis son empreinte sera ajoutée à `copybot doctor`, comme
> pour la v1. Le protocole v1 (`docs/phase3_preregistration.md`) reste **inchangé**, et sa réserve
> finale reste **intacte**.

Rédigé le 30 novembre 2026.

---

## 0. Pourquoi une v2, et ce qu'elle ne doit pas être

**Leçons de la v1**
- **Période de test entièrement haussière** (juillet 2023 → juin 2025, +236 % pour le buy & hold).
  L'atout attendu des familles testées, réduire les pertes en marché baissier, n'a jamais pu être mesuré.
- **Trop peu de trades** (12 à 41 hors échantillon) : la puissance statistique était insuffisante.
- **Suroptimisation visible** : rendements d'apprentissage 5 à 20 fois supérieurs aux rendements de test.

**Ce que la v2 n'est PAS**
- Ce n'est pas un moyen de « faire passer » les familles rejetées en v1 en assouplissant les critères.
  Les nouveaux critères sont choisis **avant** de voir la moindre donnée nouvelle, et ce choix est
  justifié par la méthode, pas par les résultats de la v1.
- Ce n'est pas l'occasion d'ajouter des familles inventées après coup. **Aucune nouvelle famille,
  aucun nouveau paramètre :** les 4 familles et les 19 combinaisons de la v1 sont reprises **à
  l'identique**. Seuls changent les données, le portefeuille et la méthode d'évaluation.
- **Biais à déclarer :** le chercheur connaît le verdict v1 et l'histoire du marché crypto depuis
  2017. Trois protections sont prévues : une réserve calendaire jamais touchée, des critères
  relatifs à une référence de même risque, et une correction pour tests multiples.

## 1. Données

| Rôle | Contenu proposé | À décider |
|---|---|---|
| **Développement** | BTC/USDT et ETH/USDT depuis le 17 août 2017, SOL/USDT depuis août 2020, en 1d. Couvre 2018 (baisse de −84 %), mars 2020 (krach), mai 2021, 2022 (baisse de −77 %), puis 2023-2025. | **Source :** Binance au comptant (historique depuis 2017, via ccxt). Si elle n'est pas accessible depuis votre pays, Bitstamp ou Coinbase. Bybit ne commence qu'en 2021. |
| **Réserve finale v2** | **1er décembre 2025 → 30 novembre 2026**, toutes paires et **toutes plateformes** confondues. C'est la même période calendaire que la réserve v1 : elle n'a jamais servi, sur aucune source. | Date de fin figée au jour de la validation. |
| **Cohérence entre plateformes** | Sur la période commune 2021-2025, on compare les rendements journaliers de la source choisie avec ceux de Bybit (où l'on traderait). | Seuils : corrélation des rendements ≥ 0,99 et écart médian absolu < 10 points de base. Sinon, la source est rejetée **avant** tout test. |

Les contrôles de qualité de la phase 1 s'appliquent : aucune bougie impossible, et les trous
supérieurs à 3 jours sont expliqués.

## 2. Portefeuille multi-paires avec risque agrégé

Les 3 paires sont tradées **dans un seul portefeuille**, avec un seul capital :
- **Signaux indépendants par paire,** avec la même famille et les mêmes paramètres pour les 3 paires
  (aucun réglage par paire : ce serait 3 fois plus de degrés de liberté).
- **Taille par risque :** chaque entrée risque **0,5 %** du capital total entre l'entrée et le stop.
- **Risque ouvert total plafonné à 1,5 %**, la somme des pertes possibles si tous les stops sont
  touchés. Les cryptos étant très corrélées, 3 positions ouvertes équivalent presque à un seul pari.
- **Exposition brute ≤ 100 %** du capital (sans levier), et **≤ 50 % sur une même paire**.
- **Ordre de priorité** si deux signaux arrivent le même jour et que la limite est atteinte :
  BTC, puis ETH, puis SOL. Cet ordre est fixé à l'avance.
- **Une paire n'est tradée qu'après** avoir accumulé l'échauffement de ses indicateurs (200 bougies),
  plus une fenêtre d'apprentissage complète.

> **Prérequis technique :** il faut un **moteur de portefeuille multi-actifs**, construit et validé
> comme le moteur de la phase 2 (calculs faits à la main, réimplémentation indépendante, absence
> d'accès au futur) **avant** toute exécution de la v2.

## 3. Validation hors échantillon

- **Fenêtres glissantes :** 730 bougies d'apprentissage, 182 de test, décalage de 182, sans
  chevauchement, capital enchaîné. Cela donne environ 12 périodes de test d'août 2019 à mi-2025,
  qui incluent le krach de mars 2020, mai 2021 et toute la baisse de 2022.
- **Choix des paramètres :** sur l'apprentissage seulement, selon le Sharpe du portefeuille, avec
  au moins 10 trades toutes paires confondues. À égalité, la combinaison la plus simple (la première
  de la grille) l'emporte.
- **Références**, calculées sur exactement les mêmes périodes :
  - **B&H panier** : 1/3 BTC, 1/3 ETH, 1/3 SOL (selon les paires disponibles), rééquilibré chaque mois ;
  - **B&H panier à volatilité égale** : le même panier, mélangé avec du cash pour avoir la même
    volatilité que la stratégie. C'est la comparaison équitable, puisque les stratégies sont
    souvent hors du marché.
- **Régimes de marché,** définis mécaniquement avant tout test : une période de test est
  **baissière** si le B&H panier y perd plus de 20 %, **haussière** s'il y gagne plus de 20 %,
  **neutre** sinon.
- **Coûts :** 0,1 % de frais et 5 points de base de slippage. Tests de résistance à **×2 et ×3**.

## 4. Critères (tous hors échantillon, sur le portefeuille, frais compris)

| # | Critère | Seuil proposé | Justification |
|---|---|---|---|
| 1 | Sharpe | > Sharpe du **B&H panier à volatilité égale**, avec une probabilité que ce soit dû au hasard **< 10 %** (bootstrap par blocs de 30 jours, 5 000 tirages) | Compare à risque égal, et teste si l'écart est réel. |
| 2 | Drawdown maximal | ≤ **60 %** de celui du B&H panier, **et** ≤ 35 % en absolu | L'objectif affiché est de protéger le capital. |
| 3 | Profit factor (tous les trades) | > **1,2** | Les gains doivent dépasser nettement les pertes. |
| 4 | Nombre de trades, toutes paires | ≥ **100** hors échantillon (≥ 200 réserve comprise avant toute phase 5) | Puissance statistique minimale. |
| 5 | Calmar (CAGR / drawdown maximal) | > Calmar du B&H panier | Rendement par unité de perte maximale. |
| 6 | Coûts ×2 / ×3 | rendement > 0 à ×2 **et** à ×3 | Robustesse aux frais réels. |
| 7 | Comportement par régime | en régime **baissier** : perte < 50 % de celle du B&H ; en régime **haussier** : au moins 30 % de son gain | L'avantage annoncé doit se voir là où il est censé exister. |
| 8 | Stabilité | ≥ **2/3** des combinaisons de la famille ont un rendement hors échantillon positif | Un seul réglage qui marche = suspect. |
| 9 | Tests multiples | **Ratio de Sharpe « dégonflé »** (Bailey et López de Prado), qui corrige le nombre de combinaisons testées (19) : **≥ 0,90** | Avec 19 essais, le meilleur Sharpe est gonflé par le hasard. |
| 10 | Réserve finale v2 | rendement > 0 et Sharpe > 0,5 sur le portefeuille, **évaluée une seule fois**, seulement si 1 à 9 sont remplis | Juge final, jamais consulté avant. |

**Verdicts possibles :**
- **Retenue** : les 10 critères sont remplis.
- **Prometteuse** : 1, 3, 5, 6 et 8 sont remplis.
- **Rejetée** : tous les autres cas.

Si rien n'est retenu, la conclusion est écrite telle quelle, comme en v1.

## 5. Travaux nécessaires avant de valider et d'exécuter la v2

1. **Collecte de l'historique long** depuis la source choisie, avec contrôle de qualité et de
   cohérence avec Bybit.
2. **Moteur de portefeuille multi-actifs**, avec ses tests : calculs faits à la main, absence
   d'accès au futur, plafonds de risque.
3. **Bootstrap par blocs et Sharpe dégonflé**, avec des tests sur des cas dont le résultat est connu.
4. **Étiquetage des régimes** et références (panier, volatilité égale), avec leurs tests.
5. **`copybot research --protocol v2`**, qui refuse de s'exécuter tant que
   `docs/phase3_preregistration_v2.md` (version validée) n'existe pas avec l'empreinte attendue.

## 6. Points à trancher avant validation

- La source de l'historique long : Binance, Bitstamp ou Coinbase, selon l'accès depuis votre pays.
- Les seuils de la section 4 : à accepter ou ajuster **maintenant**, avant toute donnée nouvelle.
- Faut-il exclure SOL, dont l'historique est plus court (2020) et marqué par l'épisode FTX ?
- Le niveau de risque par trade (0,5 %) et le risque ouvert total (1,5 %).

---

## Limites connues dès maintenant

- Les 3 paires sont très corrélées : un « portefeuille » de 3 cryptos ne diversifie que peu.
- Biais du survivant : on ne teste que des actifs qui existent encore et ont réussi.
- Des données d'une autre plateforme que celle d'exécution peuvent différer légèrement, d'où le
  contrôle de cohérence.
- Même réussie, la v2 ne garantit aucun résultat futur. Elle dit seulement qu'un avantage a résisté
  à un protocole exigeant sur le passé.
