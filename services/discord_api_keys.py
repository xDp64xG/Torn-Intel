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


class ManagedKeyModal(discord.ui.Modal, title="Add a Torn API key"):
    api_key = discord.ui.TextInput(
        label="Torn API key", placeholder="Paste the owner's key privately",
        required=True, min_length=16, max_length=128,
    )

    def __init__(self, owner, faction, kind, torn_user_id, guild_id, submitter_id):
        super().__init__(timeout=300)
        self.owner = owner
        self.faction = faction
        self.kind = kind
        self.torn_user_id = torn_user_id
        self.guild_id = guild_id
        self.submitter_id = submitter_id

    async def on_submit(self, interaction):
        if (interaction.guild is None or interaction.guild.id != self.guild_id
                or interaction.user.id != self.submitter_id):
            await interaction.response.send_message("Only the person who opened this form can submit it in the same server.", ephemeral=True)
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
                self.kind, self.faction.faction_id, self.faction.tag, identity["torn_user_id"],
                identity["user_name"], key, interaction.user.id,
            )
        except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
            self.owner.logger.warning(
                f"Managed {self.kind} API key submission failed ({type(exc).__name__})"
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
            f"Saved {self.kind} key for {identity['user_name']} [{identity['torn_user_id']}] in {self.faction.tag}. "
            f"{note}{news_access_text(news)}", ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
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
        @app_commands.guild_only()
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
            torn_user_id="Required for member keys; optional for faction pool keys",
            pool_owner="Select a saved owner to remove a faction pool key",
        )
        @app_commands.autocomplete(pool_owner=self.pool_owner_autocomplete)
        async def manage_key(
            interaction: discord.Interaction, faction: str, action: str,
            torn_user_id: int | None = None, pool_owner: str | None = None,
        ):
            await self.manage(interaction, faction, action, torn_user_id, pool_owner)

    async def pool_owner_autocomplete(self, interaction: discord.Interaction, current: str):
        tag = getattr(interaction.namespace, "faction", None)
        faction = self.settings.get_faction(tag) if tag else None
        if faction is None or not faction.faction_id:
            return []
        try:
            owners = self.store.managed_api_keys.list_pool_owners(faction.faction_id)
        except sqlite3.Error as exc:
            self.logger.warning(f"Could not list managed faction key owners ({type(exc).__name__})")
            return []
        query = current.strip().casefold()
        return [
            app_commands.Choice(
                name=f"{row['user_name']} [{row['torn_user_id']}]"[:100],
                value=str(row["torn_user_id"]),
            )
            for row in owners
            if query in str(row["user_name"]).casefold() or query in str(row["torn_user_id"])
        ][:25]

    async def manage(self, interaction, tag, action, torn_user_id=None, pool_owner=None):
        if interaction.guild is None:
            await interaction.response.send_message("Run this command in a server.", ephemeral=True)
            return
        faction = self.settings.get_faction(tag)
        if not faction or not faction.faction_id:
            await interaction.response.send_message("Choose a configured faction with a Torn faction ID.", ephemeral=True)
            return
        if action not in ("add_member", "remove_member", "add_pool", "remove_pool"):
            await interaction.response.send_message("Unknown key action.", ephemeral=True)
            return
        kind = "member" if action.endswith("member") else "pool"
        if kind == "member" and (torn_user_id is None or torn_user_id <= 0):
            await interaction.response.send_message("A valid Torn user ID is required for member keys.", ephemeral=True)
            return
        if torn_user_id is not None and torn_user_id <= 0:
            await interaction.response.send_message("Torn user IDs must be positive.", ephemeral=True)
            return
        manager = getattr(self.gateway, "key_manager", None)
        if kind == "pool" and manager is None:
            await interaction.response.send_message("The faction key manager is unavailable.", ephemeral=True)
            return
        if action.startswith("remove"):
            if kind == "pool" and torn_user_id is None:
                if not pool_owner or not pool_owner.isdecimal() or int(pool_owner) <= 0:
                    await interaction.response.send_message(
                        "Select the saved key owner from the pool_owner suggestions.", ephemeral=True,
                    )
                    return
                torn_user_id = int(pool_owner)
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
            ManagedKeyModal(self, faction, kind, torn_user_id, interaction.guild.id, interaction.user.id),
        )
