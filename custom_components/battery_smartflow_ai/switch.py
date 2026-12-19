"""Eifellayer: Schalter der Integration."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .long_term_storage import CONF_LONG_TERM_STORAGE_ENABLED


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    add_entities([LongTermStorageSwitch(entry, coordinator)])


class LongTermStorageSwitch(SwitchEntity):
    """Langzeitspeicher: sonst ungenutzten Akku laut Preisprognose vorladen."""

    _attr_has_entity_name = True
    _attr_translation_key = "long_term_storage_enabled"
    _attr_icon = "mdi:battery-clock-outline"

    def __init__(self, entry: ConfigEntry, coordinator) -> None:
        self._entry = entry
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_long_term_storage_enabled"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}}

    @property
    def available(self) -> bool:
        return self._coordinator.last_update_success

    @property
    def is_on(self) -> bool:
        return bool(self._entry.options.get(CONF_LONG_TERM_STORAGE_ENABLED, False))

    async def _store(self, value: bool) -> None:
        self.hass.config_entries.async_update_entry(
            self._entry, options={**self._entry.options, CONF_LONG_TERM_STORAGE_ENABLED: value},
        )
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs) -> None:
        await self._store(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._store(False)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._coordinator.async_add_listener(self.async_write_ha_state))
