"""Jeu de démonstration hors ligne : avis et produits fictifs au format Amazon Reviews 2023.

La génération est déterministe. Les textes (en anglais, comme la source) sont composés à partir de phrases
positives, neutres ou négatives cohérentes avec la note ; quelques défauts sont injectés volontairement
(doublons, lignes tronquées, note absente).

Utilisation :
    python -m sentimazon.demo                # remplit le lac configuré avec la catégorie Demo_Beauty
"""
from __future__ import annotations

import argparse
import gzip
import json
import logging
import random
from datetime import datetime, timezone
from pathlib import Path

from .config import charger_config
from .extract import extraire_categorie
from .stockage import ouvrir_lac

CATEGORIE = "Demo_Beauty"
# produit fictif, marque fictive, prix, qualité moyenne (probabilité d'un avis positif)
PRODUITS = [
    ("Hydrating Face Cream", "Lumea", 18.9, 0.85), ("Vitamin C Serum", "Lumea", 24.5, 0.78),
    ("Argan Hair Oil", "Savane", 14.0, 0.88), ("Shea Butter Balm", "Savane", 11.5, 0.92),
    ("Matte Lipstick", "Corail", 9.9, 0.60), ("Waterproof Mascara", "Corail", 12.9, 0.45),
    ("Electric Nail File", "Polio", 29.0, 0.35), ("Makeup Brush Set", "Polio", 19.9, 0.55),
    ("Charcoal Soap", "Baobab", 6.5, 0.80), ("Hair Dryer Travel Size", "Ventia", 34.0, 0.40),
]
PHRASES = {
    "positif": ["I love this product, it works great.", "Excellent quality and it smells amazing.",
                "Best purchase this year, highly recommend.", "Soft texture and my skin feels wonderful.",
                "Fast delivery and beautiful packaging."],
    "neutre": ["It is okay for the price.", "Average product, nothing special.", "It does the job but the smell is strong."],
    "negatif": ["Terrible quality, it broke after a week.", "Very disappointed, a waste of money.",
                "It caused a bad rash on my skin.", "The packaging was damaged and it leaked.",
                "Cheap plastic, it stopped working."],
}
TITRES = {"positif": ["Love it", "Excellent", "Great buy"], "neutre": ["Okay", "Average"],
          "negatif": ["Disappointed", "Do not buy", "Broke quickly"]}
NOTES = {"positif": [4, 5, 5], "neutre": [3], "negatif": [1, 1, 2]}


def generer(dossier: str | Path, nb: int = 5000, graine: int = 2023) -> dict[str, Path]:
    """Écrit avis et produits en JSON Lines compressé ; renvoie leurs chemins."""
    alea = random.Random(graine)
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    debut = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp())
    fin = int(datetime(2023, 9, 1, tzinfo=timezone.utc).timestamp())

    lignes, notes = [], {}
    for _ in range(nb):
        i = alea.randrange(len(PRODUITS))
        tirage, qualite = alea.random(), PRODUITS[i][3]
        ton = "positif" if tirage < qualite else "neutre" if tirage < qualite + (1 - qualite) * 0.3 else "negatif"
        note = alea.choice(NOTES[ton])
        notes.setdefault(i, []).append(note)
        lignes.append(json.dumps({
            "rating": float(note), "title": alea.choice(TITRES[ton]),
            "text": " ".join(alea.sample(PHRASES[ton], alea.randint(1, 2))), "images": [],
            "asin": f"DEMO{i:06d}", "parent_asin": f"DEMO{i:06d}", "user_id": f"U{alea.randrange(nb // 2 + 1):07d}",
            "timestamp": alea.randrange(debut, fin) * 1000, "helpful_vote": int(alea.expovariate(0.8)),
            "verified_purchase": alea.random() < 0.9}))
    defauts = max(nb // 200, 1)
    lignes += alea.sample(lignes, defauts)                              # doublons
    lignes += [l[: len(l) // 2] for l in alea.sample(lignes, defauts)]  # lignes tronquées
    for ligne in alea.sample(lignes[:nb], defauts):                     # note absente
        lignes.append(json.dumps({**json.loads(ligne), "rating": None}))
    alea.shuffle(lignes)

    produits = [json.dumps({
        "main_category": "All Beauty", "title": nom, "average_rating": round(sum(n) / len(n), 1) if n else None,
        "rating_number": len(n), "price": prix, "store": marque, "categories": ["Beauty"], "parent_asin": f"DEMO{i:06d}",
        "features": [], "description": []})
        for i, (nom, marque, prix, _) in enumerate(PRODUITS) for n in [notes.get(i, [])]]
    chemins = {"avis": dossier / "avis_demo.jsonl.gz", "produits": dossier / "produits_demo.jsonl.gz"}
    for nature, contenu in (("avis", lignes), ("produits", produits)):
        with gzip.open(chemins[nature], "wt", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(contenu) + "\n")
    return chemins


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Remplit le lac avec des avis fictifs")
    parser.add_argument("--avis", type=int, default=5000)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s - %(message)s")
    cfg = charger_config()
    fichiers = generer(Path(cfg.dossier_tampon) / "demo", args.avis)
    extraire_categorie(cfg, CATEGORIE, ouvrir_lac(cfg.lac), forcer=True, fichiers=fichiers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
