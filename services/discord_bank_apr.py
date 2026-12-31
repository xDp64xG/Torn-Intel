"""Bank APR commands and hourly change notifications."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time

import discord
from discord import app_commands


TERMS = {"1w": 7, "2w": 14, "1m": 30, "2m": 60, "3m": 90}
MAX_BALANCE = 2_000_000_000


def bank_rates(payload):
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError(f"Torn bank API error: {payload.get('error') if isinstance(payload, dict) else 'invalid response'}")
    bank = payload.get("bank")
    if not isinstance(bank, dict):
        raise ValueError("Torn bank response is missing bank rates.")
    rates = {}
    for term in TERMS:
        value = bank.get(term)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"Torn bank response has an invalid {term} rate.")
        rates[term] = float(value)
    return rates


def rates_embed(rates, balance=None, previous=None, *, merit_levels=None):
    if balance is not None and not 0 < balance <= MAX_BALANCE:
        raise ValueError("Balance must be between $1 and $2,000,000,000.")
    if merit_levels is not None and (
        isinstance(merit_levels, bool) or not isinstance(merit_levels, int) or not 0 <= merit_levels <= 10
    ):
        raise ValueError("Bank interest merit levels must be between 0 and 10.")
    if merit_levels is not None and balance is None:
        raise ValueError("An investment balance is required for a merit comparison.")
    embed = discord.Embed(title="Torn Bank APR", color=0x2ecc71)
    best = max(rates.values())
    for term, days in TERMS.items():
        rate = rates[term]
        label = f"{term} - {rate:.2f}% APR" + (" - Best" if rate == best else "")
        text = ""
        if previous is not None and previous[term] != rate:
            text = f"Was {previous[term]:.2f}% ({rate - previous[term]:+.2f} percentage points)\n"
        if balance is not None:
            scenarios = [("No perks", 1.0)]
            if merit_levels is not None:
                merit_multiplier = 1 + merit_levels * 0.05
                scenarios += [
                    ("TCI only", 1.1),
                    (f"{merit_levels} merits only", merit_multiplier),
                    (f"{merit_levels} merits + TCI", merit_multiplier * 1.1),
                ]
            for name, multiplier in scenarios:
                effective_rate = rate * multiplier
                profit = balance * effective_rate / 100 * days / 365
                if merit_levels is not None:
                    text += f"**{name} ({effective_rate:.2f}% APR)**\n"
                text += f"Profit: ~${profit:,.0f}\nTotal: ~${balance + profit:,.0f}\nProfit/day: ~${profit / days:,.0f}\n"
            text = text.rstrip()
        embed.add_field(name=label, value=text or "Current rate", inline=merit_levels is None)
    if balance is not None:
        embed.description = f"Estimated return on ${balance:,}."
        if merit_levels is not None:
            embed.description += " Scenarios only; your perks are not detected."
            embed.set_footer(
                text="Merits: +5% per level; TCI: +10%; bonuses multiply. Simple APR; 365-day year, 30-day months. Estimates exclude other bonuses and rounding."
            )
        else:
            embed.set_footer(text="Simple APR, 365-day year; months estimated as 30 days. Excludes personal bonuses and rounding.")
    return embed


class DiscordBankApr:
    def __init__(self, bot, gateway, store, can_manage, logger=None):
        self.bot = bot
        self.gateway = gateway
        self.store = store
        self.can_manage = can_manage
        self.logger = logger or logging.getLogger(__name__)
        self.task = None
        self.wakeup = asyncio.Event()
        self.register_commands()

    async def fetch(self):
        if self.gateway is None:
            raise ValueError("Torn API gateway is unavailable.")
        return bank_rates(await asyncio.to_thread(self.gateway.torn_bank))

    async def poll(self):
        channel_id = self.store.get_setting("bank_apr_channel_id")
        if not channel_id:
            return
        rates = await self.fetch()
        if self.store.get_setting("bank_apr_channel_id") != channel_id:
            return
        saved = self.store.get_setting("bank_apr_rates")
        previous = bank_rates({"bank": json.loads(saved)}) if saved else None
        announced_channel = self.store.get_setting("bank_apr_announced_channel_id")
        if announced_channel != channel_id or previous is None or previous != rates:
            channel = self.bot.get_channel(int(channel_id)) or await self.bot.fetch_channel(int(channel_id))
            await channel.send(embed=rates_embed(rates, previous=previous), allowed_mentions=discord.AllowedMentions.none())
        self.store.set_setting("bank_apr_rates", json.dumps(rates, sort_keys=True))
        if announced_channel != channel_id:
            self.store.set_setting("bank_apr_announced_channel_id", channel_id)

    def start(self):
        if self.task is None or self.task.done():
            if self.task is not None and not self.task.cancelled() and self.task.exception():
                self.logger.error(f"Bank APR watcher stopped: {self.task.exception()}")
            self.task = asyncio.create_task(self.run())

    async def run(self):
        while not self.bot.is_closed():
            self.wakeup.clear()
            started = time.monotonic()
            try:
                await self.poll()
            except Exception as exc:
                self.logger.warning(f"Bank APR watcher failed: {type(exc).__name__}")
            try:
                await asyncio.wait_for(self.wakeup.wait(), timeout=max(1, 3600 - (time.monotonic() - started)))
            except asyncio.TimeoutError:
                pass

    def register_commands(self):
        group = app_commands.Group(name="bankapr", description="Bank APR rates and investment estimates")

        async def show(interaction, balance=None, merit_levels=None):
            await interaction.response.defer(thinking=True)
            try:
                rates = await self.fetch()
                embed = rates_embed(rates, balance, merit_levels=merit_levels)
            except Exception as exc:
                self.logger.warning(f"Bank APR command failed: {type(exc).__name__}")
                await interaction.followup.send(
                    f"Could not retrieve bank rates ({type(exc).__name__}). Check the API configuration and try again.",
                    ephemeral=True,
                )
                return
            await interaction.followup.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

        @group.command(name="rates", description="Show current rates, optionally estimating an investment")
        @app_commands.describe(balance="Investment amount from $1 to $2 billion")
        async def rates(interaction: discord.Interaction, balance: app_commands.Range[int, 1, MAX_BALANCE] | None = None):
            await show(interaction, balance)

        @group.command(name="calculate", description="Compare returns with merits and the TCI stock benefit")
        @app_commands.describe(
            balance="Investment amount from $1 to $2 billion",
            merit_levels="Bank interest merit levels to compare (0-10, default 10)",
        )
        async def calculate(
            interaction: discord.Interaction,
            balance: app_commands.Range[int, 1, MAX_BALANCE],
            merit_levels: app_commands.Range[int, 0, 10] = 10,
        ):
            await show(interaction, balance, merit_levels)

        @group.command(name="channel", description="View, set, or disable hourly APR change alerts")
        @app_commands.describe(channel="Alert channel; omit to view status", disable="Disable APR change alerts")
        async def channel(
            interaction: discord.Interaction, channel: discord.TextChannel | None = None, disable: bool = False,
        ):
            if interaction.guild is None or not self.can_manage(interaction):
                await interaction.response.send_message("Manage Channels permission is required in a server.", ephemeral=True)
                return
            if channel is not None and disable:
                await interaction.response.send_message("Choose a channel or disable alerts, not both.", ephemeral=True)
                return
            if disable:
                self.store.set_setting("bank_apr_channel_id", "")
                self.store.set_setting("bank_apr_rates", "")
                self.store.set_setting("bank_apr_announced_channel_id", "")
                self.wakeup.set()
                await interaction.response.send_message("Bank APR alerts disabled.", ephemeral=True)
                return
            if channel is None:
                current = self.store.get_setting("bank_apr_channel_id")
                message = f"Bank APR alerts: <#{current}>." if current else "Bank APR alerts are disabled."
                await interaction.response.send_message(message, ephemeral=True)
                return
            if channel.guild.id != interaction.guild.id:
                await interaction.response.send_message("Choose a channel in this server.", ephemeral=True)
                return
            permissions = channel.permissions_for(interaction.guild.me)
            if not (permissions.view_channel and permissions.send_messages and permissions.embed_links):
                await interaction.response.send_message(
                    "The bot needs View Channel, Send Messages, and Embed Links in that channel.", ephemeral=True,
                )
                return
            if self.store.get_setting("bank_apr_channel_id") != str(channel.id):
                self.store.set_setting("bank_apr_rates", "")
                self.store.set_setting("bank_apr_announced_channel_id", "")
            self.store.set_setting("bank_apr_channel_id", str(channel.id))
            self.wakeup.set()
            await interaction.response.send_message(
                f"Bank APR alerts go to {channel.mention}. Current rates post when first enabled, then changes after hourly checks.",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )

        self.bot.tree.add_command(group)
