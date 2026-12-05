"""Prépare la démo : python scripts/demo_prepare.py
- 3 véhicules garés dans P1 depuis 2 h 10 (standard, réduit, mensuel) -> montants 24 / 12 / 0 MAD
- remplit P2 (50 places) jusqu'à ce qu'il reste 2 places libres."""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import cassandra_repo, parking_service, redis_repo
from app.errors import ParkingError


def entree_passee(plaque, pid, minutes):
    ts = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    try:
        place = redis_repo.occuper_place(pid, plaque, ts.timestamp())
    except ParkingError as e:
        print(f"  {plaque}: ignoré ({e.__class__.__name__})")
        return
    cassandra_repo.ajouter_mouvement(pid, plaque, "ENTREE", place, ts)
    print(f"  {plaque} garé en {pid} place {place} depuis {minutes} min")


print("Véhicules de démonstration (P1, depuis 2 h 10) :")
for plaque in ("20001-D-4", "10002-B-2", "10001-A-1"):   # standard, réduit, mensuel
    entree_passee(plaque, "P1", 130)

cible = 2
libres = redis_repo.get_libres("P2")
print(f"Remplissage de P2 : {libres} libres -> {cible}")
for i in range(max(0, libres - cible)):
    try:
        parking_service.entree(f"DEMO{i:03d}-Z-9", "P2")
    except ParkingError:
        pass
print("État final :", {p: redis_repo.get_libres(p) for p in ("P1", "P2")})
