"""Comptes UniFi à relier (1.5.0) dans Home Assistant, console UniFi Access simulée (aucun réseau).

Lancer : tests/lancer.sh (pytest-homeassistant-custom-component).
"""
from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from homeassistant.components.person import async_create_person
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.code_pin import unifi_access
from custom_components.code_pin.const import DOMAIN, LIEN_AUCUN, LIEN_CREER
from custom_components.code_pin.pin import hash_pin

ID_J1 = "3f1c2b7a-0000-4000-8000-0000000000a1"   # « Julie · » créé par le module (refuse les codes)
ID_J2 = "3f1c2b7a-0000-4000-8000-0000000000a2"   # « Melledegestjulie » : vrai compte UI
ID_R = "3f1c2b7a-0000-4000-8000-0000000000b1"    # Richard Carlier
ID_D = "3f1c2b7a-0000-4000-8000-0000000000c1"    # compte désactivé
PORTE = "porte-0000-4000-8000-000000000001"
CODE = "4827"


class Console:
    """Console UniFi Access simulée : même interface que ClientAccess (req, liste, portes). Note chaque écriture."""

    def __init__(self) -> None:
        self.users = {
            ID_J1: {"id": ID_J1, "first_name": "Julie", "last_name": "·", "full_name": "Julie ·",
                    "employee_number": "ha-julie", "status": "ACTIVE", "user_email": ""},
            ID_J2: {"id": ID_J2, "first_name": "Melledegestjulie", "last_name": "", "full_name": "Melledegestjulie",
                    "status": "ACTIVE", "user_email": "j@exemple.invalid"},
            ID_R: {"id": ID_R, "first_name": "Richard", "last_name": "Carlier", "full_name": "Richard Carlier",
                   "status": "ACTIVE", "user_email": "r@exemple.invalid"},
            ID_D: {"id": ID_D, "full_name": "Julie Ancienne", "status": "DEACTIVATED", "user_email": ""},
        }
        self.pols: dict[str, dict] = {}
        self.sch: dict[str, dict] = {}
        self.user_pols: dict[str, list[str]] = {}
        self.pins: dict[str, str] = {}
        self.ecritures: list[tuple[str, str]] = []
        self.refuse_pin: set[str] = {ID_J1}
        self.deja_pris: set[str] = set()          # codes « déjà utilisés » (restés sur une fiche supprimée)
        self.crees: list[dict] = []
        self.invitations: list[dict] = []
        self.invitation_erreur = False            # 1.5.2 : la console refuse d'envoyer l'invitation
        self.essais_invitation = 0
        self.n = 0
        self.longueur = 4                         # 1.5.5 : longueur des codes réglée sur la console

    def __call__(self, *_a, **_k):
        return self

    async def portes(self):
        return [{"id": PORTE, "name": "Portail"}]

    async def liste(self, chemin, params=None):
        assert chemin == "/users"
        return [dict(u, pin_code={"token": "x"} if u["id"] in self.pins else None) for u in self.users.values()]

    async def req(self, methode, chemin, json=None, params=None):  # noqa: A002
        U = unifi_access.UnifiErreur
        if methode != "GET":
            self.ecritures.append((methode, chemin))
        parts = chemin.strip("/").split("/")
        if methode == "POST" and chemin == "/credentials/pin_codes":
            return self.longueur * "7"
        if methode == "GET" and chemin == "/access_policies":
            return [{"id": k, **v} for k, v in self.pols.items()]
        if methode == "GET" and chemin == "/access_policies/schedules":
            return [{"id": k, **v} for k, v in self.sch.items()]
        if methode == "GET" and chemin == "/users":
            return await self.liste("/users")
        if methode == "POST" and chemin == "/access_policies/schedules":
            self.n += 1
            self.sch[f"s{self.n}"] = dict(json)
            return {"id": f"s{self.n}"}
        if methode == "POST" and chemin == "/users":
            self.n += 1
            uid = f"3f1c2b7a-0000-4000-8000-{self.n:012d}"
            self.crees.append(dict(json))
            self.users[uid] = {"id": uid, "status": "ACTIVE", "full_name": f"{json['first_name']} {json['last_name']}",
                               **json}
            return {"id": uid}
        if methode == "POST" and chemin == "/users/identity/invitations":
            self.essais_invitation += 1
            if self.invitation_erreur:
                raise U("CODE_SYSTEM_ERROR", "Server system error.", 200, True, "POST /users/identity/invitations")
            self.invitations += list(json)
            return []
        if methode == "POST" and chemin == "/access_policies":
            self.n += 1
            self.pols[f"p{self.n}"] = dict(json)
            return {"id": f"p{self.n}"}
        if parts[0] == "users" and len(parts) >= 2:
            uid = parts[1]
            if uid not in self.users:
                raise U("CODE_NOT_EXISTS", "user not found", 404)
            if len(parts) == 2 and methode == "GET":
                return dict(self.users[uid], pin_code={"token": "x"} if uid in self.pins else None)
            if parts[2] == "access_policies":
                if methode == "GET":
                    return [{"id": p, "name": self.pols.get(p, {}).get("name", "Autre")}
                            for p in self.user_pols.get(uid, [])]
                self.user_pols[uid] = list(json["access_policy_ids"])
                return None
            if parts[2] == "pin_codes":
                if methode == "PUT":
                    if uid in self.refuse_pin:
                        raise U("CODE_SYSTEM_ERROR", "Server system error.", 200)
                    if json["pin_code"] in self.deja_pris:
                        raise U("CODE_CREDS_PIN_ALREADY_EXIST", "PIN already exists.", 200)
                    self.pins[uid] = json["pin_code"]
                    return None
                if methode == "DELETE":
                    self.pins.pop(uid, None)
                    return None
        raise AssertionError(f"requête inattendue {methode} {chemin}")


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def console():
    c = Console()
    with patch.object(unifi_access, "ClientAccess", c):
        yield c


async def _setup(hass: HomeAssistant, hass_admin_user, options: dict | None = None):
    await hass.config.async_set_time_zone("Europe/Paris")
    assert await async_setup_component(hass, "person", {})
    julie = await hass.auth.async_create_user("Julie", group_ids=["system-users"])
    richard = hass_admin_user
    await async_create_person(hass, "Julie", user_id=julie.id)
    await async_create_person(hass, "Richard", user_id=richard.id)
    await hass.async_block_till_done()
    o = {"mode": "observation", "motif_tablette": "TabDomo", "notifier": "", "unifi_hote": "10.0.0.1",
         "unifi_cle": "cle-de-test", "unifi_portes": [PORTE], "unifi_alias": "richard=Richard Carlier",
         **(options or {})}
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=o)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    m = entry.runtime_data
    m.codes["julie"] = hash_pin(CODE)
    m.codes["richard"] = hash_pin("6153")
    return entry, julie


def _alertes(m):
    out: list[str] = []

    async def _a(msg):
        out.append(msg)
    m._alert = _a  # noqa: SLF001
    return out


def _capteur(hass):
    return hass.states.get("sensor.codes_d_acces_clavier_portail")


async def test_a_relier_et_alerte_une_fois(hass, hass_admin_user, console):
    entry, _ = await _setup(hass, hass_admin_user)
    m = entry.runtime_data
    alertes = _alertes(m)
    assert (await m.clavier.poser("richard", "6153"))["etat"] == "actif"
    r = await m.clavier.poser("julie", CODE)              # « Julie · » refuse le code
    assert r["etat"] == "refuse"
    await m.clavier.reconcilier()
    await hass.async_block_till_done()
    a = _capteur(hass).attributes
    txt = json.dumps(dict(a), ensure_ascii=False, default=str)
    assert "@" not in txt and CODE not in txt and "cle-de-test" not in txt
    [j] = a["a_relier"]
    assert j["cle"] == "julie" and [c["id"] for c in j["candidats"]] == [ID_J1, ID_J2]
    assert j["candidats"][0]["actuel"] and not j["candidats"][1]["actuel"]
    assert ID_D not in txt and ID_R not in json.dumps(a["a_relier"])  # désactivé, et compte de Richard
    nb = [x for x in alertes if x.startswith("🔗")]
    assert len(nb) == 1 and "Melledegestjulie" in nb[0] and "Julie" in nb[0]
    await m.clavier.reconcilier()
    await m.clavier.reconcilier()
    assert len([x for x in alertes if x.startswith("🔗")]) == 1          # une seule fois
    # gardé après rechargement (redémarrage)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    m = entry.runtime_data
    alertes = _alertes(m)
    await m.clavier.reconcilier()
    assert not [x for x in alertes if x.startswith("🔗")]
    # remise « à faire » par le redémarrage : Julie reste à relier
    assert m.clavier.info("julie")["etat"] == "a_faire"
    assert [x["cle"] for x in _capteur(hass).attributes["a_relier"]] == ["julie"]


async def test_relier_par_le_service(hass, hass_admin_user, hass_read_only_user, console):
    entry, julie = await _setup(hass, hass_admin_user)
    m = entry.runtime_data
    _alertes(m)
    await m.clavier.poser("richard", "6153")
    await m.clavier.poser("julie", CODE)
    await m.clavier.reconcilier()
    ecr = len(console.ecritures)
    # pas administrateur : refus
    from homeassistant.core import Context
    with pytest.raises(Unauthorized):
        await hass.services.async_call(DOMAIN, "relier_compte", {"personne": "julie", "compte": ID_J2},
                                       blocking=True, context=Context(user_id=hass_read_only_user.id))
    with pytest.raises(Unauthorized):
        await hass.services.async_call(DOMAIN, "relier_compte", {"personne": "julie", "compte": ID_J2},
                                       blocking=True)
    admin = Context(user_id=hass_admin_user.id)
    for compte, motif in ((ID_R, "Richard"), (ID_D, "désactivé"), ("3f1c2b7a-ffff", "n'existe pas"),
                          ("../x", "invalide")):
        with pytest.raises(ServiceValidationError, match=motif):
            await hass.services.async_call(DOMAIN, "relier_compte", {"personne": "julie", "compte": compte},
                                           blocking=True, context=admin)
    with pytest.raises(ServiceValidationError, match="inconnue"):
        await hass.services.async_call(DOMAIN, "relier_compte", {"personne": "inconnu", "compte": ID_J2},
                                       blocking=True, context=admin)
    assert len(console.ecritures) == ecr                       # vérifier n'écrit rien sur la console
    await hass.services.async_call(DOMAIN, "relier_compte", {"personne": "julie", "compte": ID_J2},
                                   blocking=True, context=admin)
    await hass.async_block_till_done()
    assert entry.options["unifi_comptes"] == {"julie": ID_J2}
    m = entry.runtime_data                                     # rechargé
    assert m.clavier.liens == {"julie": ID_J2}
    assert "relié" in m.journal[-1]["detail"]
    await m.clavier.reconcilier()
    i = m.clavier.info("julie")
    assert i["etat"] == "a_faire" and "changé" in i["message"]
    assert m.clavier.etat["julie"]["uid"] is None
    assert m.clavier.rappel("julie") == "retaper"              # invitation à retaper son code
    assert not _capteur(hass).attributes["a_relier"]
    r = await m.clavier.poser("julie", CODE)
    assert r["etat"] == "actif" and console.pins[ID_J2] == CODE and m.clavier.etat["julie"]["uid"] == ID_J2
    assert ID_J1 not in console.pins
    # le compte de Julie n'est plus proposable pour une autre personne
    with pytest.raises(ServiceValidationError, match="Julie"):
        await hass.services.async_call(DOMAIN, "relier_compte", {"personne": "richard", "compte": ID_J2},
                                       blocking=True, context=admin)


async def test_changement_retire_l_ancien_code(hass, hass_admin_user, console):
    entry, _ = await _setup(hass, hass_admin_user)
    m = entry.runtime_data
    _alertes(m)
    console.refuse_pin.clear()
    assert (await m.clavier.poser("julie", CODE))["etat"] == "actif"
    assert m.clavier.etat["julie"]["uid"] == ID_J1 and console.pins[ID_J1] == CODE
    assert console.user_pols[ID_J1]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "unifi_comptes": {"julie": ID_J2}})
    await hass.async_block_till_done()
    m = entry.runtime_data
    await m.clavier.reconcilier()
    assert ID_J1 not in console.pins and console.user_pols[ID_J1] == []      # ancien compte nettoyé
    assert ("DELETE", f"/users/{ID_J1}/pin_codes") in console.ecritures
    assert m.clavier.info("julie")["etat"] == "a_faire"
    assert ID_J2 not in console.pins                                         # rien posé sans le code


async def test_nettoyage_echoue_rien_sur_le_nouveau(hass, hass_admin_user, console):
    entry, _ = await _setup(hass, hass_admin_user)
    m = entry.runtime_data
    _alertes(m)
    console.refuse_pin.clear()
    await m.clavier.poser("julie", CODE)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "unifi_comptes": {"julie": ID_J2}})
    await hass.async_block_till_done()
    m = entry.runtime_data
    vrai = console.req

    async def panne(methode, chemin, json=None, params=None):  # noqa: A002
        if methode == "DELETE":
            raise unifi_access.UnifiErreur("HTTP_500", "", 500, joignable=False)
        return await vrai(methode, chemin, json, params)
    console.req = panne
    r = await m.clavier.poser("julie", CODE)
    assert r["etat"] != "actif" and ID_J2 not in console.pins and console.pins.get(ID_J1) == CODE
    assert m.clavier.etat["julie"]["uid"] == ID_J1          # retenté au prochain tour
    console.req = vrai
    await m.clavier.reconcilier()
    assert ID_J1 not in console.pins and m.clavier.etat["julie"]["uid"] is None


async def test_ne_pas_relier_et_creer(hass, hass_admin_user, console):
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_comptes": {"julie": LIEN_AUCUN}})
    m = entry.runtime_data
    _alertes(m)
    r = await m.clavier.poser("julie", CODE)
    assert r["etat"] == "inactif" and "Ne pas relier" in r["message"]
    await m.clavier.reconcilier()
    assert not [x for x in _capteur(hass).attributes["a_relier"] if x["cle"] == "julie"]
    assert not any(c[1].startswith(f"/users/{ID_J1}") or c[1].startswith(f"/users/{ID_J2}")
                   for c in console.ecritures)
    # « Créer un compte » : jamais relié par le nom ; « ha-julie » existe déjà → repris
    hass.config_entries.async_update_entry(entry, options={**entry.options, "unifi_comptes": {"julie": LIEN_CREER}})
    await hass.async_block_till_done()
    m = entry.runtime_data
    console.refuse_pin.clear()
    del console.users[ID_J1]
    r = await m.clavier.poser("julie", CODE)
    assert r["etat"] == "refuse" and "adresse e-mail" in r["message"]       # pas Melledegestjulie par le nom
    assert ID_J2 not in console.pins


async def test_sans_choix_comportement_inchange(hass, hass_admin_user, console):
    entry, _ = await _setup(hass, hass_admin_user)
    m = entry.runtime_data
    _alertes(m)
    assert (await m.clavier.poser("richard", "6153"))["etat"] == "actif"   # par « Noms dans UniFi »
    assert m.clavier.etat["richard"]["uid"] == ID_R
    assert _capteur(hass).attributes["personnes"]["richard"]["liaison"] == "automatique"


async def test_options_comptes(hass, hass_admin_user, console):
    entry, _ = await _setup(hass, hass_admin_user)
    m = entry.runtime_data
    _alertes(m)
    await m.clavier.poser("richard", "6153")
    ecr = len(console.ecritures)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    o = dict(entry.options)
    o.pop("unifi_cle")
    o.pop("unifi_portes")
    r = await hass.config_entries.options.async_configure(r["flow_id"], o)
    assert r["step_id"] == "portes"
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"unifi_portes": [PORTE]})
    assert r["type"] == FlowResultType.FORM and r["step_id"] == "comptes"
    champs = {str(k): k for k in r["data_schema"].schema}
    assert set(champs) == {"Julie", "Richard"}
    # présélection : Richard (compte en service qui marche), Julie rien (jamais deviné)
    assert champs["Richard"].description == {"suggested_value": ID_R}
    assert champs["Julie"].description is None
    opts = r["data_schema"].schema[champs["Julie"]].config["options"]
    valeurs = [x["value"] for x in opts]
    assert valeurs[:2] == [LIEN_CREER, LIEN_AUCUN] and ID_D not in valeurs
    assert valeurs.index(ID_J2) < valeurs.index(ID_R)                       # comptes proches d'abord
    assert not any("@" in x["label"] for x in opts)
    # un même compte pour deux personnes : refus
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"Julie": ID_R, "Richard": ID_R})
    assert r["errors"] == {"base": "compte_pris"} and "Julie" in r["description_placeholders"]["conflit"]
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"Julie": ID_R})
    assert r["errors"] == {"base": "compte_pris"}                          # Richard s'en sert déjà
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"Julie": ID_J2, "Richard": ID_R})
    assert r["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["unifi_comptes"] == {"julie": ID_J2, "richard": ID_R}
    assert entry.options["unifi_cle"] == "cle-de-test"                      # clé gardée
    assert len(console.ecritures) == ecr                                    # réglages : lecture seule
    # nouveau passage : présélection = comptes choisis ; vider Julie = automatique
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], o)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"unifi_portes": [PORTE]})
    champs = {str(k): k for k in r["data_schema"].schema}
    assert champs["Julie"].description == {"suggested_value": ID_J2}
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"Richard": ID_R})
    await hass.async_block_till_done()
    assert entry.options["unifi_comptes"] == {"richard": ID_R}
    # clavier coupé : choix gardés
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {**o, "unifi_hote": ""})
    await hass.async_block_till_done()
    assert entry.options["unifi_comptes"] == {"richard": ID_R}


async def _val(hass, entry):
    """Val : pas de compte UniFi (supprimé), une fiche Personne et un compte Home Assistant."""
    val = await hass.auth.async_create_user("Val", group_ids=["system-users"])
    await async_create_person(hass, "Val", user_id=val.id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


async def test_creer_le_compte_de_val(hass, hass_admin_user, console):
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_emails": "val=val@exemple.invalid",
                                                    "unifi_comptes": {"val": LIEN_CREER}})
    m = await _val(hass, entry)
    alertes = _alertes(m)
    await m.clavier.reconcilier()
    await hass.async_block_till_done()
    [c] = console.crees
    assert c["employee_number"] == "ha-val" and c["first_name"] == "Val" and c["user_email"] == "val@exemple.invalid"
    assert isinstance(c["onboard_time"], int) and c["onboard_time"] > 0
    uid = m.clavier.etat["val"]["uid"]
    assert console.invitations == [{"user_id": uid, "email": "val@exemple.invalid"}]
    assert uid not in console.pins and not console.user_pols.get(uid)     # droits et code : à la frappe du code
    i = m.clavier.info("val")
    assert i["etat"] == "sans_code" and "invitation envoyée" in i["message"] and "en attente" in i["message"]
    a = _capteur(hass).attributes
    [x] = [x for x in a["a_relier"] if x["cle"] == "val"]
    assert x["creation"] and x["compte_cree"] and x["adresse_reglee"] and not x["candidats"]
    assert "@" not in json.dumps(dict(a), ensure_ascii=False, default=str)
    # tours suivants : rien de recréé ni de réinvité
    await m.clavier.reconcilier()
    await m.clavier.reconcilier()
    assert len(console.crees) == 1 and len(console.invitations) == 1
    assert not [x for x in alertes if x.startswith("🔗") and "Val" in x]
    # Val tape son code : règle « HA · » puis code
    m.codes["val"] = hash_pin("3719")
    r = await m.clavier.poser("val", "3719")
    assert r["etat"] == "actif" and console.pins[uid] == "3719"
    assert any(console.pols[p]["name"].startswith("HA · ") for p in console.user_pols[uid])
    assert len(console.crees) == 1
    await m.clavier.reconcilier()
    assert not [x for x in _capteur(hass).attributes["a_relier"] if x["cle"] == "val"]


async def test_creer_sans_adresse_rien_de_cree(hass, hass_admin_user, console):
    from homeassistant.core import Context
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_comptes": {"val": LIEN_CREER}})
    m = await _val(hass, entry)
    _alertes(m)
    await m.clavier.reconcilier()
    await m.clavier.reconcilier()
    await hass.async_block_till_done()
    assert not console.crees and not console.invitations
    assert not any(e[1] == "/users" for e in console.ecritures)
    i = m.clavier.info("val")
    assert i["etat"] == "refuse" and "adresse e-mail" in i["message"] and "réglages" in i["message"]
    [x] = [x for x in _capteur(hass).attributes["a_relier"] if x["cle"] == "val"]
    assert x["creation"] and not x["compte_cree"] and not x["adresse_reglee"]
    # le service refuse « créer » sans adresse, et l'accepte avec
    admin = Context(user_id=hass_admin_user.id)
    with pytest.raises(ServiceValidationError, match="adresse"):
        await hass.services.async_call(DOMAIN, "relier_compte", {"personne": "julie", "compte": LIEN_CREER},
                                       blocking=True, context=admin)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "unifi_emails": "val=val@exemple.invalid"})
    await hass.async_block_till_done()
    m = entry.runtime_data
    _alertes(m)
    await m.clavier.reconcilier()
    assert len(console.crees) == 1 and len(console.invitations) == 1      # adresse ajoutée : créé


async def test_creer_depuis_la_carte_admin(hass, hass_admin_user, console):
    from homeassistant.core import Context
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_emails": "val=val@exemple.invalid"})
    m = await _val(hass, entry)
    _alertes(m)
    await m.clavier.reconcilier()
    assert not console.crees                                                # rien sans le choix
    await hass.services.async_call(DOMAIN, "relier_compte", {"personne": "val", "compte": LIEN_CREER},
                                   blocking=True, context=Context(user_id=hass_admin_user.id))
    await hass.async_block_till_done()
    assert entry.options["unifi_comptes"] == {"val": LIEN_CREER}
    m = entry.runtime_data
    _alertes(m)
    await m.clavier.reconcilier()
    assert len(console.crees) == 1 and console.crees[0]["employee_number"] == "ha-val"


async def test_code_deja_utilise_alerte_admin(hass, hass_admin_user, console):
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_emails": "val=val@exemple.invalid",
                                                    "unifi_comptes": {"val": LIEN_CREER}})
    m = await _val(hass, entry)
    alertes = _alertes(m)
    await m.clavier.reconcilier()
    console.deja_pris.add("3719")
    m.codes["val"] = hash_pin("3719")
    r = await m.clavier.poser("val", "3719")
    await hass.async_block_till_done()
    assert r["etat"] == "refuse"
    await m.clavier.poser("val", "3719")
    await m.clavier.reconcilier()
    await hass.async_block_till_done()
    cles = [x for x in alertes if x.startswith("🔑")]
    assert len(cles) == 1 and "déjà utilisé" in cles[0] and "3719" not in cles[0]


async def test_options_creer_sans_adresse(hass, hass_admin_user, console):
    entry, _ = await _setup(hass, hass_admin_user)
    m = await _val(hass, entry)
    _alertes(m)
    o = dict(entry.options)
    o.pop("unifi_cle")
    o.pop("unifi_portes")
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], o)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"unifi_portes": [PORTE]})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"Val": LIEN_CREER})
    assert r["errors"] == {"Val": "email_manquant"} and "Val" in r["description_placeholders"]["sans_adresse"]
    assert not console.crees
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {**o, "unifi_emails": "val=val@exemple.invalid"})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"unifi_portes": [PORTE]})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"Val": LIEN_CREER})
    assert r["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["unifi_comptes"] == {"val": LIEN_CREER}


async def test_creer_compte_depuis_la_carte_avec_adresse(hass, hass_admin_user, hass_read_only_access_token,
                                                        hass_ws_client, console):
    """1.5.1 : adresse (et nom de famille) saisies sur la carte Admin, commande WebSocket (pas d'action : l'adresse
    ne passe dans aucun événement enregistré)."""
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_emails": "julie=j2@exemple.invalid"})
    m = await _val(hass, entry)
    _alertes(m)
    await m.clavier.reconcilier()
    evenements: list = []
    hass.bus.async_listen("*", lambda e: evenements.append(e))
    ecr = len(console.ecritures)
    ws = await hass_ws_client(hass)
    n = 0

    async def cmd(**kw):
        nonlocal n
        n += 1
        await ws.send_json({"id": n, "type": "code_pin/creer_compte", **kw})
        return await ws.receive_json()

    for email, nom, motif in (("pas-une-adresse", "", "email"), ("val@exemple", "", "email"),
                              ("val @exemple.invalid", "", "email"), ("val@exemple.invalid", "D<script>", "nom"),
                              ("val@exemple.invalid", "", "nom_requis"), ("val@exemple.invalid", "  ", "nom_requis"),
                              ("j2@exemple.invalid", "Dupont", "email_pris"), ("r@exemple.invalid", "Dupont", "email_pris")):
        r = await cmd(personne="val", email=email, nom=nom)
        assert r["success"] and r["result"]["ok"] is False and r["result"]["erreur"] == motif, (email, r)
    r = await cmd(personne="val", email="val@exemple.invalid")
    assert "nom de famille" in r["result"]["message"] and "Val" in r["result"]["message"]
    r = await cmd(personne="val", email="r@exemple.invalid", nom="Dupont")
    assert "Richard Carlier" in r["result"]["message"] and "@" not in r["result"]["message"]
    r = await cmd(personne="inconnu", email="val@exemple.invalid")
    assert r["result"]["erreur"] == "personne"
    assert "unifi_comptes" not in entry.options and "val=" not in entry.options.get("unifi_emails", "")
    assert len(console.ecritures) == ecr                                     # refus : rien écrit sur la console
    # pas administrateur : refus
    ws2 = await hass_ws_client(hass, hass_read_only_access_token)
    await ws2.send_json({"id": 1, "type": "code_pin/creer_compte", "personne": "val", "email": "val@exemple.invalid"})
    r2 = await ws2.receive_json()
    assert not r2["success"] and r2["error"]["code"] == "unauthorized"
    # la bonne adresse
    r = await cmd(personne="val", email=" val@exemple.invalid ", nom="Dupont-Martin")
    assert r["result"] == {"ok": True, "personne": "val"}
    await hass.async_block_till_done()
    o = entry.options
    assert o["unifi_cle"] == "cle-de-test"                                   # clé laissée telle quelle
    assert o["unifi_comptes"] == {"val": LIEN_CREER}
    assert o["unifi_emails"].splitlines() == ["julie=j2@exemple.invalid", "val=val@exemple.invalid"]
    assert "val=Val Dupont-Martin" in o["unifi_alias"] and "richard=Richard Carlier" in o["unifi_alias"]
    m = entry.runtime_data
    _alertes(m)
    await m.clavier.reconcilier()
    await hass.async_block_till_done()
    [c] = console.crees
    assert (c["first_name"], c["last_name"], c["employee_number"]) == ("Val", "Dupont-Martin", "ha-val")
    assert c["user_email"] == "val@exemple.invalid" and len(console.invitations) == 1
    # l'adresse n'apparaît dans aucun événement, attribut ni journal
    assert not any("val@exemple" in json.dumps(e.data, default=str) for e in evenements)
    assert "val@exemple" not in json.dumps(dict(_capteur(hass).attributes), ensure_ascii=False, default=str)
    assert "val@exemple" not in json.dumps(m.journal, ensure_ascii=False)
    assert any("adresse réglée" in j["detail"] for j in m.journal)
    [x] = [x for x in _capteur(hass).attributes["a_relier"] if x["cle"] == "val"]
    assert x["creation"] and x["compte_cree"] and x["adresse_reglee"]
    # adresse déjà réglée pour une autre personne (Richard Carlier : nom de famille connu, pas exigé)
    r = await cmd(personne="richard", email="VAL@exemple.invalid")
    assert r["result"]["erreur"] in ("email_pris", "deja")


async def test_regler_paire_et_nom_famille():
    from custom_components.code_pin.clavier import nom_famille, regler_paire
    t = "julie=a@b.fr\nperson.val=old@b.fr, richard=c@d.fr"
    assert regler_paire(t, {"val"}, "val", "n@b.fr").splitlines() == ["julie=a@b.fr", "richard=c@d.fr", "val=n@b.fr"]
    assert regler_paire("", {"val"}, "val", "x@y.fr") == "val=x@y.fr"
    assert nom_famille("  Dupont ") == "Dupont" and nom_famille("") == "" and nom_famille("Le Gall-d’Arc") == "Le Gall-d’Arc"
    for mauvais in ("D<script>", "a=b", "Dupont,x", "12", "x" * 41, "Du\npont;"):
        assert nom_famille(mauvais) is None, mauvais


async def test_invitation_refusee_n_empeche_pas_le_code(hass, hass_admin_user, console):
    """1.5.2 : la console refuse l'invitation (CODE_SYSTEM_ERROR, cas réel de Val le 08/12) : le code est quand même
    posé, l'invitation est notée « à renvoyer », une seule alerte avec le chemin dans la console, pas de nouvel essai
    avant 6 h, et plus rien une fois l'adresse vérifiée dans UniFi."""
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_emails": "val=val@exemple.invalid",
                                                    "unifi_comptes": {"val": LIEN_CREER}})
    m = await _val(hass, entry)
    alertes = _alertes(m)
    console.invitation_erreur = True
    await m.clavier.reconcilier()
    await hass.async_block_till_done()
    [c] = console.crees
    uid = m.clavier.etat["val"]["uid"]
    assert console.essais_invitation == 1 and not console.invitations
    i = m.clavier.info("val")
    assert i["etat"] != "refuse" and "n'a pas envoyé l'invitation" in i["message"]
    inv = [x for x in alertes if x.startswith("✉️")]
    assert len(inv) == 1 and "Renvoyer l'invitation" in inv[0] and "Val" in inv[0] and "@" not in inv[0]
    d = _capteur(hass).attributes["personnes"]["val"]["invitation_a_renvoyer"]
    assert d and d["code"] == "CODE_SYSTEM_ERROR" and d["depuis"]
    assert "@" not in json.dumps(dict(_capteur(hass).attributes), ensure_ascii=False, default=str)
    # tours suivants : pas de nouvel essai avant 6 h, pas de nouvelle alerte
    await m.clavier.reconcilier()
    await m.clavier.reconcilier()
    assert console.essais_invitation == 1 and len([x for x in alertes if x.startswith("✉️")]) == 1
    # Val tape son code : posé malgré l'invitation refusée
    m.codes["val"] = hash_pin("3719")
    r = await m.clavier.poser("val", "3719")
    assert r["etat"] == "actif" and console.pins[uid] == "3719"
    assert any(console.pols[p]["name"].startswith("HA · ") for p in console.user_pols[uid])
    # si la console refuse aussi le code : le message dit de renvoyer l'invitation (pas l'anglais de la console)
    del console.pins[uid]
    console.refuse_pin.add(uid)
    m.codes["val"] = hash_pin("5281")
    r = await m.clavier.poser("val", "5281")
    assert r["etat"] == "refuse" and "invitation UniFi est à renvoyer" in r["message"]
    assert "Server system error" not in r["message"]
    dr = _capteur(hass).attributes["personnes"]["val"]["dernier_refus"]
    assert dr["code"] == "CODE_SYSTEM_ERROR" and dr["pose_du_code"] is True       # détail gardé pour l'Admin
    # 6 h plus tard : nouvel essai (toujours refusé), pas de nouvelle alerte
    m.clavier.etat["val"]["invite_echec"]["t"] -= unifi_access.INVITE_RELANCE + 1
    console.refuse_pin.discard(uid)
    m.codes["val"] = hash_pin("6392")
    r = await m.clavier.poser("val", "6392")
    assert console.essais_invitation == 2 and r["etat"] == "actif"
    assert len([x for x in alertes if x.startswith("✉️")]) == 1
    # invitation renvoyée et acceptée à la main : adresse vérifiée → « à renvoyer » retiré, plus aucun envoi
    console.users[uid]["email_status"] = "VERIFIED"
    await m.clavier.reconcilier()
    await hass.async_block_till_done()
    assert _capteur(hass).attributes["personnes"]["val"]["invitation_a_renvoyer"] is None
    m.clavier.etat["val"].pop("invite", None)
    m.codes["val"] = hash_pin("7403")
    await m.clavier.poser("val", "7403")
    assert console.essais_invitation == 2


async def test_message_refus_interne_en_clair():
    from custom_components.code_pin.clavier import message_refus
    m = message_refus("CODE_SYSTEM_ERROR", "Server system error.")
    assert "Server" not in m and "administrateur" in m
    assert "PIN" not in message_refus("CODE_CREDS_PIN_ALREADY_EXIST", "PIN already exists.")
    assert message_refus("CODE_FORBIDDEN_X", "nope").startswith("Refusé par UniFi (CODE_FORBIDDEN_X")


async def test_detail_refus_sans_adresse():
    from custom_components.code_pin.clavier import detail_refus
    d = detail_refus("Invitation failed for val@exemple.invalid (code 123456)")
    assert "@" not in d and "[adresse]" in d and "123456" not in d


async def test_invitation_relancee_sans_attendre_le_code(hass, hass_admin_user, console):
    """1.5.3 (cas réel de Val le 09/12) : invitation refusée à la création, Val n'a pas encore retapé son code. Les
    tours suivants la retentent toutes les 6 h sans attendre le code ; l'état le dit (« refusee » puis « envoyee »)."""
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_emails": "val=val@exemple.invalid",
                                                    "unifi_comptes": {"val": LIEN_CREER}})
    m = await _val(hass, entry)
    alertes = _alertes(m)
    console.invitation_erreur = True
    await m.clavier.reconcilier()
    await hass.async_block_till_done()
    pv = _capteur(hass).attributes["personnes"]["val"]
    assert pv["invitation_statut"] == "refusee" and pv["nom_dans_unifi"] and console.essais_invitation == 1
    await m.clavier.reconcilier()
    assert console.essais_invitation == 1                                     # pas avant 6 h
    console.invitation_erreur = False
    m.clavier.etat["val"]["invite_echec"]["t"] -= unifi_access.INVITE_RELANCE + 1
    await m.clavier.reconcilier()
    await hass.async_block_till_done()
    assert console.essais_invitation == 2 and len(console.invitations) == 1
    assert not m.codes.get("val")                                             # sans que Val ait tapé de code
    assert _capteur(hass).attributes["personnes"]["val"]["invitation_statut"] == "envoyee"
    await m.clavier.reconcilier()
    assert console.essais_invitation == 2                                     # partie : plus de nouvel essai
    assert len([x for x in alertes if x.startswith("✉️")]) == 1
    # acceptée : « acceptee »
    console.users[m.clavier.etat["val"]["uid"]]["email_status"] = "VERIFIED"
    await m.clavier.reconcilier()
    await hass.async_block_till_done()
    assert _capteur(hass).attributes["personnes"]["val"]["invitation_statut"] == "acceptee"


async def test_etat_d_avant_la_1_5_2_reinvite(hass, hass_admin_user, console):
    """Compte créé par une version qui ne notait pas le refus (cas réel de Val) : invitation renvoyée au premier tour."""
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_emails": "val=val@exemple.invalid",
                                                    "unifi_comptes": {"val": LIEN_CREER}})
    m = await _val(hass, entry)
    _alertes(m)
    console.invitation_erreur = True
    await m.clavier.reconcilier()
    e = m.clavier.etat["val"]
    e.pop("invite_echec")                                                      # état laissé par la 1.5.1
    e.pop("invite", None)
    console.invitation_erreur = False
    await m.clavier.reconcilier()
    assert console.essais_invitation == 2 and len(console.invitations) == 1


async def test_bouton_renvoyer_l_invitation(hass, hass_admin_user, hass_read_only_access_token, hass_ws_client,
                                           console):
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_emails": "val=val@exemple.invalid",
                                                    "unifi_comptes": {"val": LIEN_CREER}})
    m = await _val(hass, entry)
    alertes = _alertes(m)
    console.invitation_erreur = True
    await m.clavier.reconcilier()
    ws = await hass_ws_client(hass)
    n = 0

    async def cmd(personne):
        nonlocal n
        n += 1
        await ws.send_json({"id": n, "type": "code_pin/renvoyer_invitation", "personne": personne})
        return await ws.receive_json()

    # encore refusée : essayé tout de suite (pas de délai de 6 h), pas de nouvelle alerte, message en clair
    r = await cmd("val")
    assert r["result"]["ok"] and r["result"]["resultat"] == "refusee" and "CODE_SYSTEM_ERROR" in r["result"]["message"]
    assert console.essais_invitation == 2 and len([x for x in alertes if x.startswith("✉️")]) == 1
    console.invitation_erreur = False
    r = await cmd("val")
    assert r["result"]["resultat"] == "envoyee" and console.essais_invitation == 3 and len(console.invitations) == 1
    # renvoyer encore (mail perdu) : possible
    r = await cmd("val")
    assert r["result"]["resultat"] == "envoyee" and len(console.invitations) == 2
    assert "@" not in json.dumps(r, ensure_ascii=False)
    # compte qui n'est pas créé par Home Assistant, personne inconnue : rien
    for p in ("richard", "inconnu"):
        r = await cmd(p)
        assert r["result"]["resultat"] == "impossible", p
    assert len(console.invitations) == 2
    # adresse vérifiée : rien à renvoyer
    console.users[m.clavier.etat["val"]["uid"]]["email_status"] = "VERIFIED"
    r = await cmd("val")
    assert r["result"]["resultat"] == "verifiee" and len(console.invitations) == 2
    # pas administrateur : refus
    ws2 = await hass_ws_client(hass, hass_read_only_access_token)
    await ws2.send_json({"id": 1, "type": "code_pin/renvoyer_invitation", "personne": "val"})
    r2 = await ws2.receive_json()
    assert not r2["success"] and r2["error"]["code"] == "unauthorized"
    assert console.essais_invitation == 4


async def test_diagnostic_unifi(hass, hass_admin_user, hass_read_only_access_token, hass_ws_client, console):
    """1.5.4 : commande de diagnostic réservée aux administrateurs, lecture seule pour « comparer »."""
    entry, _ = await _setup(hass, hass_admin_user, {"unifi_emails": "val=val@exemple.invalid",
                                                    "unifi_comptes": {"val": LIEN_CREER}})
    m = await _val(hass, entry)
    await m.clavier.reconcilier()
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "code_pin/diagnostic_unifi", "etape": "comparer", "personne": "val"})
    r = await ws.receive_json()
    assert r["success"] and r["result"]["ok"] and r["result"]["etape"] == "comparer"
    texte = json.dumps(r, ensure_ascii=False)
    assert "@" not in texte and CODE not in texte
    await ws.send_json({"id": 2, "type": "code_pin/diagnostic_unifi", "etape": "autre"})
    assert not (await ws.receive_json())["success"]
    ws2 = await hass_ws_client(hass, hass_read_only_access_token)
    await ws2.send_json({"id": 1, "type": "code_pin/diagnostic_unifi", "etape": "comparer"})
    r2 = await ws2.receive_json()
    assert not r2["success"] and r2["error"]["code"] == "unauthorized"
