# sentimazon

> **Sentiment + Amazon** : ce que les clients pensent vraiment des produits, au-delà des étoiles. Ce
> pipeline ETL collecte des avis Amazon, en analyse le sentiment et prépare les indicateurs utiles aux
> équipes produit et marketing.

> Projet en cours de construction : l'extraction est en place.

## Contexte

Une place de marché veut comprendre ses avis clients pour repérer les produits les plus appréciés, les
défauts qui reviennent et l'évolution de la satisfaction. La source est le jeu de données public
[Amazon Reviews 2023](https://amazon-reviews-2023.github.io/) (McAuley Lab, UC San Diego) : avis, notes,
votes utiles et fiches produits, par catégorie.

## Technologies

| Étape | Choix | Pourquoi |
|---|---|---|
| Extraction | Python - **requests** | téléchargement en flux et filtrage ligne par ligne (mémoire constante) |
| Lac de données | **Google Cloud Storage** (dossier local pour les essais) | zone brute partitionnée par catégorie |
| Transformation | **Apache Spark** | dédoublonnage et agrégations sur des millions d'avis |
| Analyse de sentiment | **TextBlob** | polarité du texte, comparée à la note donnée par le client |
| Entrepôt | **Snowflake** (DuckDB en local) | calcul et stockage séparés, SQL analytique |
| Orchestration | **Apache Airflow** | dépendances entre étapes, reprises et planification |
| Visualisation | **Tableau** | exploration des produits, sentiments et mots-clés |

## Avancement

- [x] Configuration (YAML surchargé par `.env`)
- [x] Extraction : téléchargement par catégorie, champs utiles, lignes illisibles ou incomplètes comptées,
      dépôt dans le lac, catégories déjà présentes ignorées
- [x] Jeu de démonstration hors ligne (avis fictifs, avec défauts à nettoyer)
- [ ] Nettoyage Spark, analyse de sentiment et mots-clés
- [ ] Chargement dans l'entrepôt
- [ ] Orchestration Airflow, Docker Compose et tableau de bord

## Essai rapide

Python 3.10 ou plus récent.

```bash
pip install -r requirements-dev.txt
python -m sentimazon.demo                                          # avis fictifs dans data/lac
python -m sentimazon.extract --categorie All_Beauty --max-avis 50000   # avis réels
pytest
```
