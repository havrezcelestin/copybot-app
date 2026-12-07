# Module d'exécution : conception (BROUILLON)

> **Statut :** l'étape A est **implémentée en simulation uniquement** : modes `dry_run` (par défaut)
> et `paper`. Les étapes B (démo) et C (réel) sont **décrites, pas construites**.
> **Ce code ne contient aucun adaptateur de courtier ni aucun moyen de passer un ordre réel.**
> Rédigé le 30 novembre 2026.

---

## 1. Principes

1. **Tout est refusé par défaut.** Une donnée manquante, une valeur inconnue, une exception ou un mode
   inconnu donnent un **refus journalisé**, jamais un ordre.
2. **On ne bloque jamais une protection.** Les sorties et les relèvements de stop sont toujours
   autorisés, même sans approbation et même si l'arrêt d'urgence est actif.
3. **Le même code que le backtest.** Stratégies, historique, indicateurs et moteur sont réutilisés
   tels quels. La parité est garantie par construction **et** vérifiée par les tests.
4. **Tout est journalisé, en ajout seul.** Chaque bougie clôturée produit un déclencheur, une
   évaluation et une décision, même quand il ne se passe rien.
5. **La réserve finale du protocole v1 reste protégée.** Aucune session ne peut rejouer sa période.

## 2. Modes

| Mode | Effet | État |
|---|---|---|
| `dry_run` (**par défaut**) | Évalue et calcule tous les contrôles (« aurait été accepté ou refusé »), sans **aucun** ordre, même simulé | ✅ étape A |
| `paper` | Exécutions **simulées**, avec les règles exactes du backtest, sur les vraies bougies de la base | ✅ étape A |
| `demo` | Ordres envoyés au **compte démo** de la plateforme (mode bac à sable de ccxt) | ⏳ étape B (phase 5) |
| `live` | Ordres réels | ⛔ étape C (phase 6), **non construit** |

Ces modes sont refusés à **trois niveaux** :
- la configuration (`exec.default_mode` n'accepte que `dry_run` ou `paper`) ;
- la création d'une session ;
- les contrôles avant ordre.

## 3. Circuit d'une bougie

```
bougie clôturée ─► déclencheur ─► évaluation (stratégie, indicateurs) ─► contrôles ─► décision ─► ordre (paper)
                    triggers       rule_evaluations                       (gate)       decisions    orders
                                                                                                      │
                                       exécution simulée à l'ouverture suivante (moteur du backtest) ◄┘
                                       fills, order_events
```

**Reconstruction de l'état.** L'état d'une session n'est jamais stocké à part. À chaque passage
(`copybot exec run`), les bougies sont **rejouées** depuis le début de la session dans le moteur de
backtest (`Backtester`, avec `decide_on_last=True` et un point de décision `decide`) :
- **bougie déjà traitée :** on applique la décision **journalisée**, sans recalculer les contrôles ;
- **nouvelle bougie :** elle passe par les contrôles, puis tout est écrit d'un bloc (tout ou rien) ;
- **divergence :** si le rejeu propose une autre action que celle du journal (code ou données
  modifiés), le passage s'arrête avec une erreur, **sans rien écrire**.

## 4. Contrôles avant ordre (`execution/gate.py`)

Ils sont déterministes, et chacun est journalisé avec son nom, sa valeur, sa limite et son résultat.

| Contrôle | Règle (valeur par défaut) | S'applique à |
|---|---|---|
| Mode | `dry_run` ou `paper` uniquement | tout |
| Approbation | approbation active, non expirée, non révoquée, pour **ce mode** et **ces paramètres exacts** (empreinte) | entrées |
| Arrêt d'urgence | ni global ni propre à la session | entrées |
| Drawdown | < 25 % ; au-delà, **arrêt d'urgence automatique** journalisé | entrées |
| Stop obligatoire | toute entrée doit avoir un stop | entrées |
| Risque au stop | perte si le stop est touché ≤ **1 %** du capital | entrées |
| Exposition | ≤ 100 % du capital sur la paire (sans levier) | entrées |
| Ordres sur 24 h | < 4 | entrées |
| Perte sur 24 h | < 5 % | entrées |
| Délai de décision | ≤ 120 min après la clôture (déclencheurs « live ») | entrées |
| Écart de prix | ≤ 5 % entre le prix de décision et le dernier prix connu (« live ») | entrées |
| Doublon | identifiant d'ordre client **unique** (session, bougie, action) | ordres |

Avec les limites par défaut, les familles de la phase 3 qui engagent tout le capital avec un stop
large (par exemple `trend_ma`) sont **refusées** : leur risque au stop dépasse de loin 1 %. Les
contrôles font ainsi leur travail, même sur une simulation.

## 5. Approbations et sessions

- Une **session** fige :
  - la stratégie et ses paramètres (avec leur empreinte) ;
  - la paire et l'unité de temps ;
  - le mode, le capital fictif et les coûts ;
  - le début, plus la fin en cas de rejeu.
- **Session normale :** elle ne traite que les bougies qui **s'ouvrent après sa création**.
- **Session de rejeu :** il faut une fin explicite. Sur les séries du protocole (Bybit
  BTC/ETH/SOL, 1d), la fin doit précéder le **1er décembre 2025**, début de la réserve finale.
- **Approbation :**
  - seulement en `paper`, avec un auteur et un motif obligatoires ;
  - elle expire au bout de 30 jours ;
  - `demo` ou `live` est **refusé : « hors périmètre »** ;
  - une révocation est une **nouvelle ligne**, jamais une modification.
- **Pour les étapes B et C,** l'approbation exigera en plus un verdict **« Retenue »** du protocole,
  avec l'empreinte du rapport. Aujourd'hui, aucune stratégie ne l'a obtenu.

## 6. Journal `data/execution.sqlite` (`execution/journal.py`)

**Configuration :** SQLite en **WAL**, `synchronous=FULL`, clés étrangères actives. Le fichier est
ignoré par git.

| Table | Contenu |
|---|---|
| `journal` | **Chaîne** : numéro, date, table, identifiant, contenu canonique, empreinte précédente, empreinte |
| `sessions` | Stratégie, paramètres et empreinte, série, mode, période, capital, coûts, auteur |
| `approvals` | Approbation ou révocation, modes, auteur, motif, expiration |
| `triggers` | Une ligne par bougie et par session (unique), type (`live` ou `replay`), version du code, empreinte de la config |
| `rule_evaluations` | Action proposée, **valeurs des indicateurs à cet instant**, cash, capital, position |
| `decisions` | Résultat (`no_action`, `approved`, `refused`, `dry_run`), effective (0 ou 1), **chaque contrôle**, raisons, approbation |
| `orders` | Identifiant client unique, entrée ou sortie, action, prix de référence, mode |
| `order_events`, `fills` | Exécution, rejet à l'exécution, sortie liée (stop, take-profit) ; quantité, prix, frais |
| `kill_switch_events` | Activation ou levée, globale ou par session, auteur (y compris « système ») |

**Protections :**
- **Ajout seul :** des déclencheurs SQL `BEFORE UPDATE` et `BEFORE DELETE` sur **toutes** les tables
  refusent toute modification et toute suppression.
- **Chaînage :** `empreinte = SHA-256(empreinte précédente + contenu canonique)`. Chaque ligne
  métier est recopiée dans la chaîne.
- **Vérification :** `copybot exec verify` et `copybot doctor` recalculent la chaîne et comparent
  chaque ligne métier à sa copie. Une altération est détectée **même si les déclencheurs SQL ont été
  supprimés**.
- **Limite :** une réécriture complète de la chaîne ne serait pas détectée par la chaîne seule.
  L'empreinte de tête affichée par `exec verify` peut être relevée et conservée ailleurs.
- **Typage :** les booléens sont stockés en entiers. C'est une régression testée : stocké en texte,
  `"0"` aurait été lu comme « vrai », et un refus serait devenu une acceptation au rejeu.

## 7. Commandes

```
copybot exec create  --name N --strategy S [--param k=v] [--mode dry_run|paper] --by AUTEUR
                     [--replay-from DATE --replay-to DATE]
copybot exec approve --name N --by AUTEUR --reason MOTIF          (paper seulement)
copybot exec revoke  --name N --by AUTEUR --reason MOTIF
copybot exec run     [--name N]                                    (une passe : bougies clôturées)
copybot exec status | log [--name N] [--limit 20] [--json] | verify
copybot exec kill | release  [--name N] --by AUTEUR --reason MOTIF
```

**Déploiement (proposition) :** un timer systemd à H+7 min, après la mise à jour des données de
H+5 min, qui lance `copybot exec run`.

## 8. Garanties vérifiées par les tests (`tests/test_execution.py`)

- **Parité stricte avec `Backtester`** pour 6 stratégies, en **1 passage et en 6 passages** :
  - mêmes trades, même courbe de capital, même position ouverte, même action en attente ;
  - les exécutions journalisées sont identiques, à la décimale près, à celles du moteur ;
  - un déclencheur par bougie, et la chaîne reste intacte.
- **Les refus restent des refus** au rejeu, quel que soit le découpage des passages.
- **`dry_run`** ne crée aucun ordre ni aucune exécution, mais journalise chaque contrôle.
- **Arrêts :**
  - une session `paper` non approuvée n'entre jamais ;
  - l'arrêt d'urgence manuel bloque les entrées, et l'arrêt automatique se déclenche sur drawdown.
- **Intégrité :**
  - une divergence arrête le passage sans aucune écriture ;
  - un passage relancé n'écrit rien de nouveau (idempotence) ;
  - toute falsification est détectée, y compris après suppression des déclencheurs SQL.
- **Garde-fous :**
  - tous les modes réels sont refusés (création, approbation, contrôles) ;
  - la réserve est protégée sur BTC, ETH et SOL ;
  - chaque contrôle est capable, à lui seul, de provoquer un refus.

## 9. Étapes suivantes (non construites)

**Étape B, démo (phase 5) :**
- un `DemoAdapter` (ccxt en mode bac à sable), avec des clés de **démo** dans un `.env` saisi par vous ;
- des ordres liés stop et take-profit chez la plateforme ;
- un **rapprochement** régulier des positions entre le bot et la plateforme ;
- de nouvelles tables `reconciliations` et `adapter_errors`.

**Étape C, réel (phase 6) :** à envisager seulement après une stratégie « Retenue » **et** plusieurs
mois de démo cohérents. Les conditions prévues, **toutes** cumulatives :
- `exec.default_mode = "live"`, qui reste refusé par la configuration actuelle ;
- une approbation spécifique au mode `live`, adossée au rapport « Retenue » ;
- des clés sans droit de retrait, saisies par vous ;
- une **activation interactive** (une phrase à taper dans un terminal, refusée hors terminal), qui expire.

**Claude ne saisira aucune clé et n'activera pas ce mode.**
