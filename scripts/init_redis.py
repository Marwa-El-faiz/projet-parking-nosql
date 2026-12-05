"""Initialise Redis. Usage :
  python -m scripts.init_redis                 # lit les parkings dans MongoDB (mongo_repo de A)
  python -m scripts.init_redis P1=120 P2=80    # ou capacites donnees a la main (test sans Mongo)
"""
import sys

from app import redis_repo


def main(args):
    if args:
        parkings = [(a.split("=")[0], int(a.split("=")[1])) for a in args]
    else:
        from app import mongo_repo
        parkings = [(p["id"], p["nb_places"]) for p in mongo_repo.list_parkings()]
    for pid, nb in parkings:
        redis_repo.init_parking(pid, nb)
        print(f"{pid}: libres={redis_repo.get_libres(pid)} (capacite {nb})")


if __name__ == "__main__":
    main(sys.argv[1:])
