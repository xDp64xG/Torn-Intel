from pathlib import Path
import sys
import asyncio
import inspect
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_discord_bot_registers_shoplifting_slash_command(monkeypatch, tmp_path):
    pytest.importorskip("discord")
    from discord.ext import commands
    from services.discord_bot_service import serve_discord_bot

    captured = {}

    def fake_run(bot, *_args, **_kwargs):
        captured["bot"] = bot

    monkeypatch.setattr(commands.Bot, "run", fake_run)
    monkeypatch.setenv("TORN_DATABASE_PATH", str(tmp_path / "discord.db"))

    serve_discord_bot(token="test-token")

    assert captured["bot"].tree.get_command("ti_shoplifting") is not None
    assert captured["bot"].tree.get_command("ti_retal") is not None
    assert captured["bot"].tree.get_command("ti_chain_saver") is not None
    assert captured["bot"].tree.get_command("bankapr") is not None


@pytest.fixture
def shoplifting_bot(monkeypatch, tmp_path):
    from discord.ext import commands
    from config.settings import Settings
    from services.discord_bot_service import serve_discord_bot
    from utils.logger import Logger

    settings = Settings()
    settings.database_path = tmp_path / "shoplifting.db"
    settings.global_api_keys = ["test-key"]
    captured = {}
    channel = SimpleNamespace(id=555, send=AsyncMock())
    payload = {"shoplifting": {"cyber_force": [
        {"title": "Two cameras", "disabled": True}, {"title": "One guard", "disabled": True},
    ]}}
    response = Mock()
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.read = lambda: json.dumps(payload).encode()
    monkeypatch.setattr("services.discord_bot_service.urlopen", lambda *_args, **_kwargs: response)
    monkeypatch.setattr(commands.Bot, "run", lambda bot, *_args, **_kwargs: captured.update(bot=bot))

    def build():
        serve_discord_bot("test-token", settings=settings, logger=Mock(spec=Logger))
        bot = captured["bot"]
        monkeypatch.setattr(bot, "get_channel", Mock(return_value=channel))
        watcher = inspect.getclosurevars(bot.on_ready).nonlocals["shoplifting_alert_watcher"]
        poll = inspect.getclosurevars(watcher).nonlocals["poll_shoplifting_alerts"]
        store = inspect.getclosurevars(poll).nonlocals["revive_store"]
        store.set_setting("shoplifting_cyber_force_enabled", "1")
        store.set_setting("shoplifting_cyber_force_channel_id", "555")
        return SimpleNamespace(poll=poll, store=store)

    return SimpleNamespace(build=build, channel=channel, payload=payload)


@pytest.mark.parametrize("trigger", ["any", "all", "cameras"])
def test_shoplifting_state_survives_bot_restart_and_rearms_on_real_change(shoplifting_bot, trigger):
    env = shoplifting_bot
    first = env.build()
    first.store.set_setting("shoplifting_cyber_force_trigger", trigger)
    asyncio.run(first.poll())
    restarted = env.build()
    asyncio.run(restarted.poll())
    assert env.channel.send.await_count == 1
    env.payload["shoplifting"]["cyber_force"][0]["disabled"] = False
    asyncio.run(restarted.poll())
    env.payload["shoplifting"]["cyber_force"][0]["disabled"] = True
    asyncio.run(restarted.poll())
    assert env.channel.send.await_count == 2


def test_overlapping_shoplifting_watchers_do_not_duplicate_alerts(shoplifting_bot):
    env = shoplifting_bot
    first, second = env.build(), env.build()

    async def send(*_args, **_kwargs):
        await asyncio.sleep(0)

    env.channel.send.side_effect = send

    async def run():
        await asyncio.gather(first.poll(), second.poll())
        await second.poll()

    asyncio.run(run())
    assert env.channel.send.await_count == 1


def test_shoplifting_failed_delivery_does_not_consume_alert(shoplifting_bot):
    env = shoplifting_bot
    bot = env.build()
    env.channel.send.side_effect = RuntimeError("Discord unavailable")
    with pytest.raises(RuntimeError, match="Discord unavailable"):
        asyncio.run(bot.poll())
    assert bot.store.get_setting("shoplifting_cyber_force_state") is None
    env.channel.send.side_effect = None
    asyncio.run(bot.poll())
    asyncio.run(bot.poll())
    assert env.channel.send.await_count == 2


def test_shoplifting_incomplete_payload_preserves_durable_state(shoplifting_bot):
    env = shoplifting_bot
    bot = env.build()
    asyncio.run(bot.poll())
    saved = bot.store.get_setting("shoplifting_cyber_force_state")
    obstacles = env.payload["shoplifting"].pop("cyber_force")
    with pytest.raises(ValueError, match="security"):
        asyncio.run(bot.poll())
    assert bot.store.get_setting("shoplifting_cyber_force_state") == saved
    env.payload["shoplifting"]["cyber_force"] = obstacles
    asyncio.run(bot.poll())
    assert env.channel.send.await_count == 1


def test_shoplifting_changed_trigger_resets_durable_state(shoplifting_bot):
    env = shoplifting_bot
    bot = env.build()
    asyncio.run(bot.poll())
    bot.store.set_setting("shoplifting_cyber_force_trigger", "all")
    asyncio.run(bot.poll())
    asyncio.run(bot.poll())
    assert env.channel.send.await_count == 2