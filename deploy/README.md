# Déploiement sur un VPS Linux : mise à jour automatique des données

La collecte est **incrémentale et idempotente**. Chaque exécution ne télécharge que les bougies
clôturées depuis la dernière bougie connue. Relancer ne crée jamais de doublon, et une exécution
manquée est rattrapée à la suivante. Aucune clé d'API n'est nécessaire : ce sont des données
publiques.

## 1. Installation (une fois)

```bash
sudo useradd --system --create-home --home-dir /opt/copybot copybot
sudo -u copybot git clone <votre dépôt> /opt/copybot      # ou copie des fichiers
cd /opt/copybot
sudo -u copybot python3 -m venv .venv
sudo -u copybot .venv/bin/pip install -e ".[data]"
sudo chmod +x deploy/update_data.sh
sudo -u copybot deploy/update_data.sh                       # 1re collecte (historique complet)
```

Réglez la plateforme, les paires et les unités de temps dans `config/settings.toml`, section `[data]`.

## 2a. Avec systemd (recommandé)

```bash
sudo cp deploy/systemd/copybot-data.service deploy/systemd/copybot-data.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now copybot-data.timer

systemctl list-timers copybot-data.timer        # prochaine exécution
journalctl -u copybot-data.service -n 50        # journal des dernières collectes
sudo systemctl start copybot-data.service       # lancer une collecte tout de suite
```

- Le timer s'exécute à **H+5 min (UTC)**, chaque heure. `Persistent=true` rattrape une exécution
  manquée si le VPS était éteint.
- Un échec (réseau, plateforme, erreur de qualité) marque le service en **failed**. On pourra y
  brancher une alerte (`OnFailure=`) en phase 5.

## 2b. Avec cron (alternative)

```cron
# crontab -e   (utilisateur copybot)
5 * * * * COPYBOT_DIR=/opt/copybot /opt/copybot/deploy/update_data.sh >> /opt/copybot/data/update.log 2>&1
```

Cron utilise l'heure du système : vérifiez-la avec `timedatectl`, ou mettez le VPS en UTC avec
`sudo timedatectl set-timezone UTC`.

## 3. Vérifier

```bash
/opt/copybot/.venv/bin/copybot doctor        # diagnostic global : base, fraîcheur, journaux, protocole (code 0 = OK)
/opt/copybot/.venv/bin/copybot data status   # dernière bougie de chaque série (doit avancer chaque heure)
/opt/copybot/.venv/bin/copybot data check    # code de sortie 0 = aucune bougie impossible

# Journal structuré : une ligne JSON par série et par étape
journalctl -u copybot-data.service -o cat -n 200 | jq -c 'select(.event=="ingest") | {symbol, timeframe, inserted, last}'
```

Le script appelle `copybot doctor --json` à la fin de chaque mise à jour. Il échoue, donc le service
passe en `failed`, si la base est corrompue, si une série contient une bougie impossible ou si la
pré-inscription du protocole v1 a été modifiée.

**Condition de sortie de la phase 1 (ROADMAP) :** 7 jours de mises à jour automatiques sans
intervention. Pendant ces 7 jours, `copybot doctor` ne doit signaler aucun échec et les séries
doivent rester « à jour ».

## Windows : suivi fictif quotidien (gratuit, sur votre PC)

Le suivi avec de l'argent fictif (`copybot paper`) ne décide qu'une fois par jour. Votre PC n'a pas
besoin de rester allumé : la tâche rattrape les jours manqués au démarrage suivant.

```powershell
.\.venv\Scripts\copybot.exe paper init                 # une seule fois : 100 USDT fictifs, début demain
.\.venv\Scripts\copybot.exe paper init --challenger    # facultatif : challenger horaire NON VALIDÉ, en parallèle
.\deploy\windows\installer_tache.ps1                    # tâche planifiée chaque jour à 03:00
.\.venv\Scripts\copybot.exe paper status               # où en sont les 100 USDT fictifs
.\.venv\Scripts\copybot.exe paper review               # revue du carnet de bord (pistes, règles du duel)
```

- Journal d'exécution : `data\forward\taches.log` ; rapport : `data\forward\rapport.md`.
- La tâche télécharge les bougies 1d et 1h (le challenger en a besoin), met à jour les deux suivis, puis publie l'app.
- `copybot doctor` signale un journal altéré ou une tâche arrêtée (aucun jour inscrit depuis 4 jours).
- Pour arrêter : `.\deploy\windows\desinstaller_tache.ps1` (le journal est conservé).
- Coût : 0 €. Aucune clé, aucun compte de plateforme, aucun crédit Claude.

## App iPhone (GitHub Pages, gratuit)

L'app affiche le solde fictif, la courbe contre « acheter et garder », les positions, les ordres
fictifs et la santé du suivi. Elle est générée par `copybot paper export` (interface `app/` +
`status.json`) et publiée sur GitHub Pages par la tâche quotidienne.

1. Sur github.com, créez un dépôt **public vide** (par exemple `copybot-app`), puis
   *Settings → Pages → Deploy from a branch → main / (root)*.
2. Une seule fois, sur le PC (Windows ouvre le navigateur pour vous connecter à GitHub) :

   ```powershell
   .\deploy\windows\publier_app.ps1 -Repo https://github.com/VOTRE-PSEUDO/copybot-app.git
   ```

3. Sur l'iPhone, dans Safari : `https://VOTRE-PSEUDO.github.io/copybot-app/` → bouton Partager →
   « Sur l'écran d'accueil ».

Ensuite la tâche quotidienne republie l'app toute seule. Ce qui est public : uniquement des chiffres
fictifs et le nom de la stratégie (aucune clé, aucun mot de passe, aucune donnée personnelle).
L'export refuse de publier si ses chiffres diffèrent du journal. Pour voir l'app sur le PC :
`copybot paper export` puis ouvrir `outputs\app`.

## Cloud GitHub : suivi fictif sans le PC (gratuit)

Le travail quotidien tourne sur les serveurs de GitHub (GitHub Actions), même PC éteint. Le dépôt de
l'app contient trois branches : `main` (l'app publiée et `.github/workflows/suivi.yml`), `moteur`
(le code) et `etat` (les journaux, écrits uniquement par le cloud, jamais réécrits).

```powershell
.\deploy\cloud\mettre_en_ligne.ps1      # une fois, puis après chaque modification du code
.\deploy\windows\desinstaller_tache.ps1 # la tâche du PC n'est plus utile (un seul écrivain du journal)
.\deploy\cloud\recuperer_etat.ps1   # recopier les journaux du cloud sur le PC (paper status, doctor)
```

- Prix : adresse Binance « données publiques seulement » (`data-api.binance.vision`), car les
  serveurs américains de GitHub sont refusés par `api.binance.com`. Mêmes bougies, vérifié : les
  journaux calculés depuis cette adresse sont identiques à ceux du PC.
- Versions des bibliothèques figées (`deploy/cloud/requirements.txt`) : les mêmes que le PC qui a
  fait la vérification.
- Une erreur (journal qui ne correspond plus, données absentes) arrête le travail : GitHub envoie un
  e-mail au propriétaire du dépôt. Le dépôt est public : aucune clé de plateforme, argent fictif.
- `deploy\windows\publier_app.ps1` ne publie plus rien une fois le cloud en marche.

### Alertes sur le téléphone (facultatif, gratuit, sans compte)

Après chaque suivi, `copybot paper alerts` compare l'app du jour à sa mémoire
(`etat/forward/alertes.json`) et ne prévient que des nouveautés, au plus 6 messages par jour :
achats et ventes fictifs (regroupés), problèmes « attention » et « alerte » du carnet, bilan de la
semaine, nouveau record (au plus une fois par semaine), changement de meneur du duel, décision
possible selon le protocole, rappels de revue (J−7 et jour J), données en retard, suivi en panne.

1. Installer l'application **ntfy** (iPhone ou Android) et s'abonner à un sujet long et impossible à
   deviner (au moins 12 caractères : lettres, chiffres, `-`, `_`). Qui connaît le sujet peut lire
   les messages : ils ne contiennent que des chiffres fictifs.
2. Dans le dépôt GitHub de l'app : Settings → Secrets and variables → Actions → New repository
   secret, nom `NTFY_TOPIC`, valeur = le sujet. C'est tout.

Sans ce secret, rien n'est envoyé (les nouveautés sont notées en silence : pas de rafale le jour de
l'activation, juste un message de bienvenue). Essai local sans rien envoyer :
`copybot paper alerts --status outputs/app/status.json`. ntfy.sh est un service tiers.

## Notes

- **Un seul écrivain à la fois.** DuckDB n'accepte qu'un processus en écriture sur la base ;
  `flock` empêche deux collectes simultanées. Le backtest et le dashboard ouvrent la base en
  **lecture seule**.
- **Fréquence.** Avec des bougies de 1 h, 4 h et 1 jour, une collecte par heure suffit : les bougies
  de 4 h et d'un jour sont simplement récupérées à leur clôture.
- **Sous Windows** (pour tester localement), le Planificateur de tâches peut lancer
  `.venv\Scripts\copybot.exe data fetch` toutes les heures.
