# Redis : modèle de données, requêtes et justification (Personne B)

## Modèle des clés (B1)

| Clé | Type | Contenu |
|---|---|---|
| `place:{pid}:{n}` | Hash | `etat` (libre/occupee), `plaque`, `heure_entree` (timestamp UTC) |
| `libres:{pid}` | String | nombre de places libres |
| `places_libres:{pid}` | Set | numéros des places libres |
| `vehicule:{plaque}` | String | `pid:n` de la place occupée |
| `capacite:{pid}` | String | `nb_places` (ajout de B : vérification et reconstruction) |
| `alertes:parking_complet` | Pub/Sub | JSON `{parking_id, horodatage}` |

## Commandes redis-cli à montrer

```
GET libres:P1
SCARD places_libres:P1
HSET place:P1:12 etat occupee plaque 12345-A-6 heure_entree 1790000000
HGETALL place:P1:12
SPOP places_libres:P1
DECR libres:P1 / INCR libres:P1
GET vehicule:12345-A-6
SUBSCRIBE alertes:parking_complet
```

## Justification Redis (à adapter pour le rapport)

Redis est une base clé-valeur en mémoire : les lectures et écritures se font en microsecondes, ce qui convient à
l'affichage temps réel des places libres. Ses structures natives (Hash, Set, String) modélisent directement
l'état des places, et les compteurs `INCR`/`DECR` sont atomiques. Redis étant monothread, un script Lua s'exécute
sans interruption : deux véhicules ne peuvent pas recevoir la même place et le compteur ne devient jamais négatif.
Côté CAP, Redis est CP en pratique (mono-instance, ou Sentinel/Cluster avec réplication asynchrone : de petites
écritures peuvent être perdues lors d'un basculement). Limites : volatilité (compensée par AOF et par la
reconstruction depuis Cassandra) et capacité bornée par la RAM.

## Points à valider avec A et C

- `rebuild_depuis(mouvements, capacites=None)` : paramètre `capacites` ajouté (A le fournit depuis MongoDB), car après `FLUSHALL` la capacité n'existe plus dans Redis.
- Format des `mouvements` fournis par C : dicts `{plaque, parking_id, place, heure_entree}`.
- `get_etat_place`, `get_place_de` retournent un dict / un tuple `(pid, n)`.
