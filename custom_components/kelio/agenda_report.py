"""Agenda comparison (raw diff used by the coordinator and the entities)."""

from __future__ import annotations

from datetime import date
from typing import Any


def parse_date(date_string: str) -> date:
    """Parse a DD/MM/YYYY date."""
    day, month, year = (int(part) for part in date_string.split("/"))
    return date(year, month, day)


def _day_changed(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """Return whether a day's user-visible content changed.

    Legacy stored days do not have metadata fields. Mentions and icons default
    to an empty list so their first appearance is reported, while the introduction
    of raw patterns alone does not create a migration notification storm.
    """
    if before.get("timeSlots") != after.get("timeSlots"):
        return True
    if any(before.get(field, []) != after.get(field, [])
           for field in ("mentions", "icons")):
        return True
    return (
        "patterns" in before and "patterns" in after
        and before["patterns"] != after["patterns"]
    )


def compare_agendas(
    old_agenda: list[dict[str, Any]] | None,
    new_agenda: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compare the current agenda with the previous one, return the list of changes.

    Each change: {"date": ..., "before": DayAgenda | None, "after": DayAgenda | None}.
    """
    if old_agenda is None:
        return [{"date": a["date"], "before": None, "after": a} for a in new_agenda]

    old_by_date = {a["date"]: a for a in old_agenda}
    new_by_date = {a["date"]: a for a in new_agenda}
    all_dates = sorted(set(old_by_date) | set(new_by_date), key=parse_date)

    changes = []
    for day in all_dates:
        before = old_by_date.get(day)
        after = new_by_date.get(day)
        if before is None and after is not None:
            changes.append({"date": day, "before": None, "after": after})
        elif before is not None and after is None:
            changes.append({"date": day, "before": before, "after": None})
        elif before is not None and after is not None and _day_changed(before, after):
            changes.append({"date": day, "before": before, "after": after})
    return changes
