"""Capteur de diagnostic du clavier UniFi Access : état de chaque personne, dernier refus et ce que la console a
vraiment (compte, code posé ou non, droits). Jamais de code, d'empreinte ni d'adresse e-mail. Seule la liste
« a_relier » (personnes sans compte UniFi qui marche) donne l'identifiant UniFi des comptes candidats, pour le bouton
« Relier » du tableau Admin (action réservée aux administrateurs)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .clavier import ERREUR, REFUSE
from .unifi_access import INJOIGNABLE, SIGNAL_CLAVIER


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    mgr = entry.runtime_data
    if getattr(mgr, "clavier", None) is not None:
        async_add_entities([ClavierDiagnostic(entry, mgr)])


class ClavierDiagnostic(SensorEntity):
    """État : « ok », « injoignable », « en attente » ou « N refus » ; détail par personne en attributs."""

    _attr_should_poll = False
    _attr_has_entity_name = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:dialpad"
    _unrecorded_attributes = frozenset({"personnes", "objets_ha", "portes", "dernier_tour", "a_relier",
                                       "comptes_lus"})

    def __init__(self, entry: ConfigEntry, mgr: Any) -> None:
        self._mgr = mgr
        self._attr_unique_id = f"{entry.entry_id}_clavier_diagnostic"
        self._attr_name = f"Codes d'accès · clavier {mgr.clavier.lieu}"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_CLAVIER, self._maj))

    @callback
    def _maj(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> str:
        c = self._mgr.clavier
        if c.erreur == INJOIGNABLE:
            return "injoignable"
        if c.erreur:
            return "en attente"
        n = sum(1 for e in c.etat.values() if e.get("etat") in (REFUSE, ERREUR))
        return f"{n} refus" if n else "ok"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._mgr.clavier.diagnostic()
