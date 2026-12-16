"""Chargement dans l'entrepôt : Snowflake, ou fichier DuckDB pour un usage local.

Une catégorie est remplacée en une seule transaction : une relance ne crée pas de doublons et un échec
laisse la version précédente intacte. Les contrôles sont faits avant la validation.

Utilisation :
    python -m sentimazon.load                               # catégories de la configuration
    python -m sentimazon.load --categorie Gift_Cards
"""
from __future__ import annotations

import argparse
import logging
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .config import RACINE, Config, ConfigError, charger_config
from .stockage import TABLES, ouvrir_lac, prefixe

log = logging.getLogger("sentimazon")
SCHEMA = RACINE / "sql" / "schema.sql"
VARIABLES_SNOWFLAKE = ("SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER", "SNOWFLAKE_PASSWORD", "SNOWFLAKE_WAREHOUSE",
                       "SNOWFLAKE_DATABASE")


class LoadError(RuntimeError):
    """Fichiers absents ou contrôle en échec."""


def instructions(script: str) -> list[str]:
    """Découpe un script SQL : commentaires retirés, une instruction par élément."""
    lignes = [l for l in script.splitlines() if not l.lstrip().startswith("--")]
    return [i.strip() for i in "\n".join(lignes).split(";") if i.strip()]


class EntrepotDuckDB:
    parametre = "?"

    def __init__(self, chemin: str | Path, lecture_seule: bool = False):
        import duckdb

        if lecture_seule and not Path(chemin).exists():
            raise LoadError(f"entrepôt introuvable : {chemin}")
        Path(chemin).parent.mkdir(parents=True, exist_ok=True)
        self.conn = duckdb.connect(str(chemin), read_only=lecture_seule)

    def executer(self, sql: str, valeurs: tuple = ()) -> list[tuple]:
        return self.conn.execute(sql, valeurs).fetchall()

    def lire(self, sql: str, valeurs: tuple = ()) -> list[dict]:
        cur = self.conn.execute(sql, valeurs)
        noms = [c[0] for c in cur.description]
        return [dict(zip(noms, l)) for l in cur.fetchall()]

    def preparer_fichiers(self, table: str, fichiers: list[Path]) -> None:
        """Rien à envoyer : DuckDB lit directement les fichiers."""

    def copier(self, table: str, fichiers: list[Path]) -> None:
        self.conn.execute(f"INSERT INTO {table} BY NAME SELECT * FROM read_parquet(?, hive_partitioning = false)",
                          [[str(f) for f in fichiers]])

    def fermer(self) -> None:
        self.conn.close()


class EntrepotSnowflake:
    """Les fichiers passent par une zone de dépôt temporaire (PUT), puis par COPY INTO."""
    parametre = "%s"

    def __init__(self, env: dict | None = None, connecter=None):
        env = os.environ if env is None else env
        absentes = [v for v in VARIABLES_SNOWFLAKE if not env.get(v)]
        if absentes:
            raise ConfigError(f"variables Snowflake manquantes : {', '.join(absentes)}")
        if connecter is None:
            from snowflake.connector import connect as connecter  # importé ici : inutile avec DuckDB
        options = {v.removeprefix("SNOWFLAKE_").lower(): env[v] for v in VARIABLES_SNOWFLAKE}
        if env.get("SNOWFLAKE_ROLE"):
            options["role"] = env["SNOWFLAKE_ROLE"]
        self.conn = connecter(schema=env.get("SNOWFLAKE_SCHEMA") or "PUBLIC", autocommit=True, **options)
        self._emplacements: dict[str, str] = {}

    def executer(self, sql: str, valeurs: tuple = ()) -> list[tuple]:
        with self.conn.cursor() as cur:
            cur.execute(sql, valeurs or None)
            return cur.fetchall()

    def lire(self, sql: str, valeurs: tuple = ()) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(sql, valeurs or None)
            noms = [c[0].lower() for c in cur.description]  # Snowflake renvoie les noms en majuscules
            return [dict(zip(noms, l)) for l in cur.fetchall()]

    def preparer_fichiers(self, table: str, fichiers: list[Path]) -> None:
        # CREATE et PUT valident la transaction en cours : ils sont donc exécutés avant BEGIN
        if not self._emplacements:
            self.executer("CREATE TEMPORARY STAGE IF NOT EXISTS depot_sentimazon FILE_FORMAT = (TYPE = PARQUET)")
        # emplacement neuf à chaque envoi : COPY ne peut pas reprendre les fichiers d'un chargement précédent
        self._emplacements[table] = f"@depot_sentimazon/{uuid4().hex}/{table}"
        for f in fichiers:
            self.executer(f"PUT '{f.resolve().as_uri()}' {self._emplacements[table]} AUTO_COMPRESS = FALSE")

    def copier(self, table: str, fichiers: list[Path]) -> None:
        self.executer(f"COPY INTO {table} FROM {self._emplacements[table]} FILE_FORMAT = (TYPE = PARQUET) "
                      "MATCH_BY_COLUMN_NAME = CASE_INSENSITIVE")

    def fermer(self) -> None:
        self.conn.close()


def ouvrir_entrepot(cfg: Config, lecture_seule: bool = False) -> EntrepotDuckDB | EntrepotSnowflake:
    if cfg.entrepot.lower() == "snowflake":
        return EntrepotSnowflake()
    return EntrepotDuckDB(cfg.entrepot, lecture_seule)


def creer_schema(entrepot) -> None:
    for instruction in instructions(SCHEMA.read_text(encoding="utf-8")):
        entrepot.executer(instruction)


def controler(entrepot, categorie: str) -> int:
    """Les agrégats doivent raconter la même histoire que les avis détaillés."""
    p = entrepot.parametre

    def valeur(sql: str) -> int:
        return int(entrepot.executer(f"{sql} WHERE categorie = {p}", (categorie,))[0][0] or 0)

    total = valeur("SELECT COUNT(*) FROM fait_avis")
    if not total:
        raise LoadError(f"aucun avis chargé pour {categorie}")
    if valeur("SELECT COUNT(DISTINCT avis_id) FROM fait_avis") != total:
        raise LoadError(f"avis en double pour {categorie}")
    for table in ("agg_produits", "agg_mensuel", "agg_note_sentiment"):
        somme = valeur(f"SELECT SUM(nb_avis) FROM {table}")
        if somme != total:
            raise LoadError(f"{table} totalise {somme} avis au lieu de {total} pour {categorie}")
    return total


def charger_categorie(cfg: Config, categorie: str, lac, entrepot) -> int:
    """Remplace une catégorie ; renvoie le nombre d'avis chargés."""
    p, travail = entrepot.parametre, Path(cfg.dossier_tampon).resolve() / "chargement" / categorie
    try:
        fichiers: dict[str, list[Path]] = {}
        for nom, table in TABLES.items():
            cles = lac.lister(prefixe(nom, categorie))
            if not cles:
                raise LoadError(f"table {nom} absente du lac pour {categorie} : lancer d'abord la transformation")
            fichiers[table] = [lac.recuperer(c, travail / table / Path(c).name) for c in cles]
            entrepot.preparer_fichiers(table, fichiers[table])
        entrepot.executer("BEGIN")
        try:
            for table, chemins in fichiers.items():
                entrepot.executer(f"DELETE FROM {table} WHERE categorie = {p}", (categorie,))
                entrepot.copier(table, chemins)
            total = controler(entrepot, categorie)
            produits = entrepot.executer(f"SELECT COUNT(*) FROM agg_produits WHERE categorie = {p}", (categorie,))[0][0]
            entrepot.executer(f"INSERT INTO journal_chargements VALUES ({p}, {p}, {p}, {p})",
                              (categorie, datetime.now(timezone.utc).replace(tzinfo=None), total, produits))
            entrepot.executer("COMMIT")
        except Exception:
            entrepot.executer("ROLLBACK")
            raise
    finally:
        shutil.rmtree(travail, ignore_errors=True)
    log.info("%s : %d avis et %d produits chargés", categorie, total, produits)
    return total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chargement des avis analysés dans l'entrepôt")
    parser.add_argument("--categorie", action="append", help="catégorie à charger (remplace la configuration)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s")
    try:
        cfg = charger_config()
        lac, entrepot = ouvrir_lac(cfg.lac), ouvrir_entrepot(cfg)
        try:
            creer_schema(entrepot)
            for categorie in args.categorie or cfg.categories:
                charger_categorie(cfg, categorie, lac, entrepot)
        finally:
            entrepot.fermer()
    except (ConfigError, LoadError) as exc:
        log.error("%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
