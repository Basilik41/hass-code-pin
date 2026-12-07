"""Comptes UniFi à relier (1.5.0) : fonctions pures (python -m pytest tests/test_comptes.py)."""
import json
import sys
import types
from pathlib import Path

_pkg = types.ModuleType("code_pin")  # paquet sans son __init__ (pas de Home Assistant ici)
_pkg.__path__ = [str(Path(__file__).parents[1] / "custom_components" / "code_pin")]
sys.modules.setdefault("code_pin", _pkg)

from code_pin.clavier import (  # noqa: E402
    LIEN_AUCUN,
    LIEN_CREER,
    candidats,
    doublons,
    id_unifi_valide,
    libelle_compte,
    lire_liens,
    message_refus,
    nom_affiche,
    resume_compte,
    ressemble,
)

ID_J1 = "3f1c2b7a-0000-4000-8000-000000000001"
ID_J2 = "3f1c2b7a-0000-4000-8000-000000000002"
ID_R = "3f1c2b7a-0000-4000-8000-000000000003"
ID_X = "3f1c2b7a-0000-4000-8000-000000000004"

BRUT = [
    {"id": ID_J1, "first_name": "Julie", "last_name": "·", "full_name": "Julie ·", "employee_number": "ha-julie",
     "status": "ACTIVE", "user_email": "", "pin_code": None},
    {"id": ID_J2, "first_name": "Melledegestjulie", "last_name": "", "full_name": "Melledegestjulie",
     "status": "ACTIVE", "user_email": "julie@exemple.invalid", "pin_code": {"token": "secret-empreinte"}},
    {"id": ID_R, "full_name": "Richard Carlier", "status": "ACTIVE", "user_email": "r@exemple.invalid",
     "pin_code": {"token": "t"}},
    {"id": ID_X, "full_name": "Julien Ancien", "status": "DEACTIVATED", "user_email": ""},
]
COMPTES = [resume_compte(u) for u in BRUT]


def test_resume_sans_adresse_ni_code():
    txt = json.dumps(COMPTES, ensure_ascii=False)
    assert "@" not in txt and "secret-empreinte" not in txt
    j1, j2 = COMPTES[0], COMPTES[1]
    assert j1["nom"] == "Julie" and j1["adresse"] is False and j1["code"] is False
    assert j2["adresse"] is True and j2["code"] is True
    assert COMPTES[3]["statut"] == "DEACTIVATED"
    assert resume_compte({"id": "../users"}) is None and resume_compte("x") is None
    assert nom_affiche({"first_name": "A\nB", "last_name": "C"}) == "A B C"


def test_ressemble():
    assert ressemble("julie", "Julie", None, COMPTES[0])            # créé pour elle (« ha-julie »)
    assert ressemble("julie", "Julie", None, COMPTES[1])            # « julie » dans « Melledegestjulie »
    assert not ressemble("julie", "Julie", None, COMPTES[2])
    assert ressemble("richard", "Richard", "Richard Carlier", COMPTES[2])
    assert ressemble("elodie", "Élodie", None, resume_compte({"id": ID_X, "full_name": "ELODIE martin"}))
    assert not ressemble("val", "Val", None, resume_compte({"id": ID_X, "full_name": "Valentin"}))  # 3 lettres


def test_candidats():
    c = candidats("julie", "Julie", None, COMPTES, pris={ID_R}, actuel=ID_J1)
    assert [x["id"] for x in c] == [ID_J1, ID_J2]          # le compte actuel d'abord
    assert c[0]["actuel"] and c[0]["cree_par_ha"] and not c[1]["actuel"]
    assert all("@" not in json.dumps(x) for x in c)
    # compte pris par une autre personne : jamais proposé
    assert ID_J2 not in [x["id"] for x in candidats("julie", "Julie", None, COMPTES, pris={ID_J2})]
    # compte désactivé : jamais proposé
    assert candidats("julien", "Julien", None, COMPTES, pris=set()) == []


def test_doublons_et_liens():
    assert doublons({"julie": ID_J2, "val": ID_J2}) == [("julie", "val")]
    assert doublons({"julie": ID_J2}, {"richard": ID_R}) == []
    assert doublons({"julie": ID_R}, {"richard": ID_R}) == [("julie", "richard")]
    assert doublons({"a": LIEN_CREER, "b": LIEN_CREER, "c": LIEN_AUCUN, "d": LIEN_AUCUN}) == []
    assert lire_liens({"julie": ID_J2, "val": LIEN_AUCUN, "x": "../a", "Bad Key": ID_R, "z": 3}) == {
        "julie": ID_J2, "val": LIEN_AUCUN}
    assert lire_liens(None) == {} and lire_liens("julie=x") == {}
    assert id_unifi_valide(ID_J1) and not id_unifi_valide("a/b") and not id_unifi_valide("")


def test_libelle():
    assert libelle_compte(COMPTES[1]) == "Melledegestjulie — adresse : oui · code : oui · actif"
    assert libelle_compte(COMPTES[0]).endswith("créé par Home Assistant")
    assert "code : ?" in libelle_compte({**COMPTES[0], "code": None})


def test_messages_de_ha():
    m = message_refus("COMPTE_RELIE_ABSENT", "Le compte UniFi choisi pour « Julie » n'existe plus.")
    assert m.startswith("Le compte UniFi choisi")
