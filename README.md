# sentimazon

> **Sentiment + Amazon** : ce que les clients pensent vraiment des produits, au-delà des étoiles. Ce
> pipeline ETL collecte des avis Amazon, en analyse le sentiment et prépare les indicateurs utiles aux
> équipes produit et marketing.

Exemple de résultat : [rapport HTML généré sur des avis simulés](docs/apercu-rapport.html)
(à télécharger puis à ouvrir dans un navigateur).

## Contexte

Une place de marché veut exploiter ses avis clients. La source est le jeu de données public
[Amazon Reviews 2023](https://amazon-reviews-2023.github.io/) (McAuley Lab, UC San Diego) : avis, notes,
votes utiles et fiches produits, par catégorie.

Le pipeline répond à cinq questions :

- quels produits recommander, sans se laisser tromper par un 5 sur 5 obtenu avec deux avis ?
- le ton des avis s'améliore-t-il ou se dégrade-t-il au fil des mois ?
- quelles qualités et quels défauts reviennent, pour la catégorie et pour chaque produit ?
- le texte confirme-t-il la note donnée par le client ?
- quels produits suggérer à un client satisfait ?

## Architecture

```mermaid
flowchart LR
    S[Amazon Reviews 2023<br/>JSON Lines compressé] --> E
    subgraph Airflow [DAG Airflow - une tâche par catégorie]
        E[extraire<br/>requests] --> T[transformer<br/>Spark - TextBlob]
        T --> C[charger_et_publier<br/>transactionnel]
    end
    E --> B[(Lac GCS ou local<br/>brut)]
    B --> T
    T --> P[(Lac<br/>propre - agrégats)]
    P --> C
    C --> W[(Snowflake / DuckDB)]
    W --> R[Rapport HTML]
    W --> BI[Tableau]
```

## Technologies

| Étape | Choix | Pourquoi |
|---|---|---|
| Extraction | Python - **requests** | téléchargement en flux et filtrage ligne par ligne (mémoire constante) |
| Lac de données | **Google Cloud Storage** (dossier local pour les essais) | zones brut, propre et agrégats, par catégorie |
| Transformation | **Apache Spark** | dédoublonnage, agrégations et associations sur de gros volumes |
| Analyse de sentiment | **TextBlob** | polarité du texte, comparée à la note donnée par le client |
| Entrepôt | **Snowflake** (DuckDB en local) | calcul et stockage séparés ; même script SQL pour les deux |
| Orchestration | **Apache Airflow 3** | tâches créées à l'exécution selon les catégories demandées, reprises, planification |
| Visualisation | **Tableau** + rapport HTML généré | exploration des agrégats ; rapport autonome à chaque run |
| Conteneurisation | Docker Compose | Airflow et Spark en une commande |

## Démarrage rapide

### Avec Docker

```bash
cp .env.example .env
docker compose up -d --build
```

Airflow est disponible sur http://localhost:8080. Activer le DAG `sentimazon_avis`, puis le lancer avec le
formulaire : catégories, nombre maximal d'avis. La catégorie `Demo_Beauty` utilise des avis fictifs et ne
demande aucun accès au réseau. Le rapport est écrit dans `rapports/`.

### Sans Docker

Il faut Python 3.10 à 3.12 et Java 11 ou 17. Sous Windows, préférer Docker ou WSL : Spark y demande des
binaires Hadoop supplémentaires.

```bash
pip install -r requirements.txt
python -m sentimazon.pipeline --demo                                      # avis fictifs
python -m sentimazon.pipeline --categorie All_Beauty --max-avis 50000     # avis réels
```

Les étapes se lancent aussi une par une : `python -m sentimazon.extract`, `transform`, `load` et `rapport`.

## Choix d'analyse

**Classement des produits.** La note est lissée : chaque produit reçoit 20 avis fictifs à la note moyenne de
la catégorie. Un produit peu commenté reste donc proche de la moyenne tant qu'il n'a pas fait ses preuves.

**Sentiment.** La polarité TextBlob va de -1 à 1 ; le seuil entre positif, neutre et négatif se règle dans
`config/sentimazon.yml`. Le croisement avec la note mesure la fiabilité de l'analyse, et la vue
`v_avis_contradictoires` liste les textes qui contredisent les étoiles.

**Mots-clés.** Un terme est retenu s'il est plus fréquent chez les clients satisfaits (ou mécontents) que dans
les autres avis. Le groupe est défini par la note et non par la polarité : celle-ci vient d'un lexique, et le
raisonnement serait circulaire.

**Suggestions croisées.** Deux produits sont associés s'ils sont bien notés par au moins trois clients
communs. Le lift compare ce nombre à celui attendu si les choix étaient indépendants.

**Limites.** TextBlob est conçu pour l'anglais, ne comprend pas l'ironie et ignore les défauts décrits sans
adjectif ("it stopped working" est jugé neutre).

## Qualité des données

| Règle | Traitement |
|---|---|
| ligne illisible ou champ obligatoire absent | écartée et comptée à l'extraction |
| doublon (même client, même produit, même instant) | version la plus votée conservée |
| note hors de 1 à 5, date impossible | écartée et comptée |
| balises HTML, entités, références de vidéos | retirées du texte |
| avis sans texte | conservé, sans sentiment |
| identifiant du client | remplacé par une empreinte SHA-256 |

Au chargement, une catégorie est remplacée dans une seule transaction, validée seulement si les avis sont
uniques et si les agrégats totalisent exactement le nombre d'avis détaillés. Une relance ne crée pas de
doublons ; un échec laisse la version précédente intacte.

## Modèle de l'entrepôt

| Objet | Rôle |
|---|---|
| `fait_avis` | un avis nettoyé et analysé par ligne |
| `agg_produits` | indicateurs, note lissée et rang de chaque produit |
| `agg_mensuel` | volumes et sentiments par mois |
| `agg_note_sentiment` | croisement de la note et du ton du texte |
| `agg_mots_cles`, `agg_mots_cles_produits` | termes typiques de la catégorie et de chaque produit |
| `agg_associations` | produits appréciés par les mêmes clients |
| `journal_chargements` | historique des chargements |
| `v_synthese_categories`, `v_produits_recommandes`, `v_avis_contradictoires`, `v_suggestions` | vues pour le tableau de bord |

Le montage du tableau de bord est décrit dans [docs/tableau.md](docs/tableau.md).

## Passer sur le cloud

Dans `.env` : `LAC=gs://<bucket>` avec la clé du compte de service, et `ENTREPOT=snowflake` avec les variables
`SNOWFLAKE_*`. Les fichiers Parquet sont alors envoyés par `PUT` puis chargés par `COPY INTO`. Ces variantes
sont couvertes par des tests avec un client GCS simulé et l'émulateur fakesnow, pas encore par un essai sur
de vrais comptes.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

La suite lance un vrai Spark local et exécute les mêmes tests de chargement sur DuckDB et sur Snowflake émulé.
Les tests du DAG sont ignorés si Airflow n'est pas installé.

## Organisation

```
sentimazon/   extract, transform, load, rapport, pipeline, demo
dags/         DAG Airflow
sql/          schéma et vues de l'entrepôt
config/       catégories, sources et seuils
docs/         aperçu du rapport et guide Tableau
tests/
```
