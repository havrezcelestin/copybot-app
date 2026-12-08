# Phase 3 — Protocole v4 « day trading et nouvelles idées » : PRÉ-INSCRIPTION

**Écrit et figé le 8 décembre 2026, AVANT tout essai v4.** L'utilisateur veut que le bot sache faire du
day trading et qu'on cherche d'autres idées que celles des protocoles v1 à v3. Ce protocole l'autorise
avec les mêmes règles honnêtes : **chaque essai est compté**, et la barre monte avec leur nombre.
Toute précision ultérieure se fait **en annexe datée**, sans modifier un seuil. Son empreinte est
contrôlée par `copybot doctor` et par les tests.

Les protocoles v1, v2 et v3 restent inchangés. Leurs verdicts sont connus : v1 et v2, toutes les
familles rejetées ; v3, un finaliste rejeté sur sa réserve.

---

## 0. Ce qui change, et le problème de la réserve

1. **Bougies d'une heure et de 15 minutes** au lieu d'un jour : le bot peut entrer et sortir plusieurs
   fois par jour, ou fermer chaque position avant minuit UTC.
2. **La réserve n'est plus vierge.** La période du 1er décembre 2025 au 30 novembre 2026 a été lue une
   fois par le protocole v3 (en bougies journalières, pour une seule stratégie), et le chercheur sait
   que le panier y a perdu environ 41 %. Elle reste utile comme **filtre** (une stratégie qui y échoue
   est rejetée), mais **ne peut plus servir de preuve**. Elle est appelée ici « réserve entrevue ».
3. **La seule vraie preuve sera l'avenir** : toute stratégie qui passe la réserve entrevue est suivie
   en argent fictif sur des données qui n'existent pas encore, selon un protocole écrit avant le début
   de ce suivi (au moins 6 mois), avant toute démo.

**Biais déclarés :** le chercheur connaît les verdicts v1 à v3, l'histoire du marché crypto, la
réserve entrevue au niveau journalier, et la littérature (cassures, retour à la moyenne, saisonnalité
horaire). Le Sharpe dégonflé, compté sur **tous** les essais depuis v2, est là pour ça.

## 1. Données

| Rôle | Contenu |
|---|---|
| **Développement** | Binance au comptant, bougies **1h** et **15m**, BTC/USDT, ETH/USDT, SOL/USDT, du 1er janvier 2019 au **30 novembre 2025** inclus. Mesures du **1er juillet 2019 au 30 novembre 2025** (les 6 premiers mois servent d'historique). Le filtre de régime utilise les bougies **1d** déjà closes (depuis 2017). |
| **Réserve entrevue** | **1er décembre 2025 → 30 novembre 2026** inclus. Lue une seule fois, pour les finalistes seulement |

Une paire est utilisable à partir de sa **201e bougie journalière** (comme v3) ; avant, sa part reste
en cash.

## 2. Moteur intraday (déclaré avant tout essai)

- Capital de 10 000 USDT réparti en **trois parts égales**, une par paire, **sans levier ni vente à
  découvert** ; chaque part est soit entièrement investie dans sa paire, soit en cash.
- Les signaux sont calculés à la **clôture** d'une bougie, avec les seules bougies déjà closes ;
  l'ordre est exécuté à l'**ouverture de la bougie suivante**, frais 0,1 % et slippage 5 pb.
- **Comptabilité en `Decimal`** (prix d'exécution, quantités arrondies à l'inférieur, frais, cash,
  valeurs). Les **indicateurs** qui déclenchent les signaux sont calculés en nombres à virgule
  flottante pour la vitesse ; un test vérifie qu'ils donnent les mêmes signaux qu'un calcul en
  `Decimal` sur des données d'essai.
- Valeur du portefeuille relevée chaque jour à minuit UTC (clôture de la dernière bougie du jour) :
  les statistiques sont journalières, comme en v2 et v3.

## 3. Familles déclarées

Chaque famille peut recevoir le **filtre de régime** : la position n'est ouverte que si le BTC a
clôturé au-dessus de sa moyenne des 50 derniers jours, et elle est fermée sinon.

| Famille | Règle | Grille |
|---|---|---|
| `donchian` | entrée si la clôture dépasse le plus haut des N bougies précédentes ; sortie si elle passe sous le plus bas des N/2 précédentes | 1h : N ∈ {24, 48, 96} ; 15m : N ∈ {48, 96} ; filtre oui/non |
| `vol_breakout` | entrée dans la journée si la clôture dépasse l'ouverture du jour + k × l'amplitude de la veille ; **sortie obligatoire à la fin du jour UTC** | k ∈ {0,3 ; 0,5 ; 0,7} ; 1h et 15m ; filtre oui/non |
| `rsi_revert` | 1h : entrée si le RSI(n) passe sous x alors que la clôture est au-dessus de sa moyenne des 200 bougies ; sortie si le RSI repasse au-dessus de 50 ou après 24 bougies | (n, x) ∈ {(2, 10), (2, 20), (4, 20), (4, 30)} ; filtre oui/non |
| `hours` | 1h : investi seulement pendant une plage horaire UTC [a, b[ | [0, 8[, [8, 16[, [16, 24[, [13, 21[ ; filtre oui/non |
| `ema_cross` | 1h : investi si la moyenne exponentielle rapide est au-dessus de la lente | (12, 48), (24, 96), (48, 192) ; filtre oui/non |
| `always` | 1h : toujours investi (référence nulle, aucun signal) | une seule configuration |

Soit **45 configurations**. Toute autre famille ou valeur exige une annexe datée **avant** son
premier essai, et elle est comptée.

## 4. Mesures d'un essai

Comme en v3 : rendement, CAGR, drawdown maximal, Sharpe annualisé et journalier, asymétrie, kurtosis,
nombre d'ordres, rendement avec coûts ×3, Sharpe de chaque moitié (1er juillet 2019 → 14 septembre
2022 ; 15 septembre 2022 → 30 novembre 2025). Registre infalsifiable :
`docs/results/phase3_v4_trials.jsonl`.

Références sur la même période et avec les mêmes coûts : **B&H panier** et **B&H panier à volatilité
égale** (protocole v2, annexe A2).

## 5. Critères pour devenir finaliste (tous obligatoires, sur le développement)

| # | Critère | Seuil |
|---|---|---|
| F1 | Sharpe dégonflé, N = 19 (v2) + 77 (v3) + nombre d'essais v4, V = variance des Sharpe journaliers de tous ces essais | **≥ 0,95** |
| F2 | Sharpe supérieur au B&H panier à volatilité égale, bootstrap par blocs de 30 jours apparié, 5 000 tirages, graine 42 | **p < 0,05** |
| F3 | Drawdown maximal | ≤ **35 %** et ≤ **60 %** de celui du B&H panier |
| F4 | Rendement avec coûts ×3 | **> 0** |
| F5 | Sharpe de chaque moitié | **> 0** dans les deux |
| F6 | Nombre d'ordres | **≥ 200** |

## 6. Gel des finalistes, puis réserve entrevue

1. Les configurations qui remplissent F1 à F6 sont classées par Sharpe dégonflé ; **au plus 3**
   deviennent finalistes, figées dans `docs/phase3_v4_finalists.md` avec l'empreinte du registre et
   celle du code. Aucun essai ne peut plus être ajouté.
2. **S'il n'y a aucun finaliste, la réserve entrevue n'est pas lue.**
3. Sinon, chaque finaliste est lancé **une seule fois** sur la réserve entrevue
   (`docs/phase3_v4_holdout_log.md`). Critères, tous obligatoires : **R1** rendement > 0 ;
   **R2** Sharpe ≥ 0,5 ; **R3** drawdown ≤ 35 % ; **R4** Sharpe supérieur au B&H panier à volatilité
   égale.

**Verdicts :**
- **Candidate au suivi fictif** : finaliste qui remplit R1 à R4. Ce n'est **pas** une validation : elle
  doit encore réussir un suivi sur l'avenir (section 0, point 3), puis la phase 4 et une démo.
- **Rejetée** : tous les autres cas.

## 7. Limites connues

- Avec 0,1 % de frais et 5 pb de slippage par ordre, un aller-retour coûte environ 0,3 % : le day
  trading au comptant doit gagner davantage à chaque opération, ce qui est rarement le cas.
- 3 paires très corrélées ; une seule plateforme ; les bougies manquantes (pannes de Binance) sont
  ignorées.
- Même une candidate au suivi fictif n'a **aucun résultat futur garanti**.

---

## Annexes (précisions datées)

### A1 — 8 décembre 2026 : nombre d'essais v3 (erreur de transcription)

Le critère F1 écrit « 19 (v2) + 77 (v3) ». C'est une erreur : le registre v3 contient **58** essais ;
77 est le total v2 + v3 (19 + 58). L'erreur a été découverte quand l'étape `finalize` a refusé de
tourner, **après** l'exploration. Pour ne rien assouplir, le chiffre écrit est conservé, ce qui est le
choix le plus sévère :
- **N = 19 + 77 + nombre d'essais v4 = 141**, comme écrit (le seuil du hasard monte avec N) ;
- **V** = variance des Sharpe journaliers des essais réellement inscrits : 19 v2 + 58 v3 + 45 v4 = 122.

Aucun seuil, aucune famille et aucune date ne change.
