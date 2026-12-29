"""Tests for the coordinator helpers (storage keying & pruning) — offline.

Regression tests for the weekly rollover: agendas must be keyed by the
Monday's ISO date (never a relative label like "semaineCourante"), otherwise
the Monday diff compares two different weeks and reports the whole agenda as
changed once a week.
"""

from datetime import date, timedelta

import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed

from custom_components.kelio.agenda_report import compare_agendas
from custom_components.kelio.coordinator import (
    KelioCoordinator,
    entry_storage_key,
    prune_stale_agendas,
    storage_key,
)
from custom_components.kelio.kelio_rpc import KelioAuthError, monday_of


def test_storage_key_is_the_monday_iso_date():
    monday = monday_of(date(2026, 12, 9))  # a Wednesday
    assert monday == date(2026, 12, 7)
    assert storage_key(monday) == "2026-12-07"


def test_rollover_diffs_the_same_week():
    """After rollover, the new current week is diffed against its own previous
    agenda, not against last week's."""
    week_w = monday_of(date(2026, 12, 7))
    week_w1 = week_w + timedelta(weeks=1)

    stored = {storage_key(week_w): _agenda(week_w), storage_key(week_w1): _agenda(week_w1)}

    # Next cycle, one week later: the store now holds W and W+1.
    agendas = prune_stale_agendas(stored, week_w1)
    assert set(agendas) == {week_w1.isoformat()}

    # No real change on week W+1 → no change reported (the old relative-label
    # keying produced a full diff here).
    previous = agendas.get(storage_key(week_w1))
    assert compare_agendas(previous, _agenda(week_w1)) == []


def test_prune_drops_legacy_labels_and_expired_weeks():
    week_w = monday_of(date(2026, 12, 7))
    stored = {
        "semaineCourante": _agenda(week_w),
        "semaineSuivante": _agenda(week_w + timedelta(weeks=1)),
        (week_w - timedelta(weeks=3)).isoformat(): [],
        week_w.isoformat(): _agenda(week_w),
        (week_w + timedelta(weeks=1)).isoformat(): [],
    }
    kept = prune_stale_agendas(stored, week_w)
    assert set(kept) == {week_w.isoformat(), (week_w + timedelta(weeks=1)).isoformat()}


def test_entry_storage_keys_are_isolated():
    first = entry_storage_key("entry-one")
    second = entry_storage_key("entry-two")

    assert first == "kelio_entry-one.json"
    assert second == "kelio_entry-two.json"
    assert first != second


async def test_auth_error_requests_reauthentication():
    coordinator = object.__new__(KelioCoordinator)
    coordinator.consecutive_failures = 0

    async def fail_cycle():
        raise KelioAuthError("login refused")

    coordinator._run_cycle = fail_cycle

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()
    assert coordinator.consecutive_failures == 1


def _agenda(monday: date) -> list[dict]:
    return [
        {
            "date": (monday + timedelta(days=1)).strftime("%d/%m/%Y"),
            "timeSlots": [{"start": "09:00", "end": "17:00"}],
        }
    ]
