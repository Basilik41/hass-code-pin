"""API de la carte. Les refus métier (code faux, bloqué…) sont des résultats {ok: false}, pas des erreurs."""
from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from functools import wraps

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, PIN_MAX, PIN_MIN, VERSION, VISITOR_KEY
from .diagnostic import ETAPES, Diagnostic
from .manager import CodeError, CodePin
from .pin import has_code

_PIN = vol.All(cv.string, vol.Length(max=32))


def _mgr(hass: HomeAssistant) -> CodePin | None:
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        m = getattr(entry, "runtime_data", None)
        if isinstance(m, CodePin):
            return m
    return None


def _handler(admin: bool = False) -> Callable:
    def deco(fn: Callable[..., Awaitable[dict | None]]) -> Callable[..., Awaitable[None]]:
        @wraps(fn)
        async def wrapper(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict) -> None:
            if admin and not (conn.user and conn.user.is_admin):
                conn.send_error(msg["id"], websocket_api.ERR_UNAUTHORIZED, "Réservé aux administrateurs")
                return
            m = _mgr(hass)
            if m is None:
                conn.send_error(msg["id"], "not_loaded", "Module Codes d'accès non configuré")
                return
            try:
                res = await fn(hass, conn, msg, m)
            except CodeError as err:
                conn.send_result(msg["id"], {"ok": False, "erreur": err.code, "message": err.message, **err.extra})
                return
            conn.send_result(msg["id"], {"ok": True, **(res or {})})
        return wrapper
    return deco


@callback
def async_register(hass: HomeAssistant) -> None:
    for cmd in (ws_info, ws_executer, ws_definir, ws_effacer, ws_debloquer, ws_journal, ws_synchroniser,
                ws_clavier_activer, ws_clavier_etats, ws_creer_compte, ws_renvoyer_invitation,
                ws_diagnostic_unifi):
        websocket_api.async_register_command(hass, cmd)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/info",
    vol.Optional("entites", default=[]): vol.All([cv.entity_id], vol.Length(max=200)),
})
@websocket_api.async_response
@_handler()
async def ws_info(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict, m: CodePin) -> dict:
    who = m.identify(conn.user)
    admin = bool(conn.user and conn.user.is_admin)
    persons = [{"cle": p["key"], "nom": p["nom"], "photo": p["photo"], "entity_id": p["entity_id"],
                "a_un_code": has_code(m.codes.get(p["key"])), "bloque": int(m.locked_for(p["key"])),
                "moi": p["key"] == who.key, "compte": bool(p.get("compte"))} for p in m.persons()]
    res = {
        "version": VERSION, "mode": m.mode, "pin_min": PIN_MIN, "pin_max": PIN_MAX,
        "moi": {"type": who.kind, "cle": who.key, "nom": who.name, "appareil": who.device, "admin": admin,
                "a_un_code": has_code(m.codes.get(who.key or ""))},
        # sur une tablette, on ne montre que les personnes qui ont un code
        "personnes": [p for p in persons if (p["a_un_code"] and not p["compte"]) or who.kind != "tablette"] + (
            [{"cle": VISITOR_KEY, "nom": "Visiteur", "photo": None, "entity_id": None, "a_un_code": True,
              "bloque": int(m.locked_for(VISITOR_KEY)), "moi": False, "visiteur": True}]
            if who.kind == "tablette" and m.visitor_codes() else []),
        "entites": {e: m.describe(e) for e in msg["entites"]},
    }
    if who.kind == "personne" and who.key:
        c = claviers_de(m, who.key)
        if c is not None:
            res["moi"]["clavier"] = c
    if admin:
        res["synchro"] = m.sync_status
        res["protegees"] = sorted(m._protected)
    return res


def claviers_de(m: CodePin, key: str) -> dict | None:
    """État du clavier de ce site et de ceux des autres sites pour une personne (None : aucun clavier nulle part).
    « rappel » : fenêtre d'invitation, si un clavier (ici ou ailleurs) attend son code."""
    lieux = []
    local = None
    if m.clavier is not None:
        local = m.clavier.info(key)
        lieux.append({"lieu": local["lieu"], "etat": local["etat"], "ici": True})
    for c in m.claviers_pairs.values():
        if not c.get("lieu"):
            continue
        etat = "a_faire" if key in (c.get("a_poser") or []) else "actif" if key in (c.get("actifs") or []) else "autre"
        lieux.append({"lieu": c["lieu"], "etat": etat, "ici": False})
    if not lieux:
        return None
    out = dict(local) if local is not None else {
        "etat": "a_faire" if any(x["etat"] == "a_faire" for x in lieux)
        else "actif" if any(x["etat"] == "actif" for x in lieux) else "inactif",
        "libelle": "", "message": "", "autres_droits": False, "t": None, "lieu": None, "horaires": False}
    out["lieux"] = lieux
    rappel = m.clavier.rappel(key) if m.clavier is not None else None
    if rappel is None and m.pairs_a_poser(key):
        rappel = "retaper"
    # fenêtre d'invitation : jamais si le code est bloqué (il serait refusé de toute façon)
    out["rappel"] = None if m.locked_for(key) else rappel
    return out


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/executer",
    vol.Required("entity_id"): cv.entity_id,
    vol.Required("action"): vol.All(cv.string, vol.Length(max=32)),
    vol.Optional("personne"): vol.All(cv.string, vol.Length(max=64)),
    vol.Optional("code"): _PIN,
})
@websocket_api.async_response
@_handler()
async def ws_executer(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict, m: CodePin) -> dict:
    return await m.execute(conn.user, msg["entity_id"], msg["action"], msg.get("personne"), msg.get("code"))


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/definir",
    vol.Required("nouveau"): _PIN,
    vol.Optional("ancien"): _PIN,
    vol.Optional("personne"): vol.All(cv.string, vol.Length(max=64)),
    vol.Optional("code_admin"): _PIN,
})
@websocket_api.async_response
@_handler()
async def ws_definir(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict, m: CodePin) -> dict:
    return await m.set_code(conn.user, msg["nouveau"], msg.get("ancien"), msg.get("personne"), msg.get("code_admin"))


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/effacer",
    vol.Required("personne"): vol.All(cv.string, vol.Length(max=64)),
    vol.Required("code_admin"): _PIN,
})
@websocket_api.async_response
@_handler(admin=True)
async def ws_effacer(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict, m: CodePin) -> None:
    await m.reset_code(conn.user, msg["personne"], msg["code_admin"])


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/debloquer",
    vol.Required("personne"): vol.All(cv.string, vol.Length(max=64)),
    vol.Required("code_admin"): _PIN,
})
@websocket_api.async_response
@_handler(admin=True)
async def ws_debloquer(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict, m: CodePin) -> None:
    await m.unlock(conn.user, msg["personne"], msg["code_admin"])


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/journal",
    vol.Optional("jours", default=30): vol.All(vol.Coerce(int), vol.Range(min=1, max=366)),
    vol.Optional("limite", default=300): vol.All(vol.Coerce(int), vol.Range(min=1, max=3000)),
})
@websocket_api.async_response
@_handler(admin=True)
async def ws_journal(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict, m: CodePin) -> dict:
    since = time.time() - msg["jours"] * 86400
    rows = [e for e in m.journal if e["t"] >= since]
    return {"entrees": rows[-msg["limite"]:][::-1], "total": len(rows)}


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/synchroniser"})
@websocket_api.async_response
@_handler(admin=True)
async def ws_synchroniser(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict, m: CodePin) -> dict:
    await m.sync_all()
    if m.clavier is not None:
        await m.clavier.reconcilier()
    return {"synchro": m.sync_status}


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/clavier_activer",
    vol.Required("code"): _PIN,
})
@websocket_api.async_response
@_handler()
async def ws_clavier_activer(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict,
                             m: CodePin) -> dict:
    return await m.clavier_activer(conn.user, msg["code"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/clavier_etats"})
@websocket_api.async_response
@_handler()
async def ws_clavier_etats(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict, m: CodePin) -> dict:
    """État du clavier de chaque personne (administrateurs : tous ; sinon : soi seul)."""
    if m.clavier is None:
        return {"configure": False, "personnes": []}
    rows = m.clavier.etats()
    if not (conn.user and conn.user.is_admin):
        rows = [r for r in rows if r.get("user_id") == conn.user.id]
    return {"configure": True, "personnes": rows, "derniere": m.clavier.derniere, "erreur": m.clavier.erreur}


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/creer_compte",
    vol.Required("personne"): vol.All(cv.string, vol.Length(min=1, max=64)),
    vol.Required("email"): vol.All(cv.string, vol.Length(max=254)),
    vol.Optional("nom", default=""): vol.All(cv.string, vol.Length(max=80)),
})
@websocket_api.async_response
@_handler(admin=True)
async def ws_creer_compte(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict, m: CodePin) -> dict:
    """Commande et non action : l'adresse ne passe pas dans un événement « call_service » (enregistré)."""
    return await m.creer_compte(conn.user, msg["personne"], msg["email"], msg.get("nom") or "")


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/renvoyer_invitation",
    vol.Required("personne"): vol.All(cv.string, vol.Length(min=1, max=64)),
})
@websocket_api.async_response
@_handler(admin=True)
async def ws_renvoyer_invitation(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict,
                                 m: CodePin) -> dict:
    """1.5.3 : renvoie l'invitation UniFi d'un compte créé par Home Assistant. Résultat sans adresse."""
    if m.clavier is None:
        raise CodeError("clavier", "Clavier UniFi Access non réglé.")
    return await m.clavier.renvoyer_invitation(msg["personne"])


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/diagnostic_unifi",
    vol.Required("etape"): vol.In(ETAPES),
    vol.Optional("personne", default="claude"): vol.All(cv.string, vol.Length(min=1, max=64)),
})
@websocket_api.async_response
@_handler(admin=True)
async def ws_diagnostic_unifi(hass: HomeAssistant, conn: websocket_api.ActiveConnection, msg: dict,
                              m: CodePin) -> dict:
    """1.5.4 : diagnostic des refus de la console sur les comptes créés par l'API. Jamais de code, d'adresse ni de
    nom dans la réponse ; seuls les comptes d'essai sont modifiés."""
    if m.clavier is None:
        raise CodeError("clavier_absent", "Aucun clavier UniFi Access réglé sur ce Home Assistant.")
    return await Diagnostic(m.clavier).lancer(msg["etape"], msg["personne"])
