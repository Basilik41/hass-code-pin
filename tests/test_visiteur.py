"""1.5.5 : « Code au clavier seulement » = visiteur UniFi Access. Console simulée (aucun réseau).

Comme la vraie console de Les Roches (diagnostic du 09/12/2026) : un compte créé par l'API refuse tout code ; une fiche
de visiteur l'accepte. Lancer : tests/lancer.sh.
"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import Context
from homeassistant.util import dt as dt_util

from custom_components.code_pin import unifi_access
from custom_components.code_pin.const import DOMAIN, LIEN_AUCUN, LIEN_CREER, LIEN_VISITEUR
from custom_components.code_pin.pin import hash_pin

from test_ha_comptes import CODE, PORTE, Console, _alertes, _capteur, _setup, _val  # noqa: F401

U = unifi_access.UnifiErreur
VCODE = "3719"


class ConsoleV(Console):
    def __init__(self) -> None:
        super().__init__()
        self.visiteurs: dict[str, dict] = {}
        self.vpins: dict[str, str] = {}
        self.nv = 0
        self.suppr_users: list[str] = []

    async def req(self, methode, chemin, json=None, params=None):  # noqa: A002
        parts = chemin.strip("/").split("/")
        if parts[0] == "users" and methode == "POST" and len(parts) == 1:
            r = await super().req(methode, chemin, json, params)
            self.refuse_pin.add(r["id"])      # comme la vraie console : compte créé par l'API = code refusé
            return r
        if parts[0] == "users" and len(parts) == 2 and methode == "DELETE":
            self.ecritures.append((methode, chemin))
            self.users.pop(parts[1], None)
            self.suppr_users.append(parts[1])
            return None
        if parts[0] != "visitors":
            return await super().req(methode, chemin, json, params)
        if methode != "GET":
            self.ecritures.append((methode, chemin))
        if len(parts) == 1 and methode == "POST":
            assert set(json) >= {"first_name", "last_name", "start_time", "end_time", "resources"}
            self.nv += 1
            vid = f"5a5a5a5a-0000-4000-8000-{self.nv:012d}"
            self.visiteurs[vid] = {"id": vid, **json, "status": "VISITING", "pin_code": {}}
            return {"id": vid}
        vid = parts[1]
        if vid not in self.visiteurs:
            raise U("CODE_NOT_EXISTS", "visitor not found", 404)
        if len(parts) == 2:
            if methode == "GET":
                v = dict(self.visiteurs[vid])
                v["pin_code"] = {"token": "x"} if vid in self.vpins else {}
                return v
            if methode == "PUT":
                self.visiteurs[vid].update(json)
                return None
            if methode == "DELETE":
                assert params == {"is_force": "true"}
                del self.visiteurs[vid]
                self.vpins.pop(vid, None)
                return None
        if parts[2] == "pin_codes" and methode == "PUT":
            pin = json["pin_code"]
            if pin in self.deja_pris or pin in self.pins.values() or pin in [p for k, p in self.vpins.items()
                                                                             if k != vid]:
                raise U("CODE_CREDS_PIN_ALREADY_EXIST", "PIN already exists.", 200)
            self.vpins[vid] = pin
            return None
        raise AssertionError(f"requête inattendue {methode} {chemin}")


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def console():
    c = ConsoleV()
    with patch.object(unifi_access, "ClientAccess", c):
        yield c


class Droits:
    """Module de rôles simulé : droit au clavier par utilisateur Home Assistant."""

    def __init__(self) -> None:
        self.par_user: dict[str, dict] = {}

    def droit_clavier(self, user_id, admin):
        return self.par_user.get(user_id, {"autorise": True})


async def _val_visiteur(hass, hass_admin_user, options=None):
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_comptes": {"val": LIEN_VISITEUR}, **(options or {})})
    m = await _val(hass, entry)
    m.codes["val"] = hash_pin(VCODE)
    return entry, m


async def test_code_seul_cree_un_visiteur_jamais_un_compte(hass, hass_admin_user, console):
    entry, m = await _val_visiteur(hass, hass_admin_user)
    alertes = _alertes(m)
    await m.clavier.reconcilier()
    assert not console.visiteurs and not console.crees            # rien avant que Val tape son code
    assert m.clavier.info("val")["etat"] == "a_faire"
    r = await m.clavier.poser("val", VCODE)
    assert r["etat"] == "actif"
    [(vid, v)] = console.visiteurs.items()
    assert console.vpins[vid] == VCODE and v["resources"] == [{"type": "door", "id": PORTE}]
    assert v["first_name"] == "Val" and "week_schedule" not in v
    assert v["start_time"] <= time.time() and v["end_time"] - time.time() > 360 * 86400   # un an
    assert not console.crees and not console.invitations          # jamais de compte, jamais d'e-mail
    assert not [x for x in alertes if "Val" in x]
    await m.clavier.reconcilier()
    await hass.async_block_till_done()
    ecr = len(console.ecritures)
    await m.clavier.reconcilier()
    assert len(console.ecritures) == ecr                           # tour suivant : rien de réécrit
    a = _capteur(hass).attributes
    pv = a["personnes"]["val"]
    assert pv["visiteur_unifi"] and pv["code_pose"] and pv["liaison"] == "code au clavier seulement"
    assert pv["vu_dans_unifi"]["type"] == "visiteur" and pv["vu_dans_unifi"]["code_pin"] is True
    assert pv["vu_dans_unifi"]["portes"] == 1
    assert not [x for x in a["a_relier"] if x["cle"] == "val"]
    txt = json.dumps(dict(a), ensure_ascii=False, default=str)
    assert VCODE not in txt and "cle-de-test" not in txt


async def test_passage_depuis_creer_un_compte_supprime_le_fantome(hass, hass_admin_user, console):
    """Le cas de Val : compte créé par Home Assistant, invitation et code refusés par la console."""
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_emails": "val=val@exemple.invalid",
                                                    "unifi_comptes": {"val": LIEN_CREER}})
    m = await _val(hass, entry)
    _alertes(m)
    console.invitation_erreur = True
    await m.clavier.reconcilier()
    uid = m.clavier.etat["val"]["uid"]
    m.codes["val"] = hash_pin(VCODE)
    assert (await m.clavier.poser("val", VCODE))["etat"] == "refuse"   # le blocage d'aujourd'hui
    await hass.services.async_call(DOMAIN, "relier_compte", {"personne": "val", "compte": LIEN_VISITEUR},
                                   blocking=True, context=Context(user_id=hass_admin_user.id))
    await hass.async_block_till_done()
    m = entry.runtime_data
    _alertes(m)
    await m.clavier.reconcilier()
    assert console.suppr_users == [uid] and uid not in console.users   # le fantôme est supprimé
    assert m.clavier.etat["val"].get("uid") is None
    assert m.clavier.rappel("val") == "retaper"
    assert (await m.clavier.poser("val", VCODE))["etat"] == "actif"
    assert len(console.visiteurs) == 1 and list(console.vpins.values()) == [VCODE]
    # un compte qui n'a PAS été créé par Home Assistant n'est jamais supprimé
    assert console.suppr_users == [uid]


async def test_compte_existant_jamais_supprime(hass, hass_admin_user, console):
    entry, julie = await _setup(hass, hass_admin_user, {"unifi_comptes": {"julie": LIEN_VISITEUR}})
    m = entry.runtime_data
    _alertes(m)
    await m.clavier.reconcilier()
    assert (await m.clavier.poser("julie", CODE))["etat"] == "actif"
    assert not console.suppr_users and len(console.visiteurs) == 1


async def test_depart_supprime_la_fiche(hass, hass_admin_user, console):
    entry, m = await _val_visiteur(hass, hass_admin_user)
    _alertes(m)
    await m.clavier.poser("val", VCODE)
    assert len(console.visiteurs) == 1
    # « Ne pas relier » (départ) : fiche supprimée, code inutilisable
    await hass.services.async_call(DOMAIN, "relier_compte", {"personne": "val", "compte": LIEN_AUCUN},
                                   blocking=True, context=Context(user_id=hass_admin_user.id))
    await hass.async_block_till_done()
    m = entry.runtime_data
    _alertes(m)
    await m.clavier.reconcilier()
    assert not console.visiteurs and not console.vpins
    assert m.clavier.info("val")["etat"] == "inactif"
    assert not m.clavier.etat["val"].get("vid")


async def test_date_de_fin_et_compte_desactive(hass, hass_admin_user, console):
    entry, m = await _val_visiteur(hass, hass_admin_user)
    _alertes(m)
    droits = Droits()
    hass.data["code_pin_droits"] = droits
    val_uid = m.person("val")["user_id"]
    fin = (dt_util.now().date() + timedelta(days=10)).isoformat()
    droits.par_user[val_uid] = {"autorise": True, "jusqu_au": fin}
    assert (await m.clavier.poser("val", VCODE))["etat"] == "actif"
    [v] = console.visiteurs.values()
    attendu = dt_util.start_of_local_day(date.fromisoformat(fin)) + timedelta(days=1)
    assert v["end_time"] == int(attendu.timestamp()) - 1           # fin du jour de la date de fin
    # date de fin repoussée : fiche mise à jour, sans retaper le code
    fin2 = (dt_util.now().date() + timedelta(days=40)).isoformat()
    droits.par_user[val_uid] = {"autorise": True, "jusqu_au": fin2}
    await m.clavier.reconcilier()
    [v] = console.visiteurs.values()
    assert v["end_time"] > int(attendu.timestamp()) and m.clavier.info("val")["etat"] == "actif"
    assert len(console.vpins) == 1
    # date passée : fiche supprimée
    droits.par_user[val_uid] = {"autorise": True, "jusqu_au": (dt_util.now().date() - timedelta(days=1)).isoformat()}
    await m.clavier.reconcilier()
    assert not console.visiteurs and m.clavier.info("val")["etat"] == "inactif"


async def test_horaires_transmis(hass, hass_admin_user, console):
    entry, m = await _val_visiteur(hass, hass_admin_user)
    _alertes(m)
    droits = Droits()
    hass.data["code_pin_droits"] = droits
    droits.par_user[m.person("val")["user_id"]] = {"autorise": True,
                                                   "plages": [{"jours": [0, 1], "debut": "08:00", "fin": "18:00"}]}
    assert (await m.clavier.poser("val", VCODE))["etat"] == "actif"
    [v] = console.visiteurs.values()
    assert v["week_schedule"]["monday"] and not v["week_schedule"]["sunday"]


async def test_prolongation_sans_date_de_fin(hass, hass_admin_user, console):
    entry, m = await _val_visiteur(hass, hass_admin_user)
    _alertes(m)
    await m.clavier.poser("val", VCODE)
    [vid] = console.visiteurs
    console.visiteurs[vid]["end_time"] = int(time.time()) + 10 * 86400   # bientôt expiré
    await m.clavier.reconcilier()
    assert console.visiteurs[vid]["end_time"] - time.time() > 360 * 86400
    assert m.clavier.info("val")["etat"] == "actif" and console.vpins[vid] == VCODE


async def test_fiche_supprimee_a_la_main(hass, hass_admin_user, console):
    entry, m = await _val_visiteur(hass, hass_admin_user)
    _alertes(m)
    await m.clavier.poser("val", VCODE)
    console.visiteurs.clear()
    console.vpins.clear()
    await m.clavier.reconcilier()
    assert not console.visiteurs                                    # jamais recréée sans le code
    i = m.clavier.info("val")
    assert i["etat"] == "a_faire" and m.clavier.rappel("val") == "retaper"
    assert (await m.clavier.poser("val", VCODE))["etat"] == "actif" and len(console.visiteurs) == 1


async def test_code_deja_pris_et_code_change(hass, hass_admin_user, console):
    entry, m = await _val_visiteur(hass, hass_admin_user)
    alertes = _alertes(m)
    console.deja_pris.add(VCODE)
    await m.clavier.reconcilier()
    assert (await m.clavier.poser("val", VCODE))["etat"] == "refuse"
    assert m.clavier.rappel("val") == "changer" and any("déjà utilisé" in x for x in alertes)
    # nouveau code : l'ancienne fiche est supprimée au tour (l'ancien code ne doit plus ouvrir), puis reposée
    m.codes["val"] = hash_pin("5820")
    await m.clavier.reconcilier()
    assert not console.vpins
    assert (await m.clavier.poser("val", "5820"))["etat"] == "actif"
    assert list(console.vpins.values()) == ["5820"]


async def test_personne_retiree_et_sortie_du_mode(hass, hass_admin_user, console):
    entry, m = await _val_visiteur(hass, hass_admin_user)
    _alertes(m)
    await m.clavier.poser("val", VCODE)
    # retour en « automatique » : la fiche de visiteur disparaît, le code est à retaper
    hass.config_entries.async_update_entry(entry, options={**entry.options, "unifi_comptes": {}})
    await hass.async_block_till_done()
    m = entry.runtime_data
    _alertes(m)
    await m.clavier.reconcilier()
    assert not console.visiteurs and not m.clavier.etat["val"].get("vid")


async def test_console_injoignable_rien_perdu(hass, hass_admin_user, console):
    entry, m = await _val_visiteur(hass, hass_admin_user)
    _alertes(m)
    await m.clavier.poser("val", VCODE)
    avant = console.req

    async def panne(*a, **k):
        raise U("INJOIGNABLE", "", 0, joignable=False)
    console.req = panne
    await m.clavier.reconcilier()
    console.req = avant
    assert m.clavier.etat["val"]["vid"] in console.visiteurs       # rien supprimé pendant la panne
    await m.clavier.reconcilier()
    assert m.clavier.info("val")["etat"] == "actif"


async def test_service_accepte_le_code_seul_sans_adresse(hass, hass_admin_user, console):
    entry, _ = await _setup(hass, hass_admin_user)
    await _val(hass, entry)
    r = await hass.services.async_call(DOMAIN, "relier_compte", {"personne": "val", "compte": LIEN_VISITEUR},
                                       blocking=True, context=Context(user_id=hass_admin_user.id),
                                       return_response=True)
    assert "code au clavier seulement" in r["compte"]
    await hass.async_block_till_done()
    assert entry.options["unifi_comptes"] == {"val": LIEN_VISITEUR}


async def test_longueur_du_code_imposee_par_la_console(hass, hass_admin_user, console):
    """Les Roches : la console n'accepte que 4 chiffres et répond « erreur système » aux autres (09/12/2026)."""
    entry, m = await _val_visiteur(hass, hass_admin_user)
    alertes = _alertes(m)
    await m.clavier.reconcilier()
    m.codes["val"] = hash_pin("594173")
    r = await m.clavier.poser("val", "594173")
    assert r["etat"] == "refuse" and "4 chiffres" in r["message"] and "594173" not in r["message"]
    assert not console.visiteurs and not console.vpins            # rien créé ni posé sur la console
    assert m.clavier.rappel("val") == "changer"                    # Val est invité à choisir un autre code
    assert not [x for x in alertes if "Val" in x]                  # pas une panne : pas d'alerte aux admins
    m.codes["val"] = hash_pin(VCODE)
    await m.clavier.reconcilier()
    assert (await m.clavier.poser("val", VCODE))["etat"] == "actif"
    # même règle pour un compte UniFi classique
    m.codes["richard"] = hash_pin("61530")
    r = await m.clavier.poser("richard", "61530")
    assert r["etat"] == "refuse" and "4 chiffres" in r["message"]


async def test_longueur_inconnue_on_ne_decide_rien(hass, hass_admin_user, console):
    entry, m = await _val_visiteur(hass, hass_admin_user)
    _alertes(m)
    avant = console.req

    async def sans_tirage(methode, chemin, json=None, params=None):  # noqa: A002
        if chemin == "/credentials/pin_codes":
            raise U("CODE_AUTH_FAILED", "no permission", 403)
        return await avant(methode, chemin, json, params)
    console.req = sans_tirage
    m.codes["val"] = hash_pin("594173")
    assert (await m.clavier.poser("val", "594173"))["etat"] == "actif"   # la console décide seule
