"""B10 : tests Redis (necessite un Redis local : docker compose up -d redis). Utilise la base 15."""
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import redis

from app import redis_repo as rr


@pytest.fixture(autouse=True)
def base_propre():
    c = redis.Redis(host="localhost", port=6379, db=15, decode_responses=True)
    try:
        c.ping()
    except redis.ConnectionError:
        pytest.skip("Redis indisponible")
    c.flushdb()
    rr.set_client(c)
    yield c
    c.flushdb()
    rr.set_client(None)


def test_init_idempotent():
    rr.init_parking("P1", 120)
    rr.init_parking("P1", 120)
    assert rr.get_libres("P1") == 120
    assert rr.get_client().scard("places_libres:P1") == 120


def test_entree_sortie():
    rr.init_parking("P1", 5)
    n = rr.occuper_place("P1", "111-A-1", ts=1790000000)
    assert 1 <= n <= 5
    assert rr.get_libres("P1") == 4
    assert rr.get_place_de("111-A-1") == ("P1", n)
    assert rr.get_heure_entree("111-A-1") == 1790000000
    info = rr.liberer_place("111-A-1")
    assert info == {"parking_id": "P1", "place": n, "heure_entree": 1790000000.0}
    assert rr.get_libres("P1") == 5 and rr.verifier_coherence("P1")


def test_doublon_et_absent():
    rr.init_parking("P1", 5)
    rr.occuper_place("P1", "X")
    with pytest.raises(rr.VehiculeDejaPresent):
        rr.occuper_place("P1", "X")
    with pytest.raises(rr.VehiculeAbsent):
        rr.liberer_place("INCONNU")
    assert rr.get_libres("P1") == 4


def test_parking_complet_et_alerte():
    rr.init_parking("P2", 2)
    p = rr.get_client().pubsub()
    p.subscribe(rr.CANAL_ALERTES)
    p.get_message(timeout=1)  # confirmation d'abonnement
    rr.occuper_place("P2", "A")
    rr.occuper_place("P2", "B")
    with pytest.raises(rr.ParkingComplet):
        rr.occuper_place("P2", "C")
    assert rr.get_libres("P2") == 0
    msg = p.get_message(timeout=2)
    assert msg and "P2" in msg["data"]


def test_concurrence_100_entrees_50_places():
    rr.init_parking("PC", 50)

    def essai(i):
        try:
            return rr.occuper_place("PC", f"PL-{i}")
        except rr.ParkingComplet:
            return None

    with ThreadPoolExecutor(max_workers=20) as ex:
        res = list(ex.map(essai, range(100)))
    places = [x for x in res if x is not None]
    assert len(places) == 50 and len(set(places)) == 50  # aucune place attribuee deux fois
    assert rr.get_libres("PC") == 0 and rr.verifier_coherence("PC")


def test_compteur_jamais_superieur_capacite():
    rr.init_parking("P1", 3)
    rr.occuper_place("P1", "A")
    rr.liberer_place("A")
    with pytest.raises(rr.VehiculeAbsent):
        rr.liberer_place("A")
    assert rr.get_libres("P1") == 3


def test_reconstruction_apres_flushall():
    rr.init_parking("P1", 10)
    rr.init_parking("P2", 4)
    for i in range(3):
        rr.occuper_place("P1", f"V{i}", ts=1790000000 + i)
    rr.occuper_place("P2", "W", ts=1790000100)
    avant = rr.get_tous_libres()
    dernieres = []
    for plaque in ["V0", "V1", "V2", "W"]:
        pid, n = rr.get_place_de(plaque)
        dernieres.append({"plaque": plaque, "parking_id": pid, "place": n,
                          "heure_entree": rr.get_heure_entree(plaque)})
    rr.get_client().flushall()
    rr.rebuild_depuis(dernieres, capacites={"P1": 10, "P2": 4})
    assert rr.get_tous_libres() == avant
    assert rr.verifier_coherence("P1") and rr.verifier_coherence("P2")
    assert rr.get_heure_entree("W") == 1790000100
