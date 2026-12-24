import asyncio
import sqlite3
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import FactionConfig
from repositories.oc_watch_repository import OcWatchRepository
from services.oc_watchers import DAY, crime_participants, needs_payout

NOW = 1_800_000_000


def crime(crime_id, executed_at, users=(1,), money=1_000_000, paid_at=None, status="Successful", items=None):
    payout = {"type": "balance", "percentage": 100, "paid_by": 9, "paid_at": paid_at} if paid_at else None
    return {
        "id": crime_id, "name": "Pet Project", "difficulty": 3, "status": status,
        "executed_at": executed_at,
        "slots": [{"position": "Muscle", "user": {"id": user_id}} for user_id in users] + [{"user": None}],
        "rewards": {"money": money, "items": items or [], "respect": 5, "payout": payout} if status == "Successful" else None,
    }


def member(user_id, in_oc=False, days_in_faction=365):
    return {"id": user_id, "name": f"M{user_id}", "is_in_oc": in_oc, "days_in_faction": days_in_faction}


class SettingsStore:
    def __init__(self):
        self.values = {}

    def get_setting(self, key):
        return self.values.get(key)

    def set_setting(self, key, value):
        self.values[key] = str(value)


@pytest.fixture
def repository(tmp_path):
    return OcWatchRepository(tmp_path / "oc.db")


@pytest.fixture
def faction():
    return FactionConfig("GTS", "Saints", 111, ["test-key"])


def test_payout_helpers():
    assert crime_participants(crime(1, NOW, users=(4, 5))) == {4, 5}
    assert needs_payout(crime(1, NOW))
    assert not needs_payout(crime(1, NOW, money=0))
    assert not needs_payout(crime(1, NOW, status="Failure"))


def test_item_reward_payout_eligibility():
    items = [{"id": 742, "quantity": 2}, {"id": 743, "quantity": 1}]
    assert needs_payout(crime(1, NOW, money=0, items=items))
    assert not needs_payout(crime(1, NOW, money=0, items=[{"id": 742, "quantity": 0}]))
    assert not needs_payout(crime(1, None, money=0, items=items))
    assert not needs_payout(crime(1, NOW, money=0, items=items, status="Failure"))


def test_existing_payout_database_migrates_without_losing_delivery_state(tmp_path):
    database_path = tmp_path / "legacy-oc.db"
    with sqlite3.connect(database_path) as conn:
        conn.execute("""
            CREATE TABLE discord_oc_payouts (
                faction_tag TEXT NOT NULL, crime_id INTEGER NOT NULL,
                crime_name TEXT NOT NULL, difficulty INTEGER NOT NULL DEFAULT 0,
                executed_at INTEGER NOT NULL, money INTEGER NOT NULL DEFAULT 0,
                paid_at INTEGER, dismissed INTEGER NOT NULL DEFAULT 0,
                last_reminded_at INTEGER, PRIMARY KEY (faction_tag, crime_id)
            )
        """)
        conn.execute(
            "INSERT INTO discord_oc_payouts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("GTS", 1, "Pet Project", 3, NOW - 25 * 3600, 1_000_000, None, 0, NOW),
        )
    repository = OcWatchRepository(database_path)
    repository.record_crimes("GTS", [
        crime(2, NOW - 25 * 3600, money=0, items=[{"id": 742, "quantity": 2}]),
    ])
    rows = OcWatchRepository(database_path).overdue_payouts("GTS", NOW, 24)
    assert [(row["crime_id"], row["item_count"], row["last_reminded_at"]) for row in rows] == [
        (1, 0, NOW), (2, 2, None),
    ]


def test_overdue_payouts_respect_threshold_and_payment(repository):
    repository.record_crimes("GTS", [
        crime(1, NOW - 25 * 3600),
        crime(2, NOW - 2 * 3600),
        crime(3, NOW - 30 * 3600, paid_at=NOW - 3600),
        crime(4, NOW - 30 * 3600, status="Failure"),
        crime(5, NOW - 8 * DAY),
    ])
    assert [row["crime_id"] for row in repository.overdue_payouts("GTS", NOW, 24)] == [1]
    repository.record_crimes("GTS", [crime(1, NOW - 25 * 3600, paid_at=NOW)])
    assert repository.overdue_payouts("GTS", NOW, 24) == []


def test_dismissed_payout_is_not_reminded(repository):
    repository.record_crimes("GTS", [crime(1, NOW - 25 * 3600)])
    assert repository.dismiss_payout("GTS", 1)
    assert repository.overdue_payouts("GTS", NOW, 24) == []


def test_participation_tracks_last_oc_and_removes_leavers(repository):
    history_from = NOW - 7 * DAY
    repository.sync_participation(
        "GTS",
        [member(1), member(2, in_oc=True), member(3), member(4, days_in_faction=1), member(5)],
        [crime(10, NOW - 5 * DAY, users=(1,)), crime(11, NOW - DAY, users=(5,))],
        NOW, history_from,
    )
    inactive = {row["user_id"]: row for row in repository.inactive_members("GTS", NOW, 3)}
    assert set(inactive) == {1, 3}
    assert inactive[1]["idle_seconds"] == 5 * DAY and not inactive[1]["never_seen_in_oc"]
    assert inactive[3]["idle_seconds"] == 7 * DAY and inactive[3]["never_seen_in_oc"]

    later = NOW + 4 * DAY
    repository.sync_participation("GTS", [member(1, in_oc=True), member(2), member(4)], [], later, later)
    inactive = {row["user_id"]: row for row in repository.inactive_members("GTS", later, 3)}
    assert set(inactive) == {2, 4}
    assert inactive[2]["idle_seconds"] == 4 * DAY


@pytest.fixture
def oc_watchers(tmp_path, faction):
    discord = pytest.importorskip("discord")
    from discord.ext import commands
    from services.discord_oc_watchers import DiscordOcWatchers

    async def create():
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
        settings = SimpleNamespace(
            database_path=tmp_path / "oc-watchers.db",
            list_factions=lambda: [faction],
            get_faction=lambda tag: faction if tag == faction.tag else None,
        )
        links = {1: 9001}
        return DiscordOcWatchers(
            bot, settings, Mock(settings=None), SettingsStore(), lambda _: True, Mock(),
            discord_user_for_torn_id=links.get,
        )

    return asyncio.run(create())


def channel_mock():
    role = SimpleNamespace(id=777, mention="<@&777>")
    return SimpleNamespace(
        id=555, guild=SimpleNamespace(id=444, get_role=lambda _: role),
        send=AsyncMock(return_value=SimpleNamespace(id=1)),
    )


def test_oc_alert_command_registers(oc_watchers):
    command = oc_watchers.bot.tree.get_command("ti_oc_alerts")
    assert command is not None
    assert [choice.value for choice in command.get_parameter("feature").choices] == [
        "oc_payout", "oc_inactive", "oc_items", "oc_cpr",
    ]
    assert oc_watchers.bot.tree.get_command("ti_oc_cpr_rule") is not None
    assert oc_watchers.bot.tree.get_command("ti_oc_cpr_table") is not None
    assert oc_watchers.bot.tree.get_command("ti_oc_refresh") is not None
    assert "post" in [choice.value for choice in command.get_parameter("action").choices]


def test_force_crime_refresh_checks_permissions_and_reports_failures(oc_watchers):
    from services.crime_service import CrimeSnapshotError

    watcher = oc_watchers
    request = SimpleNamespace(
        guild=SimpleNamespace(id=444),
        response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )
    watcher.refresh_crimes = Mock(return_value=4)
    asyncio.run(watcher.force_refresh(request, "GTS"))
    watcher.refresh_crimes.assert_called_once_with("GTS")
    assert "4 active slots" in request.followup.send.call_args.args[0]
    watcher.refresh_crimes = Mock(side_effect=RuntimeError("incomplete"))
    asyncio.run(watcher.force_refresh(request, "GTS"))
    assert "could not" in request.followup.send.call_args.args[0]
    watcher.refresh_crimes = Mock(side_effect=CrimeSnapshotError("Torn API error 16. Check faction API permissions."))
    asyncio.run(watcher.force_refresh(request, "GTS"))
    assert "Torn API error 16" in request.followup.send.call_args.args[0]
    watcher.can_manage = lambda _: False
    watcher.refresh_crimes.reset_mock()
    asyncio.run(watcher.force_refresh(request, "GTS"))
    watcher.refresh_crimes.assert_not_called()
    assert "permission" in request.response.send_message.call_args.args[0]


def test_force_refresh_syncs_using_valid_torn_api_query(oc_watchers, faction, tmp_path):
    from gateways.torn_gateway import TornGateway
    from modules.crimes.sync import CrimeSync
    from services.crime_service import CrimeService
    from services.database import Database

    settings = SimpleNamespace(
        database_path=tmp_path / "refresh.db", base_url="https://example.test",
        api_key="test-key", comment="Torn Intel", request_delay=0,
        max_retries=1, retry_backoff_base=2, get_faction=lambda _: faction,
    )
    http = Mock()

    def respond(url, params, **_kwargs):
        if url.endswith("/v2/faction/basic,crimes,members"):
            if params["cat"] != "all":
                return {"error": {"code": 21, "error": "Incorrect category"}}
            return {
                "crimes": [crime(9, NOW, status="Planning")],
                "members": [member(1)],
            }
        if url.endswith("/torn/"):
            return {"items": {}}
        raise AssertionError(f"Unexpected test request: {url}")

    http.get.side_effect = respond
    logger = Mock()
    gateway = TornGateway(http, settings, logger)
    database = Database(settings, logger)
    try:
        crimes = CrimeService(gateway, logger)
        sync = CrimeSync(Mock(database=database, logger=logger, crimes=crimes))
        watcher = oc_watchers
        watcher.gateway = gateway
        watcher.refresh_crimes = lambda tag: sync.sync(mode="live", faction=tag, force=True)
        request = SimpleNamespace(
            guild=SimpleNamespace(id=444),
            response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        asyncio.run(watcher.force_refresh(request, "GTS"))
        assert "1 active slots" in request.followup.send.call_args.args[0]
        assert [row["crime_id"] for row in sync.repo.active_slots(faction_tag="GTS")] == [9]
        assert http.get.call_args_list[0].kwargs["params"]["cat"] == "all"
    finally:
        database.close()


def test_oc_status_reports_and_clears_failed_poll(oc_watchers, faction):
    from services.crime_service import CrimeSnapshotError

    watcher = oc_watchers
    watcher.set("oc_items", "GTS", "enabled", "1")

    async def run(failure):
        watcher.wakeups["GTS"] = asyncio.Event()
        watcher.bot.is_closed = Mock(side_effect=[False, True])
        watcher.poll = AsyncMock(side_effect=failure)
        await watcher.run_faction(faction)

    asyncio.run(run(CrimeSnapshotError("Torn API error 16. Check faction API permissions.")))
    assert "Last OC poll error: Torn API error 16" in watcher.status_text("oc_items", "GTS")
    asyncio.run(run(None))
    assert "Last OC poll error" not in watcher.status_text("oc_items", "GTS")


def test_oc_status_reports_and_clears_daily_delivery_error(oc_watchers, faction):
    watcher = oc_watchers
    watcher.set("oc_items", "GTS", "enabled", "1")
    watcher.set("oc_items", "GTS", "hour", 0)
    watcher.crimes.fetch_snapshot = Mock(return_value={"ok": True, "active_slots": []})
    watcher.send_requirement_digest = AsyncMock(side_effect=RuntimeError("sensitive-detail"))
    asyncio.run(watcher.poll(faction, now=NOW))
    status = watcher.status_text("oc_items", "GTS")
    assert "Last alert error: The OC operation failed (RuntimeError)" in status
    assert "sensitive-detail" not in status
    watcher.send_requirement_digest = AsyncMock()
    asyncio.run(watcher.poll(faction, now=NOW))
    assert "Last alert error" not in watcher.status_text("oc_items", "GTS")


@pytest.mark.parametrize(("money", "items", "reward_text"), [
    (1_000_000, [], "$1,000,000"),
    (0, [{"id": 742, "quantity": 2}, {"id": 743, "quantity": 1}], "3 item(s)"),
    (1_000_000, [{"id": 742, "quantity": 2}], "$1,000,000 + 2 item(s)"),
])
def test_poll_sends_payout_reminder_once_per_interval(oc_watchers, faction, money, items, reward_text):
    watcher = oc_watchers
    watcher.set("oc_payout", "GTS", "enabled", "1")
    watcher.set("oc_payout", "GTS", "channel_id", 555)
    watcher.set("oc_payout", "GTS", "role_id", 777)
    watcher.gateway.faction_crimes_v2.return_value = {
        "crimes": [crime(1, NOW - 25 * 3600, money=money, items=items)],
    }
    channel = channel_mock()
    watcher.channel = AsyncMock(return_value=channel)

    asyncio.run(watcher.poll(faction, now=NOW))
    kwargs = watcher.gateway.faction_crimes_v2.call_args.kwargs
    assert (kwargs["category"], kwargs["filters"], kwargs["pool"]) == ("completed", "executed_at", "GTS")
    assert kwargs["from_ts"] == NOW - 7 * DAY
    assert channel.send.call_count == 1
    assert channel.send.call_args.kwargs["content"] == "<@&777>"
    assert "Pet Project" in channel.send.call_args.kwargs["embed"].description
    assert reward_text in channel.send.call_args.kwargs["embed"].description
    if not money:
        assert "$0" not in channel.send.call_args.kwargs["embed"].description

    asyncio.run(watcher.poll(faction, now=NOW + 3600))
    assert channel.send.call_count == 1
    asyncio.run(watcher.poll(faction, now=NOW + 24 * 3600))
    assert channel.send.call_count == 2

    watcher.gateway.faction_crimes_v2.return_value = {
        "crimes": [crime(1, NOW - 25 * 3600, money=money, items=items, paid_at=NOW + 25 * 3600)],
    }
    asyncio.run(watcher.poll(faction, now=NOW + 49 * 3600))
    assert channel.send.call_count == 2
    watcher.gateway.faction_members_v2.assert_not_called()


def test_payout_reminder_includes_unfamiliar_crime_on_later_page(oc_watchers, faction):
    watcher = oc_watchers
    watcher.set("oc_payout", faction.tag, "enabled", "1")
    watcher.set("oc_payout", faction.tag, "channel_id", 555)
    watcher.gateway.faction_crimes_v2.side_effect = [
        {"crimes": [crime(i, NOW - 3600) for i in range(1, 101)]},
        {"crimes": [dict(crime(101, NOW - 25 * 3600), name="Disorderly Conduct")]},
    ]
    channel = channel_mock()
    watcher.channel = AsyncMock(return_value=channel)

    asyncio.run(watcher.poll(faction, now=NOW))

    requests = watcher.gateway.faction_crimes_v2.call_args_list
    assert [(req.kwargs["category"], req.kwargs["offset"]) for req in requests] == [
        ("completed", 0), ("completed", 100),
    ]
    channel.send.assert_awaited_once()
    description = channel.send.call_args.kwargs["embed"].description
    assert "1 successful crime(s)" in description
    assert "**Disorderly Conduct** (T3, #101)" in description


def test_daily_inactive_digest_mentions_linked_members_once(oc_watchers, faction):
    watcher = oc_watchers
    watcher.set("oc_inactive", "GTS", "enabled", "1")
    watcher.set("oc_inactive", "GTS", "channel_id", 555)
    watcher.set("oc_inactive", "GTS", "hour", 0)
    watcher.gateway.faction_crimes_v2.return_value = {"crimes": [crime(10, NOW - 5 * DAY, users=(1,))]}
    watcher.gateway.faction_members_v2.return_value = {"members": [
        {"id": 1, "name": "Linked", "is_in_oc": False, "days_in_faction": 100},
        {"id": 2, "name": "Unlinked", "is_in_oc": False, "days_in_faction": 100},
        {"id": 3, "name": "Busy", "is_in_oc": True, "days_in_faction": 100},
    ]}
    channel = channel_mock()
    watcher.channel = AsyncMock(return_value=channel)

    asyncio.run(watcher.poll(faction, now=NOW))
    assert watcher.gateway.faction_crimes_v2.call_args.kwargs["from_ts"] == NOW - 7 * DAY
    assert channel.send.call_count == 1
    content = channel.send.call_args.kwargs["content"]
    assert "<@9001>" in content and "Unlinked" in content and "Busy" not in content
    assert [user.id for user in channel.send.call_args.kwargs["allowed_mentions"].users] == [9001]

    asyncio.run(watcher.poll(faction, now=NOW + 3600))
    assert channel.send.call_count == 1
    assert watcher.gateway.faction_crimes_v2.call_count == 1


def test_configure_oc_alerts_saves_per_faction_settings(oc_watchers):
    watcher = oc_watchers
    guild = SimpleNamespace(id=444, me=Mock())
    request = SimpleNamespace(
        guild=guild,
        response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )
    channel = SimpleNamespace(
        id=555, mention="<#555>", guild=SimpleNamespace(id=444),
        permissions_for=lambda _: SimpleNamespace(
            view_channel=True, send_messages=True, embed_links=True, mention_everyone=False,
        ),
    )
    asyncio.run(watcher.configure(request, "oc_inactive", "GTS", "on", channel, days=5, hour=20))
    assert watcher.get("oc_inactive", "GTS", "enabled") == "1"
    assert (watcher.number("oc_inactive", "GTS", "days"), watcher.number("oc_inactive", "GTS", "hour")) == (5, 20)
    assert watcher.get("oc_payout", "GTS", "enabled") is None
    asyncio.run(watcher.configure(request, "oc_inactive", "GTS", "off", None))
    assert watcher.get("oc_inactive", "GTS", "enabled") == "0"


def active_slot(user_id=1, **changes):
    return {
        "user_id": user_id, "user_name": f"Member{user_id}",
        "crime_id": 321, "crime_name": "Best of the Lot", "difficulty": 2,
        "status": "Recruiting", "slot_position": "Muscle", "checkpoint_pass_rate": 59,
        "required_item_id": 742, "required_item_name": "Molotov Cocktail",
        "item_is_available": 0, **changes,
    }


def enable_daily(watcher, kind):
    watcher.set(kind, "GTS", "enabled", 1)
    watcher.set(kind, "GTS", "channel_id", 555)
    watcher.set(kind, "GTS", "hour", 0)


@pytest.mark.parametrize("ready_at", [NOW + 3600, NOW - 3600, None])
def test_missing_item_reminder_includes_planned_time_from_api(oc_watchers, faction, ready_at):
    watcher = oc_watchers
    enable_daily(watcher, "oc_items")
    watcher.gateway.faction_basic_crimes_members_v2.return_value = {
        "members": [{"id": 1, "name": "Member1"}],
        "crimes": [{
            "id": 321, "name": "Best of the Lot", "difficulty": 2,
            "status": "Planning" if ready_at else "Recruiting", "ready_at": ready_at,
            "slots": [{
                "position": "Muscle", "user": {"id": 1},
                "item_requirement": {"id": 742, "is_available": False},
            }],
        }],
    }
    watcher.gateway.torn_items.return_value = {"items": {"742": {"name": "Molotov Cocktail"}}}
    watcher.gateway.faction_inventory.return_value = {"inventory": [], "inventory_timestamp": NOW}
    channel = channel_mock()
    watcher.channel = AsyncMock(return_value=channel)

    asyncio.run(watcher.poll(faction, now=NOW))

    channel.send.assert_awaited_once()
    content = channel.send.call_args.kwargs["content"]
    assert "Molotov Cocktail" in content and "#321 / Muscle" in content
    if ready_at:
        assert f"Planned start: <t:{ready_at}:F> (<t:{ready_at}:R>)." in content
    else:
        assert "Planned start: not scheduled yet." in content
        assert "<t:None:" not in content and "<t:0:" not in content


def test_item_and_cpr_alerts_share_snapshot_and_daily_limits_survive_restart(oc_watchers, faction):
    watcher = oc_watchers
    for kind in ("oc_items", "oc_cpr"):
        enable_daily(watcher, kind)
    watcher.crimes.fetch_snapshot = Mock(return_value={
        "ok": True, "active_slots": [
            active_slot(), active_slot(2, item_is_available=1, checkpoint_pass_rate=60),
            active_slot(0), active_slot(3, status="Successful"),
        ],
    })
    watcher.gateway.faction_inventory.return_value = {
        "inventory": [
            {"id": 742, "name": "Molotov Cocktail", "amount": 2, "loaned": None},
            {"id": 742, "name": "Molotov Cocktail", "amount": 3, "loaned": {"id": 2}},
        ],
        "inventory_timestamp": NOW - 3600,
    }
    channel = channel_mock()
    watcher.channel = AsyncMock(return_value=channel)

    asyncio.run(watcher.poll(faction, now=NOW))
    assert watcher.crimes.fetch_snapshot.call_count == 1
    assert channel.send.call_count == 2
    item, cpr = [call.kwargs for call in channel.send.call_args_list]
    assert "<@9001>" in item["content"] and "Molotov Cocktail" in item["content"]
    assert "2 on hand, 3 on loan" in item["content"] and f"<t:{NOW - 3600}:R>" in item["content"]
    assert "Member2" not in item["content"] and "Member3" not in item["content"]
    assert [user.id for user in item["allowed_mentions"].users] == [9001]
    assert "59%" in cpr["content"] and "60%" in cpr["content"]
    assert "<@9001>" not in cpr["content"] and not cpr["allowed_mentions"].users
    assert "Member2" not in cpr["content"]
    asyncio.run(watcher.poll(faction, now=NOW + 600))
    assert watcher.crimes.fetch_snapshot.call_count == 1
    assert channel.send.call_count == 2

    # Even losing the digest-level setting cannot re-ping delivered members.
    watcher.repository = OcWatchRepository(watcher.settings.database_path)
    watcher.set("oc_items", "GTS", "last_sent", "")
    asyncio.run(watcher.poll(faction, now=NOW + 900))
    assert channel.send.call_count == 2
    asyncio.run(watcher.poll(faction, now=NOW + DAY))
    assert channel.send.call_count == 4


@pytest.mark.parametrize("inventory_fails", [False, True])
def test_missing_item_still_pings_when_stock_is_zero_or_unknown(oc_watchers, faction, inventory_fails):
    watcher = oc_watchers
    if inventory_fails:
        watcher.gateway.faction_inventory.side_effect = ValueError("Access denied")
    else:
        watcher.gateway.faction_inventory.return_value = {"inventory": [], "inventory_timestamp": NOW}
    channel = channel_mock()
    watcher.channel = AsyncMock(return_value=channel)
    watcher.set("oc_items", "GTS", "channel_id", 555)

    asyncio.run(watcher.send_requirement_digest("oc_items", faction, [active_slot()], NOW))

    text = channel.send.call_args.kwargs["content"]
    assert "<@9001>" in text
    if inventory_fails:
        assert "unknown (inventory unavailable)" in text and "0 on hand" not in text
        assert watcher.logger.warning.called
    else:
        assert f"0 on hand; snapshot <t:{NOW}:R>" in text


def test_cpr_exact_threshold_zero_exemption_and_unknown_roles():
    from services.oc_watchers import cpr_issues
    table = {"best of the lot": {"positions": {"muscle": 60, "muscle #2": 0}}}
    slots = [
        active_slot(1, checkpoint_pass_rate=60),
        active_slot(2, checkpoint_pass_rate=59),
        active_slot(3, slot_position="Muscle #2", checkpoint_pass_rate=0),
        active_slot(4, slot_position="New role"),
        active_slot(0),
        active_slot(5, status="Successful"),
    ]
    issues = cpr_issues(slots, table, [])
    assert [(row["user_id"], row["min_cpr"]) for row in issues] == [(2, 60), (4, None)]
    overrides = [
        {"crime_name": "best of the lot", "position": "*", "min_cpr": 50},
        {"crime_name": "best of the lot", "position": "muscle", "min_cpr": 0},
    ]
    assert cpr_issues(slots, table, overrides)[0]["user_id"] == 3
    assert all(row["user_id"] != 2 for row in cpr_issues(slots, table, overrides))


def test_cpr_digest_uses_faction_specific_table(oc_watchers):
    from modules.crimes.requirements import crp_table_path, load_crp_table
    from services.oc_watchers import cpr_issues

    slot = active_slot(crime_name="Thou Shalt Not Steal", slot_position="Thief", checkpoint_pass_rate=65)
    assert cpr_issues([slot], load_crp_table(crp_table_path("GTS")), []) == []
    assert cpr_issues([slot], load_crp_table(crp_table_path("GTH")), [])[0]["min_cpr"] == 70


@pytest.mark.parametrize("tag", ["GTS", "GTH"])
def test_crossfire_cpr_requirements_apply_to_each_role(tag):
    from modules.crimes.requirements import crp_table_path, load_crp_table
    from services.oc_watchers import cpr_issues

    table = load_crp_table(crp_table_path(tag))
    slots = [
        active_slot(i, crime_name="Caught in the Crossfire", slot_position=position, checkpoint_pass_rate=69)
        for i, position in enumerate(("Enforcer", "Sniper #1", "Sniper #2", "Assassin #1", "Assassin #2"), 1)
    ]
    assert [issue["min_cpr"] for issue in cpr_issues(slots, table, [])] == [70] * 5
    for slot in slots:
        slot["checkpoint_pass_rate"] = 70
    assert cpr_issues(slots, table, []) == []


def test_cpr_rule_commands_persist_scope_and_enforce_permissions(oc_watchers):
    watcher = oc_watchers
    request = SimpleNamespace(
        guild=SimpleNamespace(id=444),
        response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )
    asyncio.run(watcher.configure_cpr_rule(request, "GTS", "set", "Best of the Lot", "Muscle", 55))
    assert watcher.repository.cpr_overrides("GTS") == [
        {"crime_name": "best of the lot", "position": "muscle", "min_cpr": 55},
    ]
    assert watcher.repository.cpr_overrides("GTH") == []
    asyncio.run(watcher.configure_cpr_rule(request, "GTS", "list", "Best of the Lot", None, None))
    text = request.followup.send.call_args.args[0]
    assert "muscle: 60%" in text and "muscle: 55%" in text
    watcher.can_manage = lambda _: False
    asyncio.run(watcher.configure_cpr_rule(request, "GTS", "remove", "Best of the Lot", "Muscle", None))
    assert watcher.repository.cpr_overrides("GTS")
    watcher.can_manage = lambda _: True
    asyncio.run(watcher.configure_cpr_rule(request, "GTS", "remove", "Best of the Lot", "Muscle", None))
    assert watcher.repository.cpr_overrides("GTS") == []


def test_cpr_table_selection_report_and_view_are_faction_scoped(oc_watchers, faction, monkeypatch):
    watcher = oc_watchers
    other = FactionConfig("GTH", "Other", 222, ["test-key"])
    watcher.settings.get_faction = lambda tag: {"GTS": faction, "GTH": other}.get(tag)
    request = post_request()
    custom = {"best of the lot": {"tier": 2, "positions": {"muscle": 80}}}
    fetch = AsyncMock(return_value=custom)
    monkeypatch.setattr("services.oc_cpr_tables.fetch_table", fetch)

    asyncio.run(watcher.configure_cpr_table(request, "GTS", "gth", None))
    assert watcher.cpr_source("GTS") == "gth"
    assert watcher.cpr_source("GTH") == "default"
    asyncio.run(watcher.configure_cpr_table(request, "GTH", "url", "https://example.com/table.json"))
    assert watcher.cpr_source("GTH") == "https://example.com/table.json"
    assert watcher.cpr_source("GTS") == "gth"
    watcher.repository.set_cpr_override("GTH", "Best of the Lot", "Muscle", 75)
    channel = channel_mock()
    asyncio.run(watcher.send_requirement_digest("oc_cpr", other, [active_slot()], NOW, channel=channel))
    call = channel.send.call_args.kwargs
    assert "75%" in call["content"] and "Custom JSON URL" in call["content"]
    attachment = call["file"].fp.getvalue().decode("utf-8")
    assert "muscle: 80%" in attachment and "muscle: 75%" in attachment
    asyncio.run(watcher.configure_cpr_table(request, "GTH", "view", None))
    assert "muscle: 80%" in request.followup.send.call_args.kwargs["file"].fp.getvalue().decode("utf-8")
    assert fetch.await_count == 3

    fetch.side_effect = ValueError("Invalid table")
    asyncio.run(watcher.configure_cpr_table(request, "GTH", "url", "https://example.com/broken.json"))
    assert watcher.cpr_source("GTH") == "https://example.com/table.json"
    watcher.can_manage = lambda _: False
    asyncio.run(watcher.configure_cpr_table(request, "GTH", "default", None))
    assert watcher.cpr_source("GTH") == "https://example.com/table.json"


def test_selected_bundled_table_changes_digest_and_reset_restores_default(oc_watchers, faction):
    watcher = oc_watchers
    request = post_request()
    channel = channel_mock()
    slot = active_slot(crime_name="Thou Shalt Not Steal", slot_position="Thief", checkpoint_pass_rate=65)
    assert asyncio.run(watcher.send_requirement_digest("oc_cpr", faction, [slot], NOW, channel=channel)) == 0
    asyncio.run(watcher.configure_cpr_table(request, "GTS", "gth", None))
    assert asyncio.run(watcher.send_requirement_digest("oc_cpr", faction, [slot], NOW, force=True, channel=channel)) == 1
    assert "70%" in channel.send.call_args.kwargs["content"]
    asyncio.run(watcher.configure_cpr_table(request, "GTS", "default", None))
    assert asyncio.run(watcher.send_requirement_digest("oc_cpr", faction, [slot], NOW, force=True, channel=channel)) == 0


def test_failed_custom_table_does_not_mark_report_sent(oc_watchers, faction, monkeypatch):
    watcher = oc_watchers
    watcher.set("oc_cpr", "GTS", "table_source", "https://example.com/table.json")
    monkeypatch.setattr("services.oc_cpr_tables.fetch_table", AsyncMock(side_effect=RuntimeError("unavailable")))
    with pytest.raises(RuntimeError, match="unavailable"):
        asyncio.run(watcher.send_requirement_digest("oc_cpr", faction, [active_slot()], NOW, channel=channel_mock()))
    assert watcher.get("oc_cpr", "GTS", "last_sent") is None


@pytest.mark.parametrize("url", [
    "http://example.com/table.json", "https://127.0.0.1/table.json",
    "https://[::1]/table.json", "https://user:pass@example.com/table.json",
    "https://example.com:8443/table.json",
])
def test_cpr_table_rejects_unsafe_urls(url):
    from services.oc_cpr_tables import validate_url

    with pytest.raises(ValueError):
        validate_url(url)


def test_cpr_table_fetch_validates_response_and_blocks_redirects(monkeypatch):
    import json
    from services import oc_cpr_tables

    class Response:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        @property
        def content(self):
            return self

        async def iter_chunked(self, size):
            yield self.data

    response = Response()

    class Session:
        def __init__(self, **kwargs):
            self.connector = kwargs["connector"]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            await self.connector.close()

        def get(self, url, **kwargs):
            assert kwargs["allow_redirects"] is False
            return response

    monkeypatch.setattr(oc_cpr_tables.aiohttp, "ClientSession", Session)
    response.data = json.dumps({
        "crimes": [{"name": "Test", "tier": 2, "roles": [{"position": "Muscle", "min_cpr": 73}]}],
    }).encode()
    table = asyncio.run(oc_cpr_tables.fetch_table("https://example.com/table.json"))
    assert table["test"]["positions"]["muscle"] == 73
    response.data = b'{"crimes":[]}'
    with pytest.raises(ValueError):
        asyncio.run(oc_cpr_tables.fetch_table("https://example.com/table.json"))
    response.data = b"x" * (oc_cpr_tables.MAX_TABLE_BYTES + 1)
    with pytest.raises(ValueError, match="limit"):
        asyncio.run(oc_cpr_tables.fetch_table("https://example.com/table.json"))
    response.status = 302
    with pytest.raises(ValueError, match="redirect"):
        asyncio.run(oc_cpr_tables.fetch_table("https://example.com/table.json"))


def test_cpr_table_dns_rejects_private_addresses(monkeypatch):
    from services.oc_cpr_tables import PublicResolver

    async def run():
        resolver = PublicResolver()
        monkeypatch.setattr(resolver.resolver, "resolve", AsyncMock(return_value=[
            {"host": "8.8.8.8"}, {"host": "192.168.1.1"},
        ]))
        try:
            with pytest.raises(OSError, match="public"):
                await resolver.resolve("example.com", 443)
        finally:
            await resolver.close()

    asyncio.run(run())


def test_daily_chunks_retry_only_undelivered_members(oc_watchers, faction):
    watcher = oc_watchers
    watcher.set("oc_cpr", "GTS", "channel_id", 555)
    slots = [active_slot(user_id, slot_position="Unrecognized role " + "x" * 100) for user_id in range(1, 21)]
    channel = channel_mock()
    channel.send.side_effect = [None, RuntimeError("Discord unavailable")]
    watcher.channel = AsyncMock(return_value=channel)

    with pytest.raises(RuntimeError, match="Discord unavailable"):
        asyncio.run(watcher.send_requirement_digest("oc_cpr", faction, slots, NOW))
    first = channel.send.call_args_list[0].kwargs["content"]
    assert watcher.get("oc_cpr", "GTS", "last_sent") is None
    channel.send.reset_mock(side_effect=True)
    asyncio.run(watcher.send_requirement_digest("oc_cpr", faction, slots, NOW))
    retried = "\n".join(call.kwargs["content"] for call in channel.send.call_args_list)
    assert "Member1 " in first and "Member1 " not in retried
    assert all(len(call.kwargs["content"]) <= 1900 for call in channel.send.call_args_list)


def test_daily_requirements_wait_for_hour_and_failed_snapshots_are_retried(oc_watchers, faction):
    from datetime import datetime, timezone

    watcher = oc_watchers
    enable_daily(watcher, "oc_items")
    watcher.set("oc_items", "GTS", "hour", 18)
    midnight = int(datetime(2027, 1, 15, tzinfo=timezone.utc).timestamp())
    watcher.crimes.fetch_snapshot = Mock(return_value={"ok": False, "error": "API unavailable"})
    asyncio.run(watcher.poll(faction, now=midnight))
    watcher.crimes.fetch_snapshot.assert_not_called()
    with pytest.raises(RuntimeError, match="invalid or incomplete OC snapshot"):
        asyncio.run(watcher.poll(faction, now=midnight + 18 * 3600))
    assert watcher.get("oc_items", "GTS", "last_sent") is None
    watcher.crimes.fetch_snapshot.return_value = {"ok": True, "active_slots": [active_slot(item_is_available=1)]}
    asyncio.run(watcher.poll(faction, now=midnight + 18 * 3600 + 900))
    watcher.gateway.faction_inventory.assert_not_called()
    assert watcher.get("oc_items", "GTS", "last_sent") == "2027-01-15"


def test_configure_member_mentions_is_saved_per_feature(oc_watchers):
    watcher = oc_watchers
    request = SimpleNamespace(
        guild=SimpleNamespace(id=444, me=Mock()),
        response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )
    channel = SimpleNamespace(
        id=555, guild=SimpleNamespace(id=444),
        permissions_for=lambda _: SimpleNamespace(
            view_channel=True, send_messages=True, embed_links=True, attach_files=True,
        ),
    )
    asyncio.run(watcher.configure(request, "oc_items", "GTS", "on", channel, mention_members=False))
    assert watcher.number("oc_items", "GTS", "mention_members") == 0
    assert watcher.number("oc_cpr", "GTS", "mention_members") == 0
    asyncio.run(watcher.configure(request, "oc_cpr", "GTS", "on", channel, mention_members=True))
    assert watcher.number("oc_cpr", "GTS", "mention_members") == 1
    assert watcher.number("oc_items", "GTS", "mention_members") == 0


def post_request():
    return SimpleNamespace(
        guild=SimpleNamespace(id=444, me=Mock()),
        response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )


def post_channel():
    channel = channel_mock()
    channel.mention = "<#555>"
    channel.permissions_for = lambda _: SimpleNamespace(
        view_channel=True, send_messages=True, embed_links=True, attach_files=True,
    )
    return channel


@pytest.mark.parametrize("kind", ["oc_items", "oc_cpr"])
def test_force_post_repeats_today_and_counts_as_daily_report(oc_watchers, faction, monkeypatch, kind):
    from datetime import datetime, timezone

    watcher = oc_watchers
    monkeypatch.setattr("services.discord_oc_watchers.time.time", lambda: NOW)
    enable_daily(watcher, kind)
    watcher.set(kind, "GTS", "hour", 23)
    slots = [active_slot()]
    watcher.crimes.fetch_snapshot = Mock(return_value={"ok": True, "active_slots": slots})
    watcher.gateway.faction_inventory.return_value = {"inventory": [], "inventory_timestamp": NOW}
    channel = post_channel()
    watcher.channel = AsyncMock(return_value=channel)
    asyncio.run(watcher.send_requirement_digest(kind, faction, slots, NOW))
    channel.send.reset_mock()
    request = post_request()

    asyncio.run(watcher.configure(request, kind, "GTS", "post", None))

    request.response.defer.assert_awaited_once_with(ephemeral=True)
    channel.send.assert_awaited_once()
    mentions = channel.send.call_args.kwargs["allowed_mentions"].users
    assert [user.id for user in mentions] == ([9001] if kind == "oc_items" else [])
    assert "Posted" in request.followup.send.call_args.args[0]
    scheduled_time = int(datetime.fromtimestamp(NOW, timezone.utc).replace(
        hour=23, minute=0, second=0,
    ).timestamp())
    assert not watcher.daily_due(kind, "GTS", scheduled_time)
    asyncio.run(watcher.send_requirement_digest(kind, faction, slots, NOW))
    assert channel.send.call_count == 1


def test_force_post_works_while_disabled_and_reports_no_issues(oc_watchers, faction, monkeypatch):
    watcher = oc_watchers
    monkeypatch.setattr("services.discord_oc_watchers.time.time", lambda: NOW)
    watcher.set("oc_items", "GTS", "channel_id", 555)
    watcher.crimes.fetch_snapshot = Mock(return_value={
        "ok": True, "active_slots": [active_slot(item_is_available=1)],
    })
    channel = post_channel()
    watcher.channel = AsyncMock(return_value=channel)
    request = post_request()

    asyncio.run(watcher.configure(request, "oc_items", "GTS", "post", None))

    channel.send.assert_not_awaited()
    assert "No current" in request.followup.send.call_args.args[0]
    assert not watcher.enabled("oc_items", "GTS")
    assert watcher.get("oc_items", "GTS", "last_sent") is not None


def test_force_post_uses_one_off_channel_without_enabling_or_reconfiguring(oc_watchers):
    watcher = oc_watchers
    watcher.set("oc_items", "GTS", "channel_id", 111)
    watcher.set("oc_items", "GTS", "mention_members", 0)
    watcher.crimes.fetch_snapshot = Mock(return_value={"ok": True, "active_slots": [active_slot()]})
    watcher.gateway.faction_inventory.return_value = {"inventory": [], "inventory_timestamp": NOW}
    channel = post_channel()
    request = post_request()

    asyncio.run(watcher.configure(request, "oc_items", "GTS", "post", channel))

    channel.send.assert_awaited_once()
    assert not channel.send.call_args.kwargs["allowed_mentions"].users
    assert watcher.get("oc_items", "GTS", "channel_id") == "111"
    assert not watcher.enabled("oc_items", "GTS")


def test_force_post_reports_safe_torn_error_without_logs(oc_watchers):
    watcher = oc_watchers
    watcher.set("oc_items", "GTS", "channel_id", 555)
    watcher.crimes.fetch_snapshot = Mock(return_value={
        "ok": False, "error": "sensitive-detail", "error_code": 16,
    })
    watcher.channel = AsyncMock(return_value=post_channel())
    request = post_request()
    asyncio.run(watcher.configure(request, "oc_items", "GTS", "post", None))
    message = request.followup.send.call_args.args[0]
    assert "Torn API error 16" in message
    assert "faction API permissions" in message
    assert "sensitive-detail" not in message


@pytest.mark.parametrize("failure", [
    "permission", "wrong_guild", "missing_channel", "bot_permissions", "unsupported", "snapshot", "send",
])
def test_force_post_rejects_invalid_requests_and_surfaces_failures(oc_watchers, monkeypatch, failure):
    watcher = oc_watchers
    monkeypatch.setattr("services.discord_oc_watchers.time.time", lambda: NOW)
    watcher.set("oc_items", "GTS", "channel_id", 555)
    watcher.crimes.fetch_snapshot = Mock(return_value={"ok": True, "active_slots": [active_slot()]})
    watcher.gateway.faction_inventory.return_value = {"inventory": [], "inventory_timestamp": NOW}
    request = post_request()
    channel = post_channel()
    kind = "oc_items"
    if failure == "permission":
        watcher.can_manage = lambda _: False
    elif failure == "wrong_guild":
        channel.guild.id = 999
    elif failure == "missing_channel":
        watcher.set(kind, "GTS", "channel_id", "")
    elif failure == "bot_permissions":
        channel.permissions_for = lambda _: SimpleNamespace(
            view_channel=True, send_messages=False, embed_links=True,
        )
    elif failure == "unsupported":
        kind = "oc_payout"
    elif failure == "snapshot":
        watcher.crimes.fetch_snapshot.return_value = {"ok": False, "error": "API unavailable"}
    else:
        channel.send.side_effect = RuntimeError("Discord unavailable")
    watcher.channel = AsyncMock(return_value=channel)

    asyncio.run(watcher.configure(request, kind, "GTS", "post", None))

    assert watcher.get(kind, "GTS", "last_sent") is None
    assert not watcher.repository.reminded_members("GTS", kind, "2027-01-15")
    if failure in ("snapshot", "send"):
        assert "Could not post" in request.followup.send.call_args.args[0]
        watcher.logger.warning.assert_called_once()
    else:
        watcher.crimes.fetch_snapshot.assert_not_called()
        channel.send.assert_not_awaited()
        expected = {
            "permission": "Manage Channels",
            "wrong_guild": "different server",
            "missing_channel": "Choose an alert channel",
            "bot_permissions": "The bot needs",
            "unsupported": "Post applies to",
        }[failure]
        response = request.followup.send if request.followup.send.called else request.response.send_message
        assert expected in response.call_args.args[0]
