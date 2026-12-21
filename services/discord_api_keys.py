"""Officer-managed API-key commands."""

from __future__ import annotations

import asyncio
import sqlite3

import discord
from discord import app_commands

from services.faction_alerts import (
    check_faction_news_access, validate_faction_key_identity, validate_user_api_key,
)


def news_access_text(results):
    confirmed = [name for name, available in results.items() if available]
    unconfirmed = [name for name, available in results.items() if not available]
    return (
        f"Faction news access confirmed: {', '.join(confirmed) or 'none'}. "
        f"Not confirmed: {', '.join(unconfirmed) or 'none'} "
        "(permissions, API errors, or connectivity may prevent confirmation)."
    )


def can_manage_keys(interaction, guild_id):
    permissions = getattr(interaction, "permissions", None)
    return bool(
        guild_id and interaction.guild is not None and interaction.guild.id == guild_id and permissions
        and (permissions.administrator or permissions.manage_guild)
    )


class ManagedKeyModal(discord.ui.Modal, title="Add a Torn API key"):
    api_key = discord.ui.TextInput(
        label="Torn API key", placeholder="Paste the owner's key privately",
        required=True, min_length=16, max_length=128,
    )

    def __init__(self, owner, faction, kind, torn_user_id, guild_id):
        super().__init__(timeout=300)
        self.owner = owner
        self.faction = faction
        self.kind = kind
        self.torn_user_id = torn_user_id
        self.guild_id = guild_id

    async def on_submit(self, interaction):
        if not can_manage_keys(interaction, getattr(self.owner.settings, "discord_guild_id", None)) or interaction.guild.id != self.guild_id:
            await interaction.response.send_message("Manage Server permission in the configured bot server is required.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        key = str(self.api_key.value or "").strip()
        try:
            validator = validate_user_api_key if self.kind == "member" else validate_faction_key_identity
            identity = await asyncio.to_thread(
                validator, key, self.torn_user_id, self.faction.faction_id,
                self.owner.settings.base_url, self.owner.settings.comment,
            )
            news = await asyncio.to_thread(
                check_faction_news_access, key, self.owner.settings.base_url, self.owner.settings.comment,
            )
            self.owner.store.managed_api_keys.save(
                self.kind, self.faction.faction_id, self.faction.tag, self.torn_user_id,
                identity["user_name"], key, interaction.user.id,
            )
        except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
            self.owner.logger.warning(
                f"Managed API key submission failed for Torn user {self.torn_user_id} ({type(exc).__name__})"
            )
            await interaction.followup.send(
                "The key could not be saved. Verify the owner, faction, permissions, "
                "and encryption configuration; check the bot logs.", ephemeral=True,
            )
            return
        if self.kind == "pool":
            try:
                self.owner.gateway.key_manager.refresh_managed_keys()
            except (RuntimeError, sqlite3.Error) as exc:
                self.owner.logger.warning(f"Managed faction key activation failed ({type(exc).__name__})")
                await interaction.followup.send(
                    "The key was saved, but the faction pool could not be refreshed; check the bot logs.",
                    ephemeral=True,
                )
                return
        note = (
            "Self-submitted member keys take priority. "
            if self.kind == "member" else
            "This key will rotate with the faction pool; verify it has the permissions needed by your watchers. "
        )
        await interaction.followup.send(
            f"Saved {self.kind} key for Torn user {self.torn_user_id} in {self.faction.tag}. "
            f"{note}{news_access_text(news)}", ephemeral=True,
        )


class DiscordApiKeys:
    def __init__(self, bot, settings, gateway, store, logger):
        self.settings = settings
        self.gateway = gateway
        self.store = store
        self.logger = logger
        self.register_commands(bot)

    def register_commands(self, bot):
        choices = [
            app_commands.Choice(name=f"{f.tag} - {f.name}"[:100], value=f.tag)
            for f in self.settings.list_factions()[:25]
        ]

        @bot.tree.command(name="ti_manage_api_key", description="Manage consenting members' keys or faction pool keys")
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.choices(
            faction=choices,
            action=[
                app_commands.Choice(name="Add member key", value="add_member"),
                app_commands.Choice(name="Remove member key", value="remove_member"),
                app_commands.Choice(name="Add faction pool key", value="add_pool"),
                app_commands.Choice(name="Remove faction pool key", value="remove_pool"),
            ],
        )
        @app_commands.describe(
            faction="The key owner's faction",
            action="Add or remove an officer-managed key",
            torn_user_id="Torn ID of the consenting key owner",
        )
        async def manage_key(interaction: discord.Interaction, faction: str, action: str, torn_user_id: int):
            await self.manage(interaction, faction, action, torn_user_id)

    async def manage(self, interaction, tag, action, torn_user_id):
        if not can_manage_keys(interaction, getattr(self.settings, "discord_guild_id", None)):
            await interaction.response.send_message(
                "Run this with Manage Server permission in TORN_DISCORD_GUILD_ID; configure that server ID first.",
                ephemeral=True,
            )
            return
        faction = self.settings.get_faction(tag)
        if not faction or not faction.faction_id or torn_user_id <= 0:
            await interaction.response.send_message("Choose a configured faction and a valid Torn user ID.", ephemeral=True)
            return
        if action not in ("add_member", "remove_member", "add_pool", "remove_pool"):
            await interaction.response.send_message("Unknown key action.", ephemeral=True)
            return
        kind = "member" if action.endswith("member") else "pool"
        manager = getattr(self.gateway, "key_manager", None)
        if kind == "pool" and manager is None:
            await interaction.response.send_message("The faction key manager is unavailable.", ephemeral=True)
            return
        if action.startswith("remove"):
            try:
                removed = self.store.managed_api_keys.remove(kind, faction.faction_id, torn_user_id)
            except sqlite3.Error as exc:
                self.logger.warning(f"Managed key removal failed ({type(exc).__name__})")
                await interaction.response.send_message("The key could not be removed; check the bot logs.", ephemeral=True)
                return
            if kind == "pool" and removed:
                try:
                    manager.refresh_managed_keys()
                except (RuntimeError, sqlite3.Error) as exc:
                    self.logger.warning(f"Managed key removal could not refresh the pool ({type(exc).__name__})")
                    await interaction.response.send_message(
                        "The key was removed, but the running pool could not refresh; check the bot logs.",
                        ephemeral=True,
                    )
                    return
            await interaction.response.send_message(
                f"[{faction.tag}] {'Removed' if removed else 'No matching'} managed {kind} key for Torn user {torn_user_id}.",
                ephemeral=True,
            )
            return
        try:
            self.store.managed_api_keys.cipher()
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_modal(
            ManagedKeyModal(self, faction, kind, torn_user_id, interaction.guild.id),
        )
