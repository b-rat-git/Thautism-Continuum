"""Send messages built from embed scripts."""

import discord
from discord import app_commands
from discord.ext import commands

from core import catalog, dispatcher
from core.embeds import render

EMBED_SEND = "utility embed send"


def variables(context) -> dict:
    """Placeholders available in embed scripts."""
    user, guild, channel = context.author, context.guild, context.channel
    available = {
        "user.mention": user.mention,
        "user.name": user.name,
        "user.display_name": user.display_name,
        "user.id": str(user.id),
        "user.display_avatar": user.display_avatar and str(user.display_avatar.url),
        "user.joined_at": user.joined_at and str(user.joined_at),
        "channel.mention": getattr(channel, "mention", None),
        "channel.name": getattr(channel, "name", None),
        "channel.id": str(channel.id),
        "guild.name": guild and guild.name,
        "guild.id": guild and str(guild.id),
        "guild.count": guild and str(guild.member_count),
    }
    return {key: value for key, value in available.items() if value is not None}


class Embeds(commands.Cog, name="embeds"):
    def __init__(self, bot) -> None:
        self.bot = bot

    @commands.hybrid_group(name="embed")
    async def embed(self, context: commands.Context) -> None:
        await context.send("Use `/embed send` with a script. See the README for syntax.",
                           ephemeral=True)

    @embed.command(name="send", description="Send a message built from an embed script")
    @app_commands.describe(script="The embed script, for example: {embed} {title: Hello}")
    @dispatcher.requires(EMBED_SEND)
    @dispatcher.handles(EMBED_SEND)
    async def send(self, context: commands.Context, *, script: str) -> None:
        """Send a message built from an embed script.

        :param context: The hybrid command context.
        :param script: The embed script to render.
        """
        try:
            rendered = render(script, variables(context))
        except ValueError as error:
            await context.send(f"Script error: {error}", ephemeral=True)
            return
        stickers = []
        for name in rendered.stickers:
            sticker = discord.utils.get(context.guild.stickers, name=name) if context.guild else None
            if sticker:
                stickers.append(sticker)
        await context.send(content=rendered.content or None,
                           embeds=rendered.embeds or None, view=rendered.view(),
                           stickers=stickers or None,
                           delete_after=rendered.delete_after)


async def setup(bot) -> None:
    await bot.add_cog(Embeds(bot))
