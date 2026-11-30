# Phase 3 : pré-inscription des hypothèses et du protocole

**Rédigé le 29 novembre 2026, AVANT tout test des stratégies ci-dessous.**
Ce document fige les règles du jeu : les familles, les paramètres, les grilles, les découpages et
les critères de réussite. Toute modification après le début des tests sera ajoutée **en annexe,
datée et justifiée**. Le texte ci-dessous ne sera jamais réécrit.

> **Biais à déclarer.** Le chercheur a déjà vu le parcours de BTC/USDT de 2021 à 2026 : forte baisse
> en 2022, hausse en 2023-2024, et les résultats du buy & hold et de `sma_cross`. Ce savoir influence
> forcément les idées. Deux protections sont prévues : une **période de réserve** jamais utilisée
> pour la conception, et une **vérification sur d'autres paires**, sans aucun réglage sur celles-ci.

---

## 1. Données et découpage

| Rôle | Données | Période |
|---|---|---|
| **Développement** (fenêtres glissantes, comparaison par année) | Bybit BTC/USDT, 1d | 5 juillet 2021 → 30 novembre 2025 |
| **Réserve finale** (évaluée **une seule fois**, après avoir figé tous les choix) | Bybit BTC/USDT, 1d | 1er décembre 2025 → dernière bougie disponible |
| **Vérification sur d'autres paires** (paramètres figés, aucun réglage) | Bybit ETH/USDT et SOL/USDT, 1d | même découpage |

- Décision à la clôture journalière, exécution à l'ouverture suivante.
- Au comptant, achat seulement, **sans levier**.
- Une seule position à la fois.

## 2. Hypothèses et règles (avec très peu de paramètres)

Ces éléments sont **fixés a priori** pour toutes les familles :
- ATR de Wilder sur 20 jours ;
- frais de 0,1 % pour les ordres au marché et pour les ordres limites, slippage de 5 points de base ;
- liquidation à la fin de la période.

### A. Suivi de tendance, filtré par la pente (`trend_ma`)
- **Hypothèse :** les cryptos ont des tendances persistantes sur plusieurs semaines à plusieurs mois.
  C'est le « momentum en série temporelle », documenté sur de nombreuses classes d'actifs. En crypto,
  il est entretenu par des flux qui s'auto-renforcent : effet de levier et liquidations, attention
  médiatique. Rester dehors quand la tendance de fond baisse devrait surtout **réduire le drawdown**.
- **Entrée :** la clôture est au-dessus de la moyenne mobile simple sur N jours, **et** cette moyenne
  est plus haute qu'il y a 20 jours (pente positive).
- **Sortie :** clôture sous la moyenne, **ou** stop suiveur placé à k × ATR sous le plus haut depuis
  l'entrée (il ne fait que monter).
- **Paramètres réglés :** N ∈ {100, 150, 200} et k ∈ {2,5 ; 3,5}, soit **6 combinaisons**.
- **Point faible attendu :** de nombreux faux départs dans les marchés sans tendance, et peu de trades.

### B. Cassure de range / momentum (`breakout`)
- **Hypothèse :** quand le prix sort d'un range, l'élargissement de la volatilité s'accompagne
  souvent d'une continuation, le temps que l'information et les flux se diffusent (logique proche
  des « Turtles »).
- **Entrée :** la clôture dépasse le plus haut des N jours **précédents**.
- **Sortie :** clôture sous le plus bas des N/2 jours précédents, **ou** stop initial à 2 × ATR
  sous le prix d'entrée.
- **Taille :** 1 % du capital risqué entre l'entrée et le stop, plafonné au cash. Une cassure ratée
  ne coûte donc qu'environ 1 %.
- **Paramètres réglés :** N ∈ {20, 55}, et multiple du stop ∈ {2 ; 3}, soit **4 combinaisons**.
- **Point faible attendu :** un taux de réussite faible (30 à 40 %), compensé seulement si les gains
  sont nettement plus grands que les pertes.

### C. Retour à la moyenne, seulement en tendance haussière (`pullback`)
- **Hypothèse :** en marché haussier, les fortes baisses de court terme (liquidations en chaîne,
  panique) sont souvent rachetées en quelques jours. Le filtre de tendance évite d'acheter une baisse
  en plein marché baissier.
- **Filtre fixe :** la clôture est au-dessus de la moyenne mobile sur 200 jours.
- **Entrée :** le RSI sur 3 jours (méthode de Wilder) passe sous un seuil S.
- **Sortie :** clôture au-dessus de la moyenne sur 5 jours, **ou** après M jours au plus, **ou** stop
  à 2,5 × ATR.
- **Paramètres réglés :** S ∈ {10, 20, 30} et M ∈ {5, 10}, soit **6 combinaisons**.
- **Point faible attendu :** l'évidence est plus faible en crypto qu'en actions, et les pertes
  peuvent être brutales si la tendance se retourne. C'est en revanche la famille qui produira **le
  plus de trades**, donc les statistiques les plus solides.

### D. Momentum en série temporelle, avec taille ajustée à la volatilité (`tsmom_vol`)
- **Hypothèse :** comme A, mais avec un autre signal (le rendement passé plutôt qu'une moyenne) et
  une **taille inversement proportionnelle à la volatilité**. Les portefeuilles gérés selon la
  volatilité réduisent les drawdowns, car les krachs arrivent surtout quand la volatilité est haute.
- **Entrée :** le rendement sur L jours est positif.
- **Sortie :** il devient négatif ou nul, ou stop suiveur à 3 × ATR.
- **Taille :** min(1 ; 40 % divisé par la volatilité réalisée annualisée sur 30 jours). La cible de
  40 % est fixe.
- **Paramètre réglé :** L ∈ {30, 60, 90}, soit **3 combinaisons**.
- **Point faible attendu :** rester partiellement investi réduit aussi les gains des fortes hausses.

**Au total : 4 familles et 19 combinaisons.** Avec autant d'essais, une combinaison peut briller par
pur hasard. C'est pourquoi les critères ci-dessous combinent plusieurs conditions, et pourquoi la
réserve finale et les autres paires servent de juges.

## 3. Protocole de validation

1. **Fenêtres glissantes sur la période de développement :**
   - 730 bougies d'apprentissage, 180 de test, décalage de 180 ;
   - périodes de test **sans chevauchement**, capital enchaîné de l'une à l'autre ;
   - choix des paramètres sur l'apprentissage seulement, selon le **ratio de Sharpe**, avec au moins
     3 trades en apprentissage ;
   - comparaison au buy & hold sur exactement les mêmes périodes.
2. **Statistiques hors échantillon** calculées sur la **courbe de capital enchaînée** et sur
   **tous les trades** des périodes de test : rendement, CAGR, drawdown maximal, Sharpe, Sortino,
   profit factor, nombre de trades, exposition.
3. **Comparaison par année** sur la période de développement, avec les paramètres **par défaut**
   écrits ci-dessus et non réglés (A : N = 150, k = 3 ; B : N = 20, stop 2 ;
   C : S = 20, M = 10 ; D : L = 60).
4. **Coûts doublés :** on relance les périodes de test avec 0,2 % de frais et 15 points de base de
   slippage.
5. **Stabilité des paramètres :** les paramètres retenus d'une fenêtre à l'autre, et les résultats
   des combinaisons voisines (une stratégie qui ne marche qu'avec un seul réglage est suspecte).
6. **Écart entre apprentissage et test :** rendement moyen dans chaque cas, pour mesurer la suroptimisation.
7. **Seulement pour les familles qui passent les étapes 1 à 6**, et **une seule fois** :
   - réserve finale sur BTC ;
   - ETH/USDT et SOL/USDT avec les paramètres figés.

## 4. Critères de décision (figés)

Tout est mesuré hors échantillon, frais et slippage compris.

| # | Critère | Seuil |
|---|---|---|
| 1 | Sharpe hors échantillon | **> 1,0** et supérieur à celui du buy & hold sur les mêmes périodes |
| 2 | Drawdown maximal hors échantillon | **< 20 %** |
| 3 | Profit factor (gains totaux / pertes totales) | **> 1,3** |
| 4 | Nombre de trades hors échantillon sur BTC | **≥ 30** (et ≥ 200 toutes paires confondues avant de passer à la phase 5) |
| 5 | Calmar (CAGR / drawdown maximal) | supérieur à celui du buy & hold |
| 6 | Coûts doublés | rendement hors échantillon toujours **positif** |
| 7 | Régularité | rendement positif sur au moins 60 % des périodes de test |
| 8 | Réserve finale et autres paires | rendement positif et Sharpe > 0,5 sur la réserve ; même signe sur ETH et SOL |

**Verdict :**
- **Retenue** (passe en phase 4) : les 8 critères sont remplis.
- **Prometteuse** (à étudier, sans argent réel) : les critères 3, 5, 6 et 7 sont remplis, et le
  Sharpe est supérieur à celui du buy & hold, mais un seuil absolu (1, 2 ou 4) est manqué.
- **Rejetée** : tous les autres cas.

**Si aucune famille n'est retenue, la conclusion sera écrite telle quelle.** On ne relâchera pas les
seuils et on ne cherchera pas de nouveaux paramètres jusqu'à ce que « ça passe ». Ce serait
exactement la suroptimisation que ce protocole veut éviter.

## 5. Limites connues dès maintenant

- **Peu de données :** environ 4,4 ans de développement et une seule paire principale. Une stratégie
  swing journalière ne produira que 10 à 100 trades. Le seuil de 200 trades exige plusieurs paires.
- **Un seul cycle de marché :** une forte baisse et une forte hausse. Les résultats peuvent dépendre
  de ce régime précis.
- **Données Bybit seulement :** les paires retirées de la cote n'y figurent pas (biais du survivant
  pour ETH et SOL).

---

## Annexes (modifications datées)

### A1 — 29 novembre 2026 : précisions d'implémentation (avant toute exécution de `copybot research`)

Aucune règle, aucun paramètre, aucune grille et aucun seuil n'a été changé. Les points ci-dessous
précisent ce que le texte laissait implicite, tel que le code l'applique.

**Exécution des stratégies**
1. **Stops en ATR.** Un stop « k × ATR » est converti en pourcentage de la clôture de décision
   (k × ATR / clôture × 100), puis appliqué au **prix d'entrée réellement obtenu**. Ce pourcentage
   est plafonné à 99 %, par sécurité.
2. **Stop initial des familles A et D.** Le stop suiveur part dès l'entrée : stop initial =
   k × ATR (A) ou 3 × ATR (D), puis relevé à chaque clôture.
3. **Moment du relèvement.** Le stop suiveur est relevé à la **clôture** (k × ATR sous le plus haut
   depuis l'entrée) et s'applique à partir de la bougie suivante. Il ne descend jamais. Le plus haut
   de la bougie en cours n'est pas utilisé pendant cette même bougie.
4. **Entrées selon un état.** Les entrées dépendent d'un état (« clôture au-dessus de… »). Après une
   sortie, la stratégie peut revenir dès la clôture suivante si les conditions restent réunies.
5. **Famille B.** Pour N = 55, la sortie utilise N/2 = **27** (arrondi inférieur). La taille risque
   1 % du capital entre l'entrée et le stop, plafonnée au cash disponible.

**Calcul des indicateurs** (conventions détaillées dans `src/copybot/backtest/indicators.py`)
6. ATR de Wilder initialisé par la moyenne des 20 premiers vrais ranges.
7. RSI de Wilder initialisé par les moyennes simples des 3 premières variations ; il vaut 100 sans
   aucune baisse, 50 sans aucune variation.
8. Volatilité réalisée : écart-type d'échantillon des 30 derniers rendements logarithmiques,
   multiplié par √365.
9. Sharpe et Sortino annualisés avec √365, la crypto cotant tous les jours.

**Application des critères**
10. **Critère 3 :** sans aucun trade perdant, le profit factor est infini, donc compté comme rempli.
11. **Critère 7 :** une période de test est « positive » si son rendement est > 0.
12. **Étape 7 :** la réserve et les autres paires ne sont évaluées que si les **critères 1 à 7**
    sont tous remplis. C'est plus strict que « étapes 1 à 6 » : on consulte la réserve moins souvent.
13. **Paramètres figés pour la réserve :** choisis selon la même règle qu'une fenêtre (Sharpe,
    au moins 3 trades) sur les **730 dernières bougies de développement**. Ils sont ensuite appliqués
    à la réserve, avec l'historique antérieur comme échauffement des indicateurs.
14. **Autres paires :** paramètres figés sur **tout l'historique disponible** d'ETH/USDT (depuis le
    5 juillet 2021) et de SOL/USDT (depuis le 21 octobre 2021). « Même signe » signifie un rendement > 0.
15. **Une seule évaluation :** chaque évaluation de la réserve est inscrite dans
    `docs/phase3_holdout_log.md`, y compris avec `--no-export`. Une deuxième évaluation de la même
    famille est refusée, sauf option explicite `--allow-holdout-rerun`, contraire au protocole.

**Découpage effectif**
16. **Combinaisons voisines :** chaque combinaison est figée sur toutes les périodes de test
    (sans filtre de nombre de trades).
17. **Fenêtres glissantes :** la période de développement compte 1 610 bougies, soit
    **4 fenêtres** et une période hors échantillon du 5 juillet 2023 au 23 juin 2025. Les
    160 dernières bougies de développement (24 juin → 30 novembre 2025) ne tombent dans aucune
    fenêtre de test complète.
18. **Comparaison par année :** l'année 2021 est partielle (à partir du 5 juillet) et sans
    échauffement, les données commençant ce jour-là.

**Transparence**
19. Le 29 novembre, pour une vérification technique, chaque famille a été lancée une fois avec ses
    paramètres par défaut sur toute la période de développement. Ces résultats ont été vus. **Aucune
    règle, aucun paramètre et aucun seuil n'a été modifié ensuite.** La réserve finale n'a jamais été
    utilisée.
