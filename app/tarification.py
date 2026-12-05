"""Calcul de la durée et du montant de stationnement (section 7 du cahier des charges).

Tous les horodatages sont en UTC.
"""
import math
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from app.errors import IncoherenceDuree

MINUTES_PAR_JOUR = 24 * 60


def _en_utc_naif(dt: datetime) -> datetime:
    """Ramène un datetime en UTC sans tzinfo (pour pouvoir les comparer)."""
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def calculer_duree(entree: datetime, sortie: datetime) -> int:
    """Durée en minutes, arrondie à la minute supérieure.

    Lève ValueError si la sortie est avant ou égale à l'entrée.
    """
    entree = _en_utc_naif(entree)
    sortie = _en_utc_naif(sortie)
    if sortie <= entree:
        raise IncoherenceDuree("Incohérence : la sortie doit être après l'entrée")
    secondes = (sortie - entree).total_seconds()
    return math.ceil(secondes / 60)


def calculer_montant(duree_min: int, tarifs: dict, abonne: dict | None = None) -> Decimal:
    """Montant à payer en MAD (Decimal, 2 décimales).

    tarifs : {"tarif_heure", "tarif_journalier", "gratuit_minutes"}
    abonne : {"type_abonnement": "mensuel" | "reduit", ...} ou None.
             On suppose que l'abonnement a déjà été vérifié valide
             (mongo_repo.get_abonne ne renvoie que les abonnés valides).
    """
    if duree_min <= 0:
        raise IncoherenceDuree("Durée négative ou nulle : aucun montant calculé")

    tarif_h = Decimal(str(tarifs["tarif_heure"]))
    tarif_j = Decimal(str(tarifs["tarif_journalier"]))
    gratuit = tarifs["gratuit_minutes"]
    type_abo = abonne.get("type_abonnement") if abonne else None

    # Abonné mensuel valide : gratuit
    if type_abo == "mensuel":
        return Decimal("0.00")

    # Franchise
    if duree_min <= gratuit:
        return Decimal("0.00")

    # Tranches complètes de 24 h + reste facturé à l'heure, plafonné
    jours = duree_min // MINUTES_PAR_JOUR
    reste_min = duree_min % MINUTES_PAR_JOUR
    heures_restantes = math.ceil(reste_min / 60)
    montant = jours * tarif_j + min(heures_restantes * tarif_h, tarif_j)

    # Abonné réduit : 50 %
    if type_abo == "reduit":
        montant = montant * Decimal("0.5")

    return montant.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)