"""Small helpers shared by the community tools."""
import re

import discord
from discord import app_commands
from discord.ext import commands

UNITS = {"m": 60, "h": 3600, "d": 86400, "w": 604800}
NO_PINGS = discord.AllowedMentions.none()
RISKY = ("administrator", "manage_guild", "manage_roles", "manage_channels", "manage_webhooks",
         "manage_messages", "kick_members", "ban_members", "moderate_members", "mention_everyone")


def parse_duration(text: str) -> int:
    """'90m', '8h' or '1d12h' in seconds."""
    parts = re.findall(r"(\d+)([mhdw])", text.lower())
    if not parts or "".join(n + u for n, u in parts) != text.lower().replace(" ", ""):
        raise commands.BadArgument("Write the time like 30m, 8h, 7d or 1d12h.")
    seconds = sum(int(n) * UNITS[u] for n, u in parts)
    if not 60 <= seconds <= 365 * 86400:
        raise commands.BadArgument("Pick a time between 1 minute and 365 days.")
    return seconds


def staff(**permissions: bool):
    """Require server permissions for both the slash and the text version of a command."""
    def decorate(command):
        command = commands.has_guild_permissions(**permissions)(command)
        command = commands.guild_only()(command)
        return app_commands.default_permissions(**permissions)(command)
    return decorate


async def reply(ctx: commands.Context, text: str, **kwargs) -> discord.Message:
    """Private for slash commands. Text commands get a normal reply that pings nobody."""
    return await ctx.send(text[:2000], ephemeral=True, allowed_mentions=NO_PINGS, **kwargs)


def toggled(values: list, item) -> tuple[list, bool]:
    """Add the item if missing, remove it if present. Returns the list and whether it was added."""
    if item in values:
        return [v for v in values if v != item], False
    return [*values, item], True


def role_problem(author: discord.Member, role: discord.Role) -> str | None:
    """Why this person may not hand out this role through the bot."""
    if not role.is_assignable():
        return f"I can't assign {role.mention}. Drag my role above it."
    if author.id != author.guild.owner_id and role >= author.top_role:
        return f"{role.mention} is not below your own highest role."
    return None


def mentions(ids, prefix: str) -> str:
    return " ".join(f"<{prefix}{i}>" for i in ids) or "none"
