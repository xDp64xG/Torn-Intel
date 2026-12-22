from unittest.mock import Mock, call
from types import SimpleNamespace

import pytest

from modules.crimes.sync import CrimeSync
from services.crime_service import CrimeService
from services.database import Database


def _crime(crime_id, *, name="Pet Project", status="Successful", slots=None):
    return {
        "id": crime_id,
        "name": name,
        "difficulty": 2,
        "status": status,
        "ready_at": 1,
        "slots": slots or [],
    }


def test_live_sync_queues_delay_for_an_unfamiliar_crime_outside_first_page(tmp_path):
    gateway = Mock(settings=None)
    mixed_crimes = [_crime(crime_id) for crime_id in range(1, 101)]
    member = {
        "id": 101,
        "name": "FlyerOne",
        "status": {"state": "Traveling", "description": "Traveling to Mexico"},
    }
    disorderly = _crime(
        201, name="Disorderly Conduct", status="Planning",
        slots=[{"position": "New role", "user": {"id": 101}}],
    )
    gateway.faction_basic_crimes_members_v2.return_value = {"crimes": mixed_crimes, "members": [member]}
    gateway.faction_crimes_v2.side_effect = [
        {"crimes": [_crime(i, status="Recruiting") for i in range(101, 201)]},
        {"crimes": {"201": disorderly}},
    ]
    gateway.torn_items.return_value = {"items": {}}
    logger = Mock()

    database = Database(Mock(database_path=tmp_path / "crime-service.db"), logger)
    try:
        sync = CrimeSync(Mock(database=database, logger=logger, crimes=CrimeService(gateway, logger)))
        assert sync.sync(mode="live", faction="GTS") == 1
        rows = sync.repo.list_unposted_delay_notifications(faction_tag="GTS")
        assert [(row["crime_id"], row["crime_name"], row["event_type"]) for row in rows] == [
            (201, "Disorderly Conduct", "crime_delay_started"),
        ]
        assert gateway.faction_crimes_v2.call_args_list == [
            call(category="available", offset=0, limit=100, pool="GTS"),
            call(category="available", offset=100, limit=100, pool="GTS"),
        ]
        gateway.faction_crimes_v2.side_effect = [
            {"crimes": [disorderly], "_metadata": {"links": {"next": "page2"}}},
            {"error": "Temporary API failure"},
        ]
        assert sync.sync(mode="live", faction="GTS") == 0
        assert sync.repo.active_delay_events(faction_tag="GTS")[0]["crime_id"] == 201
        assert len(sync.repo.list_unposted_delay_notifications(faction_tag="GTS")) == 1
        logger.error.assert_called_once_with("Crime API error (GTS): Available crimes at offset 100: Temporary API failure")
    finally:
        database.close()


def test_snapshot_merges_available_crimes_with_recent_completed_statuses():
    gateway = Mock(settings=None)
    mixed = [_crime(1), _crime(2, status="Recruiting")]
    gateway.faction_basic_crimes_members_v2.return_value = {
        "crimes": mixed, "members": [{"id": 101}],
        "_metadata": {"links": {"next": "page2"}},
    }
    gateway.faction_crimes_v2.return_value = {
        "crimes": [_crime(2, status="Planning")],
        "_metadata": {"links": {"next": None}},
    }
    gateway.torn_items.return_value = {"items": {}}

    snapshot = CrimeService(gateway, Mock()).fetch_snapshot(faction="GTS")

    assert snapshot["ok"]
    assert [(row["crime_id"], row["status"]) for row in snapshot["crime_status_rows"]] == [
        (1, "Successful"), (2, "Planning"),
    ]


@pytest.mark.parametrize("combined_available", [True, False])
def test_snapshot_uses_a_valid_torn_category_for_combined_and_fallback_requests(combined_available):
    allowed = {"all", "recruiting", "planning", "failure", "successful", "expired", "available", "completed"}
    gateway = Mock(settings=None)
    gateway.torn_items.return_value = {"items": {}}
    member = {"id": 101}
    crime = _crime(1, status="Planning", slots=[{"position": "Muscle", "user": {"id": 101}}])

    def combined(*, category, **_kwargs):
        if category not in allowed or not combined_available:
            return {"error": {"code": 21, "error": "Incorrect category"}}
        return {"crimes": [crime], "members": [member]}

    def crimes(*, category, **_kwargs):
        if category not in allowed:
            return {"error": {"code": 21, "error": "Incorrect category"}}
        return {"crimes": [crime]}

    gateway.faction_basic_crimes_members_v2.side_effect = combined
    gateway.faction_crimes_v2.side_effect = crimes
    gateway.faction_basic.return_value = {"members": [member]}
    snapshot = CrimeService(gateway, Mock()).fetch_snapshot("GTS", force=True)
    assert snapshot["ok"]
    assert [slot["crime_id"] for slot in snapshot["active_slots"]] == [1]
    assert gateway.faction_basic_crimes_members_v2.call_args.kwargs["category"] == "all"
    if not combined_available:
        assert gateway.faction_crimes_v2.call_args.kwargs["category"] == "all"


def test_force_sync_reports_torn_error_code_without_exposing_response(tmp_path):
    settings = SimpleNamespace(database_path=tmp_path / "api-failure.db", get_faction=lambda _: None)
    gateway = Mock(settings=None)
    gateway.faction_basic_crimes_members_v2.return_value = {"error": {"code": 16, "error": "sensitive-detail"}}
    gateway.faction_crimes_v2.return_value = {"error": {"code": 16, "error": "sensitive-detail"}}
    logger = Mock()
    database = Database(settings, logger)
    try:
        sync = CrimeSync(Mock(database=database, logger=logger, crimes=CrimeService(gateway, logger)))
        with pytest.raises(RuntimeError, match="Torn API error 16") as exc:
            sync.sync(mode="live", faction="GTS", force=True)
        assert "sensitive-detail" not in str(exc.value)
        gateway.torn_items.assert_not_called()
    finally:
        database.close()


def test_snapshot_preserves_torn_error_code_from_available_crime_pages():
    gateway = Mock(settings=None)
    gateway.faction_basic_crimes_members_v2.return_value = {
        "crimes": [_crime(1)], "members": [{"id": 101}],
        "_metadata": {"links": {"next": "page2"}},
    }
    gateway.faction_crimes_v2.return_value = {
        "error": {"code": 16, "error": "sensitive-detail"},
    }
    snapshot = CrimeService(gateway, Mock()).fetch_snapshot("GTS")
    assert not snapshot["ok"]
    assert snapshot["error_code"] == 16
    gateway.torn_items.assert_not_called()


def test_snapshot_cache_is_shared_with_other_services_and_expires(tmp_path, monkeypatch):
    clock = [1_800_000_000]
    monkeypatch.setattr("services.api_cache.time.time", lambda: clock[0])
    faction = SimpleNamespace(tag="GTS", faction_id=111)
    settings = SimpleNamespace(
        database_path=tmp_path / "snapshot.db", base_url="https://api.torn.com",
        get_faction=lambda _: faction,
    )
    gateway = Mock(settings=settings)
    gateway.torn_items.return_value = {"items": {}}
    gateway.faction_basic_crimes_members_v2.return_value = {
        "crimes": [_crime(1, status="Planning", slots=[{
            "position": "Muscle", "position_info": {"label": "Muscle #2"}, "user": {"id": 101},
        }])],
        "members": [{"id": 101}],
    }
    first = CrimeService(gateway, Mock()).fetch_snapshot("GTS")
    assert first["active_slots"][0]["slot_position"] == "Muscle #2"
    second = CrimeService(gateway, Mock()).fetch_snapshot("GTS")
    assert first == second
    assert gateway.faction_basic_crimes_members_v2.call_count == 1
    clock[0] += 60
    CrimeService(gateway, Mock()).fetch_snapshot("GTS")
    assert gateway.faction_basic_crimes_members_v2.call_count == 2
    gateway.faction_basic_crimes_members_v2.return_value = {
        "crimes": [_crime(2, status="Planning", slots=[{
            "position": "Muscle", "user": {"id": 101},
        }])],
        "members": [{"id": 101}],
    }
    forced = CrimeService(gateway, Mock()).fetch_snapshot("GTS", force=True)
    assert forced["active_slots"][0]["crime_id"] == 2
    assert gateway.faction_basic_crimes_members_v2.call_args.kwargs["timestamp"] == clock[0]
    assert CrimeService(gateway, Mock()).fetch_snapshot("GTS") == forced
    assert gateway.faction_basic_crimes_members_v2.call_count == 3


def test_force_live_sync_replaces_persisted_slots_and_rejects_bad_snapshot(tmp_path):
    faction = SimpleNamespace(tag="GTS", faction_id=111)
    settings = SimpleNamespace(
        database_path=tmp_path / "forced.db", base_url="https://api.torn.com",
        get_faction=lambda _: faction,
    )
    gateway = Mock(settings=settings)
    gateway.torn_items.return_value = {"items": {}}
    gateway.faction_basic_crimes_members_v2.return_value = {
        "crimes": [_crime(1, status="Planning", slots=[{"position": "Muscle", "user": {"id": 101}}])],
        "members": [{"id": 101}],
    }
    logger = Mock()
    database = Database(settings, logger)
    try:
        crimes = CrimeService(gateway, logger)
        sync = CrimeSync(Mock(database=database, logger=logger, crimes=crimes))
        assert sync.sync(mode="live", faction="GTS") == 1
        gateway.faction_basic_crimes_members_v2.return_value = {
            "crimes": [_crime(2, status="Planning", slots=[{"position": "Muscle", "user": {"id": 101}}])],
            "members": [{"id": 101}],
        }
        assert sync.sync(mode="live", faction="GTS", force=True) == 1
        assert [row["crime_id"] for row in sync.repo.active_slots(faction_tag="GTS")] == [2]
        assert "timestamp" in gateway.faction_basic_crimes_members_v2.call_args.kwargs
        gateway.faction_basic_crimes_members_v2.return_value = {"error": "failed"}
        gateway.faction_crimes_v2.return_value = {"error": "failed"}
        with pytest.raises(RuntimeError, match="incomplete"):
            sync.sync(mode="live", faction="GTS", force=True)
        assert [row["crime_id"] for row in sync.repo.active_slots(faction_tag="GTS")] == [2]
        assert crimes.fetch_snapshot("GTS")["active_slots"][0]["crime_id"] == 2
    finally:
        database.close()
