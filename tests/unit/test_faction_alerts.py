import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gateways.torn_gateway import TornGateway
from services.faction_alerts import (
    ArmouryStockTracker, OverdoseTracker, format_armoury_stock_alert,
    check_faction_news_access, normalize_faction_inventory, validate_user_api_key,
)


def test_faction_news_probe_checks_each_selection_without_treating_failures_as_access(monkeypatch):
    seen = []

    def request(_path, params, _base):
        selection = params["selections"]
        seen.append(selection)
        if selection == "fundsnews":
            raise ValueError("unavailable")
        if selection == "attacknews":
            return {"unexpected": []}
        return {selection: {}}

    monkeypatch.setattr("services.faction_alerts._torn_request_json", request)
    assert check_faction_news_access("test-key", "https://example.test") == {
        "basicnews": True, "armorynews": True, "fundsnews": False, "attacknews": False,
    }
    assert seen == ["basicnews", "armorynews", "fundsnews", "attacknews"]


class _StockStore:
    def list_armoury_thresholds(self, _faction_id):
        return [
            {"item_id": 101, "item_name": "First Aid Kit", "item_category": "medical", "threshold": 2},
            {"item_id": 102, "item_name": "Morphine", "item_category": "medical", "threshold": 0},
            {"item_id": 201, "item_name": "Xanax", "item_category": "drugs", "threshold": 3},
        ]


class _InventoryGateway:
    def __init__(self):
        self.calls = []

    def faction_inventory(self, category, pool):
        self.calls.append((category, pool))
        items = {
            "medical": [
                {"id": 101, "name": "First Aid Kit", "amount": 1, "loaned": None},
                {"id": 102, "name": "Morphine", "amount": 0, "loaned": None},
            ],
            "drugs": [{"id": 201, "name": "Xanax", "amount": 5, "loaned": None}],
        }
        return {"inventory": items[category]}


def test_armoury_stock_check_batches_items_by_category():
    gateway = _InventoryGateway()
    faction = SimpleNamespace(faction_id=99, tag="GTS")

    alerts = ArmouryStockTracker(gateway, _StockStore()).check_faction(faction)

    assert gateway.calls == [("medical", "GTS"), ("drugs", "GTS")]
    assert [(alert["item_id"], alert["amount"]) for alert in alerts] == [(101, 1), (102, 0)]


def test_armoury_stock_alert_displays_cached_snapshot_age():
    gateway = Mock()
    gateway.faction_inventory.return_value = {
        "inventory": [], "inventory_timestamp": 1_800_000_000, "_tornintel_fetched_at": 1_800_000_100,
    }
    alerts = ArmouryStockTracker(gateway, _StockStore()).check_faction(SimpleNamespace(faction_id=99, tag="GTS"))
    assert "snapshot <t:1800000000:R>" in format_armoury_stock_alert(alerts[0])


def test_armoury_stock_aggregates_inventory_and_separate_loans_across_pages(monkeypatch):
    gateway = object.__new__(TornGateway)
    calls = []

    def fake_get_v2(_scope, _selection, **params):
        calls.append(params["offset"])
        if params["offset"] == 0:
            return {"inventory": [
                {"id": 742, "name": "Molotov Cocktail", "amount": 3, "loaned": None},
                *[
                    {"id": n, "name": f"Item {n}", "amount": 1, "loaned": None}
                    for n in range(1, 100)
                ],
            ]}
        return {"inventory": [
            {"id": 742, "name": "Molotov Cocktail", "amount": 1, "loaned": {"id": 42, "name": "Member"}},
        ]}

    monkeypatch.setattr(gateway, "_get_v2", fake_get_v2)
    store = Mock()
    store.list_armoury_thresholds.return_value = [{
        "item_id": 742, "item_name": "Molotov Cocktail", "item_category": "temporary", "threshold": 10,
    }]
    alerts = ArmouryStockTracker(gateway, store).check_faction(SimpleNamespace(faction_id=99, tag="GTS"))

    assert calls == [0, 100]
    assert [(alert["amount"], alert["loaned"]) for alert in alerts] == [(3, 1)]
    assert format_armoury_stock_alert(alerts[0]) == (
        "Molotov Cocktail [742]: 3 in stock, 1 on loan (threshold 10)"
    )


@pytest.mark.parametrize("reverse", [False, True])
def test_armoury_inventory_combines_repeated_rows_regardless_of_order(reverse):
    rows = [
        {"id": 742, "name": "Molotov Cocktail", "amount": 1, "loaned": {"id": 42}},
        {"id": 742, "name": "Molotov Cocktail", "amount": 2, "loaned": None},
        {"id": 742, "name": "Molotov Cocktail", "amount": 1, "loaned": None},
        {"id": 742, "name": "Molotov Cocktail", "amount": 2, "loaned": {"id": 43}},
    ]
    if reverse:
        rows.reverse()
    result = normalize_faction_inventory({"inventory": rows})
    assert result[742] == {"item_name": "Molotov Cocktail", "amount": 3, "loaned": 3}


def test_armoury_alert_threshold_uses_on_hand_not_loans():
    store = Mock()
    store.list_armoury_thresholds.return_value = [{
        "item_id": 742, "item_name": "Molotov Cocktail", "item_category": "temporary", "threshold": 2,
    }]
    gateway = Mock()
    gateway.faction_inventory.return_value = {"inventory": [
        {"id": 742, "name": "Molotov Cocktail", "amount": 1, "loaned": None},
        {"id": 742, "name": "Molotov Cocktail", "amount": 8, "loaned": {"id": 42}},
    ]}
    alerts = ArmouryStockTracker(gateway, store).check_faction(SimpleNamespace(faction_id=99, tag="GTS"))
    assert [(alert["amount"], alert["loaned"]) for alert in alerts] == [(1, 8)]


def test_armoury_alert_distinguishes_loan_only_from_missing_item():
    store = Mock()
    store.list_armoury_thresholds.return_value = [
        {"item_id": 742, "item_name": "Molotov Cocktail", "item_category": "temporary", "threshold": 0},
        {"item_id": 743, "item_name": "Missing item", "item_category": "temporary", "threshold": 0},
    ]
    gateway = Mock()
    gateway.faction_inventory.return_value = {"inventory": [
        {"id": 742, "name": "Molotov Cocktail", "amount": 2, "loaned": {"id": 42}},
    ]}
    alerts = ArmouryStockTracker(gateway, store).check_faction(SimpleNamespace(faction_id=99, tag="GTS"))
    assert [(alert["item_id"], alert["amount"], alert["loaned"]) for alert in alerts] == [
        (742, 0, 2), (743, 0, 0),
    ]


@pytest.mark.parametrize("loaned", ["missing", "invalid"])
def test_armoury_inventory_rejects_missing_or_invalid_loan_information(loaned):
    item = {"id": 742, "name": "Molotov Cocktail", "amount": 3}
    if loaned == "invalid":
        item["loaned"] = 1
    with pytest.raises(ValueError, match="invalid loan information"):
        normalize_faction_inventory({"inventory": [item]})


def test_gateway_inventory_rejects_incomplete_pagination(monkeypatch):
    gateway = object.__new__(TornGateway)
    monkeypatch.setattr(gateway, "_get_v2", lambda *_args, **_kwargs: {
        "inventory": [], "_metadata": {"total": 1},
    })
    with pytest.raises(ValueError, match=r"empty page.*offset=0, collected=0, total=1, next=None"):
        gateway.faction_inventory("temporary", pool="GTS")


def test_gateway_inventory_follows_next_link_with_partial_page(monkeypatch):
    gateway = object.__new__(TornGateway)
    calls = []

    def fake_get_v2(_scope, _selection, **params):
        calls.append(params["offset"])
        if params["offset"] == 0:
            return {"inventory": [{"id": 1}], "_metadata": {"links": {"next": "next-page"}}}
        return {"inventory": [{"id": 2}], "_metadata": {"links": {"next": None}}}

    monkeypatch.setattr(gateway, "_get_v2", fake_get_v2)
    assert len(gateway.faction_inventory("temporary", pool="GTS")["inventory"]) == 2
    assert calls == [0, 1]


def test_utility_category_maps_to_torn_inventory_category():
    from services.discord_bot_service import ARMOURY_CATEGORY_MAP

    assert ARMOURY_CATEGORY_MAP["utility"] == "utilities"
    assert ARMOURY_CATEGORY_MAP["utilities"] == "utilities"


def test_gateway_fetches_inventory_for_current_faction_and_paginates(monkeypatch):
    gateway = object.__new__(TornGateway)
    calls = []

    def fake_get_v2(scope, selection, **params):
        calls.append((scope, selection, params))
        if params["offset"] == 0:
            return {
                "inventory": [
                    {"id": item_id, "name": f"Item {item_id}", "amount": 1}
                    for item_id in range(1, 101)
                ],
                "_metadata": {"total": 101},
            }
        return {
            "inventory": [{"id": 101, "name": "Item 101", "amount": 1}],
            "_metadata": {"total": 101},
        }

    monkeypatch.setattr(gateway, "_get_v2", fake_get_v2)
    response = gateway.faction_inventory("medical", pool="GTS")

    assert len(response["inventory"]) == 101
    assert [(scope, selection) for scope, selection, _ in calls] == [
        ("faction", "inventory"),
        ("faction", "inventory"),
    ]
    assert all("resource_id" not in params for _, _, params in calls)


def test_armoury_thresholds_persist_by_faction_and_item(tmp_path):
    from services.discord_bot_service import ReviveDiscordStore

    store = ReviveDiscordStore(tmp_path / "armoury-alerts.db")
    conn = store._connect()
    try:
        conn.execute("CREATE TABLE item_prices (item_id INTEGER, item_name TEXT, item_category TEXT)")
        conn.execute("CREATE TABLE armoury_news (item_id INTEGER, item_name TEXT, item_category TEXT)")
        conn.execute(
            "INSERT INTO item_prices (item_id, item_name, item_category) VALUES (?, ?, ?)",
            (103, "Utility Item", "Utility"),
        )
        conn.execute(
            "INSERT INTO armoury_news (item_id, item_name, item_category) VALUES (?, ?, ?)",
            (103, "Utility Item", "Utility"),
        )
        conn.commit()
    finally:
        conn.close()
    store.set_armoury_threshold(99, "gts", 101, "First Aid Kit", "medical", 3)

    assert store.find_armoury_items_by_name("utility item") == [{
        "item_id": 103,
        "item_name": "Utility Item",
        "item_category": "Utility",
    }]

    assert store.list_armoury_thresholds(99) == [{
        "item_id": 101,
        "item_name": "First Aid Kit",
        "item_category": "medical",
        "threshold": 3,
    }]
    assert store.remove_armoury_threshold(99, 101)
    assert not store.remove_armoury_threshold(99, 101)


def test_armoury_name_lookup_is_safe_before_catalog_tables_exist(tmp_path):
    from services.discord_bot_service import ReviveDiscordStore

    store = ReviveDiscordStore(tmp_path / "empty-armoury-catalog.db")

    assert store.find_armoury_items_by_name("Utility Item") == []
    assert store.get_armoury_item_info(103) is None


class _OdStore:
    def __init__(self):
        self.baselines = {(99, 11): {
            "user_name": "Keyed", "last_known_od_count": 3, "source": "personal key",
        }}

    def get_user_api_keys_for_faction(self, _faction_id):
        return [{"torn_user_id": 11, "user_name": "Keyed", "api_key": "member-key"}]

    def get_od_baseline(self, faction_id, torn_user_id):
        row = self.baselines.get((faction_id, torn_user_id))
        return dict(row) if row else None

    def set_od_baseline(self, faction_id, _tag, torn_user_id, user_name, od_count, source=None):
        self.baselines[(faction_id, torn_user_id)] = {
            "user_name": user_name,
            "last_known_od_count": od_count,
            "source": source,
        }


class _ContributorGateway:
    def __init__(self):
        self.contributors = [
            {"id": 11, "username": "Keyed", "value": 4, "in_faction": True},
            {"id": 22, "username": "Unregistered", "value": 8, "in_faction": True},
        ]
        self.calls = []

    def faction_contributors(self, stat, pool):
        self.calls.append((stat, pool))
        return {"contributors": self.contributors}


def test_od_tracker_prefers_user_keys_and_seeds_new_fallback_members(monkeypatch):
    monkeypatch.setattr("services.faction_alerts.fetch_user_od_count", lambda *_args: 4)
    store = _OdStore()
    gateway = _ContributorGateway()
    settings = SimpleNamespace(base_url="https://api.torn.com", comment="TornIntel")
    faction = SimpleNamespace(faction_id=99, tag="GTS")
    tracker = OverdoseTracker(gateway, store, settings)

    first_alerts = tracker.check_faction(faction)

    assert [(alert["torn_user_id"], alert["source"]) for alert in first_alerts] == [(11, "personal key")]
    assert store.get_od_baseline(99, 22)["last_known_od_count"] == 8
    assert gateway.calls == [("drugoverdoses", "GTS")]

    gateway.contributors[1]["value"] = 9
    second_alerts = tracker.check_faction(faction)

    assert [(alert["torn_user_id"], alert["source"], alert["delta"]) for alert in second_alerts] == [
        (22, "faction fallback", 1)
    ]


def test_od_key_failure_then_recovery_does_not_compare_unrelated_totals(monkeypatch):
    fetch = Mock(side_effect=[34, ValueError("key unavailable"), 34, 35])
    monkeypatch.setattr("services.faction_alerts.fetch_user_od_count", fetch)
    store = _OdStore()
    store.baselines[(99, 11)].update(last_known_od_count=34, source="personal key")
    gateway = _ContributorGateway()
    gateway.contributors[0]["value"] = 10
    tracker = OverdoseTracker(
        gateway, store, SimpleNamespace(base_url="https://api.torn.com"), logger=Mock(),
    )
    faction = SimpleNamespace(faction_id=99, tag="GTS")

    assert tracker.check_faction(faction) == []
    assert tracker.check_faction(faction) == []
    assert tracker.check_faction(faction) == []
    alerts = tracker.check_faction(faction)
    assert [(a["previous_count"], a["od_count"], a["delta"]) for a in alerts] == [(34, 35, 1)]


@pytest.mark.parametrize("source", [None, "faction fallback"])
def test_od_personal_key_seeds_baseline_when_source_changes(monkeypatch, source):
    monkeypatch.setattr("services.faction_alerts.fetch_user_od_count", lambda *_args: 34)
    store = _OdStore()
    store.baselines[(99, 11)].update(last_known_od_count=10, source=source)
    tracker = OverdoseTracker(
        _ContributorGateway(), store, SimpleNamespace(base_url="https://api.torn.com"), logger=Mock(),
    )
    assert tracker.check_faction(SimpleNamespace(faction_id=99, tag="GTS")) == []
    assert store.get_od_baseline(99, 11)["last_known_od_count"] == 34
    assert store.get_od_baseline(99, 11)["source"] == "personal key"


def test_od_stale_lower_reading_does_not_generate_a_rebound_alert(monkeypatch):
    monkeypatch.setattr("services.faction_alerts.fetch_user_od_count", Mock(side_effect=[2, 3, 4]))
    store = _OdStore()
    tracker = OverdoseTracker(
        _ContributorGateway(), store, SimpleNamespace(base_url="https://api.torn.com"), logger=Mock(),
    )
    faction = SimpleNamespace(faction_id=99, tag="GTS")
    assert tracker.check_faction(faction) == []
    assert store.get_od_baseline(99, 11)["last_known_od_count"] == 3
    assert tracker.check_faction(faction) == []
    assert [a["delta"] for a in tracker.check_faction(faction)] == [1]


def test_user_api_key_validation_returns_name_and_od_baseline(monkeypatch):
    from services import faction_alerts

    payloads = iter([
        b'{"player_id": 123, "name": "Member"}',
        b'{"faction": {"id": 99}}',
        b'{"personalstats": {"drugs": {"overdoses": 6}}}',
    ])

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self):
            return next(payloads)

    monkeypatch.setattr(faction_alerts, "urlopen", lambda *_args, **_kwargs: _Response())

    assert validate_user_api_key("valid-key", 123, 99, "https://api.torn.com") == {
        "torn_user_id": 123,
        "user_name": "Member",
        "od_count": 6,
    }


def test_faction_pool_key_resolves_owner_and_checks_membership(monkeypatch):
    from services import faction_alerts

    responses = {
        "user/": {"player_id": 123, "name": "Member"},
        "v2/user/faction": {"faction": {"id": 99}},
    }
    monkeypatch.setattr(faction_alerts, "_torn_request_json", lambda path, *_: responses[path])
    assert faction_alerts.validate_faction_key_identity("valid-key", None, 99, "https://api.torn.com") == {
        "torn_user_id": 123, "user_name": "Member",
    }
    with pytest.raises(ValueError, match="not currently a member"):
        faction_alerts.validate_faction_key_identity("valid-key", None, 100, "https://api.torn.com")
    responses["user/"] = {"name": "Unknown"}
    with pytest.raises(ValueError, match="valid API-key owner"):
        faction_alerts.validate_faction_key_identity("valid-key", None, 99, "https://api.torn.com")


def test_user_od_count_requests_drugs_category_and_reads_overdoses(monkeypatch):
    from services import faction_alerts

    calls = []

    def fake_request(path, params, base_url):
        calls.append((path, params))
        return {"personalstats": {"drugs": {"overdoses": 31}}}

    monkeypatch.setattr(faction_alerts, "_torn_request_json", fake_request)

    assert faction_alerts.fetch_user_od_count("valid-key", 123, "https://api.torn.com") == 31
    assert calls[0][1]["cat"] == "drugs"
    assert "stat" not in calls[0][1]


def test_user_od_count_accepts_torn_overdosed_field(monkeypatch):
    from services import faction_alerts

    monkeypatch.setattr(
        faction_alerts,
        "_torn_request_json",
        lambda *_args, **_kwargs: {"personalstats": {"overdosed": 31}},
    )

    assert faction_alerts.fetch_user_od_count("valid-key", 123, "https://api.torn.com") == 31


def test_user_od_count_falls_back_to_v1_personalstats_when_v2_lacks_stat(monkeypatch):
    from services import faction_alerts

    responses = iter([
        {"personalstats": {}},
        {"personalstats": {"drugs": {"overdoses": 31}}},
    ])
    calls = []

    def fake_request(path, params, base_url):
        calls.append((path, params))
        return next(responses)

    monkeypatch.setattr(faction_alerts, "_torn_request_json", fake_request)

    assert faction_alerts.fetch_user_od_count("valid-key", 123, "https://api.torn.com") == 31
    assert calls[0][0] == "v2/user/123/personalstats"
    assert calls[1][0] == "user/123/"
    assert calls[1][1]["selections"] == "personalstats"
    assert calls[1][1]["cat"] == "drugs"


def test_user_od_count_reads_single_value_from_v1_personalstats_list(monkeypatch):
    from services import faction_alerts

    responses = iter([
        {"personalstats": None},
        {"personalstats": [31]},
    ])
    monkeypatch.setattr(
        faction_alerts,
        "_torn_request_json",
        lambda *_args, **_kwargs: next(responses),
    )

    assert faction_alerts.fetch_user_od_count("valid-key", 123, "https://api.torn.com") == 31


def test_user_od_count_reads_named_stat_value_row_from_list(monkeypatch):
    from services import faction_alerts

    monkeypatch.setattr(
        faction_alerts,
        "_torn_request_json",
        lambda *_args, **_kwargs: {
            "personalstats": [{"stat": "overdosed", "value": 31}]
        },
    )

    assert faction_alerts.fetch_user_od_count("valid-key", 123, "https://api.torn.com") == 31


def test_user_od_count_does_not_fallback_on_api_rate_limit(monkeypatch):
    from services import faction_alerts

    calls = []

    def rate_limited(path, *_args):
        calls.append(path)
        raise ValueError("Torn API error 5: Too many requests")

    monkeypatch.setattr(faction_alerts, "_torn_request_json", rate_limited)

    try:
        faction_alerts.fetch_user_od_count("valid-key", 123, "https://api.torn.com")
    except ValueError as exc:
        assert "error 5" in str(exc)
    else:
        raise AssertionError("rate limit response was ignored")
    assert calls == ["v2/user/123/personalstats"]


def test_user_od_count_finds_nested_alias_when_canonical_field_is_null(monkeypatch):
    from services import faction_alerts

    monkeypatch.setattr(
        faction_alerts,
        "_torn_request_json",
        lambda *_args, **_kwargs: {
            "personalstats": {"drugoverdoses": None, "drugs": {"overdosed": "31"}}
        },
    )

    assert faction_alerts.fetch_user_od_count("valid-key", 123, "https://api.torn.com") == 31


def test_user_od_count_error_reports_fields_without_values_or_key(monkeypatch):
    from services import faction_alerts

    monkeypatch.setattr(
        faction_alerts,
        "_torn_request_json",
        lambda *_args, **_kwargs: {"personalstats": {"drugs": {"other": 31}}},
    )

    try:
        faction_alerts.fetch_user_od_count("secret-key", 123, "https://api.torn.com")
    except ValueError as exc:
        assert "personalstats.drugs.other" in str(exc)
        assert "secret-key" not in str(exc)
        assert "31" not in str(exc)
    else:
        raise AssertionError("response without an overdose field was accepted")


def test_user_api_key_validation_rejects_wrong_faction(monkeypatch):
    from services import faction_alerts

    payloads = iter([
        b'{"player_id": 123, "name": "Member"}',
        b'{"faction": {"id": 98}}',
    ])

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self):
            return next(payloads)

    monkeypatch.setattr(faction_alerts, "urlopen", lambda *_args, **_kwargs: _Response())

    try:
        validate_user_api_key("valid-key", 123, 99, "https://api.torn.com")
    except ValueError as exc:
        assert "not currently a member" in str(exc)
    else:
        raise AssertionError("key for a different faction was accepted")


def test_discord_registers_new_tracker_commands(monkeypatch, tmp_path):
    from discord.ext import commands
    from services.discord_bot_service import serve_discord_bot

    faction = SimpleNamespace(
        tag="GTS",
        name="Glory to Saints",
        faction_id=99,
        api_keys=[],
        role_name="Saints",
    )

    class _Settings:
        database_path = tmp_path / "discord-commands.db"
        api_keys = []
        api_key = ""
        discord_enable_message_content_intent = False
        torn_user_api_key_encryption_key = ""
        base_url = "https://api.torn.com"
        comment = "Test"

        @staticmethod
        def list_factions():
            return [faction]

        @staticmethod
        def get_faction(tag):
            return faction if str(tag).upper() == "GTS" else None

    registered = set()

    def capture_commands(bot, *_args, **_kwargs):
        registered.update(command.name for command in bot.tree.get_commands())

    monkeypatch.setattr(commands.Bot, "run", capture_commands)
    serve_discord_bot("test-token", settings=_Settings(), gateway=None)

    assert {
        "ti_add_api_key", "ti_armoury_alert", "ti_od_channel",
        "ti_weapon_add", "ti_weapon_remove", "ti_weapon_list",
    }.issubset(registered)