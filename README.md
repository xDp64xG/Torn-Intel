# TornIntel

A Python CLI for pulling Torn faction data from the API and storing it in a local SQLite database. Built for analysis — sync data once, query it forever.

## Setup

### 1. Install dependencies

```bash
pip install python-dotenv requests
```

Optional Discord bridge:

```bash
pip install discord.py
```

### 2. Configure API keys

Copy `.env.example` to `.env` and add your API key(s):

```bash
# .env
TORN_API_KEYS=YourKey1Here,YourKey2Here,YourKey3Here
TORN_FACTION_ID=12345
TORN_SHOPLIFTING_WEBHOOK_URL=https://discord.com/api/webhooks/...
TORN_SHOPLIFTING_MENTION=<@&123456789012345678>
```

Multiple keys are recommended. The system automatically rotates through them and backs off when one hits a rate limit. The faction ID is used to filter leaderboards to your members only — find it in the Torn URL on your faction page.

API requests use `comment=Torn Intel` so Torn's API-key usage log identifies the bot.
The space is URL-encoded automatically. `TORN_COMMENT` can supply a custom audit
label; the old `TornAPI` and `TornIntel` labels are upgraded to `Torn Intel`.
The bank APR request uses `comment=TornIntel`.

### 3. Run your first sync

```bash
python main.py sync attacks --mode backfill
```

This walks backward through all available attack history (~10 months) and saves everything to `data/tornintel.db`.

---

## Commands

### `discord` - Run TornIntel from Discord

```
python main.py discord serve [options]
```

This starts a Discord bot that executes the same CLI commands you already use.
No duplicate command matrix is maintained - it shells out to `main.py` so parity
with CLI stays automatic.

It also includes a structured slash command for reports with autocomplete:
- Recent `war_id` values
- Recent `chain_id` values
- Known item names
- Known item categories

Environment variables:

```bash
TORN_DISCORD_BOT_TOKEN=your_bot_token
TORN_DISCORD_BOT_PREFIX=!ti
TORN_DISCORD_GUILD_ID=123456789012345678
TORN_DISCORD_COMMAND_TIMEOUT=180
TORN_DISCORD_ENABLE_MESSAGE_CONTENT_INTENT=0
TORN_DISCORD_BANKER_ROLE=Bankers
TORN_DISCORD_REVIVE_CHANNEL_ID=
TORN_DISCORD_REVIVE_POLL_SECONDS=20
TORN_USER_API_KEY_ENCRYPTION_KEY=
TORN_DISCORD_OC_DELAY_CHANNEL_ID=
TORN_DISCORD_OC_DELAY_POLL_SECONDS=60
TORN_DISCORD_ATTACKS_AUTOSYNC=1
TORN_DISCORD_ATTACKS_POLL_SECONDS=15
TORN_DISCORD_ARMOURY_AUTOSYNC=0
TORN_DISCORD_ARMOURY_SYNC_POLL_SECONDS=60
```

Notes:
- `TORN_DISCORD_ENABLE_MESSAGE_CONTENT_INTENT=0` (default) avoids privileged-intent errors and supports slash commands.
- Set it to `1` only if you also enable **Message Content Intent** in the Discord Developer Portal and want `!ti` prefix commands.
- To enable member key submission, generate a Fernet encryption key with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode('ascii'))"` in your project environment and store it as `TORN_USER_API_KEY_ENCRYPTION_KEY` in `.env`. Keep it private and stable across restarts; replacing it makes previously saved member keys unreadable. Members then use `/add` followed by `/ti_add_api_key`. Existing key submission also validates overdose-stat access, so custom keys need those existing permissions as well as user `revives` for chance estimates.
- To submit keys on behalf of consenting members or add faction-pool keys, use
  `/ti_manage_api_key` in a server where the bot is available. Select a faction
  and action (`Add member key` or `Add faction pool key`); a Torn user ID is
  required only for a member key. Enter the key in the private modal, never in
  a channel. Torn identifies the owner and checks faction membership; member
  keys must also provide overdose-stat access.
  Keys are encrypted with the same Fernet key. A member's own submitted key
  takes precedence over an officer-added member key. To remove an added pool
  key, choose its owner from the `pool_owner` suggestions; removing a member
  key requires their Torn ID. These actions do not remove a member's own key
  or keys configured in `.env`.
- Key management no longer requires Manage Server or `TORN_DISCORD_GUILD_ID`.
  Anyone permitted to use the command in any server with the bot can add,
  replace, or remove managed keys for all configured factions. Restrict command
  access through Discord's integration and channel permissions as needed.
  Restart the bot to sync the updated command; Discord's existing command
  overrides may still need to be adjusted by a server administrator.
- Submitting either kind of key or using `/ti_add_api_key` tests the basic,
  armoury, funds, and attack faction-news selections and privately reports
  which access was confirmed. A failed check can also mean an API or network
  error and does not prevent saving. Pool keys rotate for faction API calls,
  so ensure each key has the permissions needed by the enabled watchers.
  Membership is checked on submission; remove a pool key if its owner leaves
  the faction or withdraws consent.
  The bot updates its pool immediately; restart other running processes after
  pool changes. Newly started processes load the encrypted keys automatically.

Run:

```bash
python main.py discord serve
```

Or override directly:

```bash
python main.py discord serve --token YOUR_TOKEN --prefix !ti --guild-id 123456789012345678
```

Only one bot (`discord serve`) and one listener (`revive_listener serve`) can run
per database. A second copy exits with "already running (PID ...)" instead of
posting duplicate alerts. The lock files live next to the database. The lock
can't see a copy on another machine that uses the same bot token, so stop any
local test bot while the server copy is running.

On the Linux server, run [`Reference/updater.py`](Reference/updater.py) inside
tmux to keep the `developer` branch deployed:

```bash
tmux new -s Updater
venv/bin/python Reference/updater.py              # watch: update + keep services healthy
venv/bin/python Reference/updater.py --restart    # update if needed, restart once, exit
venv/bin/python Reference/updater.py --status     # show running service PIDs
```

The updater:

- Stops every bot and listener process before starting exactly one of each in
  the `DiscordBot` and `ReviveListener` tmux sessions. This includes copies
  started outside tmux or from an old checkout.
- Allows only one watcher at a time and stops older updater loops.
- Checks once a minute that each service has exactly one process and restarts
  them if not.
- Keeps the Cloudflare tunnel, and its URL, running across restarts. Use
  `--restart --new-tunnel` to force a new URL.
- Keeps a crashed service's tmux pane open with its exit code.

Discord commands:

- Slash: `/ti` to run any CLI command string.
- Slash: `/ti_report` for report-style commands with guided options + autocomplete (includes war_payout summary/top/full/csv/image controls).
- Slash: `/ti_war_payout` guided payout command for ranked wars with optional summary/top/full views and CSV/PNG exports.
- Slash: `/ti_revives` guided revives search command.
- Slash: `/ti_revive_logs` privately view a configured faction's incoming, outgoing, or combined revive logs.
- Slash: `/ti_revive_chance` privately get a rough target revive-chance estimate; defaults to your linked Torn account.
- Slash: `/ti_revive_contract` privately start, end, list, report, or estimate faction revive contracts (Manage Channels permission required).
- Slash: `/add` link your Discord user to your Torn player ID. Omit `user_id` to search configured faction rosters for one exact display-name match; supply `user_id` manually if no unique match is found.
- Slash: `/ti_withdraw` request a vault withdrawal; faction is determined by the caller's `Saints` or `Spartan` role, and the request alerts that faction role plus `TORN_DISCORD_BANKER_ROLE`.
- Slash: `/ti_bank_channel` configure a shared bank channel or a separate channel for a faction.
- Slash: `/bankapr rates` shows current bank rates; add `balance` for an unmodified estimate on up to $2 billion. `/bankapr calculate` compares no perks, the Torn City Investments (TCI) stock benefit, bank interest merits, and both together. Set `merit_levels` from 0 to 10 (default 10); these are hypothetical scenarios, not detected account perks. Each merit level increases the base rate by 5%, TCI increases it by 10%, and the two bonuses multiply. Estimates use simple APR over a 365-day year and assume 30-day months; they exclude other bonuses and rounding.
- Slash: `/bankapr channel` sets or views the dedicated APR alert channel, or disables alerts with `disable:true` (Manage Channels permission required). The first check posts current rates; subsequent checks run hourly and post rate changes. Previously configured channels also receive one initial post after upgrading. The channel and baseline survive restarts, and a failed post is retried at the next check. Only one shared APR channel is configured per bot.
- Slash: `/revive` and `/r` request a revive for a target Torn ID after hospital-status API validation.
- Slash: `/ti_revive_active` list active revive requests.
- Slash: `/ti_revive_cancel` cancel your pending revive request.
- Slash: `/ti_revive_settings` view or configure request timeout, minimum chance, regular/contract ping roles, and per-provider default contract prices (Manage Channels permission required).
- Slash: `/ti_revive_channel` set or view the active revive channel.
- Slash: `/ti_oc_delay_channel` set or view the OC delay alert channel.
- Slash: `/ti_shoplifting` start, update, stop, test, explain, or view shoplifting alerts per area, with per-area trigger and security filters.
- Slash: `/ti_retal` enable or disable per-faction retal tracking for successful incoming attacks (not assists or losses), choose all/ranked-war attacks, set its alert channel and an optional role to mention.
- Slash: `/ti_chain_saver` enable or disable per-faction chain warnings, configure timer thresholds, and select a role to mention.
- Slash: `/ti_oc_alerts` per-faction payout reminders, inactivity pings, missing-item pings, and daily CPR officer reports.
- Slash: `/ti_oc_cpr_rule` list, set, or remove per-faction crime/role CPR overrides for Discord alerts.
- Slash: `/ti_oc_cpr_table` view or choose each faction's CPR report table.
- Slash: `/ti_reaction_role` post a message that grants roles when members react, with multiple emoji → role bindings per message.
- Prefix: `!ti <command>` to run any CLI command string.
- Long-running jobs: `!ti_bg`, `!ti_jobs`, `!ti_stop`, `!ti_output` (slash equivalents included).

Output formatting:

- Responses are sent in Discord embeds.
- Embed descriptions use `ansi` code blocks so your existing TornIntel color output remains readable in Discord clients that support ANSI rendering.
- This aligns with Discord colored text generator style workflows while keeping Discord-native presentation.
- Revive request embeds include Torn profile links for target/requester.
- When a revive request is fulfilled, the posted request embed is auto-updated to green and shows the reviver name.
- Posted revive requests have **Claim/Unclaim**, **Profile / Revive** (opens `profiles.php?XID=<target>`), and **Cancel** buttons. Claiming updates the embed with the claimer; the buttons are removed once the request is fulfilled, cancelled, or expired.
- Cancel is allowed for the requester, the target/requester by linked Torn ID, or members with Manage Messages. Cancelled requests are kept with `status='cancelled'`.
- Requests expire after `/ti_revive_settings timeout_minutes` (default 15, `0` disables expiry). Claiming restarts the timer, and a 120-second grace period allows late revive logs to fulfill the request first.
- Only revives performed by members of the configured factions (`TORN_FACTIONS` IDs) fulfill a request; revives from outside factions are ignored.
- Optional role pings are sent for regular and contract requests. Requests below the configured minimum chance are rejected; an unavailable estimate is accepted.
- `/ti_revive_contract start` uses the provider's default success/failure prices from `/ti_revive_settings` when prices are omitted.
- The Discord bot continuously syncs each configured faction's v1 `faction/?selections=revives` logs, even without pending requests, and reconciles active Discord requests. The interval is controlled by `TORN_DISCORD_REVIVE_POLL_SECONDS`. Each faction needs its own key pool with faction API access; the initial background sync covers the previous 24 hours. CLI backfill remains available for older history.
- Revive requests from Discord or the local listener include a chance snapshot. The estimate uses **the target's** encrypted key submitted through `/ti_add_api_key`, not the requester's key or a faction key. A limited-access key with the user `revives` selection is required to read personal incoming revives. No saved key, insufficient permissions, invalid data, or incomplete pagination produces **Unavailable**, never a guessed percentage.
- Estimates assume a **skill-100 reviver**, count successful received revives over the previous 24 hours, and use the existing community-model time-decaying penalty. They are not live Torn quotes and do not include current Early Discharge effects. An estimate of 50% or lower includes a warning. The timestamped snapshot persists when a request is fulfilled or cancelled; `/ti_revive_chance` fetches a fresh estimate.
- The percentage in `/ti_revive_logs` is the recorded chance **at that historical attempt**, not a current chance estimate.
- The Discord bot can also poll `sync crimes --mode live` and post OC delay start/resolve alerts for flying members when `TORN_DISCORD_OC_DELAY_CHANNEL_ID` or `/ti_oc_delay_channel` is configured.

Overdose alerts:
- The tracker prefers member keys submitted with `/ti_add_api_key`, falling back to faction contributors when a personal read is unavailable.
- Personal lifetime overdose totals and faction contribution totals are different counters. A baseline records its source; switching sources (including a temporary key failure and recovery) seeds a new baseline without reporting the difference as overdoses.
- On the first poll after upgrading, legacy baselines with an unknown source are also re-seeded without alerts. Subsequent increases from the same source produce normal delta alerts. Decreased same-source readings are logged and ignored so stale API data cannot create a false rebound alert.

Bank withdrawal setup:
- Set `FACTION_GTS_ROLE=Saints` and `FACTION_GTH_ROLE=Spartan` if the Discord role names differ from those defaults. Set `FACTION_GTH_NAME=Glory to Heroes` and configure the GTH ID/key pool.
- Set `TORN_DISCORD_BANKER_ROLE` to the exact Discord role name that should be pinged on withdrawal requests (default: `Bankers`).
- Each requester must run `/add user_id:<Torn player ID>` once. `/ti_withdraw amount:<amount>` will fail if the member has no faction role or has both faction roles.
- Reprocessing the same Discord interaction reuses its existing withdrawal request; intentionally submitting a new command still creates a new request, even for the same amount. Bank alert delivery is serialized for watchers sharing the database directory, and successfully posted requests are not posted again.
- The first **Fulfill** click records the banker and claims the request. That same button then becomes the prefilled faction-vault link; click **Fulfill** again to open Torn. There is no separate Open Vault button. Discord cannot open a URL and report the clicking user in a single button action.
- A request has a 1-hour **pending-time** countdown, which pauses while a banker is processing it. If no payment is found within the 5-minute verification window, the same request returns to pending with its remaining countdown. The requester is notified that **no new request is needed**. Only a genuinely expired or cancelled request needs replacing.
- Timed-out banker claims are retained across retries and restarts. Request embeds show the five most recent timed-out bankers, including after fulfillment; older claims remain in the database. Claims overwritten before this update cannot be recovered, but the current legacy claim is retained if it times out.
- If faction payment logs cannot be read, the claim stays in process and the bot logs the verification failure instead of treating unavailable data as proof that no payment occurred. Update the bank userscript to **0.6.1** for clarified expiry notices and restart the bot/listener after updating the backend.
- The local listener must be running for the Torn userscript. For same-LAN/mobile access, start it with `python main.py revive_listener serve --host 0.0.0.0 --port 8765`. For remote access, use a running tunnel and replace its temporary trycloudflare URL in `scripts/tampermonkey/revive_request_endpoint.json`; trycloudflare URLs expire when their tunnel stops.

Reaction roles:

- `/ti_reaction_role action:post channel:<#123> pairs:🔫=<@&111>, 💊=<@&222> message:Pick your alert pings` posts one message, adds every reaction, and stores each emoji → role binding.
- `pairs` accepts several bindings separated by commas, semicolons, pipes, or newlines, using `=`, `=>`, or `:` between the emoji and the role mention/ID. A single `emoji` + `role` pair also works.
- `action:add` binds more emoji/role pairs to an existing `message_id` in the given channel; `action:remove` clears one emoji (or the whole message when no emoji is given); `action:list` shows every binding grouped by message.
- `mode:keep` (default) leaves the reaction in place and removes the role when the member un-reacts.
- `mode:toggle` clears the member's reaction as soon as it is processed, so reacting again removes the role. This needs **Manage Messages** in the channel and is set per message.
- The bot needs **Manage Roles** and a role ranked above every granted role.

### `sync` — Import data from the API

```
python main.py sync <module> --mode <mode> [options]
```

**Modules:** `attacks`, `chains`, `rankedwars`, `armoury`, `crimes`, `revives`

**Modes:**

| Mode | Description |
|------|-------------|
| `backfill` | Walk backward from now, importing everything not yet in the database. Continues until API history is exhausted or a `--from` boundary is reached. |
| `live` | Catch up from the latest known state. For `attacks` this means new attacks; for `crimes` this refreshes the current OC roster/slots snapshot. |

**Options:**

| Flag | Description |
|------|-------------|
| `--from <timestamp>` | Unix timestamp lower bound (stop here when walking backward) |
| `--to <timestamp>` | Unix timestamp upper bound (start here instead of now) |
| `--filters incoming\|outgoing` | Filter to only incoming or outgoing attacks |
| `--pages <n>` | Max pages for modules that support paged backfill (used by `crimes --mode backfill`, default: 50) |

**Examples:**

```bash
# Import all available history
python main.py sync attacks --mode backfill

# Deep attacks history pull with explicit lower boundary
# (if rate limited, rerun the same command; checkpoint resume is automatic)
python main.py sync attacks --mode backfill --from 1700000000

# Import all attacks for a specific chain's time window
# (get timestamp_start/timestamp_end from the chains table)
python main.py sync attacks --mode backfill --from 1783679454 --to 1783817462

# Import only new attacks since last sync
python main.py sync attacks --mode live

# Import all chain metadata (returns last 100 completed chains)
python main.py sync chains --mode backfill

# Import chains from a specific time period (e.g., during a ranked war)
# Use war_start and war_end timestamps from the rankedwars table
python main.py sync chains --mode backfill --from 1781956800 --to 1781969561

# Import new chains as they complete (picks up chains not yet in database)
python main.py sync chains --mode live

# Sync all ranked wars
python main.py sync rankedwars --mode backfill
```

---

### `watch` — Continuous live sync

```
python main.py watch <module> [options]
```

Runs aggressively: pulls data as fast as possible until caught up, then polls at the cooldown interval. Automatically rotates API keys on rate limits.

**Options:**

| Flag | Default | Description |
|------|---------|-------------|
| `--cooldown <seconds>` | 5 | How long to wait between polls when fully caught up |
| `--duration <seconds>` | ∞ | Total runtime limit (omit to run forever) |
| `--faction <TAG\|all>` | all | Faction(s) to watch each cycle (e.g. GTS, GTH). `all` covers every configured faction, including any added later. |

**Examples:**

```bash
# Run forever, poll every 10 seconds when caught up
python main.py watch attacks --cooldown 10

# Run for 8 hours
python main.py watch attacks --cooldown 10 --duration 28800
```

While the Discord bot (`python main.py discord`) is running, attacks are also kept live automatically for every
configured faction (GTS, GTH, and any future `FACTION_<TAG>_*` you add) via a built-in background task — you no
longer need a separate `watch attacks` process just to keep attacks flowing. Poll interval:
`TORN_DISCORD_ATTACKS_POLL_SECONDS` (default 15s). Disable with `TORN_DISCORD_ATTACKS_AUTOSYNC=0`.

**Recommended for ongoing data collection.** Leave this running in a terminal to capture all future chain activity in real time.

---

### `shoplifting` - shoplifting security alerts

```bash
python main.py shoplifting start
```

Polls Torn's `shoplifting` selection and sends a Discord webhook alert for every area Torn reports:

| Area | Security | Default trigger | Available triggers |
| --- | --- | --- | --- |
| `jewelry_store` | Three cameras, One guard | `all` | `any`, `all`, `cameras`, `guards` |
| `big_als` | Four cameras, Two guards | `any` | `any`, `all`, `cameras`, `guards` |
| `pharmacy` | Three cameras, Checkpoint | `any` | `any`, `all`, `cameras`, `checkpoint` |
| `cyber_force` | Two cameras, One guard | `any` | `any`, `all`, `cameras`, `guards` |
| `super_store` | Two cameras, Checkpoint | `any` | `any`, `all`, `cameras`, `checkpoint` |
| `tc_clothing` | One camera, Checkpoint | `any` | `any`, `all`, `cameras`, `checkpoint` |
| `bits_n_bobs` | Two cameras | `any` | `any` |
| `sallys_sweet_shop` | One camera | `any` | `any` |

How each trigger behaves:

- `any` — one alert the moment a security item goes down, naming it. It does not repeat while that item stays down, and re-arms once the item comes back up.
- `all` — a single alert when every watched item is down at the same time. It does not repeat until the area is secured again.
- `cameras` / `guards` / `checkpoint` — same edge behavior as `any`, but only watches that kind of security. Only offered for areas that actually have it, and only where the area has more than one item.

Configure the webhook and optional mention in `.env`:

```bash
TORN_SHOPLIFTING_API_KEY=YourTornApiKey
TORN_SHOPLIFTING_WEBHOOK_URL=https://discord.com/api/webhooks/...
TORN_SHOPLIFTING_MENTION=<@123456789012345678>
TORN_SHOPLIFTING_POLL_SECONDS=30
```

`TORN_SHOPLIFTING_API_KEY` falls back to `TORN_API_KEY` or the first `TORN_API_KEYS` value. Use `<@user-id>` to mention a user or `<@&role-id>` to mention a role. You can also supply `--api-key`, `--webhook-url`, `--mention`, and `--poll-seconds` to `start`. The CLI watcher uses the default triggers above; use the Discord bot for per-area customization.

When the Discord bot is running, use the Discord-native `/ti_shoplifting` command instead of a webhook. Each area is configured individually.

Actions:

- `start` — create and enable the alert for an area. Requires `channel` the first time.
- `update` — change settings on an alert that already exists, without re-entering the channel. Add `force:true` (plus a `channel`) to create and enable it if it does not exist yet.
- `stop` — disable one area, keeping its settings.
- `status` — show channel, trigger, watched security, and message. Use area `All areas` for everything.
- `test` — post the alert text immediately without calling Torn.
- `explain` — print how each trigger behaves plus the security and valid triggers for the chosen area (or all areas).

Options:

- `channel` — alert destination, as a channel mention such as `<#123456789012345678>` or its ID.
- `trigger` — autocompletes to only the triggers that area supports, each with a one-line explanation. Invalid values are rejected.
- `obstacles` — narrows the watch list before the trigger is applied. Autocompletes to that area's real security titles and builds a comma-separated list as you pick. Unknown titles are rejected. Leave blank to watch everything.
- `message` — custom alert text, may include user or role mentions.
- `poll_seconds` — shared by all areas, minimum 5.

Examples:

```
/ti_shoplifting action:start  area:cyber_force channel:<#123> trigger:guards
/ti_shoplifting action:start  area:super_store channel:<#123> trigger:checkpoint
/ti_shoplifting action:update area:big_als trigger:all message:@here Big Al's is open
/ti_shoplifting action:update area:pharmacy channel:<#456> force:true
/ti_shoplifting action:explain area:all
```

Changing `trigger` or `obstacles` resets that area's tracking, so the next matching state fires a fresh alert.

Shoplifting security state survives watcher restarts (SQLite for the bot, the existing JSON state file for the CLI), so restarting does not repost an unchanged opening. Missing or invalid security data is logged, not treated as security coming back up. An alert re-arms only after valid data shows the watched security restored. Failed sends do not consume the alert, and overlapping bot pollers sharing the database directory serialize delivery.

Select `test` to send the alert text immediately, `status` with area `All areas` to review every configuration, or `stop` to disable a single area.

```bash
# Disable a watcher running in another terminal.
python main.py shoplifting stop

# Check whether it is enabled.
python main.py shoplifting status
```

---

### Retal watcher (`/ti_retal`)

Requires the Discord bot, a Torn faction ID and a faction API-key pool
(`FACTION_GTS_KEYS`, `FACTION_GTH_KEYS`, etc.). Retals and chain saving start
**off**. Their settings and notification state are stored in the existing SQLite
database and survive restarts. Manage Channels permission is required to use
their commands; the bot needs View Channel, Send Messages and Embed Links.

```
/ti_retal faction:GTS action:on channel:#retals mode:all
/ti_retal faction:GTH action:on channel:#gth-retals mode:war
/ti_retal faction:GTS action:configure mode:war
/ti_retal faction:GTS action:configure role:@Retals
/ti_retal faction:GTS action:configure clear_role:true
/ti_retal faction:GTS action:configure include_abroad:false
/ti_retal faction:GTS action:status
/ti_retal faction:GTS action:off
```

- Polls the selected faction's `attacks` selection every 30 seconds using that
  faction's rotating API pool. It walks additional pages when necessary.
- `all` watches identifiable incoming attacks on faction members; `war` only
  creates alerts for incoming attacks flagged as ranked-war attacks.
- `include_abroad` defaults to `true`. Set it to `false` to skip new incoming
  retal alerts with **`modifiers.overseas = 1`**. This setting is per faction,
  survives restarts, and appears in `status`. Existing retal alerts are still
  reconciled, including fulfillment by an outgoing abroad hit.
- Skips stealthed attacks, unnamed/unknown attackers, and attacks from the
  watched faction itself. Enabling starts watching new attacks, not old history.
- Posts the enemy's profile link, faction, defender, attack result and a deadline
  five minutes after the incoming attack ended. The original Discord message is
  edited through **Pending**, **Fulfilled**, or **Missed**.
- While a retal is pending the alert has link buttons: **Retal** (attack the
  enemy), **Attack log**, **Profile** and **Faction**. The buttons are removed
  once the retal is fulfilled or missed. If a `role` is configured it is
  mentioned when a new retal is posted.
- A qualifying retal must be a winning outgoing attack by a member of the
  **watched faction**, against the original enemy, started after the incoming
  attack ended and completed within its five-minute window.
- Matching requires the retal bonus (**`modifiers.retaliation > 1`**, Torn
  reports `1.5`); a plain hit on the enemy (`1.0`) does not count. The alert
  credits the member who took the bonus. One matching hit fulfills every
  eligible pending alert for that enemy. Ranked-war mode filters the incoming attack, not the matching hit.
- Repeated API results do not create duplicate alerts. Failed Discord delivery
  is retried; deleted messages are reposted. Late API data can correct a missed
  alert when it proves the retal happened within the deadline.
- `configure` changes settings without turning the watcher on. `off` stops
  polling and message updates but keeps settings and existing records. When
  re-enabled, existing pending records are reconciled as well as new attacks.

### Armoury stock alerts (`/ti_armoury_alert`)

Set a per-faction alert channel and item thresholds, then use `action:check` to
check immediately. Alerts show the quantity physically in the armoury and the
quantity on loan separately. The threshold applies only to the in-stock
quantity; loaned items are not added to or subtracted from it. Both counts come
from Torn's faction inventory, which Torn caches for five minutes. TornIntel
additionally caches each faction/category for **12 hours**, shared with OC item
alerts, including across bot restarts and CLI processes using the same database.
`action:check` checks the cached snapshot, fetching only if it has expired; alert
lines show the snapshot age. This deliberately reduces stock-check freshness
to avoid repeated API reads.

```
/ti_armoury_alert action:channel faction:GTS channel_ref:#armoury
/ti_armoury_alert action:set faction:GTS item_id:742 category:temporary threshold:10
/ti_armoury_alert action:check faction:GTS
```

### Donated weapon register

Manually record weapons donated to each faction, including one or two bonuses,
quality percentage, damage, accuracy, and the donor's Torn ID and name. The
optional `donor_discord` field records a Discord member for that entry; it does
not modify the bot's Torn/Discord account links.

```
/ti_weapon_add faction:GTS weapon:"Example Rifle" bonus:"Bonus 1" bonus_two:"Bonus 2" quality:91.5 damage:72.45 accuracy:65.75 donor_id:12345 donor_name:"Donor"
/ti_weapon_list faction:GTS
/ti_weapon_remove faction:GTS entry_id:1
```

Quality, damage, and accuracy must be non-negative. Quality can exceed 100% and
supports decimals (for example, `116.81`).
Adding or removing entries requires Manage Channels, Manage Server, or
Administrator permission. Server members can list entries. The record ID in
the list identifies the exact entry to remove, even for duplicate weapons.
This is a manual donation register, not live armoury availability or borrower
tracking; remove a record when it should no longer appear.

### OC alerts (`/ti_oc_alerts`)

Per-faction organized-crime alerts with four independent features, each with its
own channel and settings. All start **off** and poll every 15 minutes. Daily
features run on the first poll at or after `hour` UTC (default 18).

```
/ti_oc_alerts faction:GTS feature:Payout reminders action:on channel:#oc role:@Bankers hours:24
/ti_oc_alerts faction:GTS feature:Payout reminders action:dismiss crime_id:123456
/ti_oc_alerts faction:GTS feature:Members not in an OC action:on channel:#oc days:3 hour:18
/ti_oc_alerts faction:GTS feature:Members not in an OC action:status
/ti_oc_alerts faction:GTS feature:Members missing an OC item action:on channel:#oc-items hour:18
/ti_oc_alerts faction:GTS feature:CPR requirements officer report action:on channel:#oc-officers hour:18 mention_members:false
/ti_oc_alerts faction:GTS feature:Members missing an OC item action:post
/ti_oc_alerts faction:GTS feature:CPR requirements officer report action:post
/ti_oc_refresh faction:GTS
```

- `/ti_oc_refresh` requires Manage Channels permission. It requests a fresh
  snapshot, bypasses the shared 60-second local cache, and syncs active slots,
  members, CPR and delay state to the database. It supplies Torn's timestamp
  cache-buster; Torn's own caching and API availability still apply. The
  command replies privately and does not post an alert or report.
- Failed refreshes and forced reports include a safe diagnostic or Torn error
  code in the private reply. `/ti_oc_alerts action:status` also shows the most
  recent OC polling or delivery error since the bot started, until it succeeds.
  Access to faction news does not by itself confirm access to organized crimes:
  Torn requires a suitable API key and faction API access permissions for the
  key owner.
- **Payout reminders**: successful crimes with cash or item rewards that have not been
  paid through Torn's payout system `hours` (default 24) after completion are
  listed in a reminder, repeated every `hours` while unpaid (crimes older than
  7 days are dropped). Reminders show cash amounts and item quantities. Crimes
  paid manually can be silenced with `dismiss`.
- **Members not in an OC**: once a day at `hour` UTC (default 18) members who
  have gone `days` (default 3) without being in an OC are listed. Members linked
  with `/add` are mentioned; others are listed by name. Tracking is seeded from
  the last 7+ days of completed crimes, so members with no history are counted
  from that point (or from when they joined the faction).
- **Members missing an OC item**: assigned recruiting/planning members whose
  required item is unavailable get one daily reminder. It names the item,
  crime, and role, with cached armoury stock, loans, snapshot age, and the number
  of missing slots needing that item. Each reminder appends the planned start
  from Torn's `ready_at`, displayed in the reader's local time and as a relative
  time. This is when the crime will be ready, not a guarantee of execution.
  Crimes without a `ready_at` show **not scheduled yet**.
  Stock is not reserved or promised to each
  member. Reminders still post if stock is zero or cannot be read; inventory
  errors are logged and explicitly shown as **unknown**, never zero.
- **CPR requirements officer report**: daily report of assigned active roles
  below their exact table minimum, without member pings by default. By default,
  GTS and other factions use `data/oc_crp_table.json`; GTH uses
  `data/oc_crp_table_gth.json`. Each posted report attaches a readable table
  and its faction's overrides; the bot needs Attach Files in the report channel.
  The numeric role `min_cpr` values are authoritative,
  not the tables' prose summaries or the older tier defaults. Numbered roles use
  Torn's `position_info.label`. Unknown crime/role rules are explicitly flagged
  for officer review, not assigned a guessed minimum. Zero minimums are exempt.
- Set `mention_members:false` or `true` for either item or CPR alerts. Mentions
  require members to link their Torn accounts with `/add`. Unlinked members
  appear by name with Torn profile links; role/everyone mentions are disabled.
- Use `action:post` to force a current missing-item or CPR report immediately,
  even while automatic alerts are off or the report was already sent today.
  It uses the configured channel, or an optional `channel` for this post only,
  and the feature's configured member mentions (which can repeat today's pings).
  It counts as today's daily check, preventing another automatic report today,
  without changing enabled status, channel settings, or the daily hour. If no
  issues remain, the command confirms this privately rather than posting an
  empty report. Manage Channels permission is required; normal caches still apply.
- Daily delivery records persist per faction, feature, and member, preventing
  repeat mentions after restarts, toggling alerts, or retrying failed later
  message chunks. Resolved requirements disappear on the next daily check.
- Both new daily features share one OC snapshot. Snapshots are cached for 60
  seconds across OC live sync and alert callers using the same database. Armoury
  inventory is fetched on demand, once per category per 12-hour cache lifetime,
  including all pages; concurrent callers share one refresh. Invalid/error
  responses are not cached. Separate databases/machines cannot share this lock,
  so unrelated API use can still exhaust a key's limit.
- Current stock comes from faction **inventory**, not reconstructed armoury news:
  news is useful for usage history but cannot guarantee a complete stock baseline.
  The faction key needs limited-access inventory permission and faction API access.
- OC delay alerts use the crime name from Torn, so new crime names don't need
  their own templates or CPR rules. Live sync checks additional pages of active
  crimes when the first response is paginated. An alert is sent once a planning
  crime is past its ready time and an assigned member is traveling or in hospital.

Customize CPR alert minimums without editing the repository tables (Manage
Channels permission required):

```
/ti_oc_cpr_table faction:GTS action:View table
/ti_oc_cpr_table faction:GTS action:Standard table
/ti_oc_cpr_table faction:GTH action:GTH table
/ti_oc_cpr_table faction:GTS action:Custom JSON URL url:https://example.com/table.json
/ti_oc_cpr_table faction:GTS action:Faction default
/ti_oc_cpr_rule faction:GTS action:list crime:"Best of the Lot"
/ti_oc_cpr_rule faction:GTS action:set crime:"Best of the Lot" position:Muscle minimum:60
/ti_oc_cpr_rule faction:GTS action:set crime:"Best of the Lot" minimum:55
/ti_oc_cpr_rule faction:GTS action:remove crime:"Best of the Lot" position:Muscle
```

Table selection is saved separately per faction and affects Discord CPR reports
only, not CLI reports. A custom URL must directly serve a publicly accessible
HTTPS JSON file (no redirects, credentials, or nonstandard ports), using the
same `crimes`, `name`, `tier`, `roles`, `position`, and integer `min_cpr`
structure as the bundled files. The maximum file size is 1 MiB. The bot checks
the table before saving and reloads it for reports; an unavailable or invalid
table fails the report rather than silently using different rules. Use the
view action to download the current base table and overrides privately. The URL
is stored in the bot's settings, so do not include secret credentials in it.

An exact role override wins over a whole-crime override, then the faction table
applies. Omit `position` to override every role in that crime; `minimum:0` exempts
it. Use exact crime and numbered-role names. `list` without a crime shows saved
overrides. Changes apply to the next daily digest and do not send extra reminders
that day. These overrides affect **Discord alerts only**, not CLI CPR reports.
Base table edits are picked up by the next daily digest without restarting.
After deploying, restart the bot to register the new slash command/options.

### Chain saving (`/ti_chain_saver`)

Uses the live `chain` selection, separately from historical chain reports. Each
faction has independent enablement, channel, role, minimum size, timer thresholds
and warning stages.

```
/ti_chain_saver faction:GTS action:on channel:#chain-saving role:@Chain-Savers
/ti_chain_saver faction:GTH action:on channel:#gth-chain-saving role:@Spartans minimum:25
/ti_chain_saver faction:GTS action:configure minimum:50 warning:100 urgent:45 final:20
/ti_chain_saver faction:GTS action:configure clear_role:true
/ti_chain_saver faction:GTS action:status
/ti_chain_saver faction:GTS action:off
```

- Defaults: minimum **10 hits**, warnings strictly below **120**, **60**, and
  **30 seconds**. Customize with `minimum`, `warning`, `urgent` and `final`;
  values must satisfy `minimum >= 1` and `0 < final < urgent < warning < 300`.
- Normal checks are every **4 minutes**, but an active eligible timer schedules
  an earlier check when necessary to catch the first warning.
- After the first warning, checks are at most **60 seconds** apart; after the
  urgent warning, at most **30 seconds** apart. The final stage checks every
  **15 seconds** until the timer refreshes or expires. Custom thresholds can
  shorten these intervals.
- Each stage alerts once per timer countdown. A refreshed timer or a new chain
  re-arms warnings and schedules around the next first-warning threshold.
  Changing thresholds also resets the warning stages.
- If the first observation is already urgent/final, sends the most urgent
  applicable warning rather than several stale warnings together.
- No warnings for expired chains, cooldowns or chains below the minimum.
- If a chain that already received a warning ends, the next check posts a
  **Chain broke** alert (mentioning the role) with the hit count it reached and
  the remaining chain cooldown, or `none`. It is sent once. Chains that end
  without a recent warning are not reported.
- Alerts only mention the selected role. The role must be mentionable, or the
  bot must have Mention Everyone permission. `clear_role:true` removes the ping.
- Failed delivery does not consume a warning stage, so the next check retries.

---

### `sync --mode search` — Query the local database

```
python main.py sync attacks --mode search [filters] [options]
```

Read-only. Never hits the API. Query by any combination of filters — they are ANDed together. Returns up to `--limit` results (default: 25), newest first by default.

For `crimes`, search displays active OC slots and supports quick filters through existing flags:
- `--player` filters by assigned member name.
- `--item` filters by required item name (or crime name text match).

For `revives`, search uses the same generic flags with revive aliases:
- `--reviver` / `--reviver-name`
- `--target` / `--target-name`
- `--result`

Revive search prints the full hospital reason on a continuation line so long Torn reason text is not cut off.

When `--player` is used for crimes, output also includes `historical` rows sourced from crime slot history so you can see previous known OC positions with real crime names and statuses (for example `completed`), not only currently active slots.
Run `sync crimes --mode backfill` periodically to expand historical coverage from completed crimes.

**Filters:**

| Flag | Description |
|------|-------------|
| `--attacker <id>` | All attacks made by this player (numeric ID) |
| `--attacker-name <name>` | All attacks made by this player (by name, case-insensitive) |
| `--defender <id>` | All attacks against this player (numeric ID) |
| `--defender-name <name>` | All attacks against this player (by name, case-insensitive) |
| `--result <type>` | Filter by attack outcome (Attacked, Mugged, Hospitalized, Lost, Escape, Stalemate, Assist, etc.) |
| `--chain <hit#>` | All attacks that were exactly at chain hit #N |

**Options:**

| Flag | Description |
|------|-------------|
| `--limit <n>` | Max results to return (default: 25) |
| `--oldest` | Show oldest attacks first (default: newest first) |

**Examples:**

```bash
# Last 10 Mugged attacks (newest first)
python main.py sync attacks --mode search --result Mugged --limit 10

# All attacks by Ruztytitan
python main.py sync attacks --mode search --attacker-name Ruztytitan --limit 50

# Ruztytitan's Attacked results, oldest first
python main.py sync attacks --mode search --attacker-name Ruztytitan --result Attacked --oldest

# All attacks against a player
python main.py sync attacks --mode search --defender-name edelweiss03 --limit 30

# Combined: searches are ANDed
python main.py sync attacks --mode search --attacker-name Ruztytitan --result Mugged --limit 5
```

---

### `report` — Chain analysis reports

```
python main.py report attacks <report_type> --chain_id <id> [options]
```

All reports require `--chain_id` — the chain's numeric ID from the `chains` table (not the chain number like 5000). To find it:

```bash
# Find chain IDs by chain number
python main.py sync chains --mode backfill   # sync first if needed
# Then query: SELECT chain_id FROM chains WHERE chain_number = 5000
```

**Report types:**

#### `chain_stats`
Overall statistics for a chain.

```bash
python main.py report attacks chain_stats --chain_id 65999465
python main.py report attacks chain_stats --chain_id 65999465 --top_n 20
```

Output includes: faction hits tracked, unique attackers, total/avg respect, success rate, duration, result breakdown (Attacked/Mugged/Lost/etc.), and a top-N attacker table showing hits, respect, avg, success rate, and chain hit range.

`--top_n` controls how many players appear in the top attackers table (default: 10). Filtered to your faction if `TORN_FACTION_ID` is set in `.env`.

#### `chain_leaderboard`
Ranked list of faction members by contribution.

```bash
python main.py report attacks chain_leaderboard --chain_id 65999465
```

Output includes: rank, name, faction, hits, total respect, success rate. Filtered to your faction automatically if `TORN_FACTION_ID` is set.

#### `chain_player`
All attacks by a specific player within a chain, with per-hit detail.

```bash
python main.py report attacks chain_player --chain_id 65999465 --player Ruztytitan
```

Output includes: summary (hits, success rate, total/avg respect, first/last hit number) and a full table of every attack — chain hit number, result, respect, defender, and timestamp.

#### `chain_hit`
Find the attacker who made a specific hit number.

```bash
python main.py report attacks chain_hit --chain_id 65999465 --hit_number 4000
```

Note: `--hit_number` matches the `chain` field in the database, which stores each attack's position within the chain (e.g. hit #4000 = the 4000th hit of that chain). Only hits your faction made are in the database.

---

## Ranked Wars — Sync & Analysis

### Syncing Ranked War Attack Data

Ranked wars are stored separately from regular attacks. To capture all attacks for a specific war:

```bash
# 1. Sync ranked war metadata first (get war IDs and timestamps)
python main.py sync rankedwars --mode backfill

# 2. Find your war — query the rankedwars table
# SELECT war_id, our_faction_name, opponent_faction_name, 
#        war_start, war_end FROM rankedwars 
# WHERE war_id = 43902

# 3. Sync attacks for that war using its timestamp window
python main.py sync attacks --mode backfill \
  --from <war_start> --to <war_end>
```

**Important:** Each attack is saved with:
- **attack_id** (primary key — unique identifier for each attack)
- **is_ranked_war** (boolean — 1 if part of a ranked war, 0 if not)
- **timestamp_started** (when the attack occurred — use this to match against war window)
- **attacker_id, defender_id** (faction IDs for comparison with ranked war factions)

You can then query attacks and ranked wars separately and compare:

```bash
# Query war attacks by timestamp
python main.py sync attacks --mode search \
  --result Attacked \
  --limit 1000

# Compare with ranked war data (stored in rankedwars table)
# SELECT * FROM rankedwars WHERE war_id = 43902
# SELECT COUNT(*), SUM(is_ranked_war) FROM attacks 
#   WHERE timestamp_started >= <war_start> AND timestamp_started <= <war_end>
```

---

## Ranked Wars Reports

Analyze faction ranked wars, including faction scores, participating attackers, and detailed breakdowns.

```
python main.py report rankedwars <report_type> --war_id <id> [options]
```

All reports require `--war_id` — the ranked war's numeric ID. Get war IDs from the `rankedwars` table:

```bash
# Sync all ranked wars first
python main.py sync rankedwars --mode backfill

# Then query available wars
# The rankedwars table has: war_id, our_faction_name, opponent_faction_name, scores, chains, timestamps, war_start, war_end
```

**Report types:**

#### `war_stats`
Overall statistics for a ranked war.

```bash
python main.py report rankedwars war_stats --war_id 43153
python main.py report rankedwars war_stats --war_id 43153 --top_n 20
```

Output includes:
- Participating factions and their scores
- War duration, start/end times, and target respect
- Winner faction
- Attack counts and statistics (total respect, average respect, success rate)
- Result breakdown (Attacked/Mugged/Lost/etc. for each faction)
- Top N attackers (default: 10) with hits, respect earned, success rate, and hit range

`--top_n` controls how many players appear in the top attackers table (default: 10).

#### `war_leaderboard`
Ranked list of attackers by contribution within a war.

```bash
python main.py report rankedwars war_leaderboard --war_id 43153
python main.py report rankedwars war_leaderboard --war_id 43153 --top_n 20
```

Output includes: rank, name, hits, total respect, success rate. Ordered by hit count (highest first). `--top_n` limits results (default: 10).

#### `war_player`
All attacks by a specific player within a ranked war.

```bash
python main.py report rankedwars war_player --war_id 43153 --player Ruztytitan
```

Output includes: summary (hits, success rate, total/avg respect) and a full table of every attack — chain hit number, result, respect, defender, and timestamp.

---

## War Payouts

Calculate and display fair payouts for faction members based on their war contributions, with support for costs (xanax, bounty), assists, and outside hits.

```
python main.py report rankedwars war_payout --war_id <id> --total_payout <$> [options]
python main.py payout rankedwars --war_id <id> --total_payout <$> [options]
```

**Parameters:**

| Flag | Description |
|------|-------------|
| `--war_id` | The ranked war's ID (required) |
| `--total_payout` | Total payout pool in dollars (required) |
| `--xanax_cost` | Xanax cost to deduct from pool (default: 0) |
| `--bounty_cost` | Bounty cost to deduct from pool (default: 0) |
| `--faction_cut` | Faction cut percentage 0-100 (default: 0) |
| `--per_assist` | Payment per assist on opposing faction (default: 0) |
| `--pay_outside_hits` | Pay for hits outside war target (0=no, 1=yes, default: 0) |
| `--per_outside_hit` | Flat payment per eligible outside hit (default: 0) |

**How payouts are calculated:**

1. Query only attacks up to war end timestamp (stops chains that continue after war)
2. Classify attacks:
   - **War hits**: attacks marked as `is_ranked_war=1` (contribute to respect pool)
   - **Assists**: hits on opposing faction (counted separately, flat $/assist)
  - **Outside hits**: successful, non-assist attacks not on the opposing faction (optional, if `--pay_outside_hits 1`)
3. Apply the faction cut to the total payout, then deduct xanax, bounty, and assist costs
4. Calculate the war distribution pool from the remaining amount
5. Distribute respect-based portion proportionally by player respect
6. Add assist bonuses (flat amount per assist if on opposing faction)
7. Add outside hit bonuses (`outside hits × per_outside_hit`) separately, without reducing the war distribution pool
8. Cap chain bonuses at player's avg_respect_per_hit (prevents overpayment)
9. Store full audit trail in payouts table

**Example with all features:**

```bash
# War with $50k pool, $5k xanax, $1k bounty, 20% cut, $50/assist, and $100/outside hit
python main.py payout rankedwars --war_id 43153 --total_payout 50000 \
  --xanax_cost 5000 --bounty_cost 1000 --faction_cut 20 --per_assist 50 \
  --pay_outside_hits 1 --per_outside_hit 100

# Calculation:
# - Costs deducted: $5k + $1k + (assists × $50) = pool reduced
# - Remaining: (50k - 5k - 1k - assists_cost) × 0.80 = distribution pool
# - Per-player: respect% × pool + (assists × $50) + (outside hits × $100)
```

**Output shows:**
- War Hits (war_hits column): attacks marked as ranked war
- Assists (ast column): hits on opposing faction
- Outside (out column): hits outside war target
- Respect: earned from war hits only
- Bonus: chain bonuses (capped at avg/hit)
- %: player's share of total respect

### Discord war payout output options

`/ti_war_payout` supports explicit output views so you can choose what to post each run:

- `view_summary` (default: true): sends payout math summary embed
- `view_top` (default: true): sends top players table embed
- `view_full` (default: false): sends full payout table (all players) in ANSI-colored embed chunks
- `export_csv` (default: false): attaches full payout rows as CSV
- `export_image` (default: false): attaches a PNG top-payout table image
- `top_rows` (default: 20, range: 1-50): row count used by top embed views (image export now renders full payout rows)

If all output toggles are off, command returns an error and asks you to enable at least one output type.

The same output controls are available in `/ti_report` when using `module=rankedwars` and `report_type=war_payout`.
- Payout: total player share (respect + assists + outside)

---

## Finding a Chain ID

Chain IDs are stored in the `chains` table after running `sync chains`. The `chain_number` is the sequential chain count (e.g. 5000th chain = `chain_number = 5000`), while `chain_id` is Torn's internal ID for that specific chain run.

**Note:** The Torn API only returns the most recent 100 completed chains. Use `--mode backfill` once to get your initial history, then `--mode live` to pick up new chains as they complete.

### Finding Chains by Timestamp

You can backtrack chains using timestamp ranges, just like attacks:

```bash
# Sync all available chains first
python main.py sync chains --mode backfill

# Get chains that occurred during a ranked war
python main.py sync chains --mode backfill --from 1781956800 --to 1781969561

# Then query for chains in that window
# SELECT chain_id, chain_number, respect, timestamp_start, timestamp_end 
# FROM chains 
# WHERE timestamp_start >= 1781956800 AND timestamp_start <= 1781969561
# ORDER BY timestamp_start DESC;
```

Example workflow — find all chains during War 43902:
1. Get war timestamps: `SELECT war_start, war_end FROM rankedwars WHERE war_id = 43902`
2. Import chains from that period: `python main.py sync chains --mode backfill --from 1781956800 --to 1781969561`
3. Find specific chains: `SELECT chain_id, chain_number FROM chains WHERE timestamp_start BETWEEN 1781956800 AND 1781969561`
4. Sync attacks for those chains: `python main.py sync attacks --mode backfill --from 1781956800 --to 1781969561`
5. Run reports: `python main.py report attacks chain_leaderboard --chain_id <chain_id>`

---

## Database Schema

Data is stored in `data/tornintel.db` (SQLite). Key tables:

### attacks
Every synced attack with complete details:
- **attack_id** (INTEGER, PRIMARY KEY) — Unique attack identifier from Torn API
- **attacker_id, defender_id** — Faction member IDs
- **attacker_faction_id, defender_faction_id** — Faction IDs (use to filter to war participants)
- **timestamp_started, timestamp_ended** — Attack timestamps (use to match war windows)
- **is_ranked_war** (BOOLEAN) — 1 if part of ranked war, 0 if regular attack
- **respect_gain** — Respect earned by attacker
- **chain** — Hit number within the chain (e.g., 4000 = 4000th hit)
- **result** — Attack outcome (Attacked, Mugged, Lost, Assist, etc.)
- **modifiers** — Various modifier fields (war, fair_fight, chain_bonus, etc.)

### rankedwars
Ranked war metadata and summary data:
- **war_id** — Unique ranked war identifier
- **our_faction_id, opponent_faction_id** — Faction IDs participating
- **our_score, opponent_score** — Final war scores
- **war_start, war_end** — War window timestamps (use to query attacks table)
- **winner** — ID of winning faction
- **chains** — Active chain count during war
- **timestamp** — When war data was synced

### chains
Chain metadata:
- **chain_id** — Unique chain identifier from Torn API
- **chain_number** — Sequential chain count
- **respect** — Total respect in chain
- **timestamp_start, timestamp_end** — Chain window

### payouts
Calculated war payouts:
- **war_id** — Which war this payout is for
- **player_id, player_name** — Faction member
- **respect_earned** — War respect contribution
- **hits** — Number of war hits
- **payout_total** — Calculated payout amount
- **parameters_used** — Payout calculation settings (JSON)

### Querying War Data

To find all attacks for a specific war:

```sql
-- Get war details
SELECT war_id, our_faction_id, opponent_faction_id, war_start, war_end 
FROM rankedwars 
WHERE war_id = 43902;

-- Get all attacks during that war (substitute war_start, war_end, opponent_faction_id)
SELECT attack_id, attacker_name, defender_name, respect_gain, is_ranked_war, chain
FROM attacks 
WHERE timestamp_started >= 1781956800 
  AND timestamp_started <= 1781969561 
  AND defender_faction_id = 49862
  AND is_ranked_war = 1
ORDER BY timestamp_started DESC;

-- Compare against ranked war score
SELECT COUNT(*) as total_attacks,
       SUM(CASE WHEN is_ranked_war=1 THEN 1 ELSE 0 END) as war_attacks,
       SUM(respect_gain) as total_respect
FROM attacks 
WHERE timestamp_started >= 1781956800 
  AND timestamp_started <= 1781969561 
  AND defender_faction_id = 49862;
```

---

## API Keys & Rate Limiting

- Set multiple keys in `.env` as `TORN_API_KEYS=key1,key2,key3`
- The system uses round-robin rotation and backs off automatically when a key is rate limited
- With 3 keys you can sustain ~5 requests/second without triggering limits
- The `watch` command is designed to use all keys efficiently — it pulls data as fast as possible and only slows down when fully caught up

---

## Armoury — Track Item Usage

Sync and analyze faction armoury activity, including items used, deposited, loaned, and their costs. Track medical items (xanax, morphine, blood bags), utilities, drugs, and more across wars and chains.

### Syncing Armoury Data

```bash
# Import all recent armoury news (backfill from latest)
python main.py sync armoury --mode backfill

# Deep armoury history pull with explicit lower boundary
# (if rate limited, rerun the same command; checkpoint resume is automatic)
python main.py sync armoury --mode backfill --from 1700000000

# Get only new events since last sync
python main.py sync armoury --mode live

# Import armoury activity during a specific time period (e.g., during a war)
python main.py sync armoury --mode backfill --from 1781956800 --to 1781969561

# Continuous monitoring
python main.py watch armoury --cooldown 10
```

For automatic armoury-news sync while the Discord bot runs, set
`TORN_DISCORD_ARMOURY_AUTOSYNC=1`. It checks configured factions sequentially and
waits `TORN_DISCORD_ARMOURY_SYNC_POLL_SECONDS` (default 60 seconds) between cycles.
This is separate from `/ti_oc_alerts` and its inventory snapshots. Live sync
retries its last completed range after an error.

**Pagination Strategy:** Armoury backfill uses **timestamp-based pagination** (same as attacks), walking backward through the complete event log. Each batch's oldest timestamp becomes the boundary (`to` parameter) for the next request, ensuring complete coverage without gaps or duplicates. Backfill now walks until API history is exhausted (or until `--from` is reached) to reduce chances of missing older gaps.

**Rate limit + resume behavior (attacks and armoury):**
- Retry waits now use an escalating schedule suitable for deep pulls: **10s, 20s, 30s, 60s**.
- Torn daily read-limit responses (API code 14) are treated as rate limiting and pause safely.
- If retries are exhausted, backfill pauses cleanly, saves a checkpoint, and logs a resume command.
- On next run, if no `--to` is provided, sync automatically resumes from the saved checkpoint.
- Override schedule with `.env`: `TORN_RATE_LIMIT_RETRY_SCHEDULE=10,20,30,60`

### Armoury Event Types

The armoury system tracks five types of events:

| Event | Description |
|-------|-------------|
| `used` | Item consumed from faction armoury (e.g., xanax used during chain) |
| `filled` | Empty blood bag filled with blood |
| `deposited` | Items added to faction armoury |
| `loaned` | Items sent to a player (temporary loan) |
| `received` | Items received from a player |

`received` also includes equivalent return phrasing from armoury news (for example `returned ... to the faction armory` and `retrieved ... from <player>`), so outstanding-loan tracking closes correctly.

### Armoury Item Categories

Items are automatically categorized:

| Category | Examples |
|----------|----------|
| Medical | Morphine, Blood Bags, First Aid Kits, Aspirin |
| Drug | XTC, Ecstasy, Cocaine, Marijuana, Opium, LSD, PCP |
| Consumable | Bottle/Can/Bag/Box consumables (beer, candy, energy drinks, snack items) |
| Utility | Crime/tool items (Lockpicks, Crowbars, Keycards, ATM Key, Card Skimmer, cutters, detectors) |
| Temporary | HEG, Grenade, Flash Grenade, Smoke Grenade, Pepper Spray, Tear Gas |
| Booster | Faction boosters and buffs (e.g. Lawyer's Business Card, Feather Hotel Coupon) |
| Weapon | Faction weapons |
| Armor | Faction armor |

Category resolution order:
1. Explicit parser rules in `modules/armoury/parser.py` (highest priority)
2. Name-pattern heuristics (for grouped names like `Bottle of ...`, `Can of ...`, `Bag of ...`)
3. Torn API `torn/items` type fallback (used when category remains `Unknown`)

The API-type fallback maps common Torn types into local categories (for example: `Alcohol`, `Candy`, and `Energy Drink` -> `Consumable`; `Primary`/`Secondary`/`Melee` -> `Weapon`; `Defensive` -> `Armor`).

### Querying Armoury Data

Search the local armoury database with flexible filtering:

```bash
# Search by player (case-insensitive)
python main.py sync armoury --mode search --player "player_name" --limit 50

# Search by event type
python main.py sync armoury --mode search --event-type used --limit 100

# Search by item name
python main.py sync armoury --mode search --item xanax --limit 50

# Search by item category
python main.py sync armoury --mode search --category Medical --limit 100

# Combine filters (AND'd together)
python main.py sync armoury --mode search --player john --item xanax --limit 25
```

Search results show: date/time, event type, player, item, category, quantity, and unit price.

Price shown in armoury search uses effective pricing in this order:
1. manual override from `prices set`
2. market average from `prices update`
3. event fallback price (or 0 if none available)

If you still see `0`, that item currently has no market/manual price available for your API access level.

### Armoury Reports

Analyze armoury activity and costs with built-in reports:

```bash
# Medical items summary (xanax, morphine, blood bags)
python main.py report armoury medical_summary

# Specific item category breakdown
python main.py report armoury category Medical

# Player armoury usage
python main.py report armoury player_usage --player 12345

# Outstanding loaned items + rough return ETA
# (shows currently outstanding loans only, not historical closed loans)
python main.py report armoury loan_tracker --limit 25
python main.py report armoury loan_tracker --player Bjornshauge --limit 25

# Period analysis (e.g., during a war)
python main.py report armoury war_costs --war_id 43902
python main.py report armoury chain_costs --chain_id 65999465

# Include a 4-day Xanax stacking window before war/chain start
# and a 3-day temporary return window after end for temp reconciliation
python main.py report armoury war_costs --war_id 43902 --stacking-days 4 --temp-return-days 3
python main.py report armoury chain_costs --chain_id 65999465 --stacking-days 4 --temp-return-days 3
```

Temporary reconciliation uses both category and item-name matching (HEG/grenade/flash/smoke/pepper/tear/molotov/claymore mine) to include temp-like rows even if category labels drift.
If `Temporary` still shows `0`, that specific war/chain window (plus `--temp-return-days`) has no matching temporary activity in your local data.

### OC Crimes Item Audit and CPR

Sync OC 2.0 recruiting/planning slots and keep CPR baselines in SQLite.

```bash
# Pull latest active OC slots and CPR data
python main.py sync crimes --mode live

# Historical CPR backfill from completed crimes (paged)
python main.py sync crimes --mode backfill --pages 80

# Audit required items vs outstanding armoury holders
python main.py report crimes oc_item_audit

# CPR report using faction tables, with legacy rule fallbacks
python main.py report crimes oc_cpr

# Current faction members not in active recruiting/planning crimes
python main.py report crimes oc_outside --limit 200

# Active and recent OC delays caused by flyers
python main.py report crimes oc_delays --limit 25

# Keep delay timing accurate by polling crimes continuously
python main.py watch crimes --cooldown 60

# Optional local inspection using search mode
python main.py sync crimes --mode search --player ricky --limit 20

# Search player with historical positions included
python main.py sync crimes --mode search --player "OGtizzyT" --limit 50

# Sync faction revives
python main.py sync revives --mode live
python main.py sync revives --mode backfill

# Search synced revives
python main.py sync revives --mode search --reviver-name JeffBezas --limit 20
python main.py sync revives --mode search --target-id 430598 --limit 20
```

### OC Delay Tracking

TornIntel now tracks when a `Planning` OC is still blocked by an assigned member who is flying after the planning timer has already hit zero.

- A delay starts only when Torn reports a `Planning` crime whose `ready_at` time has passed and at least one assigned member is still `traveling` or `abroad`.
- The delay remains open across later `sync crimes --mode live` polls and accumulates duration in seconds.
- The delay resolves when the crime is no longer blocked, leaves the active OC set, or appears as completed in the latest crime payload.
- Delay duration is anchored to Torn's `ready_at` timestamp, not just the first poll that notices the blocker.
- Each delay start and resolve transition is stored in SQLite so you can report on active blockers and recent completed delays.

Recommended usage:

```bash
# One-shot snapshot
python main.py sync crimes --mode live
python main.py report crimes oc_delays --limit 25

# Continuous tracking for more accurate durations
python main.py watch crimes --cooldown 60
```

Discord alerts:

- Set `TORN_DISCORD_OC_DELAY_CHANNEL_ID` in `.env`, or run `/ti_oc_delay_channel #your-channel`.
- The Discord bot polls at `TORN_DISCORD_OC_DELAY_POLL_SECONDS` intervals and posts when an OC delay starts and when it resolves.

### Revives and Revive Requests

Revives are stored separately from revive requests.

- `revives` stores the raw faction revive log from Torn, including reviver details, target details, chance, result, hospital reason, and a full raw payload snapshot.
- `revive_requests` stores externally-triggered revive requests so they can later be matched to a completed revive and marked fulfilled.

Matching behavior:
- Requests are matched to the earliest successful revive for the same target, performed by a configured faction member, after the request timestamp and within the matching window.
- Matching prefers `target_id`; `target_name` is a fallback.
- Fulfilled requests record `fulfilled_revive_id`, `revived_timestamp`, `fulfilled_at`, `fulfilled_by_id`, and `fulfilled_by_name`.
- Near-duplicate external requests for the same target/source/timestamp window are deduplicated instead of creating multiple rows.

#### Faction revive contracts

Contracts are managed in Discord using `/ti_revive_contract`. All responses are private,
and the caller must have Manage Channels, Manage Server, or Administrator permission.

- `action:start`: provide `provider` (a configured faction tag), `target_faction_id`,
  `start_at` (a past/current Unix timestamp), `amount` (successful-revive goal),
  `success_price`, and `failure_price` (Torn dollars per attempt). Prices can be zero.
- `action:current`: list active contracts and their IDs.
- `action:report contract_id:<ID>`: show successes, failures, progress toward the goal,
  unknown results, and total amount due.
- `action:end contract_id:<ID>`: manually close the contract at the current timestamp.
- `action:estimate contract_id:<ID> target_id:<Torn ID>`: use the target's submitted
  key for the existing skill-100 rough estimate. The contract must be active and
  the target must currently belong to its receiving faction. No usable target key
  means **Unavailable**, not a faction-history-only percentage.

Only one contract may cover a receiving faction at any instant, even across different
providers. Start times are inclusive; end times are exclusive. The successful-revive
goal is **not a billing cap and does not automatically close a contract**. All logged
successes and failures by the contracted provider to the receiving faction during
the window are counted, regardless of whether they had a bot request. Unknown results
are shown but not billed. Reports are accounting estimates, not payment execution.

Starting a contract rewinds that provider's sync cursor so older contract-window
attempts are fetched. Allow background sync to finish before relying on the report;
late-arriving logs still count inside a closed contract's window.

Discord and userscript requests are automatically associated using the target's
faction and the original request time. Association does not guarantee coverage:
the completed revive's logged provider, receiving faction, and timestamp must match.
Covered fulfillment embeds, requester DMs, and userscript notifications explicitly
say **do not pay individually**. Unverified membership, ambiguous legacy contracts,
or attempts outside requested contract terms require administrator review instead.
Ordinary requests with no contract use the agreed regular revive fee.

Userscript requester DMs require that requester's `/add` link; the target's Discord
account is not used instead. Sent/blocked DM status persists across restarts, while
transient Discord/network failures are logged and retried. Old fulfilled requests
without captured request details do not trigger a historical DM blast on startup.
Update the userscript to version 0.4.20 or newer for contract-aware payment notices,
and restart both the bot and local listener after updating the backend.

Commands:

```bash
# Run the local listener that external tools/Tampermonkey can post to
python main.py revive_listener serve

# Add a revive request from an external timestamp source
python main.py revive_requests add --requested-at 1784336200 --target-id 430598 --requester "test-js"

# List pending or fulfilled requests
python main.py revive_requests list --status pending --limit 25
python main.py revive_requests list --status all --limit 25

# Re-run matching against already-synced revive history
python main.py revive_requests reconcile --status all --limit 25

# Remove revive requests from the database for testing/cleanup
# Default delete scope is pending only
python main.py revive_requests delete

# Remove only matching pending requests for one target
python main.py revive_requests delete --target-id 430598

# Remove all revive requests, including fulfilled ones, only when you intentionally want a full cleanup
python main.py revive_requests delete --status all
```

Delete behavior:
- `delete` removes rows from `revive_requests` directly.
- Without extra filters, it only deletes rows with `status=pending`.
- Add `--target-id`, `--target-name`, `--request-id`, `--requester-id`, or `--requester` to narrow the cleanup.
- Use `--status all` only when you want to purge both pending and fulfilled test rows.

If a target name begins with `-`, prefer `--target-id` or pass the name as `--target-name=-Plutonium-` so argparse does not read it as another flag.

### Local Tampermonkey Flow

You can run a local HTTP listener and have Tampermonkey post revive requests directly into your SQLite-backed workflow.
The userscript now does automatic endpoint discovery so end users do not need to manually configure an IP/port.

Listener endpoints:
- `GET http://127.0.0.1:8765/health`
- `POST http://127.0.0.1:8765/revive-request`

Start the listener locally:

```bash
python main.py revive_listener serve
python main.py revive_listener serve --host 127.0.0.1 --port 8765
python main.py revive_listener serve --poll-seconds 15
```

Use from another computer (LAN):

```bash
# On the machine running TornIntel, bind all interfaces
python main.py revive_listener serve --host 0.0.0.0 --port 8765
```

To keep this reachable from every computer, give the TornIntel machine a stable LAN IP:
- Best option: create a DHCP reservation in your router for the machine's MAC address.
- Alternative: set a manual static IPv4 address on the machine that stays inside your LAN subnet.
- Keep `scripts/tampermonkey/revive_request_endpoint.json` pointed at that stable IP, for example `http://10.0.0.52:8765`.

Windows quick check for the listener machine:
- Run `ipconfig` and confirm the IPv4 address is the same one used in `revive_request_endpoint.json`.
- Make sure the machine is not switching between Wi-Fi and Ethernet with different IPs.
- If the IP changes later, update the endpoint file and repush it.

Automatic endpoint discovery behavior:
- The script fetches `scripts/tampermonkey/revive_request_endpoint.json` from GitHub raw.
- If `base_urls` is present, it tries each URL in order and picks the first one that passes `/health`.
- If only `base_url` is present, it uses that single URL (legacy format).
- If not reachable, it falls back to `http://127.0.0.1:8765` and `http://localhost:8765`.

To publish one endpoint for everyone (no user setup):
- Update `scripts/tampermonkey/revive_request_endpoint.json` with one or more listener URLs.
- For mixed environments (outside + LAN), publish a public URL first, then your LAN URL as fallback.
- Example:

```json
{
  "base_urls": [
    "https://revive-listener.yourdomain.com",
    "http://10.0.0.52:8765"
  ],
  "base_url": "http://10.0.0.52:8765"
}
```

- Commit and push. Installed userscripts will auto-pick the new endpoint.

For users outside your LAN, a private LAN IP (like `10.x.x.x` or `192.168.x.x`) is never reachable directly.
Use one of these for the first `base_urls` entry:
- A public DNS name/IP with router port-forwarding (TCP 8765) to your listener machine.
- A tunnel URL (for example Cloudflare Tunnel or ngrok) that forwards to `http://127.0.0.1:8765`.

Optional admin override (not needed for normal users):
- Tampermonkey menu command: `TornIntel: Set/Clear Revive Listener Override URL`
- Tampermonkey menu command: `TornIntel: Toggle Revive Request Type` to switch between regular revive and contract requests.

If it still fails from another machine, verify:
- Both machines are on the same network/VPN and can ping each other.
- Windows Firewall allows inbound TCP `8765` on the TornIntel machine.
- You can open `http://<listener-ip>:8765/health` from the browser machine.

The included Tampermonkey starter script is in [scripts/tampermonkey/revive_request_local.user.js](scripts/tampermonkey/revive_request_local.user.js).

Behavior:
- The script checks `/health` first.
- If the listener is offline, it shows a clear error with the configured URL and a listener start command.
- If the listener is online, it posts the revive request JSON into `revive_requests`.
- The backend immediately attempts to match that request to an already-synced successful revive.
- While the listener is running, it also polls on a timer when pending requests exist: it runs a live revive sync and re-checks pending requests automatically.

This keeps the browser script simple while all matching and persistence stays local in TornIntel.

`oc_item_audit` sections:
- `REQUIRED ITEM LOAN HOLDERS`: cross-reference list of who currently holds required OC items (from outstanding armoury loans).
- `REQUIRED ITEM FACTION STOCK`: cross-reference of required item quantities currently in faction armoury (estimated from deposited/received/loaned/used history).
  Includes both estimated `in faction armoury` and currently `on loan` quantities for easier reconciliation.
  If a crime item was matched through a different armoury item ID, the line also shows an `alias match` annotation.
- `CORRECT HOLDER`: required item currently held by the assigned OC user.
- `FULFILLED VIA ARMOURY AVAILABILITY`: assigned slot requirement is already satisfied according to OC slot availability (`item_is_available=1`) even if that exact user-item loan pair is not present.
- `WRONG HOLDER`: required item held by a different user while needed elsewhere.
- `RETURNABLE`: loaned items not currently needed by active recruiting/planning OCs.
- `STOCK NEEDED`: item shortfalls after comparing required slots vs outstanding holders.
- `FUTURE UNASSIGNED DEMAND`: item demand from recruiting/planning slots that are not assigned yet.

`oc_item_audit` checks only active `recruiting` and `planning` crimes.
Item matching is category-agnostic and uses `item_id`, so requirements are matched even when storage categories differ (for example a crime-required item appearing under `Temporary` or `Medical` in armoury data).
When crime-required item IDs differ from armoury event IDs for the same item name, audit stock matching reconciles by item name alias to reduce false shortages.
For these mismatched-ID cases, deposited history is used as a fallback stock floor when net stock would otherwise show zero.

Item labels in audit output include both item name and item ID (`Item Name [1234]`) to make mismatches easier to inspect.
When available, item names are enriched from Torn's item catalogue (`torn/items`) so generic placeholders are reduced.

Roster handling:
- `sync crimes` refreshes `crime_members` from current faction roster every run.
- Members who leave faction are removed from this table on the next sync.
- `oc_outside` only checks current roster members, so ex-members are no longer flagged.
- `oc_outside` now prefers Torn's `members[].is_in_oc` roster flag (with DB fallback), which aligns more closely with in-game OC assignment panels.

CPR coloring in `oc_cpr`:
- Green `OK`: CPR >= minimum.
- Yellow `BORDERLINE`: CPR is 1-2 points below minimum.
- Red `LOW`: CPR is more than 2 points below minimum.

Crimes command output is colorized in terminal for faster scanning (`search`, `oc_item_audit`, `oc_outside`, `oc_cpr`, and `crime_rules show`).

### OC CRP Fit userscript

Install or update the [OC CRP Fit userscript](https://raw.githubusercontent.com/xDp64xG/Torn-Intel/developer/scripts/tampermonkey/Torn%20OC%20CRP%20Fit.user.js) (version 1.8.2).
Existing installations pointing to `main` must install this developer-branch URL once
to receive future developer updates.
On the faction crimes page, choose GTS or GTH in the always-visible table
selector; the choice is remembered. The tables load from the repository's raw
GitHub JSON files, and refresh hourly while the OC tab is open. A custom JSON URL
can also be set using the URL button or Tampermonkey menu (the URL's host must
be permitted by the userscript manager). New crimes and roles in the selected
JSON are picked up without a userscript update.
Roles with unknown weights remain eligible based on CPR, show an unknown weight,
and rank below known weights at the same eligibility, availability, and tier.
The last valid table for that source is shown immediately. If loading fails,
the panel reports the error and uses only that source's saved table, if any;
otherwise no roles are evaluated. The Tampermonkey **Refresh CRP table** menu
command retries immediately.
Card detection uses Torn's actual slot headers, so role words in crime
descriptions do not hide occupied/planning slots on desktop or mobile.
Slot outlines show eligibility. Each role shows your CPR versus the required
CPR, with a below, meets, or unknown status. It appears below the Weight value
when available, or in a small box below the role otherwise.

Run its regression checks with `node tests/unit/test_oc_crp_fit.js`.
For the DOM regression, serve `tests/unit/test_oc_crp_fit_dom.html` at
`/factions.php?step=your#/tab=crimes` and the userscript at its normal
`/scripts/tampermonkey/` path. Its page title reports PASS/FAIL after checking
the slot outlines and CPR requirements on desktop and mobile layouts.

### Crime Template Rules (Tier + Override Management)

Rules are stored in `data/oc_rules.json` and support both:
- Tier defaults for levels 1-10.
- Specific per-crime overrides, including per-position overrides.

Use CLI to manage rules without editing JSON directly:

```bash
# Show current template/rule state
python main.py crime_rules show

# Set tier default minimum CPR
python main.py crime_rules set_tier --tier 6 --min-cpr 72

# Set a crime-specific default minimum CPR
python main.py crime_rules set_crime --crime-name "Bidding War" --min-cpr 75

# Set a position override for a crime
python main.py crime_rules set_position --crime-name "Bidding War" --position "Bomber" --min-cpr 80

# Remove a crime override completely
python main.py crime_rules remove_crime --crime-name "Bidding War"
```

Rule priority used by `oc_cpr`:
1. Faction table role minimum (`data/oc_crp_table_gth.json` for GTH,
   `data/oc_crp_table.json` otherwise). An unknown role in a known crime uses
   that crime's highest table minimum in the CLI report.
2. Legacy crime + position override from `data/oc_rules.json`.
3. Legacy crime default override.
4. Legacy tier default (1-10).
5. Fallback `0`.

This makes it easy to add new crimes over time with command-only maintenance.

Discord CPR alerts use the same faction tables but flag unknown roles for officer
review instead of guessing. `/ti_oc_cpr_rule` overrides are separate, per-faction,
and apply only to those alerts.

### Managing Item Prices

Item prices are used to calculate costs in armoury reports. Prices can be fetched from the Torn API or set manually.

```bash
# Update prices from API (if your key has market permissions)
python main.py prices update

# Try per-item value-price update from v2 torn/{id}/items
python main.py prices update_all

# View prices by category
python main.py prices show --category Drug
python main.py prices show --category Medical --limit 25

# Show most-used items that still have no effective price
python main.py prices missing --limit 25
python main.py prices missing --event-type used --min-uses 10 --limit 50

# Export current manual overrides to CSV
python main.py prices export_manual
python main.py prices export_manual --output data/manual_price_overrides_backup.csv

# Set a custom price for a specific item
python main.py prices set --item_id 148 --price 1500    # Xanax at $1,500
python main.py prices set --item_id 149 --price 1800    # Morphine at $1,800
```

`prices update_all` iterates each known armoury item ID and reads `value.market_price` from `v2/torn/{id}/items`, then saves that into `item_prices.market_average`.

**Note:** The Torn API item/market endpoints require higher API key permissions (access level 4+). If you don't have permissions, both `prices update` and `prices update_all` will show a graceful warning. You can still manually set prices using `prices set` for any items your faction uses.

When market access is limited, use `prices missing` to find the highest-impact items to price manually first.

**Price lookup behavior in reports:**
1. If `prices set` was used for an item, that manual override price is used
2. Otherwise, if a market price exists, that is used
3. Otherwise, price defaults to $0.00

Example workflow:
```bash
# Try to update from API (may fail if key lacks permissions — that's OK)
python main.py prices update
python main.py prices update_all

# Export the manual overrides you've set (for backup/review)
python main.py prices export_manual

# Manually set prices for items your faction commonly uses
python main.py prices set --item_id 148 --price 1500    # Xanax
python main.py prices set --item_id 149 --price 1800    # Morphine
python main.py prices set --item_id 150 --price 500     # Vicodin
python main.py prices set --item_id 161 --price 100     # Empty Blood Bag

# Now when you run reports, they'll show real costs
python main.py report armoury category --category Drug
```

### Pricing Test Cases

Use these quick tests to verify pricing commands and search display behavior.

#### Test 1 - Bulk market update command exists and handles permissions

```bash
python main.py prices update_all
```

Expected:
- If permitted: shows a success line with updated count.
- If not permitted: shows a graceful warning indicating the endpoint is unavailable for your key.

#### Test 2 - Find highest-impact missing prices

```bash
python main.py prices missing --event-type used --min-uses 10 --limit 25
```

Expected:
- Lists high-usage items with zero effective price.
- Includes suggested `prices set` commands.

#### Test 3 - Set manual prices and re-check gaps

```bash
python main.py prices set --item_id 148 --price 1500
python main.py prices set --item_id 149 --price 1800
python main.py prices missing --event-type used --min-uses 10 --limit 25
```

Expected:
- Previously missing items move off the missing list once priced.

#### Test 4 - Export manual overrides

```bash
python main.py prices export_manual
python main.py prices export_manual --output data/manual_price_overrides_backup.csv
```

Expected:
- Shows exported row count and output file path.
- CSV contains headers and one row per manual override.

#### Test 5 - Verify armoury search shows non-zero effective price

```bash
python main.py sync armoury --mode search --event-type used --item xanax --limit 10
```

Expected:
- Price column shows non-zero values (for example, `$1,500.00` after setting Xanax manually).

### Calculating Item Costs in Reports

To get accurate cost calculations in armoury reports, you need to set item prices first. See [Managing Item Prices](#managing-item-prices) above.

```bash
# 1. Set prices for commonly used items
python main.py prices set --item_id 148 --price 1500    # Xanax
python main.py prices set --item_id 149 --price 1800    # Morphine
python main.py prices set --item_id 161 --price 100     # Empty Blood Bag

# 2. Run reports — costs will now be calculated
python main.py report armoury category --category Drug
python main.py report armoury category --category Medical
python main.py report armoury player_usage --player 12345

# Output now shows:
# - Item costs per event
# - Category breakdown with totals
# - Player usage with total cost by category and event type
# - Accurate cost tracking for budget planning
```

### Tracking Costs by War/Chain

To analyze armoury spending during a specific war or chain:

```bash
# 1. Get war timestamps
# SELECT war_start, war_end FROM rankedwars WHERE war_id = 43902

# 2. Sync armoury activity during that period
python main.py sync armoury --mode backfill --from 1781956800 --to 1781969561

# 3. Set prices for items used during the war
python main.py prices set --item_id 148 --price 1500    # Xanax
python main.py prices set --item_id 149 --price 1800    # Morphine

# 4. Generate reports — costs will be calculated automatically
python main.py report armoury category --category Drug
python main.py report armoury medical_summary
python main.py report armoury loan_tracker --limit 25

# Output shows:
# - Items used with quantities and costs
# - Breakdown by category (Medical, Drug, Utility, etc.)
# - Total spend during the period
# - Per-item costs for detailed billing
```

### Armoury Database Tables

#### armoury_news
Every armoury event:
- **event_id** (INTEGER, PRIMARY KEY) — Unique event identifier
- **timestamp** — When the event occurred
- **player_id, player_name** — Faction member
- **event_type** — used, filled, deposited, loaned, received
- **item_id, item_name** — Item details
- **item_category** — Medical, Drug, Utility, Temporary, etc.
- **quantity** — How many units
- **item_price** — Unit price at time of event
- **description** — Parsed event text

#### item_prices
Item pricing reference for cost calculations in reports:
- **item_id** (INTEGER, PRIMARY KEY) — Torn item ID (see Item ID Reference Guide)
- **item_name** — Display name from armoury events
- **item_category** — Category for grouping (Medical, Drug, Utility, Temporary, etc.)
- **market_average** — Current market price from API (if available)
- **manual_override** — Custom price set via `prices set` command
- **last_updated** — When price was last updated
- **market_source** — Source of price (torn_v2_api, manual, unknown)

**How prices are used in reports:**
- If `manual_override` is set, that price is used (highest priority)
- Otherwise, if `market_average` exists, that is used
- Otherwise, price defaults to $0.00

**Populate prices:**
```bash
# Attempt to fetch from API (requires API key permissions)
python main.py prices update

# Or manually set prices for items your faction uses
python main.py prices set --item_id 148 --price 1500
python main.py prices set --item_id 149 --price 1800

# View current prices
python main.py prices show
python main.py prices show --category Drug
```

---

## Item ID Reference Guide

Item IDs are used when setting custom prices. This reference lists the most commonly used items tracked by the armoury system.

### Drugs (Category: Drug)

| Item ID | Item Name | Notes |
|---------|-----------|-------|
| 148 | Xanax | Prescription painkiller, used frequently in wars |
| 150 | Vicodin | Prescription painkiller, less common than xanax |
| 151 | Tramadol | Opioid, alternative to morphine |
| 153 | XTC | Party drug |
| 154 | Ecstasy | Party drug |
| 155 | Ketamine | Dissociative drug |
| 156 | Cocaine | Stimulant drug |
| 157 | Marijuana | Cannabis |
| 158 | Opium | Narcotic |
| 159 | LSD | Hallucinogen |
| 160 | PCP | Dissociative drug |

### Medical Items (Category: Medical)

| Item ID | Item Name | Notes |
|---------|-----------|-------|
| 149 | Morphine | Opioid now classified under Medical |
| 161 | Empty Blood Bag | Baseline blood bag, needs filling |
| 162 | Blood Bag : Irradiated | Special blood bag variant |
| 163 | Blood Bag : B+ | Rare positive B type |
| 164 | Blood Bag : B- | Rare negative B type |
| 165 | Blood Bag : O+ | Most common positive |
| 166 | Blood Bag : O- | Most common negative |
| 167 | Blood Bag : A+ | Common positive variant |
| 168 | Blood Bag : A- | Common negative variant |
| 169 | Blood Bag : AB+ | Rare positive variant |
| 170 | Blood Bag : AB- | Rare negative variant |
| — | Small First Aid Kit | Medical supply, no custom price yet |
| — | First Aid Kit | Medical supply, no custom price yet |
| — | Large First Aid Kit | Medical supply, no custom price yet |
| — | Aspirin | Medical supply |
| — | Paracetamol | Medical supply |

### Utilities (Category: Utility - Crime/Tools)

| Item ID | Item Name | Notes |
|---------|-----------|-------|
| 2 | Lockpick | Lock picking tool |
| 3 | Crowbar | Prying tool |
| 1379 | ATM Key | Utility access item |
| 1125 | Card Skimmer | Utility crime tool |

### Consumables (Category: Consumable)

| Item ID | Item Name | Notes |
|---------|-----------|-------|
| 180 | Bottle of Beer | All `Bottle of ...` items map to Consumable |
| 987 | Can of Crocozade | All `Can of ...` items map to Consumable |
| 310 | Lollipop | Candy item mapped to Consumable |
| 37 | Bag of Bon Bons | Candy item mapped to Consumable |
| 35 | Box of Chocolate Bars | Candy item mapped to Consumable |

### Weapons (Category: Weapon)

| Item ID | Item Name | Notes |
|---------|-----------|-------|
| 233 | BT MP9 | SMG weapon now mapped from unknown list |
| 10 | Chainsaw | Melee weapon now mapped from unknown list |
| 7 | Dagger | Melee weapon now mapped from unknown list |
| 401 | Lead Pipe | Melee weapon now mapped from unknown list |

### Temporary (Category: Temporary)

| Item ID | Item Name | Notes |
|---------|-----------|-------|
| 242 | HEG | Explosive temporary item |
| 220 | Grenade | Explosive temporary item |
| 222 | Flash Grenade | Flash temporary item |
| 226 | Smoke Grenade | Smoke temporary item |
| 392 | Pepper Spray | Temporary combat item |
| 256 | Tear Gas | Temporary gas item |
| 1042 | Concussion Grenade | Temporary explosive |

Additional temporarys mapped in parser include Molotov Cocktail (742) and Claymore Mine (229).

### Other Common Items

Other items may be deposited or used in the armoury. If an item's ID is not in the mapping above, it will default to ID 0 and category "Unknown" until added to the system. You can still set prices manually:

```bash
# To find an item's ID, search the database:
# SELECT DISTINCT item_id, item_name FROM armoury_news 
#   WHERE item_name LIKE '%Lollipop%' LIMIT 1

# Then set its price
python main.py prices set --item_id <id> --price <amount>
```

### Finding Unmapped Item IDs

If an item appears in armoury reports but has ID 0, you can find its real ID:

```bash
# Query the database for items with ID 0
SELECT DISTINCT item_name, COUNT(*) as usage_count 
FROM armoury_news 
WHERE item_id = 0 
GROUP BY item_name 
ORDER BY usage_count DESC;

# For common items, you can add them to the parser's ITEM_ID_MAPPING
# File: modules/armoury/parser.py
# Then run the backfill script to update existing records:
python scripts/backfill_item_ids.py

# Optional: generate parser mapping suggestions automatically
# from current Unknown/missing-ID rows using Torn item metadata
python scripts/suggest_unknown_item_mappings.py
```

---

## Typical Workflow

```bash
# 1. One-time: import all history (~10 months, ~5-10 minutes)
python main.py sync chains --mode backfill
python main.py sync attacks --mode backfill
python main.py sync rankedwars --mode backfill
python main.py sync armoury --mode backfill

# 2. Set item prices for cost calculations
python main.py prices set --item_id 148 --price 1500    # Xanax
python main.py prices set --item_id 149 --price 1800    # Morphine
python main.py prices set --item_id 150 --price 500     # Vicodin
python main.py prices set --item_id 161 --price 100     # Empty Blood Bag

# 3. For ranked war analysis: get war details and find chains that occurred during it
python main.py sync rankedwars --mode backfill  # Already synced, but use this to refresh
# Query: SELECT war_id, war_start, war_end FROM rankedwars WHERE war_id = 43902
# Then backtrack chains from that period:
python main.py sync chains --mode backfill --from 1781956800 --to 1781969561

# 4. For chain analysis: find a specific chain
#    Query: SELECT chain_id, chain_number, timestamp_start, timestamp_end
#           FROM chains WHERE chain_number = 5000 ORDER BY timestamp_start DESC

# 5. Sync attacks for that chain's time window
python main.py sync attacks --mode backfill --from 1783679454 --to 1783817462

# 6. Run reports
python main.py report attacks chain_leaderboard --chain_id 65999465
python main.py report attacks chain_stats --chain_id 65999465
python main.py report attacks chain_hit --chain_id 65999465 --hit_number 4000

# 7. For ranked war analysis, run reports and payouts
python main.py report rankedwars war_stats --war_id 43153
python main.py report rankedwars war_leaderboard --war_id 43153
python main.py report rankedwars war_player --war_id 43153 --player Ruztytitan
python main.py payout rankedwars --war_id 43153 --total_payout 50000

# 8. Analyze armoury usage (now with cost tracking)
python main.py report armoury category --category Drug
python main.py report armoury category --category Medical
python main.py report armoury player_usage --player 12345
python main.py report armoury medical_summary

# 9. Keep data current going forward
python main.py watch attacks --cooldown 10
python main.py watch chains
python main.py watch armoury
```
