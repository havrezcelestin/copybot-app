# Phase 3 : rapport de validation des stratégies

Généré le 2026-11-29T08:45:30+00:00 (UTC). Protocole : `docs/phase3_preregistration.md`.

- Données : Bybit BTC/USDT 1d, développement 2021-07-05 → 2025-11-30 (1610 bougies), réserve 2025-12-01 → 2026-11-28 (363 bougies).
- Période hors échantillon (périodes de test enchaînées) : 2023-07-05 → 2025-06-24, 4 périodes.
- Tous les chiffres sont **hors échantillon** (périodes de test des fenêtres glissantes, capital enchaîné), frais et slippage compris, comparés au buy & hold sur les mêmes périodes.

## Conclusion

**Aucune famille ne tient la route hors échantillon selon le protocole pré-inscrit. Conclusion honnête : pas de stratégie candidate à ce stade ; on ne relâche pas les seuils.**

## Comparaison hors échantillon

| | Rendement | CAGR | DD max | Sharpe | Sortino | Profit factor | Trades | Exposition | Coûts doublés |
|---|---|---|---|---|---|---|---|---|---|
| **buy & hold** | 236.06 % | 84.95 % | 28.10 % | 1.515 | 2.409 | — | 1 par période | 99.44 % | — |
| trend_ma | 44.38 % | 20.48 % | 31.08 % | 0.665 | 0.984 | 1.436 | 29 | 67.22 % | 28.69 % |
| breakout | 12.53 % | 6.17 % | 5.97 % | 1.112 | 1.744 | 2.789 | 12 | 45.69 % | 11.81 % |
| pullback | 7.12 % | 3.55 % | 14.66 % | 0.278 | 0.404 | 1.147 | 31 | 16.53 % | 5.29 % |
| tsmom_vol | 78.38 % | 34.12 % | 37.30 % | 1.044 | 1.616 | 1.762 | 41 | 65.28 % | 55.98 % |

## Critères (✅ rempli, ❌ non rempli)

| Critère | trend_ma | breakout | pullback | tsmom_vol |
|---|---|---|---|---|
| 1. Sharpe (seuil : > 1.0 et > B&H) | ❌ 0.665 (B&H 1.515) | ❌ 1.112 (B&H 1.515) | ❌ 0.278 (B&H 1.515) | ❌ 1.044 (B&H 1.515) |
| 2. Drawdown max (seuil : < 20.0 %) | ❌ 31.08 % | ✅ 5.97 % | ✅ 14.66 % | ❌ 37.30 % |
| 3. Profit factor (seuil : > 1.3) | ✅ 1.436 | ✅ 2.789 | ❌ 1.147 | ✅ 1.762 |
| 4. Trades (seuil : ≥ 30) | ❌ 29 | ❌ 12 | ✅ 31 | ✅ 41 |
| 5. Calmar (seuil : > B&H) | ❌ 0.659 (B&H 3.023) | ❌ 1.034 (B&H 3.023) | ❌ 0.242 (B&H 3.023) | ❌ 0.915 (B&H 3.023) |
| 6. Coûts doublés (seuil : > 0 % avec coûts doublés) | ✅ 28.69 % | ✅ 11.81 % | ✅ 5.29 % | ✅ 55.98 % |
| 7. Régularité (seuil : ≥ 60%) | ✅ 3/4 périodes positives | ✅ 4/4 périodes positives | ❌ 2/4 périodes positives | ✅ 4/4 périodes positives |
| 8. Réserve + autres paires (seuil : évalué seulement si 1 à 7 sont remplis) | ❌ non évalué | ❌ non évalué | ❌ non évalué | ❌ non évalué |
| **Verdict** | **Rejetée** | **Rejetée** | **Rejetée** | **Rejetée** |

## trend_ma

Rendement moyen par fenêtre : apprentissage 93.46 % → test 11.96 % (un grand écart = suroptimisation).

| # | Test | Paramètres retenus | Apprentissage | Test | Trades | Buy & hold |
|---|---|---|---|---|---|---|
| 1 | 2023-07-05 → 2024-01-01 | {'n': '150', 'k': '2.5'} | 27.39 % | 24.20 % | 7 | 38.21 % |
| 2 | 2024-01-01 → 2024-06-29 | {'n': '150', 'k': '3.5'} | 60.97 % | 15.41 % | 7 | 36.39 % |
| 3 | 2024-06-29 → 2024-12-26 | {'n': '150', 'k': '2.5'} | 103.44 % | 31.83 % | 7 | 62.58 % |
| 4 | 2024-12-26 → 2025-06-24 | {'n': '150', 'k': '3.5'} | 182.05 % | -23.60 % | 8 | 9.65 % |

Combinaisons voisines (chacune figée sur toutes les périodes de test) :

| Paramètres | Rendement | Sharpe | DD max | Trades |
|---|---|---|---|---|
| {'n': '100', 'k': '2.5'} | 46.04 % | 0.702 | 30.92 % | 36 |
| {'n': '100', 'k': '3.5'} | 47.25 % | 0.709 | 28.14 % | 24 |
| {'n': '150', 'k': '2.5'} | 54.21 % | 0.754 | 32.50 % | 36 |
| {'n': '150', 'k': '3.5'} | 67.35 % | 0.846 | 33.50 % | 23 |
| {'n': '200', 'k': '2.5'} | 33.50 % | 0.556 | 40.09 % | 46 |
| {'n': '200', 'k': '3.5'} | 39.48 % | 0.607 | 38.30 % | 32 |

Par année (paramètres par défaut, période de développement) :

| Année | Stratégie | DD max | Trades | Buy & hold | Meilleure ? |
|---|---|---|---|---|---|
| 2021 | 0.00 % | 0.00 % | 0 | 36.66 % | non |
| 2022 | 0.00 % | 0.00 % | 0 | -65.45 % | oui |
| 2023 | 62.70 % | 20.78 % | 12 | 153.71 % | non |
| 2024 | 54.29 % | 23.71 % | 13 | 111.18 % | non |
| 2025 | -17.47 % | 25.61 % | 16 | -4.78 % | non |

## breakout

Rendement moyen par fenêtre : apprentissage 11.4 % → test 3.01 % (un grand écart = suroptimisation).

| # | Test | Paramètres retenus | Apprentissage | Test | Trades | Buy & hold |
|---|---|---|---|---|---|---|
| 1 | 2023-07-05 → 2024-01-01 | {'n': '20', 'stop_atr': '2'} | 6.26 % | 3.34 % | 2 | 38.21 % |
| 2 | 2024-01-01 → 2024-06-29 | {'n': '20', 'stop_atr': '2'} | 5.42 % | 3.15 % | 4 | 36.39 % |
| 3 | 2024-06-29 → 2024-12-26 | {'n': '20', 'stop_atr': '2'} | 11.65 % | 5.14 % | 4 | 62.58 % |
| 4 | 2024-12-26 → 2025-06-24 | {'n': '20', 'stop_atr': '2'} | 22.28 % | 0.40 % | 2 | 9.65 % |

Combinaisons voisines (chacune figée sur toutes les périodes de test) :

| Paramètres | Rendement | Sharpe | DD max | Trades |
|---|---|---|---|---|
| {'n': '20', 'stop_atr': '2'} | 12.53 % | 1.112 | 5.97 % | 12 |
| {'n': '20', 'stop_atr': '3'} | 7.70 % | 1.013 | 4.17 % | 12 |
| {'n': '55', 'stop_atr': '2'} | 14.14 % | 1.159 | 4.52 % | 6 |
| {'n': '55', 'stop_atr': '3'} | 8.58 % | 1.044 | 3.08 % | 6 |

Par année (paramètres par défaut, période de développement) :

| Année | Stratégie | DD max | Trades | Buy & hold | Meilleure ? |
|---|---|---|---|---|---|
| 2021 | 3.29 % | 2.99 % | 3 | 36.66 % | non |
| 2022 | -4.96 % | 5.10 % | 6 | -65.45 % | oui |
| 2023 | 10.92 % | 3.85 % | 6 | 153.71 % | non |
| 2024 | 7.12 % | 5.97 % | 8 | 111.18 % | non |
| 2025 | -2.43 % | 4.38 % | 6 | -4.78 % | oui |

## pullback

Rendement moyen par fenêtre : apprentissage 35.87 % → test 1.81 % (un grand écart = suroptimisation).

| # | Test | Paramètres retenus | Apprentissage | Test | Trades | Buy & hold |
|---|---|---|---|---|---|---|
| 1 | 2023-07-05 → 2024-01-01 | {'rsi_threshold': '20', 'max_bars': '5'} | 21.19 % | 5.82 % | 5 | 38.21 % |
| 2 | 2024-01-01 → 2024-06-29 | {'rsi_threshold': '30', 'max_bars': '5'} | 32.10 % | 5.33 % | 14 | 36.39 % |
| 3 | 2024-06-29 → 2024-12-26 | {'rsi_threshold': '20', 'max_bars': '5'} | 47.49 % | -3.24 % | 4 | 62.58 % |
| 4 | 2024-12-26 → 2025-06-24 | {'rsi_threshold': '20', 'max_bars': '5'} | 42.71 % | -0.69 % | 8 | 9.65 % |

Combinaisons voisines (chacune figée sur toutes les périodes de test) :

| Paramètres | Rendement | Sharpe | DD max | Trades |
|---|---|---|---|---|
| {'rsi_threshold': '10', 'max_bars': '5'} | 2.53 % | 0.175 | 16.17 % | 7 |
| {'rsi_threshold': '10', 'max_bars': '10'} | 2.53 % | 0.175 | 16.17 % | 7 |
| {'rsi_threshold': '20', 'max_bars': '5'} | 16.95 % | 0.524 | 13.94 % | 27 |
| {'rsi_threshold': '20', 'max_bars': '10'} | 12.01 % | 0.4 | 17.87 % | 27 |
| {'rsi_threshold': '30', 'max_bars': '5'} | -5.77 % | -0.044 | 27.66 % | 46 |
| {'rsi_threshold': '30', 'max_bars': '10'} | 1.14 % | 0.134 | 28.08 % | 44 |

Par année (paramètres par défaut, période de développement) :

| Année | Stratégie | DD max | Trades | Buy & hold | Meilleure ? |
|---|---|---|---|---|---|
| 2021 | 0.00 % | 0.00 % | 0 | 36.66 % | non |
| 2022 | 0.00 % | 0.00 % | 0 | -65.45 % | oui |
| 2023 | 20.97 % | 11.45 % | 15 | 153.71 % | non |
| 2024 | 5.55 % | 17.87 % | 14 | 111.18 % | non |
| 2025 | 3.94 % | 13.11 % | 13 | -4.78 % | oui |

## tsmom_vol

Rendement moyen par fenêtre : apprentissage 109.28 % → test 16.61 % (un grand écart = suroptimisation).

| # | Test | Paramètres retenus | Apprentissage | Test | Trades | Buy & hold |
|---|---|---|---|---|---|---|
| 1 | 2023-07-05 → 2024-01-01 | {'lookback': '30'} | 27.15 % | 44.15 % | 7 | 38.21 % |
| 2 | 2024-01-01 → 2024-06-29 | {'lookback': '30'} | 61.09 % | 12.76 % | 14 | 36.39 % |
| 3 | 2024-06-29 → 2024-12-26 | {'lookback': '30'} | 129.65 % | 5.14 % | 13 | 62.58 % |
| 4 | 2024-12-26 → 2025-06-24 | {'lookback': '60'} | 219.22 % | 4.38 % | 7 | 9.65 % |

Combinaisons voisines (chacune figée sur toutes les périodes de test) :

| Paramètres | Rendement | Sharpe | DD max | Trades |
|---|---|---|---|---|
| {'lookback': '30'} | 66.64 % | 0.943 | 37.30 % | 47 |
| {'lookback': '60'} | 115.92 % | 1.359 | 28.85 % | 37 |
| {'lookback': '90'} | 100.33 % | 1.209 | 19.51 % | 39 |

Par année (paramètres par défaut, période de développement) :

| Année | Stratégie | DD max | Trades | Buy & hold | Meilleure ? |
|---|---|---|---|---|---|
| 2021 | -9.51 % | 24.07 % | 7 | 36.66 % | non |
| 2022 | -31.76 % | 34.54 % | 11 | -65.45 % | oui |
| 2023 | 90.99 % | 17.19 % | 14 | 153.71 % | non |
| 2024 | 52.47 % | 28.85 % | 24 | 111.18 % | non |
| 2025 | 3.87 % | 14.68 % | 14 | -4.78 % | oui |

## Limites

- Une seule paire principale, environ 4,4 ans de développement et un seul cycle de marché.
- 19 combinaisons testées : un bon résultat isolé peut être dû au hasard.
- Le seuil de 200 trades toutes paires confondues reste exigé avant la phase 5.
