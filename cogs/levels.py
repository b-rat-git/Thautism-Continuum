"""Activity level roles: Level 0, 2, 5 and 10."""
import logging
from datetime import datetime, timezone

import discord
from discord.ext import commands, tasks

log = logging.getLogger(__name__)
LEVELS = (0, 2, 5, 10)


def earned_level(voice_minutes: int, messages: int, intro: bool, since_intro: int,
                 days_in_server: int) -> int:
    """Highest level the activity qualifies for."""
    if voice_minutes >= 3000:
        return 10
    if days_in_server >= 14 and (voice_minutes >= 1500 or messages >= 100):
        return 5
    if voice_minutes >= 60 or (intro and since_intro >= 30):
        return 2
    return 0


class Levels(commands.Cog, name="levels"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.store = bot.store

    async def cog_load(self):
        self.tick.start()

    async def cog_unload(self):
        self.tick.cancel()

    async def update_roles(self, member: discord.Member) -> None:
        """Give the earned level role in place of lower ones. Never lowers anyone."""
        row = self.store.member(member.guild.id, member.id)
        if row is None or member.joined_at is None:
            return
        if self.store.isolated(member.guild.id, member.id):
            return  # jail and cage hold their roles; levels catch up after release
        config = self.store.settings(member.guild.id)
        days = (datetime.now(timezone.utc) - member.joined_at).days
        level = earned_level(row["voice_minutes"], row["messages"], bool(row["intro"]),
                             row["since_intro"], days)
        held = {role.id for role in member.roles}
        current = max((n for n in LEVELS if config[f"level{n}_role"] in held), default=None)
        if level == 0 or (current is not None and current >= level):
            return
        new_role = member.guild.get_role(config[f"level{level}_role"] or 0)
        if new_role is None:
            return
        lower = {config[f"level{n}_role"] for n in LEVELS if n < level}
        try:
            await member.add_roles(new_role, reason=f"Reached Level {level}")
            old = [role for role in member.roles if role.id in lower]
            if old:
                await member.remove_roles(*old, reason=f"Replaced by Level {level}")
        except discord.HTTPException:
            log.warning("Could not update level roles for %s. Check Manage Roles and role order.",
                        member.id, exc_info=True)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None or not isinstance(message.author, discord.Member):
            return
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return
        intro_channel = self.store.settings(message.guild.id)["intro_channel"]
        # A forum or thread post counts as an intro when its parent is the intro channel.
        channel_ids = {message.channel.id, getattr(message.channel, "parent_id", None)}
        self.store.add_message(message.guild.id, message.author.id, intro_channel in channel_ids)
        await self.update_roles(message.author)

    async def count_voice_minute(self, guild: discord.Guild) -> None:
        """Credit one minute to people who are in voice with at least one other person."""
        for channel in [*guild.voice_channels, *guild.stage_channels]:
            if channel == guild.afk_channel:
                continue
            people = [m for m in channel.members if not m.bot]
            if len(people) < 2:
                continue
            for member in people:
                self.store.add_voice_minute(guild.id, member.id)

    @tasks.loop(minutes=1)
    async def tick(self):
        for guild in self.bot.guilds:
            await self.count_voice_minute(guild)
            # Also catches Level 5 for people whose 14th day passes while they are quiet.
            for member in guild.members:
                if not member.bot:
                    await self.update_roles(member)

    @tick.before_loop
    async def before_tick(self):
        await self.bot.wait_until_ready()


async def setup(bot) -> None:
    await bot.add_cog(Levels(bot))
