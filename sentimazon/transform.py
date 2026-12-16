"""Transformation Spark : nettoyage des avis, analyse de sentiment, agrégats et mots-clés.

Pour chaque catégorie, les fichiers de la zone brute sont lus avec un schéma explicite, puis :
1. nettoyage : dédoublonnage, notes et dates invalides écartées et comptées, balises HTML retirées ;
2. sentiment : polarité TextBlob du titre et du texte, comparée à la note donnée par le client ;
3. agrégats : produits, mois, note x sentiment, mots-clés, produits appréciés par les mêmes clients.
Les résultats sont déposés en Parquet dans les zones propre/ et agregats/ du lac.

Utilisation :
    python -m sentimazon.transform                          # catégories de la configuration
    python -m sentimazon.transform --categorie Gift_Cards
"""
from __future__ import annotations

import argparse
import logging
import os
import shutil
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from pyspark.sql import Column, DataFrame, SparkSession, Window
from pyspark.sql import functions as F
from pyspark.sql.types import (ArrayType, BooleanType, DoubleType, LongType, StringType, StructField, StructType)

from .config import Config, ConfigError, charger_config
from .extract import cle
from .stockage import ouvrir_lac, prefixe, remplacer_dossier

log = logging.getLogger("sentimazon")

SCHEMA_AVIS = StructType([
    StructField("rating", DoubleType()), StructField("title", StringType()), StructField("text", StringType()),
    StructField("asin", StringType()), StructField("parent_asin", StringType()), StructField("user_id", StringType()),
    StructField("timestamp", LongType()), StructField("helpful_vote", LongType()),
    StructField("verified_purchase", BooleanType())])
# le prix est lu comme texte : la source mélange nombres, valeurs absentes et libellés ("from 12.99")
SCHEMA_PRODUITS = StructType([
    StructField("parent_asin", StringType()), StructField("main_category", StringType()), StructField("title", StringType()),
    StructField("average_rating", DoubleType()), StructField("rating_number", LongType()), StructField("price", StringType()),
    StructField("store", StringType()), StructField("categories", ArrayType(StringType()))])

SENTIMENTS = ("positif", "neutre", "negatif")
PREMIERE_DATE = "1995-01-01"     # ouverture du site : toute date antérieure est une erreur
POIDS_A_PRIORI = 20              # nombre d'avis "moyens" ajoutés à chaque produit pour lisser sa note
MIN_AVIS_MOT = 3                 # un mot-clé doit apparaître dans au moins 3 avis
SPECIFICITE_MIN = 1.2            # et être au moins 1,2 fois plus fréquent que dans les autres avis
MOTS_PAR_SENTIMENT, MOTS_PAR_PRODUIT = 50, 5
MIN_CLIENTS_COMMUNS, MAX_PRODUITS_CLIENT, MAX_ASSOCIATIONS = 3, 50, 500

MOTS_VIDES = set("""
no nor not a about above after again all also am an and any are as at be because been before being below between
both but by can could did do does doing down during each few for from further get got had has have having he her
here hers him his how i if in into is it its itself just me more most my myself of off on once one only or other
our out over own same she should so some such than that the their them then there these they this those through to
too under until up us use used using very was we were what when where which while who whom why will with would you
your im ive id ill its dont didnt doesnt isnt wasnt cant couldnt wont wouldnt havent hasnt arent youre thats theyre
product products item items amazon really much even ever well bought buy
""".split())


class TransformError(RuntimeError):
    """Données absentes ou résultat incohérent."""


@dataclass
class BilanNettoyage:
    lus: int = 0
    doublons: int = 0
    notes_invalides: int = 0
    dates_invalides: int = 0
    conserves: int = 0


def session_spark(nom: str = "sentimazon") -> SparkSession:
    # les processus Python de Spark doivent utiliser le même interpréteur que le pipeline
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    os.environ.setdefault("SPARK_LOCAL_IP", "127.0.0.1")
    return (SparkSession.builder.appName(nom)
            .master(os.environ.get("SPARK_MASTER", "local[*]"))
            .config("spark.driver.host", "127.0.0.1")
            .config("spark.driver.memory", os.environ.get("SPARK_DRIVER_MEMORY", "2g"))
            .config("spark.sql.session.timeZone", "UTC")
            .config("spark.sql.shuffle.partitions", os.environ.get("SPARK_PARTITIONS", "8"))
            .config("spark.ui.enabled", "false")
            .getOrCreate())


# --- Nettoyage ------------------------------------------------------------------------------------------

def texte_propre(colonne: Column) -> Column:
    """Retire balises HTML et références d'images ou de vidéos, décode les entités courantes."""
    c = F.regexp_replace(colonne, r"\[\[[A-Z]+:[^\]]*\]\]", " ")
    c = F.regexp_replace(c, r"<[^>]{1,200}>", " ")
    for motif, valeur in ((r"&(#34|quot);", '"'), (r"&(#39|apos);", "'"), (r"&nbsp;", " "), (r"&amp;", "&"), ("’", "'")):
        c = F.regexp_replace(c, motif, valeur)
    c = F.trim(F.regexp_replace(c, r"\s+", " "))
    return F.when(F.length(c) > 0, c)


def nettoyer(brut: DataFrame, categorie: str) -> tuple[DataFrame, BilanNettoyage]:
    """Un avis = un client, un produit, un instant. En cas de doublon, la version la plus votée est gardée."""
    ordre = Window.partitionBy("user_id", "parent_asin", "timestamp").orderBy(
        F.col("helpful_vote").desc_nulls_last(), F.length("text").desc_nulls_last(), "text", "title", "rating")
    instant = F.timestamp_millis(F.col("timestamp"))
    juge = (brut.withColumn("_rang", F.row_number().over(ordre)).withColumn("publie_le", instant)
            .withColumn("_rejet", F.when(F.col("_rang") > 1, "doublons")
                        .when(F.col("rating").isNull() | ~F.col("rating").between(1, 5), "notes_invalides")
                        .when(F.col("publie_le").isNull() | (F.col("publie_le") < F.lit(PREMIERE_DATE).cast("timestamp"))
                              | (F.col("publie_le") > F.current_timestamp()), "dates_invalides")
                        .otherwise("conserves")))
    comptes = {l["_rejet"]: l["count"] for l in juge.groupBy("_rejet").count().collect()}
    bilan = BilanNettoyage(lus=sum(comptes.values()), **comptes)

    titre, texte = texte_propre(F.col("title")), texte_propre(F.col("text"))
    propre = juge.where(F.col("_rejet") == "conserves").select(
        F.substring(F.sha2(F.concat_ws("|", "user_id", "parent_asin", "timestamp"), 256), 1, 32).alias("avis_id"),
        F.lit(categorie).alias("categorie"),
        F.col("parent_asin").alias("produit_id"),
        # l'identifiant du client n'est jamais stocké en clair
        F.substring(F.sha2("user_id", 256), 1, 24).alias("client_id"),
        F.to_date("publie_le").alias("date_avis"),
        F.round("rating").cast("int").alias("note"),
        titre.alias("titre"), texte.alias("texte"),
        F.coalesce("helpful_vote", F.lit(0)).cast("int").alias("votes_utiles"),
        F.coalesce("verified_purchase", F.lit(False)).alias("achat_verifie"))
    return propre, bilan


def fiches_produits(brut: DataFrame) -> DataFrame:
    """Une fiche par produit ; le prix est le premier nombre trouvé dans le libellé."""
    prix = F.regexp_extract(F.regexp_replace("price", ",", ""), r"(\d+(?:\.\d+)?)", 1)
    unique = Window.partitionBy("parent_asin").orderBy(F.col("rating_number").desc_nulls_last(), "title")
    return (brut.withColumn("_rang", F.row_number().over(unique)).where("_rang = 1").select(
        F.col("parent_asin").alias("produit_id"), texte_propre(F.col("title")).alias("produit"),
        texte_propre(F.col("store")).alias("marque"), F.when(prix != "", prix.cast("double")).alias("prix")))


# --- Sentiment ------------------------------------------------------------------------------------------

def ajouter_sentiment(avis: DataFrame, seuil: float) -> DataFrame:
    """Polarité (-1 à 1) et subjectivité (0 à 1) du texte ; un avis sans texte n'a pas de sentiment."""
    @F.pandas_udf("polarite double, subjectivite double")
    def analyser(textes):
        # fonction locale : Spark la transmet par valeur, le paquet n'a pas à être installé sur les exécuteurs
        import pandas as pd
        from textblob import TextBlob

        notes = [TextBlob(t).sentiment if t else (None, None) for t in textes]
        return pd.DataFrame([tuple(n) for n in notes], columns=["polarite", "subjectivite"], dtype="float64")

    complet = F.concat_ws(". ", "titre", "texte")
    return (avis.withColumn("_s", analyser(complet))
            .withColumn("polarite", F.round("_s.polarite", 4)).withColumn("subjectivite", F.round("_s.subjectivite", 4))
            .drop("_s")
            .withColumn("sentiment", F.when(F.col("polarite") >= seuil, "positif").when(F.col("polarite") <= -seuil, "negatif")
                        .when(F.col("polarite").isNotNull(), "neutre"))
            .withColumn("sentiment_note", F.when(F.col("note") >= 4, "positif").when(F.col("note") <= 2, "negatif")
                        .otherwise("neutre"))
            .withColumn("accord", F.col("sentiment") == F.col("sentiment_note")))


# --- Agrégats -------------------------------------------------------------------------------------------

def _indicateurs() -> list[Column]:
    return [F.count("*").alias("nb_avis"), F.round(F.avg("note"), 3).alias("note_moyenne"),
            F.round(F.avg("polarite"), 4).alias("polarite_moyenne"),
            *[F.count(F.when(F.col("sentiment") == s, 1)).alias(f"nb_{s}s") for s in SENTIMENTS]]


def agreger_produits(avis: DataFrame, fiches: DataFrame) -> DataFrame:
    """Classement par note lissée : un produit noté 5 par deux clients ne passe pas devant 4,8 sur 900 avis."""
    moyenne = avis.agg(F.avg("note")).first()[0]
    stats = avis.groupBy("categorie", "produit_id").agg(
        *_indicateurs(), F.sum("votes_utiles").cast("long").alias("votes_utiles"),
        F.min("date_avis").alias("premier_avis"), F.max("date_avis").alias("dernier_avis"), F.sum("note").alias("_total"))
    lissee = (F.col("_total") + F.lit(POIDS_A_PRIORI * moyenne)) / (F.col("nb_avis") + POIDS_A_PRIORI)
    rang = Window.partitionBy("categorie").orderBy(F.desc("note_lissee"), F.desc("nb_avis"), "produit_id")
    return (stats.withColumn("note_lissee", F.round(lissee, 4)).drop("_total").join(fiches, "produit_id", "left")
            .withColumn("produit", F.coalesce("produit", "produit_id"))
            .withColumn("rang", F.row_number().over(rang)))


def agreger_mois(avis: DataFrame) -> DataFrame:
    return avis.groupBy("categorie", F.trunc("date_avis", "month").alias("mois")).agg(*_indicateurs())


def croiser_note_sentiment(avis: DataFrame) -> DataFrame:
    return (avis.groupBy("categorie", "note", F.coalesce("sentiment", F.lit("sans texte")).alias("sentiment"))
            .agg(F.count("*").alias("nb_avis")))


def termes(avis: DataFrame) -> DataFrame:
    """Mots et paires de mots consécutifs, comptés une seule fois par avis."""
    minuscules = F.lower(F.concat_ws(" . ", "titre", "texte"))
    jetons = F.split(F.regexp_replace(minuscules, "'", ""), r"[^a-z.!?,;:]+|(?=[.!?,;:])|(?<=[.!?,;:])")
    vides = F.array(*[F.lit(m) for m in sorted(MOTS_VIDES)])

    def utile(mot):
        return (F.length(mot) >= 3) & mot.rlike("^[a-z]+$") & ~F.array_contains(F.col("_vides"), mot)

    base = avis.select("avis_id", "produit_id", "sentiment_note", F.filter(jetons, lambda m: m != "").alias("_j"),
                       vides.alias("_vides"))
    paires = F.when(F.size("_j") > 1, F.arrays_zip(
        F.slice("_j", 1, F.size("_j") - 1).alias("a"), F.slice("_j", 2, F.size("_j") - 1).alias("b")))
    simples = F.filter("_j", utile)
    doubles = F.transform(F.filter(paires, lambda p: utile(p["a"]) & utile(p["b"]) & (p["a"] != p["b"])),
                          lambda p: F.concat_ws(" ", p["a"], p["b"]))
    tous = F.array_distinct(F.concat(simples, F.coalesce(doubles, F.array().cast("array<string>"))))
    return base.select("avis_id", "produit_id", "sentiment_note", F.explode(tous).alias("mot"))


def mots_cles(avis: DataFrame, mots: DataFrame, categorie: str) -> DataFrame:
    """Mots typiques des avis satisfaits ou mécontents, d'après la note et non d'après la polarité.

    Se fier à la note évite un raisonnement circulaire : la polarité vient elle-même d'un lexique de mots.
    """
    tailles = {l["sentiment_note"]: l["count"] for l in avis.groupBy("sentiment_note").count().collect()}
    comptes = (mots.groupBy("mot").pivot("sentiment_note", list(SENTIMENTS)).count().na.fill(0))
    total = sum(tailles.values())
    parties = []
    for s in ("positif", "negatif"):
        n = tailles.get(s, 0)
        ailleurs = sum((F.col(a) for a in SENTIMENTS if a != s), F.lit(0))
        # lissage (+1, +2) : un mot absent des autres avis ne donne pas une spécificité infinie
        specificite = ((F.col(s) + 1) / F.lit(n + 2)) / ((ailleurs + 1) / F.lit(total - n + 2))
        parties.append(comptes.select(
            F.lit(categorie).alias("categorie"), F.lit(s).alias("sentiment"), "mot", F.col(s).alias("nb_avis"),
            F.round(F.col(s) / F.lit(max(n, 1)), 5).alias("part_avis"), F.round(specificite, 3).alias("specificite")))
    poids = F.col("nb_avis") * F.log2("specificite")
    rang = Window.partitionBy("sentiment").orderBy(poids.desc(), "mot")
    return (parties[0].unionByName(parties[1])
            .where((F.col("nb_avis") >= MIN_AVIS_MOT) & (F.col("specificite") >= SPECIFICITE_MIN))
            .withColumn("rang", F.row_number().over(rang)))


def mots_cles_produits(mots: DataFrame, cles: DataFrame) -> DataFrame:
    """Qualités et défauts récurrents de chaque produit, parmi les mots typiques de la catégorie."""
    typiques = cles.select("categorie", F.col("sentiment").alias("sentiment_note"), "mot", "specificite")
    rang = Window.partitionBy("produit_id", "sentiment").orderBy(F.desc("nb_avis"), F.desc("specificite"), "mot")
    return (mots.join(F.broadcast(typiques), ["sentiment_note", "mot"])
            .groupBy("categorie", "produit_id", F.col("sentiment_note").alias("sentiment"), "mot", "specificite")
            .agg(F.count("*").alias("nb_avis")).where("nb_avis >= 2")
            .withColumn("rang", F.row_number().over(rang)).where(F.col("rang") <= MOTS_PAR_PRODUIT).drop("specificite"))


def associations(avis: DataFrame, categorie: str) -> DataFrame:
    """Produits appréciés (note 4 ou 5) par les mêmes clients : base d'une recommandation croisée.

    lift > 1 : les deux produits sont aimés ensemble plus souvent que si les choix étaient indépendants.
    """
    aimes = avis.where("note >= 4").select("client_id", "produit_id").distinct()
    nb_clients = aimes.select("client_id").distinct().count()
    popularite = aimes.groupBy("produit_id").agg(F.count("*").alias("n"))
    par_client = Window.partitionBy("client_id")
    # les comptes aux très nombreux avis produiraient des millions de paires sans valeur commerciale
    paniers = (aimes.withColumn("_n", F.count("*").over(par_client))
               .where(F.col("_n").between(2, MAX_PRODUITS_CLIENT)).drop("_n"))
    a, b = paniers.alias("a"), paniers.alias("b")
    paires = (a.join(b, (F.col("a.client_id") == F.col("b.client_id")) & (F.col("a.produit_id") < F.col("b.produit_id")))
              .groupBy(F.col("a.produit_id").alias("produit_a"), F.col("b.produit_id").alias("produit_b"))
              .agg(F.count("*").alias("clients_communs")).where(F.col("clients_communs") >= MIN_CLIENTS_COMMUNS))
    pa = popularite.select(F.col("produit_id").alias("produit_a"), F.col("n").alias("_na"))
    pb = popularite.select(F.col("produit_id").alias("produit_b"), F.col("n").alias("_nb"))
    lift = F.col("clients_communs") * F.lit(float(nb_clients)) / (F.col("_na") * F.col("_nb"))
    return (paires.join(pa, "produit_a").join(pb, "produit_b")
            .select(F.lit(categorie).alias("categorie"), "produit_a", "produit_b", "clients_communs",
                    F.round(lift, 3).alias("lift"))
            .orderBy(F.desc("lift"), F.desc("clients_communs"), "produit_a", "produit_b").limit(MAX_ASSOCIATIONS))


# --- Enchaînement ---------------------------------------------------------------------------------------

def transformer_categorie(cfg: Config, categorie: str, lac, spark: SparkSession) -> tuple[BilanNettoyage, dict[str, int]]:
    """Renvoie le bilan du nettoyage et le nombre de lignes de chaque table déposée."""
    manquants = [c for c in (cle("avis", categorie), cle("produits", categorie)) if not lac.existe(c)]
    if manquants:
        raise TransformError(f"fichiers absents du lac, lancer d'abord l'extraction : {', '.join(manquants)}")
    travail = Path(cfg.dossier_tampon).resolve() / "spark" / categorie
    shutil.rmtree(travail, ignore_errors=True)
    try:
        sources = {n: lac.recuperer(cle(n, categorie), travail / f"{n}.jsonl.gz").as_uri() for n in ("avis", "produits")}
        # un fichier gzip n'est pas divisible : sans répartition, une seule tâche ferait toute l'analyse de texte
        brut = spark.read.schema(SCHEMA_AVIS).json(sources["avis"]).repartition(spark.sparkContext.defaultParallelism)
        propre, bilan = nettoyer(brut, categorie)
        if not bilan.conserves:
            raise TransformError(f"aucun avis exploitable pour {categorie}")

        def ecrire(table: str, df: DataFrame, fichiers: int | None = 1) -> DataFrame:
            chemin = (travail / table).as_uri()
            (df.coalesce(fichiers) if fichiers else df).write.mode("overwrite").parquet(chemin)
            return spark.read.parquet(chemin)

        # les agrégats relisent l'avis déjà analysé : TextBlob n'est exécuté qu'une fois par texte
        tables = {"avis": ecrire("avis", ajouter_sentiment(propre, cfg.seuil_polarite), None)}
        avis = tables["avis"]
        mots = termes(avis).persist()
        tables["produits"] = ecrire("produits", agreger_produits(avis, fiches_produits(
            spark.read.schema(SCHEMA_PRODUITS).json(sources["produits"]))))
        tables["mensuel"] = ecrire("mensuel", agreger_mois(avis))
        tables["note_sentiment"] = ecrire("note_sentiment", croiser_note_sentiment(avis))
        cles = mots_cles(avis, mots, categorie).persist()
        tables["mots_cles"] = ecrire("mots_cles", cles.where(F.col("rang") <= MOTS_PAR_SENTIMENT))
        tables["mots_cles_produits"] = ecrire("mots_cles_produits", mots_cles_produits(mots, cles))
        tables["associations"] = ecrire("associations", associations(avis, categorie))
        cles.unpersist()
        mots.unpersist()

        comptes = {t: df.count() for t, df in tables.items()}
        if comptes["avis"] != bilan.conserves:
            raise TransformError(f"{bilan.conserves} avis attendus, {comptes['avis']} écrits")
        for table in tables:
            remplacer_dossier(lac, travail / table, prefixe(table, categorie))
    finally:
        shutil.rmtree(travail, ignore_errors=True)
    log.info("%s : %s", categorie, asdict(bilan))
    log.info("%s : lignes déposées %s", categorie, comptes)
    return bilan, comptes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Nettoyage et analyse de sentiment avec Spark")
    parser.add_argument("--categorie", action="append", help="catégorie à traiter (remplace la configuration)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s")
    try:
        cfg = charger_config()
        lac, spark = ouvrir_lac(cfg.lac), session_spark()
        try:
            for categorie in args.categorie or cfg.categories:
                transformer_categorie(cfg, categorie, lac, spark)
        finally:
            spark.stop()
    except (ConfigError, TransformError) as exc:
        log.error("%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
