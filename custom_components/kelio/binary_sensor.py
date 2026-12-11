"""Kelio binary entities: per-week planning update detection."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, WEEK_CURRENT, WEEK_NEXT

_LOGGER = logging.getLogger(__name__)

WEEK_LABELS = {
    WEEK_CURRENT: "planning_current_week_updated",
    WEEK_NEXT: "planning_next_week_updated",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        KelioPlanningUpdatedBinarySensor(coordinator, entry, label) for label in WEEK_LABELS
    )


class KelioEntityBase(CoordinatorEntity):
    """Common base for the Kelio entities."""

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry
        # Required for translation_key names to resolve (Entity._name_internal).
        self._attr_has_entity_name = True
        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry.entry_id)},
            "name": "Kelio",
            "manufacturer": "Ducatel",
        }


class KelioPlanningUpdatedBinarySensor(KelioEntityBase, BinarySensorEntity):
    """True if the week planning was updated during the last cycle."""

    def __init__(self, coordinator, entry: ConfigEntry, label: str) -> None:
        super().__init__(coordinator, entry)
        self._label = label
        self._attr_translation_key = WEEK_LABELS[label]
        self._attr_unique_id = f"{entry.entry_id}_{label}_updated"
        self._attr_device_class = BinarySensorDeviceClass.UPDATE

    @property
    def week_data(self) -> dict[str, Any] | None:
        return (self.coordinator.data or {}).get("weeks", {}).get(self._label)

    @property
    def is_on(self) -> bool | None:
        week = self.week_data
        return bool(week["updated"]) if week else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        week = self.week_data or {}
        return {
            "monday": week.get("monday"),
            "last_update": (self.coordinator.data or {}).get("last_update"),
            # Raw diff of the last cycle: list of
            # {"date": ..., "before": day | None, "after": day | None}.
            # Meant to be consumed by user automations (see sample/).
            "changes": week.get("changes") or [],
        }
