"""Sticky messages: keep one message at the bottom of a channel."""
import asyncio
import logging

import discord
from discord.ext import commands

from helpers import NO_PINGS, reply, staff

log = logging.getLogger("discord_bot")


class StickyForm(discord.ui.Modal, title="Sticky message"):
    text = discord.ui.TextInput(label="Message", style=discord.TextStyle.long, max_length=2000)

    def __init__(self, cog, channel):
        super().__init__()
        self.cog, self.channel = cog, channel

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(await self.cog.save(self.channel, self.text.value),
                                        ephemeral=True)


class Sticky(commands.Cog, name="sticky"):
    def __init__(self, bot):
        self.bot = bot
        self.store = bot.store
        self.pending: dict[int, asyncio.Task] = {}
        self.locks: dict[int, asyncio.Lock] = {}
        self.delay = 6  # seconds between reposts in a busy channel

    async def cog_unload(self):
        for task in list(self.pending.values()):
            task.cancel()

    async def post(self, channel) -> bool:
        """Post the new copy first, then delete the old one, so it never goes missing."""
        async with self.locks.setdefault(channel.id, asyncio.Lock()):
            sticky = self.store.record(channel.guild.id, "sticky", channel.id)
            if sticky is None:
                return False
            try:
                sent = await channel.send(sticky["text"], allowed_mentions=NO_PINGS)
            except discord.HTTPException:
                log.warning("Sticky: can't post in %s", channel.id)
                return False
            old = sticky.get("message")
            # It may have been removed or rewritten while we were posting.
            latest = self.store.record(channel.guild.id, "sticky", channel.id)
            if latest is None:
                await self.delete(channel, sent.id)
                return False
            self.store.save_record(channel.guild.id, "sticky", channel.id,
                                   latest | {"message": sent.id})
            await self.delete(channel, old)
            return True

    async def delete(self, channel, message_id) -> None:
        if message_id:
            try:
                await channel.get_partial_message(message_id).delete()
            except discord.HTTPException:
                pass

    async def save(self, channel, text: str) -> str:
        old = self.store.record(channel.guild.id, "sticky", channel.id) or {}
        self.store.save_record(channel.guild.id, "sticky", channel.id, old | {"text": text})
        if await self.post(channel):
            return f"Sticky set in {channel.mention}."
        if old:
            self.store.save_record(channel.guild.id, "sticky", channel.id, old)
        else:
            self.store.delete_record(channel.guild.id, "sticky", channel.id)
        return f"I can't post in {channel.mention}."

    async def later(self, channel) -> None:
        try:
            await asyncio.sleep(self.delay)
        finally:
            self.pending.pop(channel.id, None)
        await self.post(channel)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        # Bots and webhooks are skipped, or two sticky bots would chase each other forever.
        if message.guild is None or message.author.bot or message.webhook_id:
            return
        if message.channel.id not in self.pending \
                and self.store.record(message.guild.id, "sticky", message.channel.id):
            self.pending[message.channel.id] = asyncio.create_task(self.later(message.channel))

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        self.store.delete_record(channel.guild.id, "sticky", channel.id)

    @commands.hybrid_group(name="sticky", description="Sticky messages", fallback="list")
    @staff(manage_messages=True)
    async def sticky(self, ctx: commands.Context):
        rows = self.store.records(ctx.guild.id, "sticky")
        await reply(ctx, "\n".join(f"<#{k}>: {v['text'][:80]}" for k, v in rows.items())
                    or "No stickies yet.")

    @sticky.command(name="set", description="Set a channel's sticky. Leave text empty for a form")
    @staff(manage_messages=True)
    async def set_sticky(self, ctx: commands.Context, channel: discord.TextChannel, *,
                         text: commands.Range[str, 1, 2000] = None):
        if not channel.permissions_for(ctx.author).manage_messages:
            return await reply(ctx, "You need Manage Messages in that channel.")
        if text is None:
            if ctx.interaction:
                return await ctx.interaction.response.send_modal(StickyForm(self, channel))
            return await reply(ctx, "Add the message after the channel.")
        await ctx.defer(ephemeral=True)
        await reply(ctx, await self.save(channel, text))

    @sticky.command(name="remove", description="Remove a channel's sticky")
    @staff(manage_messages=True)
    async def remove(self, ctx: commands.Context, channel: discord.TextChannel):
        if not channel.permissions_for(ctx.author).manage_messages:
            return await reply(ctx, "You need Manage Messages in that channel.")
        old = self.store.record(ctx.guild.id, "sticky", channel.id)
        self.store.delete_record(ctx.guild.id, "sticky", channel.id)
        await self.delete(channel, (old or {}).get("message"))
        await reply(ctx, "Sticky removed." if old else "There's no sticky there.")


async def setup(bot) -> None:
    await bot.add_cog(Sticky(bot))
