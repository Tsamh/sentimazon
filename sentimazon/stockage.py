"""Lac de données : Google Cloud Storage, ou dossier local avec la même arborescence."""
from __future__ import annotations

import shutil
from pathlib import Path

# tables produites par la transformation -> tables de l'entrepôt
TABLES = {"avis": "fait_avis", "produits": "agg_produits", "mensuel": "agg_mensuel", "note_sentiment": "agg_note_sentiment",
          "mots_cles": "agg_mots_cles", "mots_cles_produits": "agg_mots_cles_produits", "associations": "agg_associations"}


def prefixe(table: str, categorie: str) -> str:
    """Emplacement d'une table dans le lac : avis détaillés dans propre/, le reste dans agregats/."""
    return f"{'propre' if table == 'avis' else 'agregats'}/{table}/categorie={categorie}"


class LacLocal:
    def __init__(self, racine: str | Path):
        self.racine = Path(racine)

    def existe(self, cle: str) -> bool:
        return (self.racine / cle).is_file()

    def deposer(self, fichier: str | Path, cle: str) -> str:
        destination = self.racine / cle
        destination.parent.mkdir(parents=True, exist_ok=True)
        partiel = destination.with_name(destination.name + ".partiel")
        shutil.copyfile(fichier, partiel)
        partiel.replace(destination)
        return str(destination)

    def lister(self, prefixe: str) -> list[str]:
        """Clés des fichiers rangés sous un préfixe, triées."""
        base = self.racine / prefixe
        return sorted(f.relative_to(self.racine).as_posix() for f in base.rglob("*")
                      if f.is_file() and f.suffix != ".partiel")

    def recuperer(self, cle: str, destination: str | Path) -> Path:
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.racine / cle, destination)
        return destination

    def supprimer(self, cle: str) -> None:
        (self.racine / cle).unlink(missing_ok=True)


class LacGCS:
    def __init__(self, bucket: str, client=None):
        if client is None:
            from google.cloud import storage  # importé ici : inutile avec un lac local

            client = storage.Client()
        self.nom = bucket
        self.bucket = client.bucket(bucket)

    def existe(self, cle: str) -> bool:
        return self.bucket.blob(cle).exists()

    def deposer(self, fichier: str | Path, cle: str) -> str:
        self.bucket.blob(cle).upload_from_filename(str(fichier))
        return f"gs://{self.nom}/{cle}"

    def lister(self, prefixe: str) -> list[str]:
        return sorted(b.name for b in self.bucket.list_blobs(prefix=prefixe.rstrip("/") + "/"))

    def recuperer(self, cle: str, destination: str | Path) -> Path:
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.bucket.blob(cle).download_to_filename(str(destination))
        return destination

    def supprimer(self, cle: str) -> None:
        self.bucket.blob(cle).delete()


def remplacer_dossier(lac: LacLocal | LacGCS, source: Path, prefixe: str) -> list[str]:
    """Dépose les fichiers Parquet d'un dossier sous un préfixe, puis retire ceux d'un run précédent."""
    cles = []
    for i, fichier in enumerate(sorted(Path(source).glob("*.parquet"))):
        cles.append(f"{prefixe}/partie-{i:04d}.parquet")
        lac.deposer(fichier, cles[-1])
    for perimee in set(lac.lister(prefixe)) - set(cles):
        lac.supprimer(perimee)
    return cles


def ouvrir_lac(adresse: str, client=None) -> LacLocal | LacGCS:
    if adresse.startswith("gs://"):
        return LacGCS(adresse.removeprefix("gs://").strip("/"), client)
    return LacLocal(adresse)
