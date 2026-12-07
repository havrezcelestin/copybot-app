# Phase 3 — Protocole v3 « recherche large, chaque essai compté » : PRÉ-INSCRIPTION

**Écrit et figé le 7 décembre 2026, AVANT tout essai v3.** L'utilisateur a demandé une recherche aussi
large que possible, jusqu'à ce que le hasard ne puisse plus expliquer le résultat. Ce protocole
l'autorise, à une condition : **chaque essai est compté**, et la barre monte avec leur nombre.
Toute précision ultérieure se fait **en annexe datée**, sans modifier un seuil. Son empreinte est
contrôlée par `copybot doctor` et par les tests.

Les protocoles v1 et v2 restent inchangés. Leur verdict (toutes les familles rejetées) est connu.

---

## 0. Pourquoi ce protocole

Essayer beaucoup de stratégies et garder la meilleure est **la** façon classique de se tromper : sur
1 000 essais, quelques-uns semblent excellents par pur hasard. Trois protections l'empêchent ici :

1. **Registre d'essais infalsifiable** (`docs/results/phase3_v3_trials.jsonl`) : chaque configuration
   évaluée y est inscrite automatiquement, avec une empreinte chaînée. Un essai ne peut être ni effacé
   ni modifié sans que `doctor` le voie.
2. **Sharpe dégonflé avec N = tous les essais** : les 19 essais v2 (mêmes données) plus tous les essais
   v3. Plus on essaie, plus la barre monte.
3. **Juge final jamais vu** : la réserve du 1er décembre 2025 au 30 novembre 2026, que personne n'a
   lue (v2 ne l'a pas ouverte). Elle n'est lue **qu'une fois**, pour **au plus 3 finalistes figés**.

**Biais déclarés :** le chercheur connaît les verdicts v1 et v2, l'histoire du marché crypto depuis
2017 et la littérature (suivi de tendance, momentum). Le Sharpe dégonflé et la réserve sont là pour ça.

## 1. Données

| Rôle | Contenu |
|---|---|
| **Développement (exploration)** | Binance au comptant, 1d, BTC/USDT, ETH/USDT, SOL/USDT, du 17 août 2017 au **30 novembre 2025** inclus. Mesures sur la période **17 août 2019 → 30 novembre 2025** (les 2 premières années servent d'historique aux indicateurs) |
| **Réserve finale v3** | **1er décembre 2025 → 30 novembre 2026** inclus. Lue une seule fois, pour les finalistes seulement |

Contrôles de données : ceux du protocole v2 (déjà faits, `docs/results/phase3_v2_data_checks.md`).

## 2. Ce qui peut être exploré

**Stratégies d'allocation** sur le panier BTC, ETH, SOL, au comptant, **sans levier ni vente à
découvert** :
- chaque jour, à la clôture, la stratégie fixe un **poids cible** par paire (entre 0 et 1, total ≤ 1),
  à partir des seules bougies déjà closes ; le reste est en cash ;
- exécution à l'**ouverture suivante**, frais 0,1 % et slippage 5 pb, arrondis prudents, en `Decimal` ;
- une paire n'est rééquilibrée que si son écart au poids cible dépasse **2 points** de la valeur du
  portefeuille, ou si sa cible est 0 ;
- une paire est utilisable à partir de sa **201e bougie** ;
- poids maximal par paire : **50 %** si au moins 2 paires sont utilisables, 100 % sinon.

**Familles déclarées** (la liste des paramètres essayés est libre, mais **tout est compté**) :
- exposition constante au panier (référence nulle : aucun signal) ;
- filtre de tendance par paire (prix au-dessus d'une moyenne mobile) ;
- filtre global BTC (le panier n'est investi que si BTC est au-dessus de sa moyenne) ;
- momentum absolu (paires dont le rendement sur L jours est positif) ;
- momentum relatif (les k meilleures paires sur L jours, si leur rendement est positif) ;
- ciblage de volatilité appliqué aux familles ci-dessus ;
- combinaisons de ces règles.

Toute autre famille exige une annexe datée **avant** son premier essai.

## 3. Mesures d'un essai

Chaque configuration est lancée **telle quelle** sur la période de mesure (aucun choix de paramètre
à l'intérieur). Sont inscrits au registre : rendement, CAGR, drawdown maximal, Sharpe annualisé et
journalier, nombre d'ordres, rendement avec coûts ×3, Sharpe de chaque moitié de la période
(17 août 2019 → 8 octobre 2022 ; 9 octobre 2022 → 30 novembre 2025).

Références sur la même période et avec les mêmes coûts : **B&H panier** (protocole v2, annexe A2,
point 5) et **B&H panier à volatilité égale** (annexe A2, point 6, calculé sur toute la période).

## 4. Critères pour devenir finaliste (tous obligatoires, sur le développement)

| # | Critère | Seuil |
|---|---|---|
| F1 | Sharpe dégonflé (Bailey et López de Prado), N = 19 + nombre d'essais v3 au registre, V = variance d'échantillon des Sharpe journaliers de tous ces essais | **≥ 0,95** |
| F2 | Sharpe supérieur au B&H panier à volatilité égale, bootstrap par blocs de 30 jours apparié, 5 000 tirages, graine 42 | **p < 0,05** |
| F3 | Drawdown maximal | ≤ **35 %** et ≤ **60 %** de celui du B&H panier |
| F4 | Rendement avec coûts ×3 | **> 0** |
| F5 | Sharpe de chaque moitié de la période | **> 0** dans les deux |
| F6 | Nombre d'ordres | **≥ 50** |

Le calcul de F1 utilise le N et la variance **au moment du gel des finalistes** (section 5).

## 5. Gel des finalistes, puis réserve

1. Quand l'exploration est finie, les configurations qui remplissent F1 à F6 sont classées par
   Sharpe dégonflé (à égalité, la première inscrite). **Au plus 3** deviennent finalistes.
2. Elles sont **figées** dans `docs/phase3_v3_finalists.md` : configuration exacte, empreinte du
   registre (dernier maillon) et empreinte du code de la stratégie. Aucun essai ne peut plus être
   ajouté ensuite.
3. **S'il n'y a aucun finaliste, la réserve n'est pas lue** et la conclusion est écrite telle quelle.
4. Sinon, chaque finaliste est lancé **une seule fois** sur la réserve (l'historique antérieur sert
   aux indicateurs), et l'évaluation est inscrite dans `docs/phase3_v3_holdout_log.md`.

**Critères sur la réserve (tous obligatoires) :**

| # | Critère | Seuil |
|---|---|---|
| H1 | Rendement | **> 0** |
| H2 | Sharpe annualisé | **≥ 0,5** |
| H3 | Drawdown maximal | ≤ **35 %** |
| H4 | Sharpe supérieur à celui du B&H panier à volatilité égale sur la réserve | **oui** |

**Verdicts :**
- **Validée pour la démo** : finaliste qui remplit H1 à H4. Elle passe en phase 4, puis en phase 5
  (2 à 3 mois sur compte démo), **jamais directement en réel**.
- **Rejetée** : tous les autres cas.

## 6. Limites connues

- Une seule année de réserve : c'est une confirmation, pas une preuve. La vraie preuve sera la phase 5,
  sur des données qui n'existent pas encore.
- 3 paires très corrélées ; biais du survivant ; une seule plateforme.
- Les stratégies d'allocation n'ont pas de stop par trade : la phase 4 devra ajouter un stop de
  protection chez la plateforme avant toute démo.
- Même validée, aucune stratégie n'a de résultat futur garanti.

---

## Annexes (précisions datées)
