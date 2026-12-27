"""Sync Guard: keep channels matched to their category's permissions.

Only channels that have been seen in sync are guarded. A channel that was already
different, was created different, or was moved while different is left alone, so
turning this on never opens up a private channel.
"""
import logging

import discord
from discord.ext import commands, tasks

from helpers import mentions, reply, staff, toggled

log = logging.getLogger("discord_bot")
AnyChannel = (discord.TextChannel | discord.VoiceChannel | discord.StageChannel
              | discord.ForumChannel)


def protected_channels(store, guild_id: int) -> set[int]:
    """Channels whose permissions other features manage."""
    jail = store.config(guild_id, "jail")
    return ({int(key) for key in store.records(guild_id, "vclock")}
            | {jail[k] for k in ("channel", "log", "cage_channel") if jail.get(k)})


class SyncGuard(commands.Cog, name="syncguard"):
    def __init__(self, bot):
        self.bot = bot
        self.store = bot.store

    async def cog_load(self):
        self.sweep.start()

    async def cog_unload(self):
        self.sweep.cancel()

    async def check(self, channel) -> str:
        """Returns what happened: skipped, learned, fixed or failed."""
        guild_id = channel.guild.id
        config = self.store.config(guild_id, "syncguard")
        category = getattr(channel, "category", None)
        if not config.get("enabled") or category is None \
                or channel.id in config.get("exempt", []) \
                or channel.id in protected_channels(self.store, guild_id):
            return "skipped"
        guarded = config.get("guarded", {})
        known = guarded.get(str(channel.id)) == category.id
        if channel.permissions_synced:
            if not known:
                self.store.save_config(guild_id, "syncguard",
                                       guarded=guarded | {str(channel.id): category.id})
            return "learned"
        if not known:
            return "skipped"
        try:
            await channel.edit(sync_permissions=True, reason="Sync Guard: match the category")
        except discord.HTTPException:
            log.warning("Sync Guard: could not sync %s. Check Manage Channels and Manage Roles.",
                        channel.id)
            return "failed"
        return "fixed"

    async def check_guild(self, guild) -> list[str]:
        return [await self.check(c) for c in guild.channels
                if not isinstance(c, discord.CategoryChannel)]

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before, after):
        if isinstance(after, discord.CategoryChannel):
            if before.overwrites != after.overwrites:
                for channel in after.channels:
                    await self.check(channel)
        elif before.overwrites != after.overwrites or before.category_id != after.category_id:
            await self.check(after)

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        if not isinstance(channel, discord.CategoryChannel):
            await self.check(channel)

    @tasks.loop(minutes=10)
    async def sweep(self):
        for guild in self.bot.guilds:
            try:
                await self.check_guild(guild)
            except Exception:
                log.exception("Sync Guard sweep failed for %s", guild.id)

    @sweep.before_loop
    async def before_sweep(self):
        await self.bot.wait_until_ready()

    @commands.hybrid_group(name="syncguard", description="Keep channels synced to categories",
                           fallback="status")
    @staff(manage_guild=True)
    async def syncguard(self, ctx: commands.Context):
        c = self.store.config(ctx.guild.id, "syncguard")
        loose = [ch.id for ch in ctx.guild.channels
                 if getattr(ch, "category", None) and not ch.permissions_synced]
        await reply(ctx, f"Sync Guard is **{'on' if c.get('enabled') else 'off'}**, "
                         f"guarding {len(c.get('guarded', {}))} channel(s).\n"
                         f"Exempt: {mentions(c.get('exempt', []), '#')}\n"
                         f"Not synced, left alone: {mentions(loose[:40], '#')}")

    @syncguard.command(name="on", description="Guard every channel that is synced right now")
    @staff(manage_guild=True)
    async def turn_on(self, ctx: commands.Context):
        # Forget old guards, so channels made private while this was off stay private.
        self.store.save_config(ctx.guild.id, "syncguard", enabled=True, guarded={})
        results = await self.check_guild(ctx.guild)
        await reply(ctx, f"Sync Guard is on for {results.count('learned')} channel(s). Channels "
                         "that already differ from their category are left alone. To make a "
                         "guarded channel private, use `/syncguard exempt` on it first.")

    @syncguard.command(name="off", description="Stop guarding")
    @staff(manage_guild=True)
    async def turn_off(self, ctx: commands.Context):
        self.store.save_config(ctx.guild.id, "syncguard", enabled=False)
        await reply(ctx, "Sync Guard is off.")

    @syncguard.command(name="exempt", description="Leave a channel alone, or guard it again")
    @staff(manage_guild=True)
    async def exempt(self, ctx: commands.Context, channel: AnyChannel):
        c = self.store.config(ctx.guild.id, "syncguard")
        values, added = toggled(c.get("exempt", []), channel.id)
        guarded = {k: v for k, v in c.get("guarded", {}).items() if k != str(channel.id)}
        self.store.save_config(ctx.guild.id, "syncguard", exempt=values, guarded=guarded)
        if not added:
            await self.check(channel)
        await reply(ctx, f"{channel.mention} is {'now' if added else 'no longer'} exempt.")


async def setup(bot) -> None:
    await bot.add_cog(SyncGuard(bot))
