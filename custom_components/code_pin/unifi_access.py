"""Clavier UniFi Access : le code personnel posé sur le compte UniFi de la personne.

- Le code en clair n'existe qu'au moment où la personne le tape (« Mon code », ou en se servant de son code ici) :
  il part aussitôt vers la console, n'est jamais enregistré, jamais écrit dans le journal ni dans un événement.
- Droits : rôle et horaires donnés par le module de rôles (« code_pin_droits »), sinon toute personne d'un compte
  actif. Hors droit (compte désactivé, fin de date, rôle sans clavier) → le code est retiré du compte UniFi.
- 1.5.5, « Code au clavier seulement » (LIEN_VISITEUR) : la console de Les Roches refuse tout code sur un compte
  créé par l'API (sans identité UniFi). La personne est alors un VISITEUR UniFi : fiche à son nom, portes du
  clavier, valable jusqu'à sa date de fin (sinon un an, prolongé seul), code posé dessus. Retrait (départ, date
  passée, « Ne pas relier ») = la fiche de visiteur est supprimée. Un compte UniFi créé par Home Assistant et
  abandonné pour ce mode est supprimé ; tout autre compte n'est jamais touché.
- Les comptes UniFi ne sont jamais supprimés ni désactivés (sauf celui que Home Assistant a créé, ci-dessus). Seules les politiques et horaires nommés « HA · … »
  sont créés et modifiés ; les autres droits d'un compte UniFi existant sont gardés tels quels.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .clavier import (
    A_FAIRE,
    ACTIF,
    ERREUR,
    INACTIF,
    LIBELLES,
    LIEU_DEFAUT,
    PREFIXE,
    REFUSE,
    SANS_CODE,
    SPECIAUX,
    candidats,
    code_deja_pris,
    detail_refus,
    droit_par_defaut,
    empreinte,
    encore_valable,
    etape,
    lire_droit,
    message_refus,
    nom_horaires,
    nom_lieu,
    nom_toujours,
    pin_present,
    politique_voulue,
    refus_du_code,
    semaine_toujours,
    email_pour,
    email_valide,
    lire_liens,
    resume_compte,
    separer_nom,
    trouver_compte,
)
from .const import DOMAIN, LIEN_AUCUN, LIEN_CREER, LIEN_VISITEUR, STORE_VERSION
from .pin import check_pin, has_code

if TYPE_CHECKING:
    from .manager import CodePin

_LOGGER = logging.getLogger(__name__)
STORE_CLAVIER = f"{DOMAIN}.clavier"
DROITS_PROVIDER = "code_pin_droits"   # hass.data[...] : droit_clavier(user_id, admin) et evenement (facultatif)
PORT_DEFAUT = 12445
BASE = "/api/v1/developer"
PAGE = 200
MAX_PAGES = 20
REFUS_MAX = 3                 # codes refusés par le clavier (« déjà pris »…) en 24 h : clavier suspendu
REFUS_FENETRE = 86400
INJOIGNABLE = "Console UniFi Access injoignable"
RELANCE_PANNE = 30            # s : nouvel essai tant que la console ne répond pas
SIGNAL_CLAVIER = "code_pin_clavier_maj"   # état du clavier changé (capteur de diagnostic)
MSG_CHANGE = "Compte UniFi changé : taper son code une fois sur un écran d'ici."
MSG_CREE_ATTENTE = ("Compte UniFi créé, invitation envoyée : en attente de son code (à choisir dans Home Assistant, "
                    "puis à taper une fois sur un écran d'ici).")
MSG_CREE = "Compte UniFi créé, invitation envoyée : taper son code une fois sur un écran d'ici."
MSG_CREE_SANS_INVITATION_ATTENTE = ("Compte UniFi créé, mais la console n'a pas envoyé l'invitation (un administrateur "
                                    "est prévenu) : en attente de son code (à choisir dans Home Assistant, puis à "
                                    "taper une fois sur un écran d'ici).")
MSG_CREE_SANS_INVITATION = ("Compte UniFi créé, mais la console n'a pas envoyé l'invitation (un administrateur est "
                            "prévenu) : taper son code une fois sur un écran d'ici.")
ALERTES_MAX = 500             # couples personne / compte déjà signalés (« À relier »), gardés
VISITEUR_DUREE = 365 * 86400   # s : visiteur sans date de fin, valable un an
VISITEUR_PROLONGER = 30 * 86400  # s : prolongé au tour qui suit, quand il lui reste moins de 30 jours
VISITEUR_REMARQUE = "Home Assistant · {cle}"
INVITE_RELANCE = 6 * 3600     # s : invitation refusée par la console, nouvel essai au plus toutes les 6 h
MSG_INVITATION = ("Le portail n'a pas encore accepté le code de {nom} : son invitation UniFi est à renvoyer depuis "
                  "la console (un administrateur est prévenu).")


def compte_absent(err: "UnifiErreur") -> bool:
    """Le compte (ou l'objet) n'existe plus dans UniFi (supprimé à la main) : pas une panne, pas un refus."""
    c = err.code.upper()
    return err.joignable and (err.http in (400, 404) or "NOT_EXIST" in c or "NOT_FOUND" in c)


class UnifiErreur(Exception):
    """Réponse refusée ou console injoignable. Ne contient jamais le corps de la requête (le code)."""

    def __init__(self, code: str, msg: str = "", http: int = 0, joignable: bool = True, etape: str = "") -> None:
        super().__init__(f"{code} {http}")
        self.code, self.msg, self.http, self.joignable, self.etape = code, msg, http, joignable, etape


def url_console(hote: str) -> str:
    h = (hote or "").strip().rstrip("/")
    if not h:
        return ""
    if not h.startswith(("http://", "https://")):
        h = f"https://{h}"
    reste = h.split("://", 1)[1]
    if ":" not in reste.split("/", 1)[0]:
        h = f"{h}:{PORT_DEFAUT}"
    return h


class ClientAccess:
    def __init__(self, hass: HomeAssistant, hote: str, cle: str, verifier_ssl: bool) -> None:
        self.base = url_console(hote)
        self._cle = cle
        self._session = async_get_clientsession(hass, verify_ssl=verifier_ssl)

    async def req(self, methode: str, chemin: str, json: Any = None, params: dict | None = None) -> Any:
        try:
            return await self._req(methode, chemin, json, params)
        except UnifiErreur as err:
            if not err.etape:
                err.etape = etape(methode, chemin)  # « PUT /users/{id}/pin_codes » : jamais d'identifiant ni de corps
            raise

    async def _req(self, methode: str, chemin: str, json: Any = None, params: dict | None = None) -> Any:
        try:
            async with self._session.request(
                    methode, f"{self.base}{BASE}{chemin}", json=json, params=params,
                    headers={"Authorization": f"Bearer {self._cle}", "Accept": "application/json"},
                    timeout=aiohttp.ClientTimeout(total=10)) as r:
                try:
                    corps = await r.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError):
                    corps = None
                code = str((corps or {}).get("code") or "") if isinstance(corps, dict) else ""
                msg = str((corps or {}).get("msg") or "") if isinstance(corps, dict) else ""
                if r.status in (401, 403):
                    raise UnifiErreur(code or "AUTH", msg, r.status)
                if r.status >= 500 or r.status == 429:  # console occupée, redémarre, surchargée : nouvel essai
                    raise UnifiErreur(code or f"HTTP_{r.status}", msg, r.status, joignable=False)
                if r.status >= 400 or code.upper() not in ("SUCCESS", "SUCCEED", ""):
                    raise UnifiErreur(code or f"HTTP_{r.status}", msg, r.status)
                return corps.get("data") if isinstance(corps, dict) else None
        except (aiohttp.ClientError, TimeoutError) as err:
            raise UnifiErreur("INJOIGNABLE", type(err).__name__, 0, joignable=False) from err

    async def liste(self, chemin: str, params: dict | None = None) -> list[dict]:
        out: list[dict] = []
        for n in range(1, MAX_PAGES + 1):
            data = await self.req("GET", chemin, params={**(params or {}), "page_num": str(n), "page_size": str(PAGE)})
            lot = data if isinstance(data, list) else []
            out += [x for x in lot if isinstance(x, dict)]
            if len(lot) < PAGE:
                break
        return out

    async def portes(self) -> list[dict]:
        data = await self.req("GET", "/doors")
        return [d for d in (data if isinstance(data, list) else []) if isinstance(d, dict) and d.get("id")]


class Clavier:
    """Synchronisation des codes avec UniFi Access (une seule console, une ou plusieurs portes)."""

    def __init__(self, hass: HomeAssistant, mgr: CodePin, hote: str, cle: str, verifier_ssl: bool,
                 portes: list[str], alias: dict[str, str], lieu: str = LIEU_DEFAUT,
                 emails: dict[str, str] | None = None, liens: dict[str, str] | None = None) -> None:
        self.hass, self.mgr = hass, mgr
        self.lieu = nom_lieu(lieu)
        self.client = ClientAccess(hass, hote, cle, verifier_ssl)
        self.portes = [p for p in portes if isinstance(p, str) and p]
        self.alias = alias
        self.emails = {k: v for k, v in (emails or {}).items() if email_valide(v)}
        self.liens = lire_liens(liens)                # personne → compte UniFi choisi (réglages ou tableau Admin)
        self.comptes: list[dict[str, Any]] = []       # comptes UniFi lus au dernier tour (résumés : jamais d'adresse)
        self.comptes_t: float | None = None
        self.alertes_relier: list[str] = []           # « clé|identifiant » déjà signalés aux administrateurs
        self._store = Store(hass, STORE_VERSION, STORE_CLAVIER, private=True, atomic_writes=True)
        self.etat: dict[str, dict[str, Any]] = {}     # personne → {uid, cree, pin_h, pin_pose, pol, etat, message, t}
        self.objets: dict[str, dict[str, Any]] = {}   # nom UniFi → {id, emp} (politiques / horaires « HA · »)
        self._lock = asyncio.Lock()
        self.derniere: float | None = None
        self.erreur: str | None = None
        self._encore = False
        self._tour_en_cours = False
        self._disparus: set[str] = set()   # objets « HA · » recréés : comptes à réassigner au prochain tour
        self.longueur_pin: int | None = None  # 1.5.5 : longueur des codes acceptée par la console (tirage d'essai)
        self._longueur_t = 0.0

    # ───────── stockage ─────────
    async def charger(self) -> None:
        d = await self._store.async_load() or {}
        self.etat = {k: v for k, v in (d.get("personnes") or {}).items() if isinstance(v, dict)}
        self.objets = {k: v for k, v in (d.get("objets") or {}).items() if isinstance(v, dict)}
        self.alertes_relier = [x for x in d.get("alertes_relier") or [] if isinstance(x, str)][-ALERTES_MAX:]
        # réglages peut-être corrigés (le module vient d'être rechargé) : les refus de réglage sont réessayés
        for e in self.etat.values():
            e.pop("creation_bloquee", None)
            if e.pop("bloque_h", None) is not None and e.get("etat") == REFUSE:
                e.update({"etat": A_FAIRE, "message": "Taper son code une fois sur un écran d'ici."})

    async def _sauver(self) -> None:
        await self._store.async_save({"personnes": self.etat, "objets": self.objets,
                                      "alertes_relier": self.alertes_relier[-ALERTES_MAX:]})
        async_dispatcher_send(self.hass, SIGNAL_CLAVIER)

    # ───────── droits ─────────
    def droits_prets(self) -> bool:
        """Module de rôles installé mais pas encore chargé : on ne décide rien (jamais « tout le monde » par erreur)."""
        if self.hass.data.get(DROITS_PROVIDER) is not None:
            return True
        return not any(not ce.disabled_by for ce in self.hass.config_entries.async_entries("roles_acces"))

    async def droit(self, p: dict[str, Any]) -> dict[str, Any]:
        if self.liens.get(p.get("key") or "") == LIEN_AUCUN:
            return {"autorise": False, "raison": "pas relié à UniFi (réglage « Ne pas relier »)"}
        uid = p.get("user_id")
        if not uid:
            return {"autorise": False, "raison": "personne sans compte"}
        user = await self.hass.auth.async_get_user(uid)
        if user is None or not user.is_active:
            return {"autorise": False, "raison": "compte désactivé"}
        prov = self.hass.data.get(DROITS_PROVIDER)
        if prov is None:
            return droit_par_defaut(True)
        try:
            d = lire_droit(prov.droit_clavier(uid, user.is_admin))
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Droits du clavier illisibles")
            return {"autorise": False, "raison": "droits illisibles"}
        if d["autorise"] and not encore_valable(d, dt_util.now()):
            return {"autorise": False, "raison": "date de fin passée"}
        return d

    # ───────── état affiché ─────────
    def info(self, cle: str) -> dict[str, Any]:
        e = self.etat.get(cle) or {}
        etat = e.get("etat")
        if etat is None:
            etat = SANS_CODE if not has_code(self.mgr.codes.get(cle)) else A_FAIRE
        return {"etat": etat, "libelle": LIBELLES.get(etat, etat), "message": e.get("message") or "",
                "autres_droits": bool(e.get("autres")), "t": e.get("t"), "lieu": self.lieu,
                "horaires": bool(e.get("pol")) and e.get("pol") != nom_toujours(self.lieu)}

    def rappel(self, cle: str) -> str | None:
        """Faut-il inviter la personne (fenêtre sur son écran) ? « retaper » : son code n'est pas encore au clavier ;
        « changer » : le clavier a refusé ce code (déjà pris…). Rien tant que la console est injoignable, qu'aucun
        tour n'a été fait, que les rôles ne sont pas chargés ou que le clavier est suspendu pour elle."""
        e = self.etat.get(cle) or {}
        rec = self.mgr.codes.get(cle)
        if (self.derniere is None or self.erreur or not has_code(rec) or not self.droits_prets()
                or self._suspendu(cle)):
            return None
        if e.get("etat") == A_FAIRE and not (e.get("pin_pose") and e.get("pin_h") == rec.get("h")):
            return "retaper"
        if e.get("etat") == REFUSE and e.get("refus_h") == rec.get("h") and not e.get("bloque_h"):
            return "changer"
        return None  # refus de réglage (comptes homonymes, droits de la clé) : les administrateurs sont prévenus

    def _noter(self, cle: str, etat: str, message: str = "", **champs: Any) -> None:
        e = self.etat.setdefault(cle, {})
        e.update(champs)
        e.update({"etat": etat, "message": message, "t": round(time.time())})

    # ───────── code tapé : poser ─────────
    async def poser(self, cle: str, pin: str) -> dict[str, Any]:
        """Le code vient d'être tapé (et vérifié, ou défini) : le poser sur le compte UniFi de la personne."""
        p = self.mgr.person(cle)
        async with self._lock:
            rec = self.mgr.codes.get(cle)
            if p is None or not await self.hass.async_add_executor_job(check_pin, pin, rec):
                return self.info(cle)  # ce n'est plus le code de la personne (changé entre-temps) : rien posé
            if self._suspendu(cle):
                return self.info(cle)
            if not self.droits_prets():
                self._noter(cle, ERREUR, "Rôles pas encore chargés : retaper son code dans un moment.")
                await self._sauver()
                return self.info(cle)
            d = await self.droit(p)
            if not d["autorise"]:
                await self._retirer(cle, INACTIF, d.get("raison") or "")
                await self._sauver()
                return self.info(cle)
            if self.liens.get(cle) == LIEN_VISITEUR:
                return await self._poser_visiteur(cle, p, d, pin, rec)
            try:
                if not await self._suivre_lien(cle):
                    await self._sauver()
                    return self.info(cle)  # ancien compte pas encore nettoyé : rien posé sur le nouveau
                if await self._verifier_objets():
                    self.hass.async_create_task(self.reconcilier())  # les autres comptes aussi, juste après
                await self._verifier_longueur(pin)
                uid = await self._compte(cle, p)
                await self._inviter(cle, p, uid)
                pol = await self._politique(cle, d)
                # le droit d'abord (un compte sans droit ne reçoit jamais de code), noté pour être retiré si la
                # pose échoue (pas de code = pas de droit)
                autres = await self._assigner(uid, pol)
                self.etat.setdefault(cle, {})["pol"] = pol
                await self.client.req("PUT", f"/users/{uid}/pin_codes", json={"pin_code": pin})
            except UnifiErreur as err:
                self._echec(cle, err, pin_change=True)
                await self._sauver()
                return self.info(cle)
            e = self.etat.setdefault(cle, {})
            e.update({"pin_h": (rec or {}).get("h"), "pin_pose": True, "refus_h": None})
            e.pop("bloque_h", None)
            e.pop("alerte", None)
            self._noter(cle, ACTIF, "", pol=pol, autres=autres, user_id=p.get("user_id"))
            await self._sauver()
            return self.info(cle)

    # ───────── 1.5.5 : visiteur UniFi (« code au clavier seulement ») ─────────
    def _fin_visiteur(self, d: dict[str, Any], actuelle: int | None = None) -> int:
        """Fin de validité de la fiche : fin du jour de la date de fin du droit, sinon un an (gardée tant qu'il
        reste plus de 30 jours, pour ne pas réécrire la fiche à chaque tour)."""
        j = d.get("jusqu_au")
        if j:
            jour = dt_util.parse_date(str(j))
            if jour is not None:
                fin = dt_util.start_of_local_day(jour) + timedelta(days=1)
                return int(fin.timestamp()) - 1
        maint = int(time.time())
        if actuelle and actuelle - maint > VISITEUR_PROLONGER:
            return int(actuelle)
        return maint + VISITEUR_DUREE

    def _corps_visiteur(self, cle: str, p: dict[str, Any], d: dict[str, Any], debut: int, fin: int) -> dict:
        prenom, nom = separer_nom(self.alias_de(cle, p) or p["nom"])
        corps: dict[str, Any] = {
            "first_name": prenom, "last_name": nom or "Home Assistant",
            "remarks": VISITEUR_REMARQUE.format(cle=cle), "visit_reason": "Others",
            "start_time": int(debut), "end_time": int(fin),
            "resources": [{"type": "door", "id": x} for x in self.portes]}
        if d.get("plages"):
            _nom, sem = politique_voulue(cle, d, self.lieu)
            if sem is not None:
                corps["week_schedule"] = sem
        return corps

    async def _fiche_visiteur(self, cle: str, p: dict[str, Any], d: dict[str, Any], creer: bool = True) -> str | None:
        """Fiche de visiteur de la personne : retrouvée (identifiant gardé), mise à jour si portes, horaires ou fin
        ont changé, sinon créée. Renvoie son identifiant."""
        e = self.etat.setdefault(cle, {})
        vid, actuelle, debut = e.get("vid"), None, None
        if vid:
            try:
                v = await self.client.req("GET", f"/visitors/{vid}")
            except UnifiErreur as err:
                if not compte_absent(err):
                    raise
                v = None
            if isinstance(v, dict) and v.get("id"):
                actuelle, debut = _entier(v.get("end_time")), _entier(v.get("start_time"))
            else:
                e.update({"vid": None, "vemp": None, "pin_pose": False})  # supprimée à la main dans UniFi
                vid = None
        fin = self._fin_visiteur(d, actuelle)
        if not vid and not creer:
            return None
        if not vid:
            corps = self._corps_visiteur(cle, p, d, int(time.time()) - 60, fin)
            r = await self.client.req("POST", "/visitors", json=corps)
            if not isinstance(r, dict) or not r.get("id"):
                raise UnifiErreur("CREATION", "Fiche de visiteur UniFi non créée.", etape="POST /visitors")
            e.update({"vid": str(r["id"]), "vemp": empreinte({**corps, "start_time": 0})})
            _LOGGER.info("Visiteur UniFi créé — clavier « %s », personne « %s »", self.lieu, cle)
            return str(r["id"])
        corps = self._corps_visiteur(cle, p, d, debut or int(time.time()) - 60, fin)
        emp = empreinte({**corps, "start_time": 0})
        if e.get("vemp") != emp or fin != actuelle:
            await self.client.req("PUT", f"/visitors/{vid}", json=corps)
            e["vemp"] = emp
        return str(vid)

    async def _supprimer_visiteur(self, cle: str) -> None:
        e = self.etat.get(cle) or {}
        vid = e.get("vid")
        if vid:
            try:
                await self.client.req("DELETE", f"/visitors/{vid}", params={"is_force": "true"})
            except UnifiErreur as err:
                if not compte_absent(err):
                    raise
            _LOGGER.info("Visiteur UniFi supprimé — clavier « %s », personne « %s »", self.lieu, cle)
        e.update({"vid": None, "vemp": None})

    async def _quitter_compte(self, cle: str) -> None:
        """Passage en « code au clavier seulement » : code et droits « HA · » retirés de l'ancien compte UniFi ;
        s'il a été créé par Home Assistant, il est supprimé (sans identité, il ne servirait jamais)."""
        e = self.etat.get(cle) or {}
        uid = e.get("uid")
        if not uid:
            return
        if e.get("pin_pose") or e.get("pol"):
            await self._retirer(cle, A_FAIRE, "")
            e = self.etat.get(cle) or {}
            if e.get("pin_pose") or e.get("pol"):
                raise UnifiErreur("ANCIEN_COMPTE", "Ancien compte UniFi pas encore nettoyé : nouvel essai au tour "
                                                   "suivant.", etape="ancien compte")
        if e.get("cree"):
            try:
                await self.client.req("DELETE", f"/users/{uid}")
                _LOGGER.info("Compte UniFi créé par Home Assistant supprimé (passage en code seul) — clavier « %s », "
                             "personne « %s »", self.lieu, cle)
            except UnifiErreur as err:
                if not compte_absent(err):
                    raise
        e = self.etat.setdefault(cle, {})
        for k in ("invite", "invite_t", "invite_echec", "unifi", "alerte", "creation_bloquee"):
            e.pop(k, None)
        e.update({"uid": None, "cree": False, "pol": None})

    async def _poser_visiteur(self, cle: str, p: dict[str, Any], d: dict[str, Any], pin: str,
                              rec: dict[str, Any] | None) -> dict[str, Any]:
        try:
            await self._verifier_longueur(pin)
            await self._quitter_compte(cle)
            vid = await self._fiche_visiteur(cle, p, d)
            assert vid is not None
            await self.client.req("PUT", f"/visitors/{vid}/pin_codes", json={"pin_code": pin})
        except UnifiErreur as err:
            self._echec(cle, err, pin_change=True)
            await self._sauver()
            return self.info(cle)
        e = self.etat.setdefault(cle, {})
        e.update({"pin_h": (rec or {}).get("h"), "pin_pose": True, "refus_h": None})
        for k in ("bloque_h", "alerte", "dernier_refus"):
            e.pop(k, None)
        self._noter(cle, ACTIF, "", pol=None, autres=False, user_id=p.get("user_id"))
        await self._sauver()
        return self.info(cle)

    async def _longueur_pin(self) -> int | None:
        """1.5.5 : la console n'accepte que les codes de la longueur réglée chez elle (4 chiffres à Les Roches) et
        répond « erreur système » aux autres. Cette longueur est lue en lui faisant tirer un code (rien n'est posé ni
        gardé, le code tiré est oublié aussitôt), au plus une fois par jour. None : inconnue, on ne décide rien."""
        if self._longueur_t and time.time() - self._longueur_t < 86400:
            return self.longueur_pin
        try:
            tire = await self.client.req("POST", "/credentials/pin_codes")
        except UnifiErreur as err:
            if not err.joignable:
                raise
            self._longueur_t = time.time()  # pas le droit de tirer un code : on ne décide rien
            return self.longueur_pin
        if isinstance(tire, str) and tire.isdigit() and 4 <= len(tire) <= 8:
            self.longueur_pin = len(tire)
        del tire
        self._longueur_t = time.time()
        return self.longueur_pin

    async def _verifier_longueur(self, pin: str) -> None:
        n = await self._longueur_pin()
        if n and len(pin) != n:
            raise UnifiErreur("PIN_LONGUEUR", f"Le clavier {self.lieu} n'accepte que des codes de {n} chiffres : "
                                              f"choisissez un code de {n} chiffres.", etape="longueur du code")

    def a_poser(self, cle: str) -> bool:
        """Le code connu ici n'est pas (encore) celui du clavier : à poser au prochain usage du code."""
        e = self.etat.get(cle) or {}
        rec = self.mgr.codes.get(cle)
        if not has_code(rec):
            return False
        if e.get("refus_h") == rec.get("h"):
            return False  # ce code a été refusé par le clavier : en choisir un autre
        if e.get("bloque_h") == rec.get("h"):
            return False  # refus de réglage : inutile de réessayer avant qu'un administrateur l'ait corrigé
        return not (e.get("pin_pose") and e.get("pin_h") == rec.get("h") and e.get("etat") == ACTIF)

    def _suspendu(self, cle: str) -> bool:
        """Après trop de codes refusés : plus d'essai (sinon on pourrait découvrir le code d'un autre)."""
        maint = time.time()
        refus = [t for t in (self.etat.get(cle) or {}).get("refus_t") or [] if maint - t < REFUS_FENETRE]
        return len(refus) >= REFUS_MAX

    def _echec(self, cle: str, err: UnifiErreur, pin_change: bool = False) -> None:
        if not err.joignable:
            self.erreur = INJOIGNABLE
            self.mgr.clavier_bientot(RELANCE_PANNE)
            self._noter(cle, ERREUR, "Console UniFi Access injoignable : nouvel essai automatique "
                                     "(le code devra peut-être être retapé une fois).")
            return
        detail = detail_refus(err.msg)
        _LOGGER.warning("UniFi Access a refusé une opération (%s, HTTP %s) — clavier « %s », personne « %s », "
                        "étape %s : %s", err.code, err.http, self.lieu, cle, err.etape or "?", detail or "(sans texte)")
        self.etat.setdefault(cle, {})["dernier_refus"] = {
            "etape": err.etape or "", "code": str(err.code or ""), "http": err.http, "detail": detail,
            "pose_du_code": pin_change, "t": round(time.time())}
        h = (self.mgr.codes.get(cle) or {}).get("h")
        message = message_refus(err.code, err.msg)
        if (pin_change and not refus_du_code(err.code, err.msg)
                and isinstance((self.etat.get(cle) or {}).get("invite_echec"), dict)):
            # la console refuse le code d'un compte dont l'invitation n'est pas partie : c'est elle qu'il faut renvoyer
            message = MSG_INVITATION.format(nom=(self.mgr.person(cle) or {}).get("nom", cle))
        if not refus_du_code(err.code, err.msg):
            # refus de réglage (homonymes, droits de la clé…) : retaper ne changerait rien. Pas de fenêtre
            # d'invitation en boucle : une alerte aux administrateurs (une fois par message), réessai après correction
            e = self.etat.setdefault(cle, {})
            if pin_change:
                e["bloque_h"] = h
            if e.get("alerte") != message:
                e["alerte"] = message
                p = self.mgr.person(cle)
                self.hass.async_create_task(self.mgr._alert(  # noqa: SLF001
                    f"🔑 Clavier {self.lieu} : code de {(p or {}).get('nom', cle)} non enregistré. {message} "
                    f"(UniFi : {err.code or 'erreur'}, étape {err.etape or '?'} ; détail dans le tableau Admin › "
                    "Santé › Comptes UniFi.)"))
            self._noter(cle, REFUSE, message)
            return
        # code lui-même refusé (déjà pris, forme) : ne plus le reproposer
        if code_deja_pris(err.code, err.msg):
            e = self.etat.setdefault(cle, {})
            alerte = f"deja_pris|{h}"
            if e.get("alerte") != alerte:
                e["alerte"] = alerte
                p = self.mgr.person(cle)
                nom = (p or {}).get("nom", cle)
                self.hass.async_create_task(self.mgr._alert(  # noqa: SLF001
                    f"🔑 Clavier {self.lieu} : UniFi refuse le code de {nom} car il est déjà utilisé (souvent : resté "
                    f"sur une fiche supprimée dans UniFi Access). {nom} doit choisir un autre code : une fenêtre le "
                    "lui propose sur son téléphone."))
        champs = {"refus_h": h} if pin_change else {}
        if champs:
            maint = time.time()
            refus = [t for t in (self.etat.get(cle) or {}).get("refus_t") or [] if maint - t < REFUS_FENETRE]
            champs["refus_t"] = [*refus, round(maint)]
            if len(champs["refus_t"]) >= REFUS_MAX:
                message = "Trop de codes refusés par le clavier : clavier suspendu 24 h (un administrateur est prévenu)."
                p = self.mgr.person(cle)
                self.hass.async_create_task(self.mgr._alert(  # noqa: SLF001
                    f"🔒 Clavier {self.lieu} : {REFUS_MAX} codes refusés en 24 h pour {(p or {}).get('nom', cle)} "
                    "(codes déjà pris ?). Clavier suspendu 24 h pour cette personne."))
        self._noter(cle, REFUSE, message, **champs)

    # ───────── comptes UniFi ─────────
    async def _compte(self, cle: str, p: dict[str, Any]) -> str:
        e = self.etat.get(cle) or {}
        lien = self.liens.get(cle)
        if lien and lien not in SPECIAUX:
            return await self._compte_choisi(cle, p, lien)
        if e.get("uid") and (lien != LIEN_CREER or e.get("cree")):
            try:
                u = await self.client.req("GET", f"/users/{e['uid']}")
                if isinstance(u, dict) and str(u.get("status") or "").upper() != "DEACTIVATED":
                    return str(e["uid"])
            except UnifiErreur as err:
                if not compte_absent(err):
                    raise
        pris = self.pris(cle)
        tous = [u for u in await self.client.liste("/users") if str(u.get("id") or "") not in pris]
        repere = f"ha-{cle}"[:30]
        par_num = [u for u in tous if u.get("employee_number") == repere and u.get("id")
                   and str(u.get("status") or "").upper() != "DEACTIVATED"]
        if len(par_num) == 1:
            uid, cree = str(par_num[0]["id"]), True
        else:
            # « Créer un compte » : jamais relié par le nom
            uid, raison = (None, "aucun") if lien == LIEN_CREER else trouver_compte(p["nom"], self.alias_de(cle, p),
                                                                                       tous)
            cree = False
            if uid is None and raison == "plusieurs":
                raise UnifiErreur("PLUSIEURS", "Plusieurs comptes UniFi portent ce nom : régler la correspondance "
                                               "dans les options (« Noms dans UniFi »).")
            if uid is None:
                email = self.email_de(cle, p)
                if not email and lien == LIEN_CREER:
                    raise UnifiErreur("EMAIL_MANQUANT", f"Pour créer le compte UniFi de {p['nom']}, indiquez son "
                                                        "adresse e-mail dans les réglages (Codes d'accès › Configurer "
                                                        "› « Adresses e-mail pour UniFi ») : sans adresse, aucun "
                                                        "compte n'est créé.")
                if not email:
                    raise UnifiErreur("EMAIL_MANQUANT", f"Aucun compte UniFi au nom de « {p['nom']} » : indiquer son "
                                                        "adresse e-mail dans les options (« Adresses e-mail pour "
                                                        "UniFi ») pour le créer, ou le relier à un compte existant "
                                                        "(« Noms dans UniFi »).")
                prenom, nom = separer_nom(self.alias_de(cle, p) or p["nom"])
                u = await self.client.req("POST", "/users", json={
                    "first_name": prenom, "last_name": nom, "employee_number": repere, "user_email": email,
                    "onboard_time": int(time.time())})
                if not isinstance(u, dict) or not u.get("id"):
                    raise UnifiErreur("CREATION", "Compte UniFi non créé.")
                uid, cree = str(u["id"]), True
        self.etat.setdefault(cle, {}).update({"uid": uid, "cree": cree or bool(e.get("cree") and e.get("uid") == uid)})
        return uid

    async def _compte_choisi(self, cle: str, p: dict[str, Any], uid: str) -> str:
        """Compte UniFi choisi par un administrateur : il doit exister, être actif et n'être à personne d'autre."""
        if uid in self.pris(cle):
            raise UnifiErreur("COMPTE_DEJA_PRIS", f"Le compte UniFi choisi pour « {p['nom']} » est aussi relié à une "
                                                  "autre personne : en choisir un autre (Codes d'accès › Configurer).")
        try:
            u = await self.client.req("GET", f"/users/{uid}")
        except UnifiErreur as err:
            if not compte_absent(err):
                raise
            u = None
        if not isinstance(u, dict) or str(u.get("status") or "").upper() == "DEACTIVATED":
            raise UnifiErreur("COMPTE_RELIE_ABSENT", f"Le compte UniFi choisi pour « {p['nom']} » n'existe plus ou "
                                                     "est désactivé : en choisir un autre (Codes d'accès › Configurer).")
        cree = str(u.get("employee_number") or "") == f"ha-{cle}"[:30]
        self.etat.setdefault(cle, {}).update({"uid": uid, "cree": cree})
        return uid

    async def _creer_si_demande(self, cle: str, p: dict[str, Any], d: dict[str, Any]) -> bool:
        """« Créer un compte » choisi : le compte est créé tout de suite (adresse e-mail, ID employé « ha-<clé> »,
        arrivée), puis l'invitation UniFi est envoyée. Droits « HA · » et code viendront quand la personne tapera
        son code. Sans adresse ou refus de UniFi : rien de créé, l'état le dit, pas de nouvel essai avant un
        changement de réglage. Faux : rien d'autre à faire pour cette personne à ce tour."""
        e = self.etat.get(cle) or {}
        if self.liens.get(cle) != LIEN_CREER or e.get("uid") or not d.get("autorise"):
            return True
        email = self.email_de(cle, p) or ""
        bloque = hashlib.sha256(email.lower().encode()).hexdigest()[:16]
        if e.get("creation_bloquee") == bloque:
            return False
        try:
            uid = await self._compte(cle, p)
            await self._inviter(cle, p, uid)
        except UnifiErreur as err:
            if not err.joignable:
                raise
            self._echec(cle, err)
            self.etat.setdefault(cle, {})["creation_bloquee"] = bloque
            return False
        e = self.etat.setdefault(cle, {})
        if e.get("cree") and isinstance(e.get("invite_echec"), dict):
            self._noter(cle, A_FAIRE, MSG_CREE_SANS_INVITATION)
            _LOGGER.info("Compte UniFi créé sans invitation — clavier « %s », personne « %s »", self.lieu, cle)
        elif e.get("cree"):
            self._noter(cle, A_FAIRE, MSG_CREE)
            _LOGGER.info("Compte UniFi créé — clavier « %s », personne « %s »", self.lieu, cle)
        return True

    def pris(self, cle: str) -> set[str]:
        """Comptes UniFi d'autres personnes : choisis pour elles, ou en service chez elles sans choix réglé."""
        out = {v for k, v in self.liens.items() if k != cle and v not in SPECIAUX}
        out |= {str(e["uid"]) for k, e in self.etat.items()
                if k != cle and e.get("uid") and k not in self.liens}
        return out

    async def _suivre_lien(self, cle: str) -> bool:
        """Compte choisi différent de celui en service : code et droits « HA · » retirés de l'ancien compte, puis
        la personne retape son code une fois. Faux tant que l'ancien compte n'a pas pu être nettoyé."""
        lien = self.liens.get(cle)
        e = self.etat.get(cle) or {}
        if lien != LIEN_VISITEUR and e.get("vid"):
            # sortie du mode « code seul » : la fiche de visiteur disparaît (le code ne doit plus ouvrir)
            await self._supprimer_visiteur(cle)
            e = self.etat.setdefault(cle, {})
            e.update({"pin_pose": False, "pin_h": None})
            if lien != LIEN_AUCUN:
                self._noter(cle, A_FAIRE, MSG_CHANGE)
        if lien == LIEN_VISITEUR:
            await self._quitter_compte(cle)
            return True
        uid = e.get("uid")
        if not uid or not lien or lien == LIEN_AUCUN:
            return True
        if (lien == LIEN_CREER and e.get("cree")) or uid == lien:
            return True
        if e.get("pin_pose") or e.get("pol"):
            await self._retirer(cle, A_FAIRE, MSG_CHANGE)
            e = self.etat.get(cle) or {}
            if e.get("pin_pose") or e.get("pol"):
                return False
        e = self.etat.setdefault(cle, {})
        for k in ("bloque_h", "refus_h", "alerte", "invite", "invite_t", "invite_echec", "dernier_refus", "unifi"):
            e.pop(k, None)
        e.update({"uid": None, "cree": False, "pin_h": None, "pin_pose": False, "pol": None})
        self._noter(cle, A_FAIRE, MSG_CHANGE)
        _LOGGER.info("Compte UniFi changé — clavier « %s », personne « %s »", self.lieu, cle)
        return True

    def email_de(self, cle: str, p: dict[str, Any]) -> str | None:
        """Adresse du compte UniFi à créer : par la clé de la personne, sa fiche ou son nom (« aide_menagere » pour
        un compte sans fiche Personne, dont la clé n'est pas connue de l'administrateur)."""
        return email_pour(self.emails, cle, p.get("entity_id"), p.get("nom"))

    async def _inviter(self, cle: str, p: dict[str, Any], uid: str, force: bool = False) -> str | None:
        """Compte créé par Home Assistant : invitation UniFi (compte complet) envoyée une fois par adresse. Un compte
        qui existait déjà dans UniFi n'est jamais touché. Sans adresse réglée : rien (compte d'avant la 1.4.2).

        1.5.2 : une invitation refusée par la console ne bloque plus le code. Le refus est noté (« invitation à
        renvoyer »), les administrateurs sont prévenus une fois avec le chemin dans la console, et un nouvel essai
        a lieu au plus toutes les INVITE_RELANCE secondes. Seule une console injoignable interrompt la pose.

        1.5.3 : aussi essayée à chaque tour tant qu'elle n'est pas partie (sans attendre le code), et renvoyée à la
        demande d'un administrateur (force : ni l'envoi déjà fait ni le délai de 6 h ne l'arrêtent, pas d'alerte).
        Renvoie "" (envoyée), le code du refus, "verifiee" (adresse déjà vérifiée) ou None (rien à envoyer)."""
        e = self.etat.get(cle) or {}
        email = self.email_de(cle, p)
        if not e.get("cree") or not email:
            return None
        empreinte = hashlib.sha256(f"{uid}|{email.lower()}".encode()).hexdigest()[:16]
        if e.get("invite") == empreinte and not force:
            return None
        vu = e.get("unifi")
        if isinstance(vu, dict) and str(vu.get("email_statut") or "").upper() == "VERIFIED":
            return "verifiee"  # adresse déjà vérifiée dans UniFi (invitation acceptée) : rien à envoyer
        ech = e.get("invite_echec")
        if (not force and isinstance(ech, dict) and ech.get("empreinte") == empreinte
                and time.time() - float(ech.get("t") or 0) < INVITE_RELANCE):
            return None  # refusée il y a peu : pas de nouvel essai à chaque tour
        code = ""
        detail = ""
        try:
            r = await self.client.req("POST", "/users/identity/invitations", json=[{"user_id": uid, "email": email}])
            echecs = [x for x in (r if isinstance(r, list) else []) if isinstance(x, dict)]
            if echecs:
                code = str(echecs[0].get("error_code") or "INVITATION")
                detail = detail_refus(echecs[0].get("error_msg") or "")
        except UnifiErreur as err:
            if not err.joignable:
                raise
            code = str(err.code or "INVITATION")
            detail = detail_refus(err.msg)
        e = self.etat.setdefault(cle, {})
        if not code:
            e.update({"invite": empreinte, "invite_t": round(time.time())})
            e.pop("invite_echec", None)
            _LOGGER.info("Invitation UniFi envoyée — clavier « %s », personne « %s »", self.lieu, cle)
            return ""
        deja = isinstance(ech, dict) and ech.get("empreinte") == empreinte
        e["invite_echec"] = {"empreinte": empreinte, "code": code, "detail": detail, "t": round(time.time()),
                             "premier": (ech or {}).get("premier") if deja else round(time.time())}
        _LOGGER.warning("Invitation UniFi refusée (%s) — clavier « %s », personne « %s » : %s. Le code sera "
                        "quand même posé.", code, self.lieu, cle, detail or "(sans texte)")
        if not deja and not force:
            self.hass.async_create_task(self.mgr._alert(  # noqa: SLF001
                f"✉️ Clavier {self.lieu} : la console UniFi n'a pas envoyé l'invitation de {p['nom']} ({code}). "
                f"Nouvel essai automatique toutes les 6 h ; bouton « Renvoyer l'invitation » dans le tableau Admin "
                f"(Santé › Comptes UniFi). Son code sera quand même posé."))
        return code

    async def renvoyer_invitation(self, cle: str) -> dict[str, Any]:
        """Bouton « Renvoyer l'invitation » (administrateurs, 1.5.3) : compte créé par Home Assistant seulement.
        Jamais l'adresse dans la réponse."""
        p = self.mgr.person(cle)
        nom = (p or {}).get("nom", cle)
        async with self._lock:
            e = self.etat.get(cle) or {}
            if p is None:
                return {"resultat": "impossible", "message": "Personne inconnue."}
            if not e.get("uid") or not e.get("cree"):
                return {"resultat": "impossible", "message": f"{nom} n'a pas de compte UniFi créé par Home Assistant : "
                                                             "rien à renvoyer d'ici."}
            if not self.email_de(cle, p):
                return {"resultat": "impossible", "message": f"Aucune adresse e-mail réglée pour {nom} (Codes "
                                                             "d'accès › Configurer › « Adresses e-mail pour UniFi »)."}
            try:
                await self._relever({cle})
                r = await self._inviter(cle, p, str(e["uid"]), force=True)
                await self._relever({cle})
            except UnifiErreur as err:
                if not err.joignable:
                    return {"resultat": "impossible", "message": "Console UniFi Access injoignable : rien n'est parti, "
                                                                 "réessayer dans un moment."}
                raise
            finally:
                await self._sauver()
        if r == "":
            return {"resultat": "envoyee", "message": f"Invitation renvoyée à {nom} : qu'il regarde ses e-mails (et "
                                                      "ses indésirables), message d'Ubiquiti / UI.com."}
        if r == "verifiee":
            return {"resultat": "verifiee", "message": f"L'adresse de {nom} est déjà vérifiée dans UniFi : "
                                                       "l'invitation a été acceptée, rien à renvoyer."}
        return {"resultat": "refusee", "code": r or "", "message": f"La console UniFi a encore refusé d'envoyer "
                                                                   f"l'invitation de {nom} ({r}). Nouvel essai "
                                                                   "automatique toutes les 6 h."}

    def alias_de(self, cle: str, p: dict[str, Any]) -> str | None:
        """Nom réglé dans UniFi : par la clé de la personne (« richard=… ») ou par sa fiche (« person.basilik=… »)."""
        if self.alias.get(cle):
            return self.alias[cle]
        obj = str(p.get("entity_id") or "").split(".", 1)[-1]
        return self.alias.get(obj) if obj else None

    async def _assigner(self, uid: str, pol_nom: str | None) -> bool:
        """Politiques directes du compte = les siennes (hors « HA · ») + la nôtre. Renvoie : a d'autres droits."""
        cur = await self.client.req("GET", f"/users/{uid}/access_policies", params={"only_user_policies": "true"})
        if not isinstance(cur, list):
            raise UnifiErreur("POLITIQUES_ILLISIBLES", "Droits du compte UniFi illisibles : rien changé.")
        garder = [str(x["id"]) for x in cur if isinstance(x, dict) and x.get("id")
                  and not str(x.get("name") or "").startswith(PREFIXE)]
        voulu = garder + ([self.objets[pol_nom]["id"]] if pol_nom else [])
        actuel = [str(x["id"]) for x in cur if isinstance(x, dict) and x.get("id")]
        if sorted(voulu) != sorted(actuel):
            await self.client.req("PUT", f"/users/{uid}/access_policies", json={"access_policy_ids": voulu})
        return bool(garder)

    # ───────── politiques et horaires « HA · » ─────────
    async def _verifier_objets(self) -> set[str]:
        """Politiques ou horaires « HA · » supprimés à la main dans UniFi : oubliés ici, recréés au besoin (sinon
        chaque pose échouerait avec un identifiant qui n'existe plus)."""
        if not self.objets:
            return set()
        pols = await self.client.req("GET", "/access_policies") or []
        sch = await self.client.req("GET", "/access_policies/schedules") or []
        if not isinstance(pols, list) or not isinstance(sch, list):
            return set()  # réponse illisible : on ne décide rien
        ids = {str(x.get("id")) for x in [*pols, *sch] if isinstance(x, dict) and x.get("id")}
        disparus = {n for n, o in self.objets.items() if str(o.get("id")) not in ids}
        for nom in disparus:
            self.objets.pop(nom, None)
        self._disparus |= disparus
        if disparus:
            _LOGGER.warning("%s objet(s) « HA · » supprimé(s) dans UniFi : recréé(s)", len(disparus))
        return disparus

    async def _politique(self, cle: str, droit: dict[str, Any]) -> str:
        nom, sem = politique_voulue(cle, droit, self.lieu)
        nom_h = nom_horaires(cle) if sem is not None else f"{PREFIXE}Horaires · toujours"
        sem = sem if sem is not None else semaine_toujours()
        horaires = await self._objet_horaires(nom_h, sem)
        ressources = [{"type": "door", "id": d} for d in self.portes]
        corps = {"name": nom, "resources": ressources, "schedule_id": horaires}
        emp = empreinte(corps)
        o = self.objets.get(nom)
        if o and o.get("emp") == emp:
            return nom
        existants = {x.get("name"): x for x in await self.client.req("GET", "/access_policies") or []
                     if isinstance(x, dict)}
        if nom in existants:
            await self.client.req("PUT", f"/access_policies/{existants[nom]['id']}", json=corps)
            pid = str(existants[nom]["id"])
        else:
            r = await self.client.req("POST", "/access_policies", json=corps)
            if not isinstance(r, dict) or not r.get("id"):
                raise UnifiErreur("CREATION", "Politique non créée.")
            pid = str(r["id"])
        self.objets[nom] = {"id": pid, "emp": emp}
        return nom

    async def _objet_horaires(self, nom: str, sem: dict) -> str:
        emp = empreinte(sem)
        o = self.objets.get(nom)
        if o and o.get("emp") == emp:
            return str(o["id"])
        existants = {x.get("name"): x for x in await self.client.req("GET", "/access_policies/schedules") or []
                     if isinstance(x, dict)}
        if nom in existants:
            await self.client.req("PUT", f"/access_policies/schedules/{existants[nom]['id']}",
                                  json={"name": nom, "week_schedule": sem})
            sid = str(existants[nom]["id"])
        else:
            r = await self.client.req("POST", "/access_policies/schedules", json={"name": nom, "week_schedule": sem})
            if not isinstance(r, dict) or not r.get("id"):
                raise UnifiErreur("CREATION", "Horaires non créés.")
            sid = str(r["id"])
        self.objets[nom] = {"id": sid, "emp": emp}
        return sid

    # ───────── retrait ─────────
    async def _retirer(self, cle: str, etat: str, message: str) -> None:
        """Code retiré du compte UniFi et politiques « HA · » enlevées (le compte UniFi reste)."""
        e = self.etat.get(cle) or {}
        uid = e.get("uid")
        try:
            if e.get("vid"):
                await self._supprimer_visiteur(cle)  # départ : la fiche de visiteur (et son code) disparaît
                e["pin_pose"] = False
            if uid and e.get("pin_pose"):
                try:
                    await self.client.req("DELETE", f"/users/{uid}/pin_codes")
                except UnifiErreur as err:
                    if not compte_absent(err):
                        raise
                e["pin_pose"] = False
            if uid and e.get("pol"):
                try:
                    await self._assigner(uid, None)
                except UnifiErreur as err:
                    if not compte_absent(err):
                        raise
                    # compte supprimé dans UniFi : rien à retirer, il sera retrouvé ou recréé à la prochaine pose
                    e["uid"] = None
                e["pol"] = None
        except UnifiErreur as err:
            self._echec(cle, err)
            return
        self._noter(cle, etat, message, pin_pose=False, pol=None, pin_h=None)

    # ───────── tour complet ─────────
    async def reconcilier(self) -> None:
        """Tour complet. Demandé pendant un tour (ou pendant une pose) : refait juste après, jamais perdu."""
        self._encore = True
        if self._tour_en_cours:
            return
        self._tour_en_cours = True
        try:
            while self._encore:
                self._encore = False
                await self._un_tour()
        finally:
            self._tour_en_cours = False
            async_dispatcher_send(self.hass, SIGNAL_CLAVIER)  # console injoignable, rôles pas chargés : montrés aussi
            if self.erreur == INJOIGNABLE:
                # console en panne : nouvel essai rapproché (un ancien code ne doit pas rester valable longtemps)
                self.mgr.clavier_bientot(RELANCE_PANNE)

    async def _un_tour(self) -> None:
        async with self._lock:
            if not self.droits_prets():
                self.erreur = "Module Rôles et accès pas encore chargé"
                return
            self.erreur = None
            try:
                await self._verifier_objets()
            except UnifiErreur as err:
                if not err.joignable:
                    self.erreur = INJOIGNABLE
                    return
                _LOGGER.warning("Objets « HA · » non vérifiés (%s)", err.code)
            personnes = {p["key"]: p for p in self.mgr.persons()}
            for cle in sorted(set(personnes) | set(self.etat)):
                p = personnes.get(cle)
                e = self.etat.get(cle) or {}
                rec = self.mgr.codes.get(cle)
                try:
                    if p is not None and not await self._suivre_lien(cle):
                        continue
                    e = self.etat.get(cle) or {}
                    if p is None:
                        partage = e.get("uid") and any(
                            k != cle and k in personnes and x.get("uid") == e.get("uid") for k, x in self.etat.items())
                        if partage:
                            # fiche renommée (ex. alias changé) : le même compte UniFi sert à la nouvelle clé,
                            # rien n'y est retiré ; l'ancienne fiche est simplement oubliée
                            self.etat.pop(cle, None)
                        elif e.get("pin_pose") or e.get("pol") or e.get("vid"):
                            await self._retirer(cle, INACTIF, "personne retirée")
                        continue
                    d = await self.droit(p)
                    if not await self._creer_si_demande(cle, p, d):
                        continue
                    e = self.etat.get(cle) or {}
                    if e.get("cree") and e.get("uid") and not e.get("invite") and d.get("autorise"):
                        # 1.5.3 : invitation pas encore partie (refusée par la console, ou compte d'avant) : nouvel
                        # essai sans attendre que la personne tape son code (au plus toutes les 6 h)
                        await self._inviter(cle, p, str(e["uid"]))
                        e = self.etat.get(cle) or {}
                    if not has_code(rec):
                        msg = ((MSG_CREE_SANS_INVITATION_ATTENTE if isinstance(e.get("invite_echec"), dict)
                                else MSG_CREE_ATTENTE)
                               if self.liens.get(cle) == LIEN_CREER and e.get("cree") and e.get("uid") else "")
                        if e.get("pin_pose") or e.get("pol") or e.get("vid") or e.get("etat") != SANS_CODE or e.get("message") != msg:
                            await self._retirer(cle, SANS_CODE, msg)
                        continue
                    if not d["autorise"]:
                        if e.get("pin_pose") or e.get("pol") or e.get("vid") or e.get("etat") != INACTIF \
                                or e.get("message") != (d.get("raison") or ""):
                            await self._retirer(cle, INACTIF, d.get("raison") or "")
                        continue
                    if e.get("pin_h") != rec.get("h") or not e.get("pin_pose"):
                        # code changé (ici refusé par le clavier, ou sur l'autre Home Assistant) ou jamais posé :
                        # l'ancien code ne doit plus ouvrir
                        refuse = rec.get("h") in (e.get("refus_h"), e.get("bloque_h"))
                        etat, msg = (REFUSE, e.get("message") or "") if refuse else (
                            A_FAIRE, "Taper son code une fois sur un écran d'ici.")
                        if e.get("pin_pose") or e.get("pol") or e.get("vid"):
                            await self._retirer(cle, etat, msg)
                        elif e.get("etat") != etat or (etat == A_FAIRE
                                                        and e.get("message") not in (msg, MSG_CHANGE, MSG_CREE,
                                                                                     MSG_CREE_SANS_INVITATION)):
                            self._noter(cle, etat, msg)
                        continue
                    if e.get("pin_pose") and e.get("vid"):
                        # 1.5.5 : fiche de visiteur gardée à jour (portes, horaires, date de fin, prolongation)
                        if await self._fiche_visiteur(cle, p, d, creer=False) is None:
                            # supprimée à la main dans UniFi : le code n'y est plus, le retaper une fois
                            self._noter(cle, A_FAIRE, "Taper son code une fois sur un écran d'ici.",
                                        pin_pose=False, pin_h=None)
                        elif e.get("etat") != ACTIF:
                            self._noter(cle, ACTIF, "")
                        continue
                    if e.get("pin_pose") and e.get("uid"):
                        pol = await self._politique(cle, d)
                        if pol != e.get("pol") or e.get("etat") != ACTIF or pol in self._disparus:
                            try:
                                autres = await self._assigner(e["uid"], pol)
                            except UnifiErreur as err:
                                if not compte_absent(err):
                                    raise
                                # compte supprimé dans UniFi : le code n'y est plus, il faut le retaper une fois
                                self._noter(cle, A_FAIRE, "Taper son code une fois sur un écran d'ici.",
                                            uid=None, pin_pose=False, pol=None, pin_h=None)
                                continue
                            self._noter(cle, ACTIF, "", pol=pol, autres=autres)
                except UnifiErreur as err:
                    self._echec(cle, err)
                    if not err.joignable:
                        break
            if self.erreur is None:
                await self._relever(set(personnes))
                await self._lire_comptes()
                await self._alerter_a_relier()
            self.derniere = time.time()
            if self.erreur is None:
                self._disparus.clear()
            await self._sauver()

    async def _relever(self, cles: set[str]) -> None:
        """Ce que UniFi Access a vraiment pour chaque compte relié (lecture seule, pour le diagnostic) : compte présent,
        code PIN posé ou non, noms de ses droits. Jamais le code ni son empreinte UniFi."""
        for cle in sorted(cles):
            e = self.etat.get(cle)
            if e and e.get("vid"):
                await self._relever_visiteur(e)
                continue
            if not e or not e.get("uid"):
                continue
            vu: dict[str, Any] = {"t": round(time.time())}
            try:
                u = await self.client.req("GET", f"/users/{e['uid']}")
                vu["compte"] = isinstance(u, dict)
                if isinstance(u, dict):
                    vu["statut"] = str(u.get("status") or "")
                    vu["code_pin"] = pin_present(u)
                    vu["email"] = bool(u.get("user_email"))          # présente ou non, jamais l'adresse
                    vu["email_statut"] = str(u.get("email_status") or "")
                    vu["arrivee"] = bool(u.get("onboard_time"))
                    if vu["email_statut"].upper() == "VERIFIED":
                        e.pop("invite_echec", None)  # invitation acceptée (renvoyée à la main) : plus rien à faire
                pols = await self.client.req("GET", f"/users/{e['uid']}/access_policies",
                                             params={"only_user_policies": "true"})
                vu["droits"] = sorted(str(x.get("name") or "?") for x in (pols if isinstance(pols, list) else [])
                                      if isinstance(x, dict))
            except UnifiErreur as err:
                if not err.joignable:
                    return
                if compte_absent(err):
                    vu["compte"] = False
                else:
                    vu["erreur"] = f"{err.code} ({err.etape})"
            e["unifi"] = vu

    async def _relever_visiteur(self, e: dict[str, Any]) -> None:
        vu: dict[str, Any] = {"t": round(time.time()), "type": "visiteur"}
        try:
            v = await self.client.req("GET", f"/visitors/{e['vid']}")
            vu["compte"] = isinstance(v, dict)
            if isinstance(v, dict):
                vu["statut"] = str(v.get("status") or "")
                vu["code_pin"] = pin_present(v)
                vu["portes"] = len(v.get("resources") or []) if isinstance(v.get("resources"), list) else None
                fin = _entier(v.get("end_time"))
                vu["fin"] = _iso(fin) if fin else None
        except UnifiErreur as err:
            if not err.joignable:
                return
            vu["compte"] = False if compte_absent(err) else None
            if not compte_absent(err):
                vu["erreur"] = f"{err.code} ({err.etape})"
        e["unifi"] = vu

    def diagnostic(self) -> dict[str, Any]:
        """Tout l'état du clavier, sans code ni empreinte ni identifiant : capteur de diagnostic et journal."""
        noms = {p["key"]: p["nom"] for p in self.mgr.persons()}
        personnes = {}
        for cle in sorted(set(noms) | set(self.etat)):
            e = self.etat.get(cle) or {}
            i = self.info(cle)
            personnes[cle] = {
                "nom": noms.get(cle, "(fiche retirée)"), "etat": i["etat"], "libelle": i["libelle"],
                "message": i["message"], "compte_unifi": bool(e.get("uid")), "code_pose": bool(e.get("pin_pose")),
                "visiteur_unifi": bool(e.get("vid")),
                "regle": e.get("pol") or "", "autres_droits": bool(e.get("autres")),
                "cree_par_ha": bool(e.get("cree")), "invitation": _iso(e.get("invite_t")),
                "invitation_a_renvoyer": ({"code": e["invite_echec"].get("code") or "",
                                           "depuis": _iso(e["invite_echec"].get("premier")),
                                           "dernier_essai": _iso(e["invite_echec"].get("t"))}
                                          if isinstance(e.get("invite_echec"), dict) else None),
                "suspendu": self._suspendu(cle), "depuis": _iso(e.get("t")),
                "dernier_refus": ({**e["dernier_refus"], "t": _iso(e["dernier_refus"].get("t"))}
                                  if isinstance(e.get("dernier_refus"), dict) else None),
                "vu_dans_unifi": ({**e["unifi"], "t": _iso(e["unifi"].get("t"))}
                                  if isinstance(e.get("unifi"), dict) else None),
                "liaison": self.type_lien(cle),
                "invitation_statut": self._statut_invitation(e),
                "nom_dans_unifi": next((c["nom"] for c in self.comptes if c.get("id") == e.get("uid")), None)
                if e.get("uid") else None,
            }
        return {"lieu": self.lieu, "console": self.erreur or "joignable", "dernier_tour": _iso(self.derniere),
                "portes": len(self.portes), "objets_ha": sorted(self.objets), "personnes": personnes,
                "comptes_lus": _iso(self.comptes_t), "a_relier": self.a_relier()}

    @staticmethod
    def _statut_invitation(e: dict[str, Any]) -> str | None:
        """Compte créé par Home Assistant : « acceptee » (adresse vérifiée dans UniFi), « envoyee », « refusee »
        (la console n'a pas envoyé le mail), « pas_envoyee ». None pour un compte qui existait déjà."""
        if not e.get("cree") or not e.get("uid"):
            return None
        vu = e.get("unifi")
        if isinstance(vu, dict) and str(vu.get("email_statut") or "").upper() == "VERIFIED":
            return "acceptee"
        if isinstance(e.get("invite_echec"), dict):
            return "refusee"
        if e.get("invite"):
            return "envoyee"
        return "pas_envoyee"

    # ───────── comptes à relier (1.5.0) ─────────
    def type_lien(self, cle: str) -> str:
        lien = self.liens.get(cle)
        return {None: "automatique", LIEN_CREER: "créer un compte", LIEN_AUCUN: "ne pas relier",
                LIEN_VISITEUR: "code au clavier seulement"}.get(lien, "choisi")

    async def _lire_comptes(self) -> None:
        """Liste des comptes UniFi (lecture seule), résumée : jamais d'adresse ni de code gardés."""
        try:
            tous = await self.client.liste("/users")
        except UnifiErreur as err:
            _LOGGER.debug("Comptes UniFi non lus (%s)", err.code)
            return
        self.comptes = [r for r in (resume_compte(u) for u in tous) if r is not None]
        self.comptes_t = time.time()

    def a_relier(self) -> list[dict[str, Any]]:
        """Personnes sans compte choisi dont le clavier ne marche pas faute de compte (aucun compte trouvé, ou
        compte refusé par UniFi), avec leurs comptes candidats. Jamais d'adresse ni de code."""
        if not self.comptes_t:
            return []
        out = []
        for p in self.mgr.persons():
            cle = p["key"]
            e = self.etat.get(cle) or {}
            etat = self.info(cle)["etat"]
            if self.liens.get(cle) == LIEN_CREER:
                # « Créer un compte » choisi : suivi jusqu'à ce que le code marche (adresse manquante, compte créé et
                # invitation envoyée, ou refus de UniFi), sans autre compte proposé
                if etat not in (ACTIF, INACTIF):
                    out.append({"cle": cle, "nom": p["nom"], "etat": etat, "message": e.get("message") or "",
                                "adresse_reglee": bool(self.email_de(cle, p)), "creation": True,
                                "compte_cree": bool(e.get("uid")), "candidats": []})
                continue
            if cle in self.liens:
                continue
            # compte en service qui marche, ou pas encore essayé : rien à relier. Un compte qui a refusé le code
            # (même remis « à faire » par un redémarrage) reste proposé.
            if etat in (INACTIF, SANS_CODE) or (e.get("uid") and etat != REFUSE
                                                 and not (etat == A_FAIRE and e.get("dernier_refus"))):
                continue
            out.append({"cle": cle, "nom": p["nom"], "etat": etat, "message": e.get("message") or "",
                        "adresse_reglee": bool(self.email_de(cle, p)), "creation": False, "compte_cree": False,
                        "candidats": candidats(cle, p["nom"], self.alias_de(cle, p), self.comptes, self.pris(cle),
                                               e.get("uid"))})
        return out

    async def _alerter_a_relier(self) -> None:
        """Un compte UniFi ressemble à une personne à relier : une alerte aux administrateurs, une seule fois par
        couple personne / compte (gardé même après un redémarrage)."""
        deja = set(self.alertes_relier)
        for x in self.a_relier():
            nouveaux = [c for c in x["candidats"] if c["ressemble"] and not c["actuel"]
                        and f"{x['cle']}|{c['id']}" not in deja]
            if not nouveaux:
                continue
            for c in nouveaux:
                self.alertes_relier.append(f"{x['cle']}|{c['id']}")
            noms = ", ".join(f"« {c['nom']} »" for c in nouveaux)
            pluriel = "s" if len(nouveaux) > 1 else ""
            await self.mgr._alert(  # noqa: SLF001
                f"🔗 Clavier {self.lieu} : {x['nom']} n'a pas encore de compte UniFi qui marche. Compte{pluriel} "
                f"UniFi qui pourrai{'en' if pluriel else ''}t être le sien : {noms}. Pour choisir : tableau Admin "
                "(« Comptes UniFi à relier »), ou Paramètres › Appareils et services › Codes d'accès › Configurer.")
        self.alertes_relier = self.alertes_relier[-ALERTES_MAX:]

    async def verifier_compte(self, uid: str) -> dict[str, Any] | None:
        """Compte UniFi lu à l'instant (lecture seule) : résumé, ou None s'il n'existe pas."""
        try:
            u = await self.client.req("GET", f"/users/{uid}")
        except UnifiErreur as err:
            if compte_absent(err):
                return None
            raise
        return resume_compte(u) if isinstance(u, dict) else None

    def etats(self) -> list[dict[str, Any]]:
        out = []
        for p in self.mgr.persons():
            out.append({"cle": p["key"], "nom": p["nom"], "user_id": p.get("user_id"), **self.info(p["key"])})
        return out


def _entier(v: Any) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _iso(t: Any) -> str | None:
    return dt_util.as_local(dt_util.utc_from_timestamp(float(t))).isoformat(timespec="seconds") if t else None
