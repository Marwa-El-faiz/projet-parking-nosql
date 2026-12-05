"""Démo étape 9 : panne Redis (FLUSHALL) puis reconstruction depuis Cassandra.
Usage : python scripts/demo_panne_redis.py"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import cassandra_repo, mongo_repo, redis_repo


def etat(titre):
    libres = redis_repo.get_tous_libres()
    print(f"\n--- {titre} ---")
    for p in mongo_repo.list_parkings():
        print(f"  {p['id']} {p['nom']:<24} {libres.get(p['id'], 0):>4} / {p['nb_places']:<4} libres")
    return libres


avant = etat("AVANT la panne")
input("\n>>> Appuyez sur Entrée pour simuler la panne Redis (FLUSHALL)... ")
redis_repo.get_client().flushall()
etat("APRES FLUSHALL (Redis vide : compteurs perdus)")

input("\n>>> Appuyez sur Entrée pour reconstruire depuis Cassandra... ")
t0 = time.time()
presents = cassandra_repo.dernieres_entrees()
capacites = {p["id"]: p["nb_places"] for p in mongo_repo.list_parkings()}
redis_repo.rebuild_depuis(presents, capacites)
print(f"\nReconstruction : {len(presents)} véhicules présents relus dans Cassandra en {time.time() - t0:.2f} s")
apres = etat("APRES reconstruction")

print("\nRésultat :", "IDENTIQUE à l'état d'avant la panne ✔" if avant == apres else f"DIFFERENT ✘ avant={avant} apres={apres}")
