"""Tests for the Kelio refresh button."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.kelio.button import KelioRefreshButton, async_setup_entry
from custom_components.kelio.const import DOMAIN
from custom_components.kelio.coordinator import KelioCoordinator


@pytest.mark.asyncio
async def test_refresh_button_requests_coordinator_refresh():
    """Pressing the button must request a coordinator refresh."""
    coordinator = MagicMock(spec=KelioCoordinator)
    coordinator.async_request_refresh = AsyncMock()
    entry = MagicMock(spec=ConfigEntry)
    entry.entry_id = "test_entry_id"

    button = KelioRefreshButton(coordinator, entry)
    await button.async_press()

    coordinator.async_request_refresh.assert_awaited_once_with()
    assert button.unique_id == "test_entry_id_refresh"
    assert button.device_info["identifiers"] == {(DOMAIN, "test_entry_id")}


@pytest.mark.asyncio
async def test_setup_adds_refresh_button():
    """The button platform must register the refresh entity."""
    coordinator = MagicMock(spec=KelioCoordinator)
    hass = MagicMock(spec=HomeAssistant)
    hass.data = {DOMAIN: {"test_entry_id": coordinator}}
    entry = MagicMock(spec=ConfigEntry)
    entry.entry_id = "test_entry_id"
    add_entities = MagicMock()

    await async_setup_entry(hass, entry, add_entities)

    entities = add_entities.call_args.args[0]
    assert len(entities) == 1
    assert isinstance(entities[0], KelioRefreshButton)
