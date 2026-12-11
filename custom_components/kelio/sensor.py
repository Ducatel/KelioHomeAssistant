"""Kelio sensor entities: weekly agenda and last update."""

from __future__ import annotations

import json
import logging
from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .binary_sensor import KelioEntityBase
from .const import DOMAIN, WEEK_CURRENT, WEEK_NEXT

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            KelioAgendaSensor(coordinator, entry, WEEK_CURRENT, "current_week_agenda"),
            KelioAgendaSensor(coordinator, entry, WEEK_NEXT, "next_week_agenda"),
            KelioLastUpdateSensor(coordinator, entry),
        ]
    )


class KelioAgendaSensor(KelioEntityBase, SensorEntity):
    """Week agenda (attributes `agenda` and `agenda_json`)."""

    def __init__(self, coordinator, entry: ConfigEntry, label: str, translation_key: str) -> None:
        super().__init__(coordinator, entry)
        self._label = label
        self._attr_translation_key = translation_key
        self._attr_unique_id = f"{entry.entry_id}_{label}_agenda"
        self._attr_icon = "mdi:calendar-week"

    @property
    def native_value(self) -> str | None:
        """Monday of the covered week, or None while there is no data."""
        week = self.week_data
        return week.get("monday") if week else None

    @property
    def week_data(self) -> dict | None:
        return (self.coordinator.data or {}).get("weeks", {}).get(self._label)

    @property
    def extra_state_attributes(self) -> dict:
        week = self.week_data or {}
        agenda = week.get("agenda") or []
        return {
            "agenda": agenda,
            "agenda_json": json.dumps(agenda, ensure_ascii=False) if agenda else None,
            "updated": week.get("updated"),
        }


class KelioLastUpdateSensor(KelioEntityBase, SensorEntity):
    """Timestamp of the last successful Kelio cycle."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "last_update"

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_last_update"
        self._attr_icon = "mdi:clock-check"

    @property
    def available(self) -> bool:
        """Stay available during failures: it is the health sensor."""
        return True

    @property
    def native_value(self) -> datetime | None:
        raw = (self.coordinator.data or {}).get("last_update")
        return datetime.fromisoformat(raw) if raw else None

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "consecutive_failures": self.coordinator.consecutive_failures,
        }
