# Protocole v2 : contrôles de données (section 1), faits AVANT tout test de stratégie

Date : 7 décembre 2026. Protocole : `docs/phase3_preregistration_v2.md`.
**Aucune stratégie n'a été évaluée** pour produire ces chiffres : ils portent uniquement sur les prix.

## 1. Collecte Binance (au comptant, 1d)

Commande : `copybot data fetch --exchange binance --symbols BTC/USDT,ETH/USDT,SOL/USDT --timeframes 1d --since 2017-08-17T00:00:00Z`

| Série | Bougies | Période collectée | Complétude | Erreurs | Avertissements |
|---|---|---|---|---|---|
| binance BTC/USDT 1d | 3 399 | 17/08/2017 → 06/12/2026 | 100 % | 0 | 1 variation extrême : 12/03/2020, −39,5 % (krach du COVID) |
| binance ETH/USDT 1d | 3 399 | 17/08/2017 → 06/12/2026 | 100 % | 0 | 1 variation extrême : 12/03/2020, −44,6 % (krach du COVID) |
| binance SOL/USDT 1d | 2 309 | 11/08/2020 → 06/12/2026 | 100 % | 0 | 1 variation extrême : 09/11/2022, −42,2 % (effondrement de FTX, aussi visible chez Bybit) |

Les trois variations extrêmes sont de **vrais événements de marché** : les bougies sont conservées.
La période de collecte dépasse la fin du développement, mais seules les bougies antérieures au
1er décembre 2025 serviront aux analyses de développement. La réserve finale v2 (1er décembre 2025
→ 30 novembre 2026) n'est utilisée par aucune analyse.

**Critère de qualité : rempli** pour les trois paires.

## 2. Cohérence avec Bybit (période de développement uniquement)

Commande : `copybot data compare --exchange-a binance --exchange-b bybit --symbols BTC/USDT,ETH/USDT,SOL/USDT --start 2021-07-05T00:00:00Z --end 2025-12-01T00:00:00Z`

| Paire | Rendements communs | Période | Corrélation (seuil ≥ 0,99) | Écart médian (seuil < 10 pb) | Écart moyen des clôtures | Résultat |
|---|---|---|---|---|---|---|
| BTC/USDT | 1 609 | 05/07/2021 → 30/11/2025 | **0,99994** | **1,07 pb** | 0,014 % | ✅ |
| ETH/USDT | 1 609 | 05/07/2021 → 30/11/2025 | **0,99988** | **1,07 pb** | 0,016 % | ✅ |
| SOL/USDT | 1 501 | 21/10/2021 → 30/11/2025 | **0,99986** | **2,03 pb** | 0,036 % | ✅ |

**Critère de cohérence : rempli** pour les trois paires. Aucune paire n'est exclue : le protocole v2
porte sur BTC, ETH et SOL.

## Suite (section 5 du protocole)

- ✅ Étape 1 : collecte, qualité, cohérence.
- ✅ Étape 2 : moteur de portefeuille multi-actifs et ses tests (`tests/test_portfolio.py`).
- ✅ Étape 3 : bootstrap par blocs, Sharpe dégonflé, références, régimes (`tests/test_inference_references.py`).
- ✅ Étape 4 : `copybot research --protocol v2`, lancé le 7 décembre 2026. Verdict : 4 familles rejetées,
  réserve non lue (`docs/results/phase3_v2_research_report.md`).
