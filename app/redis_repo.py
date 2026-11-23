"""Module Redis (Personne B) : etat temps reel des places, compteurs atomiques, Pub/Sub.

Cles (section 5.2 du cahier des charges) :
  place:{pid}:{n}          Hash  etat=libre|occupee, plaque, heure_entree (timestamp UTC)
  libres:{pid}             String entier : nombre de places libres
  places_libres:{pid}      Set   numeros des places libres
  vehicule:{plaque}        String "pid:n" : place occupee par la plaque
  capacite:{pid}           String entier : nb_places (sert a la verification / reconstruction)
  alertes:parking_complet  Canal Pub/Sub
"""
import json
import os
import time
from datetime import datetime, timezone

import redis

CANAL_ALERTES = "alertes:parking_complet"


class ParkingComplet(Exception):
    pass


class VehiculeDejaPresent(Exception):
    pass


class VehiculeAbsent(Exception):
    pass


# --------------------------------------------------------------------------- client
_client = None


def get_client():
    global _client
    if _client is None:
        _client = redis.Redis(
            host=os.getenv("REDIS_HOST", "localhost"),
            port=int(os.getenv("REDIS_PORT", "6379")),
            db=int(os.getenv("REDIS_DB", "0")),
            decode_responses=True,
        )
    return _client


def set_client(client):
    """Permet aux tests d'injecter un client (autre base Redis)."""
    global _client
    _client = client


# --------------------------------------------------------------------------- scripts Lua
LUA_OCCUPER = """
-- KEYS[1]=libres:{pid} KEYS[2]=places_libres:{pid} KEYS[3]=vehicule:{plaque}
-- ARGV[1]=pid ARGV[2]=plaque ARGV[3]=timestamp
-- retourne {numero_place, libres_restantes} ou {-2,0} (deja present) / {-1,0} (complet)
if redis.call('EXISTS', KEYS[3]) == 1 then return {-2, 0} end
local libres = tonumber(redis.call('GET', KEYS[1]))
if (not libres) or libres <= 0 then return {-1, 0} end
local n = redis.call('SPOP', KEYS[2])
if not n then return {-1, 0} end
redis.call('HSET', 'place:'..ARGV[1]..':'..n, 'etat', 'occupee', 'plaque', ARGV[2], 'heure_entree', ARGV[3])
redis.call('SET', KEYS[3], ARGV[1]..':'..n)
local restant = redis.call('DECR', KEYS[1])
return {tonumber(n), restant}
"""

LUA_LIBERER = """
-- KEYS[1]=vehicule:{plaque}
-- retourne {pid, place, heure_entree} ou false si la plaque est absente
local v = redis.call('GET', KEYS[1])
if not v then return false end
local pid, n = string.match(v, '^(.*):(%d+)$')
local pk = 'place:'..pid..':'..n
local h = redis.call('HGET', pk, 'heure_entree')
redis.call('HSET', pk, 'etat', 'libre')
redis.call('HDEL', pk, 'plaque', 'heure_entree')
-- on n'incremente que si la place n'etait pas deja dans le set : le compteur ne depasse jamais nb_places
if redis.call('SADD', 'places_libres:'..pid, n) == 1 then redis.call('INCR', 'libres:'..pid) end
redis.call('DEL', KEYS[1])
return {pid, n, h or ''}
"""


def _to_ts(valeur):
    if valeur is None:
        return time.time()
    if isinstance(valeur, datetime):
        if valeur.tzinfo is None:
            valeur = valeur.replace(tzinfo=timezone.utc)
        return valeur.timestamp()
    return float(valeur)


# --------------------------------------------------------------------------- B2 : initialisation
def init_parking(parking_id, nb_places):
    """Cree (ou remet a zero) les places d'un parking : toutes libres. Idempotent."""
    r = get_client()
    pid = parking_id
    pipe = r.pipeline()
    for k in r.scan_iter(f"place:{pid}:*"):
        pipe.delete(k)
    for k in r.scan_iter("vehicule:*"):
        v = r.get(k)
        if v and v.startswith(f"{pid}:"):
            pipe.delete(k)
    pipe.delete(f"places_libres:{pid}")
    for n in range(1, nb_places + 1):
        pipe.hset(f"place:{pid}:{n}", mapping={"etat": "libre"})
    pipe.sadd(f"places_libres:{pid}", *range(1, nb_places + 1))
    pipe.set(f"libres:{pid}", nb_places)
    pipe.set(f"capacite:{pid}", nb_places)
    pipe.execute()


# --------------------------------------------------------------------------- B3 : entree
def occuper_place(parking_id, plaque, ts=None):
    """Attribue une place de facon atomique. Retourne le numero de place."""
    r = get_client()
    script = r.register_script(LUA_OCCUPER)
    code, restant = script(
        keys=[f"libres:{parking_id}", f"places_libres:{parking_id}", f"vehicule:{plaque}"],
        args=[parking_id, plaque, _to_ts(ts)],
    )
    code, restant = int(code), int(restant)
    if code == -2:
        raise VehiculeDejaPresent(plaque)
    if code == -1:
        raise ParkingComplet(parking_id)
    if restant == 0:
        publier_alerte(parking_id)
    return code


# --------------------------------------------------------------------------- B4 : sortie
def liberer_place(plaque):
    """Libere la place de la plaque. Retourne {parking_id, place, heure_entree}."""
    r = get_client()
    res = r.register_script(LUA_LIBERER)(keys=[f"vehicule:{plaque}"])
    if not res:
        raise VehiculeAbsent(plaque)
    pid, n, h = res
    return {"parking_id": pid, "place": int(n), "heure_entree": float(h) if h else None}


# --------------------------------------------------------------------------- B5 : lecture
def get_libres(parking_id):
    v = get_client().get(f"libres:{parking_id}")
    return int(v) if v is not None else 0


def get_tous_libres():
    r = get_client()
    return {k.split(":", 1)[1]: int(r.get(k) or 0) for k in sorted(r.scan_iter("libres:*"))}


def get_capacite(parking_id):
    v = get_client().get(f"capacite:{parking_id}")
    return int(v) if v is not None else 0


def get_etat_place(parking_id, numero):
    return get_client().hgetall(f"place:{parking_id}:{numero}")


def get_place_de(plaque):
    """Retourne (parking_id, numero) ou None."""
    v = get_client().get(f"vehicule:{plaque}")
    if not v:
        return None
    pid, n = v.rsplit(":", 1)
    return pid, int(n)


def get_heure_entree(plaque):
    loc = get_place_de(plaque)
    if loc is None:
        return None
    h = get_client().hget(f"place:{loc[0]}:{loc[1]}", "heure_entree")
    return float(h) if h else None


def verifier_coherence(parking_id):
    """SCARD(places_libres) == libres == capacite - nb de places occupees."""
    r = get_client()
    libres = get_libres(parking_id)
    scard = r.scard(f"places_libres:{parking_id}")
    return libres == scard and 0 <= libres <= get_capacite(parking_id)


# --------------------------------------------------------------------------- B7 : reconstruction
def rebuild_depuis(mouvements, capacites=None):
    """Reconstruit places, compteurs et index vehicule apres une panne.

    mouvements : iterable de dicts {plaque, parking_id, place, heure_entree} (dernieres ENTREE, fourni par C)
    capacites  : {parking_id: nb_places} (fourni par A depuis MongoDB). Necessaire apres FLUSHALL,
                 car capacite:{pid} a disparu avec le reste. (Extension du contrat 8.1 a valider en equipe.)
    """
    r = get_client()
    mouvements = list(mouvements)
    if capacites is None:
        capacites = {k.split(":", 1)[1]: int(r.get(k)) for k in r.scan_iter("capacite:*")}
    if not capacites:
        raise ValueError("capacites requises pour reconstruire (ex. {'P1': 120})")
    for pid, nb in capacites.items():
        init_parking(pid, nb)
    pipe = r.pipeline()
    for m in mouvements:
        pid, n, plaque = m["parking_id"], int(m["place"]), m["plaque"]
        pipe.srem(f"places_libres:{pid}", n)
        pipe.hset(f"place:{pid}:{n}", mapping={"etat": "occupee", "plaque": plaque,
                                               "heure_entree": _to_ts(m["heure_entree"])})
        pipe.set(f"vehicule:{plaque}", f"{pid}:{n}")
        pipe.decr(f"libres:{pid}")
    pipe.execute()


# --------------------------------------------------------------------------- B9 : Pub/Sub (bonus)
def publier_alerte(parking_id):
    msg = json.dumps({"parking_id": parking_id,
                      "horodatage": datetime.now(timezone.utc).isoformat()})
    return get_client().publish(CANAL_ALERTES, msg)
