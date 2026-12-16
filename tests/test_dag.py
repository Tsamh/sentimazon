"""Structure du DAG ; ignoré si Airflow n'est pas installé (il a son propre environnement)."""
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("airflow.sdk")


@pytest.fixture(scope="module")
def dag():
    chemin = Path(__file__).parent.parent / "dags" / "sentimazon_avis.py"
    spec = importlib.util.spec_from_file_location("dag_avis", chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.dag


def test_enchainement(dag):
    assert {t.task_id: sorted(t.downstream_task_ids) for t in dag.tasks} == {
        "categories": ["extraire", "transformer"], "extraire": ["transformer"], "transformer": ["charger_et_publier"],
        "charger_et_publier": []}


def test_une_branche_par_categorie(dag):
    fonction = dag.get_task("categories").python_callable
    assert fonction({"categories": ["A", "B", "A"], "max_avis": 5}) == [
        {"CATEGORIES": "A", "MAX_AVIS": "5"}, {"CATEGORIES": "B", "MAX_AVIS": "5"}]


def test_categorie_controlee_au_lancement(dag):
    with pytest.raises(Exception, match="(?i)invalid"):
        dag.params.update({"categories": ["x; rm -rf /"]})
        dag.params.validate()
