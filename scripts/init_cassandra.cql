-- Initialisation Cassandra - Sujet 15 : Gestion d'un parking

CREATE KEYSPACE IF NOT EXISTS parking_ks
  WITH replication = {'class': 'SimpleStrategy', 'replication_factor': 1};

-- Requete 1 : mouvements d'un parking sur un jour
CREATE TABLE IF NOT EXISTS parking_ks.mouvements (
    parking_id text,
    jour       date,
    ts         timestamp,
    plaque     text,
    type       text,
    place      int,
    montant    decimal,
    PRIMARY KEY ((parking_id, jour), ts, plaque)
) WITH CLUSTERING ORDER BY (ts DESC);

-- Requete 2 : historique d'une plaque
CREATE TABLE IF NOT EXISTS parking_ks.mouvements_par_vehicule (
    plaque     text,
    ts         timestamp,
    parking_id text,
    type       text,
    place      int,
    montant    decimal,
    PRIMARY KEY ((plaque), ts)
) WITH CLUSTERING ORDER BY (ts DESC);