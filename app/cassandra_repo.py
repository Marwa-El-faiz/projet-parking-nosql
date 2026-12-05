"""Accès à Cassandra : historique des mouvements (section 5.3 et 8.1).

Modèle append-only : on n'utilise jamais UPDATE ni DELETE.
Tous les horodatages sont en UTC.
"""
import logging
import os
import time
from datetime import datetime, timezone
from decimal import Decimal

from cassandra import ConsistencyLevel
from cassandra.cluster import Cluster
from cassandra.concurrent import execute_concurrent_with_args
from cassandra.query import BatchStatement

log = logging.getLogger(__name__)

KEYSPACE = os.getenv("CASSANDRA_KEYSPACE", "parking_ks")


def _vers_datetime_utc(ts) -> datetime:
    """Accepte un datetime ou un timestamp (float) et renvoie un datetime UTC naïf."""
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None)
    if ts.tzinfo is not None:
        return ts.astimezone(timezone.utc).replace(tzinfo=None)
    return ts


class CassandraRepo:
    def __init__(self, hosts=None, port=None, keyspace=KEYSPACE,
                 consistency=None, retries=15, delay=5):
        hosts = hosts or [os.getenv("CASSANDRA_HOST", "localhost")]
        port = port or int(os.getenv("CASSANDRA_PORT", "9042"))
        cl_name = consistency or os.getenv("CASSANDRA_CL", "ONE")
        self.consistency = getattr(ConsistencyLevel, cl_name)

        self.cluster, self.session = self._connecter(hosts, port, keyspace, retries, delay)
        self._preparer_requetes()

    # ------------------------------------------------------------------ C2
    @staticmethod
    def _connecter(hosts, port, keyspace, retries, delay):
        """Connexion avec retry : Cassandra met 30 à 90 s à démarrer."""
        derniere_erreur = None
        for essai in range(1, retries + 1):
            try:
                cluster = Cluster(hosts, port=port)
                session = cluster.connect(keyspace)
                log.info("Connecté à Cassandra (essai %d)", essai)
                return cluster, session
            except Exception as e:  # noqa: BLE001
                derniere_erreur = e
                log.warning("Cassandra pas prêt (essai %d/%d) : %s", essai, retries, e)
                time.sleep(delay)
        raise ConnectionError(f"Impossible de joindre Cassandra : {derniere_erreur}")

    def _preparer_requetes(self):
        s = self.session
        self.ins_mvt = s.prepare(
            "INSERT INTO mouvements (parking_id, jour, ts, plaque, type, place, montant) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)")
        self.ins_veh = s.prepare(
            "INSERT INTO mouvements_par_vehicule (plaque, ts, parking_id, type, place, montant) "
            "VALUES (?, ?, ?, ?, ?, ?)")
        self.sel_jour = s.prepare(
            "SELECT * FROM mouvements WHERE parking_id = ? AND jour = ?")
        self.sel_jour_limit = s.prepare(
            "SELECT * FROM mouvements WHERE parking_id = ? AND jour = ? LIMIT ?")
        self.sel_dernier = s.prepare(
            "SELECT * FROM mouvements_par_vehicule WHERE plaque = ? LIMIT 1")
        self.sel_recents = s.prepare(
            "SELECT * FROM mouvements_par_vehicule WHERE plaque = ? LIMIT 10")
        for st in (self.ins_mvt, self.ins_veh, self.sel_jour,
                   self.sel_jour_limit, self.sel_dernier, self.sel_recents):
            st.consistency_level = self.consistency

    def fermer(self):
        self.cluster.shutdown()

    # ------------------------------------------------------------------ C3
    def ajouter_mouvement(self, parking_id, plaque, type, place, ts, montant=None):
        """Écrit l'événement dans les deux tables via un BATCH."""
        if type not in ("ENTREE", "SORTIE"):
            raise ValueError("type doit être 'ENTREE' ou 'SORTIE'")
        ts = _vers_datetime_utc(ts)
        jour = ts.date()
        if montant is not None:
            montant = Decimal(str(montant))

        batch = BatchStatement(consistency_level=self.consistency)
        batch.add(self.ins_mvt, (parking_id, jour, ts, plaque, type, place, montant))
        batch.add(self.ins_veh, (plaque, ts, parking_id, type, place, montant))
        self.session.execute(batch)

    # ------------------------------------------------------------------ C5
    def mouvements_parking_jour(self, parking_id, jour, limit=None):
        """Mouvements d'un parking sur un jour, du plus récent au plus ancien."""
        if limit:
            rows = self.session.execute(self.sel_jour_limit, (parking_id, jour, limit))
        else:
            rows = self.session.execute(self.sel_jour, (parking_id, jour))
        return list(rows)

    # ------------------------------------------------------------------ C6
    def dernier_mouvement(self, plaque):
        """Dernier mouvement d'une plaque (Row) ou None."""
        return self.session.execute(self.sel_dernier, (plaque,)).one()

    def derniere_entree(self, plaque):
        """Horodatage (datetime UTC) de la dernière ENTREE d'une plaque, ou None."""
        for row in self.session.execute(self.sel_recents, (plaque,)):
            if row.type == "ENTREE":
                return row.ts
        return None

    # ------------------------------------------------------------------ C9
    def dernieres_entrees(self):
        """Véhicules encore présents : plaques dont le dernier mouvement est ENTREE.

        Renvoie une liste de dict {plaque, parking_id, place, heure_entree},
        à passer à redis_repo.rebuild_depuis().
        """
        plaques = [r.plaque for r in self.session.execute(
            "SELECT DISTINCT plaque FROM mouvements_par_vehicule")]
        resultats = execute_concurrent_with_args(
            self.session, self.sel_dernier, [(p,) for p in plaques],
            concurrency=50, raise_on_first_error=True)

        presents = []
        for succes, rows in resultats:
            row = next(iter(rows), None) if succes else None
            if row is not None and row.type == "ENTREE":
                presents.append({
                    "plaque": row.plaque,
                    "parking_id": row.parking_id,
                    "place": row.place,
                    "heure_entree": row.ts,
                })
        return presents

# Fonctions de module : interface attendue par parking_service (contrats 8.1).
_repo = None


def _get_repo():
    global _repo
    if _repo is None:
        _repo = CassandraRepo()
    return _repo


def ajouter_mouvement(parking_id, plaque, type, place, ts, montant=None):
    return _get_repo().ajouter_mouvement(parking_id, plaque, type, place, ts, montant)


def mouvements_parking_jour(parking_id, jour, limit=None):
    return _get_repo().mouvements_parking_jour(parking_id, jour, limit)


def dernier_mouvement(plaque):
    return _get_repo().dernier_mouvement(plaque)


def derniere_entree(plaque):
    return _get_repo().derniere_entree(plaque)


def dernieres_entrees():
    return _get_repo().dernieres_entrees()
