# Phase 3, protocole v5 (day trading avec ordres limites) : rapport de l'exploration

Généré le 2026-12-08 15:00 (UTC). Protocole : `docs/phase3_preregistration_v5.md`.

- Période de mesure : 2019-07-01 → 2025-11-30, Binance 1h et 15m, BTC, ETH, SOL, ordres limites, frais 0,075 % (slippage 5 pb sur les ventes de secours).
- Essais comptés : **186** (19 + 77 + 45 + 45). Sharpe journalier que le hasard seul atteindrait au mieux : 0.1204.
- B&H panier : rendement 2702.3 %, Sharpe 1.07, DD max 85.0 %.

| essai | rendement | Sharpe | DD max | ordres | coûts ×3 | DSR | p | F1-F6 |
|---|---|---|---|---|---|---|---|---|
| `ema_cross(fast=12, slow=48, tf=1h, regime=oui)` | 2585.8 % | 1.58 | 31.4 % | 2100 | 886.1 % | 0.026 | 0.034 | ✗✓✓✓✓✓ |
| `ema_cross(fast=24, slow=96, tf=1h, regime=oui)` | 2792.2 % | 1.54 | 33.5 % | 1108 | 1622.2 % | 0.022 | 0.048 | ✗✓✓✓✓✓ |
| `ema_cross(fast=48, slow=192, tf=1h, regime=oui)` | 2858.5 % | 1.51 | 34.4 % | 666 | 2054.4 % | 0.020 | 0.050 | ✗✓✓✓✓✓ |
| `rsi_revert(n=4, x=20, tf=1h, regime=oui)` | 122.8 % | 1.20 | 9.9 % | 2320 | -21.1 % | 0.004 | 0.173 | ✗✗✓✗✓✓ |
| `donchian(n=48, tf=1h, regime=oui)` | 761.3 % | 1.24 | 25.0 % | 1160 | 392.7 % | 0.002 | 0.200 | ✗✗✓✓✓✓ |
| `vol_breakout(k=0.7, tf=1h, regime=oui)` | 198.0 % | 1.22 | 13.2 % | 1622 | 28.8 % | 0.001 | 0.199 | ✗✗✓✓✓✓ |
| `ema_cross(fast=48, slow=192, tf=1h, regime=non)` | 1465.4 % | 1.14 | 53.7 % | 932 | 932.5 % | 0.001 | 0.288 | ✗✗✗✓✓✓ |
| `donchian(n=96, tf=1h, regime=oui)` | 621.7 % | 1.16 | 32.2 % | 708 | 409.7 % | 0.001 | 0.269 | ✗✗✓✓✓✓ |
| `vol_breakout(k=0.7, tf=1h, regime=non)` | 293.5 % | 1.15 | 20.2 % | 2778 | -8.0 % | 0.001 | 0.271 | ✗✗✓✗✓✓ |
| `vol_breakout(k=0.7, tf=15m, regime=non)` | 351.6 % | 1.15 | 26.2 % | 3102 | -9.7 % | 0.001 | 0.276 | ✗✗✓✗✓✓ |
| `vol_breakout(k=0.7, tf=15m, regime=oui)` | 219.1 % | 1.17 | 21.0 % | 1808 | 25.9 % | 0.001 | 0.240 | ✗✗✓✓✓✓ |
| `vol_breakout(k=0.5, tf=15m, regime=oui)` | 276.1 % | 1.09 | 25.3 % | 2570 | -1.6 % | 0.001 | 0.314 | ✗✗✓✗✓✓ |
| `ema_cross(fast=12, slow=48, tf=1h, regime=non)` | 1062.3 % | 1.05 | 52.6 % | 3721 | 99.7 % | 0.001 | 0.422 | ✗✗✗✓✓✓ |
| `vol_breakout(k=0.5, tf=1h, regime=oui)` | 232.2 % | 1.08 | 22.9 % | 2332 | -0.5 % | 0.001 | 0.320 | ✗✗✓✗✓✓ |
| `ema_cross(fast=24, slow=96, tf=1h, regime=non)` | 963.6 % | 1.01 | 53.9 % | 1830 | 366.5 % | 0.000 | 0.498 | ✗✗✗✓✓✓ |
| `donchian(n=24, tf=1h, regime=oui)` | 375.3 % | 0.94 | 30.4 % | 2068 | 87.0 % | 0.000 | 0.496 | ✗✗✓✓✓✓ |
| `always(tf=1h, regime=non)` | 844.7 % | 0.86 | 85.1 % | 3 | 843.3 % | 0.000 | 0.993 | ✗✗✗✓✓✗ |
| `donchian(n=48, tf=1h, regime=non)` | 329.9 % | 0.79 | 54.0 % | 1961 | 60.9 % | 0.000 | 0.723 | ✗✗✗✓✓✓ |
| `vol_breakout(k=0.5, tf=15m, regime=non)` | 217.7 % | 0.79 | 45.0 % | 4559 | -72.1 % | 0.000 | 0.637 | ✗✗✗✗✓✓ |
| `donchian(n=96, tf=1h, regime=non)` | 281.6 % | 0.76 | 63.7 % | 1087 | 118.3 % | 0.000 | 0.768 | ✗✗✗✓✓✓ |
| `donchian(n=96, tf=15m, regime=oui)` | 255.8 % | 0.80 | 34.5 % | 2486 | 6.1 % | 0.000 | 0.644 | ✗✗✓✓✓✓ |
| `rsi_revert(n=4, x=20, tf=1h, regime=non)` | 78.0 % | 0.68 | 25.0 % | 3152 | -54.3 % | 0.000 | 0.648 | ✗✗✓✗✓✓ |
| `vol_breakout(k=0.5, tf=1h, regime=non)` | 171.8 % | 0.73 | 30.3 % | 4097 | -69.0 % | 0.000 | 0.670 | ✗✗✓✗✓✓ |
| `vol_breakout(k=0.3, tf=15m, regime=oui)` | 149.1 % | 0.66 | 46.2 % | 3836 | -67.5 % | 0.000 | 0.748 | ✗✗✗✗✓✓ |
| `vol_breakout(k=0.3, tf=1h, regime=oui)` | 126.5 % | 0.64 | 37.8 % | 3518 | -64.3 % | 0.000 | 0.736 | ✗✗✗✗✓✓ |
| `rsi_revert(n=4, x=30, tf=1h, regime=oui)` | 52.4 % | 0.51 | 21.5 % | 4954 | -82.3 % | 0.000 | 0.785 | ✗✗✓✗✓✓ |
| `hours(a=0, b=8, tf=1h, regime=oui)` | 132.6 % | 0.57 | 50.4 % | 6878 | -85.4 % | 0.000 | 0.809 | ✗✗✗✗✗✓ |
| `rsi_revert(n=2, x=10, tf=1h, regime=oui)` | 31.1 % | 0.42 | 16.7 % | 4850 | -83.7 % | 0.000 | 0.792 | ✗✗✓✗✓✓ |
| `vol_breakout(k=0.3, tf=15m, regime=non)` | 86.2 % | 0.44 | 65.5 % | 6905 | -95.6 % | 0.000 | 0.936 | ✗✗✗✗✓✓ |
| `donchian(n=48, tf=15m, regime=oui)` | 58.1 % | 0.37 | 53.6 % | 4550 | -78.1 % | 0.000 | 0.949 | ✗✗✗✗✓✓ |
| `vol_breakout(k=0.3, tf=1h, regime=non)` | 40.8 % | 0.33 | 62.1 % | 6309 | -95.2 % | 0.000 | 0.957 | ✗✗✗✗✗✓ |
| `donchian(n=24, tf=1h, regime=non)` | -11.4 % | 0.13 | 71.8 % | 3691 | -85.7 % | 0.000 | 0.995 | ✗✗✗✗✗✓ |
| `donchian(n=96, tf=15m, regime=non)` | -20.0 % | 0.09 | 73.9 % | 4476 | -92.0 % | 0.000 | 0.999 | ✗✗✗✗✗✓ |
| `rsi_revert(n=4, x=30, tf=1h, regime=non)` | -20.5 % | -0.08 | 52.9 % | 6890 | -95.9 % | 0.000 | 0.998 | ✗✗✗✗✗✓ |
| `hours(a=16, b=24, tf=1h, regime=oui)` | -37.6 % | -0.15 | 76.6 % | 6878 | -98.3 % | 0.000 | 0.994 | ✗✗✗✗✗✓ |
| `rsi_revert(n=2, x=10, tf=1h, regime=non)` | -26.7 % | -0.23 | 41.5 % | 6741 | -95.8 % | 0.000 | 0.997 | ✗✗✗✗✗✓ |
| `hours(a=0, b=8, tf=1h, regime=non)` | -82.2 % | -0.28 | 85.1 % | 12856 | -99.8 % | 0.000 | 0.999 | ✗✗✗✗✗✓ |
| `donchian(n=48, tf=15m, regime=non)` | -84.0 % | -0.49 | 88.9 % | 8282 | -99.7 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `hours(a=13, b=21, tf=1h, regime=oui)` | -66.5 % | -0.44 | 88.0 % | 6878 | -99.1 % | 0.000 | 0.999 | ✗✗✗✗✗✓ |
| `hours(a=8, b=16, tf=1h, regime=oui)` | -63.8 % | -0.46 | 75.8 % | 6878 | -98.7 % | 0.000 | 0.999 | ✗✗✗✗✗✓ |
| `rsi_revert(n=2, x=20, tf=1h, regime=oui)` | -45.6 % | -0.51 | 47.9 % | 9154 | -98.8 % | 0.000 | 0.998 | ✗✗✗✗✗✓ |
| `rsi_revert(n=2, x=20, tf=1h, regime=non)` | -69.3 % | -0.67 | 74.4 % | 12901 | -99.7 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `hours(a=16, b=24, tf=1h, regime=non)` | -90.1 % | -0.74 | 92.9 % | 12853 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `hours(a=8, b=16, tf=1h, regime=non)` | -94.5 % | -0.87 | 95.8 % | 12856 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `hours(a=13, b=21, tf=1h, regime=non)` | -96.4 % | -0.90 | 98.2 % | 12856 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |

## Conclusion

**Aucun finaliste** : aucune configuration ne remplit F1 à F6. La réserve entrevue n'est pas lue.

Rappel : même une finaliste qui passerait la réserve entrevue ne serait qu'une **candidate au suivi fictif** sur l'avenir, jamais une stratégie validée.
