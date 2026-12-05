"""Seed MongoDB idempotent, aligné sur le générateur de Douaa (mêmes parkings, capacités, tarifs, abonnés).
Usage : python scripts/seed_mongo.py   (relançable sans doublon)"""
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pymongo import ASCENDING, MongoClient

from app import config
from scripts.generate_mouvements import PARKINGS   # source unique de vérité

ABONNES_JSON = os.path.join(os.path.dirname(__file__), "..", "data", "abonnes_generes.json")
ADRESSES = {
    "P1": ("12 Avenue Hassan II", "Casablanca", "20000"),
    "P2": ("Boulevard Mohammed V", "Casablanca", "20250"),
    "P3": ("Boulevard des Almohades", "Casablanca", "20030"),
    "P4": ("Boulevard Zerktouni", "Casablanca", "20100"),
    "P5": ("Route de l'Aéroport", "Nouaceur", "27000"),
}
# Abonnés de démonstration (hors historique Cassandra)
DEMO = [
    ("Amine El Idrissi", "10001-A-1", "P1", "mensuel", "2027-12-31"),
    ("Sara Benali", "10002-B-2", "P1", "reduit", "2027-12-31"),
    ("Karim Tazi", "10003-C-3", "P1", "mensuel", "2026-06-30"),   # expiré
]


def _fin_de_journee(s):
    return datetime.strptime(s, "%Y-%m-%d").replace(hour=23, minute=59, second=59, tzinfo=timezone.utc)


def main():
    db = MongoClient(config.MONGO_HOST, config.MONGO_PORT, tz_aware=True)[config.MONGO_DB]

    if "parkings" not in db.list_collection_names():
        db.create_collection("parkings", validator={"$jsonSchema": {
            "bsonType": "object", "required": ["nom", "nb_places", "tarifs"],
            "properties": {
                "nb_places": {"bsonType": "int", "minimum": 1},
                "tarifs": {"bsonType": "object", "properties": {
                    "tarif_heure": {"bsonType": ["double", "int"], "minimum": 0},
                    "tarif_journalier": {"bsonType": ["double", "int"], "minimum": 0},
                    "gratuit_minutes": {"bsonType": ["double", "int"], "minimum": 0}}}}}})

    # Remise à plat : le contenu Mongo = exactement celui du générateur (idempotent)
    db.parkings.delete_many({})
    db.abonnes.delete_many({})
    db.parkings.create_index([("nom", ASCENDING)], unique=True)
    db.abonnes.create_index([("plaque", ASCENDING)], unique=True)
    db.abonnes.create_index([("parking_id", ASCENDING), ("plaque", ASCENDING)])

    docs = []
    for pid, p in PARKINGS.items():
        rue, ville, cp = ADRESSES.get(pid, ("", "", ""))
        docs.append({"_id": pid, "nom": p["nom"],
                     "adresse": {"rue": rue, "ville": ville, "code_postal": cp},
                     "nb_places": int(p["nb_places"]), "tarifs": p["tarifs"]})
    db.parkings.insert_many(docs)

    with open(ABONNES_JSON, encoding="utf-8") as f:
        abonnes = [{"nom": a["nom"], "plaque": a["plaque"], "parking_id": a["parking_id"],
                    "type_abonnement": a["type_abonnement"], "date_fin": _fin_de_journee(a["date_fin"])}
                   for a in json.load(f)]
    abonnes += [{"nom": n, "plaque": pl, "parking_id": pid, "type_abonnement": t,
                 "date_fin": _fin_de_journee(d)} for n, pl, pid, t, d in DEMO]
    db.abonnes.insert_many(abonnes)

    now = datetime.now(timezone.utc)
    print(f"parkings: {db.parkings.count_documents({})} | abonnés: {db.abonnes.count_documents({})} "
          f"| valides: {db.abonnes.count_documents({'date_fin': {'$gte': now}})} "
          f"| expirés: {db.abonnes.count_documents({'date_fin': {'$lt': now}})}")


if __name__ == "__main__":
    main()
