"""Channel list that shows each person only what they can already see."""
import io
import json

import discord
from discord.ext import commands

from helpers import reply, staff


def visible_channels(member: discord.Member) -> list:
    return [c for _, group in member.guild.by_category() for c in group
            if c.permissions_for(member).view_channel]


class Channels(commands.Cog, name="channels"):
    def __init__(self, bot):
        self.bot = bot

    async def private(self, ctx: commands.Context, text: str, **kwargs) -> None:
        """Text commands answer by DM, since others in the channel may see less."""
        if ctx.interaction:
            await reply(ctx, text, **kwargs)
            return
        try:
            await ctx.author.send(text, **kwargs)
        except discord.HTTPException:
            await reply(ctx, "I can't DM you. Use the slash command instead.")

    @commands.hybrid_group(name="channels", description="List the channels you can see",
                           fallback="list")
    @commands.guild_only()
    async def channels(self, ctx: commands.Context):
        lines, category = [], object()
        for channel in visible_channels(ctx.author):
            if channel.category != category:
                category = channel.category
                lines.append(f"**{category.name if category else 'No category'}**")
            lines.append(channel.mention)
        text = "\n".join(lines) or "Nothing to show."
        if len(text) > 1900:
            text = text[:1900].rsplit("\n", 1)[0] + "\n… and more."
        await self.private(ctx, text)

    @channels.command(name="export", description="Staff: download the channel list as a file")
    @staff(manage_guild=True)
    async def export(self, ctx: commands.Context):
        rows = [{"id": str(c.id), "name": c.name, "type": str(c.type),
                 "category": c.category.name if c.category else None,
                 "topic": getattr(c, "topic", None)} for c in visible_channels(ctx.author)]
        data = json.dumps(rows, indent=2, ensure_ascii=False).encode()
        await self.private(ctx, f"{len(rows)} channels.",
                           file=discord.File(io.BytesIO(data), "channels.json"))


async def setup(bot) -> None:
    await bot.add_cog(Channels(bot))
