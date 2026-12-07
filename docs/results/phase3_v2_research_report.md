# Phase 3, protocole v2 : rapport de validation

Généré le 2026-12-07T18:37:51+00:00 (UTC). Protocole : `docs/phase3_preregistration_v2.md` (annexes A1 à A3).

- Données de développement (Binance, 1d) : BTC/USDT 2017-08-17 → 2025-11-30 (3028 bougies), ETH/USDT 2017-08-17 → 2025-11-30 (3028 bougies), SOL/USDT 2020-08-11 → 2025-11-30 (1938 bougies).
- Hors échantillon : 2019-08-17 → 2025-08-08, 12 périodes de test de 182 jours, capital enchaîné, frais et slippage compris.
- Réserve finale (déc. 2025 → nov. 2026) : non lue.

## Conclusion

**Aucune famille ne tient la route hors échantillon selon le protocole v2 pré-inscrit. Conclusion honnête : pas de stratégie candidate ; on ne relâche pas les seuils.**

## Résultats hors échantillon (portefeuille BTC, ETH, SOL)

| | Rendement | CAGR | DD max | Sharpe | Calmar | Trades | Coûts ×2 | Coûts ×3 |
|---|---|---|---|---|---|---|---|---|
| **B&H panier** | 2365.04 % | 70.91 % | 81.45 % | 1.105 | 0.871 | — | — | — |
| trend_ma | 23.24 % | 3.56 % | 4.61 % | 0.916 | 0.772 | 192 | 21.63 % | 18.98 % |
| breakout | 112.42 % | 13.43 % | 6.67 % | 1.489 | 2.013 | 86 | 104.86 % | 102.00 % |
| pullback | -3.20 % | -0.54 % | 4.82 % | -0.343 | -0.112 | 155 | -4.95 % | -6.92 % |
| tsmom_vol | 34.51 % | 5.08 % | 4.82 % | 1.172 | 1.055 | 295 | 30.48 % | 26.57 % |

## Critères (✅ rempli, ❌ non rempli)

| Critère | Seuil | trend_ma | breakout | pullback | tsmom_vol |
|---|---|---|---|---|---|
| 1. Sharpe contre panier à volatilité égale | > B&H panier à volatilité égale, p < 0.1 | ❌ Sharpe 0.916 contre 1.333 (p = 0.9686) | ❌ Sharpe 1.489 contre 1.396 (p = 0.3427) | ❌ Sharpe -0.343 contre 0.956 (p = 0.9992) | ❌ Sharpe 1.172 contre 1.234 (p = 0.5843) |
| 2. Drawdown maximal | ≤ 60 % du panier et ≤ 35 % | ✅ 4.61 % (panier 81.45 %) | ✅ 6.67 % (panier 81.45 %) | ✅ 4.82 % (panier 81.45 %) | ✅ 4.82 % (panier 81.45 %) |
| 3. Profit factor | > 1.2 | ✅ 1.809 sur 192 trades | ✅ 4.428 sur 86 trades | ❌ 0.802 sur 155 trades | ✅ 2.004 sur 295 trades |
| 4. Trades | ≥ 100 | ✅ 192 | ❌ 86 | ✅ 155 | ✅ 295 |
| 5. Calmar | > B&H panier | ❌ 0.772 (panier 0.871) | ✅ 2.013 (panier 0.871) | ❌ -0.112 (panier 0.871) | ✅ 1.055 (panier 0.871) |
| 6. Coûts ×2 et ×3 | > 0 % avec coûts ×2 et ×3 | ✅ ×2 : 21.63 %, ×3 : 18.98 % | ✅ ×2 : 104.86 %, ×3 : 102.00 % | ❌ ×2 : -4.95 %, ×3 : -6.92 % | ✅ ×2 : 30.48 %, ×3 : 26.57 % |
| 7. Régimes | baissier : perte < 50 % du panier ; haussier : ≥ 30 % de son gain | ❌ baissier 2 pér. : -0.6 % (panier -53.3 %); neutre 1 pér. : -1.4 % (panier -11.3 %); haussier 9 pér. : 25.7 % (panier 5843.6 %) — règle non remplie en régime haussier | ❌ baissier 2 pér. : 2.8 % (panier -53.3 %); neutre 1 pér. : -0.6 % (panier -11.3 %); haussier 9 pér. : 108.0 % (panier 5843.6 %) — règle non remplie en régime haussier | ❌ baissier 2 pér. : 0.0 % (panier -53.3 %); neutre 1 pér. : 0.4 % (panier -11.3 %); haussier 9 pér. : -3.6 % (panier 5843.6 %) — règle non remplie en régime haussier | ❌ baissier 2 pér. : 1.1 % (panier -53.3 %); neutre 1 pér. : -0.1 % (panier -11.3 %); haussier 9 pér. : 33.2 % (panier 5843.6 %) — règle non remplie en régime haussier |
| 8. Stabilité | ≥ 2/3 | ✅ 6/6 combinaisons positives | ✅ 4/4 combinaisons positives | ❌ 2/6 combinaisons positives | ✅ 3/3 combinaisons positives |
| 9. Sharpe dégonflé | ≥ 0.9 | ❌ 0.4058 (SR jour 0.0479, SR0 0.0530) | ❌ 0.8797 (SR jour 0.0779, SR0 0.0530) | ❌ 0.0004 (SR jour -0.0179, SR0 0.0530) | ❌ 0.6517 (SR jour 0.0613, SR0 0.0530) |
| 10. Réserve finale | seulement si 1 à 9 sont remplis | ❌ non évaluée | ❌ non évaluée | ❌ non évaluée | ❌ non évaluée |
| **Verdict** | | **Rejetée** | **Rejetée** | **Rejetée** | **Rejetée** |

## trend_ma

Référence à volatilité égale : rendement 54.16 %, Sharpe 1.333, DD max 3.90 %.

| # | Test | Paires | Paramètres | Sharpe appr. | Trades appr. | Test | Trades | Panier |
|---|---|---|---|---|---|---|---|---|
| 1 | 2019-08-17 → 2020-02-14 | 2 | {'n': '100', 'k': '2.5'} | 1.308 | 35 | 1.95 % | 5 | 27.10 % |
| 2 | 2020-02-15 → 2020-08-14 | 2 | {'n': '100', 'k': '2.5'} | 1.784 | 25 | 2.01 % | 17 | 34.50 % |
| 3 | 2020-08-15 → 2021-02-12 | 2 | {'n': '100', 'k': '2.5'} | 1.600 | 41 | 10.17 % | 29 | 325.29 % |
| 4 | 2021-02-13 → 2021-08-13 | 2 | {'n': '100', 'k': '2.5'} | 2.302 | 68 | -0.15 % | 21 | 41.64 % |
| 5 | 2021-08-14 → 2022-02-11 | 2 | {'n': '150', 'k': '2.5'} | 1.585 | 65 | -1.35 % | 15 | -11.27 % |
| 6 | 2022-02-12 → 2022-08-12 | 2 | {'n': '150', 'k': '2.5'} | 1.309 | 76 | 0.00 % | 0 | -36.90 % |
| 7 | 2022-08-13 → 2023-02-10 | 3 | {'n': '150', 'k': '3.5'} | 1.904 | 41 | -0.59 % | 3 | -25.93 % |
| 8 | 2023-02-11 → 2023-08-11 | 3 | {'n': '150', 'k': '3.5'} | 0.846 | 35 | 0.47 % | 21 | 28.84 % |
| 9 | 2023-08-12 → 2024-02-09 | 3 | {'n': '150', 'k': '3.5'} | 0.599 | 36 | 7.06 % | 17 | 122.79 % |
| 10 | 2024-02-10 → 2024-08-09 | 3 | {'n': '200', 'k': '3.5'} | 1.073 | 32 | 1.02 % | 26 | 29.51 % |
| 11 | 2024-08-10 → 2025-02-07 | 3 | {'n': '200', 'k': '2.5'} | 0.973 | 87 | 1.00 % | 26 | 26.82 % |
| 12 | 2025-02-08 → 2025-08-08 | 3 | {'n': '150', 'k': '3.5'} | 1.087 | 72 | 0.10 % | 12 | 22.43 % |

Combinaisons figées sur toutes les périodes de test :

| Paramètres | Rendement | Sharpe | DD max | Trades |
|---|---|---|---|---|
| {'n': '100', 'k': '2.5'} | 23.52 % | 0.833 | 6.63 % | 251 |
| {'n': '100', 'k': '3.5'} | 17.74 % | 0.819 | 5.02 % | 177 |
| {'n': '150', 'k': '2.5'} | 24.54 % | 0.874 | 5.45 % | 219 |
| {'n': '150', 'k': '3.5'} | 19.40 % | 0.895 | 3.90 % | 139 |
| {'n': '200', 'k': '2.5'} | 22.64 % | 0.813 | 5.94 % | 226 |
| {'n': '200', 'k': '3.5'} | 15.78 % | 0.746 | 4.76 % | 147 |

## breakout

Référence à volatilité égale : rendement 165.18 %, Sharpe 1.396, DD max 10.04 %.

| # | Test | Paires | Paramètres | Sharpe appr. | Trades appr. | Test | Trades | Panier |
|---|---|---|---|---|---|---|---|---|
| 1 | 2019-08-17 → 2020-02-14 | 2 | {'n': '20', 'stop_atr': '2'} | 0.909 | 19 | 6.50 % | 4 | 27.10 % |
| 2 | 2020-02-15 → 2020-08-14 | 2 | {'n': '20', 'stop_atr': '2'} | 1.105 | 19 | 7.30 % | 6 | 34.50 % |
| 3 | 2020-08-15 → 2021-02-12 | 2 | {'n': '20', 'stop_atr': '2'} | 1.347 | 21 | 42.40 % | 4 | 325.29 % |
| 4 | 2021-02-13 → 2021-08-13 | 2 | {'n': '20', 'stop_atr': '2'} | 2.222 | 20 | 3.34 % | 7 | 41.64 % |
| 5 | 2021-08-14 → 2022-02-11 | 2 | {'n': '20', 'stop_atr': '2'} | 1.980 | 16 | -0.62 % | 6 | -11.27 % |
| 6 | 2022-02-12 → 2022-08-12 | 2 | {'n': '20', 'stop_atr': '2'} | 1.817 | 17 | 1.17 % | 4 | -36.90 % |
| 7 | 2022-08-13 → 2023-02-10 | 3 | {'n': '20', 'stop_atr': '2'} | 2.069 | 24 | 1.59 % | 11 | -25.93 % |
| 8 | 2023-02-11 → 2023-08-11 | 3 | {'n': '20', 'stop_atr': '3'} | 0.819 | 31 | -1.43 % | 10 | 28.84 % |
| 9 | 2023-08-12 → 2024-02-09 | 3 | {'n': '20', 'stop_atr': '2'} | 0.478 | 34 | 16.13 % | 7 | 122.79 % |
| 10 | 2024-02-10 → 2024-08-09 | 3 | {'n': '20', 'stop_atr': '2'} | 0.876 | 33 | 2.10 % | 11 | 29.51 % |
| 11 | 2024-08-10 → 2025-02-07 | 3 | {'n': '20', 'stop_atr': '2'} | 0.979 | 38 | 3.19 % | 9 | 26.82 % |
| 12 | 2025-02-08 → 2025-08-08 | 3 | {'n': '20', 'stop_atr': '2'} | 1.072 | 36 | 2.55 % | 7 | 22.43 % |

Combinaisons figées sur toutes les périodes de test :

| Paramètres | Rendement | Sharpe | DD max | Trades |
|---|---|---|---|---|
| {'n': '20', 'stop_atr': '2'} | 113.38 % | 1.490 | 6.67 % | 86 |
| {'n': '20', 'stop_atr': '3'} | 64.60 % | 1.392 | 4.84 % | 83 |
| {'n': '55', 'stop_atr': '2'} | 79.60 % | 1.182 | 7.15 % | 54 |
| {'n': '55', 'stop_atr': '3'} | 49.32 % | 1.142 | 5.49 % | 48 |

## pullback

Référence à volatilité égale : rendement 11.43 %, Sharpe 0.956, DD max 2.07 %.

| # | Test | Paires | Paramètres | Sharpe appr. | Trades appr. | Test | Trades | Panier |
|---|---|---|---|---|---|---|---|---|
| 1 | 2019-08-17 → 2020-02-14 | 2 | {'rsi_threshold': '30', 'max_bars': '10'} | -0.008 | 23 | -0.42 % | 7 | 27.10 % |
| 2 | 2020-02-15 → 2020-08-14 | 2 | {'rsi_threshold': '30', 'max_bars': '10'} | -0.230 | 29 | 0.47 % | 17 | 34.50 % |
| 3 | 2020-08-15 → 2021-02-12 | 2 | {'rsi_threshold': '20', 'max_bars': '10'} | 0.382 | 29 | 1.25 % | 9 | 325.29 % |
| 4 | 2021-02-13 → 2021-08-13 | 2 | {'rsi_threshold': '30', 'max_bars': '10'} | 0.971 | 66 | -1.32 % | 22 | 41.64 % |
| 5 | 2021-08-14 → 2022-02-11 | 2 | {'rsi_threshold': '30', 'max_bars': '10'} | 0.324 | 70 | 0.37 % | 24 | -11.27 % |
| 6 | 2022-02-12 → 2022-08-12 | 2 | {'rsi_threshold': '30', 'max_bars': '10'} | 0.497 | 87 | 0.00 % | 0 | -36.90 % |
| 7 | 2022-08-13 → 2023-02-10 | 3 | {'rsi_threshold': '10', 'max_bars': '10'} | 0.678 | 19 | 0.00 % | 0 | -25.93 % |
| 8 | 2023-02-11 → 2023-08-11 | 3 | {'rsi_threshold': '10', 'max_bars': '10'} | 0.628 | 18 | 0.13 % | 7 | 28.84 % |
| 9 | 2023-08-12 → 2024-02-09 | 3 | {'rsi_threshold': '10', 'max_bars': '10'} | 0.593 | 16 | -0.17 % | 5 | 122.79 % |
| 10 | 2024-02-10 → 2024-08-09 | 3 | {'rsi_threshold': '30', 'max_bars': '10'} | 0.927 | 64 | -2.47 % | 34 | 29.51 % |
| 11 | 2024-08-10 → 2025-02-07 | 3 | {'rsi_threshold': '30', 'max_bars': '10'} | 0.148 | 98 | -0.65 % | 22 | 26.82 % |
| 12 | 2025-02-08 → 2025-08-08 | 3 | {'rsi_threshold': '20', 'max_bars': '10'} | 0.036 | 77 | -0.41 % | 8 | 22.43 % |

Combinaisons figées sur toutes les périodes de test :

| Paramètres | Rendement | Sharpe | DD max | Trades |
|---|---|---|---|---|
| {'rsi_threshold': '10', 'max_bars': '5'} | -0.06 % | -0.007 | 1.22 % | 48 |
| {'rsi_threshold': '10', 'max_bars': '10'} | 0.07 % | 0.017 | 1.22 % | 48 |
| {'rsi_threshold': '20', 'max_bars': '5'} | -1.15 % | -0.129 | 3.17 % | 140 |
| {'rsi_threshold': '20', 'max_bars': '10'} | -0.32 % | -0.030 | 2.93 % | 134 |
| {'rsi_threshold': '30', 'max_bars': '5'} | -0.55 % | -0.042 | 3.96 % | 239 |
| {'rsi_threshold': '30', 'max_bars': '10'} | 1.00 % | 0.100 | 4.00 % | 230 |

## tsmom_vol

Référence à volatilité égale : rendement 50.37 %, Sharpe 1.234, DD max 6.60 %.

| # | Test | Paires | Paramètres | Sharpe appr. | Trades appr. | Test | Trades | Panier |
|---|---|---|---|---|---|---|---|---|
| 1 | 2019-08-17 → 2020-02-14 | 2 | {'lookback': '90'} | 1.196 | 53 | 0.92 % | 11 | 27.10 % |
| 2 | 2020-02-15 → 2020-08-14 | 2 | {'lookback': '60'} | 1.203 | 55 | 1.96 % | 18 | 34.50 % |
| 3 | 2020-08-15 → 2021-02-12 | 2 | {'lookback': '60'} | 1.422 | 63 | 9.03 % | 19 | 325.29 % |
| 4 | 2021-02-13 → 2021-08-13 | 2 | {'lookback': '30'} | 2.388 | 81 | 2.01 % | 24 | 41.64 % |
| 5 | 2021-08-14 → 2022-02-11 | 2 | {'lookback': '30'} | 2.105 | 78 | -0.13 % | 17 | -11.27 % |
| 6 | 2022-02-12 → 2022-08-12 | 2 | {'lookback': '30'} | 1.738 | 75 | 0.37 % | 13 | -36.90 % |
| 7 | 2022-08-13 → 2023-02-10 | 3 | {'lookback': '30'} | 1.892 | 109 | 0.73 % | 33 | -25.93 % |
| 8 | 2023-02-11 → 2023-08-11 | 3 | {'lookback': '30'} | 0.920 | 113 | 0.47 % | 35 | 28.84 % |
| 9 | 2023-08-12 → 2024-02-09 | 3 | {'lookback': '30'} | 0.618 | 112 | 8.21 % | 30 | 122.79 % |
| 10 | 2024-02-10 → 2024-08-09 | 3 | {'lookback': '30'} | 1.098 | 115 | 1.15 % | 33 | 29.51 % |
| 11 | 2024-08-10 → 2025-02-07 | 3 | {'lookback': '30'} | 1.068 | 128 | 1.66 % | 36 | 26.82 % |
| 12 | 2025-02-08 → 2025-08-08 | 3 | {'lookback': '30'} | 1.134 | 131 | 4.12 % | 26 | 22.43 % |

Combinaisons figées sur toutes les périodes de test :

| Paramètres | Rendement | Sharpe | DD max | Trades |
|---|---|---|---|---|
| {'lookback': '30'} | 40.99 % | 1.340 | 4.82 % | 304 |
| {'lookback': '60'} | 29.52 % | 1.006 | 6.03 % | 278 |
| {'lookback': '90'} | 18.65 % | 0.707 | 7.17 % | 263 |

## Limites

- BTC, ETH et SOL sont très corrélées : la diversification est faible.
- Biais du survivant : ces actifs existent encore et ont réussi.
- Même réussi, ce protocole ne garantit aucun résultat futur.
