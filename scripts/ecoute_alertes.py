"""B9 (bonus) : abonne qui affiche en direct les alertes 'parking complet'."""
import json

from app import redis_repo


def main():
    p = redis_repo.get_client().pubsub()
    p.subscribe(redis_repo.CANAL_ALERTES)
    print(f"En ecoute sur {redis_repo.CANAL_ALERTES} ... (Ctrl+C pour quitter)")
    try:
        for m in p.listen():
            if m["type"] == "message":
                a = json.loads(m["data"])
                print(f"ALERTE : le parking {a['parking_id']} est COMPLET ({a['horodatage']})")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
