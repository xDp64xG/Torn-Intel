import asyncio
import inspect
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import FactionConfig, Settings
from repositories.bank_request_repository import BANK_REQUEST_TIMEOUT_SECONDS, BankRequestRepository, bank_request_expiry
from services.database import Database
from services.discord_bot_service import BANK_FULFILL_PREFIX, ReviveDiscordStore, serve_discord_bot
from utils.logger import Logger


NOW = 200000


@pytest.fixture
def env(monkeypatch, tmp_path):
    clock = SimpleNamespace(now=NOW)
    monkeypatch.setattr("services.discord_bot_service.time.time", lambda: clock.now)
    path = tmp_path / "bank.db"
    store = ReviveDiscordStore(path)
    store.set_user_torn_id(7, 22)
    row = store.create_bank_request(
        requester_id=22, requester_name="Requester", amount=1000, faction_tag="GTS",
    )
    return SimpleNamespace(clock=clock, store=store, path=path, request_id=row["request_id"])


def make_bot(env, monkeypatch, logger=None):
    from discord.ext import commands

    captured = {}
    monkeypatch.setenv("TORN_DATABASE_PATH", str(env.path))
    settings = Settings()
    faction = FactionConfig("GTS", "Saints", 111, ["test-key"])
    settings.factions = {"GTS": faction}
    settings.default_faction = faction
    settings.api_keys = ["test-key"]
    gateway = Mock()
    gateway.faction_funds_news.return_value = {"fundsnews": {}}
    monkeypatch.setattr(commands.Bot, "run", lambda bot, *_args, **_kwargs: captured.update(bot=bot))
    serve_discord_bot(token="test-token", settings=settings, gateway=gateway, logger=logger)
    bot = captured["bot"]
    listener = next(item for item in bot.extra_events["on_interaction"] if item.__name__ == "bank_request_button_listener")
    claim = inspect.getclosurevars(listener).nonlocals["claim_bank_request"]
    build = inspect.getclosurevars(claim).nonlocals["build_bank_request_message"]
    watcher = inspect.getclosurevars(bot.on_ready).nonlocals["bank_request_alert_watcher"]
    context = inspect.getclosurevars(watcher).nonlocals
    dm_user = SimpleNamespace(send=AsyncMock())
    monkeypatch.setattr(bot, "get_user", Mock(return_value=dm_user))
    return SimpleNamespace(
        bot=bot, gateway=gateway, listener=listener, claim=claim, build=build,
        verify=context["verify_in_process_bank_requests"], expire=context["expire_stale_bank_requests"],
        post=context["post_bank_request_alerts"],
        dm_user=dm_user,
    )


def banker_interaction(request_id, user_id=8, name="Banker"):
    return SimpleNamespace(
        type=discord.InteractionType.component,
        data={"custom_id": BANK_FULFILL_PREFIX + request_id},
        user=SimpleNamespace(
            id=user_id, display_name=name,
            guild_permissions=SimpleNamespace(administrator=True),
        ),
        response=SimpleNamespace(edit_message=AsyncMock(), send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )


def test_fulfill_tracks_banker_then_same_button_becomes_vault_link(env, monkeypatch):
    bot = make_bot(env, monkeypatch)
    _embed, pending_view = bot.build(env.store.get_bank_request(env.request_id))
    fulfill = next(button for button in pending_view.children if button.label == "Fulfill")
    assert fulfill.url is None
    assert fulfill.custom_id == BANK_FULFILL_PREFIX + env.request_id
    env.clock.now += 10
    interaction = banker_interaction(env.request_id)

    asyncio.run(bot.listener(interaction))

    row = env.store.get_bank_request(env.request_id)
    assert row["claimed_by"] == "Banker"
    assert row["status"] == "in_process"
    history = env.store.bank_claim_history(env.request_id)
    assert history[0]["banker_discord_id"] == "8"
    updated_view = interaction.response.edit_message.call_args.kwargs["view"]
    link = next(button for button in updated_view.children if button.label == "Fulfill")
    assert link.style == discord.ButtonStyle.link
    assert link.custom_id is None
    assert "giveMoneyTo=22&money=1000" in link.url
    assert all(button.label != "Open Vault" for button in updated_view.children)
    assert "view" not in interaction.followup.send.call_args.kwargs
    assert "same Fulfill button" in interaction.followup.send.call_args.args[0]


def test_repeated_click_does_not_change_banker_or_duplicate_claim(env, monkeypatch):
    bot = make_bot(env, monkeypatch)
    asyncio.run(bot.claim(banker_interaction(env.request_id), env.request_id))
    second = banker_interaction(env.request_id, 9, "SecondBanker")
    asyncio.run(bot.claim(second, env.request_id))
    assert env.store.get_bank_request(env.request_id)["claimed_by"] == "Banker"
    assert len(env.store.bank_claim_history(env.request_id)) == 1
    assert "already in_process" in second.followup.send.call_args.args[0]
    assert bot.dm_user.send.call_count == 1


def test_banker_timeout_resumes_existing_request_without_expiry_dm(env, monkeypatch):
    bot = make_bot(env, monkeypatch)
    env.clock.now = NOW + 3590
    env.store.claim_bank_request(env.request_id, "SlowBanker", 8)
    env.clock.now += 300

    asyncio.run(bot.expire())
    assert env.store.get_bank_request(env.request_id)["status"] == "in_process"
    bot.dm_user.send.assert_not_called()
    asyncio.run(bot.verify())

    row = env.store.get_bank_request(env.request_id)
    assert row["status"] == "pending"
    assert row["request_id"] == env.request_id
    assert row["claimed_at"] is None
    assert row["claimed_by"] is None
    assert bank_request_expiry(row) == NOW + 3900
    assert bank_request_expiry(row) - env.clock.now == 10
    dm = bot.dm_user.send.call_args.kwargs["embed"]
    assert dm.title == "Withdrawal Still Pending"
    assert "countdown has resumed" in dm.description
    assert "do not need to submit another request" in dm.description
    assert "Submit a new request" not in dm.description
    asyncio.run(bot.expire())
    assert env.store.get_bank_request(env.request_id)["status"] == "pending"
    env.clock.now += 10
    asyncio.run(bot.expire())
    assert env.store.get_bank_request(env.request_id)["status"] == "expired"
    assert bot.dm_user.send.call_args.kwargs["embed"].title == "Withdrawal Request Expired"


def test_prior_timed_out_bankers_persist_across_reclaims_and_final_fulfillment(env, monkeypatch):
    bot = make_bot(env, monkeypatch)
    env.clock.now = NOW + 100
    env.store.claim_bank_request(env.request_id, "First", 8)
    env.clock.now += 300
    env.store.release_bank_request(env.request_id, "First timed out")
    env.clock.now += 20
    env.store.claim_bank_request(env.request_id, "Second", 9)
    env.clock.now += 300
    env.store.release_bank_request(env.request_id, "Second timed out")
    restarted = ReviveDiscordStore(env.path)
    assert [item["banker_name"] for item in restarted.bank_claim_history(env.request_id)] == ["First", "Second"]
    embed, _view = bot.build(restarted.get_bank_request(env.request_id))
    history = next(field.value for field in embed.fields if field.name == "Previous Bankers")
    assert "First" in history and "Second" in history
    assert restarted.get_bank_request(env.request_id)["created_at"] == NOW
    assert bank_request_expiry(restarted.get_bank_request(env.request_id)) == NOW + 4200
    env.clock.now += 20
    restarted.claim_bank_request(env.request_id, "Third", 10)
    restarted.resolve_bank_request(env.request_id, "fulfilled", "Third", "Payment found")
    final = restarted.bank_claim_history(env.request_id)
    assert [item["outcome"] for item in final] == ["timed_out", "timed_out", "fulfilled"]
    embed, view = bot.build(restarted.get_bank_request(env.request_id))
    assert view is None
    assert any(field.name == "Previous Bankers" for field in embed.fields)


def test_stale_expiry_scan_cannot_expire_a_new_banker_claim(env):
    env.clock.now = NOW + 3599
    assert env.store.claim_bank_request(env.request_id, "Banker", 8)
    env.clock.now += 10
    assert not env.store.resolve_bank_request(env.request_id, "expired", "timeout")
    assert env.store.get_bank_request(env.request_id)["status"] == "in_process"


def test_timeout_release_is_guarded_against_a_newer_claim(env):
    env.clock.now += 20
    env.store.claim_bank_request(env.request_id, "First", 8)
    old_claim_time = env.clock.now
    env.clock.now += 300
    env.store.release_bank_request(env.request_id, "Timed out", old_claim_time)
    env.clock.now += 1
    env.store.claim_bank_request(env.request_id, "Second", 9)
    assert not env.store.release_bank_request(env.request_id, "Stale checker", old_claim_time)
    assert env.store.get_bank_request(env.request_id)["claimed_by"] == "Second"


def test_expired_pending_request_cannot_be_claimed(env):
    env.clock.now += BANK_REQUEST_TIMEOUT_SECONDS
    assert not env.store.claim_bank_request(env.request_id, "TooLate", 8)
    assert env.store.bank_claim_history(env.request_id) == []


@pytest.mark.parametrize("failure", [
    {"error": {"code": 16, "error": "No access"}},
    {},
    None,
    RuntimeError("Network unavailable"),
])
def test_unavailable_faction_logs_do_not_release_banker_or_notify_requester(env, monkeypatch, failure, caplog):
    bot = make_bot(env, monkeypatch)
    env.clock.now += 10
    env.store.claim_bank_request(env.request_id, "Banker", 8)
    env.clock.now += 301
    if isinstance(failure, Exception):
        bot.gateway.faction_funds_news.side_effect = failure
    else:
        bot.gateway.faction_funds_news.return_value = failure
    asyncio.run(bot.verify())
    assert env.store.get_bank_request(env.request_id)["status"] == "in_process"
    assert "verification unavailable" in caplog.text
    bot.dm_user.send.assert_not_called()


def test_verified_payment_still_resolves_request_with_actual_banker(env, monkeypatch):
    bot = make_bot(env, monkeypatch)
    env.clock.now += 10
    env.store.claim_bank_request(env.request_id, "ClaimedBanker", 8)
    bot.gateway.faction_funds_news.return_value = {"fundsnews": {"1": {
        "timestamp": env.clock.now + 1,
        "news": '<a href="profiles.php?XID=33">PayingBanker</a> gave $1,000 to <a href="profiles.php?XID=22">Requester</a>',
    }}}
    env.clock.now += 2
    asyncio.run(bot.verify())
    row = env.store.get_bank_request(env.request_id)
    assert row["status"] == "fulfilled"
    assert row["resolved_by"] == "PayingBanker"
    assert env.store.bank_claim_history(env.request_id)[0]["outcome"] == "fulfilled"
    assert bot.dm_user.send.call_args.kwargs["embed"].title == "Withdrawal Fulfilled"


def test_pending_request_expiry_not_processing_time_determines_staleness(env):
    env.clock.now += 20
    env.store.claim_bank_request(env.request_id, "Banker", 8)
    env.clock.now += 300
    env.store.release_bank_request(env.request_id, "Timed out")
    env.clock.now = NOW + 3601
    assert env.store.list_stale_bank_requests(env.clock.now - BANK_REQUEST_TIMEOUT_SECONDS) == []
    env.clock.now = NOW + 3900
    assert len(env.store.list_stale_bank_requests(env.clock.now - BANK_REQUEST_TIMEOUT_SECONDS)) == 1


def test_legacy_current_claim_is_migrated_into_timeout_history(env):
    with sqlite3.connect(env.path) as conn:
        conn.execute(
            "UPDATE bank_requests SET status = 'in_process', claimed_by = 'LegacyBanker', claimed_at = ? WHERE request_id = ?",
            (NOW + 10, env.request_id),
        )
    env.clock.now = NOW + 310
    assert env.store.release_bank_request(env.request_id, "Timed out")
    history = env.store.bank_claim_history(env.request_id)
    assert history[0]["banker_name"] == "LegacyBanker"
    assert history[0]["outcome"] == "timed_out"
    assert bank_request_expiry(env.store.get_bank_request(env.request_id)) == NOW + 3900


def test_history_embed_is_bounded_but_database_keeps_all_bankers(env, monkeypatch):
    bot = make_bot(env, monkeypatch)
    for index in range(8):
        env.clock.now += 10
        env.store.claim_bank_request(env.request_id, f"Banker{index}", index)
        env.clock.now += 300
        env.store.release_bank_request(env.request_id, "Timed out")
    embed, _view = bot.build(env.store.get_bank_request(env.request_id))
    text = next(field.value for field in embed.fields if field.name == "Previous Bankers")
    assert "3 earlier timed-out claims retained" in text
    assert "Banker7" in text
    assert len(text) <= 1024
    assert len(env.store.bank_claim_history(env.request_id)) == 8


def test_banker_timeout_does_not_queue_cancelled_or_expired_userscript_notification(env):
    env.clock.now += 10
    env.store.claim_bank_request(env.request_id, "Banker", 8)
    env.clock.now += 300
    env.store.release_bank_request(env.request_id, "Banker timed out; request still pending")
    database = Database(SimpleNamespace(database_path=env.path), Mock())
    try:
        repository = BankRequestRepository(database)
        assert repository.pop_userscript_notifications(22) == []
        env.clock.now = NOW + 3900
        assert env.store.resolve_bank_request(env.request_id, "expired", "timeout")
        notifications = repository.pop_userscript_notifications(22)
        assert len(notifications) == 1
        assert notifications[0]["status"] == "expired"
        assert repository.pop_userscript_notifications(22) == []
    finally:
        database.close()


def test_non_banker_cannot_claim_or_open_vault_through_interaction(env, monkeypatch):
    bot = make_bot(env, monkeypatch)
    caller = banker_interaction(env.request_id)
    caller.user.guild_permissions = SimpleNamespace(administrator=False, manage_guild=False)
    caller.user.guild = None
    caller.user.roles = []
    asyncio.run(bot.listener(caller))
    assert env.store.get_bank_request(env.request_id)["status"] == "pending"
    assert env.store.bank_claim_history(env.request_id) == []
    assert caller.response.send_message.call_args.args[0] == "Only a banker can fulfill this request."
    caller.response.edit_message.assert_not_called()


def test_cancelled_current_claim_has_a_persistent_terminal_outcome(env):
    env.clock.now += 10
    env.store.claim_bank_request(env.request_id, "Banker", 8)
    env.clock.now += 20
    assert env.store.resolve_bank_request(env.request_id, "cancelled", "Requester", "No longer needed")
    assert env.store.bank_claim_history(env.request_id)[0]["outcome"] == "cancelled"
    assert not env.store.release_bank_request(env.request_id, "Timeout")
    assert env.store.get_bank_request(env.request_id)["status"] == "cancelled"


def test_history_deadline_and_current_claim_survive_bot_restart(env):
    env.clock.now += 10
    env.store.claim_bank_request(env.request_id, "First", 8)
    env.clock.now += 300
    env.store.release_bank_request(env.request_id, "Timed out")
    env.clock.now += 10
    env.store.claim_bank_request(env.request_id, "Second", 9)
    restarted = ReviveDiscordStore(env.path)
    assert restarted.get_bank_request(env.request_id)["status"] == "in_process"
    assert bank_request_expiry(restarted.get_bank_request(env.request_id)) == NOW + 3900
    env.clock.now += 300
    restarted.release_bank_request(env.request_id, "Second timed out")
    assert bank_request_expiry(restarted.get_bank_request(env.request_id)) == NOW + 4200
    assert [item["outcome"] for item in restarted.bank_claim_history(env.request_id)] == ["timed_out", "timed_out"]


@pytest.mark.parametrize("source", ["discord-withdraw", "tampermonkey-bank"])
def test_overlapping_bank_watchers_post_each_request_once(env, monkeypatch, source):
    bot = make_bot(env, monkeypatch, logger=Mock(spec=Logger))
    env.store.set_setting("bank_channel_id_GTS", "555")
    with sqlite3.connect(env.path) as conn:
        conn.execute("UPDATE bank_requests SET source = ?", (source,))

    async def send(**_kwargs):
        await asyncio.sleep(0)
        return SimpleNamespace(id=666)

    channel = SimpleNamespace(id=555, guild=None, send=AsyncMock(side_effect=send))
    monkeypatch.setattr(bot.bot, "get_channel", Mock(return_value=channel))

    async def run():
        await asyncio.gather(bot.post(set()), bot.post(set()))
        await bot.post(set())

    asyncio.run(run())
    assert channel.send.await_count == 1
    assert env.store.get_bank_request(env.request_id)["message_id"] == "666"
    assert bot.dm_user.send.await_count == 1


def test_bank_post_failure_retries_same_request(env, monkeypatch):
    bot = make_bot(env, monkeypatch)
    env.store.set_setting("bank_channel_id_GTS", "555")
    channel = SimpleNamespace(
        id=555, guild=None,
        send=AsyncMock(side_effect=[RuntimeError("Discord unavailable"), SimpleNamespace(id=666)]),
    )
    monkeypatch.setattr(bot.bot, "get_channel", Mock(return_value=channel))
    asyncio.run(bot.post(set()))
    assert env.store.get_bank_request(env.request_id)["discord_posted_at"] is None
    asyncio.run(bot.post(set()))
    assert env.store.get_bank_request(env.request_id)["message_id"] == "666"
    assert len(env.store.list_bank_requests_by_status("pending")) == 1


def test_withdraw_command_reprocessing_keeps_one_request(env, monkeypatch):
    bot = make_bot(env, monkeypatch)
    faction = FactionConfig("GTS", "Saints", 111, ["test-key"])
    monkeypatch.setattr("services.discord_bot_service.resolve_withdrawal", Mock(return_value={
        "amount": 1000, "faction": faction, "requested_text": "1k", "balance": 5000, "capped": False,
    }))
    interaction = SimpleNamespace(
        id=98765, guild=SimpleNamespace(id=444),
        user=SimpleNamespace(id=7, display_name="Requester", roles=[SimpleNamespace(name="Saints")]),
        response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()),
    )
    command = bot.bot.tree.get_command("ti_withdraw")
    asyncio.run(command.callback(interaction, "1k"))
    env.clock.now += 10
    asyncio.run(command.callback(interaction, "1k"))
    assert env.store.get_bank_request("bankreq:discord:98765")["amount"] == 1000
    assert len(env.store.list_bank_requests_by_status("pending")) == 2  # Includes the fixture's request.
