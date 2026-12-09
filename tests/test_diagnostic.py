"""Diagnostic UniFi Access (1.5.4) : console simulée, aucun réseau. Lancer : tests/lancer.sh."""
from __future__ import annotations

import asyncio
import json

import pytest

from custom_components.code_pin.diagnostic import Diagnostic, _ecarts, _resume
from custom_components.code_pin.unifi_access import UnifiErreur

ESSAI = "aaaaaaaa-0000-4000-8000-000000000001"
REF = "bbbbbbbb-0000-4000-8000-000000000002"
AUTRE = "cccccccc-0000-4000-8000-000000000003"
SECRET_PIN = "73519246"
SECRETS = ("julie@exemple.invalid", "essai@exemple.invalid", "Melledegestjulie", SECRET_PIN, "Martin")


class Console:
    """Comptes créés par l'API : code refusé, sauf la variante A (noms seuls) ; la référence accepte tout."""

    def __init__(self, journal_ok: bool = True, suppression_ok: bool = False) -> None:
        self.users = {
            ESSAI: {"id": ESSAI, "first_name": "Claude", "last_name": "Essai", "user_email": "essai@exemple.invalid",
                    "employee_number": "ha-claude", "onboard_time": 1796000000, "status": "ACTIVE",
                    "email_status": "UNVERIFIED", "pin_code": None},
            REF: {"id": REF, "first_name": "Melledegestjulie", "last_name": "", "user_email": "julie@exemple.invalid",
                  "status": "ACTIVE", "email_status": "VERIFIED", "pin_code": {"token": "t" * 64},
                  "sso_uuid": "x" * 36, "onboard_time": 0},
            AUTRE: {"id": AUTRE, "first_name": "Essai", "last_name": "Martin", "status": "ACTIVE"},
        }
        self.pins: dict[str, str] = {REF: "1111"}
        self.ecrits: list[tuple[str, str]] = []
        self.journal_ok, self.suppression_ok = journal_ok, suppression_ok
        self.n = 0
        self.visiteurs: dict[str, dict] = {}
        self.visiteur_pin_ok = True

    async def req(self, methode, chemin, json=None, params=None):  # noqa: A002
        if methode != "GET":
            self.ecrits.append((methode, chemin))
        if chemin == "/credentials/pin_codes" and methode == "POST":
            return SECRET_PIN
        if chemin == "/users" and methode == "POST":
            self.n += 1
            uid = f"dddddddd-0000-4000-8000-00000000000{self.n}"
            self.users[uid] = {"id": uid, **json, "status": "ACTIVE", "variante": json["last_name"][-1]}
            return {"id": uid}
        if chemin == "/system/logs":
            if not self.journal_ok:
                raise UnifiErreur("CODE_OPERATION_FORBIDDEN", "no permission", 200)
            return {"hits": [{"@timestamp": "2026-12-09T10:00:00Z", "_source": {
                "actor": {"display_name": "Melledegestjulie", "id": REF}, "event": {"result": "ACCESS"}}}]}
        parts = chemin.strip("/").split("/")
        if parts[0] == "visitors":
            if methode == "GET" and len(parts) == 1:
                return [dict(v) for v in self.visiteurs.values()]
            if methode == "POST":
                assert json["resources"] == [] and json["end_time"] - json["start_time"] == 600
                vid = f"eeeeeeee-0000-4000-8000-00000000000{len(self.visiteurs) + 1}"
                self.visiteurs[vid] = {"id": vid, **json, "pin_code": None}
                return {"id": vid}
            vid = parts[1]
            if vid not in self.visiteurs:
                raise UnifiErreur("CODE_RESOURCE_NOT_FOUND", "not found", 404)
            if methode == "GET":
                return dict(self.visiteurs[vid])
            if methode == "DELETE":
                assert params == {"is_force": "true"}
                del self.visiteurs[vid]
                return None
            if not self.visiteur_pin_ok:
                raise UnifiErreur("CODE_SYSTEM_ERROR", "Server system error.", 200)
            self.visiteurs[vid]["pin_code"] = {"token": "t" * 64}
            return None
        uid = parts[1] if len(parts) > 1 else ""
        if uid not in self.users:
            raise UnifiErreur("CODE_RESOURCE_NOT_FOUND", "not found", 404)
        if len(parts) == 2:
            if methode == "GET":
                return dict(self.users[uid])
            if methode == "PUT":
                self.users[uid].update(json)
                return None
            if methode == "DELETE":
                if not self.suppression_ok:
                    raise UnifiErreur("CODE_OPERATION_FORBIDDEN", "not allowed", 200)
                del self.users[uid]
                return None
        if parts[2] == "pin_codes":
            if methode == "PUT":
                if uid != REF and self.users[uid].get("variante") != "A":
                    raise UnifiErreur("CODE_SYSTEM_ERROR", "Server system error.", 200)
                self.pins[uid] = json["pin_code"]
                return None
            self.pins.pop(uid, None)
            return None
        if parts[2] == "access_policies":
            return [] if uid != REF else [{"id": "p", "name": "Default"}]
        raise AssertionError(chemin)

    async def liste(self, chemin, params=None):
        return [dict(u) for u in self.users.values()]


class FauxClavier:
    def __init__(self, console: Console) -> None:
        self.client = console
        self.lieu = "Portail"
        self._lock = asyncio.Lock()
        self.etat = {"claude": {"uid": ESSAI, "cree": True, "pin_pose": False, "invite_echec": {"code": "X"}},
                     "julie": {"uid": REF, "cree": False, "pin_pose": True}}
        self.sauve = 0

    async def _sauver(self) -> None:
        self.sauve += 1


async def lancer(clavier, etape):
    return await Diagnostic(clavier).lancer(etape, "claude")


def sans_secret(res) -> None:
    texte = json.dumps(res, ensure_ascii=False)
    for s in SECRETS:
        assert s not in texte, s


def test_resume_ne_montre_rien_de_personnel():
    r = _resume("", {"first_name": "Martin", "user_email": "x@y.z", "status": "ACTIVE", "n": 3, "vide": "",
                     "l": [{"a": "b"}], "o": None, "v": True})
    assert r["first_name"] == "texte (6)" and r["user_email"] == "texte (5)" and r["status"] == "ACTIVE"
    assert r["n"] == "nombre" and r["vide"] == "vide" and r["o"] == "nul" and r["v"] is True
    assert r["l"] == {"liste": 1, "premier": {"a": "texte (1)"}}


def test_ecarts():
    e = _ecarts({"a": "vide", "c": 1}, {"a": "texte (3)", "b": "nul", "c": 1})
    assert any(x.startswith("a :") for x in e) and any(x.startswith("b : absent") for x in e) and len(e) == 2


async def test_comparer():
    c = FauxClavier(Console())
    res = await lancer(c, "comparer")
    sans_secret(res)
    assert res["reference"] == "julie"
    assert any(x.startswith("sso_uuid : absent du compte d'essai") for x in res["ecarts"])
    assert res["droits_essai"] == 0 and res["droits_reference"] == 1
    assert c.client.ecrits == []  # lecture seule


async def test_code_genere_refuse_puis_accepte_et_retire():
    con = Console()
    c = FauxClavier(con)
    res = await lancer(c, "code_genere")
    sans_secret(res)
    assert res["tirage"] == {"ok": True, "chiffres": 8}
    assert res["pose"]["code"] == "CODE_SYSTEM_ERROR" and "retrait" not in res
    assert ESSAI not in con.pins
    con.users[ESSAI]["variante"] = "A"  # la console l'accepte : le code doit être retiré aussitôt
    res = await lancer(c, "code_genere")
    assert res["pose"] == {"ok": True} and res["retrait"] == {"ok": True}
    assert ESSAI not in con.pins


async def test_variantes_puis_nettoyer():
    con = Console()
    c = FauxClavier(con)
    res = await lancer(c, "variantes")
    sans_secret(res)
    v = res["variantes"]
    assert v["A_noms_seuls"]["pose"] == {"ok": True} and v["A_noms_seuls"]["retrait"] == {"ok": True}
    assert v["B_avec_arrivee"]["pose"]["code"] == "CODE_SYSTEM_ERROR"
    assert v["C_comme_le_module"]["creation"] == {"ok": True}
    assert not any(con.pins.get(u) for u in con.users if u != REF)  # aucun code laissé sur un compte d'essai
    # aucun droit donné aux comptes d'essai
    assert not any("access_policies" in ch for _, ch in con.ecrits)
    # une seconde fois : refus (pas de comptes en double)
    assert "nettoyer" in (await lancer(c, "variantes"))["erreur"]
    res = await lancer(c, "nettoyer")
    comptes = res["comptes"]
    assert len(comptes) == 4  # 3 variantes + compte d'essai
    for r in comptes.values():
        assert r["desactivation"] == {"ok": True} and r["suppression"]["code"] == "CODE_OPERATION_FORBIDDEN"
    # jamais la référence ni un autre compte, même nommé « Essai »
    assert con.users[REF]["status"] == "ACTIVE" and con.users[AUTRE]["status"] == "ACTIVE"
    assert REF in con.pins
    assert c.etat["claude"]["uid"] is None and c.etat["julie"]["uid"] == REF and c.sauve == 1


async def test_nettoyer_avec_suppression_permise():
    con = Console(suppression_ok=True)
    c = FauxClavier(con)
    await lancer(c, "variantes")
    res = await lancer(c, "nettoyer")
    assert all(r["suppression"] == {"ok": True} for r in res["comptes"].values())
    assert set(con.users) == {REF, AUTRE}


async def test_journal():
    res = await lancer(FauxClavier(Console()), "journal")
    sans_secret(res)
    assert res["lisible"] is True and res["forme"]["_source"]["actor"]["display_name"] == "texte (16)"
    res = await lancer(FauxClavier(Console(journal_ok=False)), "journal")
    assert res["lisible"] is False and res["code"] == "CODE_OPERATION_FORBIDDEN"


async def test_injoignable_et_sans_compte():
    con = Console()

    async def panne(*a, **k):
        raise UnifiErreur("INJOIGNABLE", "", 0, joignable=False)
    con.req = panne
    assert "injoignable" in (await lancer(FauxClavier(con), "comparer"))["erreur"]
    c = FauxClavier(Console())
    c.etat["claude"] = {}
    assert "erreur" in (await lancer(c, "code_genere"))
    assert (await lancer(c, "nettoyer"))["comptes"] == {}


@pytest.mark.parametrize("etape", ["comparer", "code_genere", "variantes", "journal", "visiteur", "nettoyer"])
async def test_aucun_secret_nulle_part(etape, caplog):
    con = Console(suppression_ok=True)
    c = FauxClavier(con)
    con.users[ESSAI]["variante"] = "A"
    res = await lancer(c, etape)
    sans_secret(res)
    for s in SECRETS:
        assert s not in caplog.text


async def test_visiteur_accepte_puis_supprime():
    con = Console()
    res = await lancer(FauxClavier(con), "visiteur")
    sans_secret(res)
    assert res["creation"] == {"ok": True} and res["pose"] == {"ok": True} and res["code_relu"] is True
    assert res["suppression"] == {"ok": True} and con.visiteurs == {}


async def test_visiteur_refuse_puis_supprime_et_reste_nettoye():
    con = Console()
    con.visiteur_pin_ok = False
    con.visiteurs["vieux"] = {"id": "vieux", "first_name": "Essai", "last_name": "Diagnostic HA V"}
    con.visiteurs["autre"] = {"id": "autre", "first_name": "Essai", "last_name": "Martin"}
    res = await lancer(FauxClavier(con), "visiteur")
    assert res["anciens_supprimes"] == [{"ok": True}] and res["pose"]["code"] == "CODE_SYSTEM_ERROR"
    assert set(con.visiteurs) == {"autre"}  # jamais un autre visiteur
    con.visiteurs["reste"] = {"id": "reste", "first_name": "Essai", "last_name": "Diagnostic HA V"}
    res = await lancer(FauxClavier(con), "nettoyer")
    assert set(con.visiteurs) == {"autre"}
