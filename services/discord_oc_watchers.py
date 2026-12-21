"""Discord alerts for OC payouts, inactivity, missing items, and CPR requirements."""

from __future__ import annotations

import asyncio
import io
import logging
import sqlite3
import time
from collections import Counter
from datetime import datetime, timezone

import discord
import requests
from discord import app_commands

from repositories.oc_watch_repository import OcWatchRepository
from services.crime_service import CrimeService, CrimeSnapshotError, snapshot_failure_message
from services.faction_alerts import normalize_faction_inventory
from services.http_client import RateLimitError
from services.oc_cpr_tables import format_table, selected_table, source_label
from services.oc_watchers import (
    DAY, INVENTORY_CATEGORIES, as_list, cpr_issues, format_duration,
    missing_item_slots, normalize_members,
)

CRIMES_URL = "https://www.torn.com/factions.php?step=your#/tab=crimes"
PAYOUT_LOOKBACK_DAYS = 7
MAX_CRIME_PAGES = 10
POLL_SECONDS = 900
DEFAULTS = {
    "oc_payout": {"hours": 24},
    "oc_inactive": {"days": 3, "hour": 18},
    "oc_items": {"hour": 18, "mention_members": 1},
    "oc_cpr": {"hour": 18, "mention_members": 0},
}


def oc_failure_message(exc):
    if isinstance(exc, CrimeSnapshotError):
        return str(exc)
    if isinstance(exc, RateLimitError):
        return "Torn rate-limited the faction API keys; try again later."
    if isinstance(exc, (requests.RequestException, TimeoutError)):
        return "The Torn API request failed or timed out; try again."
    if isinstance(exc, sqlite3.Error):
        return "The OC database could not be updated."
    return f"The OC operation failed ({type(exc).__name__})."


class DiscordOcWatchers:
    def __init__(self, bot, settings, gateway, store, can_manage, logger=None, discord_user_for_torn_id=None, refresh_crimes=None):
        self.bot = bot
        self.settings = settings
        self.gateway = gateway
        self.store = store
        self.can_manage = can_manage
        self.logger = logger or logging.getLogger(__name__)
        self.discord_user_for_torn_id = discord_user_for_torn_id or (lambda _torn_id: None)
        self.refresh_crimes = refresh_crimes
        self.repository = OcWatchRepository(settings.database_path)
        self.crimes = CrimeService(gateway, self.logger)
        self.tasks = {}
        self.wakeups = {}
        self.poll_errors = {}
        self.feature_errors = {}
        self.register_commands()

    @staticmethod
    def key(kind, tag, name):
        return f"{kind}_{tag}_{name}"

    def get(self, kind, tag, name, default=None):
        value = self.store.get_setting(self.key(kind, tag, name))
        return value if value not in (None, "") else default

    def set(self, kind, tag, name, value):
        self.store.set_setting(self.key(kind, tag, name), str(value))

    def number(self, kind, tag, name):
        return int(self.get(kind, tag, name, DEFAULTS[kind][name]))

    def enabled(self, kind, tag):
        return self.get(kind, tag, "enabled") == "1"

    def cpr_source(self, tag):
        return self.get("oc_cpr", tag, "table_source", "default")

    def wake(self, tag):
        event = self.wakeups.get(tag)
        if event is not None:
            event.set()

    def start(self):
        for faction in self.settings.list_factions():
            task = self.tasks.get(faction.tag)
            if task is None or task.done():
                if task is not None and not task.cancelled() and task.exception():
                    self.logger.error(f"[{faction.tag}] OC watcher task stopped: {task.exception()}")
                self.wakeups[faction.tag] = asyncio.Event()
                self.tasks[faction.tag] = asyncio.create_task(self.run_faction(faction))

    async def run_faction(self, faction):
        event = self.wakeups[faction.tag]
        while not self.bot.is_closed():
            event.clear()
            try:
                if any(self.enabled(kind, faction.tag) for kind in DEFAULTS):
                    await self.poll(faction)
                    self.poll_errors.pop(faction.tag, None)
            except Exception as exc:
                self.poll_errors[faction.tag] = oc_failure_message(exc)
                self.logger.warning(f"[{faction.tag}] OC watcher failed: {type(exc).__name__}: {exc}")
            if self.bot.is_closed():
                break
            try:
                await asyncio.wait_for(event.wait(), timeout=POLL_SECONDS)
            except asyncio.TimeoutError:
                pass

    async def channel(self, channel_id):
        channel = self.bot.get_channel(int(channel_id))
        if channel is None:
            channel = await self.bot.fetch_channel(int(channel_id))
        return channel

    def fetch_completed_crimes(self, tag, from_ts):
        crimes = []
        for page in range(MAX_CRIME_PAGES):
            payload = self.gateway.faction_crimes_v2(
                category="completed", offset=page * 100, limit=100, pool=tag,
                filters="executed_at", from_ts=int(from_ts), sort="DESC",
            )
            if not isinstance(payload, dict) or payload.get("error"):
                raise CrimeSnapshotError(snapshot_failure_message(payload if isinstance(payload, dict) else {}))
            batch = as_list(payload.get("crimes"))
            crimes.extend(batch)
            if len(batch) < 100:
                break
        return crimes

    async def poll(self, faction, now=None):
        tag = faction.tag
        now = int(now or time.time())
        payout_on = self.enabled("oc_payout", tag)
        inactive_on = self.enabled("oc_inactive", tag)
        first_inactive_sync = inactive_on and not self.repository.has_participation(tag)
        crimes = []
        history_from = now
        if payout_on or first_inactive_sync:
            lookback = PAYOUT_LOOKBACK_DAYS
            if first_inactive_sync:
                lookback = max(lookback, self.number("oc_inactive", tag, "days") + 1)
            history_from = now - lookback * DAY
            crimes = await asyncio.to_thread(self.fetch_completed_crimes, tag, history_from)
        if payout_on:
            self.repository.record_crimes(tag, crimes)
            await self.send_payout_reminders(faction, now)
        if inactive_on:
            payload = await asyncio.to_thread(self.gateway.faction_members_v2, pool=tag)
            if not isinstance(payload, dict) or payload.get("error"):
                raise CrimeSnapshotError(snapshot_failure_message(payload if isinstance(payload, dict) else {}))
            members = normalize_members(payload)
            if members:
                self.repository.sync_participation(tag, members, crimes, now, history_from)
            await self.send_inactive_digest(faction, now)
        due = [kind for kind in ("oc_items", "oc_cpr") if self.daily_due(kind, tag, now)]
        if due:
            snapshot = await asyncio.to_thread(self.crimes.fetch_snapshot, faction=tag)
            if not snapshot.get("ok"):
                raise CrimeSnapshotError(snapshot_failure_message(snapshot))
            slots = snapshot["active_slots"]
            for kind in due:
                # One feature failing must not suppress the other daily report.
                try:
                    await self.send_requirement_digest(kind, faction, slots, now)
                except Exception as exc:
                    self.feature_errors[(tag, kind)] = oc_failure_message(exc)
                    self.logger.warning(f"[{tag}] {kind} daily alert failed: {type(exc).__name__}: {exc}")
                else:
                    self.feature_errors.pop((tag, kind), None)

    def daily_due(self, kind, tag, now):
        today = datetime.fromtimestamp(now, timezone.utc)
        return (
            self.enabled(kind, tag)
            and today.hour >= self.number(kind, tag, "hour")
            and self.get(kind, tag, "last_sent") != today.strftime("%Y-%m-%d")
        )

    def inventory_snapshot(self, tag):
        inventory, failures, timestamps = {}, [], []
        for category in INVENTORY_CATEGORIES:
            try:
                payload = self.gateway.faction_inventory(category, pool=tag)
                rows = normalize_faction_inventory(payload)
                # Torn's timestamp describes the source snapshot, not our cache read time.
                fetched_at = int(payload.get("inventory_timestamp") or payload["_tornintel_fetched_at"])
                timestamps.append(fetched_at)
                for item_id, item in rows.items():
                    inventory[item_id] = {**item, "fetched_at": fetched_at}
            except Exception as exc:
                failures.append(category)
                self.logger.warning(
                    f"[{tag}] Armoury inventory unavailable for {category}: {type(exc).__name__}: {exc}"
                )
        return inventory, failures, min(timestamps) if timestamps else None

    @staticmethod
    def safe_text(value):
        return discord.utils.escape_markdown(discord.utils.escape_mentions(str(value)))[:150]

    async def send_requirement_digest(self, kind, faction, slots, now, *, force=False, channel=None):
        tag = faction.tag
        stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
        sent = set() if force else self.repository.reminded_members(tag, kind, stamp)
        if kind == "oc_items":
            all_missing = missing_item_slots(slots)
            demand = Counter(int(row["required_item_id"]) for row in all_missing)
            rows = [row for row in all_missing if int(row["user_id"]) not in sent]
            inventory, failures, oldest = (
                await asyncio.to_thread(self.inventory_snapshot, tag) if rows else ({}, [], None)
            )
            lines = []
            for row in rows:
                item_id = int(row["required_item_id"])
                item = inventory.get(item_id)
                if item:
                    stock = (
                        f"{item['amount']} on hand, {item['loaned']} on loan; "
                        f"snapshot <t:{item['fetched_at']}:R>"
                    )
                elif failures:
                    stock = "unknown (inventory unavailable)"
                else:
                    stock = f"0 on hand; snapshot <t:{oldest}:R>"
                ready_at = row.get("ready_at")
                planned_start = (
                    f"Planned start: <t:{ready_at}:F> (<t:{ready_at}:R>)."
                    if ready_at else "Planned start: not scheduled yet."
                )
                lines.append((row, (
                    f"needs **{self.safe_text(row['required_item_name'])}** [{item_id}] for "
                    f"**{self.safe_text(row['crime_name'])}** #{row['crime_id']} / "
                    f"{self.safe_text(row['slot_position'])}. Armoury: {stock}. "
                    f"{demand[item_id]} missing slot(s); stock is not reserved. {planned_start}"
                )))
            title = "OC missing-item reminder"
            note = "Armoury stock is cached for 12h; on-loan items are not available stock."
        else:
            table = await selected_table(tag, self.cpr_source(tag))
            overrides = self.repository.cpr_overrides(tag)
            rows = cpr_issues(slots, table, overrides)
            lines = []
            for row in rows:
                if int(row["user_id"]) in sent:
                    continue
                requirement = (
                    f"needs **{row['min_cpr']}%**"
                    if row["min_cpr"] is not None
                    else "**no matching role rule; officer review needed**"
                )
                lines.append((row, (
                    f"**{self.safe_text(row['crime_name'])}** #{row['crime_id']} / "
                    f"{self.safe_text(row['slot_position'])}: "
                    f"**{row['checkpoint_pass_rate']}%** CPR; {requirement}."
                )))
            title = "OC CPR officer report"
            note = (
                "Assigned recruiting/planning roles only. Unknown rules are flagged, not guessed. "
                f"Table: {source_label(tag, self.cpr_source(tag))}; see attached rules."
            )
        grouped = {}
        if lines:
            if channel is None:
                channel = await self.channel(self.get(kind, tag, "channel_id"))
            ping = bool(self.number(kind, tag, "mention_members"))
            for row, detail in lines:
                user_id = int(row["user_id"])
                discord_id = self.discord_user_for_torn_id(user_id) if ping else None
                who = f"<@{discord_id}>" if discord_id else self.safe_text(row["user_name"])
                line = f"- {who} [[{user_id}]](https://www.torn.com/profiles.php?XID={user_id}) {detail}"
                group = grouped.setdefault(user_id, {"lines": [], "discord_id": discord_id})
                group["lines"].append(line)
            header = f"**[{tag}] {title}**\n{note}\n<{CRIMES_URL}>"
            content, members, mentions = header, [], []

            table_attached = False

            async def send_chunk():
                nonlocal table_attached
                kwargs = {}
                if kind == "oc_cpr" and not table_attached:
                    kwargs["file"] = discord.File(
                        io.BytesIO(format_table(tag, table, overrides).encode("utf-8")),
                        filename="oc_cpr_rules.txt",
                    )
                await channel.send(
                    content=content,
                    allowed_mentions=discord.AllowedMentions(
                        everyone=False, roles=False, replied_user=False,
                        users=[discord.Object(id=int(user_id)) for user_id in mentions],
                    ),
                    suppress_embeds=True,
                    **kwargs,
                )
                table_attached = True
                self.repository.mark_daily_sent(tag, kind, members, stamp)

            for user_id, group in grouped.items():
                text = "\n".join(group["lines"])
                if len(text) > 1600:
                    raise ValueError(f"Too many OC requirements for member {user_id} to fit in one daily alert.")
                if len(content) + len(text) + 1 > 1900:
                    await send_chunk()
                    content, members, mentions = header, [], []
                content += "\n" + text
                members.append(user_id)
                if group["discord_id"]:
                    mentions.append(group["discord_id"])
            if members:
                await send_chunk()
        self.set(kind, tag, "last_sent", stamp)
        return len(grouped)

    def configured_role(self, kind, tag, guild):
        role_id = self.get(kind, tag, "role_id")
        if not role_id or guild is None:
            return None
        return guild.get_role(int(role_id))

    async def send_payout_reminders(self, faction, now):
        tag = faction.tag
        hours = self.number("oc_payout", tag, "hours")
        overdue = self.repository.overdue_payouts(tag, now, hours)
        due = [
            row for row in overdue
            if not row["last_reminded_at"] or now - int(row["last_reminded_at"]) >= hours * 3600
        ]
        if not due:
            return
        channel = await self.channel(self.get("oc_payout", tag, "channel_id"))
        role = self.configured_role("oc_payout", tag, getattr(channel, "guild", None))
        lines = []
        for row in overdue[:20]:
            rewards = []
            if row["money"]:
                rewards.append(f"${int(row['money']):,}")
            if row["item_count"]:
                rewards.append(f"{int(row['item_count']):,} item(s)")
            lines.append(
                f"**{row['crime_name']}** (T{row['difficulty']}, #{row['crime_id']}) - "
                f"{' + '.join(rewards)}, completed <t:{row['executed_at']}:R>"
            )
        if len(overdue) > 20:
            lines.append(f"...and {len(overdue) - 20} more")
        embed = discord.Embed(
            title=f"[{tag}] OC payout reminder",
            description=(
                f"{len(overdue)} successful crime(s) have not been paid out after {hours}h:\n\n"
                + "\n".join(lines)
                + f"\n\n[Open faction crimes]({CRIMES_URL})"
            )[:4000],
            color=0xf1c40f,
        )
        await channel.send(
            content=role.mention if role else None,
            embed=embed,
            allowed_mentions=discord.AllowedMentions(
                everyone=False, users=False, roles=[role], replied_user=False,
            ) if role else discord.AllowedMentions.none(),
        )
        self.repository.mark_reminded(tag, [row["crime_id"] for row in overdue], now)

    def inactive_lines(self, tag, rows):
        lines, user_ids = [], []
        for row in rows:
            discord_id = self.discord_user_for_torn_id(int(row["user_id"]))
            who = f"<@{discord_id}>" if discord_id else row["user_name"]
            if discord_id:
                user_ids.append(int(discord_id))
            idle = format_duration(row["idle_seconds"])
            suffix = "+ (no OC since tracking began)" if row["never_seen_in_oc"] else ""
            lines.append(
                f"- {who} [[{row['user_id']}]](https://www.torn.com/profiles.php?XID={row['user_id']}) "
                f"- {idle}{suffix} without an OC"
            )
        return lines, user_ids

    async def send_inactive_digest(self, faction, now):
        tag = faction.tag
        today = datetime.fromtimestamp(now, timezone.utc)
        if today.hour < self.number("oc_inactive", tag, "hour"):
            return
        stamp = today.strftime("%Y-%m-%d")
        if self.get("oc_inactive", tag, "last_sent") == stamp:
            return
        days = self.number("oc_inactive", tag, "days")
        rows = self.repository.inactive_members(tag, now, days)
        if rows:
            channel = await self.channel(self.get("oc_inactive", tag, "channel_id"))
            lines, user_ids = self.inactive_lines(tag, rows)
            header = (
                f"**[{tag}] OC reminder** - these members have not been in an organized crime for "
                f"{days}+ days. Please join one: <{CRIMES_URL}>"
            )
            chunks, current = [], header
            for line in lines:
                if len(current) + len(line) + 1 > 1900:
                    chunks.append(current)
                    current = line
                else:
                    current += "\n" + line
            chunks.append(current)
            for chunk in chunks:
                await channel.send(
                    content=chunk,
                    allowed_mentions=discord.AllowedMentions(
                        everyone=False, roles=False, replied_user=False,
                        users=[discord.Object(id=user_id) for user_id in user_ids],
                    ),
                    suppress_embeds=True,
                )
        self.set("oc_inactive", tag, "last_sent", stamp)

    def register_commands(self):
        faction_choices = [
            app_commands.Choice(name=f"{faction.tag} - {faction.name}"[:100], value=faction.tag)
            for faction in self.settings.list_factions()[:25]
        ]

        @self.bot.tree.command(name="ti_oc_alerts", description="Configure OC alerts or post missing-item and CPR reports now")
        @app_commands.default_permissions(manage_channels=True)
        @app_commands.choices(
            faction=faction_choices,
            feature=[
                app_commands.Choice(name="Payout reminders", value="oc_payout"),
                app_commands.Choice(name="Members not in an OC", value="oc_inactive"),
                app_commands.Choice(name="Members missing an OC item", value="oc_items"),
                app_commands.Choice(name="CPR requirements officer report", value="oc_cpr"),
            ],
            action=[
                app_commands.Choice(name=name.title(), value=name)
                for name in ("on", "off", "status", "configure", "dismiss", "post")
            ],
        )
        @app_commands.describe(
            faction="Faction key pool to watch",
            feature="OC alert feature to configure",
            action="Turn on/off, view status, configure, dismiss payouts, or force post an item/CPR report",
            channel="Channel for these alerts",
            role="Role to mention on payout reminders",
            clear_role="Remove the payout reminder role",
            hours="Payout: remind when unpaid this many hours after completion (default 24)",
            days="Inactivity: mention members after this many days without an OC (default 3)",
            hour="Daily alerts: UTC hour to post (default 18)",
            crime_id="Payout dismiss: crime ID that was paid manually",
            mention_members="Item/CPR alerts: ping linked members (items default yes; CPR default no)",
        )
        async def ti_oc_alerts(
            interaction: discord.Interaction,
            faction: str,
            feature: str,
            action: str = "status",
            channel: discord.TextChannel | None = None,
            role: discord.Role | None = None,
            clear_role: bool = False,
            hours: app_commands.Range[int, 1, 168] | None = None,
            days: app_commands.Range[int, 1, 60] | None = None,
            hour: app_commands.Range[int, 0, 23] | None = None,
            crime_id: int | None = None,
            mention_members: bool | None = None,
        ):
            await self.configure(
                interaction, feature, faction, action, channel, role=role, clear_role=clear_role,
                hours=hours, days=days, hour=hour, crime_id=crime_id, mention_members=mention_members,
            )

        @self.bot.tree.command(name="ti_oc_refresh", description="Force a fresh organized crime snapshot sync")
        @app_commands.default_permissions(manage_channels=True)
        @app_commands.choices(faction=faction_choices)
        @app_commands.describe(faction="Faction to refresh")
        async def ti_oc_refresh(interaction: discord.Interaction, faction: str):
            await self.force_refresh(interaction, faction)

        @self.bot.tree.command(name="ti_oc_cpr_rule", description="View or override a faction's OC crime/role CPR minimum")
        @app_commands.default_permissions(manage_channels=True)
        @app_commands.choices(
            faction=faction_choices,
            action=[app_commands.Choice(name=value.title(), value=value) for value in ("list", "set", "remove")],
        )
        @app_commands.describe(
            faction="Faction whose alert rules should change",
            action="List overrides, set a minimum, or remove an override",
            crime="Exact crime name from the table or active OC",
            position="Exact role label including #number; omit for all roles in this crime",
            minimum="Minimum CPR percentage; 0 exempts this crime/role",
        )
        async def ti_oc_cpr_rule(
            interaction: discord.Interaction,
            faction: str,
            action: str = "list",
            crime: app_commands.Range[str, 1, 150] | None = None,
            position: app_commands.Range[str, 1, 150] | None = None,
            minimum: app_commands.Range[int, 0, 100] | None = None,
        ):
            await self.configure_cpr_rule(interaction, faction, action, crime, position, minimum)

        @self.bot.tree.command(name="ti_oc_cpr_table", description="Choose or view a faction's CPR report table")
        @app_commands.default_permissions(manage_channels=True)
        @app_commands.choices(
            faction=faction_choices,
            action=[
                app_commands.Choice(name=name, value=value) for name, value in (
                    ("View table", "view"), ("Faction default", "default"),
                    ("Standard table", "standard"), ("GTH table", "gth"), ("Custom JSON URL", "url"),
                )
            ],
        )
        @app_commands.describe(
            faction="Faction whose CPR report table to configure",
            action="View or select the report's table",
            url="Public HTTPS URL to a JSON table, required for Custom JSON URL",
        )
        async def ti_oc_cpr_table(
            interaction: discord.Interaction,
            faction: str,
            action: str = "view",
            url: str | None = None,
        ):
            await self.configure_cpr_table(interaction, faction, action, url)

    async def force_refresh(self, interaction, tag):
        if interaction.guild is None or not self.can_manage(interaction):
            await interaction.response.send_message("Run this in a server with Manage Channels permission.", ephemeral=True)
            return
        faction = self.settings.get_faction(tag)
        if faction is None or not faction.faction_id:
            await interaction.response.send_message("Choose a configured faction with a Torn faction ID.", ephemeral=True)
            return
        if self.refresh_crimes is None or self.gateway is None or not faction.api_keys:
            await interaction.response.send_message("Crime refresh or the faction API pool is unavailable.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            count = await asyncio.to_thread(self.refresh_crimes, faction.tag)
        except (RuntimeError, ValueError, KeyError, TypeError, OSError, sqlite3.Error,
                requests.RequestException, RateLimitError) as exc:
            self.logger.warning(f"[{faction.tag}] Forced crime sync failed: {type(exc).__name__}")
            await interaction.followup.send(
                f"The crime snapshot could not be refreshed and synced. {oc_failure_message(exc)}",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            f"[{faction.tag}] Crime snapshot refreshed and synced: {count} active slots. "
            "This does not post OC reports.", ephemeral=True,
        )

    async def configure_cpr_table(self, interaction, tag, action, url):
        if interaction.guild is None or not self.can_manage(interaction):
            await interaction.response.send_message("Run this in a server with Manage Channels permission.", ephemeral=True)
            return
        faction = self.settings.get_faction(tag)
        if faction is None or not faction.faction_id:
            await interaction.response.send_message("Choose a configured faction with a Torn faction ID.", ephemeral=True)
            return
        tag = faction.tag
        if action not in ("view", "default", "standard", "gth", "url") or (action == "url") != bool(url):
            await interaction.response.send_message(
                "Choose a table action; supply a URL only for Custom JSON URL.", ephemeral=True,
            )
            return
        source = url.strip() if action == "url" else self.cpr_source(tag) if action == "view" else action
        if action == "url" and not source.startswith("https://"):
            await interaction.response.send_message("The table URL must use HTTPS.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            table = await selected_table(tag, source)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            self.logger.warning(f"[{tag}] Could not load CPR table: {type(exc).__name__}: {exc}")
            await interaction.followup.send(
                f"Could not load the CPR table: {self.safe_text(exc)}",
                ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        if action == "view":
            content = format_table(tag, table, self.repository.cpr_overrides(tag))
            await interaction.followup.send(
                f"[{tag}] CPR rules: {source_label(tag, source)}",
                file=discord.File(io.BytesIO(content.encode("utf-8")), filename="oc_cpr_rules.txt"),
                ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
            )
        else:
            self.set("oc_cpr", tag, "table_source", source)
            self.wake(tag)
            await interaction.followup.send(
                f"[{tag}] CPR table saved: {source_label(tag, source)}. "
                "It applies to the next report; existing overrides still apply.",
                ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
            )

    async def configure_cpr_rule(self, interaction, tag, action, crime, position, minimum):
        faction = self.settings.get_faction(tag)
        if interaction.guild is None or not self.can_manage(interaction):
            await interaction.response.send_message("Run this in a server with Manage Channels permission.", ephemeral=True)
            return
        if faction is None or not faction.faction_id:
            await interaction.response.send_message("Choose a configured faction with a Torn faction ID.", ephemeral=True)
            return
        tag = faction.tag
        if action == "list":
            rows = self.repository.cpr_overrides(tag)
            text = f"[{tag}] Base rules: {source_label(tag, self.cpr_source(tag))}\n"
            if crime and crime.strip():
                await interaction.response.defer(ephemeral=True)
                try:
                    table = await selected_table(tag, self.cpr_source(tag))
                except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
                    self.logger.warning(f"[{tag}] Could not load CPR table: {type(exc).__name__}: {exc}")
                    await interaction.followup.send(
                        f"Could not load this faction's CPR table ({type(exc).__name__}); check the bot logs.",
                        ephemeral=True,
                    )
                    return
                name = crime.strip().lower()
                entry = table.get(name)
                text += f"Base roles for {self.safe_text(crime)}:\n"
                text += "\n".join(
                    f"- {self.safe_text(role)}: {minimum}%" for role, minimum in entry["positions"].items()
                ) if entry else "No matching crime in the base table."
                rows = [row for row in rows if row["crime_name"] == name]
            text += "\nOverrides (role > whole crime > table):\n"
            text += "\n".join(
                f"- {self.safe_text(row['crime_name'])} / {self.safe_text(row['position'])}: {row['min_cpr']}%"
                for row in rows
            ) or "None."
            text += "\nThese overrides affect Discord alerts only; CLI reports retain their existing rules."
            if crime and crime.strip():
                await interaction.followup.send(
                    text[:1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
                )
                return
        elif action in ("set", "remove") and crime and crime.strip() and (position is None or position.strip()):
            if action == "set":
                if minimum is None or not 0 <= minimum <= 100:
                    await interaction.response.send_message("Set requires a minimum between 0 and 100.", ephemeral=True)
                    return
                self.repository.set_cpr_override(tag, crime, position or "*", minimum)
                text = f"[{tag}] Alert minimum saved: {self.safe_text(crime)} / {self.safe_text(position or '*')} = {minimum}%."
            else:
                removed = self.repository.remove_cpr_override(tag, crime, position or "*")
                text = f"[{tag}] {'Override removed; base rules apply again.' if removed else 'No matching override found.'}"
            text += "\nApplies to the next daily alert; already-sent members will not be pinged again today."
            self.wake(tag)
        else:
            await interaction.response.send_message("Choose list, or supply an exact crime name for set/remove.", ephemeral=True)
            return
        await interaction.response.send_message(
            text[:1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
        )

    def status_text(self, kind, tag):
        channel_id = self.get(kind, tag, "channel_id")
        text = (
            f"[{tag}] {kind}: {'on' if self.enabled(kind, tag) else 'off'}\n"
            f"Channel: {f'<#{channel_id}>' if channel_id else 'not configured'}"
        )
        if tag in self.poll_errors:
            text += f"\nLast OC poll error: {self.poll_errors[tag]}"
        if (tag, kind) in self.feature_errors:
            text += f"\nLast alert error: {self.feature_errors[(tag, kind)]}"
        now = int(time.time())
        if kind == "oc_payout":
            hours = self.number(kind, tag, "hours")
            role_id = self.get(kind, tag, "role_id")
            text += f"\nRemind after: {hours}h (repeats every {hours}h while unpaid)"
            text += f"\nRole: {'<@&' + role_id + '>' if role_id else 'none'}"
            overdue = self.repository.overdue_payouts(tag, now, hours)
            text += f"\nCurrently overdue: {len(overdue)}"
            for row in overdue[:10]:
                text += f"\n- {row['crime_name']} #{row['crime_id']} (${int(row['money']):,})"
        elif kind == "oc_inactive":
            days = self.number(kind, tag, "days")
            text += f"\nThreshold: {days} days\nDaily post: {self.number(kind, tag, 'hour'):02d}:00 UTC"
            rows = self.repository.inactive_members(tag, now, days)
            text += f"\nCurrently over threshold: {len(rows)}"
            for row in rows[:15]:
                text += f"\n- {row['user_name']} [{row['user_id']}]: {format_duration(row['idle_seconds'])}"
        else:
            text += f"\nDaily post: {self.number(kind, tag, 'hour'):02d}:00 UTC"
            text += f"\nMember pings: {'on' if self.number(kind, tag, 'mention_members') else 'off'}"
            if kind == "oc_items":
                text += "\nArmoury inventory cache: 12h; missing-item reminders also post when stock is zero/unknown."
            else:
                text += f"\nRules: {source_label(tag, self.cpr_source(tag))} (/ti_oc_cpr_table)"
                text += f"\nCustom alert overrides: {len(self.repository.cpr_overrides(tag))} (/ti_oc_cpr_rule)"
            text += f"\nLast daily check: {self.get(kind, tag, 'last_sent', 'never')}"
        return text[:1900]

    async def configure(
        self, interaction, kind, tag, action, channel, *,
        role=None, clear_role=False, hours=None, days=None, hour=None, crime_id=None, mention_members=None,
    ):
        faction = self.settings.get_faction(tag)
        if faction is None or not faction.faction_id:
            await interaction.response.send_message("Choose a configured faction with a Torn faction ID.", ephemeral=True)
            return
        if interaction.guild is None or not self.can_manage(interaction):
            await interaction.response.send_message("Run this in a server with Manage Channels permission.", ephemeral=True)
            return
        if kind not in DEFAULTS or action not in ("on", "off", "status", "configure", "dismiss", "post"):
            await interaction.response.send_message("Unknown OC alert feature or action.", ephemeral=True)
            return
        tag = faction.tag
        if action == "post" and kind not in ("oc_items", "oc_cpr"):
            await interaction.response.send_message(
                "Post applies to missing-item and CPR officer reports only.", ephemeral=True,
            )
            return
        if mention_members is not None and kind not in ("oc_items", "oc_cpr"):
            await interaction.response.send_message("mention_members applies to item and CPR alerts only.", ephemeral=True)
            return
        if action == "status":
            await interaction.response.send_message(
                self.status_text(kind, tag), ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        if action == "dismiss":
            if kind != "oc_payout" or not crime_id:
                await interaction.response.send_message("Dismiss needs feature Payout reminders and a crime_id.", ephemeral=True)
                return
            found = self.repository.dismiss_payout(tag, crime_id)
            await interaction.response.send_message(
                f"[{tag}] Crime #{crime_id} {'will no longer be reminded' if found else 'is not being tracked'}.",
                ephemeral=True,
            )
            return
        if action == "off":
            self.set(kind, tag, "enabled", "0")
            self.wake(tag)
            await interaction.response.send_message(f"[{tag}] {kind} is off; settings are kept.", ephemeral=True)
            return
        if self.gateway is None or not faction.api_keys:
            await interaction.response.send_message(
                f"No faction API pool available. Configure FACTION_{tag}_KEYS first.", ephemeral=True,
            )
            return
        configured_channel_id = self.get(kind, tag, "channel_id")
        if channel is None and not configured_channel_id:
            await interaction.response.send_message("Choose an alert channel for this faction.", ephemeral=True)
            return
        if channel is not None and channel.guild.id != interaction.guild.id:
            await interaction.response.send_message("Choose an alert channel in this server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            target = channel or await self.channel(int(configured_channel_id))
        except discord.HTTPException as exc:
            await interaction.followup.send(f"Could not access the alert channel: {exc}", ephemeral=True)
            return
        if target.guild.id != interaction.guild.id:
            await interaction.followup.send("The configured channel belongs to a different server.", ephemeral=True)
            return
        permissions = target.permissions_for(interaction.guild.me)
        if not (permissions.view_channel and permissions.send_messages and permissions.embed_links):
            await interaction.followup.send(
                "The bot needs View Channel, Send Messages, and Embed Links in the alert channel.", ephemeral=True,
            )
            return
        if kind == "oc_cpr" and not permissions.attach_files:
            await interaction.followup.send(
                "The bot needs Attach Files in the alert channel to send the CPR table.", ephemeral=True,
            )
            return
        if action == "post":
            try:
                snapshot = await asyncio.to_thread(self.crimes.fetch_snapshot, faction=tag)
                if not snapshot.get("ok"):
                    raise CrimeSnapshotError(snapshot_failure_message(snapshot))
                count = await self.send_requirement_digest(
                    kind, faction, snapshot["active_slots"], int(time.time()), force=True, channel=target,
                )
            except (discord.HTTPException, OSError, RuntimeError, ValueError, KeyError, TypeError,
                    sqlite3.Error, requests.RequestException, RateLimitError) as exc:
                self.logger.warning(f"[{tag}] {kind} forced alert failed: {type(exc).__name__}")
                await interaction.followup.send(
                    f"Could not post the report. {oc_failure_message(exc)} "
                    "Any earlier chunks may already have been delivered.",
                    ephemeral=True,
                )
                return
            result = (
                f"Posted {kind} for {count} member(s) in <#{target.id}>."
                if count else f"No current {kind} issues to post."
            )
            await interaction.followup.send(
                f"[{tag}] {result} This counts as today's daily check; automatic alert settings are unchanged.",
                ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        if role is not None and clear_role:
            await interaction.followup.send("Use role or clear_role, not both.", ephemeral=True)
            return
        if role is not None and kind != "oc_payout":
            await interaction.followup.send("Role mentions apply to payout reminders only.", ephemeral=True)
            return
        if role is not None and (role.guild.id != target.guild.id or role.is_default()):
            await interaction.followup.send("Choose a non-everyone role in the alert server.", ephemeral=True)
            return
        if role is not None and not (role.mentionable or permissions.mention_everyone):
            await interaction.followup.send(
                "Make the role mentionable or give the bot Mention Everyone permission to ping it.", ephemeral=True,
            )
            return
        self.set(kind, tag, "channel_id", target.id)
        if role is not None or clear_role:
            self.set(kind, tag, "role_id", role.id if role else "")
        for name, value in (("hours", hours), ("days", days), ("hour", hour)):
            if value is not None and name in DEFAULTS[kind]:
                self.set(kind, tag, name, int(value))
        if mention_members is not None:
            self.set(kind, tag, "mention_members", int(mention_members))
        if action == "on":
            self.set(kind, tag, "enabled", "1")
        self.wake(tag)
        await interaction.followup.send(
            f"Settings saved.\n{self.status_text(kind, tag)}",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
        )
