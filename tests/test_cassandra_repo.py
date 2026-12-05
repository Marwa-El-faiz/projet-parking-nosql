"""Tests de app/cassandra_repo.py.

Nécessitent un Cassandra qui tourne (docker compose up -d) avec le schéma créé
(scripts/init_cassandra.cql). Les tests sont ignorés (skip) si Cassandra est injoignable.

Les données de test utilisent le parking "PTEST", des plaques "TEST-..." et une date
ancienne (2000-01-01) pour ne jamais se mélanger avec le jeu de données de la démo.
Elles sont supprimées en fin de test (c'est le seul endroit où l'on fait des DELETE).
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

pytest.importorskip("cassandra", reason="cassandra-driver non installé")

from app.cassandra_repo import CassandraRepo  # noqa: E402

PID = "PTEST"
JOUR = date(2000, 1, 1)
T0 = datetime(2000, 1, 1, 8, 0, 0)  # UTC naïf


@pytest.fixture(scope="module")
def repo():
    try:
        r = CassandraRepo(retries=1, delay=0)
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Cassandra injoignable : {e}")
    yield r
    r.session.execute("DELETE FROM mouvements WHERE parking_id = %s AND jour = %s", (PID, JOUR))
    r.fermer()


@pytest.fixture
def plaque(repo):
    p = f"TEST-{uuid.uuid4().hex[:8]}"
    yield p
    repo.session.execute("DELETE FROM mouvements_par_vehicule WHERE plaque = %s", (p,))


def test_ajouter_mouvement_ecrit_dans_les_deux_tables(repo, plaque):
    repo.ajouter_mouvement(PID, plaque, "ENTREE", 7, T0)

    row_veh = repo.dernier_mouvement(plaque)
    assert row_veh.type == "ENTREE" and row_veh.place == 7 and row_veh.parking_id == PID

    lignes = [r for r in repo.mouvements_parking_jour(PID, JOUR) if r.plaque == plaque]
    assert len(lignes) == 1
    assert lignes[0].ts == row_veh.ts == T0  # même horodatage dans les 2 tables


def test_type_invalide(repo, plaque):
    with pytest.raises(ValueError):
        repo.ajouter_mouvement(PID, plaque, "AUTRE", 1, T0)


def test_montant_enregistre_pour_une_sortie(repo, plaque):
    repo.ajouter_mouvement(PID, plaque, "ENTREE", 3, T0)
    repo.ajouter_mouvement(PID, plaque, "SORTIE", 3, T0 + timedelta(hours=2), Decimal("24.00"))
    dernier = repo.dernier_mouvement(plaque)
    assert dernier.type == "SORTIE"
    assert dernier.montant == Decimal("24.00")


def test_dernier_mouvement_est_le_plus_recent(repo, plaque):
    repo.ajouter_mouvement(PID, plaque, "ENTREE", 1, T0)
    repo.ajouter_mouvement(PID, plaque, "SORTIE", 1, T0 + timedelta(hours=1), Decimal("8.00"))
    assert repo.dernier_mouvement(plaque).type == "SORTIE"


def test_dernier_mouvement_plaque_inconnue(repo):
    assert repo.dernier_mouvement("TEST-INCONNUE") is None


def test_derniere_entree(repo, plaque):
    repo.ajouter_mouvement(PID, plaque, "ENTREE", 5, T0)
    repo.ajouter_mouvement(PID, plaque, "SORTIE", 5, T0 + timedelta(hours=1), Decimal("8.00"))
    t_entree2 = T0 + timedelta(hours=3)
    repo.ajouter_mouvement(PID, plaque, "ENTREE", 6, t_entree2)
    assert repo.derniere_entree(plaque) == t_entree2


def test_derniere_entree_plaque_inconnue(repo):
    assert repo.derniere_entree("TEST-INCONNUE") is None


def test_mouvements_parking_jour_tries_du_plus_recent(repo, plaque):
    for i in range(3):
        repo.ajouter_mouvement(PID, plaque, "ENTREE" if i % 2 == 0 else "SORTIE",
                               i + 1, T0 + timedelta(minutes=i))
    ts = [r.ts for r in repo.mouvements_parking_jour(PID, JOUR)]
    assert ts == sorted(ts, reverse=True)


def test_mouvements_parking_jour_limit(repo, plaque):
    for i in range(5):
        repo.ajouter_mouvement(PID, plaque, "ENTREE", i + 1, T0 + timedelta(minutes=i))
    assert len(repo.mouvements_parking_jour(PID, JOUR, limit=2)) == 2


def test_timestamp_float_accepte(repo, plaque):
    ts_float = T0.replace(tzinfo=timezone.utc).timestamp()
    repo.ajouter_mouvement(PID, plaque, "ENTREE", 2, ts_float)
    # un float est interprété comme un timestamp UTC
    assert repo.dernier_mouvement(plaque).ts == T0


def test_dernieres_entrees_contient_uniquement_les_presents(repo):
    present = f"TEST-{uuid.uuid4().hex[:8]}"
    parti = f"TEST-{uuid.uuid4().hex[:8]}"
    try:
        repo.ajouter_mouvement(PID, present, "ENTREE", 10, T0)
        repo.ajouter_mouvement(PID, parti, "ENTREE", 11, T0)
        repo.ajouter_mouvement(PID, parti, "SORTIE", 11, T0 + timedelta(hours=1), Decimal("8.00"))

        resultat = {e["plaque"]: e for e in repo.dernieres_entrees()}
        assert present in resultat
        assert parti not in resultat
        assert resultat[present]["parking_id"] == PID
        assert resultat[present]["place"] == 10
        assert resultat[present]["heure_entree"] == T0
    finally:
        for p in (present, parti):
            repo.session.execute("DELETE FROM mouvements_par_vehicule WHERE plaque = %s", (p,))