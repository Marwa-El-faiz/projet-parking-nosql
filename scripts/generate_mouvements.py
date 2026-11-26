#!/usr/bin/env python3
"""Génération et chargement d'un jeu de données réaliste dans Cassandra (C4).

Exemples :
    python scripts/generate_mouvements.py --dry-run                 # sans Cassandra (vérifie la cohérence)
    python scripts/generate_mouvements.py --movements 20000 --reset # génère + charge
    python scripts/generate_mouvements.py --init-redis              # + initialise Redis (demo)

Règles de cohérence (section 13.1) :
  - chaque ENTREE est suivie d'une SORTIE du même véhicule dans le même parking
    (sauf ~10 % de véhicules encore présents à la fin) ;
  - un véhicule n'est jamais dans deux parkings en même temps ;
  - le nombre de véhicules présents ne dépasse jamais la capacité
    (une place n'est jamais occupée par deux véhicules) ;
  - les montants des SORTIES utilisent app.tarification.calculer_montant.

Tous les horodatages sont en UTC (datetime naïfs interprétés comme UTC).
"""
import argparse
import heapq
import json
import os
import random
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.tarification import calculer_duree, calculer_montant  # noqa: E402

# ---------------------------------------------------------------------------
# IMPORTANT : ces parkings doivent être IDENTIQUES à ceux de seed_mongo.py
# (mêmes identifiants, mêmes capacités, mêmes tarifs).
# ---------------------------------------------------------------------------
PARKINGS = {
    "P1": {"nom": "Parking Centre-Ville", "nb_places": 120,
           "tarifs": {"tarif_heure": 8.0, "tarif_journalier": 60.0, "gratuit_minutes": 15}},
    "P2": {"nom": "Parking Gare", "nb_places": 50,
           "tarifs": {"tarif_heure": 6.0, "tarif_journalier": 45.0, "gratuit_minutes": 10}},
    "P3": {"nom": "Parking Marina", "nb_places": 80,
           "tarifs": {"tarif_heure": 10.0, "tarif_journalier": 80.0, "gratuit_minutes": 15}},
    "P4": {"nom": "Parking Mall", "nb_places": 200,
           "tarifs": {"tarif_heure": 7.0, "tarif_journalier": 50.0, "gratuit_minutes": 20}},
    "P5": {"nom": "Parking Aéroport", "nb_places": 300,
           "tarifs": {"tarif_heure": 12.0, "tarif_journalier": 90.0, "gratuit_minutes": 10}},
}

LETTRES_PLAQUE = "ABDEHJKTWY"
INF = datetime(9999, 1, 1)  # "jamais libéré" (véhicule encore présent)

# Poids des heures d'entrée (index = heure UTC)
POIDS_HEURES_SEMAINE = [0.2, 0.1, 0.1, 0.1, 0.2, 0.6, 1.5, 4, 6, 5, 3, 2.5,
                        3.5, 3.5, 2.5, 2, 2, 3, 3, 2, 1.2, 0.8, 0.5, 0.3]
POIDS_HEURES_WEEKEND = [0.2, 0.1, 0.1, 0.1, 0.1, 0.3, 0.6, 1, 2, 3, 4, 4,
                        4, 4, 4, 3.5, 3, 2.5, 2, 1.5, 1, 0.6, 0.4, 0.2]
FACTEUR_WEEKEND = 0.4  # activité plus faible le week-end


# ---------------------------------------------------------------------------
# Génération
# ---------------------------------------------------------------------------
def generer_plaques(rng, n):
    plaques = set()
    while len(plaques) < n:
        plaques.add(f"{rng.randint(1, 99999)}-{rng.choice(LETTRES_PLAQUE)}-{rng.randint(1, 89)}")
    return sorted(plaques)


def generer_abonnes(rng, plaques, fin, nb_abonnes=250, nb_expires=12):
    """Abonnés (mensuel / réduit), dont `nb_expires` déjà expirés. dict plaque -> abonné."""
    elus = rng.sample(plaques, nb_abonnes)
    abonnes = {}
    for i, plaque in enumerate(elus):
        if i < nb_expires:
            date_fin = (fin - timedelta(days=rng.randint(5, 60))).date()
        else:
            date_fin = (fin + timedelta(days=rng.randint(30, 300))).date()
        abonnes[plaque] = {
            "plaque": plaque,
            "nom": f"Abonne {i + 1}",
            "parking_id": rng.choice(list(PARKINGS)),
            "type_abonnement": rng.choice(["mensuel", "reduit"]),
            "date_fin": date_fin,
        }
    return abonnes


def duree_sejour_minutes(rng):
    """30 % < 1 h ; 40 % de 1 à 4 h ; 25 % de 4 à 10 h ; 5 % > 10 h (dont quelques > 24 h)."""
    r = rng.random()
    if r < 0.30:
        return rng.uniform(5, 60)
    if r < 0.70:
        return rng.uniform(60, 240)
    if r < 0.95:
        return rng.uniform(240, 600)
    if rng.random() < 0.3:
        return rng.uniform(24 * 60, 50 * 60)
    return rng.uniform(600, 24 * 60)


def generer_mouvements(rng, nb_mouvements, nb_jours, nb_vehicules, fin):
    """Retourne (events, abonnes). events = liste triée de tuples
    (parking_id, plaque, type, place, ts, montant)."""
    debut = fin - timedelta(days=nb_jours)
    plaques = generer_plaques(rng, nb_vehicules)
    abonnes = generer_abonnes(rng, plaques, fin)

    # Dates candidates d'entrée
    jours = [debut + timedelta(days=i) for i in range(nb_jours)]
    poids_jours = [FACTEUR_WEEKEND if j.weekday() >= 5 else 1.0 for j in jours]
    nb_sejours = int(nb_mouvements / 2 * 1.05)  # petite marge (entrées refusées si complet)
    candidats = []
    for _ in range(nb_sejours):
        jour = rng.choices(jours, weights=poids_jours)[0]
        poids_h = POIDS_HEURES_WEEKEND if jour.weekday() >= 5 else POIDS_HEURES_SEMAINE
        h = rng.choices(range(24), weights=poids_h)[0]
        candidats.append(jour + timedelta(hours=h, minutes=rng.randint(0, 59),
                                          seconds=rng.randint(0, 59)))
    candidats.sort()

    # État de simulation
    places = {}
    for pid, p in PARKINGS.items():
        tas = [(datetime.min, n) for n in range(1, p["nb_places"] + 1)]
        heapq.heapify(tas)
        places[pid] = tas
    libre_vehicule = {p: datetime.min for p in plaques}
    pids = list(PARKINGS)
    capacites = [PARKINGS[p]["nb_places"] for p in pids]

    cible_presents = int(0.10 * nb_vehicules)
    nb_presents = 0
    events = []

    for t in candidats:
        # Véhicule libre à cet instant
        plaque = None
        for _ in range(30):
            v = rng.choice(plaques)
            if libre_vehicule[v] < t:
                plaque = v
                break
        if plaque is None:
            continue

        # Parking : les abonnés viennent surtout dans leur parking
        ab = abonnes.get(plaque)
        if ab and rng.random() < 0.7:
            pid = ab["parking_id"]
        else:
            pid = rng.choices(pids, weights=capacites)[0]

        # Place libre ? sinon parking complet : entrée refusée
        tas = places[pid]
        if tas[0][0] >= t:
            continue
        _, place = heapq.heappop(tas)

        sortie = t + timedelta(seconds=int(duree_sejour_minutes(rng) * 60))
        reste_present = sortie > fin
        if (not reste_present and t >= fin - timedelta(days=3)
                and nb_presents < cible_presents and rng.random() < 0.8):
            reste_present = True

        events.append((pid, plaque, "ENTREE", place, t, None))
        if reste_present:
            nb_presents += 1
            heapq.heappush(tas, (INF, place))
            libre_vehicule[plaque] = INF
        else:
            duree = calculer_duree(t, sortie)
            abonne_valide = None
            if ab and ab["parking_id"] == pid and ab["date_fin"] >= sortie.date():
                abonne_valide = ab
            montant = calculer_montant(duree, PARKINGS[pid]["tarifs"], abonne_valide)
            events.append((pid, plaque, "SORTIE", place, sortie, montant))
            heapq.heappush(tas, (sortie, place))
            libre_vehicule[plaque] = sortie

    events.sort(key=lambda e: (e[4], 0 if e[2] == "SORTIE" else 1))
    return events, abonnes


# ---------------------------------------------------------------------------
# Vérification de cohérence
# ---------------------------------------------------------------------------
def verifier_coherence(events):
    dans_parking = {}   # plaque -> (pid, place)
    place_prise = {}    # (pid, place) -> plaque
    occupation = Counter()
    for pid, plaque, typ, place, ts, _ in events:
        if typ == "ENTREE":
            assert plaque not in dans_parking, f"{plaque} entre deux fois sans sortir ({ts})"
            assert (pid, place) not in place_prise, f"place {pid}:{place} déjà occupée ({ts})"
            dans_parking[plaque] = (pid, place)
            place_prise[(pid, place)] = plaque
            occupation[pid] += 1
            assert occupation[pid] <= PARKINGS[pid]["nb_places"], f"{pid} dépasse sa capacité"
        else:
            assert dans_parking.get(plaque) == (pid, place), f"SORTIE incohérente pour {plaque} ({ts})"
            del dans_parking[plaque]
            del place_prise[(pid, place)]
            occupation[pid] -= 1
    return dans_parking  # véhicules encore présents


# ---------------------------------------------------------------------------
# Chargement Cassandra / Redis
# ---------------------------------------------------------------------------
def charger(events, repo, concurrency=100):
    from cassandra.concurrent import execute_concurrent_with_args

    params_mvt = [(pid, ts.date(), ts, plaque, typ, place, montant)
                  for pid, plaque, typ, place, ts, montant in events]
    params_veh = [(plaque, ts, pid, typ, place, montant)
                  for pid, plaque, typ, place, ts, montant in events]
    execute_concurrent_with_args(repo.session, repo.ins_mvt, params_mvt,
                                 concurrency=concurrency, raise_on_first_error=True)
    execute_concurrent_with_args(repo.session, repo.ins_veh, params_veh,
                                 concurrency=concurrency, raise_on_first_error=True)


def initialiser_redis(repo):
    """Initialise Redis (parkings puis véhicules encore présents) — dépend de redis_repo (Marwa)."""
    from app import redis_repo  # à adapter si redis_repo est une classe
    for pid, p in PARKINGS.items():
        redis_repo.init_parking(pid, p["nb_places"])
    redis_repo.rebuild_depuis(repo.dernieres_entrees())


def exporter_abonnes(abonnes, chemin):
    """Export JSON des abonnés (à réutiliser dans seed_mongo.py pour rester cohérent)."""
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    data = [{**a, "date_fin": a["date_fin"].isoformat()} for a in abonnes.values()]
    with open(chemin, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def afficher_resume(events, presents, abonnes):
    par_parking = Counter(e[0] for e in events)
    entrees = Counter(e[0] for e in events if e[2] == "ENTREE")
    sorties = Counter(e[0] for e in events if e[2] == "SORTIE")
    print("\n=== Résumé ===")
    print(f"Mouvements : {len(events)}  (période {events[0][4]:%Y-%m-%d} -> {events[-1][4]:%Y-%m-%d} UTC)")
    print(f"Véhicules distincts : {len({e[1] for e in events})}   Abonnés : {len(abonnes)}")
    for pid in PARKINGS:
        print(f"  {pid} ({PARKINGS[pid]['nb_places']:>3} places) : {par_parking[pid]:>6} mouvements "
              f"({entrees[pid]} entrées / {sorties[pid]} sorties)")
    print(f"Véhicules encore présents à la fin : {len(presents)} "
          f"({100 * len(presents) / max(1, len({e[1] for e in events})):.1f} %)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--movements", type=int, default=20000, help="nombre de mouvements (≈, défaut 20000)")
    ap.add_argument("--days", type=int, default=60, help="jours d'historique (défaut 60)")
    ap.add_argument("--vehicles", type=int, default=2000, help="véhicules distincts (défaut 2000)")
    ap.add_argument("--seed", type=int, default=42, help="graine aléatoire (défaut 42, reproductible)")
    ap.add_argument("--reset", action="store_true", help="vide les 2 tables avant le chargement")
    ap.add_argument("--dry-run", action="store_true", help="génère et vérifie sans écrire dans Cassandra")
    ap.add_argument("--init-redis", action="store_true", help="initialise Redis après le chargement")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    fin = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)

    t0 = time.time()
    events, abonnes = generer_mouvements(rng, args.movements, args.days, args.vehicles, fin)
    presents = verifier_coherence(events)
    print(f"Génération + vérification de cohérence OK en {time.time() - t0:.1f} s")
    afficher_resume(events, presents, abonnes)

    exporter_abonnes(abonnes, os.path.join(ROOT, "data", "abonnes_generes.json"))
    print("Abonnés exportés dans data/abonnes_generes.json (à charger dans seed_mongo.py)")

    if args.dry_run:
        return

    from app.cassandra_repo import CassandraRepo
    repo = CassandraRepo()
    if args.reset:
        repo.session.execute("TRUNCATE mouvements")
        repo.session.execute("TRUNCATE mouvements_par_vehicule")
        print("Tables vidées.")

    t1 = time.time()
    charger(events, repo)
    duree = time.time() - t1
    print(f"\nChargement de {len(events)} mouvements (x2 tables) en {duree:.1f} s "
          f"({len(events) / duree:.0f} mouvements/s)")

    if args.init_redis:
        initialiser_redis(repo)
        print("Redis initialisé depuis les véhicules encore présents.")
    repo.fermer()


if __name__ == "__main__":
    main()