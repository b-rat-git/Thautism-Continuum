"""Welcome, boost and unboost messages rendered from the server config."""
import logging
import random

import discord
from discord.ext import commands

from core import server_config
from core.embeds import render

log = logging.getLogger(__name__)

SAY_HI_ID = "thautism:say-hi"


def member_variables(member) -> dict:
    """Placeholders available in welcome texts."""
    return {
        "user.mention": member.mention,
        "user.name": member.name,
        "user.tag": str(member),
        "user.avatar_url": str(member.display_avatar.url) if member.display_avatar else "",
        "guild.member_count": str(member.guild.member_count),
        "guild.boost_level": str(member.guild.premium_tier),
    }


async def say_hi(interaction: discord.Interaction) -> None:
    """Post the configured welcome-button message for the welcomed member."""
    cog = interaction.client.get_cog("welcomer")
    if cog is None:
        return
    member = await cog.member_for(interaction)
    if member is None:
        return
    button = cog.config().get("welcome_button", {})
    channel = interaction.guild.get_channel(button.get("channel") or 0)
    if channel is None or not button.get("message"):
        return
    variables = {**member_variables(member), "click_user.mention": interaction.user.mention}
    rendered = render(server_config.translate(button["message"]), variables)
    try:
        await channel.send(content=rendered.content or None, embeds=rendered.embeds or None)
    except discord.HTTPException:
        log.warning("Could not post the say-hi message", exc_info=True)


class SayHiView(discord.ui.View):
    """Persistent, so the button keeps working after a restart."""

    def __init__(self, label: str):
        super().__init__(timeout=None)
        button = discord.ui.Button(label=label, style=discord.ButtonStyle.success,
                                    custom_id=SAY_HI_ID)
        button.callback = say_hi
        self.add_item(button)


class Welcomer(commands.Cog, name="welcomer"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.store = getattr(bot, "store", None)
        self.welcomed = {}  # welcome message id -> (member, message)

    async def member_for(self, interaction) -> discord.Member | None:
        """The member a welcome message was posted for, across restarts."""
        entry = self.welcomed.get(interaction.message.id)
        if entry is not None:
            return entry[0]
        if self.store is None:
            return None
        record = self.store.record(interaction.guild.id, "sayhi", interaction.message.id)
        if record is None or "user" not in record:
            return None
        member = interaction.guild.get_member(record["user"])
        if member is None:
            try:
                member = await interaction.guild.fetch_member(record["user"])
            except discord.HTTPException:
                return None
        return member

    def config(self) -> dict:
        config = getattr(self.bot, "server_config", None) or {}
        return config.get("welcomer", {}) if config else {}

    def active(self, guild) -> bool:
        config = getattr(self.bot, "server_config", None) or {}
        return bool(config) and guild is not None and guild.id == config.get("guild_id")

    def button_view(self):
        button = self.config().get("welcome_button", {})
        if button.get("label") and button.get("channel") and button.get("message"):
            return SayHiView(button["label"])
        return None

    async def cog_load(self):
        view = self.button_view()
        if view:
            self.bot.add_view(view)

    async def post(self, channel, text: str, member, extra: dict | None = None,
                   view=None) -> None:
        script = server_config.translate(text)
        rendered = render(script, {**member_variables(member), **(extra or {})})
        try:
            return await channel.send(content=rendered.content or None,
                                      embeds=rendered.embeds or None, view=view)
        except discord.HTTPException:
            log.warning("Could not post a message in #%s", channel.id, exc_info=True)
            return None

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot or not self.active(member.guild):
            return
        config = self.config()
        channel = member.guild.get_channel(config.get("welcome_channel") or 0)
        texts = config.get("random_messages", {}).get("join") or []
        if channel is None or not texts:
            return
        message = await self.post(channel, random.choice(texts), member,
                                  view=self.button_view())
        if message is not None:
            self.welcomed[message.id] = (member, message)
            if self.store is not None:
                # Persisted so the say-hi button keeps working after a restart.
                self.store.save_record(member.guild.id, "sayhi", message.id,
                                       {"user": member.id, "channel": channel.id})

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if not self.active(member.guild):
            return
        if not self.config().get("options", {}).get("delete_welcome_message"):
            return
        for message_id, (welcomed, message) in list(self.welcomed.items()):
            if welcomed.id == member.id:
                del self.welcomed[message_id]
                self._forget(member.guild.id, message_id)
                try:
                    await message.delete(reason="Member left")
                except discord.HTTPException:
                    log.warning("Could not delete the welcome message", exc_info=True)
        if self.store is not None:
            # Welcome messages posted before a restart are only in the store.
            for message_id, record in list(
                self.store.records(member.guild.id, "sayhi").items()
            ):
                if record.get("user") != member.id:
                    continue
                self.store.delete_record(member.guild.id, "sayhi", message_id)
                channel = member.guild.get_channel(record.get("channel") or 0)
                if channel is None:
                    continue
                try:
                    message = await channel.fetch_message(message_id)
                    await message.delete(reason="Member left")
                except discord.HTTPException:
                    log.warning("Could not delete the welcome message", exc_info=True)

    def _forget(self, guild_id: int, message_id: int) -> None:
        if self.store is not None:
            self.store.delete_record(guild_id, "sayhi", message_id)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if not self.active(after.guild) or before.premium_since == after.premium_since:
            return
        config = self.config()
        if after.premium_since is not None:  # a new boost
            boost = config.get("boost", {})
            role = after.guild.get_role(boost.get("role") or 0)
            if role is not None and role not in after.roles:
                try:
                    await after.add_roles(role, reason="Boosted the server")
                except discord.HTTPException:
                    log.warning("Could not give the boost role", exc_info=True)
            channel = after.guild.get_channel(boost.get("channel") or 0)
            if channel is not None and boost.get("message"):
                await self.post(channel, boost["message"], after)
        else:  # a boost ended
            channel = after.guild.get_channel(config.get("unboost_channel") or 0)
            if channel is not None and config.get("unboost_message"):
                await self.post(channel, config["unboost_message"], after)


async def setup(bot) -> None:
    await bot.add_cog(Welcomer(bot))
