import re

import pytest

from sentimazon import load, rapport


@pytest.fixture(scope="module")
def donnees(demo_transformee):
    cfg, lac, *_ = demo_transformee
    e = load.ouvrir_entrepot(cfg)
    load.creer_schema(e)
    load.charger_categorie(cfg, "Demo_Beauty", lac, e)
    yield e, rapport.lire_donnees(e, "Demo_Beauty")
    e.fermer()


def test_rapport_complet(donnees):
    html = rapport.construire(donnees[1], "Données simulées")
    assert "Données simulées" in html and "Shea Butter Balm" in html and "Electric Nail File" in html
    assert html.count('<g data-t="') > 40
    assert not re.search(r"https?://", html)  # autonome : aucune ressource externe
    assert "None" not in html and "nan" not in html.lower().replace("finance", "")


def test_contenu_client_echappe(donnees):
    d = donnees[1]
    pirate = '<script>alert("x")</script>'
    d = {**d, "recommandes": [{**d["recommandes"][0], "produit": pirate}], "categorie": pirate}
    assert pirate not in rapport.construire(d)


def test_categorie_vide(donnees):
    with pytest.raises(load.LoadError, match="aucun avis"):
        rapport.lire_donnees(donnees[0], "Absente")


def test_selection_sans_redondance():
    mots = [{"mot": m, "sentiment": "positif", "nb_avis": n} for m, n in
            [("recommend", 100), ("highly", 95), ("highly recommend", 90), ("smell", 80), ("nice smell", 20)]]
    assert [m["mot"] for m in rapport.selection_mots(mots, "positif")] == ["highly recommend", "smell"]


def test_sections_sans_donnees(donnees):
    d = {**donnees[1], "recommandes": [], "a_surveiller": [], "mots": [], "mots_produits": [], "suggestions": []}
    assert "Aucun produit dans ce cas" in rapport.construire(d)


def test_nombres():
    assert rapport.nombre(1234567.891, 1) == "1 234 567,9" and rapport.nombre(None) == "n.d."
    assert rapport.pourcent(0.256) == "26 %"
