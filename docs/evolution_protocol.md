# Protocole d'évolution sous contrôle (suivi FICTIF)

Figé le 8 décembre 2026, avant le premier jour du duel (9 décembre 2026). Son empreinte est
contrôlée par `copybot doctor`. Il ne change que par annexes datées, ajoutées à la fin.

## 0. But et limites

Le bot doit pouvoir s'améliorer avec le temps sans se mentir. Le danger d'un bot qui « se règle
tout seul » sur ses derniers résultats est le surajustement : il colle au passé récent puis se
trompe sur la suite. Donc :

- tout est noté automatiquement (le carnet de bord) ;
- **rien n'est changé automatiquement** : le système propose, une personne décide ;
- toute idée nouvelle est jugée sur des jours qu'elle n'a jamais vus, en argent FICTIF ;
- aucun argent réel, jamais, dans ce protocole. L'adaptateur réel reste hors périmètre. Les
  protocoles de recherche (v1 à v5) et leurs seuils ne sont pas modifiés.

## 1. Carnet de bord (automatique, chaque jour)

Pour chaque bot suivi (principal et challengers), le carnet relit les ordres fictifs et les bougies
clôturées, sans rien changer au calcul des bots :

- **chaque ordre** : date, crypto, achat ou vente, prix, frais, et sa raison en mots simples ;
- **chaque aller-retour** (de l'achat d'une crypto non détenue jusqu'à ce qu'il n'en reste plus) :
  résultat net en USDT et en %, frais compris (coût moyen pondéré) ;
- **les problèmes** (section 2) ;
- **un bilan par semaine** (lundi → dimanche UTC) : rendement du bot et du marché, ordres,
  allers-retours gagnants et perdants, frais, nombre de problèmes ;
- **des statistiques** : taux d'allers-retours gagnants, gain moyen, perte moyenne, rapport
  gains / pertes, meilleur et pire aller-retour, frais totaux.

Le « marché » est l'achat-conservation de BTC, ETH et SOL à parts égales dès le premier jour du
suivi, sans frais (pour le bot principal : le panier déjà calculé par le suivi, frais compris).

## 2. Problèmes détectés (types et seuils figés)

| type | niveau | règle |
|---|---|---|
| `grosse_perte` | attention | aller-retour terminé en perte d'au moins 5 % |
| `frais` | info | aller-retour gagnant avant frais, perdant après frais |
| `sortie_marche` | info | vente limite non remplie, vendue au marché à l'heure suivante (coût noté) |
| `chute` | attention | baisse d'au moins 10 %, puis 20 %, depuis le dernier sommet (une fois par palier et par sommet) |
| `chute` | alerte | baisse d'au moins 33 % depuis le dernier sommet (pire chute vue sur le passé) |
| `retard_marche` | attention | sur 30 jours glissants, le bot fait au moins 10 points de moins que le marché (au plus une fois par 30 jours) |
| `hausse_ratee` | info | semaine complète où le marché monte d'au moins 5 % alors que le bot est resté en cash au moins 80 % du temps |
| `donnees` | attention | bougies en retard de plus de 3 jours (données non téléchargées) |

Une petite perte (moins de 5 %) n'est pas un problème : un bot qui suit les tendances perd souvent
peu et gagne parfois beaucoup. Elle reste visible dans la liste des allers-retours.

## 3. Revue trimestrielle (automatique, tous les 91 jours)

Dates : 9 décembre 2026 + 91 jours × k (première revue le 10 mars 2027). La revue est générée par
`copybot paper review` et affichée dans l'app. Elle contient :

1. le bilan de chaque bot depuis le début ;
2. le décompte des problèmes par type (sur les 91 derniers jours avant la revue) ;
3. des **pistes**, tirées d'une table fixe (section 4) à partir des problèmes les plus fréquents ;
4. l'état des règles de promotion et d'élimination (section 6).

La revue **ne modifie rien** : ni stratégie, ni réglage, ni journal.

## 4. Table fixe des pistes

| problème fréquent | piste à étudier |
|---|---|
| `frais` ou `sortie_marche` | réduire le nombre d'ordres : signaux plus lents, ou rester investi plus longtemps |
| `grosse_perte` | sortie plus tôt sur une perte (stop), à tester comme nouvelle idée |
| `chute` | réduire la taille quand la volatilité monte (comme le bot principal) |
| `retard_marche` ou `hausse_ratee` | filtre de tendance plus réactif, ou part minimale toujours investie |
| `donnees` | problème technique : vérifier la tâche quotidienne, pas la stratégie |

Une piste n'est qu'une question. Elle n'est jamais appliquée telle quelle.

## 5. D'une piste à un nouveau challenger (décision humaine)

1. L'utilisateur choisit (ou non) une piste. Rien ne se fait sans son accord explicite.
2. L'idée est écrite **avant tout essai** dans une annexe datée : règle exacte, réglages, raison.
3. Elle est testée sur la période de développement uniquement (jusqu'au 30 novembre 2025),
   comptée dans le nombre total d'essais (N), avec les mêmes contrôles qu'en v5. La réserve
   entrevue reste fermée tant qu'aucun finaliste n'a passé les critères de son protocole.
4. Si elle est retenue, elle entre dans le duel FICTIF comme nouveau challenger, **figée**, à
   partir du lendemain. Au plus **2 nouveaux challengers par revue**.

## 6. Promotion et élimination (argent fictif uniquement)

Un challenger est comparé au bot principal sur les mêmes jours du duel.

**Promotion** (il devient le bot principal du suivi fictif) si, après au moins **182 jours** de
duel et au moins **30 allers-retours terminés**, les trois conditions sont remplies :

- P1 : sa valeur finale dépasse celle du bot principal ;
- P2 : sa pire chute n'est pas plus profonde que celle du bot principal + 10 points ;
- P3 : il bat le marché, **ou** sa pire chute est au plus la moitié de celle du marché.

**Élimination** (il quitte le duel, son journal est conservé) si :

- E1 : sa chute depuis un sommet atteint 50 % à n'importe quel moment ; ou
- E2 : après 182 jours, il est à la fois au moins 20 points sous le marché et 10 points sous le
  bot principal.

Une promotion ne concerne que le suivi fictif. Passer à de l'argent réel demanderait un autre
protocole, l'adaptateur réel et l'accord explicite de l'utilisateur : hors périmètre ici.

## Annexes

(aucune)
