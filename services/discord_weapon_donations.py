"""Discord commands for the manually maintained weapon donation register."""

import math
import logging
import sqlite3

import discord
from discord import app_commands

from repositories.weapon_donation_repository import WeaponDonationRepository


def _clean_label(value, label):
    value = str(value or "").strip()
    if not value or len(value) > 100 or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(f"{label} must be 1-100 characters on one line.")
    return value


def _format_weapon(row):
    escape = discord.utils.escape_markdown
    bonuses = escape(row["bonus_one"])
    if row["bonus_two"]:
        bonuses += ", " + escape(row["bonus_two"])
    donor = f"{escape(row['donor_name'])} [{row['donor_torn_id']}]"
    if row["donor_discord_id"]:
        donor += f" (Discord <@{row['donor_discord_id']}>)"
    return (
        f"**#{row['entry_id']} - {escape(row['weapon_name'])}**\n"
        f"Bonus: {bonuses} | Quality: {row['quality']}% | "
        f"Damage: {row['damage']} | Accuracy: {row['accuracy']}\n"
        f"Donor: {donor}"
    )


class DiscordWeaponDonations:
    def __init__(self, bot, settings, can_manage, logger=None):
        self.settings = settings
        self.can_manage = can_manage
        self.logger = logger or logging.getLogger(__name__)
        self.repository = WeaponDonationRepository(settings.database_path)
        self.register_commands(bot)

    def register_commands(self, bot):
        factions = [
            app_commands.Choice(name=f"{f.tag} - {f.name}"[:100], value=f.tag)
            for f in self.settings.list_factions()[:25]
        ]

        @bot.tree.command(name="ti_weapon_add", description="Record a donated faction weapon")
        @app_commands.choices(faction=factions)
        @app_commands.describe(
            faction="Faction receiving the weapon", weapon="Weapon name",
            bonus="First weapon bonus", quality="Weapon quality percentage",
            damage="Weapon damage", accuracy="Weapon accuracy",
            donor_id="Donor's Torn user ID", donor_name="Donor's Torn name",
            bonus_two="Optional second weapon bonus", donor_discord="Optional donor Discord account",
        )
        async def add(
            interaction: discord.Interaction, faction: str, weapon: str, bonus: str,
            quality: float, damage: float, accuracy: float, donor_id: int, donor_name: str,
            bonus_two: str | None = None, donor_discord: discord.Member | None = None,
        ):
            await self.add(interaction, faction, weapon, bonus, quality, damage, accuracy,
                           donor_id, donor_name, bonus_two, donor_discord)

        @bot.tree.command(name="ti_weapon_remove", description="Remove a donated weapon record")
        @app_commands.choices(faction=factions)
        @app_commands.describe(faction="Faction owning the record", entry_id="Record ID shown by ti_weapon_list")
        async def remove(interaction: discord.Interaction, faction: str, entry_id: int):
            await self.remove(interaction, faction, entry_id)

        @bot.tree.command(name="ti_weapon_list", description="List recorded donated weapons")
        @app_commands.choices(faction=factions)
        @app_commands.describe(faction="Faction whose weapon records to list")
        async def list_weapons(interaction: discord.Interaction, faction: str):
            await self.list_weapons(interaction, faction)

    async def _faction(self, interaction, tag, *, manage=False):
        faction = self.settings.get_faction(tag)
        if faction is None or not faction.faction_id:
            await interaction.response.send_message("Choose a configured faction with a Torn faction ID.", ephemeral=True)
            return None
        if interaction.guild is None:
            await interaction.response.send_message("Run this command in a server.", ephemeral=True)
            return None
        if manage and not self.can_manage(interaction):
            await interaction.response.send_message(
                "Manage Channels, Manage Server, or Administrator permission is required.", ephemeral=True,
            )
            return None
        return faction

    async def add(self, interaction, tag, weapon, bonus, quality, damage, accuracy,
                  donor_id, donor_name, bonus_two=None, donor_discord=None):
        faction = await self._faction(interaction, tag, manage=True)
        if faction is None:
            return
        try:
            weapon = _clean_label(weapon, "Weapon name")
            bonus = _clean_label(bonus, "First bonus")
            bonus_two = _clean_label(bonus_two, "Second bonus") if bonus_two is not None else None
            donor_name = _clean_label(donor_name, "Donor name")
            if donor_id <= 0:
                raise ValueError("Donor Torn ID must be positive.")
            if not all(math.isfinite(value) for value in (quality, damage, accuracy)):
                raise ValueError("Quality, damage, and accuracy must be finite numbers.")
            if not 0 <= quality <= 100 or damage < 0 or accuracy < 0:
                raise ValueError("Quality must be 0-100; damage and accuracy must be non-negative.")
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        try:
            entry_id = self.repository.add(
                faction.faction_id, weapon, bonus, bonus_two, quality, damage, accuracy,
                donor_id, donor_name, donor_discord.id if donor_discord else None,
            )
        except sqlite3.Error as exc:
            self.logger.error(f"Could not add weapon donation for [{faction.tag}]: {exc}")
            await interaction.response.send_message("Could not save the weapon record; check the bot logs.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"Recorded weapon #{entry_id} for {faction.tag}.", ephemeral=True,
        )

    async def remove(self, interaction, tag, entry_id):
        faction = await self._faction(interaction, tag, manage=True)
        if faction is None:
            return
        if entry_id <= 0:
            await interaction.response.send_message("Record ID must be positive.", ephemeral=True)
            return
        try:
            removed = self.repository.remove(faction.faction_id, entry_id)
        except sqlite3.Error as exc:
            self.logger.error(f"Could not remove weapon donation for [{faction.tag}]: {exc}")
            await interaction.response.send_message("Could not remove the weapon record; check the bot logs.", ephemeral=True)
            return
        text = f"Removed weapon record #{entry_id}." if removed else f"No weapon record #{entry_id} for {faction.tag}."
        await interaction.response.send_message(text, ephemeral=True)

    async def list_weapons(self, interaction, tag):
        faction = await self._faction(interaction, tag)
        if faction is None:
            return
        try:
            rows = self.repository.list_for_faction(faction.faction_id)
        except sqlite3.Error as exc:
            self.logger.error(f"Could not list weapon donations for [{faction.tag}]: {exc}")
            await interaction.response.send_message("Could not load weapon records; check the bot logs.", ephemeral=True)
            return
        if not rows:
            await interaction.response.send_message(f"No donated weapons recorded for {faction.tag}.", ephemeral=True)
            return
        chunks = []
        current = ""
        for row in rows:
            line = _format_weapon(row)
            candidate = f"{current}\n\n{line}" if current else line
            if len(candidate) > 1800:
                chunks.append(current)
                current = line
            else:
                current = candidate
        if current:
            chunks.append(current)
        await interaction.response.defer(ephemeral=True)
        for chunk in chunks:
            await interaction.followup.send(
                f"**[{faction.tag}] Donated weapons**\n{chunk}", ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
