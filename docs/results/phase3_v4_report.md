# Phase 3, protocole v4 (day trading et nouvelles idées) : rapport de l'exploration

Généré le 2026-12-08 13:33 (UTC). Protocole : `docs/phase3_preregistration_v4.md`.

- Période de mesure : 2019-07-01 → 2025-11-30, Binance 1h et 15m, BTC, ETH, SOL, frais 0,1 % et slippage 5 pb.
- Essais comptés : **141** (19 + 77 + 45, annexe A1). Sharpe journalier que le hasard seul atteindrait au mieux : 0.1215.
- B&H panier : rendement 2696.3 %, Sharpe 1.07, DD max 85.1 %.

| essai | rendement | Sharpe | DD max | ordres | coûts ×3 | DSR | p | F1-F6 |
|---|---|---|---|---|---|---|---|---|
| `ema_cross(fast=48, slow=192, tf=1h, regime=oui)` | 2609.5 % | 1.47 | 35.2 % | 666 | 1355.7 % | 0.013 | 0.065 | ✗✗✗✓✓✓ |
| `ema_cross(fast=24, slow=96, tf=1h, regime=oui)` | 2281.5 % | 1.46 | 34.5 % | 1108 | 757.6 % | 0.011 | 0.078 | ✗✗✓✓✓✓ |
| `ema_cross(fast=12, slow=48, tf=1h, regime=oui)` | 1862.7 % | 1.44 | 34.0 % | 2100 | 181.6 % | 0.009 | 0.088 | ✗✗✓✓✓✓ |
| `donchian(n=48, tf=1h, regime=oui)` | 638.8 % | 1.15 | 27.9 % | 1160 | 144.8 % | 0.001 | 0.279 | ✗✗✓✓✓✓ |
| `ema_cross(fast=48, slow=192, tf=1h, regime=non)` | 1283.8 % | 1.09 | 55.5 % | 932 | 512.8 % | 0.001 | 0.355 | ✗✗✗✓✓✓ |
| `donchian(n=96, tf=1h, regime=oui)` | 559.7 % | 1.10 | 32.9 % | 708 | 232.3 % | 0.001 | 0.321 | ✗✗✓✓✓✓ |
| `ema_cross(fast=24, slow=96, tf=1h, regime=non)` | 703.0 % | 0.91 | 56.3 % | 1830 | 60.4 % | 0.000 | 0.652 | ✗✗✗✓✓✓ |
| `always(tf=1h, regime=non)` | 844.0 % | 0.86 | 85.1 % | 3 | 841.2 % | 0.000 | 0.993 | ✗✗✗✓✓✗ |
| `vol_breakout(k=0.7, tf=1h, regime=oui)` | 124.0 % | 0.92 | 14.1 % | 1624 | -57.3 % | 0.000 | 0.420 | ✗✗✓✗✓✓ |
| `ema_cross(fast=12, slow=48, tf=1h, regime=non)` | 568.1 % | 0.86 | 59.7 % | 3721 | -75.7 % | 0.000 | 0.717 | ✗✗✗✗✓✓ |
| `donchian(n=24, tf=1h, regime=oui)` | 302.7 % | 0.85 | 34.6 % | 2068 | -34.2 % | 0.000 | 0.591 | ✗✗✓✗✓✓ |
| `vol_breakout(k=0.7, tf=15m, regime=oui)` | 126.2 % | 0.84 | 26.0 % | 1808 | -63.6 % | 0.000 | 0.498 | ✗✗✓✗✓✓ |
| `vol_breakout(k=0.7, tf=1h, regime=non)` | 146.8 % | 0.79 | 25.6 % | 2782 | -85.7 % | 0.000 | 0.574 | ✗✗✓✗✓✓ |
| `vol_breakout(k=0.7, tf=15m, regime=non)` | 164.9 % | 0.78 | 33.1 % | 3104 | -88.6 % | 0.000 | 0.602 | ✗✗✓✗✓✓ |
| `vol_breakout(k=0.5, tf=15m, regime=oui)` | 141.8 % | 0.76 | 28.6 % | 2570 | -82.7 % | 0.000 | 0.609 | ✗✗✓✗✓✓ |
| `vol_breakout(k=0.5, tf=1h, regime=oui)` | 126.8 % | 0.76 | 25.0 % | 2332 | -78.8 % | 0.000 | 0.585 | ✗✗✓✗✓✓ |
| `donchian(n=96, tf=1h, regime=non)` | 220.4 % | 0.68 | 64.4 % | 1091 | 6.5 % | 0.000 | 0.848 | ✗✗✗✓✓✓ |
| `donchian(n=48, tf=1h, regime=non)` | 228.7 % | 0.68 | 56.8 % | 1963 | -52.3 % | 0.000 | 0.842 | ✗✗✗✗✓✓ |
| `rsi_revert(n=4, x=20, tf=1h, regime=oui)` | 41.2 % | 0.54 | 17.1 % | 2328 | -81.1 % | 0.000 | 0.701 | ✗✗✓✗✓✓ |
| `donchian(n=96, tf=15m, regime=oui)` | 137.4 % | 0.58 | 45.7 % | 2488 | -76.8 % | 0.000 | 0.826 | ✗✗✗✗✓✓ |
| `vol_breakout(k=0.5, tf=15m, regime=non)` | 40.4 % | 0.33 | 61.6 % | 4559 | -98.8 % | 0.000 | 0.937 | ✗✗✗✗✗✓ |
| `vol_breakout(k=0.5, tf=1h, regime=non)` | 33.4 % | 0.30 | 48.5 % | 4097 | -98.1 % | 0.000 | 0.930 | ✗✗✗✗✗✓ |
| `vol_breakout(k=0.3, tf=1h, regime=oui)` | 17.2 % | 0.22 | 52.5 % | 3522 | -96.8 % | 0.000 | 0.947 | ✗✗✗✗✗✓ |
| `vol_breakout(k=0.3, tf=15m, regime=oui)` | 14.8 % | 0.21 | 59.8 % | 3836 | -97.9 % | 0.000 | 0.963 | ✗✗✗✗✗✓ |
| `donchian(n=48, tf=15m, regime=oui)` | -19.0 % | 0.11 | 68.6 % | 4564 | -98.1 % | 0.000 | 0.988 | ✗✗✗✗✗✓ |
| `hours(a=0, b=8, tf=1h, regime=oui)` | -15.7 % | 0.08 | 59.9 % | 6878 | -99.5 % | 0.000 | 0.976 | ✗✗✗✗✗✓ |
| `rsi_revert(n=4, x=20, tf=1h, regime=non)` | -3.3 % | 0.04 | 34.9 % | 3172 | -93.2 % | 0.000 | 0.978 | ✗✗✓✗✗✓ |
| `donchian(n=24, tf=1h, regime=non)` | -43.4 % | -0.05 | 79.2 % | 3695 | -98.2 % | 0.000 | 0.999 | ✗✗✗✗✗✓ |
| `vol_breakout(k=0.3, tf=15m, regime=non)` | -54.3 % | -0.13 | 85.8 % | 6905 | -99.9 % | 0.000 | 0.998 | ✗✗✗✗✗✓ |
| `donchian(n=96, tf=15m, regime=non)` | -62.6 % | -0.21 | 84.6 % | 4478 | -99.5 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `vol_breakout(k=0.3, tf=1h, regime=non)` | -58.8 % | -0.24 | 85.3 % | 6317 | -99.9 % | 0.000 | 0.998 | ✗✗✗✗✗✓ |
| `rsi_revert(n=4, x=30, tf=1h, regime=oui)` | -39.8 % | -0.41 | 47.4 % | 4996 | -98.9 % | 0.000 | 0.999 | ✗✗✗✗✗✓ |
| `rsi_revert(n=2, x=10, tf=1h, regime=oui)` | -42.8 % | -0.65 | 42.8 % | 4894 | -98.9 % | 0.000 | 0.998 | ✗✗✗✗✗✓ |
| `hours(a=0, b=8, tf=1h, regime=non)` | -97.4 % | -0.83 | 97.6 % | 11016 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `donchian(n=48, tf=15m, regime=non)` | -96.2 % | -0.94 | 96.5 % | 8302 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `rsi_revert(n=2, x=10, tf=1h, regime=non)` | -73.5 % | -1.14 | 73.6 % | 6809 | -99.8 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `rsi_revert(n=2, x=20, tf=1h, regime=non)` | -95.0 % | -1.62 | 95.1 % | 13127 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `rsi_revert(n=4, x=30, tf=1h, regime=non)` | -77.7 % | -0.97 | 80.7 % | 6950 | -99.8 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `hours(a=8, b=16, tf=1h, regime=non)` | -99.5 % | -1.57 | 99.6 % | 12836 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `hours(a=16, b=24, tf=1h, regime=non)` | -99.5 % | -1.80 | 99.5 % | 12853 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `hours(a=13, b=21, tf=1h, regime=non)` | -99.8 % | -1.67 | 99.8 % | 12856 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `rsi_revert(n=2, x=20, tf=1h, regime=oui)` | -88.0 % | -1.76 | 88.0 % | 9298 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `hours(a=8, b=16, tf=1h, regime=oui)` | -91.0 % | -1.17 | 92.0 % | 6878 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `hours(a=16, b=24, tf=1h, regime=oui)` | -86.7 % | -1.03 | 91.5 % | 6878 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |
| `hours(a=13, b=21, tf=1h, regime=oui)` | -93.0 % | -1.22 | 96.3 % | 6878 | -99.9 % | 0.000 | 1.000 | ✗✗✗✗✗✓ |

## Conclusion

**Aucun finaliste** : aucune configuration ne remplit F1 à F6. La réserve entrevue n'est pas lue.

Rappel : même une finaliste qui passerait la réserve entrevue ne serait qu'une **candidate au suivi fictif** sur l'avenir, jamais une stratégie validée.
