"""Kelio integration setup."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_EMPLOYEE_NAME,
    DEFAULT_EMPLOYEE_NAME,
    DOMAIN,
    PLATFORMS,
    STORAGE_VERSION,
)
from .coordinator import KelioCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate to the current version: purge obsolete keys."""
    if entry.version > STORAGE_VERSION:
        return False
    if entry.version < STORAGE_VERSION:
        data = {
            k: v
            for k, v in entry.data.items()
            if not k.startswith(("browserless_", "llm_", "sms_"))
        }
        hass.config_entries.async_update_entry(entry, data=data, version=STORAGE_VERSION)
        _LOGGER.info("Kelio entry migrated to version %s", STORAGE_VERSION)
    if CONF_EMPLOYEE_NAME not in entry.data and CONF_EMPLOYEE_NAME not in entry.options:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_EMPLOYEE_NAME: DEFAULT_EMPLOYEE_NAME}
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Create the coordinator and the entities."""
    coordinator = KelioCoordinator(hass, entry)
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        # The coordinator (and its ClientSession) will not be kept: release it,
        # otherwise every setup retry (ConfigEntryNotReady) leaks a session.
        await coordinator.async_shutdown()
        raise

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the integration."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        coordinator: KelioCoordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.async_shutdown()
    return unload_ok


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the entry when the options change."""
    await hass.config_entries.async_reload(entry.entry_id)
