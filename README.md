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

## Layout
Built on [Python-Discord-Bot-Template](https://github.com/kkrypt0nn/Python-Discord-Bot-Template) by Krypton (Apache 2.0, see `LICENSE.md`).

- `bot.py` starts the bot, with logging and error handling.
- `cogs/` holds the features: onboarding, levels, general, fun, moderation, owner, catalog, embeds and an empty template to copy.
- `core/` is the engine: the command catalog loader, the dispatcher that maps commands to handlers, and the embed script renderer.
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
1. At https://discord.com/developers/applications create an application. On **Bot**, copy the token and turn on **Server Members Intent**.
2. Invite it with this link, using your Application ID:
   `https://discord.com/oauth2/authorize?client_id=APPLICATION_ID&scope=bot+applications.commands&permissions=268553216`
3. In Terminal, inside this folder, run `./run.sh`. The first run creates a `.env` file and stops.
4. Run `open -e .env`, paste the token after `DISCORD_TOKEN=`, save, then run `./run.sh` again.

Python 3.10 or newer is needed. The bot is online only while this window is running and the Mac is awake.

## Set it up in your server
1. Drag the bot's role above every role it manages.
2. `/setup roles`, then `/setup intros`, then `/setup panel`. `/setup status` lists anything still missing.
3. Lock channels with Discord permissions: hide them from @everyone and allow them for the verified role. Level and Unverified roles should not grant channel access.

Do not run this alongside another bot that manages the same roles (for example an SCNX level or welcome module).

## Server configuration
`data/server_config.example.json` is the template: role and channel ids, XP settings, moderation rules and member-facing texts. Copy it to `data/server_config.json` (gitignored, so your server's real ids never reach the repo), fill in your values, and the bot seeds any unset `/setup` settings from it on startup — it never overwrites settings you changed yourself. Set `SERVER_CONFIG_PATH` to load the file from somewhere else.

The welcomer and moderation cogs read the file directly. Welcomer posts a random join message (with the Say-hi button) to the welcome channel, deletes it when the member leaves, announces boosts and unboosts, and gives the boost role. Moderation enforces the blacklisted words with the configured action and logs to the log channel. Everything only applies to the guild named in the file. Texts keep their SCNX-style placeholders (`%mention%`); `core.server_config.translate` converts them to embed-engine placeholders (`{user.mention}`) when a cog renders them.

## Tests
`python -m unittest discover -s tests`

Docker also works: `docker compose up -d --build`.
