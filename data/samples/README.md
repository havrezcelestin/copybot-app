# Données d'exemple (toutes fictives)

Ces fichiers alimentent les connecteurs simulés. Aucune donnée réelle : les
déclarants et le fonds sont inventés, les prix sont générés par la graine.
Toutes les dates tiennent dans l'horizon des prix simulés (5 janvier → 4 juillet 2026).

## `channel_signals.txt` : canal texte en temps réel

25 messages, du 5 janvier au 23 mars. Le résultat attendu de chacun est noté en
commentaire dans le fichier. Le mélange couvre :

- 12 signaux valides (quantité, montant, % du capital, % de la position, « tout », stop-loss) ;
- 1 doublon (le même message republié 5 minutes plus tard) ;
- 7 refus du parseur (vague, sans unité, vente à découvert, symbole hors liste, stop sur vente, devise) ;
- 5 refus attendus du module de risque (limite de position, limite d'ordre, stop au-dessus
  du prix, vente sans position, vente supérieure à la position).

## `disclosures.json` : déclarations publiques décalées

12 déclarations de 3 déclarants fictifs. Retards entre le trade et sa publication :

| Retard | Nombre | Rôle dans les tests |
|---|---|---|
| 2 jours | 2 | copie quasi immédiate (référence) |
| 15 à 30 jours | 3 | retard moyen |
| **45 jours** | 6 | délai légal maximal typique : le cœur de l'expérience |
| 74 jours | 1 | déclaration en retard |

S'y ajoutent des achats et des ventes, totales ou partielles, plus un symbole
hors liste (GME). Une vente porte aussi sur une position qu'on ne détiendra peut-être pas.

## `portfolio_snapshots.json` : portefeuille publié 45 jours après sa date

4 instantanés mensuels du « Fonds fictif Alpha ». Signaux générés : 16 au total.

| Passage | Changements | Signaux |
|---|---|---|
| 1er instantané (copie initiale) | 5 positions, dont BRK.B hors liste | 5 achats |
| 1 → 2 | MSFT +6 pts, NVDA 10 → 5 %, TSLA nouvelle, AAPL +0,3 pt (bruit ignoré) | 3 |
| 2 → 3 | AAPL 15,3 → 10 % (vente 34,64 %), NVDA et BRK.B sorties, SPY +2, AMZN nouvelle | 5 |
| 3 → 4 | MSFT sortie, TSLA +6, GOOGL nouvelle | 3 |
