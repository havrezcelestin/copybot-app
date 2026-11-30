> **Document d'archive.** C'était le README du prototype de copy trading (simulation sur données
> fictives, étude de l'impact de la latence), avant l'évolution vers la recherche de stratégies sur
> données réelles. Il est conservé tel quel : ses commandes (`copybot run`, `copybot sweep-latency`,
> dashboard) fonctionnent toujours. Le point d'entrée actuel est le [README](../README.md).

# Copybot : prototype éducatif de copy trading (simulation uniquement)

> **Prochaine étape :** le projet évolue vers un bot de trading crypto sur données réelles, phase par
> phase. Voir [ROADMAP.md](../ROADMAP.md). Les phases 1 (vraies données) et 2 (moteur de backtest) sont faites.

> **Aucun argent réel, aucun courtier, aucun effet de levier.**
> Copybot est un outil d'apprentissage. Il rejoue des signaux de trading **fictifs** sur des prix
> **simulés**, avec un portefeuille **fictif**. Il ne contient aucune connexion à un courtier, aucune
> clé d'API et aucun appel réseau. Rien dans ce projet n'est un conseil d'investissement.

Le projet reprend une architecture modulaire classique de bot de copy trading :

- **« les yeux »** lisent des signaux : messages d'un canal, déclarations publiques publiées en retard,
  portefeuille publié périodiquement ;
- **un parseur** transforme le texte brut en ordre structuré et validé, ou le refuse avec une raison claire ;
- **« les bras »** exécutent en simulation, derrière un module de risque strict ;
- **un suivi** produit le journal d'audit, les métriques, les exports CSV/JSON et un dashboard local.

Il sert surtout à **mesurer ce que coûte le retard** : retard de la source (une déclaration publiée
45 jours après le trade) et latence d'exécution.

---

## Sommaire

1. [Démarrage rapide](#démarrage-rapide)
2. [Garde-fous](#garde-fous)
3. [Architecture](#architecture)
4. [Commandes](#commandes)
5. [Signaux acceptés](#signaux-acceptés)
6. [Résultats et exports](#résultats-et-exports)
7. [Configuration](#configuration)
8. [Analyse de l'impact de la latence](#analyse-de-limpact-de-la-latence)
9. [Limites](#limites)
10. [Tests](#tests)

---

## Démarrage rapide

Prérequis : Python 3.11 ou plus récent (développé avec 3.12) et Windows, macOS ou Linux.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dashboard,data,dev]"

.\.venv\Scripts\copybot.exe check-config          # vérifie la configuration
.\.venv\Scripts\copybot.exe run                   # une simulation complète (≈ 1 s)
.\.venv\Scripts\copybot.exe sweep-latency         # compare 7 scénarios de retard
.\.venv\Scripts\copybot.exe sweep-latency --informed --seeds 42-61   # idem, avec une source informée
.\.venv\Scripts\streamlit.exe run dashboard/app.py  # dashboard sur http://localhost:8501
```

Sous macOS ou Linux, remplacez `.\.venv\Scripts\` par `.venv/bin/`.

---

## Garde-fous

Ils sont appliqués à plusieurs niveaux : un garde-fou contourné à un niveau est rattrapé au suivant.

| Garde-fou | Où | Comment |
|---|---|---|
| **Simulation obligatoire** | config, pipeline, courtier | `simulation.mode` doit valoir `"paper"`, sinon le programme refuse de démarrer. Le seul « courtier » existant est fictif. |
| **Pas de clés ni de levier dans la config** | config | Les clés contenant `leverage`, `margin`, `short`, `api_key`, `secret`, `password` ou `token` sont interdites. Une clé inconnue est refusée (faute de frappe). |
| **Pas d'effet de levier** | risque, courtier | Le coût d'un achat est calculé au pire (slippage maximal + frais) et doit tenir dans le cash disponible. Le cash des ordres en attente est réservé. Le cash est **revérifié à l'exécution** : si le prix a monté pendant la latence, l'ordre est refusé. Le cash ne peut jamais devenir négatif. |
| **Pas de vente à découvert** | parseur, risque, courtier, position | « short » et « vente à découvert » sont refusés. On ne vend jamais plus que la quantité détenue, moins les ventes déjà en attente. La position elle-même refuse une vente trop grande. |
| **Refuser plutôt que deviner** | parseur | Les formulations vagues (« achète un peu d'Apple »), les nombres sans unité, les séparateurs ambigus (`1,000`), un nom d'entreprise au lieu d'un symbole et les signaux contradictoires sont refusés avec une raison lisible. |
| **Stop-loss cohérent** | parseur, risque | Un stop-loss n'est accepté que sur un achat. Il doit être sous le prix au moment de l'ordre. Il se déclenche au **prix défavorable réel** : en cas de saut de prix, au prix d'ouverture et non au prix du stop. |
| **Limites de taille** | risque | 20 % du capital au plus par position, 2 500 $ au plus par ordre, 10 $ au moins par ordre, 20 ordres par jour au plus, liste de symboles autorisés. |
| **Signaux douteux** | pipeline, risque | Doublons ignorés (empreinte du contenu). Un signal reçu il y a plus de 24 h est refusé. Un signal hors de la période de prix simulés est refusé. |
| **Arrêt d'urgence** | courtier | Au-delà de 25 % de baisse depuis le plus haut, plus aucun achat jusqu'à la fin de la simulation. Les ventes restent permises. |
| **Traçabilité** | journal | Journal JSONL en ajout seul : jamais écrasé, chaque ligne écrite immédiatement. La configuration et la graine sont enregistrées : chaque simulation se reproduit à l'identique. |
| **Données fictives** | données | Déclarants et fonds inventés, prix générés par une graine. |

---

## Architecture

```
                         ┌──────────────────────── horloge simulée ────────────────────────┐
  data/samples/          │                                                                 │
  ┌──────────────┐       │  ┌───────────┐   ┌───────────┐   ┌───────────┐   ┌───────────┐  │   outputs/<simulation>/
  │ canal (txt)  │──┐    │  │  « yeux » │   │  parseur  │   │  risque   │   │ « bras »  │  │   ┌───────────────────┐
  │ déclarations │──┼───►│  │ RawSignal │──►│TradeIntent│──►│   Order   │──►│   Fill    │──┼──►│ journal.jsonl     │
  │ portefeuille │──┘    │  │ (brut)    │   │ (validé)  │   │ (quantité)│   │ (exécuté) │  │   │ summary.json      │
  └──────────────┘       │  └─────┬─────┘   └─────┬─────┘   └─────┬─────┘   └─────┬─────┘  │   │ orders/fills.csv  │
                         │        │ doublon       │ refus         │ refus         │ refus  │   │ rejections.csv    │
                         │        ▼               ▼               ▼               ▼        │   │ equity_curve.csv  │
                         │                   Rejection (étape + raison + message)          │   │ positions.csv     │
                         │                                                                 │   └─────────┬─────────┘
                         │   prix simulés (barres OHLC, graine) ─► exécution, stop-loss,   │             │
                         │                                         courbe du capital       │             ▼
                         └─────────────────────────────────────────────────────────────────┘      dashboard Streamlit
```

À chaque instant simulé (clôture de barre ou réception de signal), le courtier exécute d'abord les
ordres échus et les stop-loss. Les nouveaux signaux sont ensuite dédoublonnés, parsés, contrôlés,
puis soumis au courtier.

```
robot trade/
├── pyproject.toml            dépendances, commande `copybot`, config pytest
├── config/settings.toml      configuration commentée (capital, latence, risque, prix, sources)
├── data/samples/             signaux fictifs + README des scénarios
├── src/copybot/
│   ├── models.py             RawSignal, TradeIntent, Order, Fill, Rejection, Position (Decimal, dates UTC)
│   ├── config.py             chargement et garde-fous de la configuration
│   ├── clock.py              horloge simulée (ne recule jamais)
│   ├── eyes/                 connecteurs simulés : canal, déclarations, portefeuille (différences)
│   ├── parser/               vocabulaire FR/EN et parseur texte / JSON
│   ├── market/               prix synthétiques (graine) ou CSV ; modèle « source informée »
│   ├── arms/                 slippage et frais, module de risque, courtier fictif
│   ├── tracking/             journal JSONL, métriques, exports, lecture des exports
│   ├── data/                 phase 1 : client ccxt, stockage DuckDB, ingestion, contrôles de qualité
│   ├── backtest/             phases 2-3 : moteur, indicateurs, stratégies, fenêtres glissantes, protocole
│   ├── pipeline.py           orchestration d'une simulation
│   ├── sweep.py              comparaison de latences et de graines
│   └── cli.py                commande `copybot`
├── dashboard/app.py          dashboard Streamlit + Plotly
├── deploy/                   mise à jour automatique des données sur VPS (systemd, cron)
├── docs/                     protocole pré-inscrit de la phase 3, journal de la réserve finale
├── tests/                    483 tests pytest (aucun appel réseau)
└── outputs/                  résultats (ignorés par git)
```

**Choix techniques :**
- Python 3.12 et `pydantic` v2 pour la validation ;
- `decimal.Decimal` pour tout ce qui est argent, prix ou quantité ;
- TOML via `tomllib` ;
- `pandas` pour lire les exports ;
- Streamlit et Plotly pour le dashboard ;
- pytest pour les tests.

Aucun SDK de courtier n'est utilisé.

---

## Commandes

| Commande | Rôle |
|---|---|
| `copybot check-config [--config F]` | Valide la configuration et en affiche un résumé. |
| `copybot run` | Lance une simulation complète, écrit le journal et les exports, affiche un résumé. Options : `--latency SECONDES`, `--seed N`, `--informed`, `--output DOSSIER`, `--run-name NOM`, `--quiet`. |
| `copybot sweep-latency` | Compare plusieurs latences sur les mêmes prix et les mêmes signaux (voir l'[analyse](#analyse-de-limpact-de-la-latence)). Options : `--latencies 0,1h,4h,1d,7d,30d` (unités `s`, `m`, `h`, `d`/`j`), `--seeds 42-141`, `--informed`, `--keep-runs`, `--no-instant-copy`, `--output`, `--run-name`. |
| `streamlit run dashboard/app.py` | Dashboard local, avec deux vues : **Simulation** et **Impact de la latence**. |
| `copybot data fetch` | **Phase 1.** Télécharge les vraies bougies crypto via ccxt (données publiques, aucune clé) dans `data/market.duckdb` : l'historique depuis `data.history_start`, puis seulement les nouvelles bougies **clôturées**. Options : `--exchange`, `--symbols BTC/USDT,ETH/USDT`, `--timeframes 1h,4h,1d`, `--since`, `--db`. |
| `copybot data status` | Séries en base, première et dernière bougie (UTC), complétude. |
| `copybot data check` | Contrôles de qualité : doublons, alignement, bougies incohérentes (erreurs) ; trous, variations extrêmes, volume nul, prix figés (avertissements). Code de sortie 1 en cas d'erreur. |
| `copybot data export` | Un fichier Parquet par série (`data/parquet/<plateforme>/<PAIRE>_<unité>.parquet`). |
| `copybot backtest` | **Phase 2.** Backtest réaliste sur les bougies de la base : `Decimal`, frais, slippage, stop-loss et take-profit liés, stop suiveur, durée maximale, exécution à l'ouverture suivante. Options : `--strategy buy_and_hold\|sma_cross`, `--param fast=20` (répétable), `--periods year\|half\|quarter\|N` (comparaison par période contre le buy & hold), `--exchange`, `--symbol`, `--timeframe`, `--start`, `--end`, `--fee-pct`, `--slippage-bps`, `--name`, `--no-export`. Résultats dans `outputs/backtests/<nom>/`. |
| `copybot research` | **Phase 3.** Exécute le protocole pré-inscrit (`docs/phase3_preregistration.md`) sur les 4 familles et produit `outputs/research/<nom>/research_report.md` avec les 8 critères et le verdict. La réserve finale n'est évaluée qu'une fois par famille (journal `docs/phase3_holdout_log.md`). |
| `copybot walkforward` | **Phase 2.** Validation en fenêtres glissantes : paramètres choisis sur l'apprentissage seulement, testés sur la période suivante, capital enchaîné, comparaison au buy & hold. Options : `--grid fast=10,20` (répétable), `--train-bars`, `--test-bars`, `--step-bars`, `--objective sharpe\|return\|calmar`, `--min-trades`, plus celles de `backtest`. |

La mise à jour automatique des données sur un VPS (systemd ou cron) est décrite dans
[deploy/README.md](../deploy/README.md).

Le nom d'une simulation est unique : un dossier existant n'est jamais écrasé.

**Encodage sous Windows :** la commande force l'UTF-8 sur ses sorties et sur la console. Les accents et
les emojis s'affichent correctement dans PowerShell, cmd et Git Bash, y compris quand la sortie est
redirigée. Un caractère impossible à afficher est remplacé au lieu de faire planter le programme.

### Dashboard

- **Vue Simulation :**
  - 6 indicateurs : capital, PnL réalisé et latent, drawdown, exécutions, refus ;
  - onglet **Capital** : la courbe du capital, avec la possibilité de superposer jusqu'à 3 simulations, puis le drawdown dans un graphique séparé ;
  - onglet **Positions** : le PnL par symbole et les positions ouvertes ;
  - onglet **Ordres et exécutions** : des filtres et le coût d'exécution de chaque ordre ;
  - onglet **Refus** : les refus par étape et par raison, avec le texte du signal d'origine ;
  - onglet **Configuration**.
- **Vue Impact de la latence :**
  - l'écart de rendement apparié, avec ses barres d'erreur ;
  - la distribution des rendements par graine ;
  - le coût du retard par source ;
  - les courbes du capital (pour une seule graine).

Le champ « Dossier des résultats » accepte `outputs/`, un dossier de comparaison ou un dossier de simulation.

---

## Signaux acceptés

**Canal (texte, FR/EN)** : une ligne `date ISO | message`.

| Élément | Exemples acceptés |
|---|---|
| Action | `BUY`, `achat`, `achète`, `j'achète` · `SELL`, `vente`, `vends`, `close`, `clôture`, `exit`, `sortie` |
| Symbole | `AAPL`, `$nvda`, `BRK.B` (doit figurer dans la liste autorisée) |
| Quantité | `10 actions`, `2,5 titres`, `0.125 shares` |
| Montant | `1000 $`, `$1000`, `1000 USD`, `1 500 $` |
| Pourcentage | achat : `5 %` du capital · vente : `50 %` de la position · `tout` / `all` (vente seulement) |
| Stop-loss | `SL 120`, `SL: 120.5`, `stop-loss 149,90 $`, `stop à 150` (prix absolu, achat seulement) |

Exemples de refus : `achète un peu d'Apple` (vague), `BUY AAPL 10` (unité manquante),
`BUY Apple 10 actions` (nom au lieu du symbole, avec l'indice « écrivez AAPL »), `SHORT TSLA` (vente à
découvert), `BUY AAPL 1000 €` (mauvaise devise), `SELL MSFT 1 action SL 380` (stop sur une vente).

**Déclarations décalées (JSON)** :
- les champs sont `trade_date`, `disclosed_at` et `transaction` (`purchase`, `sale_full` ou `sale_partial`) ;
- chaque achat déclaré est copié pour un montant fixe (500 $) ;
- une vente totale vend 100 % de notre position, une vente partielle 50 %.

**Portefeuille (JSON)** : des instantanés de poids, comparés deux à deux.
- un poids en hausse déclenche l'achat de l'écart, en % de notre capital ;
- un poids en baisse déclenche la vente de notre position au prorata ;
- une position sortie du portefeuille est vendue entièrement ;
- un écart inférieur à 0,5 point est ignoré comme du bruit ;
- dans un même instantané, les ventes passent avant les achats.

Les scénarios d'exemple sont décrits dans [data/samples/README.md](../data/samples/README.md).

---

## Résultats et exports

Chaque simulation écrit un dossier `outputs/<nom>/` :

| Fichier | Contenu |
|---|---|
| `journal.jsonl` | Un événement par ligne : `run_start` (avec la config), `signal`, `intent`, `order`, `fill`, `rejection` (avec l'étape), `kill_switch`, `run_end`. |
| `summary.json` | Métriques et configuration complète. |
| `orders.csv` | Ordres avec source, statut (FILLED/REJECTED/PENDING), prix obtenu, frais, coût vs prix de décision. |
| `fills.csv` | Exécutions, origine `SIGNAL` ou `STOP_LOSS`. |
| `rejections.csv` | Refus : étape (`ingestion`, `parser`, `risk`, `broker`), raison, explication, signal d'origine. |
| `equity_curve.csv` | Cash, valeur des positions, capital et drawdown à chaque instant simulé. |
| `positions.csv` | Positions finales, PnL réalisé et latent. |

Les CSV sont en UTF-8 avec BOM, pour qu'Excel affiche correctement les accents. Les montants sont
écrits en texte exact.

**Métriques principales :**
- capital final, rendement, PnL réalisé et latent, avec l'identité vérifiée par les tests : *gain = réalisé + latent* ;
- frais, drawdown maximal, part de ventes gagnantes ;
- coût moyen d'exécution ;
- **coût du retard par source** : prix obtenu comparé au prix au moment du trade d'origine, en points de base ;
- décompte des refus par étape et par raison.

Simulation d'exemple (graine 42, sans latence) : 53 signaux, 42 intentions, 27 ordres, 29 exécutions
dont 2 stop-loss, 26 refus. Capital final : 9 973,70 $ (−0,26 %), drawdown maximal 12,71 %.

---

## Configuration

Tout se règle dans [config/settings.toml](../config/settings.toml), qui est commenté. Les sections :

- `[simulation]` : mode (`paper` uniquement), graine, capital, date de début ;
- `[execution]` : latence, slippage (`none`, `fixed_bps` ou `random_bps`), frais, fractions d'actions ;
- `[risk]` : symboles autorisés, limites, âge maximal d'un signal, seuil d'arrêt d'urgence, politique de vente excessive (`reject` ou `clip`) ;
- `[market]` : prix synthétiques (tendance, volatilité, sauts de prix) ou fichier CSV `time,symbol,open,high,low,close`,
  et le modèle « source informée » (`informed_signals`, `informed_alpha_pct`, `informed_half_life_days`) ;
- `[sources]` : fichiers des connecteurs et règles de copie ;
- `[output]` : dossier des résultats.

---

## Analyse de l'impact de la latence

### Ce qu'on mesure

`copybot sweep-latency` lance plusieurs simulations **identiques en tout** (même graine, donc mêmes
prix, mêmes signaux, mêmes garde-fous) en ne changeant qu'un paramètre :

- **la latence d'exécution** : 0, 1 h, 4 h, 1 jour, 7 jours, 30 jours entre la décision et l'exécution ;
- **le retard de la source** : le scénario contrefactuel « trade d'origine » fait comme si chaque
  déclaration et chaque portefeuille avaient été connus **au moment du trade d'origine** et non à leur
  publication. Il est impossible en réalité, mais il chiffre ce que le retard de publication coûte.

Le **coût du retard** est l'écart entre le prix obtenu et le prix au moment du trade d'origine, en
points de base (100 pb = 1 %), positif = défavorable.

Avec `--seeds`, la comparaison est répétée sur plusieurs tirages des prix. L'**écart apparié**
compare chaque scénario à la référence « 0 · publication » **pour une même graine** : les prix étant
identiques, l'écart isole l'effet du retard. On en déduit un `t` (moyenne divisée par l'erreur type).
Si |t| < 2, l'écart n'est pas distinguable du hasard.

### Résultat 1 : une seule graine ne prouve rien

`copybot sweep-latency` (graine 42), dossier `outputs/sweep-seed42` :

| Scénario | Capital final | Rendement | Drawdown max | Coût du retard en pb (canal / déclarations / portefeuille) |
|---|---|---|---|---|
| 0 · trade d'origine | 9 942,15 $ | −0,58 % | 8,58 % | 5 / 5 / 5 |
| 0 · publication | 9 973,70 $ | −0,26 % | 12,71 % | 5 / 472 / −443 |
| 1h · publication | 9 942,71 $ | −0,57 % | 12,67 % | 10 / 482 / −430 |
| 4h · publication | 9 889,40 $ | −1,11 % | 12,68 % | 19 / 412 / −364 |
| 1j · publication | 9 934,56 $ | −0,65 % | 12,75 % | −37 / 441 / −329 |
| 7j · publication | 9 705,60 $ | −2,94 % | 12,49 % | −122 / 754 / −238 |
| 30j · publication | 9 897,50 $ | −1,02 % | 11,41 % | −556 / 556 / −907 |

On serait tenté d'en conclure que « 7 jours de latence coûtent 2,7 points ». Sur un seul tirage, ce
n'est pas démontré. Les coûts par source changent de signe et vont de −900 à +750 pb : c'est du bruit
de marché, pas un effet systématique. Sans retard ni latence (première ligne), il ne reste que le
slippage fixe : 5 pb, comme attendu.

### Résultat 2 : sur 100 graines, aucun effet significatif du retard

`copybot sweep-latency --seeds 42-141` (700 simulations, ≈ 2,5 min), dossier `outputs/sweep-seeds42-141` :

| Scénario | Rendement moyen ± écart-type | Écart apparié vs « 0 · publication » | t | Coût du retard moyen en pb (canal / décl. / portef.) |
|---|---|---|---|---|
| 0 · trade d'origine | 2,00 ± 11,78 % | −1,54 ± 9,03 pt | −1,70 | 5 / 5 / 5 |
| **0 · publication** (référence) | 3,54 ± 11,78 % | — | — | 5 / −25 / −236 |
| 1h · publication | 3,61 ± 11,80 % | +0,08 ± 0,42 pt | 1,84 | 5 / −23 / −240 |
| 4h · publication | 3,65 ± 11,82 % | +0,11 ± 0,83 pt | 1,35 | 1 / −20 / −240 |
| 1j · publication | 3,66 ± 11,62 % | +0,12 ± 2,35 pt | 0,52 | 17 / −23 / −232 |
| 7j · publication | 3,68 ± 11,90 % | +0,14 ± 5,83 pt | 0,25 | −74 / 20 / −256 |
| 30j · publication | 2,85 ± 11,36 % | −0,69 ± 7,87 pt | −0,88 | −59 / −9 / −263 |

**Ce qu'on en retient :**

1. **Aucun scénario n'est significativement différent de la référence** (|t| < 2 partout). Même
   connaître les déclarations dès le trade d'origine ne fait pas mieux en moyenne (−1,54 pt, t = −1,70).
2. **C'est attendu, et c'est la leçon principale.** Les prix simulés sont une marche aléatoire :
   **les signaux copiés n'apportent aucune information sur l'avenir**. Copier plus tôt ou plus tard
   revient à tirer à un autre moment dans le même bruit. Le retard n'est coûteux que si la source a
   un véritable avantage informationnel qui se dissipe avec le temps. Copier en retard un signal sans
   valeur ne coûte rien de plus que le copier à l'heure.
3. **La dispersion écrase tout.**
   - Le rendement varie de ±11,8 points d'un tirage à l'autre, contre des écarts moyens de 0,1 à 1,5 point entre scénarios.
   - Plus la latence augmente, plus l'écart apparié se disperse : ±0,4 point à 1 h, ±7,9 points à 30 jours.
   - Le retard ajoute donc surtout du **risque**, sans changer l'espérance.
4. **À 30 jours de latence, la mécanique change** : des ordres décidés en fin de période ne sont
   jamais exécutés et restent en attente à la fin de la simulation. Ce n'est plus la même stratégie.
5. **Les latences de moins d'une heure sont invisibles ici** : les prix simulés sont des barres
   horaires, donc la résolution est d'une heure.

### Résultat 3 : attention au biais de sélection

Dans le tableau ci-dessus, le coût du retard du portefeuille copié est **très favorable** (−236 pb),
alors qu'une tendance haussière (+8 %/an) devrait rendre un achat retardé de 45 jours **plus cher**
d'environ 100 pb. L'explication tient aux garde-fous eux-mêmes (60 graines, latence 0) :

| Achats copiés du portefeuille | Coût du retard moyen |
|---|---|
| **Tous** les signaux parsés (exécutés ou non) | **+65 pb** (défavorable, cohérent avec la tendance) |
| Seulement les ordres **exécutés** | **−235 pb** (favorable) |

Quand le prix a monté depuis la date d'origine, la position qu'on détient déjà (via le canal ou les
déclarations) vaut plus. La limite de 20 % par position refuse alors l'achat : 196 refus
`POSITION_LIMIT` sur 60 graines. Les achats qui passent sont donc surtout ceux où le prix a
**baissé**. De même, les ventes copiées échouent en `NO_POSITION` quand un stop-loss a déjà vendu la
position.

**Leçon :** une statistique calculée seulement sur les ordres exécutés peut être trompeuse dès que les
filtres de risque dépendent du prix. Pour juger une source, il faut regarder **tous** ses signaux,
pas seulement ceux qui ont passé les filtres.

### Résultat 4 : avec une source informée, le retard coûte vraiment

Les résultats 1 à 3 reposent sur des signaux sans valeur. Pour voir ce qui se passe quand une source
**sait** quelque chose, le modèle « source informée » (`--informed`, ou `market.informed_signals = true`)
fait réagir le prix à chaque trade d'origine :

```
facteur(t) = exp( sens × A × (1 − e^(−(t − t0)/τ)) )      t0 = trade d'origine, τ = demi-vie / ln 2
```

- Le prix dérive dans le sens du trade : il monte après un achat et baisse après une vente.
- L'avantage total est A = 4 %, dont la moitié est acquise en 7 jours (la demi-vie).
- Juste après le trade, rien n'a encore bougé. Copier avec un retard *d* ne capture donc plus
  qu'environ A × 2^(−d/7 j) de l'avantage.
- Les effets de plusieurs signaux sur un même symbole s'additionnent. Les prix de départ et le bruit
  aléatoire sont inchangés.

`copybot sweep-latency --informed --seeds 42-141` (700 simulations), dossier
`outputs/sweep-seeds42-141-informed` :

| Scénario | Rendement moyen ± écart-type | Écart apparié vs « 0 · publication » | t | Coût du retard moyen en pb (canal / décl. / portef.) |
|---|---|---|---|---|
| 0 · trade d'origine | 14,91 ± 14,84 % | **+3,17** ± 10,42 pt | **3,04** | 5 / 5 / 5 |
| **0 · publication** (référence) | 11,74 ± 13,51 % | — | — | 5 / 333 / 221 |
| 1h · publication | 11,66 ± 13,23 % | −0,09 ± 0,90 pt | −0,97 | 6 / 335 / 217 |
| 4h · publication | 11,49 ± 13,24 % | −0,25 ± 1,28 pt | −1,98 | 9 / 334 / 221 |
| 1j · publication | 11,04 ± 13,07 % | **−0,71** ± 2,24 pt | **−3,16** | 68 / 346 / 230 |
| 7j · publication | 8,79 ± 13,01 % | **−2,96** ± 5,56 pt | **−5,31** | 263 / 445 / 90 |
| 30j · publication | 3,96 ± 12,57 % | **−7,78** ± 8,53 pt | **−9,12** | 722 / 453 / 211 |

**Ce qu'on en retient :**

1. **Le retard a maintenant un coût réel, croissant et significatif.** Dès 1 jour de latence
   (t = −3,2), puis −3 points à 7 jours et −7,8 points à 30 jours : copier tard une source qui sait
   quelque chose rend l'essentiel de son avantage au marché.
2. **Le coût du canal suit la courbe du modèle.**
   - Le canal est en temps réel : son coût ne vient que de la latence d'exécution.
   - Il passe de 5 pb (slippage seul) à 68 pb à 1 jour, 263 pb à 7 jours et 722 pb à 30 jours.
   - L'ordre de grandeur attendu est 400 × (1 − 2^(−d/7)), plus le slippage : environ 43 pb à 1 jour
     et 205 pb à 7 jours.
   - Les valeurs mesurées sont un peu plus hautes, parce que les signaux successifs sur un même
     symbole se cumulent.
3. **Le retard de publication coûte déjà la plupart de l'avantage.** Sans aucune latence d'exécution,
   les déclarations publiées 2 à 74 jours après le trade coûtent en moyenne 333 pb, sur un avantage
   total de 400. Supprimer ce retard (scénario « trade d'origine ») rapporte +3,2 points, ce qui est
   significatif (t = 3,0).
4. **Les latences de quelques heures restent noyées dans le bruit** (|t| < 2) avec une demi-vie de
   7 jours. Elles ne compteraient que pour une information qui s'estompe en quelques heures.
5. **La dispersion reste énorme** (±13 points d'un tirage à l'autre). Même avec une vraie source,
   une seule simulation ne permet pas de juger : il faut des comparaisons appariées sur de nombreux
   tirages.

Pour explorer, faites varier l'avantage et la demi-vie : par exemple `informed_alpha_pct = "2"` et
`informed_half_life_days = "1"` dans `config/settings.toml`. Avec une demi-vie d'un jour, l'avantage
d'une déclaration publiée 45 jours après a entièrement disparu.

### Pour aller plus loin

- **Utiliser de vrais historiques de prix** via `market.source = "csv"`.
- **Passer à des barres plus fines** (par exemple 5 minutes) pour étudier des latences de quelques minutes.

---

## Limites

- **Prix synthétiques :** marche aléatoire géométrique avec sauts occasionnels. Il n'y a ni carnet
  d'ordres, ni liquidité, ni horaires de marché : les prix tournent 24 h/24.
- **Exécution simplifiée :** les ordres sont toujours exécutés entièrement, au prix de clôture de la
  dernière barre terminée, plus le slippage.
- **Signaux et portefeuilles d'exemple inventés :** ils servent à illustrer des cas, pas à évaluer une stratégie.
- **Coût du retard :** il ne couvre que les ordres exécutés (voir le biais de sélection ci-dessus).
- **Un prototype pédagogique :** il n'est ni audité ni prévu pour trader réellement. Ce dépôt ne
  contient volontairement aucun moyen de le brancher à un courtier.

---

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Les 483 tests couvrent :

- **Modèles et configuration :** refus du mode réel et des clés interdites.
- **Parseur :** les 3 formats de taille en `Decimal`, les synonymes FR/EN, les refus stricts.
- **Prix :** reproductibilité avec la graine et sauts de prix.
- **Risque :** cash au centime près (frais et slippage inclus), ventes, limites, arrêt d'urgence.
- **Courtier :** latence, stop-loss avec saut de prix, nouvelle vérification du cash à l'exécution.
- **Connecteurs et données d'exemple :** scénarios cohérents avec les prix simulés de la graine 42.
- **Pipeline et ses invariants :**
  - chaque signal a exactement un sort ;
  - le cash ne devient jamais négatif ;
  - aucune quantité n'est jamais négative ;
  - gain = PnL réalisé + latent.
- **Journal et exports, CLI :** dont l'encodage UTF-8 dans une console Windows réglée sur cp1252.
- **Dashboard :** exécuté sans navigateur.
- **Comparaison des latences :** écart apparié et contrefactuel sans retard de source.
- **Données crypto (phase 1), toutes les connexions réseau étant bloquées pendant les tests :**
  - une fausse plateforme sert des bougies générées ;
  - `ccxt` est simulé, avec `enableRateLimit` vérifié, aucune clé transmise, de nouvelles tentatives exponentielles et des erreurs définitives ;
  - pagination, reprise incrémentale, bougie en cours ignorée ;
  - rejets journalisés, doublons fusionnés, trous signalés ;
  - variations extrêmes, prix figés ;
  - écriture idempotente dans DuckDB, export Parquet, commandes `copybot data`.
- **Moteur de backtest (phase 2) :**
  - buy & hold identique à un calcul fait à la main, avec ou sans frais et slippage ;
  - aucun accès au futur, exécution à l'ouverture suivante ;
  - stop-loss et take-profit, y compris en cas de saut de prix et quand les deux sont touchés dans la même bougie ;
  - taille selon le risque, jamais de cash négatif, métriques, exports, commande `copybot backtest` ;
  - stop suiveur (jamais relevé avec le plus haut de la bougie en cours), durée maximale, niveaux en % du prix obtenu ;
  - croisement de moyennes vérifié à la main et par une réimplémentation indépendante ;
  - fenêtres glissantes sans accès à la période de test, capital enchaîné, découpage par période.
- **Phase 3 :**
  - indicateurs comparés à des calculs manuels, et causaux (le futur ne change pas le passé) ;
  - stop relevable ;
  - les 19 combinaisons sans accès au futur ;
  - courbe enchaînée hors échantillon, critères et verdict ;
  - réserve finale évaluée une seule fois.
- **Source informée :**
  - forme exacte du facteur de prix (demi-vie, sens, cumul) ;
  - coût du retard conforme au modèle pour 0, 7 et 45 jours de retard ;
  - effet significatif sur plusieurs graines.
