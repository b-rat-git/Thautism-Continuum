"""Browse the bot's command catalog."""

import discord
from discord import app_commands
from discord.ext import commands

from core import catalog, dispatcher


class Catalog(commands.Cog, name="catalog"):
    def __init__(self, bot) -> None:
        self.bot = bot

    @commands.hybrid_command(name="catalog", description="Browse the bot's command catalog")
    @app_commands.describe(category="Show the commands in one category")
    async def catalog_command(self, context: commands.Context, category: str = None) -> None:
        """Browse the bot's command catalog.

        :param context: The hybrid command context.
        :param category: Optional category to list commands for.
        """
        data = catalog.catalog()
        given = category.lower() if category else None
        if given and given not in data["categories"]:
            names = ", ".join(data["categories"])
            await context.send(f"Unknown category. Pick one of: {names}", ephemeral=True)
            return
        if given:
            entries = catalog.entries_in(given)
            lines = []
            for entry in entries[:25]:
                mark = "✅" if entry["implemented"] else "⬜"
                perms = f" · needs {', '.join(entry['permissions'])}" if entry["permissions"] else ""
                lines.append(f"{mark} `{entry['path']}` — {entry['description']}{perms}")
            more = f"\n… and {len(entries) - 25} more" if len(entries) > 25 else ""
            embed = discord.Embed(title=f"{given.title()} — {len(entries)} commands",
                                  description="\n".join(lines) + more, color=0xBEBEFE)
            await context.send(embed=embed, ephemeral=True)
            return
        lines = []
        for name, description in data["categories"].items():
            entries = catalog.entries_in(name)
            done = sum(1 for e in entries if e["implemented"])
            lines.append(f"**{name}** ({done}/{len(entries)}) — {description}")
        embed = discord.Embed(title="Command catalog",
                               description="\n".join(lines) + "\n\nUse `/catalog <category>` "
                               "for the commands in one category.",
                               color=0xBEBEFE)
        await context.send(embed=embed, ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(Catalog(bot))
