import pytest

from sentimazon import demo, extract
from sentimazon.config import Config
from sentimazon.stockage import LacLocal


@pytest.fixture(scope="session")
def spark():
    pytest.importorskip("pyspark")
    from sentimazon.transform import session_spark

    s = session_spark("tests")
    s.sparkContext.setLogLevel("ERROR")
    yield s
    s.stop()


@pytest.fixture(scope="session")
def demo_transformee(tmp_path_factory, spark):
    """Jeu de démonstration extrait puis transformé une seule fois pour tous les tests."""
    from sentimazon.transform import transformer_categorie

    base = tmp_path_factory.mktemp("demo")
    cfg = Config(categories=[demo.CATEGORIE], lac=str(base / "lac"), dossier_tampon=base / "tampon",
                 entrepot=str(base / "entrepot.duckdb"), dossier_rapports=base / "rapports")
    lac = LacLocal(cfg.lac)
    extract.extraire_categorie(cfg, demo.CATEGORIE, lac, fichiers=demo.generer(base / "source", nb=2000))
    bilan, comptes = transformer_categorie(cfg, demo.CATEGORIE, lac, spark)
    return cfg, lac, bilan, comptes
