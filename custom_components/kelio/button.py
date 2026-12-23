"""Button entities for Kelio."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .binary_sensor import KelioEntityBase
from .const import DOMAIN
from .coordinator import KelioCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Kelio button entities."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([KelioRefreshButton(coordinator, entry)])


class KelioRefreshButton(KelioEntityBase, ButtonEntity):
    """Button that requests an immediate Kelio data refresh."""

    def __init__(self, coordinator: KelioCoordinator, entry: ConfigEntry) -> None:
        """Initialize the refresh button."""
        super().__init__(coordinator, entry)
        self._attr_translation_key = "refresh"
        self._attr_unique_id = f"{entry.entry_id}_refresh"
        self._attr_icon = "mdi:refresh"

    async def async_press(self) -> None:
        """Request a refresh without waiting for the next scheduled interval."""
        await self.coordinator.async_request_refresh()
