# Phase 3 — Protocole v5 « day trading avec ordres limites » : PRÉ-INSCRIPTION

**Écrit et figé le 8 décembre 2026, AVANT tout essai v5.** Le protocole v4 a montré que le day
trading au comptant est détruit par les coûts (0,1 % de frais et 5 pb de slippage par ordre).
L'utilisateur demande un dernier test avec les coûts les plus bas réalistes pour lui. Toute précision
ultérieure se fait **en annexe datée**, sans modifier un seuil. Empreinte contrôlée par
`copybot doctor` et par les tests.

Les protocoles v1 à v4 restent inchangés. Leurs verdicts sont connus : aucune stratégie retenue.

---

## 0. Ce qui change par rapport à v4

1. **Frais : 0,075 % par ordre** (tarif de base Binance au comptant, 0,1 %, avec la réduction de 25 %
   quand les frais sont payés en BNB). Au tarif de base, un ordre limite paie les mêmes frais qu'un
   ordre au marché : le seul gain est l'absence de slippage.
2. **Ordres limites, simulés prudemment** (section 2). Un ordre limite n'est pas toujours exécuté :
   c'est le prix à payer pour éviter le slippage.
3. Même moteur, mêmes familles, même grille et mêmes données que v4 (sections 1 et 3 de v4) : **les 45
   configurations sont rejouées telles quelles**, aucune nouvelle valeur. C'est une seule question :
   « ces règles deviennent-elles rentables quand les coûts baissent ? ».

**Biais déclarés :** le chercheur connaît les résultats v4 de ces 45 configurations (les règles de
day trading perdent presque tout ; le croisement de moyennes horaires avec filtre BTC est le meilleur
mais échoue au contrôle du hasard). C'est pourquoi la grille est reprise **entière et inchangée**, et
pourquoi N compte tous les essais depuis v2.

## 1. Données

Identiques à v4 : Binance au comptant, 1h et 15m, BTC, ETH, SOL ; développement du 1er janvier 2019
au 30 novembre 2025, mesures à partir du 1er juillet 2019 ; réserve entrevue du 1er décembre 2025 au
30 novembre 2026, lue au plus une fois, pour les finalistes seulement.

## 2. Exécution par ordres limites (déclarée avant tout essai)

- Quand une règle décide d'**entrer** à la clôture de la bougie *i*, un ordre d'achat limite est posé
  au **prix de clôture** de *i*, valable **pendant la bougie *i+1* seulement**. Il est exécuté si le
  **plus bas** de *i+1* est **strictement inférieur** à ce prix (on suppose que les ordres placés
  avant le nôtre au même prix passent d'abord). Sinon il est annulé ; la règle peut redonner le
  signal plus tard.
- Quand une règle décide de **sortir**, un ordre de vente limite est posé au prix de clôture, exécuté
  si le **plus haut** de *i+1* est strictement supérieur. **Sinon, vente au marché** à l'ouverture de
  *i+2* (frais 0,075 % et slippage 5 pb) : une sortie n'est jamais abandonnée.
- Exécution au prix limite, sans slippage, frais 0,075 %. Comptabilité en `Decimal`, comme en v4.
- La sortie obligatoire de fin de journée (`vol_breakout`) suit la même règle : elle peut donc se
  terminer au début du jour suivant.
- Coûts ×3 (critère F4) : frais 0,225 % et, pour les ventes au marché de secours, slippage 15 pb.

## 3. Mesures et références

Identiques à v4 (section 4 de v4). Registre infalsifiable : `docs/results/phase3_v5_trials.jsonl`.
Les références B&H panier et B&H panier à volatilité égale utilisent les mêmes frais (0,075 %) et un
slippage de 5 pb (le panier achète au marché).

## 4. Critères pour devenir finaliste (tous obligatoires)

Identiques à v4 (F1 à F6), avec **N = 19 + 77 + 45 + 45 = 186** (les 141 essais comptés par v4,
annexe A1 de v4, plus les 45 essais v5) et V = variance des Sharpe journaliers de tous les essais
réellement inscrits (19 v2 + 58 v3 + 45 v4 + 45 v5).

## 5. Gel, réserve entrevue et verdicts

Identiques à v4 (section 6 de v4) : au plus 3 finalistes figés dans `docs/phase3_v5_finalists.md`,
réserve entrevue lue une seule fois (`docs/phase3_v5_holdout_log.md`) et **seulement** s'il y a un
finaliste ; critères R1 à R4. Une finaliste qui passe R1 à R4 n'est qu'une **candidate au suivi
fictif** sur l'avenir, jamais une stratégie validée.

## 6. Limites connues

- La simulation d'un ordre limite reste une approximation : en vrai, la file d'attente, les
  annulations et les mèches très courtes peuvent changer le résultat, dans un sens comme dans
  l'autre.
- Le tarif 0,075 % suppose de détenir un peu de BNB pour payer les frais.
- Même une candidate au suivi fictif n'a **aucun résultat futur garanti**.

---

## Annexes (précisions datées)
