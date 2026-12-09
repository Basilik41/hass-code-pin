"""Diagnostic UniFi Access (1.5.4, administrateurs) : pourquoi la console refuse le code des comptes créés par l'API.

Constat du 09/12/2026 : sur un compte créé par l'API, la console répond « CODE_SYSTEM_ERROR » à l'invitation ET à la
pose du code, alors qu'un compte créé dans l'interface UniFi accepte le même appel avec la même clé.

Étapes, lancées une par une par un administrateur (commande « code_pin/diagnostic_unifi ») :
- comparer : forme des deux fiches (compte d'essai, compte qui marche), jamais une valeur personnelle ;
- code_genere : code tiré par la console posé sur le compte d'essai, retiré aussitôt s'il est accepté ;
- variantes : trois comptes d'essai sans droit, créés avec plus ou moins de champs, chacun essayé avec un code ;
- journal : le journal des passages est-il lisible avec la clé (dernier passage d'une personne) ;
- visiteur : un visiteur d'essai (10 min, aucune porte) accepte-t-il un code ? Supprimé dans la même étape ;
- nettoyer : code retiré, compte désactivé puis suppression tentée, pour les seuls comptes d'essai.

Règles : jamais de code, d'adresse, de nom ni de clé dans une réponse ou au journal ; un compte d'essai n'a aucun
droit d'accès, et un code accepté est retiré dans la même étape ; seuls les comptes d'essai sont modifiés.
"""
from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from .clavier import detail_refus

if TYPE_CHECKING:
    from .unifi_access import Clavier

_LOGGER = logging.getLogger(__name__)

ETAPES = ("comparer", "code_genere", "variantes", "journal", "visiteur", "nettoyer")
PRENOM_ESSAI = "Essai"
NOM_ESSAI = "Diagnostic HA"
# valeurs montrées telles quelles (états, types) ; tout autre texte est réduit à « texte (n) »
CLES_LISIBLES = {"status", "email_status", "type", "user_type", "source", "role", "status_desc", "auth_type",
                 "user_status", "identity_status", "onboarding_status", "sso_status", "state"}
PROFONDEUR = 3


def _resume(cle: str, v: Any, prof: int = 0) -> Any:
    """Forme d'une valeur sans rien de personnel : type, longueur, présence ; états lisibles."""
    if v is None:
        return "nul"
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return "nombre (0)" if v == 0 else "nombre"
    if isinstance(v, str):
        if not v:
            return "vide"
        if cle.lower() in CLES_LISIBLES and len(v) <= 40:
            return v
        return f"texte ({len(v)})"
    if isinstance(v, dict):
        if prof >= PROFONDEUR:
            return f"objet ({len(v)} clés)"
        return {str(k): _resume(str(k), x, prof + 1) for k, x in sorted(v.items(), key=lambda kv: str(kv[0]))}
    if isinstance(v, list):
        if not v:
            return "liste vide"
        return {"liste": len(v), "premier": _resume(cle, v[0], prof + 1)}
    return type(v).__name__


def _ecarts(a: Any, b: Any, chemin: str = "") -> list[str]:
    """Différences de forme entre la fiche d'essai (a) et la fiche qui marche (b)."""
    if isinstance(a, dict) and isinstance(b, dict) and "liste" not in a and "liste" not in b:
        out: list[str] = []
        for k in sorted(set(a) | set(b)):
            c = f"{chemin}.{k}" if chemin else k
            if k not in a:
                out.append(f"{c} : absent du compte d'essai (référence : {_court(b[k])})")
            elif k not in b:
                out.append(f"{c} : seulement dans le compte d'essai ({_court(a[k])})")
            else:
                out += _ecarts(a[k], b[k], c)
        return out
    if a != b:
        return [f"{chemin} : essai {_court(a)} / référence {_court(b)}"]
    return []


def _court(v: Any) -> str:
    s = str(v)
    return s if len(s) <= 120 else s[:117] + "…"


def _refus(err: Any) -> dict[str, Any]:
    return {"ok": False, "code": str(getattr(err, "code", "") or ""), "http": getattr(err, "http", 0),
            "detail": detail_refus(getattr(err, "msg", "")), "joignable": bool(getattr(err, "joignable", True))}


class Diagnostic:
    def __init__(self, clavier: Clavier) -> None:
        self.c = clavier

    # ───── comptes ─────
    def _compte_essai(self, personne: str) -> str | None:
        """Compte créé par Home Assistant pour la personne d'essai (« Créer son compte UniFi »)."""
        e = self.c.etat.get(personne) or {}
        return str(e["uid"]) if e.get("uid") and e.get("cree") else None

    def _reference(self) -> tuple[str, str] | None:
        """Un compte qui accepte les codes : code posé, non créé par Home Assistant."""
        for cle, e in self.c.etat.items():
            if e.get("uid") and e.get("pin_pose") and not e.get("cree"):
                return cle, str(e["uid"])
        return None

    async def _comptes_variantes(self) -> list[dict[str, Any]]:
        comptes = await self.c.client.liste("/users")
        return [u for u in comptes if str(u.get("first_name") or "") == PRENOM_ESSAI
                and str(u.get("last_name") or "").startswith(NOM_ESSAI) and u.get("id")]

    # ───── étapes ─────
    async def lancer(self, etape: str, personne: str) -> dict[str, Any]:
        from .unifi_access import UnifiErreur
        if etape not in ETAPES:
            return {"etape": etape, "erreur": "Étape inconnue."}
        try:
            async with self.c._lock:  # noqa: SLF001 — jamais en même temps qu'un tour de synchronisation
                res = await getattr(self, f"_{etape}")(personne)
        except UnifiErreur as err:
            if err.joignable:
                return {"etape": etape, "erreur": f"Refus de la console à l'étape {err.etape or '?'}.",
                        "refus": _refus(err)}
            return {"etape": etape, "erreur": "Console UniFi Access injoignable : réessayer dans un moment."}
        _LOGGER.info("Diagnostic UniFi « %s » terminé — clavier « %s »", etape, self.c.lieu)
        return {"etape": etape, **res}

    async def _comparer(self, personne: str) -> dict[str, Any]:
        uid = self._compte_essai(personne)
        ref = self._reference()
        if uid is None or ref is None:
            return {"erreur": "Il faut un compte d'essai créé par Home Assistant et un compte qui accepte les codes."}
        a = _resume("", await self.c.client.req("GET", f"/users/{uid}"))
        b = _resume("", await self.c.client.req("GET", f"/users/{ref[1]}"))
        pa = await self._politiques(uid)
        pb = await self._politiques(ref[1])
        return {"reference": ref[0], "essai": a, "fiche_reference": b, "ecarts": _ecarts(a, b),
                "droits_essai": pa, "droits_reference": pb}

    async def _politiques(self, uid: str) -> Any:
        from .unifi_access import UnifiErreur
        try:
            d = await self.c.client.req("GET", f"/users/{uid}/access_policies")
        except UnifiErreur as err:
            return _refus(err)
        return len(d) if isinstance(d, list) else _resume("", d)

    async def _essayer_code(self, uid: str) -> dict[str, Any]:
        """Code tiré par la console, posé puis retiré aussitôt s'il est accepté. Le code n'est jamais renvoyé."""
        from .unifi_access import UnifiErreur
        out: dict[str, Any] = {}
        try:
            pin = await self.c.client.req("POST", "/credentials/pin_codes")
        except UnifiErreur as err:
            if not err.joignable:
                raise
            return {"tirage": _refus(err)}
        if not isinstance(pin, str) or not pin.isdigit():
            return {"tirage": {"ok": False, "code": "FORME", "detail": "La console n'a pas renvoyé de code."}}
        out["tirage"] = {"ok": True, "chiffres": len(pin)}
        try:
            await self.c.client.req("PUT", f"/users/{uid}/pin_codes", json={"pin_code": pin})
            out["pose"] = {"ok": True}
        except UnifiErreur as err:
            if not err.joignable:
                raise
            out["pose"] = _refus(err)
        if out["pose"].get("ok"):
            try:
                await self.c.client.req("DELETE", f"/users/{uid}/pin_codes")
                out["retrait"] = {"ok": True}
            except UnifiErreur as err:
                out["retrait"] = _refus(err)
        del pin
        return out

    async def _code_genere(self, personne: str) -> dict[str, Any]:
        uid = self._compte_essai(personne)
        if uid is None:
            return {"erreur": "Pas de compte d'essai créé par Home Assistant pour cette personne."}
        return await self._essayer_code(uid)

    async def _variantes(self, personne: str) -> dict[str, Any]:
        """Trois comptes sans droit : noms seuls ; + date d'arrivée ; + date d'arrivée et numéro d'employé."""
        from .unifi_access import UnifiErreur
        existants = await self._comptes_variantes()
        if existants:
            return {"erreur": f"{len(existants)} compte(s) d'essai déjà là : lancer « nettoyer » d'abord."}
        corps = {
            "A_noms_seuls": {},
            "B_avec_arrivee": {"onboard_time": int(time.time())},
            "C_comme_le_module": {"onboard_time": int(time.time()), "employee_number": "ha-diagnostic"},
        }
        out: dict[str, Any] = {}
        for nom, extra in corps.items():
            r: dict[str, Any] = {}
            try:
                u = await self.c.client.req("POST", "/users", json={
                    "first_name": PRENOM_ESSAI, "last_name": f"{NOM_ESSAI} {nom[0]}", **extra})
                uid = str(u["id"]) if isinstance(u, dict) and u.get("id") else None
                r["creation"] = {"ok": bool(uid)}
            except UnifiErreur as err:
                if not err.joignable:
                    raise
                r["creation"] = _refus(err)
                uid = None
            if uid:
                r["fiche"] = _resume("", await self.c.client.req("GET", f"/users/{uid}"))
                r.update(await self._essayer_code(uid))
            out[nom] = r
        return {"variantes": out}

    async def _visiteurs_essai(self) -> list[dict[str, Any]]:
        vis = await self.c.client.req("GET", "/visitors")
        vis = vis if isinstance(vis, list) else []
        return [v for v in vis if isinstance(v, dict) and str(v.get("first_name") or "") == PRENOM_ESSAI
                and str(v.get("last_name") or "").startswith(NOM_ESSAI) and v.get("id")]

    async def _supprimer_visiteur(self, vid: str) -> dict[str, Any]:
        from .unifi_access import UnifiErreur
        try:
            await self.c.client.req("DELETE", f"/visitors/{vid}", params={"is_force": "true"})
            return {"ok": True}
        except UnifiErreur as err:
            if not err.joignable:
                raise
            return _refus(err)

    async def _visiteur(self, personne: str) -> dict[str, Any]:
        """Visiteur d'essai : 10 minutes, aucune porte ; code tiré par la console ; supprimé dans la même étape."""
        from .unifi_access import UnifiErreur
        out: dict[str, Any] = {}
        for v in await self._visiteurs_essai():  # reste d'un essai interrompu
            out.setdefault("anciens_supprimes", []).append(await self._supprimer_visiteur(str(v["id"])))
        maint = int(time.time())
        try:
            v = await self.c.client.req("POST", "/visitors", json={
                "first_name": PRENOM_ESSAI, "last_name": f"{NOM_ESSAI} V", "remarks": "Essai Home Assistant",
                "visit_reason": "Others", "start_time": maint, "end_time": maint + 600, "resources": []})
        except UnifiErreur as err:
            if not err.joignable:
                raise
            return {**out, "creation": _refus(err)}
        vid = str(v["id"]) if isinstance(v, dict) and v.get("id") else None
        out["creation"] = {"ok": bool(vid)}
        if not vid:
            return out
        try:
            out["fiche"] = _resume("", await self.c.client.req("GET", f"/visitors/{vid}"))
            try:
                pin = await self.c.client.req("POST", "/credentials/pin_codes")
            except UnifiErreur as err:
                if not err.joignable:
                    raise
                out["tirage"] = _refus(err)
                pin = None
            if isinstance(pin, str) and pin.isdigit():
                out["tirage"] = {"ok": True, "chiffres": len(pin)}
                try:
                    await self.c.client.req("PUT", f"/visitors/{vid}/pin_codes", json={"pin_code": pin})
                    out["pose"] = {"ok": True}
                    relu = await self.c.client.req("GET", f"/visitors/{vid}")
                    out["code_relu"] = bool(isinstance(relu, dict) and relu.get("pin_code"))
                except UnifiErreur as err:
                    if not err.joignable:
                        raise
                    out["pose"] = _refus(err)
                del pin
            elif "tirage" not in out:
                out["tirage"] = {"ok": False, "code": "FORME", "detail": "La console n'a pas renvoyé de code."}
        finally:
            out["suppression"] = await self._supprimer_visiteur(vid)
        return out

    async def _journal(self, personne: str) -> dict[str, Any]:
        from .unifi_access import UnifiErreur
        maint = int(time.time())
        try:
            d = await self.c.client.req("POST", "/system/logs", params={"page_num": "1", "page_size": "1"},
                                        json={"topic": "door_openings", "since": maint - 7 * 86400, "until": maint})
        except UnifiErreur as err:
            if not err.joignable:
                raise
            return {"lisible": False, **_refus(err)}
        hits = d.get("hits") if isinstance(d, dict) else d
        return {"lisible": True, "forme": _resume("", (hits or [None])[0] if isinstance(hits, list) else d)}

    async def _nettoyer(self, personne: str) -> dict[str, Any]:
        """Comptes d'essai seulement : code retiré, compte désactivé, suppression tentée (pour savoir si l'API
        la permet)."""
        from .unifi_access import UnifiErreur
        cibles = [(f"variante {str(u.get('last_name') or '')[-1:]}", str(u["id"]))
                  for u in await self._comptes_variantes()]
        uid = self._compte_essai(personne)
        if uid:
            cibles.append((f"compte d'essai de « {personne} »", uid))
        out: dict[str, Any] = {}
        try:
            for v in await self._visiteurs_essai():
                out[f"visiteur {str(v['id'])[:8]}"] = {"suppression": await self._supprimer_visiteur(str(v["id"]))}
        except UnifiErreur as err:
            if not err.joignable:
                raise
            out["visiteurs"] = _refus(err)
        for nom, u in cibles:
            r: dict[str, Any] = {}
            for etape, methode, chemin, corps in (
                    ("retrait_code", "DELETE", f"/users/{u}/pin_codes", None),
                    ("desactivation", "PUT", f"/users/{u}", {"status": "DEACTIVATED"}),
                    ("suppression", "DELETE", f"/users/{u}", None)):
                try:
                    await self.c.client.req(methode, chemin, json=corps)
                    r[etape] = {"ok": True}
                except UnifiErreur as err:
                    if not err.joignable:
                        raise
                    r[etape] = _refus(err)
            out[nom] = r
        if uid and (out.get(f"compte d'essai de « {personne} »") or {}).get("desactivation", {}).get("ok"):
            e = self.c.etat.setdefault(personne, {})
            e.update({"uid": None, "cree": False, "pin_h": None, "pin_pose": False, "pol": None})
            for k in ("invite", "invite_t", "invite_echec", "dernier_refus", "unifi", "bloque_h", "refus_h", "alerte"):
                e.pop(k, None)
            await self.c._sauver()  # noqa: SLF001
        return {"comptes": out}
