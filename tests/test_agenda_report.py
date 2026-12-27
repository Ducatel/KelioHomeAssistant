"""Tests for agenda comparison."""

from custom_components.kelio.agenda_report import compare_agendas, parse_date

DAY1 = {"date": "08/12/2025", "timeSlots": [{"start": "09:00", "end": "13:00"}]}
DAY1_NEW = {"date": "08/12/2025", "timeSlots": [{"start": "08:00", "end": "12:00"}]}
DAY2 = {"date": "09/12/2025", "timeSlots": []}
DAY3 = {"date": "10/12/2025", "timeSlots": [{"start": "09:00", "end": "17:00"}]}


def test_parse_date():
    assert parse_date("08/12/2025").isoformat() == "2025-12-08"


def test_compare_first_run_all_added():
    changes = compare_agendas(None, [DAY1, DAY2])
    assert len(changes) == 2
    assert all(c["before"] is None for c in changes)


def test_compare_no_change():
    assert compare_agendas([DAY1, DAY2], [DAY1, DAY2]) == []


def test_compare_modified():
    changes = compare_agendas([DAY1], [DAY1_NEW])
    assert len(changes) == 1
    assert changes[0]["before"] == DAY1
    assert changes[0]["after"] == DAY1_NEW


def test_compare_added_and_removed():
    changes = compare_agendas([DAY1], [DAY3])
    assert {(c["before"] is None, c["after"] is None) for c in changes} == {
        (True, False),  # DAY3 added
        (False, True),  # DAY1 removed
    }


def test_compare_detects_mention_only_change():
    before = {**DAY1, "mentions": ["RPLV"]}
    after = {**DAY1, "mentions": ["RC"]}
    changes = compare_agendas([before], [after])
    assert len(changes) == 1
    assert changes[0]["before"] == before
    assert changes[0]["after"] == after


def test_compare_detects_first_mention_on_legacy_day():
    after = {**DAY1, "mentions": ["RC"], "patterns": ["AA=="]}
    assert len(compare_agendas([DAY1], [after])) == 1


def test_compare_ignores_pattern_only_schema_migration():
    after = {**DAY1, "mentions": [], "icons": [], "patterns": ["AA=="]}
    assert compare_agendas([DAY1], [after]) == []
