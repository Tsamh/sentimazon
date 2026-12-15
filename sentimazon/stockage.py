"""Lac de données : Google Cloud Storage, ou dossier local avec la même arborescence."""
from __future__ import annotations

import shutil
from pathlib import Path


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


def ouvrir_lac(adresse: str, client=None) -> LacLocal | LacGCS:
    if adresse.startswith("gs://"):
        return LacGCS(adresse.removeprefix("gs://").strip("/"), client)
    return LacLocal(adresse)
