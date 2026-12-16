-- Entrepôt : même script pour Snowflake et DuckDB. Toutes les tables portent la catégorie, unité de rechargement.

CREATE TABLE IF NOT EXISTS fait_avis (
    avis_id          VARCHAR NOT NULL,
    categorie        VARCHAR NOT NULL,
    produit_id       VARCHAR NOT NULL,
    client_id        VARCHAR NOT NULL,
    date_avis        DATE NOT NULL,
    note             INTEGER NOT NULL,
    titre            VARCHAR,
    texte            VARCHAR,
    votes_utiles     INTEGER,
    achat_verifie    BOOLEAN,
    polarite         DOUBLE,
    subjectivite     DOUBLE,
    sentiment        VARCHAR,
    sentiment_note   VARCHAR NOT NULL,
    accord           BOOLEAN
);

CREATE TABLE IF NOT EXISTS agg_produits (
    categorie        VARCHAR NOT NULL,
    produit_id       VARCHAR NOT NULL,
    produit          VARCHAR,
    marque           VARCHAR,
    prix             DOUBLE,
    nb_avis          BIGINT,
    note_moyenne     DOUBLE,
    note_lissee      DOUBLE,
    polarite_moyenne DOUBLE,
    nb_positifs      BIGINT,
    nb_neutres       BIGINT,
    nb_negatifs      BIGINT,
    votes_utiles     BIGINT,
    premier_avis     DATE,
    dernier_avis     DATE,
    rang             INTEGER
);

CREATE TABLE IF NOT EXISTS agg_mensuel (
    categorie        VARCHAR NOT NULL,
    mois             DATE NOT NULL,
    nb_avis          BIGINT,
    note_moyenne     DOUBLE,
    polarite_moyenne DOUBLE,
    nb_positifs      BIGINT,
    nb_neutres       BIGINT,
    nb_negatifs      BIGINT
);

CREATE TABLE IF NOT EXISTS agg_note_sentiment (
    categorie        VARCHAR NOT NULL,
    note             INTEGER NOT NULL,
    sentiment        VARCHAR NOT NULL,
    nb_avis          BIGINT
);

CREATE TABLE IF NOT EXISTS agg_mots_cles (
    categorie        VARCHAR NOT NULL,
    sentiment        VARCHAR NOT NULL,
    mot              VARCHAR NOT NULL,
    nb_avis          BIGINT,
    part_avis        DOUBLE,
    specificite      DOUBLE,
    rang             INTEGER
);

CREATE TABLE IF NOT EXISTS agg_mots_cles_produits (
    categorie        VARCHAR NOT NULL,
    produit_id       VARCHAR NOT NULL,
    sentiment        VARCHAR NOT NULL,
    mot              VARCHAR NOT NULL,
    nb_avis          BIGINT,
    rang             INTEGER
);

CREATE TABLE IF NOT EXISTS agg_associations (
    categorie        VARCHAR NOT NULL,
    produit_a        VARCHAR NOT NULL,
    produit_b        VARCHAR NOT NULL,
    clients_communs  BIGINT,
    lift             DOUBLE
);

CREATE TABLE IF NOT EXISTS journal_chargements (
    categorie        VARCHAR NOT NULL,
    charge_le        TIMESTAMP NOT NULL,
    nb_avis          BIGINT,
    nb_produits      BIGINT
);

-- Synthèse par catégorie : première page du tableau de bord
CREATE OR REPLACE VIEW v_synthese_categories AS
SELECT categorie,
       COUNT(*)                                                            AS nb_avis,
       COUNT(DISTINCT produit_id)                                          AS nb_produits,
       COUNT(DISTINCT client_id)                                           AS nb_clients,
       AVG(note)                                                           AS note_moyenne,
       AVG(polarite)                                                       AS polarite_moyenne,
       AVG(CASE WHEN sentiment = 'positif' THEN 1.0 ELSE 0.0 END)          AS part_positifs,
       AVG(CASE WHEN sentiment = 'negatif' THEN 1.0 ELSE 0.0 END)          AS part_negatifs,
       AVG(CASE WHEN accord THEN 1.0 WHEN NOT accord THEN 0.0 END)         AS taux_accord,
       MIN(date_avis)                                                      AS premier_avis,
       MAX(date_avis)                                                      AS dernier_avis
FROM fait_avis
GROUP BY categorie;

-- Produits recommandés : au moins 10 avis, note lissée et part d'avis positifs élevées
CREATE OR REPLACE VIEW v_produits_recommandes AS
SELECT categorie, rang, produit_id, produit, marque, prix, nb_avis, note_moyenne, note_lissee,
       nb_positifs * 1.0 / nb_avis AS part_positifs
FROM agg_produits
WHERE nb_avis >= 10 AND note_lissee >= 4 AND nb_positifs * 1.0 / nb_avis >= 0.6;

-- Avis dont le texte contredit la note : à relire en priorité par l'équipe produit
CREATE OR REPLACE VIEW v_avis_contradictoires AS
SELECT categorie, produit_id, avis_id, date_avis, note, polarite, sentiment, titre, texte, votes_utiles
FROM fait_avis
WHERE (note >= 4 AND sentiment = 'negatif') OR (note <= 2 AND sentiment = 'positif');

-- Suggestions croisées dans les deux sens : "les clients satisfaits de A ont aussi aimé B"
CREATE OR REPLACE VIEW v_suggestions AS
SELECT s.categorie, s.produit_id, p.produit, s.suggestion_id, q.produit AS suggestion, s.clients_communs, s.lift
FROM (
    SELECT categorie, produit_a AS produit_id, produit_b AS suggestion_id, clients_communs, lift FROM agg_associations
    UNION ALL
    SELECT categorie, produit_b, produit_a, clients_communs, lift FROM agg_associations
) s
JOIN agg_produits p ON p.categorie = s.categorie AND p.produit_id = s.produit_id
JOIN agg_produits q ON q.categorie = s.categorie AND q.produit_id = s.suggestion_id
WHERE s.lift > 1;
