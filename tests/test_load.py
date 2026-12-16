import shutil

import pytest

from sentimazon import load
from sentimazon.config import ConfigError
from sentimazon.stockage import TABLES, LacLocal, prefixe

CATEGORIE = "Demo_Beauty"
ENV = {v: "test" for v in load.VARIABLES_SNOWFLAKE}


@pytest.fixture(params=["duckdb", "snowflake"])
def entrepot(request, tmp_path):
    """Les mêmes tests pour les deux entrepôts ; Snowflake est émulé par fakesnow."""
    if request.param == "duckdb":
        e = load.EntrepotDuckDB(tmp_path / "e.duckdb")
        load.creer_schema(e)
        yield e
        e.fermer()
    else:
        fakesnow = pytest.importorskip("fakesnow")
        with fakesnow.patch():
            import snowflake.connector

            e = load.EntrepotSnowflake(ENV, snowflake.connector.connect)
            load.creer_schema(e)
            yield e
            e.fermer()


def _compter(entrepot, table):
    return entrepot.executer(f"SELECT COUNT(*) FROM {table}")[0][0]


def test_chargement_idempotent(demo_transformee, entrepot):
    cfg, lac, _, comptes = demo_transformee
    for _ in range(2):
        assert load.charger_categorie(cfg, CATEGORIE, lac, entrepot) == 2000
    load.creer_schema(entrepot)  # rejouable sans perte
    assert {t: _compter(entrepot, table) for t, table in TABLES.items()} == comptes
    assert _compter(entrepot, "journal_chargements") == 2


def test_vues(demo_transformee, entrepot):
    cfg, lac, *_ = demo_transformee
    load.charger_categorie(cfg, CATEGORIE, lac, entrepot)
    synthese, = entrepot.lire("SELECT * FROM v_synthese_categories")
    assert (synthese["nb_avis"], synthese["nb_produits"]) == (2000, 10)
    assert 0.5 < synthese["taux_accord"] < 1 and 0 < synthese["part_negatifs"] < synthese["part_positifs"] < 1
    recommandes = entrepot.lire("SELECT produit FROM v_produits_recommandes ORDER BY rang")
    assert {"Shea Butter Balm", "Argan Hair Oil"} <= {r["produit"] for r in recommandes}
    assert all(s["lift"] > 1 for s in entrepot.lire("SELECT * FROM v_suggestions"))


def test_echec_laisse_la_version_precedente(demo_transformee, entrepot, tmp_path):
    cfg, lac, *_ = demo_transformee
    load.charger_categorie(cfg, CATEGORIE, lac, entrepot)
    # lac incohérent : le détail des avis est doublé, les agrégats sont inchangés
    copie = LacLocal(tmp_path / "lac")
    shutil.copytree(lac.racine, copie.racine)
    for c in copie.lister(prefixe("avis", CATEGORIE)):
        shutil.copyfile(copie.racine / c, copie.racine / c.replace("partie-", "copie-"))
    with pytest.raises(load.LoadError, match="double"):
        load.charger_categorie(cfg, CATEGORIE, copie, entrepot)
    assert _compter(entrepot, "fait_avis") == 2000 and _compter(entrepot, "journal_chargements") == 1


def test_transformation_absente(tmp_path, demo_transformee, entrepot):
    with pytest.raises(load.LoadError, match="transformation"):
        load.charger_categorie(demo_transformee[0], CATEGORIE, LacLocal(tmp_path / "vide"), entrepot)


def test_variables_snowflake_manquantes():
    with pytest.raises(ConfigError, match="SNOWFLAKE_PASSWORD"):
        load.EntrepotSnowflake({**ENV, "SNOWFLAKE_PASSWORD": ""})


def test_decoupage_sql():
    assert load.instructions("-- note ; piège\nSELECT 1;\n\nSELECT 2 ;\n") == ["SELECT 1", "SELECT 2"]
