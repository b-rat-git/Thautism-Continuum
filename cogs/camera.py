"""Camera policy: ask people in chosen voice channels to turn their camera on."""
import asyncio
import logging

import discord
from discord.ext import commands

from helpers import mentions, reply, staff, toggled

log = logging.getLogger("discord_bot")
VoiceLike = discord.VoiceChannel | discord.StageChannel
DEFAULTS = {"enabled": False, "channels": [], "exempt": [], "grace": 2, "warning": 3}


def needs_camera(config: dict, member: discord.Member, voice: discord.VoiceState | None) -> bool:
    """True when the policy applies to this member and their camera is off."""
    return bool(config["enabled"] and not member.bot and voice and voice.channel
                and voice.channel.id in config["channels"] and not voice.self_video
                and not any(role.id in config["exempt"] for role in member.roles))


class Camera(commands.Cog, name="camera"):
    def __init__(self, bot):
        self.bot = bot
        self.store = bot.store
        self.timers: dict[tuple[int, int], asyncio.Task] = {}
        self.minute = 60  # seconds; shortened in tests

    def config(self, guild_id: int) -> dict:
        return DEFAULTS | self.store.config(guild_id, "camera")

    async def cog_unload(self):
        for task in list(self.timers.values()):
            task.cancel()

    def check(self, member: discord.Member, voice: discord.VoiceState | None) -> None:
        """Start, keep or cancel this member's timer."""
        key = (member.guild.id, member.id)
        if not needs_camera(self.config(member.guild.id), member, voice):
            if task := self.timers.pop(key, None):
                task.cancel()
        elif key not in self.timers:
            self.timers[key] = asyncio.create_task(self.countdown(member))

    def check_guild(self, guild: discord.Guild) -> None:
        for channel in [*guild.voice_channels, *guild.stage_channels]:
            for member in channel.members:
                self.check(member, member.voice)

    async def still_off(self, member: discord.Member) -> discord.Member | None:
        """Ask Discord for the current state. If it can't answer, nobody gets removed."""
        try:
            voice = await member.fetch_voice()
            fresh = await member.guild.fetch_member(member.id)
        except discord.HTTPException:
            return None
        return fresh if needs_camera(self.config(member.guild.id), fresh, voice) else None

    async def warn(self, member: discord.Member, minutes: int) -> bool:
        text = (f"{member.mention} this channel is cameras-on. Turn yours on within {minutes} "
                "minute(s) or I'll disconnect you. You can rejoin any time.")
        channel = member.voice.channel if member.voice else None
        for target in (channel, member):  # fall back to a DM
            if target is not None:
                try:
                    await target.send(text)
                    return True
                except discord.HTTPException:
                    pass
        return False

    async def countdown(self, member: discord.Member) -> None:
        key = (member.guild.id, member.id)
        try:
            await asyncio.sleep(self.config(member.guild.id)["grace"] * self.minute)
            if not await self.still_off(member):
                return
            warning = self.config(member.guild.id)["warning"]
            if not await self.warn(member, warning):
                log.warning("Camera: could not warn %s, so they were not removed", member.id)
                return
            await asyncio.sleep(warning * self.minute)
            if await self.still_off(member):
                await member.move_to(None, reason="Camera policy: camera stayed off")
        except discord.HTTPException:
            log.warning("Camera: could not disconnect %s. Check Move Members.", member.id)
        finally:
            if self.timers.get(key) is asyncio.current_task():
                del self.timers[key]

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:  # timers are not saved; everyone starts fresh
            self.check_guild(guild)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        self.check(member, after)

    @commands.Cog.listener()
    async def on_member_update(self, before, after):
        if before.roles != after.roles:
            self.check(after, after.voice)

    @commands.hybrid_group(name="camera", description="Camera policy for voice channels",
                           fallback="status")
    @staff(manage_guild=True)
    async def camera(self, ctx: commands.Context):
        c = self.config(ctx.guild.id)
        note = "" if ctx.guild.me.guild_permissions.move_members else \
            "\nI need the Move Members permission to disconnect anyone."
        await reply(ctx, f"Camera policy is **{'on' if c['enabled'] else 'off'}**.\n"
                         f"Channels: {mentions(c['channels'], '#')}\n"
                         f"Exempt roles: {mentions(c['exempt'], '@&')}\n"
                         f"Silent wait: {c['grace']} min, then {c['warning']} min after the "
                         f"warning.{note}")

    async def save(self, ctx, text: str, **changes):
        self.store.save_config(ctx.guild.id, "camera", **changes)
        self.check_guild(ctx.guild)
        await reply(ctx, text)

    @camera.command(name="on", description="Turn the camera policy on")
    @staff(manage_guild=True)
    async def turn_on(self, ctx: commands.Context):
        extra = "" if self.config(ctx.guild.id)["channels"] else \
            " Pick a channel with `/camera channel`."
        await self.save(ctx, "Camera policy is on." + extra, enabled=True)

    @camera.command(name="off", description="Turn the camera policy off")
    @staff(manage_guild=True)
    async def turn_off(self, ctx: commands.Context):
        await self.save(ctx, "Camera policy is off.", enabled=False)

    @camera.command(name="channel", description="Add or remove a cameras-on voice channel")
    @staff(manage_guild=True)
    async def channel(self, ctx: commands.Context, channel: VoiceLike):
        values, added = toggled(self.config(ctx.guild.id)["channels"], channel.id)
        await self.save(ctx, f"{channel.mention} {'added' if added else 'removed'}.",
                        channels=values)

    @camera.command(name="exempt", description="Add or remove a role the policy skips")
    @staff(manage_guild=True)
    async def exempt(self, ctx: commands.Context, role: discord.Role):
        values, added = toggled(self.config(ctx.guild.id)["exempt"], role.id)
        await self.save(ctx, f"{role.mention} is {'now' if added else 'no longer'} exempt.",
                        exempt=values)

    @camera.command(name="timing", description="Minutes before the warning, and after it")
    @staff(manage_guild=True)
    async def timing(self, ctx: commands.Context, grace: commands.Range[int, 0, 60],
                     warning: commands.Range[int, 1, 60]):
        await self.save(ctx, f"Wait {grace} min, warn, then wait {warning} min.",
                        grace=grace, warning=warning)


async def setup(bot) -> None:
    await bot.add_cog(Camera(bot))
