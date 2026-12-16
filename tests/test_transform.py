import pytest

from sentimazon import transform as t
from sentimazon.config import Config
from sentimazon.stockage import LacLocal

JOUR = 86_400_000
T0 = 1_650_000_000_000  # 15 avril 2022


def _brut(spark, lignes):
    defaut = {"rating": 5.0, "title": "Titre", "text": "texte", "asin": "A", "parent_asin": "P1", "user_id": "U1",
              "timestamp": T0, "helpful_vote": 0, "verified_purchase": True}
    champs = [c.name for c in t.SCHEMA_AVIS]
    return spark.createDataFrame([tuple({**defaut, **l}[c] for c in champs) for l in lignes], t.SCHEMA_AVIS)


def _avis(spark, lignes, seuil=0.1):
    return t.ajouter_sentiment(t.nettoyer(_brut(spark, lignes), "Test")[0], seuil)


def test_nettoyage_compte_chaque_rejet_une_fois(spark):
    propre, bilan = t.nettoyer(_brut(spark, [
        {"text": "court", "helpful_vote": 1}, {"text": "version la plus votée", "helpful_vote": 9},
        {"user_id": "U2", "rating": 7.0}, {"user_id": "U3", "timestamp": 1000}, {"user_id": "U4", "timestamp": T0 * 2},
        {"user_id": "U5", "helpful_vote": None, "verified_purchase": None, "text": None},
    ]), "Test")
    assert bilan == t.BilanNettoyage(lus=6, doublons=1, notes_invalides=1, dates_invalides=2, conserves=2)
    lignes = {l["texte"]: l for l in propre.collect()}
    assert set(lignes) == {"version la plus votée", None}
    assert lignes[None]["votes_utiles"] == 0 and lignes[None]["achat_verifie"] is False
    assert str(lignes[None]["date_avis"]) == "2022-04-15"
    assert "U5" not in lignes[None]["client_id"]


@pytest.mark.parametrize("brut, attendu", [
    ("Nice<br /><br />soap &amp; smell", "Nice soap & smell"), ("[[VIDEOID:abc]] It&#39;s  &#34;fine&#34;", "It's \"fine\""),
    ("5 < 6 and 7 > 2", "5 2"), ("<br />", None), (None, None)])
def test_texte_propre(spark, brut, attendu):
    df = spark.createDataFrame([(brut,)], "x string")
    assert df.select(t.texte_propre(df.x)).first()[0] == attendu


def test_sentiment_et_accord(spark):
    lignes = {l["client_id"]: l for l in _avis(spark, [
        {"user_id": "a", "title": "Great", "text": "I love it, excellent quality."},
        {"user_id": "b", "title": "Terrible", "text": "Awful, very disappointed.", "rating": 5.0},
        {"user_id": "c", "title": "Cream", "text": "It is a cream.", "rating": 3.0},
        {"user_id": "d", "title": None, "text": None, "rating": 1.0}]).collect()}
    assert len(lignes) == 4
    par_note = sorted((l["sentiment"] or "", l["sentiment_note"], l["accord"]) for l in lignes.values())
    assert par_note == [("", "negatif", None), ("negatif", "positif", False), ("neutre", "neutre", True),
                        ("positif", "positif", True)]


def test_fiches_prix_et_unicite(spark):
    brut = spark.createDataFrame([
        ("P1", None, "Savon", 4.0, 10, "from 1,299.50", "Baobab", []), ("P1", None, "Savon (ancien)", 4.0, 2, "3", "Baobab", []),
        ("P2", None, "Huile", 4.0, 1, "indisponible", None, []), ("P3", None, "Crème", 4.0, 1, None, None, None)], t.SCHEMA_PRODUITS)
    fiches = {l["produit_id"]: (l["produit"], l["prix"]) for l in t.fiches_produits(brut).collect()}
    assert fiches == {"P1": ("Savon", 1299.5), "P2": ("Huile", None), "P3": ("Crème", None)}


def test_note_lissee_protege_des_petits_nombres(spark):
    lignes = [{"user_id": f"a{i}", "parent_asin": "confirme", "rating": 5.0 if i % 10 else 4.0} for i in range(60)]
    lignes += [{"user_id": f"b{i}", "parent_asin": "rare", "rating": 5.0} for i in range(2)]
    lignes += [{"user_id": f"c{i}", "parent_asin": "mauvais", "rating": 1.0} for i in range(30)]
    fiches = t.fiches_produits(spark.createDataFrame([], t.SCHEMA_PRODUITS))
    produits = t.agreger_produits(_avis(spark, lignes), fiches).orderBy("rang").collect()
    assert [p["produit"] for p in produits] == ["confirme", "rare", "mauvais"]  # sans fiche : l'identifiant sert de nom
    assert produits[1]["note_moyenne"] > produits[0]["note_moyenne"]


def test_termes_mots_et_paires(spark):
    avis = _avis(spark, [{"title": "Stopped working!", "text": "It stopped working. Don't buy the cheap plastic cheap"}])
    mots = [l["mot"] for l in t.termes(avis).collect()]
    assert len(mots) == len(set(mots))
    assert {"stopped", "working", "stopped working", "cheap plastic", "plastic cheap"} <= set(mots)
    # une paire ne traverse ni la ponctuation ni un mot vide
    assert not {"the", "dont", "working stopped", "buy", "working cheap"} & set(mots)


def test_termes_avis_vide(spark):
    assert t.termes(_avis(spark, [{"title": None, "text": None}, {"user_id": "U2", "title": "Ok", "text": None}])).count() == 0


def test_mots_cles_opposent_satisfaits_et_mecontents(spark):
    lignes = [{"user_id": f"a{i}", "title": "Cream", "text": "smells wonderful", "rating": 5.0} for i in range(10)]
    lignes += [{"user_id": f"b{i}", "title": "Cream", "text": "bad rash", "rating": 1.0} for i in range(6)]
    avis = _avis(spark, lignes)
    mots = t.termes(avis)
    cles = t.mots_cles(avis, mots, "Test")
    trouves = {(l["sentiment"], l["mot"]): l for l in cles.collect()}
    assert ("positif", "wonderful") in trouves and ("negatif", "rash") in trouves
    assert not any(mot == "cream" for _, mot in trouves)  # présent partout : sans intérêt
    assert trouves[("negatif", "rash")]["part_avis"] == 1.0
    produits = {(l["sentiment"], l["mot"]): l["nb_avis"] for l in t.mots_cles_produits(mots, cles).collect()}
    assert produits[("positif", "wonderful")] == 10 and produits[("negatif", "bad rash")] == 6


def test_associations_lift(spark):
    lignes = [{"user_id": f"u{i}", "parent_asin": p} for i in range(4) for p in ("A", "B")]
    lignes += [{"user_id": f"v{i}", "parent_asin": "C"} for i in range(4)]
    lignes += [{"user_id": f"u{i}", "parent_asin": "C", "rating": 1.0} for i in range(4)]  # avis négatifs : ignorés
    paire, = t.associations(_avis(spark, lignes), "Test").collect()
    assert (paire["produit_a"], paire["produit_b"], paire["clients_communs"], paire["lift"]) == ("A", "B", 4, 2.0)


def test_categorie_complete(demo_transformee):
    cfg, lac, bilan, comptes = demo_transformee
    assert bilan == t.BilanNettoyage(lus=2010, doublons=10, conserves=2000)
    assert comptes["avis"] == 2000 and comptes["produits"] == 10
    assert all(lac.lister(t.prefixe(table, "Demo_Beauty")) for table in comptes)
    assert not (cfg.dossier_tampon / "spark" / "Demo_Beauty").exists()


def test_relance_sans_fichiers_perimes(demo_transformee, spark, tmp_path):
    cfg, lac, _, comptes = demo_transformee
    perime = lac.racine / t.prefixe("avis", "Demo_Beauty") / "partie-9999.parquet"
    perime.write_bytes(b"ancien run")
    assert t.transformer_categorie(cfg, "Demo_Beauty", lac, spark)[1] == comptes
    assert not perime.exists()


def test_categorie_non_extraite(spark, tmp_path):
    with pytest.raises(t.TransformError, match="extraction"):
        t.transformer_categorie(Config(dossier_tampon=tmp_path), "Absente", LacLocal(tmp_path / "lac"), spark)
