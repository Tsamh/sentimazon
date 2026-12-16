"""Lecture de la configuration : fichier YAML, surchargé par les variables d'environnement."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

RACINE = Path(__file__).resolve().parent.parent
CHEMIN_DEFAUT = RACINE / "config" / "sentimazon.yml"
FICHIER_ENV = RACINE / ".env"
FORMAT_CATEGORIE = re.compile(r"^[A-Za-z0-9_]+$")
_BASE = "https://mcauleylab.ucsd.edu/public_datasets/data/amazon_2023/raw"


class ConfigError(ValueError):
    """Configuration invalide."""


@dataclass
class Config:
    categories: list[str] = field(default_factory=lambda: ["All_Beauty"])
    max_avis: int = 0
    url_avis: str = _BASE + "/review_categories/{categorie}.jsonl.gz"
    url_produits: str = _BASE + "/meta_categories/meta_{categorie}.jsonl.gz"
    lac: str = "data/lac"
    dossier_tampon: Path = Path("data/tampon")
    seuil_polarite: float = 0.1
    entrepot: str = "data/sentimazon.duckdb"
    dossier_rapports: Path = Path("rapports")


def charger_config(chemin: str | Path | None = None, env: dict | None = None) -> Config:
    if env is None:
        # les variables déjà définies (Docker, CI) priment sur le fichier .env
        load_dotenv(FICHIER_ENV)
        env = os.environ
    chemin = Path(chemin) if chemin else CHEMIN_DEFAUT
    try:
        brut = (yaml.safe_load(chemin.read_text(encoding="utf-8")) or {}) if chemin.exists() else {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"fichier de configuration illisible : {chemin} ({exc})") from exc

    defaut, source = Config(), brut.get("source") or {}
    categories = env.get("CATEGORIES") or brut.get("categories") or defaut.categories
    if isinstance(categories, str):
        categories = [c.strip() for c in categories.split(",") if c.strip()]
    # la catégorie entre dans une adresse et dans un chemin : seuls les noms simples sont admis
    invalides = [c for c in categories if not FORMAT_CATEGORIE.match(str(c))]
    if invalides:
        raise ConfigError(f"catégories invalides : {invalides}")
    valeur = env.get("MAX_AVIS") or brut.get("max_avis") or 0
    try:
        max_avis = int(valeur)
    except ValueError as exc:
        raise ConfigError(f"max_avis doit être un entier : {valeur!r}") from exc
    if max_avis < 0:
        raise ConfigError("max_avis doit être positif ou nul")
    try:
        seuil = float(brut.get("seuil_polarite", defaut.seuil_polarite))
    except (TypeError, ValueError) as exc:
        raise ConfigError("seuil_polarite doit être un nombre") from exc
    if not 0 <= seuil < 1:
        raise ConfigError("seuil_polarite doit être compris entre 0 et 1")
    return Config(
        categories=list(categories),
        max_avis=max_avis,
        url_avis=source.get("url_avis") or defaut.url_avis,
        url_produits=source.get("url_produits") or defaut.url_produits,
        lac=env.get("LAC") or brut.get("lac") or defaut.lac,
        dossier_tampon=Path(env.get("DOSSIER_TAMPON") or brut.get("dossier_tampon") or defaut.dossier_tampon),
        seuil_polarite=seuil,
        entrepot=env.get("ENTREPOT") or brut.get("entrepot") or defaut.entrepot,
        dossier_rapports=Path(env.get("DOSSIER_RAPPORTS") or brut.get("dossier_rapports") or defaut.dossier_rapports),
    )
