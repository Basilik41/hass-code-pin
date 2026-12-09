"""Clavier UniFi Access : règles pures (sans Home Assistant ni réseau).

Le code personnel tapé dans « Mon code » est posé sur le compte UniFi Access de la personne, pour le clavier d'une
porte (ex. le portail). Home Assistant ne garde jamais le code en clair : seule l'empreinte du code posé est notée,
pour savoir si le code du clavier est encore le bon.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date, datetime
from typing import Any

from .const import LIEN_AUCUN, LIEN_CREER, LIEN_VISITEUR

PREFIXE = "HA · "                     # objets UniFi créés par le module (politiques, horaires)
LIEU_DEFAUT = "Portail"               # nom du clavier (porte) sur ce site : « Portail », « Sellerie »…
NOM_TOUJOURS = f"{PREFIXE}{LIEU_DEFAUT} · toujours"
JOURS_UNIFI = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")  # 0 = lundi

# états affichés
ACTIF = "actif"           # code posé, droits posés
A_FAIRE = "a_faire"       # la personne doit taper son code une fois (ici)
REFUSE = "refuse"         # UniFi a refusé (code, compte…) : voir le message
INACTIF = "inactif"       # pas de droit au clavier (rôle, compte désactivé, fin de date)
SANS_CODE = "sans_code"   # la personne n'a pas encore de code
ERREUR = "erreur"         # UniFi injoignable : nouvel essai automatique

LIBELLES = {
    ACTIF: "actif", A_FAIRE: "à faire", REFUSE: "refusé par UniFi", INACTIF: "pas de clavier",
    SANS_CODE: "pas encore de code", ERREUR: "UniFi injoignable",
}


def normaliser(nom: Any) -> str:
    """« Élodie  Martin » → « elodie martin » (accents, casse et espaces ignorés)."""
    t = unicodedata.normalize("NFKD", str(nom or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def email_valide(adresse: Any) -> bool:
    """Adresse e-mail simple : un seul @, pas d'espace, de guillemet, de chevron ni de virgule."""
    a = str(adresse or "").strip()
    return len(a) <= 254 and bool(re.fullmatch(r"[^@\s\"'<>,;()]+@[^@\s\"'<>,;()]+\.[A-Za-z]{2,}", a))


def separer_nom(nom: str) -> tuple[str, str]:
    """Prénom et nom pour UniFi (le nom est obligatoire : « · » s'il n'y en a pas)."""
    mots = str(nom or "").split()
    if not mots:
        return "Sans nom", "·"
    if len(mots) == 1:
        return mots[0][:60], "·"
    return mots[0][:60], " ".join(mots[1:])[:60]


def nom_unifi(u: dict[str, Any]) -> str:
    full = u.get("full_name") or f"{u.get('first_name') or ''} {u.get('last_name') or ''}"
    return normaliser(str(full).replace("·", " "))


def trouver_compte(nom: str, alias: str | None, comptes: list[dict[str, Any]]) -> tuple[str | None, str]:
    """Compte UniFi d'une personne : (id, raison). Nom complet identique (ou l'alias réglé), sinon prénom seul s'il
    est unique. Plusieurs candidats : rien choisi (« plusieurs »)."""
    actifs = [u for u in comptes if str(u.get("status") or "ACTIVE").upper() != "DEACTIVATED" and u.get("id")]
    cible = normaliser(alias or nom)
    if not cible:
        return None, "aucun"
    exacts = [u for u in actifs if nom_unifi(u) == cible]
    if len(cible.split()) == 1 and not alias:
        # prénom seul côté Home Assistant : tous les comptes de ce prénom comptent (jamais le mauvais Léo)
        exacts = [u for u in actifs if nom_unifi(u).split()[:1] == [cible]]
        if len(exacts) == 1:
            return str(exacts[0]["id"]), "nom" if nom_unifi(exacts[0]) == cible else "prenom"
        return None, "plusieurs" if exacts else "aucun"
    if len(exacts) == 1:
        return str(exacts[0]["id"]), "nom"
    if len(exacts) > 1:
        return None, "plusieurs"
    if alias:
        return None, "aucun"
    # un seul des deux côtés n'a qu'un prénom (« Richard » ↔ « Richard Carlier ») : prénom identique et unique
    mots = cible.split()
    cands = []
    for u in actifs:
        nu = nom_unifi(u).split()
        if nu and nu[0] == mots[0] and (len(nu) == 1 or len(mots) == 1):
            cands.append(u)
    if len(cands) == 1:
        return str(cands[0]["id"]), "prenom"
    return None, "plusieurs" if cands else "aucun"


def semaine(plages: list[dict[str, Any]]) -> dict[str, list[dict[str, str]]]:
    """Horaires d'intervenant (jours 0 = lundi, « HH:MM ») → semaine UniFi. Une plage qui passe minuit est coupée
    en deux (soir du jour, matin du lendemain). Plages qui se chevauchent réunies."""
    jours: dict[int, list[tuple[int, int]]] = {j: [] for j in range(7)}
    for p in plages or []:
        d = _min(p["debut"])
        f = _min(p["fin"])
        for j in p["jours"]:
            if d < f:
                jours[j].append((d, f))
            else:
                jours[j].append((d, 1440))
                if f > 0:
                    jours[(j + 1) % 7].append((0, f))
    out: dict[str, list[dict[str, str]]] = {}
    for j, cr in jours.items():
        out[JOURS_UNIFI[j]] = [{"start_time": _hms(a), "end_time": _hms(b, fin=True)} for a, b in _reunir(cr)]
    return out


def semaine_toujours() -> dict[str, list[dict[str, str]]]:
    return {j: [{"start_time": "00:00:00", "end_time": "23:59:59"}] for j in JOURS_UNIFI}


def _min(t: str) -> int:
    h, m = str(t).split(":")[:2]
    return int(h) * 60 + int(m)


def _hms(m: int, fin: bool = False) -> str:
    if fin and m >= 1440:
        return "23:59:59"
    return f"{m // 60:02d}:{m % 60:02d}:00"


def _reunir(cr: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for a, b in sorted(cr):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def empreinte(objet: Any) -> str:
    """Empreinte stable d'un réglage (pour ne rien réécrire dans UniFi quand rien n'a changé)."""
    import json

    return hashlib.sha256(json.dumps(objet, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def droit_par_defaut(actif: bool) -> dict[str, Any]:
    """Sans module de rôles : toute personne reliée à un compte actif a le clavier, à toute heure."""
    if not actif:
        return {"autorise": False, "raison": "compte désactivé"}
    return {"autorise": True, "plages": [], "jusqu_au": None}


def lire_droit(d: Any) -> dict[str, Any]:
    """Droit renvoyé par le module de rôles, contrôlé : {autorise, plages, jusqu_au, raison}."""
    if not isinstance(d, dict) or not d.get("autorise"):
        raison = d.get("raison") if isinstance(d, dict) else None
        return {"autorise": False, "raison": str(raison or "pas de droit au clavier")[:120]}
    plages = []
    for p in d.get("plages") or []:
        try:
            jours = sorted({int(j) for j in p["jours"] if 0 <= int(j) <= 6})
            debut, fin = str(p["debut"]), str(p["fin"])
            if not jours or not re.match(r"^\d\d:\d\d$", debut) or not re.match(r"^\d\d:\d\d$", fin) or debut == fin:
                continue
            _min(debut), _min(fin)
        except (KeyError, TypeError, ValueError):
            continue
        plages.append({"jours": jours, "debut": debut, "fin": fin})
    if d.get("plages") and not plages:  # horaires illisibles : jamais « à toute heure » par erreur
        return {"autorise": False, "raison": "horaires illisibles"}
    jusqu = d.get("jusqu_au")
    try:
        jusqu = date.fromisoformat(str(jusqu)).isoformat() if jusqu else None
    except ValueError:
        return {"autorise": False, "raison": "date de fin illisible"}
    return {"autorise": True, "plages": plages, "jusqu_au": jusqu}


def encore_valable(droit: dict[str, Any], maintenant: datetime) -> bool:
    j = droit.get("jusqu_au")
    return bool(droit.get("autorise")) and not (j and maintenant.date() > date.fromisoformat(j))


def nom_horaires(cle: str) -> str:
    return f"{PREFIXE}Horaires · {cle}"


def nom_lieu(lieu: Any) -> str:
    """Nom du clavier, propre pour un nom d'objet UniFi (« Portail » par défaut)."""
    t = re.sub(r"[\x00-\x1f·]+", " ", str(lieu or "")).strip()
    return re.sub(r"\s+", " ", t)[:30] or LIEU_DEFAUT


def nom_toujours(lieu: Any = LIEU_DEFAUT) -> str:
    return f"{PREFIXE}{nom_lieu(lieu)} · toujours"


def nom_politique(cle: str | None, lieu: Any = LIEU_DEFAUT) -> str:
    return nom_toujours(lieu) if cle is None else f"{PREFIXE}{nom_lieu(lieu)} · {cle}"


def politique_voulue(cle: str, droit: dict[str, Any], lieu: Any = LIEU_DEFAUT) -> tuple[str, dict | None]:
    """(nom de la politique, semaine de ses horaires — None = la politique commune « toujours »)."""
    if droit.get("plages"):
        return nom_politique(cle, lieu), semaine(droit["plages"])
    return nom_politique(None, lieu), None


def refus_du_code(code: str | None, msg: str | None) -> bool:
    """Le refus vient-il du code lui-même (déjà pris, forme) ? Sinon : réglage (homonymes, droits…)."""
    return "PIN" in str(code or "").upper() or bool(re.search(r"\bpin\b", str(msg or ""), re.I))


def code_deja_pris(code: str | None, msg: str | None) -> bool:
    """UniFi refuse le code parce qu'il sert déjà (souvent : resté sur une fiche supprimée dans UniFi Access)."""
    c = str(code or "").upper()
    m = str(msg or "")
    pin = "PIN" in c or re.search(r"\bpin\b", m, re.I)
    return bool(pin and (re.search(r"EXIST|DUPLIC|USED", c) or re.search(r"exist|duplicate|already|in use", m, re.I)))


def message_refus(code: str | None, msg: str | None) -> str:
    """Refus de UniFi en clair, sans jamais recopier un code."""
    c = str(code or "").upper()
    m = str(msg or "")
    pin = "PIN" in c or re.search(r"\bpin\b", m, re.I)
    if c == "PIN_LONGUEUR" and m:
        return re.sub(r"\d{4,}", "…", m)[:200]  # longueur attendue par la console (1.5.5)
    if pin and (re.search(r"EXIST|DUPLIC|USED", c) or re.search(r"exist|duplicate|already|in use", m, re.I)):
        return "Ce code ne peut pas servir au clavier : choisissez-en un autre."
    if pin:
        return "Code refusé par le clavier (longueur ou forme) : choisissez-en un autre."
    if c in ("PLUSIEURS", "CREATION", "POLITIQUES_ILLISIBLES", "EMAIL_MANQUANT", "INVITATION",
             "COMPTE_RELIE_ABSENT", "COMPTE_DEJA_PRIS") and m:
        return re.sub(r"\d{4,}", "…", m)[:200]  # refus de Home Assistant lui-même : son message tel quel
    if "PERMISSION" in c or "AUTH" in c or "TOKEN" in c:
        return "Clé UniFi Access sans les droits nécessaires (utilisateurs, politiques)."
    if "SYSTEM" in c or "INTERNAL" in c or c in ("", "ERREUR"):
        # erreur interne de la console : rien à corriger côté personne ; le détail reste dans le diagnostic (Admin)
        return "La console UniFi n'a pas accepté le code pour l'instant. Un administrateur est prévenu."
    txt = re.sub(r"\d{4,}", "…", m)[:120]  # jamais de suite de chiffres (un code) dans un message
    return f"Refusé par UniFi ({c}{' : ' + txt if txt else ''})."


_ID_RE = re.compile(r"/(?=[A-Za-z-]*[0-9])[0-9A-Za-z-]{8,}(?=/|$)")  # segment d'au moins 8 car. avec un chiffre


def etape(methode: str, chemin: str) -> str:
    """« PUT /users/<uuid>/pin_codes » → « PUT /users/{id}/pin_codes » (jamais d'identifiant ni de corps)."""
    return f"{str(methode or '').upper()} {_ID_RE.sub('/{id}', str(chemin or '').split('?', 1)[0])}".strip()


def detail_refus(msg: Any) -> str:
    """Phrase de UniFi pour le journal et le diagnostic : sur une ligne, sans suite de chiffres (un code), 300 car."""
    t = re.sub(r"\s+", " ", str(msg or "")).strip()
    t = re.sub(r"[^\s@]+@[^\s@]+", "[adresse]", t)  # jamais d'adresse e-mail (texte d'erreur de la console)
    return re.sub(r"\d{4,}", "…", t)[:300]


def pin_present(u: Any) -> bool | None:
    """Le compte UniFi a-t-il un code PIN ? None = la console ne le dit pas (champ absent de sa réponse)."""
    if not isinstance(u, dict) or "pin_code" not in u:
        return None
    pc = u.get("pin_code")
    if isinstance(pc, dict):
        return bool(pc.get("token") or pc.get("pin_code") or pc.get("id"))
    return bool(pc)


# ───────── comptes UniFi à relier (1.5.0) ─────────
SPECIAUX = (LIEN_CREER, LIEN_AUCUN, LIEN_VISITEUR)
_ID_UNIFI = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
CANDIDATS_MAX = 10
_STATUTS = {"ACTIVE": "actif", "PENDING": "en attente", "DEACTIVATED": "désactivé"}


def id_unifi_valide(v: Any) -> bool:
    return isinstance(v, str) and bool(_ID_UNIFI.match(v))


def lire_liens(brut: Any) -> dict[str, str]:
    """Option « unifi_comptes » contrôlée : {clé de personne: identifiant UniFi, « créer » ou « ne pas relier »}."""
    out: dict[str, str] = {}
    if not isinstance(brut, dict):
        return out
    for k, v in brut.items():
        if isinstance(k, str) and re.fullmatch(r"[a-z0-9_]{1,64}", k) and (v in SPECIAUX or id_unifi_valide(v)):
            out[k] = v
    return out


def nom_affiche(u: dict[str, Any]) -> str:
    """Nom d'un compte UniFi tel qu'on le montre (« Julie · » → « Julie »)."""
    full = u.get("full_name") or f"{u.get('first_name') or ''} {u.get('last_name') or ''}"
    t = re.sub(r"[\x00-\x1f]+", " ", str(full)).replace("·", " ")
    return re.sub(r"\s+", " ", t).strip()[:80] or "(sans nom)"


def resume_compte(u: dict[str, Any]) -> dict[str, Any] | None:
    """Ce qu'on garde d'un compte UniFi : identifiant, nom, adresse oui/non, code oui/non, statut. Jamais l'adresse
    elle-même ni le code."""
    if not isinstance(u, dict) or not id_unifi_valide(str(u.get("id") or "")):
        return None
    return {"id": str(u["id"]), "nom": nom_affiche(u), "adresse": bool(u.get("user_email")),
            "code": pin_present(u), "statut": str(u.get("status") or "ACTIVE").upper(),
            "repere": str(u.get("employee_number") or "")[:40]}


def statut_lisible(statut: Any) -> str:
    s = str(statut or "").upper()
    return _STATUTS.get(s, s.lower() or "inconnu")


def libelle_compte(r: dict[str, Any]) -> str:
    """« Melledegestjulie — adresse : oui · code : non · actif » (liste déroulante des réglages)."""
    code = "?" if r.get("code") is None else ("oui" if r.get("code") else "non")
    t = (f"{r['nom']} — adresse : {'oui' if r.get('adresse') else 'non'} · code : {code} · "
         f"{statut_lisible(r.get('statut'))}")
    if str(r.get("repere") or "").startswith("ha-"):
        t += " · créé par Home Assistant"
    return t


def ressemble(cle: str, nom: str, alias: str | None, r: dict[str, Any]) -> bool:
    """Le compte UniFi ressemble-t-il à la personne ? Compte créé pour elle (« ha-<clé> »), ou un mot de son nom
    (3 lettres au moins) identique à un mot du compte, ou contenu dans le compte (4 lettres au moins : « julie »
    dans « Melledegestjulie »). Accents, casse et ponctuation ignorés."""
    if r.get("repere") and r.get("repere") == f"ha-{cle}"[:30]:
        return True
    mots = {m for m in (normaliser(nom).split() + normaliser(alias).split()) if len(m) >= 3}
    un = normaliser(r.get("nom"))
    mots_u = set(un.split())
    compact = un.replace(" ", "")
    return any(m in mots_u or (len(m) >= 4 and m in compact) for m in mots)


def candidats(cle: str, nom: str, alias: str | None, comptes: list[dict[str, Any]], pris: set[str],
              actuel: str | None = None) -> list[dict[str, Any]]:
    """Comptes UniFi proposés pour une personne : celui qu'elle a déjà (même en panne), puis ceux qui lui
    ressemblent. Jamais un compte désactivé ni un compte déjà relié à une autre personne."""
    out = []
    for r in comptes:
        if not r or r["id"] in pris or r.get("statut") == "DEACTIVATED":
            continue
        est_actuel = bool(actuel) and r["id"] == actuel
        res = ressemble(cle, nom, alias, r)
        if not (est_actuel or res):
            continue
        out.append({"id": r["id"], "nom": r["nom"], "adresse": bool(r.get("adresse")), "code": r.get("code"),
                    "statut": statut_lisible(r.get("statut")), "actuel": est_actuel, "ressemble": res,
                    "cree_par_ha": str(r.get("repere") or "").startswith("ha-")})
    out.sort(key=lambda c: (not c["actuel"], c["nom"].lower()))
    return out[:CANDIDATS_MAX]


def doublons(liens: dict[str, str], autres: dict[str, str] | None = None) -> list[tuple[str, str]]:
    """Comptes UniFi reliés à deux personnes : [(personne, personne)]. « autres » : comptes en service des
    personnes sans choix (relié automatiquement)."""
    vus: dict[str, str] = {}
    out = []
    for cle, uid in [*liens.items(), *(autres or {}).items()]:
        if not uid or uid in SPECIAUX:
            continue
        if uid in vus and vus[uid] != cle:
            out.append((vus[uid], cle))
        vus.setdefault(uid, cle)
    return out


def email_pour(emails: dict[str, str], cle: str, entity_id: Any, nom: Any) -> str | None:
    """Adresse réglée pour une personne : par sa clé, sa fiche Personne ou son nom (« aide_menagere »)."""
    from .pin import slug

    for k in (cle, str(entity_id or "").split(".", 1)[-1], slug(nom or "")):
        if k and emails.get(k):
            return emails[k]
    return None


_NOM_FAMILLE = re.compile(r"[^\W\d_](?:[^\W\d_]|[ '’-])*", re.UNICODE)


def nom_famille(v: Any) -> str | None:
    """Nom de famille saisi : lettres, espaces, apostrophes et traits d'union, 1 à 40 caractères. '' = aucun ;
    None = refusé."""
    t = re.sub(r"\s+", " ", str(v or "")).strip()
    if not t:
        return ""
    return t if len(t) <= 40 and _NOM_FAMILLE.fullmatch(t) else None


def regler_paire(texte: Any, cles: set[str], cle: str, valeur: str) -> str:
    """Option « une paire par ligne » : les lignes de la personne (par sa clé ou sa fiche) remplacées par
    « cle=valeur », les autres gardées telles quelles."""
    from .pin import slug

    garde = []
    for part in re.split(r"[\n,;]+", str(texte or "")):
        if not part.strip():
            continue
        k = part.split("=", 1)[0].strip()
        if "=" in part and slug(k.removeprefix("person.")) in cles:
            continue
        garde.append(part.strip())
    return "\n".join([*garde, f"{cle}={valeur}"])
