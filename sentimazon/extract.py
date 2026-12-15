"""Extraction : avis et fiches produits (JSON Lines compressé) vers la zone brute du lac.

Les fichiers sont téléchargés en flux, puis réécrits ligne par ligne : seuls les champs utiles sont gardés,
les lignes illisibles ou incomplètes sont écartées et comptées. La mémoire reste donc constante, même pour
une catégorie de plusieurs millions d'avis. Une catégorie déjà présente dans le lac n'est pas retraitée.

Utilisation :
    python -m sentimazon.extract                              # catégories de la configuration
    python -m sentimazon.extract --categorie Gift_Cards --max-avis 50000
"""
from __future__ import annotations

import argparse
import gzip
import json
import logging
import zlib
from dataclasses import dataclass
from pathlib import Path

import requests

from .config import Config, ConfigError, charger_config
from .stockage import ouvrir_lac

log = logging.getLogger("sentimazon")
TAILLE_BLOC = 1 << 20

CHAMPS_AVIS = ["rating", "title", "text", "asin", "parent_asin", "user_id", "timestamp", "helpful_vote",
               "verified_purchase"]
CHAMPS_PRODUITS = ["parent_asin", "main_category", "title", "average_rating", "rating_number", "price", "store",
                   "categories"]
OBLIGATOIRES_AVIS = ("rating", "parent_asin", "user_id", "timestamp")
OBLIGATOIRES_PRODUITS = ("parent_asin", "title")


class ExtractError(RuntimeError):
    """Téléchargement ou lecture impossible."""


@dataclass
class Bilan:
    lues: int = 0
    conservees: int = 0
    illisibles: int = 0
    incompletes: int = 0


def cle(nature: str, categorie: str) -> str:
    return f"brut/{nature}/categorie={categorie}/{nature}.jsonl.gz"


def telecharger(url: str, destination: Path, session=None, timeout: int = 60) -> Path:
    """Téléchargement en flux vers un fichier temporaire, renommé seulement une fois complet."""
    session = session or requests.Session()
    destination.parent.mkdir(parents=True, exist_ok=True)
    partiel = destination.with_name(destination.name + ".partiel")
    try:
        with session.get(url, stream=True, timeout=timeout) as rep:
            if rep.status_code == 404:
                raise ExtractError(f"catégorie introuvable : {url}")
            rep.raise_for_status()
            with open(partiel, "wb") as f:
                for bloc in rep.iter_content(TAILLE_BLOC):
                    f.write(bloc)
    except requests.RequestException as exc:
        raise ExtractError(f"téléchargement impossible : {url} ({exc})") from exc
    partiel.replace(destination)
    return destination


def epurer(source: Path, destination: Path, champs: list[str], obligatoires: tuple[str, ...], maximum: int = 0) -> Bilan:
    """Réécrit les lignes valides avec les seuls champs utiles ; s'arrête après `maximum` lignes conservées."""
    bilan = Bilan()
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with gzip.open(source, "rb") as entree, gzip.open(destination, "wt", encoding="utf-8", newline="\n") as sortie:
            for ligne in entree:
                if not ligne.strip():
                    continue
                bilan.lues += 1
                try:
                    objet = json.loads(ligne)
                except ValueError:  # JSON invalide ou octets non UTF-8
                    objet = None
                if not isinstance(objet, dict):
                    bilan.illisibles += 1
                    continue
                if any(objet.get(c) in (None, "") for c in obligatoires):
                    bilan.incompletes += 1
                    continue
                sortie.write(json.dumps({c: objet.get(c) for c in champs}, ensure_ascii=False) + "\n")
                bilan.conservees += 1
                if maximum and bilan.conservees >= maximum:
                    break
    except (EOFError, gzip.BadGzipFile, zlib.error) as exc:
        raise ExtractError(f"archive corrompue ou incomplète : {source.name} ({exc})") from exc
    if bilan.conservees == 0:
        raise ExtractError(f"aucune ligne exploitable dans {source.name}")
    return bilan


def extraire_categorie(cfg: Config, categorie: str, lac, session=None, forcer: bool = False,
                       fichiers: dict[str, Path] | None = None) -> dict[str, Bilan | None]:
    """Dépose avis et produits d'une catégorie ; `fichiers` remplace le téléchargement (démonstration)."""
    plan = {"produits": (cfg.url_produits, CHAMPS_PRODUITS, OBLIGATOIRES_PRODUITS, 0),
            "avis": (cfg.url_avis, CHAMPS_AVIS, OBLIGATOIRES_AVIS, cfg.max_avis)}
    bilans: dict[str, Bilan | None] = {}
    for nature, (url, champs, obligatoires, maximum) in plan.items():
        if not forcer and lac.existe(cle(nature, categorie)):
            log.info("%s %s : déjà dans le lac, ignoré", categorie, nature)
            bilans[nature] = None
            continue
        tampon = Path(cfg.dossier_tampon)
        if fichiers:
            source = fichiers[nature]
        else:
            source = telecharger(url.format(categorie=categorie), tampon / f"{nature}_{categorie}.source.jsonl.gz", session)
        propre = tampon / f"{nature}_{categorie}.jsonl.gz"
        bilans[nature] = epurer(source, propre, champs, obligatoires, maximum)
        log.info("%s %s : %s, déposé dans %s", categorie, nature, bilans[nature], lac.deposer(propre, cle(nature, categorie)))
    return bilans


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extraction des avis Amazon vers le lac")
    parser.add_argument("--categorie", action="append", help="catégorie à traiter (remplace la configuration)")
    parser.add_argument("--max-avis", type=int, help="nombre maximal d'avis par catégorie (0 = tous)")
    parser.add_argument("--forcer", action="store_true", help="retraiter les catégories déjà présentes")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s")
    try:
        cfg = charger_config()
        if args.max_avis is not None:
            cfg.max_avis = args.max_avis
        lac = ouvrir_lac(cfg.lac)
        for categorie in args.categorie or cfg.categories:
            extraire_categorie(cfg, categorie, lac, forcer=args.forcer)
    except (ConfigError, ExtractError) as exc:
        log.error("%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
