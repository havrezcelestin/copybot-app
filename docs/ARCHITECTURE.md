# Architecture de copybot 1.0

Ce document explique **comment le code est organisé**, **quelles garanties il offre contre les
biais** (et où elles sont vérifiées), et **comment ajouter une stratégie proprement**.

---

## 1. Vue d'ensemble

```
            API publiques des plateformes (ccxt, lecture seule, aucune clé)
                                   │
                    ┌──────────────▼──────────────┐
  Phase 1           │ copybot.data                │  client ccxt (limitation de débit, nouvelles
  Données           │  exchange → ingest → store  │  tentatives), collecte incrémentale, DuckDB,
                    │  quality, timeframes        │  contrôles de qualité, intégrité
                    └──────────────┬──────────────┘
                                   │ bougies clôturées, UTC, Decimal
                    ┌──────────────▼──────────────┐
  Phase 2           │ copybot.backtest            │  moteur bougie par bougie : exécution à l'ouverture
  Moteur            │  models, engine, metrics,   │  suivante, stop-loss et take-profit liés, stop suiveur,
                    │  indicators, strategy, swing│  durée maximale, frais, slippage, sans levier
                    └──────────────┬──────────────┘
                                   │
                    ┌──────────────▼──────────────┐
  Phase 3           │ walkforward, research       │  fenêtres glissantes sans chevauchement, courbe
  Protocole         │                             │  enchaînée hors échantillon, 8 critères, réserve unique
                    └──────────────┬──────────────┘
                                   │ rapports Markdown et JSON, journal de la réserve
                    ┌──────────────▼──────────────┐
  Exploitation      │ cli, doctor, deploy/        │  commandes, diagnostic, systemd/cron, dashboard
                    └─────────────────────────────┘
```

Le **prototype de copy trading**, qui a précédé la v1, vit dans les mêmes sources :
- `eyes` lit des signaux fictifs ;
- `parser` les transforme en ordres structurés ;
- `arms` contient le courtier fictif et le module de risque ;
- `pipeline`, `sweep` et `tracking` orchestrent la simulation, la comparaison des latences et les exports.

Ce prototype fonctionne toujours. Il est documenté dans [PROTOTYPE_COPY_TRADING.md](PROTOTYPE_COPY_TRADING.md).

## 2. Modules

| Module | Rôle |
|---|---|
| `config.py` | Chargement et validation de `config/settings.toml` (pydantic, clés inconnues refusées). Mode `paper` imposé. Clés interdites : `leverage`, `margin`, `short`, `api_key`, `secret`, `password`, `token`. |
| `data/exchange.py` | Client ccxt en **lecture seule** : `enableRateLimit=True`, aucune clé (refus de démarrer si une clé est présente). Erreurs réseau : nouvelles tentatives espacées, plafonnées à 60 s. Autres erreurs : arrêt avec un message clair. |
| `data/ingest.py` | Collecte page par page, reprise après la dernière bougie connue. **Jamais de bougie en cours.** Protections : page vide, page qui ne fait pas avancer, nombre maximal de requêtes. |
| `data/store.py` | DuckDB, clé unique (plateforme, paire, unité de temps, ouverture UTC). Écriture idempotente, journal des rejets et des collectes, export Parquet, `integrity()`. |
| `data/quality.py` | Erreurs (bougie rejetée) contre avertissements (trou, variation extrême, volume nul, prix figé). |
| `backtest/models.py` | `Candle`, actions (`EnterLong`, `ExitLong`, `RaiseStop`), `Trade`. `History` et `IndicatorView` donnent un accès en lecture limité au passé. |
| `backtest/engine.py` | Moteur de backtest (section 4). |
| `backtest/indicators.py` | Indicateurs **causaux** en `Decimal` : moyenne mobile, ATR et RSI de Wilder, plus haut et plus bas des N bougies précédentes, rendement, volatilité réalisée. |
| `backtest/strategy.py`, `swing.py` | Interface `Strategy`, références (`buy_and_hold`, `sma_cross`) et les 4 familles de la phase 3. Registre `STRATEGIES`. |
| `backtest/walkforward.py` | Fenêtres glissantes et comparaison par périodes. |
| `backtest/research.py` | Protocole v1 : courbe enchaînée, critères, verdict, réserve, rapport. |
| `execution/` | **Module d'exécution simulé** (`dry_run`, `paper`) : `gate` (contrôles), `journal` (SQLite WAL, ajout seul, chaînage SHA-256), `runner` (sessions, rejeu dans le même moteur que le backtest), `cli`. Conception : [EXECUTION_DESIGN_draft.md](EXECUTION_DESIGN_draft.md). |
| `doctor.py` | Diagnostic global (section 6). |

## 3. Politique numérique

- **Tout montant, prix, quantité et frais est un `Decimal`.**
  - Les prix lus en base (des nombres flottants) sont convertis par leur représentation décimale la
    plus courte : `Decimal(repr(x))`.
  - Les arrondis vont toujours dans le sens prudent : quantités au pas inférieur, prix d'achat
    vers le haut et de vente vers le bas, frais vers le haut. Tout est arrondi à 1e-8.
- **Seules les statistiques de rendement** (Sharpe, Sortino, volatilité) passent en flottant, à la
  toute fin, sur des rendements déjà calculés.
- **Le cash ne peut jamais devenir négatif.** C'est un invariant du moteur, vérifié à chaque sortie.
  La quantité est réduite d'un pas tant que le coût, frais arrondis compris, dépasse le cash. La
  réimplémentation indépendante a trouvé ce cas : un dépassement de 1e-8.

## 4. Le moteur, bougie par bougie

Pour chaque bougie i :

1. **Ouverture.** L'action décidée à la clôture i − 1 est exécutée au prix d'ouverture de i, avec un
   slippage défavorable et les frais « taker » (ordre au marché).
2. **Pendant la bougie.** Si une position est ouverte, on vérifie le stop et le take-profit, qui
   forment un ordre lié :
   - **saut de prix** sous le stop, ou au-dessus du take-profit : exécution au prix d'ouverture ;
   - **stop et take-profit touchés dans la même bougie** : on suppose le **stop d'abord**, par prudence ;
   - le stop est exécuté au marché (slippage + frais taker), le take-profit comme ordre limite
     (à son prix, frais « maker »).
3. **Clôture.**
   - Le stop suiveur est relevé avec le plus haut de i, **après** les vérifications de l'étape 2.
   - Le capital est valorisé au prix de clôture.
   - Si la durée maximale est atteinte, une sortie est programmée pour l'ouverture de i + 1.
   - Sinon, la stratégie reçoit la bougie i et l'historique ≤ i, et peut renvoyer une action
     (`RaiseStop` s'applique immédiatement, pour les bougies suivantes).

Avec `start_index = k`, les bougies < k servent d'**échauffement** aux indicateurs : le capital et
les trades commencent à k.

## 5. Garanties contre les biais, et où elles sont testées

| Garantie | Mécanisme | Tests |
|---|---|---|
| **Aucun accès au futur (stratégie)** | `History` et `IndicatorView` lèvent `IndexError` au-delà de la bougie courante | `test_backtest.py::test_strategy_sees_only_closed_candles_and_fills_next_open` |
| **Aucun accès au futur (indicateurs)** | Calcul causal : la valeur i n'utilise que les données ≤ i (ou < i pour les plus hauts et plus bas des N bougies **précédentes**) | `test_phase3.py::test_indicators_are_causal` : modifier le futur ne change aucune valeur passée |
| **Aucun accès au futur (stratégies)** | — | `test_phase3.py::test_no_lookahead_each_configuration` : pour **chacune des 19 combinaisons**, remplacer tout le futur ne change aucune décision passée |
| **Exécution réaliste** | Décision à la clôture, exécution à l'ouverture **suivante**, slippage et frais | buy & hold et `sma_cross` identiques à un calcul fait à la main et à une réimplémentation indépendante, à toutes les décimales (`test_backtest*.py`) |
| **Stop suiveur monotone** | `RaiseStop` et le stop suiveur en % ne font que monter, et sont relevés après la bougie | `test_backtest_phase2.py::test_trailing_stop_*`, `test_phase3.py::test_raise_stop_*` |
| **Hypothèse prudente dans la bougie** | Stop avant take-profit ; un saut de prix est exécuté au prix d'ouverture | `test_backtest.py::test_stop_*`, `test_take_profit_*` |
| **Sans levier, sans vente à découvert** | Coût plafonné au cash, une seule position, vente seulement de la quantité détenue | `test_backtest.py::test_full_fraction_never_exceeds_cash`, `test_risk.py`, `test_broker.py` |
| **Fenêtres glissantes sans chevauchement** | Paramètres choisis sur `candles[:début_du_test]` seulement ; périodes de test consécutives ; capital enchaîné | `test_backtest_phase2.py::test_walk_forward_never_peeks_at_test_period`, `test_make_windows` |
| **Pré-inscription** | Protocole écrit avant les tests ; changements seulement en annexe datée ; empreinte SHA-256 contrôlée | `test_release.py::test_preregistration_v1_untouched`, `copybot doctor` |
| **Réserve à usage unique** | Évaluée seulement si les critères 1 à 7 sont remplis ; journal `docs/phase3_holdout_log.md` ; deuxième évaluation refusée | `test_phase3.py::test_holdout_evaluated_once`, `test_run_research_structure_and_holdout_gating` |
| **Exécution simulée identique au backtest** | Le module d'exécution rejoue les bougies dans `Backtester`, via le point de décision `decide` | `test_execution.py::test_strict_parity_with_backtester` (6 stratégies, 1 et 6 passages) |
| **Journal infalsifiable** | SQLite en ajout seul (déclencheurs SQL) et chaînage SHA-256 vérifié ligne à ligne | `test_execution.py::test_verify_detects_tampering_even_without_triggers` |
| **Aucun ordre réel** | Seuls `dry_run` et `paper` existent (config, sessions, contrôles) | `test_execution.py::test_no_real_mode_session`, `test_gate_refuses_non_simulation_modes` |
| **Tests sans réseau** | Les connexions sont bloquées dans les tests de données, de backtest et de recherche | `test_data.py::test_network_guard_is_active` |

## 6. Exploitation

- **Codes de retour :**
  - **0** succès ;
  - **1** erreur métier (« ERREUR : … » sur la sortie d'erreur, sans trace Python) ;
  - **2** commande mal formée ;
  - **141** sortie coupée par le lecteur (par exemple `| head`).
- **Journal structuré :** `copybot data fetch --json` et `copybot data check --json` écrivent une
  ligne JSON par série.
- **`copybot doctor`** contrôle :
  - l'environnement Python ;
  - la configuration ;
  - l'intégrité de DuckDB ;
  - la fraîcheur et la qualité des séries BTC, ETH et SOL ;
  - les journaux JSONL ;
  - le protocole v1 : empreinte de la pré-inscription, seuils du code, état de la réserve, dernier verdict.

  Son code de retour est 1 en cas d'échec.
- **Déploiement :** voir `deploy/README.md`. Le script `update_data.sh` utilise un verrou `flock`
  (un seul écrivain DuckDB), écrit des journaux JSON et lance `doctor` à la fin.

## 7. Ajouter une stratégie proprement

1. **Pré-inscrire d'abord.** Ajoutez l'hypothèse, les règles, la grille (peu de paramètres), les
   valeurs par défaut et les critères à un protocole **avant** de voir le moindre résultat. Pour la
   suite, ce sera le protocole v2 : voir `docs/phase3_preregistration_v2_draft.md`.
2. **Écrire la classe** dans `copybot/backtest/swing.py`, ou dans un nouveau module importé par
   `strategy.py` :

   ```python
   class MaStrategie(Strategy):
       name = "ma_strategie"
       PARAMS = {"n": int, "k": Decimal}  # types utilisés par build_strategy / --param

       def __init__(self, n: int = 50, k: Decimal = Decimal(2)) -> None: ...  # valider les paramètres (ValueError)

       def on_candle(self, ctx: Context) -> Action | None:
           i = ctx.index
           sma = ctx.history.indicator(("sma", self.n), lambda c: ind.sma([x.close for x in c], self.n))
           ...  # lire sma[i], jamais sma[i + 1]
           return EnterLong(fraction=Decimal(1), stop_loss_pct=Decimal(5))  # ou ExitLong / RaiseStop / None

       def describe(self) -> dict:
           return {"name": self.name, "params": {"n": self.n, "k": str(self.k)}}
   ```

   - Les indicateurs passent **toujours** par `ctx.history.indicator(clé, calcul_causal)` : un
     calcul par backtest, et un accès limité au passé.
   - Aucun état ne doit dépendre de données futures. `reset()` remet l'état à zéro entre deux
     backtests.
3. **L'enregistrer** dans `STRATEGIES`, et, si elle entre dans un protocole, déclarer sa grille.
4. **Écrire les tests, avant toute recherche :**
   - un test de comportement sur des données synthétiques ;
   - un test de **non-accès au futur** (modifier le futur ne change pas les décisions passées) ;
   - si elle introduit un indicateur, un test de **calcul manuel** et un test de **causalité**.
5. **Valider le code :** `pytest` (100 %), `ruff check .` et `ruff format --check .`.
6. **Seulement ensuite,** lancer le protocole. Ne jamais modifier une règle après avoir vu un
   résultat hors échantillon : en annexe datée seulement, et sans toucher aux seuils.
