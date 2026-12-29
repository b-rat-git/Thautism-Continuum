# Thautism-Continuum
Building a bot that does all the things

## What it does
**Onboarding.** New members get the Unverified and Level 0 roles. Pressing **Verify** gives the verified role, removes Unverified and shows a private welcome.

**Level roles.** Each new level replaces the one below. Nobody is ever moved down, and level-ups are silent.

| Level | How it is earned |
|---|---|
| 2 | 60 voice minutes, or an intro post and then 30 more messages |
| 5 | 14+ days in the server, and 25 voice hours or 100 messages |
| 10 | 50 voice hours |

Voice time counts only with at least one other person in the channel, never in the AFK channel. Only people who join while the bot is set up are tracked. Time and messages while the bot is off are not counted, and people who join then are not tracked.

**Community tools.** Everything here is off until staff turn it on.

| Tool | Commands | What it does |
|---|---|---|
| Camera policy | `/camera on`, `off`, `channel`, `exempt`, `timing` | Waits 2 minutes, warns, waits 3 more, then disconnects. Nobody is removed if the camera check or the warning fails |
| Server log | `/serverlog channel`, `off`, `ignore`, `toggle` | Posts message, member, voice, moderation and server events |
| Sync guard | `/syncguard on`, `off`, `exempt` | Re-syncs channels that drift from their category. Channels that were not synced when you turned it on are left alone |
| Stickies | `/sticky set`, `remove` | Keeps one message at the bottom of a channel |
| Voice locks | `/vc allow`, `lock`, `join`, `unlock` | Members can password-lock voice channels that staff have allowed |
| Timed roles | `/temprole give`, `end`, `panel`, `voice` | Roles that expire, role buttons, and roles held only while in voice |
| Jail and cage | `/jail setup`, `add`, `release`, `/cage` | Holds members in one channel and gives their roles back afterwards |
| Channel list | `/channels list`, `export` | Lists only the channels the person asking can see |

Commands also work as text: `!camera on` or `@YourBot camera on`. `/setup`, `/feedback` and `/vc` are slash only (`/vc` so passwords stay private). To see current settings, use `status` for camera, serverlog and syncguard (`/camera status`), and `list` for sticky, temprole, jail and channels (`/sticky list`).

Good to know:
- To make a guarded channel private, run `/syncguard exempt` on it first, or the guard undoes the change.
- Camera timers start over when the bot restarts.
- Administrators can't be jailed. Roles managed by Discord or another bot, such as Booster, can't be removed, so check that they don't open channels a jailed member shouldn't see.
- The server log can show deleted text only for messages sent while the bot was running.

## Layout
Built on [Python-Discord-Bot-Template](https://github.com/kkrypt0nn/Python-Discord-Bot-Template) by Krypton (Apache 2.0, see `LICENSE.md`).

- `bot.py` starts the bot, with logging and error handling.
- `cogs/` holds the features: onboarding, levels, general, fun, moderation, owner, catalog, embeds and an empty template to copy.
- `core/` is the engine: the command catalog loader, the dispatcher that maps commands to handlers, and the embed script renderer.
- `cogs/` holds the features: onboarding, levels, the community tools, general, fun, moderation, owner and an empty template to copy.
- `helpers.py` holds small functions the community tools share.
- `database/` stores settings, activity and warnings.
- `data/catalog.json` is the command body: every planned command with its category, description, required permissions, and whether it is implemented yet.

Moderation commands also need the matching permissions (kick, ban, manage messages and so on) on the bot's role.

## Command catalog
The catalog in `data/catalog.json` is the source of truth for the command tree. `/catalog` lists every category with a built/planned count, and `/catalog moderation` lists that category's commands. ✅ means a handler exists; ⬜ means it is planned.

To implement a catalog command, write a handler and tag it with its path:

```python
from core import dispatcher

@dispatcher.handles("ban")
@dispatcher.requires("ban")   # permission check straight from the catalog
async def ban(context, member, reason=None): ...
```

Handlers whose path is not in the catalog are rejected at import, and permissions always come from the catalog entry, so they never drift from the plan.

## Embed scripts
`/embed send` posts a message built from a script:

```
/embed send {embed} {title: Welcome to {guild.name}} {color: #5F828D} {field: Joined && {user.joined_at} && inline} {footer: {guild.name}} {timestamp}
```

- Nodes are `{name: value}`; `&&` splits a node into parts; `\n` is a line break on one line.
- Placeholders such as `{user.mention}` and `{guild.count}` fill in from the context.
- `{content: text}` sets message text; `{button: ...}` adds buttons; `--delete_after <seconds>` deletes the message later.
- Up to 10 embeds per message; invalid image URLs are ignored.

## Run it on a Mac
1. At https://discord.com/developers/applications create an application. On **Bot**, copy the token and turn on **Server Members Intent** and **Message Content Intent**. To skip the second one, set `MESSAGE_CONTENT=0` in `.env`; `!` commands stop working and logs lose message text.
2. Invite it with this link, using your Application ID:
   `https://discord.com/oauth2/authorize?client_id=APPLICATION_ID&scope=bot+applications.commands&permissions=2251800102169744`
3. In Terminal, inside this folder, run `./run.sh`. The first run creates a `.env` file and stops.
4. Run `open -e .env`, paste the token after `DISCORD_TOKEN=`, save, then run `./run.sh` again.

Python 3.14 is used in Docker and CI; 3.10 or newer runs the code. The bot is online only while this window is running and the Mac is awake.

## Set it up in your server
1. Drag the bot's role above every role it manages.
2. `/setup roles`, then `/setup intros`, then `/setup panel`. `/setup status` lists anything still missing.
3. Lock channels with Discord permissions: hide them from @everyone and allow them for the verified role. Level and Unverified roles should not grant channel access.

4. Turn on the community tools you want, one at a time: `/serverlog channel` first so you can see what happens, then the others. Run `/jail setup` before `/jail add` or `/cage`.

If the bot was invited before the community tools were added, open the invite link again to give it the new permissions.

Do not run this alongside another bot that does the same job, such as an SCNX level, welcome, sticky, log or temporary-role module.

## Lovense toys (optional)
The forward-commands cog can control members' Lovense toys through the Lovense Standard API. Without a developer token it stays roleplay-only. Toy commands to another member always need that member to press Accept.

| Command | What it does |
|---|---|
| `/lovensepair` | Shows a private QR code to scan in Lovense Remote |
| `/lovensestatus` | Says whether your toy is paired |
| `/lovense` | Opens the pattern and intensity menus; add a member to ask them first |

Lovense only issues QR codes if your developer dashboard has a Callback URL, and that URL must be public HTTPS. Your Mac is not reachable from the internet, so use a tunnel.

### Option A: ngrok (free, fixed address)
1. Make a free account at ngrok.com, then run `brew install ngrok`.
2. Run `ngrok config add-authtoken YOUR_AUTHTOKEN` (token from the ngrok dashboard).
3. In the ngrok dashboard open Gateway > Domains and copy your dev domain, which looks like `abc123xyz.ngrok-free.dev`. It stays the same after restarts.
4. In `.env` set `LOVENSE_DEV_TOKEN`, `LOVENSE_SALT` (a long random string), `LOVENSE_CALLBACK_PORT=8080` and `LOVENSE_PUBLIC_URL=https://YOUR_DEV_DOMAIN`.
5. Start the bot with `./run.sh`, then in a second Terminal window run `ngrok http 8080`.
6. In the Lovense developer dashboard set the Callback URL to `https://YOUR_DEV_DOMAIN/lovense/callback`.

### Option B: Cloudflare Tunnel
Quick test with no account: `cloudflared tunnel --url http://localhost:8080`. The address it prints changes on every restart, so you would have to update the Lovense dashboard each time.

Permanent address (needs a free Cloudflare account and a domain on it):
```
cloudflared tunnel create thautism
cloudflared tunnel run --url http://localhost:8080 thautism
cloudflared tunnel route dns thautism lovense.yourdomain.com
```
Then set the Callback URL to `https://lovense.yourdomain.com/lovense/callback`.

### Check it works
- Start the bot first, then the tunnel. Both must stay running while members pair or send commands.
- Test the endpoint: `curl -i -X POST https://YOUR_PUBLIC_URL/lovense/callback -d '{}'`. A `400` or `403` reply means the bot is reachable. A timeout or a tunnel error page means it is not.
- Run `/lovensepair`, scan the code, then `/lovensestatus`.
- Keep `LOVENSE_SALT` secret. Never commit your real `.env`.

## Server configuration
`data/server_config.example.json` is the template: role and channel ids, XP settings, moderation rules and member-facing texts. Copy it to `data/server_config.json` (gitignored, so your server's real ids never reach the repo), fill in your values, and the bot seeds any unset `/setup` settings from it on startup — it never overwrites settings you changed yourself. Set `SERVER_CONFIG_PATH` to load the file from somewhere else.

The welcomer and moderation cogs read the file directly. Welcomer posts a random join message (with the Say-hi button) to the welcome channel, deletes it when the member leaves, announces boosts and unboosts, and gives the boost role. Moderation enforces the blacklisted words with the configured action and logs to the log channel. Everything only applies to the guild named in the file. Texts keep their SCNX-style placeholders (`%mention%`); `core.server_config.translate` converts them to embed-engine placeholders (`{user.mention}`) when a cog renders them.

## Tests
`python -m unittest discover -s tests`

## Run it with Docker

The compose file runs the bot with `restart: unless-stopped`, so it comes back after crashes and host reboots (as long as the Docker daemon itself starts at boot).

1. Copy `.env.example` to `.env` and fill in `DISCORD_TOKEN` and the rest.
2. Start it: `docker compose up -d`
3. After a new release tag: `docker compose pull && docker compose up -d`

Everything the bot remembers lives in SQLite files inside the mounted `./database` folder, so that folder is what you back up:

- `database/database.db` — levels, warns, moderation and settings
- `database/lovense.db` — Lovense pairings
- `database/thautism.db` — store records (say-hi, voicelock, temp roles; location set by `STORE_PATH`)

One-line backup, plus your server config:

```
tar czf backup-$(date +%F).tgz database data/server_config.json
```
