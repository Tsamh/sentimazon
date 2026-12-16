"""DAG Airflow : avis Amazon, une branche par catégorie puis un chargement unique.

categories -> extraire[catégorie] -> transformer[catégorie] -> charger_et_publier

Les catégories sont choisies au lancement (formulaire "Trigger DAG") ; une tâche par catégorie est créée à
l'exécution. Le pipeline tourne dans son propre environnement Python, indépendant de celui d'Airflow.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Param, task

DOSSIER = os.environ.get("SENTIMAZON_HOME", "/opt/sentimazon")
PYTHON = os.environ.get("SENTIMAZON_PYTHON", "python")
ETAPE = f'cd "{DOSSIER}" && "{PYTHON}" -m sentimazon.pipeline --etape '
CATEGORIES = [c.strip() for c in os.environ.get("CATEGORIES", "All_Beauty").split(",") if c.strip()]

with DAG(
    dag_id="sentimazon_avis",
    description="Avis Amazon -> lac -> Spark et TextBlob -> Snowflake ou DuckDB -> rapport",
    schedule="0 4 1 * *",  # recalcul mensuel ; les catégories déjà téléchargées ne le sont pas de nouveau
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=5)},
    params={
        "categories": Param(CATEGORIES, type="array", minItems=1, items={"type": "string", "pattern": "^[A-Za-z0-9_]+$"},
                            description="Catégories Amazon Reviews 2023, ou Demo_Beauty pour des avis fictifs"),
        "max_avis": Param(int(os.environ.get("MAX_AVIS") or 0), type="integer", minimum=0,
                          description="Nombre maximal d'avis par catégorie (0 = tous)"),
        "forcer": Param(False, type="boolean", description="Retélécharger les catégories déjà présentes"),
    },
    tags=["avis", "nlp", "spark"],
) as dag:

    @task
    def categories(params: dict) -> list[dict[str, str]]:
        """Variables d'environnement de chaque branche (sans doublon, ordre conservé)."""
        return [{"CATEGORIES": c, "MAX_AVIS": str(params["max_avis"])} for c in dict.fromkeys(params["categories"])]

    liste = categories()
    extraire = BashOperator.partial(
        task_id="extraire",
        bash_command=ETAPE + "extraire{{ ' --forcer' if params.forcer else '' }}",
        append_env=True,
        max_active_tis_per_dagrun=2,  # ne pas surcharger le serveur de l'université
        execution_timeout=timedelta(hours=3),
    ).expand(env=liste)
    transformer = BashOperator.partial(
        task_id="transformer",
        bash_command=ETAPE + "transformer",
        append_env=True,
        max_active_tis_per_dagrun=1,  # Spark local utilise déjà tous les coeurs
        execution_timeout=timedelta(hours=3),
    ).expand(env=liste)
    charger = BashOperator(
        task_id="charger_et_publier",
        bash_command=ETAPE + "charger",
        env={"CATEGORIES": "{{ params.categories | unique | join(',') }}"},
        append_env=True,
        execution_timeout=timedelta(hours=1),
    )

    extraire >> transformer >> charger
