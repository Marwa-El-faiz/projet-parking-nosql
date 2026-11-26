"""Tests unitaires de app/tarification.py (section 7.2 du cahier des charges)."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.tarification import calculer_duree, calculer_montant

# Parking P1 : 8 MAD/h, 60 MAD/jour, 15 min gratuites
P1 = {"tarif_heure": 8.0, "tarif_journalier": 60.0, "gratuit_minutes": 15}
MENSUEL = {"type_abonnement": "mensuel"}
REDUIT = {"type_abonnement": "reduit"}


# ----------------------------------------------------------------- montant
@pytest.mark.parametrize("duree_min, abonne, attendu", [
    (10, None, "0.00"),             # sous la franchise
    (50, None, "8.00"),             # 1 h entamée
    (2 * 60 + 10, None, "24.00"),   # 3 h entamées
    (9 * 60, None, "60.00"),        # 72 plafonné à 60
    (26 * 60, None, "76.00"),       # 1 jour (60) + 2 h (16)
    (2 * 60 + 10, MENSUEL, "0.00"),  # abonné mensuel : gratuit
    (2 * 60 + 10, REDUIT, "12.00"),  # abonné réduit : 50 %
])
def test_exemples_cahier_des_charges(duree_min, abonne, attendu):
    assert calculer_montant(duree_min, P1, abonne) == Decimal(attendu)


@pytest.mark.parametrize("duree_min, attendu", [
    (15, "0.00"),      # exactement la franchise : gratuit
    (16, "8.00"),      # juste au-dessus : 1 h entamée
    (60, "8.00"),      # 1 h pile
    (61, "16.00"),     # 2 h entamées
    (24 * 60, "60.00"),   # exactement 24 h
    (24 * 60 + 1, "68.00"),  # 1 jour + 1 h entamée
    (48 * 60, "120.00"),     # 2 jours pleins
])
def test_cas_limites(duree_min, attendu):
    assert calculer_montant(duree_min, P1, None) == Decimal(attendu)


def test_reduit_avec_plafond():
    assert calculer_montant(9 * 60, P1, REDUIT) == Decimal("30.00")      # 60 x 50 %
    assert calculer_montant(26 * 60, P1, REDUIT) == Decimal("38.00")     # 76 x 50 %


def test_resultat_est_un_decimal_a_deux_decimales():
    montant = calculer_montant(50, P1, None)
    assert isinstance(montant, Decimal)
    assert montant.as_tuple().exponent == -2


def test_tarifs_non_entiers():
    tarifs = {"tarif_heure": 7.5, "tarif_journalier": 50.0, "gratuit_minutes": 10}
    assert calculer_montant(130, tarifs, None) == Decimal("22.50")  # 3 h x 7.5


@pytest.mark.parametrize("duree", [0, -5])
def test_duree_invalide_pour_le_montant(duree):
    with pytest.raises(ValueError):
        calculer_montant(duree, P1, None)


# ------------------------------------------------------------------- durée
def test_duree_simple():
    t = datetime(2026, 11, 18, 8, 0, 0)
    assert calculer_duree(t, t + timedelta(minutes=50)) == 50


def test_duree_arrondie_a_la_minute_superieure():
    t = datetime(2026, 11, 18, 8, 0, 0)
    assert calculer_duree(t, t + timedelta(seconds=90)) == 2
    assert calculer_duree(t, t + timedelta(seconds=1)) == 1


def test_duree_sur_plusieurs_jours():
    t = datetime(2026, 11, 18, 22, 0, 0)
    assert calculer_duree(t, t + timedelta(hours=26)) == 26 * 60


def test_duree_sortie_avant_entree():
    t = datetime(2026, 11, 18, 8, 0, 0)
    with pytest.raises(ValueError):
        calculer_duree(t, t - timedelta(minutes=1))


def test_duree_nulle():
    t = datetime(2026, 11, 18, 8, 0, 0)
    with pytest.raises(ValueError):
        calculer_duree(t, t)


def test_duree_avec_fuseaux_horaires():
    """Un datetime avec fuseau et un datetime naïf UTC se comparent correctement."""
    entree = datetime(2026, 11, 18, 8, 0, 0)  # naïf = UTC
    sortie = datetime(2026, 11, 18, 11, 0, 0, tzinfo=timezone(timedelta(hours=1)))  # = 10:00 UTC
    assert calculer_duree(entree, sortie) == 120