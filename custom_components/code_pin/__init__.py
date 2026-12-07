"""Codes d'accès : code personnel pour les actions protégées (portes, alarmes, vigilance…), tablettes murales,
synchronisation des codes avec l'autre Home Assistant."""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import voluptuous as vol
from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from . import websocket
from .const import CARD_URL, DOMAIN, SERVICE_RELIER, STORE_CODES, STORE_JOURNAL, STORE_VERSION
from .http import ClavierView, ExecView, SyncView
from .manager import CodeError, CodePin

_LOGGER = logging.getLogger(__name__)
PLATFORMS = ["sensor"]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
CARD_PATH = Path(__file__).parent / "frontend" / "code-pin-card.js"

type CodePinConfigEntry = ConfigEntry[CodePin]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    websocket.async_register(hass)
    hass.http.register_view(SyncView())
    hass.http.register_view(ExecView())
    hass.http.register_view(ClavierView())
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(CARD_PATH), True)])

    async def _relier(call: ServiceCall) -> dict:
        """« Relier » (tableau Admin) : une personne et un compte UniFi Access. Administrateurs seulement."""
        user = await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        if user is None or not user.is_admin:
            raise Unauthorized(context=call.context)
        m = websocket._mgr(hass)  # noqa: SLF001
        if m is None:
            raise ServiceValidationError("Module Codes d'accès non configuré.")
        try:
            return await m.relier_compte(user, call.data["personne"], call.data["compte"])
        except CodeError as err:
            raise ServiceValidationError(err.message) from err

    hass.services.async_register(DOMAIN, SERVICE_RELIER, _relier, schema=vol.Schema({
        vol.Required("personne"): vol.All(cv.string, vol.Length(min=1, max=64)),
        vol.Required("compte"): vol.All(cv.string, vol.Length(min=1, max=64)),
    }), supports_response=SupportsResponse.OPTIONAL)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: CodePinConfigEntry) -> bool:
    await _register_card(hass)
    mgr = CodePin(hass, entry)
    await mgr.async_start()
    entry.runtime_data = mgr
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_options_changed))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CodePinConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: CodePinConfigEntry) -> None:
    """Désinstallation : codes et journal effacés, carte retirée des ressources."""
    for key in (STORE_CODES, STORE_JOURNAL):
        await Store(hass, STORE_VERSION, key).async_remove()
    resources = getattr(hass.data.get(LOVELACE_DATA), "resources", None)
    if resources is not None and getattr(hass.data.get(LOVELACE_DATA), "resource_mode", None) == "storage":
        try:
            await resources.async_get_info()
            for r in list(resources.async_items()):
                if str(r.get("url", "")).split("?")[0] == CARD_URL:
                    await resources.async_delete_item(r["id"])
        except Exception:  # noqa: BLE001
            _LOGGER.warning("Ressource de la carte non retirée")


async def _options_changed(hass: HomeAssistant, entry: CodePinConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def _register_card(hass: HomeAssistant) -> None:
    """Déclare la carte comme ressource de tableau de bord (rechargée dès qu'elle change)."""
    path = CARD_PATH
    url = f"{CARD_URL}?v={await hass.async_add_executor_job(_file_hash, path)}"
    lovelace = hass.data.get(LOVELACE_DATA)
    resources = getattr(lovelace, "resources", None)
    if lovelace is not None and lovelace.resource_mode == "storage" and resources is not None:
        try:
            await resources.async_get_info()
            mine = [r for r in resources.async_items() if str(r.get("url", "")).split("?")[0] == CARD_URL]
            if not mine:
                await resources.async_create_item({"res_type": "module", "url": url})
            else:
                if mine[0].get("url") != url:
                    await resources.async_update_item(mine[0]["id"], {"res_type": "module", "url": url})
                for extra in mine[1:]:
                    await resources.async_delete_item(extra["id"])
            return
        except Exception:
            _LOGGER.exception("Ressource de la carte non enregistrée ; repli sur le chargement direct")
    if hass.data.setdefault(DOMAIN, {}).get("js_added"):
        return
    try:
        frontend.add_extra_js_url(hass, url)
        hass.data[DOMAIN]["js_added"] = True
    except KeyError:
        _LOGGER.debug("Interface non chargée : carte non injectée")


def _file_hash(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:10]
    except OSError:
        return "0"
