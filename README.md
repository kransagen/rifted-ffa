# RIFTED FFA Bot

Discord bot for the **RIFTED FFA** Minecraft server. It replaces the account linker, ticket bot, report system, status bot, staff chat relay, polls and giveaway announcements in one Python project.

> This repository contains **only the Discord bot**. The Paper plugin is a separate project and is not included in the source tree, but the matching prebuilt jar is attached to the [latest release](https://github.com/kransagen/rifted-ffa/releases/latest).

## Features

- 🔗 **Account linking** – Minecraft account verification with a short in-game code, online-mode and offline-mode servers
- 🛡️ **LuckPerms role sync** – Discord roles are applied to LuckPerms groups over RCON; mappings can be managed with `/rolesync add`, `/rolesync remove` and `/rolesync list`
- 🚨 **Reports** – guided report flow, statuses, archive and a private staff/reporter channel
- 🎫 **Tickets** – seven categories, each with an optional dedicated Discord category, per-category instructions, staff application questions, private channels, claim, add member, plain-text `.txt` transcript, transcript DM and a 1–5 star rating
- 🔨 **Bans & mutes** – `/ban`, `/mute`, `/unban`, `/unmute` and `/punishments`; bans get a Discord role and a custom in-game ban screen, mutes only block Minecraft chat
- 📋 **Punishment audit** – every ban, mute, voice mute, freeze and their lifts or expiry are stored in `punishment_audit_log` and can be reviewed with `/audit`
- ⚔️ **Player stats** – kills, deaths, K/D and leaderboards from `/stats` and `/top` on Discord and in game
- 🏆 **Weekly stats and rewards** – all-time stats stay, weekly kills/playtime reset every Monday at 00:00 UTC, top players receive configurable RCON rewards
- 📈 **Auto-updating leaderboard** – one Discord message in a configured channel, edited automatically with the weekly kills and playtime top 10
- 🔔 **Link reminder** – a periodic Discord reminder that linking a Minecraft account gives an in-game reward
- ❄️ **Freeze** – `/freeze` keeps a suspected cheater in place during a screenshare; `/unfreeze` releases them
- 📡 **Server stats** – `/status`, live player-count voice channels, presence, MOTD and ping
- 🛡️ **Staff chat bridge** – Discord staff channel ↔ in-game staff chat
- 📊 **Polls** – create polls on Discord or from the game, vote with buttons, live results and history
- 🎉 **Giveaway results** – the plugin sends finalists and the winner to Discord
- 📜 **Command overview** – the plugin lists every command a player may use via `/commands`
- 🛡️ **A-team command reference** – one auto-updating Discord message with every Minecraft and Discord command staff can use; it refreshes on startup, periodically, and whenever the Paper plugin publishes a changed command catalog
- 🔌 **Plugin API** – authenticated HTTP bridge for the Paper plugin

## Requirements

- Python **3.11+** (tested on Python 3.14)
- Discord application with a bot token
- Supabase project (the bot can create its own tables)
- RCON enabled if you want LuckPerms sync and the in-game staff chat relay

## Setup

```bash
git clone https://github.com/kransagen/rifted-ffa.git
cd rifted-ffa
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
```

Fill in `.env`, then start the bot:

```bash
.venv/bin/python run.py
```

On the first start the slash commands are registered. With `DISCORD_GUILD_ID` set they appear instantly; otherwise Discord may take a while to propagate global commands.

### Database

The bot configures its own Supabase schema. Add the **direct Postgres connection string** from *Project Settings → Database* to `.env`:

```dotenv
SUPABASE_DB_URL=postgresql://postgres:PASSWORD@db.xxxx.supabase.co:5432/postgres
```

On every startup the bot connects to Postgres and creates or upgrades all tables (`discord_links`, `link_codes`, `reports`, `tickets`, `ticket_ratings`, `polls`, `poll_votes`, `punishments`, `punishment_audit_log`, `player_stats`, `player_stats_weekly`, `player_playtime`, `bot_state`, `weekly_periods`, `weekly_rewards`, `role_sync_log`). The bundled schema is idempotent, so restarting the bot is safe. URL-encode special characters in the password and use the direct connection on port `5432`, not the transaction pooler.

You can also run the setup without starting the bot:

```bash
.venv/bin/python run.py --setup-db
```

If `SUPABASE_DB_URL` is not set, automatic setup is skipped and the bot expects the tables to exist already. In that case run [`rifted/sql/schema.sql`](rifted/sql/schema.sql) once in the Supabase SQL editor.

### Offline-mode servers

If `server.properties` contains `online-mode=false`, set:

```dotenv
MC_ONLINE_MODE=false
```

The bot then skips the Mojang lookup and derives the same offline UUID as the server (`OfflinePlayer:<name>`). Linking works for players without a premium account. Existing links from an online-mode setup must be re-created after switching, because the UUID changes. If you run a proxy with UUID forwarding, keep `MC_ONLINE_MODE=true`. When Geyser/Floodgate, AuthMe or a proxy rewrites UUIDs, the bot trusts the UUID reported by the server once the in-game name matches.

### Required Discord intents

In the Discord Developer Portal enable:

- ✅ **Server Members Intent**
- ✅ **Message Content Intent** (ticket transcripts and staff chat)

### Bot permissions

The bot needs at least:

`Manage Channels`, `Manage Roles`, `View Channels`, `Send Messages`, `Embed Links`, `Attach Files`, `Read Message History`, `Add Reactions`, `Manage Messages`

The bot role must be above `LINKED_ROLE_ID` in the role hierarchy.

### Environment

The full list is in [`.env.example`](.env.example). The most important values:

```dotenv
DISCORD_TOKEN=...
DISCORD_CLIENT_ID=...
DISCORD_GUILD_ID=...

MC_HOST=play.yourserver.com
MC_PORT=25565
MC_ONLINE_MODE=true

SUPABASE_URL=https://xxxx.supabase.co
SUPABASE_SERVICE_KEY=...
SUPABASE_DB_URL=postgresql://postgres:PASSWORD@db.xxxx.supabase.co:5432/postgres

RCON_ENABLED=true
RCON_HOST=127.0.0.1
RCON_PORT=25575
RCON_PASSWORD=...

STAFF_ROLE_ID=...
LINKED_ROLE_ID=...
BAN_ROLE_ID=...
REPORTS_CHANNEL_ID=...
# Optional: every punishment audit entry is also posted here.
AUDIT_LOG_CHANNEL_ID=
TICKET_CATEGORY_ID=...
TICKET_CATEGORY_IDS=...
TICKET_TRANSCRIPTS_CHANNEL_ID=...
STAFF_CHAT_CHANNEL_ID=...
POLLS_CHANNEL_ID=...
GIVEAWAY_CHANNEL_ID=...

DEFAULT_MUTE_SECONDS=3600
DEFAULT_BAN_SECONDS=0
PUNISHMENT_CHECK_SECONDS=60

# Auto-updating weekly leaderboard (one message edited in place).
LEADERBOARD_CHANNEL_ID=
LEADERBOARD_UPDATE_SECONDS=600
# Auto-updating reference of every Minecraft and Discord command the A-team can
# use. You can also set it in Discord with /staffcommands setup #channel.
STAFF_COMMANDS_CHANNEL_ID=
STAFF_COMMANDS_REFRESH_SECONDS=900
# Weekly winner announcement. Falls back to LEADERBOARD_CHANNEL_ID.
WEEKLY_REWARD_CHANNEL_ID=
# RCON commands per category and rank. Placeholders: %player%, %uuid%,
# %value%, %rank%, %category%, %week%, %hours%, %minutes%.
WEEKLY_REWARD_KILLS_1=give %player% diamond 16
WEEKLY_REWARD_KILLS_2=give %player% diamond 8
WEEKLY_REWARD_KILLS_3=give %player% diamond 4
WEEKLY_REWARD_PLAYTIME_1=give %player% diamond 16
WEEKLY_REWARD_PLAYTIME_2=give %player% diamond 8
WEEKLY_REWARD_PLAYTIME_3=give %player% diamond 4

API_HOST=127.0.0.1
API_PORT=8080
API_KEY=a-long-random-secret
```

`SUPABASE_SERVICE_KEY` is server-side only. Never put it in a client, plugin or public repository. `SUPABASE_DB_URL` contains the database password, so keep it in `.env` only as well.

> The bot creates the RIFTED FFA Supabase tables automatically when `SUPABASE_DB_URL` is set. The schema lives in [`rifted/sql/schema.sql`](rifted/sql/schema.sql) and is applied on every startup.

### Role → LuckPerms mappings

Staff can manage mappings directly in Discord:

- `/rolesync add <role> <group>` – map a Discord role to a LuckPerms group. The mapping is stored in Supabase and applied immediately to linked members who have the role.
- `/rolesync remove <role> [group]` – remove a mapping (or a single group). The bot removes the group from members who no longer get it from another mapping.
- `/rolesync list` – show all mappings and whether they come from `.env` or Discord.

Mappings from `.env` (`MOD_ROLE_IDS`, `ROLE_MAPPINGS`) are still supported and are merged with the Discord-managed ones.

## Commands

| Command | Who | Description |
|---|---|---|
| `/link` | everyone | Start Minecraft account linking |
| `/unlink` | everyone | Remove the link |
| `/account [user]` | everyone / staff | Show link information |
| `/status` | everyone | Minecraft server status |
| `/report [player]` | everyone | Create a report |
| `/reports panel` | staff | Post the report panel |
| `/reports list` | staff | Open reports |
| `/reports archive` | staff | Archived reports |
| `/reports view <number\|ID>` | staff | Report detail |
| `/reports status <number\|ID> <status>` | staff | Change report status |
| `/reports close <number\|ID> <result>` | staff | Resolve a report |
| `/reports chat <number\|ID>` | staff | Open a private chat with the reporter |
| `/reports endchat <number\|ID>` | staff | Close the private chat |
| `/reports stats` | staff | Report statistics |
| `/ticket panel` | staff | Post the ticket panel |
| `/ticket close` | staff / owner | Close a ticket |
| `/ticket add` | staff | Add a member to a ticket |
| `/ticket info` | ticket members | Ticket information |
| `/ban <player> [duration] [reason]` | staff | Ban a player on the Minecraft server |
| `/mute <player> [duration] [reason]` | staff | Mute a player on the Minecraft server |
| `/unban <player>` | staff | Lift an active ban |
| `/unmute <player>` | staff | Lift an active mute |
| `/punishments [player]` | staff | Active punishments or a player's history |
| `/audit [player] [action] [type]` | staff | Punishment audit log from Discord and Minecraft |
| `/stats [player]` | everyone | Kills, deaths, playtime and K/D (all-time + this week) |
| `/top [kills\|deaths\|kd\|playtime] [week\|all]` | everyone | Weekly or all-time player leaderboard |
| `/poll create <question> [duration] [live]` | staff | Create a yes/no poll |
| `/poll status` | everyone | Show the running poll |
| `/poll stop` | staff | End the poll and post results |
| `/poll cancel` | staff | Cancel the poll |
| `/poll history` | staff | Last polls |
| `/rolesync member` | staff | Re-sync one member |
| `/rolesync all` | staff | Re-sync all linked members |
| `/rolesync add <role> <group>` | staff | Map a Discord role to a LuckPerms group |
| `/rolesync remove <role> [group]` | staff | Remove a role mapping or one group |
| `/rolesync list` | staff | List all role mappings |
| `/linkinfo` | staff | Link diagnostics |
| `/rifted` | staff | Bot diagnostics |
| `/staffcommands setup <channel>` | staff | Set the auto-updating A-team command reference channel |
| `/staffcommands refresh` | staff | Force an immediate command reference update |
| `/staffcommands status` | staff | Show the channel, message count and last refresh |
| `/staffcommands clear` | staff | Remove the reference and delete its messages |

### A-team command reference

One channel holds every Minecraft and Discord command the A-team can use. The bot keeps it up to date by itself:

- Discord commands are read straight from `bot.tree`, so a bot update changes the reference automatically.
- Minecraft commands are published by the `RiftedFFA` Paper plugin to `POST /api/plugin/commands`. The plugin sends the live Bukkit command map and the version of every loaded plugin.
- The plugin publishes the catalog on startup, every `command-catalog.publish-seconds` (300 by default) and after another plugin is enabled or disabled.
- The bot edits the message on startup, every `STAFF_COMMANDS_REFRESH_SECONDS` and immediately after it receives a new catalog.
- If no live catalog has arrived yet, the bot uses a bundled fallback list with the core staff commands.

## Paper plugin

Download the matching `RiftedFFA-1.0.0.jar` from the [latest release](https://github.com/kransagen/rifted-ffa/releases/latest), put it in `plugins/` and set `api.url` plus `api.key` in `plugins/RiftedFFA/config.yml` to match the bot. The jar ships with a default `config.yml`; when upgrading an existing server, merge the `messages.*` and `playtime.*` keys into the current file instead of replacing it, so the server-specific settings stay intact. In game the plugin adds `/stats`, `/top`, `/playtime` and `/linkreward set|clear|info|reset`.

## Plugin API

The bot exposes an authenticated HTTP API on `API_PORT`. Every `/api/plugin/*` request must include the `X-API-Key` header.

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Health check without auth |
| `POST` | `/api/plugin/link` | Confirm account linking |
| `GET` | `/api/plugin/link/{uuid}` | Check whether a UUID is linked |
| `GET` | `/api/plugin/reports/open/{uuid}` | Check for an open report |
| `POST` | `/api/plugin/reports` | Create a report from the game |
| `POST` | `/api/plugin/staffchat` | Send a staff chat message to Discord |
| `POST` | `/api/plugin/giveaway` | Post a giveaway result |
| `GET` | `/api/plugin/polls/active` | Read the active poll |
| `GET` | `/api/plugin/polls/{id}` | Read a poll |
| `GET` | `/api/plugin/polls/history` | Read poll history |
| `POST` | `/api/plugin/polls` | Create a poll |
| `POST` | `/api/plugin/polls/{id}/vote` | Cast or change a vote |
| `POST` | `/api/plugin/polls/{id}/stop` | End a poll |
| `POST` | `/api/plugin/polls/{id}/cancel` | Cancel a poll |
| `GET` | `/api/plugin/punishments/active` | Active mutes and bans |
| `POST` | `/api/plugin/punishments` | Create a ban or mute from the game |
| `POST` | `/api/plugin/punishments/lift` | Lift a ban or mute |
| `POST` | `/api/plugin/stats` | Record a kill and a death from the game |
| `GET` | `/api/plugin/stats?uuid=...` | Read one player's all-time, weekly and playtime statistics |
| `GET` | `/api/plugin/stats/top?sort=kills&period=week&limit=10` | Read the leaderboard (`kills`, `deaths`, `kd`, `playtime`; `period=week\|all`) |
| `POST` | `/api/plugin/playtime` | Report a player's total playtime for the weekly leaderboard |
| `POST` | `/api/plugin/audit` | Store a Minecraft punishment audit entry |
| `POST` | `/api/plugin/commands` | Publish the live Bukkit command catalog and plugin versions |

## Player stats and audit log

The plugin listens for `PlayerDeathEvent`. A player kill adds one kill to the killer and one death to the victim; environment deaths only add a death. All-time counters live in `player_stats`; the same event also updates the current ISO week in `player_stats_weekly`, so the weekly reset never deletes all-time stats. K/D is a generated database column.

The plugin reports the vanilla `PLAY_ONE_MINUTE` statistic on join, on quit and every `playtime.report-seconds` seconds. The bot stores the last total in `player_playtime` and adds only the difference to the current week, so a restart cannot lose or duplicate playtime.

`/stats [player]` shows all-time and weekly kills, deaths, K/D and playtime. `/top [kills|deaths|kd|playtime] [week|all]` shows the top 10; the default is the current week. Without a player argument, `/stats` uses the caller's linked account.

Every Monday at 00:00 UTC the bot finalises the previous week, queues the configured `WEEKLY_REWARD_*` RCON commands and posts a short summary. Rewards for offline winners stay in `weekly_rewards` and are delivered automatically when the player next joins.

Set `LEADERBOARD_CHANNEL_ID` to keep one Discord message updated with the weekly kills and playtime top 10. The message id is stored in `bot_state`, so the bot edits the same message after a restart.

The link reminder runs in Minecraft chat. The plugin broadcasts it periodically according to `link-reminder.enabled` and `link-reminder.seconds` in `config.yml` (default every 900 seconds, minimum 60 seconds). The text lives in `messages.link-reminder`. The bot does not post a periodic link reminder on Discord.

Every punishment change is appended to `punishment_audit_log` with the action (`create`, `lift`, `expire`), type, target, reason, duration, actor and source. Discord bans and mutes are written by the bot; voice mutes, freezes and common in-game punishment commands are sent by the plugin. Set `AUDIT_LOG_CHANNEL_ID` to mirror each entry into a Discord channel.

## Development

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q
.venv/bin/ruff check --select F,E,W,I,B,UP rifted tests run.py
```

## Security

- `SUPABASE_SERVICE_KEY` belongs only in the bot environment.
- `API_KEY` must be a long random value (`openssl rand -hex 32`).
- The API binds to `127.0.0.1` by default, so the plugin must run on the same machine. Only set `API_HOST=0.0.0.0` when the plugin runs elsewhere, and then protect the port with a firewall or a reverse proxy with TLS. Invalid API keys are rate limited per IP.
- Supabase RLS is enabled and has no public policies.
