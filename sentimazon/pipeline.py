"""Enchaînement complet : extraction, transformation, chargement et rapport de chaque catégorie.

Utilisation :
    python -m sentimazon.pipeline --categorie All_Beauty --max-avis 50000   # avis réels
    python -m sentimazon.pipeline --demo                                    # avis fictifs, sans réseau
    python -m sentimazon.pipeline --etape transformer                       # une seule étape (tâches Airflow)
"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path

from . import demo, extract, load, rapport, transform
from .config import Config, ConfigError, charger_config
from .stockage import ouvrir_lac

log = logging.getLogger("sentimazon")
ETAPES = ("extraire", "transformer", "charger")
NOTE_DEMO = "Données simulées pour la démonstration."


def extraire(cfg: Config, categorie: str, forcer: bool = False) -> None:
    """La catégorie de démonstration est générée sur place, les autres sont téléchargées."""
    lac = ouvrir_lac(cfg.lac)
    if categorie == demo.CATEGORIE:
        fichiers = demo.generer(Path(cfg.dossier_tampon) / "demo")
        extract.extraire_categorie(cfg, categorie, lac, forcer=True, fichiers=fichiers)
    else:
        extract.extraire_categorie(cfg, categorie, lac, forcer=forcer)


def charger_et_publier(cfg: Config, categories: list[str]) -> list[Path]:
    """Une seule connexion pour toutes les catégories : DuckDB n'accepte qu'un processus en écriture."""
    lac, entrepot = ouvrir_lac(cfg.lac), load.ouvrir_entrepot(cfg)
    try:
        load.creer_schema(entrepot)
        rapports = []
        for categorie in categories:
            load.charger_categorie(cfg, categorie, lac, entrepot)
            rapports.append(rapport.generer(cfg, categorie, entrepot, NOTE_DEMO if categorie == demo.CATEGORIE else ""))
        return rapports
    finally:
        entrepot.fermer()


def transformer(cfg: Config) -> None:
    lac, spark = ouvrir_lac(cfg.lac), transform.session_spark()
    try:
        for categorie in cfg.categories:
            transform.transformer_categorie(cfg, categorie, lac, spark)
    finally:
        spark.stop()


def executer(cfg: Config, forcer: bool = False, etapes: tuple[str, ...] = ETAPES) -> list[Path]:
    if "extraire" in etapes:
        for categorie in cfg.categories:
            extraire(cfg, categorie, forcer)
    if "transformer" in etapes:
        transformer(cfg)
    return charger_et_publier(cfg, cfg.categories) if "charger" in etapes else []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pipeline complet des avis Amazon")
    parser.add_argument("--categorie", action="append", help="catégorie à traiter (remplace la configuration)")
    parser.add_argument("--max-avis", type=int, help="nombre maximal d'avis par catégorie (0 = tous)")
    parser.add_argument("--forcer", action="store_true", help="retélécharger les catégories déjà présentes dans le lac")
    parser.add_argument("--demo", action="store_true", help="avis fictifs, sans accès au réseau")
    parser.add_argument("--etape", choices=ETAPES, help="n'exécuter qu'une étape")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s")
    logging.getLogger("py4j").setLevel(logging.WARNING)
    try:
        cfg = charger_config()
        cfg.categories = [demo.CATEGORIE] if args.demo else args.categorie or cfg.categories
        if args.max_avis is not None:
            cfg.max_avis = args.max_avis
        executer(cfg, args.forcer, (args.etape,) if args.etape else ETAPES)
    except (ConfigError, extract.ExtractError, transform.TransformError, load.LoadError) as exc:
        log.error("%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
