from unittest.mock import Mock, call
from types import SimpleNamespace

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
