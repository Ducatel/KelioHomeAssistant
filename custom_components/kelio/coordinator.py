"""Kelio DataUpdateCoordinator.

Full cycle through the native RPC client (kelio_rpc.py): login → planif
connection → per week validerOuverturePlanning/setPlanning/getIdSalaries/
getDatas → weekly agendas → diff against the previous agenda.

Only the agendas are stored (HA Store); change detection runs on the
agenda content. The raw changes are exposed on the data so the entities
(and, from there, user automations) can act on them — notification
delivery itself is delegated to Home Assistant automations.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .agenda_report import compare_agendas
from .const import (
    CONF_EMPLOYEE_NAME,
    CONF_KELIO_URL,
    CONF_PASSWORD,
    CONF_SCAN_HOURS,
    CONF_USERNAME,
    CONF_WEEKS_AHEAD,
    DEFAULT_EMPLOYEE_NAME,
    DEFAULT_SCAN_HOURS,
    DEFAULT_WEEKS_AHEAD,
    DOMAIN,
    STORAGE_VERSION,
    STORE_KEY_AGENDA,
    WEEK_CURRENT,
    WEEK_NEXT,
)
from .kelio_rpc import KelioAuthError, KelioRpcClient, KelioRpcError, monday_of

_LOGGER = logging.getLogger(__name__)


def storage_key(monday: date) -> str:
    """Storage key of a week's agenda: the Monday's ISO date.

    Keying by date (not by a relative label) guarantees the diff always
    compares the same week, including after the weekly rollover — a relative
    label like "semaineCourante" would diff last week against the new one and
    report the whole agenda as changed every Monday.
    """
    return monday.isoformat()


def entry_storage_key(entry_id: str) -> str:
    """Return a storage file key private to one config entry."""
    return f"{DOMAIN}_{entry_id}.json"


def prune_stale_agendas(
    agendas: dict[str, list], current_monday: date
) -> dict[str, list]:
    """Drop expired weeks and legacy label keys ("semaineCourante", …)."""
    kept: dict[str, list] = {}
    for key, agenda in agendas.items():
        try:
            monday = date.fromisoformat(key)
        except ValueError:
            continue
        if monday >= current_monday:
            kept[key] = agenda
    return kept


class KelioCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Refreshes the Kelio agendas and publishes the changes."""

    def __init__(self, hass: HomeAssistant, entry) -> None:
        data = {**entry.data, **entry.options}
        scan_hours = int(data.get(CONF_SCAN_HOURS, DEFAULT_SCAN_HOURS))
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(hours=scan_hours),
            config_entry=entry,
        )
        self._entry = entry
        self._data = data
        self._store = Store[dict[str, Any]](
            hass, STORAGE_VERSION, entry_storage_key(entry.entry_id)
        )
        self._session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=60),
        )
        # Consecutive failed cycles — exposed for dashboards/alerting.
        self.consecutive_failures = 0

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await self._run_cycle()
        except KelioAuthError as err:
            self.consecutive_failures += 1
            raise ConfigEntryAuthFailed(str(err)) from err
        except KelioRpcError as err:
            self.consecutive_failures += 1
            raise UpdateFailed(str(err)) from err
        except Exception as err:
            self.consecutive_failures += 1
            raise UpdateFailed(f"Error during the Kelio cycle: {err}") from err
        self.consecutive_failures = 0
        return data

    async def _run_cycle(self) -> dict[str, Any]:
        weeks_ahead = int(self._data.get(CONF_WEEKS_AHEAD, DEFAULT_WEEKS_AHEAD))
        current_monday = monday_of(dt_util.now().date())
        mondays = [current_monday + timedelta(weeks=i) for i in range(weeks_ahead)]
        week_labels = [WEEK_CURRENT, WEEK_NEXT, "semaine3", "semaine4"][:weeks_ahead]
        employee_name = self._data.get(CONF_EMPLOYEE_NAME) or DEFAULT_EMPLOYEE_NAME

        stored = await self._store.async_load() or {}
        agendas: dict[str, list] = prune_stale_agendas(
            stored.get(STORE_KEY_AGENDA, {}), current_monday
        )

        client = KelioRpcClient(
            self._data[CONF_KELIO_URL],
            self._data[CONF_USERNAME],
            self._data[CONF_PASSWORD],
            session=self._session,
        )
        async with client:
            fetched = await client.fetch_agendas(mondays, employee_name)

        result: dict[str, Any] = {
            "last_update": datetime.now().astimezone().isoformat(timespec="seconds"),
            "weeks": {},
        }
        for monday, label in zip(mondays, week_labels):
            agenda = fetched.get(monday, [])
            key = storage_key(monday)
            previous = agendas.get(key)
            changes = compare_agendas(previous, agenda)
            updated = bool(changes) if previous is not None else False
            agendas[key] = agenda
            result["weeks"][label] = {
                "updated": updated,
                "monday": monday.isoformat(),
                "agenda": agenda,
                # Raw diff, consumed by the entities (automations pick it up
                # from the binary sensor attributes).
                "changes": changes,
            }

        await self._store.async_save({STORE_KEY_AGENDA: agendas})
        return result

    async def async_shutdown(self) -> None:
        await self._session.close()
        await super().async_shutdown()
