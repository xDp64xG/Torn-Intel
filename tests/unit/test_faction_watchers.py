import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import FactionConfig, Settings
from gateways.torn_gateway import TornGateway
from repositories.faction_watch_repository import FactionWatchRepository
from services.api_key_manager import ApiKeyManager
from services.faction_watchers import CHAIN_BROKEN, ChainWatchConfig, RetalTracker, evaluate_chain, normalize_attacks


def attack(
    attack_id="1", started=1000, ended=1001, attacker_id=77, attacker_faction=222,
    defender_id=88, defender_faction=111, result="Hospitalized", retaliation=1,
    stealthed=False, ranked_war=False,
):
    return {
        "id": attack_id, "started": started, "ended": ended,
        "attacker": {
            "id": attacker_id, "name": f"Player {attacker_id}",
            "faction": {"id": attacker_faction, "name": "Enemy"},
        },
        "defender": {
            "id": defender_id, "name": f"Player {defender_id}",
            "faction": {"id": defender_faction, "name": "Our faction"},
        },
        "result": result, "modifiers": {"retaliation": retaliation},
        "is_stealthed": stealthed, "is_ranked_war": ranked_war,
    }


def outgoing(**kwargs):
    kwargs.setdefault("retaliation", 1.5)
    return attack(
        attack_id="2", started=1050, ended=1051, attacker_id=99, attacker_faction=111,
        defender_id=77, defender_faction=222, **kwargs,
    )


def chain(timeout, current=10, start=900, cooldown=0):
    return {"chain": {"current": current, "timeout": timeout, "start": start, "cooldown": cooldown}}


@pytest.fixture
def repository(tmp_path):
    return FactionWatchRepository(tmp_path / "watchers.db")


@pytest.fixture
def faction():
    return FactionConfig("GTS", "Saints", 111, ["test-key"])


def tracker_for(repository, attacks):
    gateway = Mock()
    gateway.faction_attacks.return_value = {"attacks": attacks}
    return RetalTracker(gateway, repository)


def rows(repository):
    with repository.connect() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT * FROM discord_retal_alerts ORDER BY attacked_at, attack_id"
        )]


@pytest.mark.parametrize("comment", [None, "", "TornAPI", "TornIntel", "Torn Intel"])
def test_api_comment_uses_readable_brand(monkeypatch, comment):
    if comment is None:
        monkeypatch.delenv("TORN_COMMENT", raising=False)
    else:
        monkeypatch.setenv("TORN_COMMENT", comment)
    assert Settings().comment == "Torn Intel"


def test_explicit_custom_api_comment_is_preserved(monkeypatch):
    monkeypatch.setenv("TORN_COMMENT", "My custom audit label")
    assert Settings().comment == "My custom audit label"


def test_live_chain_and_attacks_use_correct_faction_pool_and_comment(monkeypatch):
    monkeypatch.setenv("TORN_COMMENT", "TornAPI")
    monkeypatch.setenv("FACTION_GTS_KEYS", "test-gts")
    monkeypatch.setenv("FACTION_GTH_KEYS", "test-gth-a,test-gth-b")
    settings = Settings()
    settings.request_delay = 0
    http = Mock()
    http.get.return_value = {"chain": {}}
    gateway = TornGateway(http, settings, Mock(), ApiKeyManager(settings=settings))

    gateway.faction_chain(pool="GTH")
    gateway.faction_attacks(pool="GTH")

    first, second = http.get.call_args_list
    assert first.kwargs["params"]["selections"] == "chain"
    assert second.kwargs["params"]["selections"] == "attacks"
    assert [call.kwargs["params"]["key"] for call in (first, second)] == ["test-gth-a", "test-gth-b"]
    assert all(call.kwargs["params"]["comment"] == "Torn Intel" for call in (first, second))
    assert all(call.kwargs["pool"] == "GTH" for call in (first, second))


def test_v1_attacks_normalize_like_v2():
    nested = normalize_attacks({"attacks": [attack()]})[0]
    flat = normalize_attacks({"attacks": {"1": {
        "timestamp_started": 1000, "timestamp_ended": 1001,
        "attacker_id": 77, "attacker_name": "Player 77",
        "attacker_faction": 222, "attacker_factionname": "Enemy",
        "defender_id": 88, "defender_name": "Player 88", "defender_faction": 111,
        "result": "Hospitalized", "modifiers": {"retaliation": 1},
        "stealthed": 0, "is_ranked_war": 0,
    }}})[0]
    assert nested == flat


def test_pending_retals_are_deduplicated_and_survive_restart(repository, faction):
    tracker = tracker_for(repository, [attack()])
    tracker.check(faction, "all", 990, 1010, 990)
    tracker.check(faction, "all", 1010, 1020, 990)
    assert len(rows(repository)) == 1
    assert rows(repository)[0]["status"] == "pending"
    assert rows(repository)[0]["expires_at"] == 1301
    reopened = FactionWatchRepository(repository.database_path)
    assert reopened.notifications("GTS")[0]["attack_id"] == "1"


@pytest.mark.parametrize("result", ["Assist", "Lost", "Stalemate", "Escape", "", "Unknown"])
def test_unsuccessful_or_assisting_attacks_do_not_create_retals(repository, faction, result):
    tracker_for(repository, [attack(result=result)]).check(faction, "all", 990, 1010, 990)
    assert rows(repository) == []


@pytest.mark.parametrize("result", ["Attacked", "Mugged", "Hospitalized", "Special"])
def test_successful_incoming_attacks_create_retals(repository, faction, result):
    tracker_for(repository, [attack(result=result)]).check(faction, "all", 990, 1010, 990)
    assert len(rows(repository)) == 1


@pytest.mark.parametrize("include_abroad,overseas,expected", [
    (True, 1, 1), (False, 1, 0), (False, "1", 0), (False, 0, 1), (False, None, 1),
])
def test_overseas_retal_filter(repository, faction, include_abroad, overseas, expected):
    incoming = attack()
    incoming["modifiers"]["overseas"] = overseas
    tracker_for(repository, [incoming]).check(
        faction, "all", 990, 1010, 990, include_abroad=include_abroad,
    )
    assert len(rows(repository)) == expected


def test_abroad_filter_still_reconciles_existing_pending_retals(repository, faction):
    tracker_for(repository, [attack()]).check(faction, "all", 990, 1010, 990)
    hit = outgoing()
    hit["modifiers"]["overseas"] = 1
    tracker_for(repository, [hit]).check(faction, "all", 1010, 1060, 990, include_abroad=False)
    assert rows(repository)[0]["status"] == "fulfilled"


def test_successful_own_faction_retal_fulfills_every_pending_for_target(repository, faction):
    tracker = tracker_for(repository, [
        outgoing(), attack("3", started=1010, ended=1011, defender_id=89), attack(),
    ])
    tracker.check(faction, "all", 990, 1060, 990)
    assert [row["status"] for row in rows(repository)] == ["fulfilled", "fulfilled"]
    assert all(row["fulfilled_by"] == "Player 99" for row in rows(repository))


@pytest.mark.parametrize("changes", [
    {"attacker_faction": 333},
    {"defender_id": 66},
    {"result": "Lost"},
    {"retaliation": 1},
    {"retaliation": None},
    {"started": 999, "ended": 1000},
    {"started": 1300, "ended": 1302},
])
def test_nonqualifying_hits_do_not_fulfill(repository, faction, changes):
    hit = outgoing()
    if "attacker_faction" in changes:
        hit["attacker"]["faction"]["id"] = changes.pop("attacker_faction")
    if "defender_id" in changes:
        hit["defender"]["id"] = changes.pop("defender_id")
    if "retaliation" in changes:
        hit["modifiers"]["retaliation"] = changes.pop("retaliation")
    hit.update(changes)
    tracker_for(repository, [attack(), hit]).check(faction, "all", 990, 1060, 990)
    assert rows(repository)[0]["status"] == "pending"


def test_retal_credits_the_bonus_taker_not_a_plain_hit_on_the_target(repository, faction):
    plain = outgoing(retaliation=1)
    plain["attacker"].update(id=55, name="Plain hitter")
    bonus = outgoing(retaliation=1.5)
    bonus.update(id="9", started=1100, ended=1101)
    bonus["attacker"].update(id=66, name="Bonus taker")
    late_plain = outgoing(retaliation=1)
    late_plain.update(id="10", started=1200, ended=1201)
    late_plain["attacker"].update(id=44, name="Later hitter")
    tracker_for(repository, [attack(), plain, bonus, late_plain]).check(faction, "all", 990, 1210, 990)
    row = rows(repository)[0]
    assert row["status"] == "fulfilled"
    assert (row["fulfilled_by"], row["fulfilled_by_id"], row["fulfilled_attack_id"]) == ("Bonus taker", 66, "9")


def test_incoming_retal_stores_attack_code_and_enemy_faction_id(repository, faction):
    hit = attack()
    hit["code"] = "abc123"
    tracker_for(repository, [hit]).check(faction, "all", 990, 1010, 990)
    row = rows(repository)[0]
    assert (row["attack_code"], row["attacker_faction_id"]) == ("abc123", 222)


def test_deadline_inclusive_and_expiry_exact(repository, faction):
    hit = outgoing()
    hit.update(started=1299, ended=1301)
    tracker_for(repository, [attack(), hit]).check(faction, "all", 990, 1301, 990)
    assert rows(repository)[0]["status"] == "fulfilled"
    tracker_for(repository, [attack("3", attacker_id=66)]).check(faction, "all", 990, 1301, 990)
    assert rows(repository)[1]["status"] == "missed"


def test_cached_late_retal_corrects_missed_status(repository, faction):
    tracker = tracker_for(repository, [attack()])
    tracker.check(faction, "all", 990, 1301, 990)
    assert rows(repository)[0]["status"] == "missed"
    hit = outgoing()
    hit.update(started=1290, ended=1300)
    tracker.gateway.faction_attacks.return_value = {"attacks": [hit]}
    tracker.check(faction, "all", 1301, 1320, 990)
    assert rows(repository)[0]["status"] == "fulfilled"


def test_stealth_empty_names_old_attacks_and_own_hits_are_skipped(repository, faction):
    unnamed = attack("2")
    unnamed["attacker"]["name"] = ""
    tracker_for(repository, [
        attack(stealthed=True), unnamed, attack("3", attacker_faction=111),
        attack("4", ended=1001), attack("5", attacker_id=0),
    ]).check(faction, "all", 990, 1020, 1002)
    assert rows(repository) == []


def test_war_mode_filters_incoming_only(repository, faction):
    tracker_for(repository, [
        attack(), attack("3", ranked_war=True), outgoing(),
    ]).check(faction, "war", 990, 1060, 990)
    assert len(rows(repository)) == 1
    assert rows(repository)[0]["attack_id"] == "3"
    assert rows(repository)[0]["status"] == "fulfilled"


def test_retals_cannot_cross_factions(repository, faction):
    repository.record_incoming("GTH", normalize_attacks({"attacks": [attack()]})[0])
    tracker_for(repository, [outgoing()]).check(faction, "all", 990, 1060, 990)
    assert rows(repository)[0]["status"] == "pending"


def test_notifications_only_include_unposted_or_changed_status(repository, faction):
    tracker_for(repository, [attack()]).check(faction, "all", 990, 1010, 990)
    repository.mark_posted("GTS", "1", 555, 666, "pending")
    assert repository.notifications("GTS") == []
    repository.expire("GTS", 1301)
    notification = repository.notifications("GTS")[0]
    assert notification["status"] == "missed"
    assert notification["message_id"] == 666


def test_attack_pagination_reads_more_than_100(repository):
    first = [attack(str(i), started=1100 + i, ended=1101 + i) for i in range(100)]
    last = [attack("100", started=1000, ended=1001)]
    gateway = Mock()
    gateway.faction_attacks.side_effect = [{"attacks": first}, {"attacks": last}]
    tracker = RetalTracker(gateway, repository)
    assert len(tracker.fetch_attacks("GTS", 990, 1300)) == 101
    assert gateway.faction_attacks.call_args.kwargs["to_timestamp"] == 1100


def test_stalled_pagination_raises_instead_of_skipping_attacks(repository):
    page = [attack(str(i), started=1100, ended=1101) for i in range(100)]
    tracker = tracker_for(repository, page)
    with pytest.raises(ValueError, match="could not advance"):
        tracker.fetch_attacks("GTS", 990, 1300)


@pytest.mark.parametrize("payload", [{"error": {"code": 5}}, {}, {"attacks": None}])
def test_bad_api_responses_raise(repository, payload):
    tracker = tracker_for(repository, [])
    tracker.gateway.faction_attacks.return_value = payload
    with pytest.raises(ValueError):
        tracker.fetch_attacks("GTS", 990, 1300)


def test_chain_safe_timer_schedules_before_first_threshold():
    warning, state, delay = evaluate_chain(chain(274), ChainWatchConfig(), None, 1000)
    assert warning is None
    assert state["stage"] == 0
    assert delay == 155


def test_chain_thresholds_do_not_repeat_and_rearm_after_refresh():
    config = ChainWatchConfig()
    warning, state, delay = evaluate_chain(chain(119), config, None, 1000)
    assert (warning, delay) == (1, 60)
    warning, state, delay = evaluate_chain(chain(100), config, state, 1019)
    assert warning is None
    assert delay == 41
    warning, state, delay = evaluate_chain(chain(59), config, state, 1060)
    assert (warning, delay) == (2, 30)
    warning, state, delay = evaluate_chain(chain(29), config, state, 1090)
    assert (warning, delay) == (3, 15)
    warning, state, _ = evaluate_chain(chain(20), config, state, 1099)
    assert warning is None
    warning, state, delay = evaluate_chain(chain(300), config, state, 1100)
    assert warning is None
    assert state["stage"] == 0
    assert delay == 181
    warning, _, _ = evaluate_chain(chain(119), config, state, 1281)
    assert warning == 1


@pytest.mark.parametrize("timeout,expected", [(120, None), (119, 1), (60, 1), (59, 2), (30, 2), (29, 3)])
def test_chain_warning_boundaries(timeout, expected):
    stage, _, _ = evaluate_chain(chain(timeout), ChainWatchConfig(), None, 1000)
    assert stage == expected


@pytest.mark.parametrize("payload", [chain(20, current=9), chain(20, cooldown=100), chain(0)])
def test_chain_low_hits_cooldown_and_expired_timers_do_not_alert(payload):
    stage, state, delay = evaluate_chain(payload, ChainWatchConfig(), None, 1000)
    assert stage is None
    assert state["stage"] == 0
    assert delay == 240


def test_chain_custom_thresholds_and_new_chain_reset(repository):
    config = ChainWatchConfig(minimum=50, warning=100, urgent=40, final=10)
    stage, state, _ = evaluate_chain(chain(9, current=50), config, None, 1000)
    assert stage == 3
    repository.save_chain_state("GTS", state)
    assert repository.chain_state("GTH") is None
    restored = FactionWatchRepository(repository.database_path).chain_state("GTS")
    stage, _, _ = evaluate_chain(chain(8, current=50), config, restored, 1001)
    assert stage is None
    stage, state, _ = evaluate_chain(chain(8, current=50, start=999), config, restored, 1001)
    assert stage == CHAIN_BROKEN
    stage, _, _ = evaluate_chain(chain(7, current=50, start=999), config, state, 1002)
    assert stage == 3


@pytest.mark.parametrize("kwargs", [
    {"minimum": 0}, {"warning": 300}, {"final": 0}, {"urgent": 120}, {"final": 60},
])
def test_invalid_chain_settings_rejected(kwargs):
    with pytest.raises(ValueError):
        ChainWatchConfig(**kwargs)


def test_chain_break_after_warning_reports_once_with_hits():
    config = ChainWatchConfig()
    _, state, _ = evaluate_chain(chain(29, current=250), config, None, 1000)
    stage, state, delay = evaluate_chain(chain(0, current=0, cooldown=3600), config, state, 1030)
    assert stage == CHAIN_BROKEN
    assert state["broken_hits"] == 250
    assert delay == 240
    stage, _, _ = evaluate_chain(chain(0, current=0, cooldown=3400), config, state, 1270)
    assert stage is None


def test_chain_break_detected_when_new_chain_started_between_polls():
    config = ChainWatchConfig()
    _, state, _ = evaluate_chain(chain(29, current=40), config, None, 1000)
    stage, state, delay = evaluate_chain(chain(280, current=12, start=1040), config, state, 1045)
    assert (stage, state["broken_hits"], state["stage"], delay) == (CHAIN_BROKEN, 40, 0, 1)
    stage, _, _ = evaluate_chain(chain(280, current=12, start=1040), config, state, 1046)
    assert stage is None


@pytest.mark.parametrize("previous", [
    None,
    {"start": 900, "deadline": 1200, "stage": 0, "current": 50},
    {"start": 900, "deadline": 300, "stage": 3, "current": 50},
])
def test_chain_end_without_recent_warning_is_silent(previous):
    stage, _, _ = evaluate_chain(chain(0, current=0, cooldown=100), ChainWatchConfig(), previous, 1000)
    assert stage is None


def test_chain_break_alert_shows_cooldown(discord_watchers, faction, monkeypatch):
    watcher = discord_watchers
    monkeypatch.setattr("services.discord_faction_watchers.time.time", lambda: 1000)
    watcher.set("chain_saver", "GTS", "channel_id", 555)
    watcher.repository.save_chain_state("GTS", {"start": 900, "deadline": 1010, "stage": 3, "current": 1234})
    watcher.gateway.faction_chain.return_value = chain(0, current=0, cooldown=5025)
    channel = SimpleNamespace(guild=SimpleNamespace(get_role=lambda _: None), send=AsyncMock())
    watcher.channel = AsyncMock(return_value=channel)
    asyncio.run(watcher.poll_chain(faction))
    embed = channel.send.call_args.kwargs["embed"]
    assert embed.title == "[GTS] Chain Saver - Chain broke"
    assert "1,234 hits" in embed.description
    assert "Cooldown: **1h 23m 45s**" in embed.description
    watcher.gateway.faction_chain.return_value = chain(0, current=0, cooldown=0)
    asyncio.run(watcher.poll_chain(faction))
    assert channel.send.await_count == 1


class SettingsStore:
    def __init__(self):
        self.values = {}

    def get_setting(self, key):
        return self.values.get(key)

    def set_setting(self, key, value):
        self.values[key] = str(value)


@pytest.fixture
def discord_watchers(tmp_path, faction):
    discord = pytest.importorskip("discord")
    from discord.ext import commands
    from services.discord_faction_watchers import DiscordFactionWatchers

    async def create():
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
        settings = SimpleNamespace(
            database_path=tmp_path / "discord-watchers.db",
            list_factions=lambda: [faction],
            get_faction=lambda tag: faction if tag == faction.tag else None,
        )
        return DiscordFactionWatchers(bot, settings, Mock(), SettingsStore(), lambda _: True, Mock())

    return asyncio.run(create())


def test_watcher_slash_commands_register_with_channel_and_role_pickers(discord_watchers):
    retal = discord_watchers.bot.tree.get_command("ti_retal")
    chain_saver = discord_watchers.bot.tree.get_command("ti_chain_saver")
    assert retal is not None
    assert chain_saver is not None
    assert [choice.value for choice in retal.get_parameter("mode").choices] == ["all", "war"]
    assert chain_saver.get_parameter("role").type.name == "role"
    assert retal.get_parameter("channel").type.name == "channel"
    assert retal.get_parameter("include_abroad").type.name == "boolean"


def test_retals_edit_original_message_after_fulfillment(discord_watchers, faction, monkeypatch):
    watcher = discord_watchers
    monkeypatch.setattr("services.discord_faction_watchers.time.time", lambda: 1010)
    watcher.set("retal", "GTS", "activated_at", 990)
    watcher.set("retal", "GTS", "channel_id", 555)
    watcher.gateway.faction_attacks.return_value = {"attacks": [attack()]}
    message = SimpleNamespace(id=666, edit=AsyncMock())
    channel = SimpleNamespace(id=555, send=AsyncMock(return_value=message), fetch_message=AsyncMock(return_value=message))
    watcher.channel = AsyncMock(return_value=channel)

    asyncio.run(watcher.poll_retals(faction))
    assert channel.send.await_count == 1
    watcher.gateway.faction_attacks.return_value = {"attacks": [outgoing()]}
    monkeypatch.setattr("services.discord_faction_watchers.time.time", lambda: 1060)
    asyncio.run(watcher.poll_retals(faction))
    assert channel.send.await_count == 1
    assert message.edit.await_count == 1
    assert message.edit.call_args.kwargs["embed"].title == "[GTS] Retal Fulfilled"
    assert message.edit.call_args.kwargs["view"] is None
    assert watcher.repository.notifications("GTS") == []


def test_pending_retal_has_action_buttons_and_mentions_role(discord_watchers, faction, monkeypatch):
    watcher = discord_watchers
    monkeypatch.setattr("services.discord_faction_watchers.time.time", lambda: 1010)
    watcher.set("retal", "GTS", "activated_at", 990)
    watcher.set("retal", "GTS", "channel_id", 555)
    watcher.set("retal", "GTS", "role_id", 777)
    hit = attack()
    hit["code"] = "abc123"
    watcher.gateway.faction_attacks.return_value = {"attacks": [hit]}
    role = SimpleNamespace(id=777, mention="<@&777>")
    channel = SimpleNamespace(
        id=555, guild=SimpleNamespace(get_role=lambda _: role),
        send=AsyncMock(return_value=SimpleNamespace(id=666)),
    )
    watcher.channel = AsyncMock(return_value=channel)
    asyncio.run(watcher.poll_retals(faction))
    kwargs = channel.send.call_args.kwargs
    assert kwargs["content"] == "<@&777>"
    assert kwargs["allowed_mentions"].to_dict() == {"roles": [777], "parse": []}
    assert [(item.label, item.url) for item in kwargs["view"].children] == [
        ("Retal", "https://www.torn.com/page.php?sid=attack&user2ID=77"),
        ("Attack log", "https://www.torn.com/loader.php?sid=attackLog&ID=abc123"),
        ("Profile", "https://www.torn.com/profiles.php?XID=77"),
        ("Faction", "https://www.torn.com/factions.php?step=profile&ID=222"),
    ]


def test_missing_retal_role_still_posts_alert(discord_watchers, faction, monkeypatch):
    watcher = discord_watchers
    monkeypatch.setattr("services.discord_faction_watchers.time.time", lambda: 1010)
    watcher.set("retal", "GTS", "activated_at", 990)
    watcher.set("retal", "GTS", "channel_id", 555)
    watcher.set("retal", "GTS", "role_id", 777)
    watcher.gateway.faction_attacks.return_value = {"attacks": [attack()]}
    channel = SimpleNamespace(
        id=555, guild=SimpleNamespace(get_role=lambda _: None),
        send=AsyncMock(return_value=SimpleNamespace(id=666)),
    )
    watcher.channel = AsyncMock(return_value=channel)
    asyncio.run(watcher.poll_retals(faction))
    assert channel.send.call_args.kwargs["content"] is None
    assert watcher.repository.notifications("GTS") == []


def test_chain_failed_delivery_does_not_consume_warning(discord_watchers, faction, monkeypatch):
    watcher = discord_watchers
    monkeypatch.setattr("services.discord_faction_watchers.time.time", lambda: 1000)
    watcher.set("chain_saver", "GTS", "channel_id", 555)
    watcher.gateway.faction_chain.return_value = chain(119)
    channel = SimpleNamespace(send=AsyncMock(side_effect=RuntimeError("Discord unavailable")))
    watcher.channel = AsyncMock(return_value=channel)
    with pytest.raises(RuntimeError, match="Discord unavailable"):
        asyncio.run(watcher.poll_chain(faction))
    assert watcher.repository.chain_state("GTS") is None
    channel.send.side_effect = None
    asyncio.run(watcher.poll_chain(faction))
    assert watcher.repository.chain_state("GTS")["stage"] == 1
    asyncio.run(watcher.poll_chain(faction))
    assert channel.send.await_count == 2


def test_chain_alert_only_mentions_selected_role(discord_watchers, faction, monkeypatch):
    watcher = discord_watchers
    monkeypatch.setattr("services.discord_faction_watchers.time.time", lambda: 1000)
    watcher.set("chain_saver", "GTS", "channel_id", 555)
    watcher.set("chain_saver", "GTS", "role_id", 777)
    watcher.gateway.faction_chain.return_value = chain(29)
    role = SimpleNamespace(id=777, mention="<@&777>")
    channel = SimpleNamespace(guild=SimpleNamespace(get_role=lambda _: role), send=AsyncMock())
    watcher.channel = AsyncMock(return_value=channel)
    asyncio.run(watcher.poll_chain(faction))
    kwargs = channel.send.call_args.kwargs
    assert kwargs["content"] == "<@&777>"
    assert kwargs["allowed_mentions"].to_dict() == {"roles": [777], "parse": []}


def interaction():
    guild = SimpleNamespace(id=444, me=Mock())
    return SimpleNamespace(
        guild=guild,
        response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )


def alert_channel():
    return SimpleNamespace(
        id=555, mention="<#555>", guild=SimpleNamespace(id=444),
        permissions_for=lambda _: SimpleNamespace(
            view_channel=True, send_messages=True, embed_links=True, mention_everyone=False,
        ),
    )


def test_configure_on_off_and_faction_settings_persist(discord_watchers):
    watcher = discord_watchers
    request = interaction()
    asyncio.run(watcher.configure(request, "retal", "GTS", "on", alert_channel(), mode="war"))
    assert watcher.get("retal", "GTS", "enabled") == "1"
    assert watcher.get("retal", "GTS", "mode") == "war"
    assert watcher.get("retal", "GTH", "enabled") is None
    assert watcher.get("retal", "GTS", "activated_at") is not None
    asyncio.run(watcher.configure(request, "retal", "GTS", "off", None))
    assert watcher.get("retal", "GTS", "enabled") == "0"
    assert watcher.get("retal", "GTS", "channel_id") == "555"


def test_abroad_setting_is_per_faction_persisted_and_reported(discord_watchers):
    watcher = discord_watchers
    request = interaction()
    asyncio.run(watcher.configure(
        request, "retal", "GTS", "configure", alert_channel(), include_abroad=False,
    ))
    assert watcher.get("retal", "GTS", "include_abroad") == "0"
    assert watcher.get("retal", "GTH", "include_abroad", "1") == "1"
    asyncio.run(watcher.configure(request, "retal", "GTS", "status", None))
    assert "Abroad retals: disabled" in request.response.send_message.call_args.args[0]
    watcher.channel = AsyncMock(return_value=alert_channel())
    asyncio.run(watcher.configure(request, "retal", "GTS", "configure", None, mode="war"))
    assert watcher.get("retal", "GTS", "include_abroad") == "0"


def test_poll_retals_honors_abroad_setting(discord_watchers, faction, monkeypatch):
    watcher = discord_watchers
    watcher.set("retal", "GTS", "activated_at", 990)
    watcher.set("retal", "GTS", "include_abroad", "0")
    incoming = attack()
    incoming["modifiers"]["overseas"] = 1
    watcher.gateway.faction_attacks.return_value = {"attacks": [incoming]}
    monkeypatch.setattr("services.discord_faction_watchers.time.time", lambda: 1010)
    watcher.channel = AsyncMock()
    asyncio.run(watcher.poll_retals(faction))
    assert rows(watcher.repository) == []
    watcher.channel.assert_not_called()


def test_invalid_chain_configuration_writes_nothing(discord_watchers):
    watcher = discord_watchers
    request = interaction()
    asyncio.run(watcher.configure(
        request, "chain_saver", "GTS", "on", alert_channel(), warning=20, urgent=60,
    ))
    assert watcher.store.values == {}
    assert "0 < final < urgent < warning" in request.followup.send.call_args.args[0]


def test_configure_requires_actual_manage_permissions(discord_watchers):
    watcher = discord_watchers
    watcher.can_manage = lambda _: False
    request = interaction()
    asyncio.run(watcher.configure(request, "retal", "GTS", "on", alert_channel()))
    assert watcher.store.values == {}
    assert "Manage Channels" in request.response.send_message.call_args.args[0]


def test_missing_channel_is_an_explicit_setup_error(discord_watchers):
    watcher = discord_watchers
    request = interaction()
    asyncio.run(watcher.configure(request, "retal", "GTS", "on", None))
    assert watcher.store.values == {}
    assert "Choose an alert channel" in request.response.send_message.call_args.args[0]


def test_retals_retry_failed_delivery_without_duplicate_records(discord_watchers, faction, monkeypatch):
    watcher = discord_watchers
    monkeypatch.setattr("services.discord_faction_watchers.time.time", lambda: 1010)
    watcher.set("retal", "GTS", "activated_at", 990)
    watcher.set("retal", "GTS", "channel_id", 555)
    watcher.gateway.faction_attacks.return_value = {"attacks": [attack()]}
    channel = SimpleNamespace(id=555, send=AsyncMock(side_effect=RuntimeError("Cannot send")))
    watcher.channel = AsyncMock(return_value=channel)
    asyncio.run(watcher.poll_retals(faction))
    assert len(watcher.repository.notifications("GTS")) == 1
    watcher.logger.warning.assert_called_once()
    channel.send.side_effect = None
    channel.send.return_value = SimpleNamespace(id=666)
    asyncio.run(watcher.poll_retals(faction))
    assert watcher.repository.notifications("GTS") == []
    assert len(rows(watcher.repository)) == 1


def test_retals_edit_original_message_when_missed(discord_watchers, faction, monkeypatch):
    watcher = discord_watchers
    monkeypatch.setattr("services.discord_faction_watchers.time.time", lambda: 1301)
    watcher.set("retal", "GTS", "activated_at", 990)
    watcher.set("retal", "GTS", "channel_id", 555)
    watcher.repository.record_incoming("GTS", normalize_attacks({"attacks": [attack()]})[0])
    watcher.repository.mark_posted("GTS", "1", 555, 666, "pending")
    watcher.gateway.faction_attacks.return_value = {"attacks": []}
    message = SimpleNamespace(id=666, edit=AsyncMock())
    channel = SimpleNamespace(id=555, fetch_message=AsyncMock(return_value=message), send=AsyncMock())
    watcher.channel = AsyncMock(return_value=channel)
    asyncio.run(watcher.poll_retals(faction))
    channel.send.assert_not_awaited()
    assert message.edit.call_args.kwargs["embed"].title == "[GTS] Retal Missed"


def test_chain_command_saves_custom_settings_and_can_clear_role(discord_watchers):
    watcher = discord_watchers
    request = interaction()
    role = SimpleNamespace(
        id=777, guild=request.guild, is_default=lambda: False, mentionable=True,
    )
    asyncio.run(watcher.configure(
        request, "chain_saver", "GTS", "on", alert_channel(),
        role=role, minimum=50, warning=100, urgent=45, final=20,
    ))
    assert watcher.get("chain_saver", "GTS", "enabled") == "1"
    assert watcher.chain_config("GTS") == ChainWatchConfig(50, 100, 45, 20)
    assert watcher.get("chain_saver", "GTS", "role_id") == "777"
    watcher.channel = AsyncMock(return_value=alert_channel())
    asyncio.run(watcher.configure(request, "chain_saver", "GTS", "configure", None, clear_role=True))
    assert watcher.get("chain_saver", "GTS", "role_id") == ""
    assert watcher.chain_config("GTS") == ChainWatchConfig(50, 100, 45, 20)


def test_watcher_start_is_idempotent_and_creates_independent_faction_tasks(discord_watchers):
    watcher = discord_watchers
    second = FactionConfig("GTH", "Heroes", 222, ["test-gth"])
    factions = watcher.settings.list_factions() + [second]
    watcher.settings.list_factions = lambda: factions

    async def run():
        watcher.start()
        initial = dict(watcher.tasks)
        watcher.start()
        assert watcher.tasks == initial
        assert len(watcher.tasks) == 4
        for task in watcher.tasks.values():
            task.cancel()
        await asyncio.gather(*watcher.tasks.values(), return_exceptions=True)

    asyncio.run(run())


def test_off_during_chain_fetch_prevents_alert_and_state_commit(discord_watchers, faction):
    watcher = discord_watchers
    watcher.set("chain_saver", "GTS", "enabled", "1")
    watcher.set("chain_saver", "GTS", "channel_id", 555)

    def fetch(**_kwargs):
        watcher.set("chain_saver", "GTS", "enabled", "0")
        return chain(29)

    watcher.gateway.faction_chain.side_effect = fetch
    watcher.channel = AsyncMock()
    asyncio.run(watcher.poll_chain(faction))
    watcher.channel.assert_not_awaited()
    assert watcher.repository.chain_state("GTS") is None


@pytest.mark.parametrize("kind", ["retal", "chain_saver"])
def test_enabled_background_loop_calls_the_correct_poller(discord_watchers, faction, kind):
    watcher = discord_watchers
    closed = False
    watcher.bot.is_closed = lambda: closed
    watcher.set(kind, faction.tag, "enabled", "1")

    async def poll(_faction):
        nonlocal closed
        closed = True
        return 30

    watcher.poll_retals = AsyncMock(side_effect=poll)
    watcher.poll_chain = AsyncMock(side_effect=poll)

    async def run():
        watcher.wakeups[kind, faction.tag] = asyncio.Event()
        await watcher.run_faction(kind, faction)

    asyncio.run(run())
    expected = watcher.poll_retals if kind == "retal" else watcher.poll_chain
    other = watcher.poll_chain if kind == "retal" else watcher.poll_retals
    expected.assert_awaited_once_with(faction)
    other.assert_not_awaited()


def test_real_settings_and_role_persist_when_controller_is_recreated(discord_watchers):
    from services.discord_bot_service import ReviveDiscordStore
    from services.discord_faction_watchers import DiscordFactionWatchers

    watcher = discord_watchers
    watcher.store = ReviveDiscordStore(watcher.settings.database_path)
    request = interaction()
    asyncio.run(watcher.configure(
        request, "chain_saver", "GTS", "on", alert_channel(),
        minimum=25, warning=100, urgent=45, final=20,
    ))
    watcher.set("chain_saver", "GTS", "role_id", 777)

    async def recreate():
        import discord
        from discord.ext import commands
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
        return DiscordFactionWatchers(
            bot, watcher.settings, watcher.gateway,
            ReviveDiscordStore(watcher.settings.database_path), lambda _: True,
        )

    restored = asyncio.run(recreate())
    assert restored.get("chain_saver", "GTS", "enabled") == "1"
    assert restored.get("chain_saver", "GTS", "channel_id") == "555"
    assert restored.get("chain_saver", "GTS", "role_id") == "777"
    assert restored.chain_config("GTS") == ChainWatchConfig(25, 100, 45, 20)
