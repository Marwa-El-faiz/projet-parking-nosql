"""B6 : tableau de bord CLI temps reel. Lancer : python -m app.redis_dashboard"""
import sys
import time

from app import redis_repo


def barre(occupees, capacite, largeur=30):
    if capacite <= 0:
        return "[" + " " * largeur + "]"
    pleins = round(largeur * occupees / capacite)
    return "[" + "#" * pleins + "." * (largeur - pleins) + "]"


def rendu():
    lignes = ["=== PLACES LIBRES (Redis, temps reel) ===", ""]
    for pid, libres in redis_repo.get_tous_libres().items():
        cap = redis_repo.get_capacite(pid)
        occ = cap - libres
        taux = 100 * occ / cap if cap else 0
        statut = "COMPLET" if libres == 0 else ""
        lignes.append(f"{pid:<4} {libres:>4}/{cap:<4} libres  {barre(occ, cap)} {taux:5.1f}%  {statut}")
    lignes += ["", time.strftime("%H:%M:%S") + "   (Ctrl+C pour quitter)"]
    return "\n".join(lignes)


def main(intervalle=1.0):
    try:
        while True:
            sys.stdout.write("\033[H\033[J" + rendu() + "\n")
            sys.stdout.flush()
            time.sleep(intervalle)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
