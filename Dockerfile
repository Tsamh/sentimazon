# Airflow + Java (requis par Spark) + code du pipeline.
# Le pipeline a son propre environnement virtuel : ses dépendances restent indépendantes de celles d'Airflow.
FROM apache/airflow:3.0.6-python3.11

USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-17-jre-headless \
    && apt-get clean && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /opt/sentimazon/data /opt/sentimazon/rapports \
    && chown -R airflow:root /opt/sentimazon
ENV SENTIMAZON_HOME=/opt/sentimazon \
    SENTIMAZON_PYTHON=/opt/sentimazon/venv/bin/python

USER airflow
COPY --chown=airflow:root requirements.txt /opt/sentimazon/requirements.txt
RUN python -m venv /opt/sentimazon/venv \
    && /opt/sentimazon/venv/bin/pip install --no-cache-dir -r /opt/sentimazon/requirements.txt

COPY --chown=airflow:root sentimazon /opt/sentimazon/sentimazon
COPY --chown=airflow:root config /opt/sentimazon/config
COPY --chown=airflow:root sql /opt/sentimazon/sql
COPY --chown=airflow:root dags /opt/airflow/dags
