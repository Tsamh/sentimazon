# Tableau de bord Tableau

Les agrégats sont déjà calculés dans l'entrepôt : Tableau se contente de filtrer et d'afficher.

## Connexion

- **Snowflake** : connecteur natif, serveur `<compte>.snowflakecomputing.com`, puis l'entrepôt, la base et le
  schéma du fichier `.env`.
- **DuckDB** : installer le [connecteur DuckDB](https://duckdb.org/docs/stable/guides/data_viewers/tableau)
  et ouvrir `data/sentimazon.duckdb`. Fermer Tableau pendant un chargement, car DuckDB n'accepte qu'un
  seul processus en écriture.

## Sources

Créer une source par vue ou table, sans jointure physique entre les agrégats : leurs grains sont différents
et les volumes seraient comptés plusieurs fois. Relier les sources par `categorie` (et `produit_id` si besoin).

| Objet | Grain | Usage |
|---|---|---|
| `v_synthese_categories` | catégorie | indicateurs de la première page |
| `agg_mensuel` | catégorie, mois | évolution du sentiment |
| `agg_produits` | produit | classement, prix, note lissée |
| `v_produits_recommandes` | produit | sélection prête à l'emploi |
| `agg_mots_cles`, `agg_mots_cles_produits` | terme | qualités et défauts cités |
| `agg_note_sentiment` | note, sentiment | fiabilité de l'analyse |
| `v_suggestions` | couple de produits | ventes croisées |
| `v_avis_contradictoires` | avis | relecture manuelle |

## Champs calculés

Une moyenne de moyennes serait fausse : les indicateurs sont recalculés à partir des volumes.

```
// Part d'avis positifs
SUM([Nb Positifs]) / SUM([Nb Positifs] + [Nb Neutres] + [Nb Negatifs])

// Note moyenne pondérée
SUM([Note Moyenne] * [Nb Avis]) / SUM([Nb Avis])

// Sentiment net, de -1 à 1
(SUM([Nb Positifs]) - SUM([Nb Negatifs])) / SUM([Nb Avis])
```

## Feuilles conseillées

| Tableau de bord | Feuilles |
|---|---|
| **Vue d'ensemble** | indicateurs clés - part positive et négative par mois - sentiment net par catégorie |
| **Produits** | nuage `Nb Avis` (échelle logarithmique) x `Note Lissee`, couleur selon la part positive - classement |
| **Voix du client** | termes positifs et négatifs en barres, action de filtre depuis le produit sélectionné |
| **Recommandations** | tableau `v_suggestions` trié par lift, filtre sur le nombre de clients en commun |

Palette : bleu pour positif, gris pour neutre, rouge pour négatif. Cette opposition reste lisible pour les
personnes daltoniennes, contrairement au couple vert et rouge.

Le [rapport HTML](apercu-rapport.html) reprend ces feuilles et permet de vérifier les chiffres affichés.
