import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from discord.ext import commands

from gateways.torn_gateway import TornGateway
from services.discord_bank_apr import DiscordBankApr, bank_rates, rates_embed
from services.discord_bot_service import ReviveDiscordStore


RATES = {"1w": 37.08, "2w": 38.04, "1m": 44.61, "2m": 41.96, "3m": 48.97}


@pytest.fixture
def watcher(tmp_path):
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
    channel = SimpleNamespace(id=555, send=AsyncMock())
    bot.get_channel = Mock(return_value=channel)
    gateway = Mock()
    gateway.torn_bank.return_value = {"bank": dict(RATES)}
    store = ReviveDiscordStore(tmp_path / "apr.db")
    store.set_setting("bank_apr_channel_id", "555")
    service = DiscordBankApr(bot, gateway, store, lambda _: True)
    return SimpleNamespace(service=service, bot=bot, channel=channel, gateway=gateway, store=store)


def test_bank_gateway_uses_v1_torn_bank_and_all_pool():
    settings = SimpleNamespace(base_url="https://api.torn.com", api_key="test-key", comment="Torn Intel",
                               max_retries=1, retry_backoff_base=2, request_delay=0)
    http = Mock()
    gateway = TornGateway(http, settings, Mock())
    gateway.torn_bank()
    assert http.get.call_args.args[0] == "https://api.torn.com/torn/"
    assert http.get.call_args.kwargs["params"] == {
        "key": "test-key", "comment": "TornIntel", "selections": "bank",
    }
    assert http.get.call_args.kwargs["pool"] == "ALL"


def test_apr_commands_are_registered_and_calculate_best_rate(watcher):
    group = watcher.bot.tree.get_command("bankapr")
    assert {command.name for command in group.commands} == {"rates", "calculate", "channel"}
    embed = rates_embed(bank_rates({"bank": RATES}), 2_000_000_000)
    assert len(embed.fields) == 5
    assert [field.name for field in embed.fields if "Best" in field.name] == ["3m - 48.97% APR - Best"]
    assert embed.fields[0].value == "Profit: ~$14,222,466\nTotal: ~$2,014,222,466\nProfit/day: ~$2,031,781"


def test_equal_best_rates_are_all_highlighted():
    rates = {**RATES, "1w": 48.97}
    embed = rates_embed(rates)
    assert sum("Best" in field.name for field in embed.fields) == 2


@pytest.mark.parametrize("merits", [0, 3, 10])
def test_comparison_shows_each_scenario_for_every_term(merits):
    balance = 2_000_000_000
    embed = rates_embed(RATES, balance, merit_levels=merits)
    assert len(embed.fields) == 5
    for field, (term, days) in zip(embed.fields, [("1w", 7), ("2w", 14), ("1m", 30), ("2m", 60), ("3m", 90)]):
        assert term in field.name
        for label, multiplier in (
            ("No perks", 1),
            ("TCI only", 1.1),
            (f"{merits} merits only", 1 + merits * 0.05),
            (f"{merits} merits + TCI", (1 + merits * 0.05) * 1.1),
        ):
            effective_rate = RATES[term] * multiplier
            profit = balance * effective_rate / 100 * days / 365
            assert f"{label} ({effective_rate:.2f}% APR)" in field.value
            assert f"Profit: ~${profit:,.0f}" in field.value
            assert f"Total: ~${balance + profit:,.0f}" in field.value
            assert f"Profit/day: ~${profit / days:,.0f}" in field.value
        assert len(field.value) <= 1024
    assert len(embed) <= 6000


@pytest.mark.parametrize("merits", [-1, 11])
def test_comparison_rejects_invalid_merit_levels(merits):
    with pytest.raises(ValueError, match="merit"):
        rates_embed(RATES, 1_000_000, merit_levels=merits)


def test_max_perks_example_uses_multiplicative_bonuses():
    first = rates_embed(RATES, 2_000_000_000, merit_levels=10).fields[0].value
    assert "**TCI only (40.79% APR)**\nProfit: ~$15,644,712" in first
    assert "**10 merits only (55.62% APR)**\nProfit: ~$21,333,699" in first
    assert "**10 merits + TCI (61.18% APR)**\nProfit: ~$23,467,068" in first
    assert "Total: ~$2,023,467,068\nProfit/day: ~$3,352,438" in first


@pytest.mark.parametrize("balance", [0, -1, 2_000_000_001])
def test_invalid_balance_is_rejected(balance):
    with pytest.raises(ValueError, match="Balance"):
        rates_embed(RATES, balance)


@pytest.mark.parametrize("payload", [
    {"error": {"code": 2}}, {}, {"bank": {"1w": 37}},
    {"bank": {**RATES, "1w": float("nan")}},
    {"bank": {**RATES, "1w": True}},
])
def test_invalid_api_response_is_rejected(payload):
    with pytest.raises(ValueError):
        bank_rates(payload)


def test_alerts_compare_durable_baseline_and_retry_failed_posts(watcher):
    async def run():
        service = watcher.service
        await service.poll()
        await service.poll()
        assert watcher.channel.send.await_count == 1
        restarted = DiscordBankApr(
            commands.Bot(command_prefix="!", intents=discord.Intents.none()),
            watcher.gateway, watcher.store, lambda _: True,
        )
        restarted.bot.get_channel = Mock(return_value=watcher.channel)
        watcher.gateway.torn_bank.return_value["bank"]["3m"] = 50
        watcher.channel.send.side_effect = RuntimeError("unavailable")
        with pytest.raises(RuntimeError):
            await restarted.poll()
        assert json.loads(watcher.store.get_setting("bank_apr_rates"))["3m"] == 48.97
        watcher.channel.send.side_effect = None
        await restarted.poll()
        await restarted.poll()
        assert watcher.channel.send.await_count == 3
        embed = watcher.channel.send.await_args.kwargs["embed"]
        assert "Was 48.97%" in embed.fields[-1].value
        assert json.loads(watcher.store.get_setting("bank_apr_rates"))["3m"] == 50

    asyncio.run(run())


def test_existing_baseline_posts_once_after_upgrade(watcher):
    async def run():
        watcher.store.set_setting("bank_apr_rates", json.dumps(RATES))
        await watcher.service.poll()
        await watcher.service.poll()
        assert watcher.channel.send.await_count == 1
        assert watcher.channel.send.await_args.kwargs["embed"].fields[-1].name == "3m - 48.97% APR - Best"

    asyncio.run(run())


def test_initial_post_is_retried_after_delivery_failure(watcher):
    async def run():
        watcher.channel.send.side_effect = RuntimeError("unavailable")
        with pytest.raises(RuntimeError):
            await watcher.service.poll()
        assert not watcher.store.get_setting("bank_apr_rates")
        watcher.channel.send.side_effect = None
        await watcher.service.poll()
        await watcher.service.poll()
        assert watcher.channel.send.await_count == 2

    asyncio.run(run())


def test_invalid_api_result_does_not_replace_baseline(watcher):
    async def run():
        await watcher.service.poll()
        saved = watcher.store.get_setting("bank_apr_rates")
        watcher.gateway.torn_bank.return_value = {"bank": {}}
        with pytest.raises(ValueError):
            await watcher.service.poll()
        assert watcher.store.get_setting("bank_apr_rates") == saved

    asyncio.run(run())


def test_calculate_command_shows_estimate_and_hides_request_errors(watcher):
    async def run():
        interaction = SimpleNamespace(
            response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()),
        )
        command = watcher.bot.tree.get_command("bankapr").get_command("calculate")
        merits = command.get_parameter("merit_levels")
        assert (merits.min_value, merits.max_value) == (0, 10)
        await command.callback(interaction, 2_000_000_000)
        assert "Profit/day" in interaction.followup.send.await_args.kwargs["embed"].fields[0].value
        assert "10 merits + TCI" in interaction.followup.send.await_args.kwargs["embed"].fields[0].value
        await command.callback(interaction, 1_000_000, 3)
        assert "3 merits + TCI" in interaction.followup.send.await_args.kwargs["embed"].fields[0].value
        watcher.gateway.torn_bank.side_effect = RuntimeError("key=secret")
        await command.callback(interaction, 1)
        assert "secret" not in str(interaction.followup.send.await_args)
        assert interaction.followup.send.await_args.kwargs["ephemeral"] is True

    asyncio.run(run())


def test_configuring_and_disabling_channel_resets_baseline(watcher):
    async def run():
        guild = SimpleNamespace(id=1, me=object())
        channel = SimpleNamespace(
            id=777, mention="<#777>", guild=guild,
            permissions_for=Mock(return_value=SimpleNamespace(view_channel=True, send_messages=True, embed_links=True)),
        )
        interaction = SimpleNamespace(guild=guild, response=SimpleNamespace(send_message=AsyncMock()))
        command = watcher.bot.tree.get_command("bankapr").get_command("channel")
        watcher.store.set_setting("bank_apr_rates", json.dumps(RATES))
        watcher.store.set_setting("bank_apr_announced_channel_id", "555")
        await command.callback(interaction, channel, False)
        assert watcher.store.get_setting("bank_apr_channel_id") == "777"
        assert watcher.store.get_setting("bank_apr_rates") == ""
        assert watcher.store.get_setting("bank_apr_announced_channel_id") == ""
        watcher.store.set_setting("bank_apr_rates", json.dumps(RATES))
        watcher.store.set_setting("bank_apr_announced_channel_id", "777")
        await command.callback(interaction, None, True)
        assert watcher.store.get_setting("bank_apr_channel_id") == ""
        assert watcher.store.get_setting("bank_apr_rates") == ""
        assert watcher.store.get_setting("bank_apr_announced_channel_id") == ""

    asyncio.run(run())
