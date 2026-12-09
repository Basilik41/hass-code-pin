"""Installation en un clic ; réglages dans les options."""
from __future__ import annotations

import re

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    LabelSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_ALARM_CODES,
    CONF_ALIASES,
    CONF_EXEMPT,
    CONF_LABEL,
    CONF_LINK_USERS,
    CONF_MODE,
    CONF_NOTIFY,
    CONF_PEER_TOKEN,
    CONF_PEER_URL,
    CONF_TABLET,
    CONF_UA_ALIAS,
    CONF_UA_CLE,
    CONF_UA_COMPTES,
    CONF_UA_EMAILS,
    CONF_UA_HOTE,
    CONF_UA_LIEU,
    CONF_UA_PORTES,
    CONF_UA_SSL,
    DEFAULT_LINK_NAME,
    DEFAULT_NOTIFY,
    DEFAULT_TABLET,
    DOMAIN,
    LIEN_AUCUN,
    LIEN_CREER,
    LIEN_VISITEUR,
    MODE_BLOCAGE,
    MODE_OBSERVATION,
)


class CodePinFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is not None:
            return self.async_create_entry(title="Codes d'accès", data={}, options={
                CONF_MODE: MODE_OBSERVATION, CONF_TABLET: DEFAULT_TABLET, CONF_NOTIFY: DEFAULT_NOTIFY})
        return self.async_show_form(step_id="user", data_schema=vol.Schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return CodePinOptions()


def _hote_suggere(hass) -> str:
    """Adresse de la console de l'intégration UniFi Access déjà installée (l'adresse seulement)."""
    for ce in hass.config_entries.async_entries("unifi_access"):
        h = ce.data.get("host")
        if isinstance(h, str) and h:
            return h
    return ""


def _alias_douteux(texte: Any) -> bool:
    """« richard=Richard Carlier » dans « Même personne sur l'autre Home Assistant » : c'est un nom UniFi (champ
    « Noms dans UniFi »), pas une personne (identifiant en minuscules, sans espace)."""
    for ligne in str(texte or "").splitlines():
        if "=" not in ligne:
            continue
        droite = ligne.split("=", 1)[1].strip()
        if droite and not re.fullmatch(r"[a-z0-9_.]+", droite):
            return True
    return False


def _emails_douteux(texte: Any) -> bool:
    """Chaque ligne « personne=adresse » : une seule adresse e-mail simple (sans espace, guillemet ni chevron)."""
    from .clavier import email_valide
    from .pin import parse_pairs

    lignes = [x for x in re.split(r"[\n,;]+", str(texte or "")) if x.strip()]
    paires = parse_pairs(texte)
    return len(paires) != len(lignes) or not all(email_valide(v) for v in paires.values())


def _personnes(hass, entry) -> list[dict[str, Any]]:
    """Personnes à relier : celles du module s'il tourne (comptes sans fiche compris), sinon les fiches Personne."""
    from .pin import slug

    mgr = getattr(entry, "runtime_data", None)
    if mgr is not None and hasattr(mgr, "persons"):
        return mgr.persons()
    return sorted(({"key": slug(st.entity_id.split(".", 1)[1]), "nom": st.name, "entity_id": st.entity_id}
                   for st in hass.states.async_all("person")), key=lambda p: p["nom"].lower())


def _champs(personnes: list[dict[str, Any]]) -> dict[str, str]:
    """Nom du champ (affiché tel quel) → clé de la personne. Homonymes départagés par la clé."""
    noms = [p["nom"] for p in personnes]
    return {(p["nom"] if noms.count(p["nom"]) == 1 else f"{p['nom']} ({p['key']})"): p["key"] for p in personnes}


class CodePinOptions(OptionsFlow):
    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._portes: list[dict] = []
        self._comptes: list[dict[str, Any]] | None = None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        o = dict(self.config_entry.options)
        if user_input is not None:
            url = (user_input.get(CONF_PEER_URL) or "").strip()
            tok = (user_input.get(CONF_PEER_TOKEN) or "").strip()
            hote = (user_input.get(CONF_UA_HOTE) or "").strip()
            cle = (user_input.get(CONF_UA_CLE) or "").strip() or o.get(CONF_UA_CLE) or ""  # vide = clé gardée
            if url and not url.startswith(("http://", "https://")):
                errors[CONF_PEER_URL] = "url"
            elif bool(url) != bool(tok):
                errors[CONF_PEER_TOKEN] = "pair_incomplet"
            elif hote and not cle:
                errors[CONF_UA_CLE] = "cle_manquante"
            elif _alias_douteux(user_input.get(CONF_ALIASES)):
                errors[CONF_ALIASES] = "alias_personne"
            elif _emails_douteux(user_input.get(CONF_UA_EMAILS)):
                errors[CONF_UA_EMAILS] = "email_invalide"
            if not errors:
                self._data = {**user_input, CONF_PEER_URL: url, CONF_PEER_TOKEN: tok, CONF_UA_HOTE: hote,
                              CONF_UA_CLE: cle if hote else "", CONF_UA_COMPTES: dict(o.get(CONF_UA_COMPTES) or {})}
                if not hote:  # clavier coupé : clé et portes oubliées
                    self._data.update({CONF_UA_CLE: "", CONF_UA_PORTES: []})
                    return self.async_create_entry(data=self._data)
                return await self.async_step_portes()
            o.update({k: v for k, v in user_input.items() if k != CONF_UA_CLE})
        users = [u for u in await self.hass.auth.async_get_users() if not u.system_generated and u.is_active]
        user_opts = [SelectOptionDict(value=u.id, label=u.name or u.id) for u in users]

        def sv(key: str) -> dict | None:
            v = o.get(key)
            return {"suggested_value": v} if v not in (None, "", []) else None

        schema = vol.Schema({
            vol.Required(CONF_MODE, default=o.get(CONF_MODE, MODE_OBSERVATION)): SelectSelector(SelectSelectorConfig(
                options=[SelectOptionDict(value=MODE_OBSERVATION, label="Observation : signaler seulement"),
                         SelectOptionDict(value=MODE_BLOCAGE, label="Blocage : annuler les commandes sans code")],
                mode=SelectSelectorMode.LIST)),
            vol.Optional(CONF_LABEL, description=sv(CONF_LABEL)): LabelSelector(),
            vol.Required(CONF_TABLET, default=o.get(CONF_TABLET, DEFAULT_TABLET)): TextSelector(),
            vol.Optional(CONF_EXEMPT, default=list(o.get(CONF_EXEMPT) or [])): SelectSelector(SelectSelectorConfig(
                options=user_opts, multiple=True, mode=SelectSelectorMode.DROPDOWN)),
            vol.Optional(CONF_LINK_USERS, default=list(o[CONF_LINK_USERS]) if CONF_LINK_USERS in o else [
                u.id for u in users if DEFAULT_LINK_NAME in (u.name or "").lower()]): SelectSelector(
                SelectSelectorConfig(options=user_opts, multiple=True, mode=SelectSelectorMode.DROPDOWN)),
            vol.Optional(CONF_NOTIFY, description=sv(CONF_NOTIFY)): TextSelector(),
            vol.Optional(CONF_ALIASES, description=sv(CONF_ALIASES)): TextSelector(TextSelectorConfig(multiline=True)),
            vol.Optional(CONF_ALARM_CODES, description=sv(CONF_ALARM_CODES)): TextSelector(
                TextSelectorConfig(multiline=True)),
            vol.Optional(CONF_PEER_URL, description=sv(CONF_PEER_URL)): TextSelector(
                TextSelectorConfig(type=TextSelectorType.URL)),
            vol.Optional(CONF_PEER_TOKEN, description=sv(CONF_PEER_TOKEN)): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            vol.Optional(CONF_UA_HOTE, description={"suggested_value": o.get(CONF_UA_HOTE)
                                                    or (None if CONF_UA_HOTE in o else _hote_suggere(self.hass))
                                                    or None}): TextSelector(),
            # jamais réaffichée : vide = clé déjà enregistrée gardée
            vol.Optional(CONF_UA_CLE): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            vol.Optional(CONF_UA_SSL, default=bool(o.get(CONF_UA_SSL, False))): BooleanSelector(),
            vol.Optional(CONF_UA_LIEU, description={"suggested_value": o.get(CONF_UA_LIEU) or "Portail"}): TextSelector(),
            vol.Optional(CONF_UA_ALIAS, description=sv(CONF_UA_ALIAS)): TextSelector(
                TextSelectorConfig(multiline=True)),
            vol.Optional(CONF_UA_EMAILS, description=sv(CONF_UA_EMAILS)): TextSelector(
                TextSelectorConfig(multiline=True)),
        })
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors,
                                    description_placeholders={"cle_enregistree": "oui" if o.get(CONF_UA_CLE)
                                                              else "non"})

    async def async_step_portes(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Clé essayée sur la console (lecture seule) puis choix des portes du clavier."""
        from .clavier import normaliser
        from .unifi_access import ClientAccess, UnifiErreur

        errors: dict[str, str] = {}
        if user_input is not None:
            portes = [p for p in user_input.get(CONF_UA_PORTES) or [] if p in {d["id"] for d in self._portes}]
            if not portes:
                errors[CONF_UA_PORTES] = "porte_manquante"
            else:
                self._data[CONF_UA_PORTES] = portes
                return await self.async_step_comptes()
        else:
            client = ClientAccess(self.hass, self._data[CONF_UA_HOTE], self._data[CONF_UA_CLE],
                                  bool(self._data.get(CONF_UA_SSL)))
            try:
                self._portes = await client.portes()
                await client.req("GET", "/access_policies")          # droit « politiques »
                await client.req("GET", "/users", params={"page_num": "1", "page_size": "1"})  # droit « utilisateurs »
            except UnifiErreur as err:
                errors["base"] = "ua_injoignable" if not err.joignable else (
                    "ua_droits" if err.http in (401, 403) else "ua_refus")
                return self.async_show_form(step_id="portes", data_schema=vol.Schema({}), errors=errors)
            if not self._portes:
                return self.async_show_form(step_id="portes", data_schema=vol.Schema({}),
                                            errors={"base": "ua_sans_porte"})
        avant = [p for p in self.config_entry.options.get(CONF_UA_PORTES) or [] if p in {d["id"] for d in self._portes}]
        defaut = avant or [d["id"] for d in self._portes
                           if any(m in normaliser(d.get("full_name") or d.get("name")) for m in ("portail", "gate"))]
        schema = vol.Schema({vol.Required(CONF_UA_PORTES, default=defaut): SelectSelector(SelectSelectorConfig(
            options=[SelectOptionDict(value=str(d["id"]), label=str(d.get("full_name") or d.get("name") or d["id"]))
                     for d in self._portes], multiple=True, mode=SelectSelectorMode.LIST))})
        return self.async_show_form(step_id="portes", data_schema=schema, errors=errors)

    async def async_step_comptes(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pour chaque personne : son compte UniFi Access (lu sur la console, lecture seule). Vide : automatique
        (même nom, ou « Noms dans UniFi »). Jamais deviné : rien n'est présélectionné sans compte déjà relié."""
        from .clavier import SPECIAUX, doublons, email_pour, libelle_compte, lire_liens, resume_compte, ressemble
        from .pin import parse_pairs, slug
        from .unifi_access import ClientAccess, UnifiErreur

        avant = lire_liens(self._data.get(CONF_UA_COMPTES))
        if self._comptes is None:
            client = ClientAccess(self.hass, self._data[CONF_UA_HOTE], self._data[CONF_UA_CLE],
                                  bool(self._data.get(CONF_UA_SSL)))
            try:
                self._comptes = [r for r in (resume_compte(u) for u in await client.liste("/users")) if r]
            except UnifiErreur:
                # comptes illisibles : choix déjà faits gardés tels quels, rien d'autre changé
                return self.async_create_entry(data={**self._data, CONF_UA_COMPTES: avant})
        comptes = self._comptes
        ids = {r["id"] for r in comptes}
        personnes = _personnes(self.hass, self.config_entry)
        champs = _champs(personnes)
        mgr = getattr(self.config_entry, "runtime_data", None)
        clav = getattr(mgr, "clavier", None)
        etat = clav.etat if clav is not None else {}
        alias = clav.alias if clav is not None else {}
        errors: dict[str, str] = {}
        placeholders = {"conflit": "", "sans_adresse": ""}
        emails = {slug(k.removeprefix("person.")): v.strip() for k, v in parse_pairs(self._data.get(CONF_UA_EMAILS)).items()}
        if user_input is not None:
            sans_adresse: list[str] = []
            liens: dict[str, str] = {}
            for champ, cle in champs.items():
                v = user_input.get(champ)
                if not v:
                    continue  # vide : automatique
                if v not in SPECIAUX and v not in ids:
                    errors[champ] = "compte_inconnu"
                    continue
                p = next(q for q in personnes if q["key"] == cle)
                if v == LIEN_CREER and not (e := etat.get(cle) or {}).get("uid") and not email_pour(
                        emails, cle, p.get("entity_id"), p.get("nom")):
                    # pas de compte local sans adresse : UniFi n'enverrait pas d'invitation
                    errors[champ] = "email_manquant"
                    sans_adresse.append(p["nom"])
                    continue
                liens[cle] = v
            # comptes en service des personnes laissées en automatique : un compte ne sert qu'à une personne
            autres = {cle: str(e["uid"]) for cle, e in etat.items()
                      if cle not in liens and e.get("uid") and cle in champs.values()}
            placeholders["sans_adresse"] = ", ".join(sans_adresse)
            dbl = doublons(liens, autres)
            if dbl and not errors:
                noms = {c: n for n, c in champs.items()}
                placeholders["conflit"] = ", ".join(f"{noms.get(a, a)} et {noms.get(b, b)}" for a, b in dbl)
                errors["base"] = "compte_pris"
            if not errors:
                # personnes retirées de Home Assistant : leur choix est gardé (elles peuvent revenir)
                garde = {k: v for k, v in avant.items() if k not in champs.values()}
                return self.async_create_entry(data={**self._data, CONF_UA_COMPTES: {**garde, **liens}})
        schema: dict = {}
        for champ, cle in champs.items():
            p = next(q for q in personnes if q["key"] == cle)
            al = alias.get(cle) or alias.get(str(p.get("entity_id") or "").split(".", 1)[-1])
            e = etat.get(cle) or {}
            proches = sorted((r for r in comptes if r["statut"] != "DEACTIVATED" and ressemble(cle, p["nom"], al, r)),
                             key=lambda r: r["nom"].lower())
            reste = sorted((r for r in comptes if r not in proches and (r["statut"] != "DEACTIVATED"
                                                                         or r["id"] in (avant.get(cle), e.get("uid")))),
                           key=lambda r: r["nom"].lower())
            opts = [SelectOptionDict(value=LIEN_CREER, label="Créer un compte UniFi pour cette personne"),
                    SelectOptionDict(value=LIEN_AUCUN, label="Ne pas relier (pas de clavier)"),
                    SelectOptionDict(value=LIEN_VISITEUR, label="Code au clavier seulement (visiteur UniFi, sans compte)")]
            opts += [SelectOptionDict(value=r["id"], label=("≈ " if r in proches else "") + libelle_compte(r))
                     for r in [*proches, *reste]]
            if user_input is not None:
                pre = user_input.get(champ)
            elif cle in avant and (avant[cle] in SPECIAUX or avant[cle] in ids):
                pre = avant[cle]
            elif e.get("uid") in ids and e.get("etat") == "actif":
                pre = e["uid"]  # compte déjà en service et qui marche
            else:
                pre = None  # jamais deviné
            schema[vol.Optional(champ, description={"suggested_value": pre} if pre else None)] = SelectSelector(
                SelectSelectorConfig(options=opts, mode=SelectSelectorMode.DROPDOWN))
        return self.async_show_form(step_id="comptes", data_schema=vol.Schema(schema), errors=errors,
                                    description_placeholders=placeholders)
