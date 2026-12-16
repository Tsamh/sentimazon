import pytest

from sentimazon import demo, pipeline, transform


@pytest.fixture
def environnement(tmp_path, monkeypatch, spark):
    for nom, valeur in {"LAC": "lac", "DOSSIER_TAMPON": "tampon", "ENTREPOT": "e.duckdb", "DOSSIER_RAPPORTS": "rapports"}.items():
        monkeypatch.setenv(nom, str(tmp_path / valeur))
    # la session Spark est partagée entre les tests : le pipeline ne doit pas l'arrêter
    monkeypatch.setattr(spark, "stop", lambda: None)
    monkeypatch.setattr(transform, "session_spark", lambda: spark)
    generer = demo.generer
    monkeypatch.setattr(demo, "generer", lambda dossier: generer(dossier, nb=300))
    return tmp_path


def test_demo_puis_relance_par_etape(environnement, monkeypatch):
    assert pipeline.main(["--demo"]) == 0
    html = (environnement / "rapports" / "avis-Demo_Beauty.html").read_text(encoding="utf-8")
    assert pipeline.NOTE_DEMO in html
    monkeypatch.setenv("CATEGORIES", "Demo_Beauty")  # comme le font les tâches Airflow
    for etape in pipeline.ETAPES:
        assert pipeline.main(["--etape", etape]) == 0


def test_etape_sans_prerequis(environnement):
    assert pipeline.main(["--categorie", "Absente", "--etape", "transformer"]) == 1
    assert pipeline.main(["--categorie", "Absente", "--etape", "charger"]) == 1
