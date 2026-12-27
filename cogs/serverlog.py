"""Server log: who did what, posted to a staff channel."""
import logging
from collections import defaultdict, deque

import discord
from discord.ext import commands, tasks

from helpers import mentions, reply, staff, toggled

log = logging.getLogger("discord_bot")
CATEGORIES = {"messages": 0xE67E22, "members": 0x2ECC71, "voice": 0x3498DB,
              "moderation": 0xE74C3C, "server": 0x9B59B6}
MODERATION = ("kick", "ban", "unban", "member_", "message_", "automod_")
EMPTY = "(no text available)"


def clip(text, limit: int = 900) -> str:
    text = str(text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def label(thing) -> str:
    if thing is None:
        return "unknown"
    if isinstance(thing, (list, tuple, set)):
        return ", ".join(label(t) for t in thing) or "none"
    if isinstance(thing, discord.PermissionOverwrite):
        allow, deny = thing.pair()
        return f"allow [{label(allow)}] deny [{label(deny)}]"
    if isinstance(thing, discord.Permissions):
        return ", ".join(name for name, on in thing if on) or "none"
    name = getattr(thing, "name", None)
    ident = getattr(thing, "id", None)
    if ident is None:
        return str(thing)
    return f"{name} (`{ident}`)" if name else f"`{ident}`"


def describe_changes(changes) -> list[str]:
    before, after = dict(changes.before), dict(changes.after)
    lines = []
    for key in before | after:
        old, new = before.get(key), after.get(key)
        if old != new and "hash" not in key:
            lines.append(f"{key.replace('_', ' ')}: {clip(label(old), 150)} → "
                         f"{clip(label(new), 150)}")
    return lines


def pack(embeds: list[discord.Embed]) -> list[list[discord.Embed]]:
    """Split into messages that fit Discord's 10-embed and 6000-character limits."""
    groups, size = [], 0
    for embed in embeds:
        if not groups or len(groups[-1]) == 10 or size + len(embed) > 5900:
            groups.append([])
            size = 0
        groups[-1].append(embed)
        size += len(embed)
    return groups


class ServerLog(commands.Cog, name="serverlog"):
    def __init__(self, bot):
        self.bot = bot
        self.store = bot.store
        self.queues: dict[int, deque] = defaultdict(lambda: deque(maxlen=500))

    async def cog_load(self):
        self.flush.start()

    async def cog_unload(self):
        self.flush.cancel()

    def add(self, guild, category: str, title: str, *lines, channel=None) -> None:
        if guild is None:
            return
        config = self.store.config(guild.id, "serverlog")
        skip = {getattr(channel, "id", None), getattr(channel, "parent_id", None),
                getattr(channel, "category_id", None)}
        if not config.get("channel") or category in config.get("muted", []) \
                or skip & set(config.get("ignored", [])):
            return
        self.queues[guild.id].append(discord.Embed(
            title=title, description=clip("\n".join(str(x) for x in lines if x), 2500),
            color=CATEGORIES[category], timestamp=discord.utils.utcnow()))

    @tasks.loop(seconds=1.5)
    async def flush(self):
        for guild_id, queue in list(self.queues.items()):
            if not queue:
                continue
            embeds = list(queue)
            queue.clear()
            guild = self.bot.get_guild(guild_id)
            target = guild and guild.get_channel(
                self.store.config(guild_id, "serverlog").get("channel") or 0)
            if target is None:
                continue
            for group in pack(embeds):
                try:
                    await target.send(embeds=group)
                except Exception:  # one bad batch must not stop the log
                    log.warning("Server log: could not post in %s", target.id, exc_info=True)

    # Messages

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload):
        message = payload.cached_message
        if message and message.author.bot:
            return
        guild = self.bot.get_guild(payload.guild_id or 0)
        channel = guild and guild.get_channel_or_thread(payload.channel_id)
        if message is None:
            self.add(guild, "messages", "Message deleted", f"In <#{payload.channel_id}>",
                     "It was sent before I started, so I don't have the text.", channel=channel)
            return
        files = ", ".join(a.filename for a in message.attachments)
        self.add(guild, "messages", "Message deleted",
                 f"{message.author.mention} in <#{payload.channel_id}>",
                 clip(message.content or EMPTY, 1800), files and f"Files: {files}",
                 channel=channel)

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload):
        guild = self.bot.get_guild(payload.guild_id or 0)
        channel = guild and guild.get_channel_or_thread(payload.channel_id)
        self.add(guild, "messages", "Messages bulk deleted",
                 f"{len(payload.message_ids)} in <#{payload.channel_id}>", channel=channel)

    @commands.Cog.listener()
    async def on_message_edit(self, before, after):
        if after.author.bot or before.content == after.content:
            return
        self.add(after.guild, "messages", "Message edited",
                 f"{after.author.mention} in {after.channel.mention} ([jump]({after.jump_url}))",
                 f"**Before:** {clip(before.content or EMPTY)}",
                 f"**After:** {clip(after.content or EMPTY)}", channel=after.channel)

    # Members and voice

    @commands.Cog.listener()
    async def on_member_join(self, member):
        self.add(member.guild, "members", "Member joined", f"{member.mention} {label(member)}",
                 f"Account made {discord.utils.format_dt(member.created_at, 'R')}")

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        self.add(member.guild, "members", "Member left", f"{member.mention} {label(member)}")

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if before.channel == after.channel:
            return
        if before.channel is None:
            title, where = "Joined voice", after.channel.mention
        elif after.channel is None:
            title, where = "Left voice", before.channel.mention
        else:
            title, where = "Moved voice", f"{before.channel.mention} → {after.channel.mention}"
        self.add(member.guild, "voice", title, f"{member.mention} {where}",
                 channel=after.channel or before.channel)

    # Everything staff do comes from Discord's audit log, which names the person.

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry):
        name = entry.action.name
        if entry.user_id == self.bot.user.id and name == "member_role_update":
            return  # level and voice roles would flood the log
        category = "moderation" if name.startswith(MODERATION) else "server"
        self.add(entry.guild, category, name.replace("_", " ").capitalize(),
                 f"By: {label(entry.user) if entry.user else f'`{entry.user_id}`'}",
                 f"Target: {label(entry.target)}" if entry.target else None,
                 entry.reason and f"Reason: {clip(entry.reason, 400)}",
                 *describe_changes(entry.changes)[:10])

    # Commands

    @commands.hybrid_group(name="serverlog", description="Server log", fallback="status")
    @staff(manage_guild=True)
    async def serverlog(self, ctx: commands.Context):
        c = self.store.config(ctx.guild.id, "serverlog")
        muted = c.get("muted", [])
        notes = []
        if not ctx.guild.me.guild_permissions.view_audit_log:
            notes.append("I need View Audit Log to show who did what.")
        if not self.bot.intents.message_content:
            notes.append("Message text is off, so edits and deletes show no text.")
        await reply(ctx, f"Log channel: {mentions([c['channel']], '#') if c.get('channel') else 'off'}\n"
                         f"Logging: {', '.join(k for k in CATEGORIES if k not in muted) or 'nothing'}\n"
                         f"Ignored channels: {mentions(c.get('ignored', []), '#')}\n"
                         + "\n".join(notes))

    @serverlog.command(name="channel", description="Choose where the log is posted")
    @staff(manage_guild=True)
    async def channel(self, ctx: commands.Context, channel: discord.TextChannel):
        can = channel.permissions_for(ctx.guild.me)
        if not (can.view_channel and can.send_messages and can.embed_links):
            return await reply(ctx, "I can't post embeds there.")
        warning = " Heads up: @everyone can see that channel." \
            if channel.permissions_for(ctx.guild.default_role).view_channel else ""
        self.store.save_config(ctx.guild.id, "serverlog", channel=channel.id)
        await reply(ctx, f"Logging to {channel.mention}.{warning}")

    @serverlog.command(name="off", description="Stop the server log")
    @staff(manage_guild=True)
    async def off(self, ctx: commands.Context):
        self.store.save_config(ctx.guild.id, "serverlog", channel=None)
        await reply(ctx, "Server log is off.")

    @serverlog.command(name="ignore", description="Skip or stop skipping a channel or category")
    @staff(manage_guild=True)
    async def ignore(self, ctx: commands.Context,
                     channel: discord.TextChannel | discord.VoiceChannel | discord.CategoryChannel):
        values, added = toggled(self.store.config(ctx.guild.id, "serverlog").get("ignored", []),
                                channel.id)
        self.store.save_config(ctx.guild.id, "serverlog", ignored=values)
        await reply(ctx, f"{channel.mention} is {'now' if added else 'no longer'} ignored.")

    @serverlog.command(name="toggle", description="Turn one kind of event on or off")
    @staff(manage_guild=True)
    @discord.app_commands.choices(
        kind=[discord.app_commands.Choice(name=k, value=k) for k in CATEGORIES])
    async def toggle(self, ctx: commands.Context, kind: str):
        if kind not in CATEGORIES:
            raise commands.BadArgument(f"Pick one of: {', '.join(CATEGORIES)}.")
        values, muted = toggled(self.store.config(ctx.guild.id, "serverlog").get("muted", []), kind)
        self.store.save_config(ctx.guild.id, "serverlog", muted=values)
        await reply(ctx, f"{kind.capitalize()} events are {'off' if muted else 'on'}.")


async def setup(bot) -> None:
    await bot.add_cog(ServerLog(bot))
