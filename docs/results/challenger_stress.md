# Challenger horaire : stress-tests et points faibles

Généré le 2026-12-08 15:10 (UTC) par `scripts/stress_challenger.py`.

**Diagnostic, pas une sélection.** Période de développement seulement (1er juillet 2019 → 30 novembre 2025) ; la réserve entrevue n'est pas lue. Le challenger reste figé (`ema_cross(fast=24, slow=96, tf=1h, regime=oui)`, ordres limites, frais 0,075 %), quels que soient les résultats ci-dessous.

Colonnes : rendement total | par an | pire chute | Sharpe | ordres.

## 1. Référence

| | rendement | par an | pire chute | Sharpe | ordres |
|---|---|---|---|---|---|
| challenger | +2,792 % | +68.9 % | −33.5 % | 1.54 | 1108 |
| acheter et garder | +2,702 % | | −85.0 % | 1.07 | |

## 2. Année par année

| année | challenger | acheter et garder | pire chute dans l'année |
|---|---|---|---|
| 2019 | -9.5 % | -45.0 % | −11.6 % |
| 2020 | +163.8 % | +398.4 % | −14.3 % |
| 2021 | +250.1 % | +599.1 % | −22.0 % |
| 2022 | -14.0 % | -78.8 % | −20.3 % |
| 2023 | +184.0 % | +311.6 % | −19.5 % |
| 2024 | +47.0 % | +89.4 % | −26.1 % |
| 2025 | -3.6 % | -11.5 % | −25.8 % |

## 3. Pire passage

- Pire chute : **−33.5 %**, du sommet du 2023-12-25 au creux du 2024-02-04.
- Retour au sommet : 2024-03-13 (79 jours après le sommet).

## 4. Une année au hasard (bootstrap par blocs de 30 jours, 5 000 tirages)

- Probabilité de finir une année en perte : **10 %**.
- 1 année sur 20 fait pire que **-13 %** ; médiane +62 % ; 1 sur 20 fait mieux que +257 %.
- Ces chiffres supposent que l'avenir ressemble à 2019-2025, ce qui n'est pas garanti.

## 5. Une seule crypto à la fois (tout le capital dessus)

| crypto | rendement | par an | pire chute | Sharpe | ordres |
|---|---|---|---|---|---|
| BTC/USDT | +1,324 % | +51.2 % | −40.6 % | 1.34 | 382 |
| ETH/USDT | +1,909 % | +59.6 % | −38.1 % | 1.25 | 420 |
| SOL/USDT | +5,144 % | +85.3 % | −42.2 % | 1.42 | 306 |

## 6. Frais (le point le plus sensible)

| frais par ordre | rendement | par an | pire chute | Sharpe | ordres |
|---|---|---|---|---|---|
| 0 % | +3,649 % | +75.8 % | −32.2 % | 1.66 | 1108 |
| 0.05 % | +3,053 % | +71.2 % | −33.1 % | 1.58 | 1108 |
| 0.075 % | +2,792 % | +68.9 % | −33.5 % | 1.54 | 1108 |
| 0.1 % | +2,554 % | +66.6 % | −33.9 % | 1.50 | 1108 |
| 0.15 % | +2,135 % | +62.2 % | −34.7 % | 1.43 | 1108 |
| 0.2 % | +1,783 % | +58.0 % | −35.5 % | 1.35 | 1108 |
| 0.3 % | +1,239 % | +49.8 % | −37.0 % | 1.21 | 1108 |

## 7. Réglages voisins (le résultat tient-il si on bouge un peu ?)

| rapide / lente | rendement | par an | pire chute | Sharpe | ordres |
|---|---|---|---|---|---|
| 12 / 48 | +2,586 % | +67.0 % | −31.4 % | 1.58 | 2100 |
| 16 / 64 | +4,142 % | +79.3 % | −28.5 % | 1.77 | 1554 |
| 20 / 80 | +2,655 % | +67.6 % | −26.0 % | 1.59 | 1340 |
| 24 / 96 | +2,792 % | +68.9 % | −33.5 % | 1.54 | 1108 |
| 30 / 120 | +2,638 % | +67.5 % | −30.8 % | 1.53 | 954 |
| 36 / 144 | +1,976 % | +60.4 % | −34.6 % | 1.43 | 854 |
| 48 / 192 | +2,859 % | +69.5 % | −34.4 % | 1.51 | 666 |
| 24 / 72 | +3,006 % | +70.8 % | −25.6 % | 1.62 | 1280 |
| 24 / 144 | +2,129 % | +62.2 % | −34.4 % | 1.44 | 980 |

## 8. Filtre BTC

| moyenne du filtre | rendement | par an | pire chute | Sharpe | ordres |
|---|---|---|---|---|---|
| 30 jours | +2,204 % | +63.0 % | −35.8 % | 1.42 | 1216 |
| 40 jours | +3,056 % | +71.2 % | −33.6 % | 1.55 | 1126 |
| 50 jours | +2,792 % | +68.9 % | −33.5 % | 1.54 | 1108 |
| 75 jours | +1,657 % | +56.3 % | −34.6 % | 1.32 | 1154 |
| 100 jours | +1,841 % | +58.7 % | −36.8 % | 1.34 | 1196 |
| 200 jours | +731 % | +39.1 % | −52.8 % | 1.02 | 1260 |
| sans filtre | +964 % | +44.5 % | −53.9 % | 1.01 | 1830 |

## 9. Exécution plus difficile

| hypothèse | rendement | par an | pire chute | Sharpe | ordres |
|---|---|---|---|---|---|
| ordres au marché (0,1 % + 5 pb, comme v4) | +2,281 % | +63.9 % | −34.5 % | 1.46 | 1108 |
| signal exécuté 1 heure plus tard | +2,950 % | +70.3 % | −30.0 % | 1.61 | 1108 |
| limite exécutée seulement si dépassée de 0,05 % | +2,511 % | +66.2 % | −33.3 % | 1.51 | 1108 |
| limite exécutée seulement si dépassée de 0,2 % | +1,892 % | +59.4 % | −34.3 % | 1.40 | 1108 |

## 10. Date de départ

| départ (jusqu'au 30 nov. 2025) | rendement | par an | pire chute | Sharpe | ordres |
|---|---|---|---|---|---|
| 1er juillet 2019 | +2,792 % | +68.9 % | −33.5 % | 1.54 | 1108 |
| 1er juillet 2020 | +2,608 % | +83.8 % | −34.5 % | 1.68 | 998 |
| 1er juillet 2021 | +1,262 % | +80.6 % | −39.2 % | 1.45 | 840 |
| 1er juillet 2022 | +238 % | +42.8 % | −30.1 % | 1.12 | 708 |
| 1er juillet 2023 | +213 % | +60.3 % | −31.3 % | 1.36 | 536 |
| 1er juillet 2024 | +34 % | +22.7 % | −21.5 % | 0.81 | 316 |
