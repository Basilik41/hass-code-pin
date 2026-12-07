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
    CONF_UA_EMAILS,
    CONF_UA_HOTE,
    CONF_UA_LIEU,
    CONF_UA_PORTES,
    CONF_UA_SSL,
    DEFAULT_LINK_NAME,
    DEFAULT_NOTIFY,
    DEFAULT_TABLET,
    DOMAIN,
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


class CodePinOptions(OptionsFlow):
    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._portes: list[dict] = []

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
                              CONF_UA_CLE: cle if hote else ""}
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
                return self.async_create_entry(data={**self._data, CONF_UA_PORTES: portes})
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
