"""Voice passwords: the host locks their voice channel, others enter a password to get in."""
import asyncio
import hashlib
import hmac
import logging
import os
import time
from collections import defaultdict

import discord
from discord import app_commands
from discord.ext import commands, tasks

from helpers import mentions, toggled

log = logging.getLogger("discord_bot")
VoiceLike = discord.VoiceChannel | discord.StageChannel
MAX_TRIES, COOLDOWN, UNUSED, HOST_GRACE = 5, 60, 600, 30


def hash_password(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def locked_overwrites(channel, inside: list) -> tuple[dict, dict]:
    """New overwrites with Connect closed, plus the old Connect values needed to undo it."""
    everyone, me = channel.guild.default_role, channel.guild.me
    new, before = dict(channel.overwrites), {}

    def set_connect(target, value):
        existing = new.get(target)
        before[str(target.id)] = "absent" if existing is None else existing.connect
        changed = discord.PermissionOverwrite.from_pair(*existing.pair()) if existing \
            else discord.PermissionOverwrite()
        changed.connect = value
        new[target] = changed

    allowed = {member.id for member in inside} | {me.id}
    for target, overwrite in list(new.items()):
        if overwrite.connect and target.id not in allowed and target != everyone:
            set_connect(target, False if isinstance(target, discord.Role) else None)
    set_connect(everyone, False)
    # A bot with Connect denied also loses the right to edit the channel, so keep our own access.
    for member in {m.id: m for m in [me, *inside]}.values():
        set_connect(member, True)
    return new, before


def restored_overwrites(channel, before: dict) -> dict:
    """Put Connect back as it was. Anything else changed meanwhile is kept."""
    new = {}
    for target, overwrite in channel.overwrites.items():
        old = before.get(str(target.id), "untouched")
        if old != "untouched":
            overwrite = discord.PermissionOverwrite.from_pair(*overwrite.pair())
            overwrite.connect = None if old == "absent" else old
            if old == "absent" and overwrite.is_empty():
                continue
        new[target] = overwrite
    return new


class PasswordForm(discord.ui.Modal):
    password = discord.ui.TextInput(label="Password", min_length=3, max_length=64)

    def __init__(self, title: str, action):
        super().__init__(title=title)
        self.action = action

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(await self.action(self.password.value), ephemeral=True)


@app_commands.guild_only()
class VoiceLock(commands.GroupCog, name="voicelock", group_name="vc",
                group_description="Password-lock a voice channel"):
    def __init__(self, bot):
        self.bot = bot
        self.store = bot.store
        self.locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.tries: dict[tuple[int, int], list[float]] = defaultdict(list)

    async def cog_load(self):
        self.sweep.start()

    async def cog_unload(self):
        self.sweep.cancel()

    # Core

    async def lock(self, channel, host, password: str) -> str:
        async with self.locks[channel.id]:
            guild = channel.guild
            if self.store.record(guild.id, "vclock", channel.id):
                return "That channel is already locked."
            if host.voice is None or host.voice.channel != channel:
                return "Join the voice channel first."
            salt = os.urandom(16)
            digest = await asyncio.to_thread(hash_password, password, salt)
            try:
                fresh = await guild.fetch_channel(channel.id)
                overwrites, before = locked_overwrites(fresh, list(channel.members))
                # Saved first, so a crash part-way can still be undone.
                self.store.save_record(guild.id, "vclock", channel.id, {
                    "host": host.id, "salt": salt.hex(), "hash": digest, "before": before,
                    "waiting": {}})
                await fresh.edit(overwrites=overwrites, reason=f"Voice lock by {host}")
            except discord.HTTPException:
                self.store.delete_record(guild.id, "vclock", channel.id)
                log.warning("Voice lock: could not lock %s", channel.id, exc_info=True)
                return "I couldn't lock it. I need Manage Channels, Manage Roles and Connect there."
        return (f"Locked. People already inside can come back. Others use `/vc join`. "
                f"It unlocks when you leave for more than {HOST_GRACE} seconds.")

    async def unlock(self, channel, reason: str) -> bool:
        async with self.locks[channel.id]:
            guild = channel.guild
            record = self.store.record(guild.id, "vclock", channel.id)
            if record is None:
                return True
            try:
                fresh = await guild.fetch_channel(channel.id)
                await fresh.edit(overwrites=restored_overwrites(fresh, record["before"]),
                                 reason=reason)
            except discord.NotFound:
                pass
            except discord.HTTPException:  # record is kept, so the sweep tries again
                log.warning("Voice lock: could not restore %s", channel.id, exc_info=True)
                return False
            self.store.delete_record(guild.id, "vclock", channel.id)
            return True

    async def enter(self, channel, member, password: str) -> str:
        key, now = (channel.id, member.id), time.monotonic()
        self.tries[key] = [t for t in self.tries[key] if now - t < COOLDOWN]
        if len(self.tries[key]) >= MAX_TRIES:
            return "Too many tries. Wait a minute."
        self.tries[key].append(now)  # counted before checking, so parallel guesses can't slip by
        async with self.locks[channel.id]:
            guild_id = channel.guild.id
            record = self.store.record(guild_id, "vclock", channel.id)
            if record is None:
                return "That channel isn't locked."
            if self.store.isolated(guild_id, member.id):
                return "You can't join voice channels right now."
            digest = await asyncio.to_thread(hash_password, password, bytes.fromhex(record["salt"]))
            if not hmac.compare_digest(digest, record["hash"]):
                return "Wrong password."
            self.tries.pop(key, None)
            overwrite = channel.overwrites_for(member)
            record["before"].setdefault(
                str(member.id), "absent" if overwrite.is_empty() else overwrite.connect)
            record["waiting"][str(member.id)] = time.time()
            self.store.save_record(guild_id, "vclock", channel.id, record)
            overwrite.connect = True
            try:
                await channel.set_permissions(member, overwrite=overwrite,
                                              reason="Correct voice password")
            except discord.HTTPException:
                return "The password is right, but I couldn't let you in. Tell the host."
        return f"You're in. Join {channel.mention} within {UNUSED // 60} minutes."

    async def drop_unused(self, channel) -> None:
        async with self.locks[channel.id]:
            guild = channel.guild
            record = self.store.record(guild.id, "vclock", channel.id)
            for uid, since in list((record or {}).get("waiting", {}).items()):
                if time.time() - since < UNUSED:
                    continue
                target = guild.get_member(int(uid)) or discord.Object(int(uid), type=discord.Member)
                overwrite = channel.overwrites_for(target)
                overwrite.connect = None
                try:
                    await channel.set_permissions(
                        target, overwrite=None if overwrite.is_empty() else overwrite,
                        reason="Voice password access not used")
                except discord.HTTPException:
                    continue
                del record["waiting"][uid]
                self.store.save_record(guild.id, "vclock", channel.id, record)

    def host_present(self, channel, record: dict) -> bool:
        return any(m.id == record["host"] for m in channel.members)

    async def host_left(self, channel) -> None:
        await asyncio.sleep(HOST_GRACE)
        record = self.store.record(channel.guild.id, "vclock", channel.id)
        if record and not self.host_present(channel, record):
            await self.unlock(channel, "Voice lock: host left")

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if before.channel == after.channel:
            return
        if after.channel:
            record = self.store.record(member.guild.id, "vclock", after.channel.id)
            if record and record["waiting"].pop(str(member.id), None):
                self.store.save_record(member.guild.id, "vclock", after.channel.id, record)
        if before.channel:
            record = self.store.record(member.guild.id, "vclock", before.channel.id)
            if record and record["host"] == member.id:
                await self.host_left(before.channel)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        self.store.delete_record(channel.guild.id, "vclock", channel.id)

    @tasks.loop(seconds=60)
    async def sweep(self):
        """Catches anything missed, including hosts who left while the bot was off."""
        # Prune stale password-try counters, so members who stop retrying
        # don't keep entries alive forever.
        now = time.monotonic()
        for key in list(self.tries):
            fresh = [t for t in self.tries[key] if now - t < COOLDOWN]
            if fresh:
                self.tries[key] = fresh
            else:
                del self.tries[key]
        for guild in self.bot.guilds:
            for key, record in self.store.records(guild.id, "vclock").items():
                try:
                    channel = guild.get_channel(int(key))
                    if channel is None:
                        self.store.delete_record(guild.id, "vclock", key)
                    elif not self.host_present(channel, record):
                        await self.host_left(channel)
                    else:
                        await self.drop_unused(channel)
                except Exception:
                    log.exception("Voice lock sweep failed for %s", key)

    @sweep.before_loop
    async def before_sweep(self):
        await self.bot.wait_until_ready()

    # Commands are slash-only: a typed password would be visible to the whole channel.

    @app_commands.command(name="lock", description="Lock the voice channel you're in")
    async def lock_command(self, interaction: discord.Interaction):
        channel = interaction.user.voice and interaction.user.voice.channel
        allowed = self.store.config(interaction.guild_id, "voicelock").get("channels", [])
        if channel is None:
            text = "Join a voice channel first."
        elif channel.id not in allowed:
            text = "Locking isn't allowed in that channel. Staff can allow it with `/vc allow`."
        else:
            return await interaction.response.send_modal(PasswordForm(
                "Choose a password", lambda pw: self.lock(channel, interaction.user, pw)))
        await interaction.response.send_message(text, ephemeral=True)

    @app_commands.command(name="join", description="Enter the password for a locked channel")
    async def join(self, interaction: discord.Interaction, channel: VoiceLike):
        if not self.store.record(interaction.guild_id, "vclock", channel.id):
            return await interaction.response.send_message("That channel isn't locked.",
                                                           ephemeral=True)
        await interaction.response.send_modal(PasswordForm(
            "Voice password", lambda pw: self.enter(channel, interaction.user, pw)))

    @app_commands.command(name="unlock", description="Unlock a channel (host or staff)")
    async def unlock_command(self, interaction: discord.Interaction, channel: VoiceLike):
        record = self.store.record(interaction.guild_id, "vclock", channel.id)
        if record is None:
            return await interaction.response.send_message("That channel isn't locked.",
                                                           ephemeral=True)
        if interaction.user.id != record["host"] \
                and not channel.permissions_for(interaction.user).manage_channels:
            return await interaction.response.send_message("Only the host or staff can unlock it.",
                                                           ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        done = await self.unlock(channel, f"Unlocked by {interaction.user}")
        await interaction.followup.send(
            "Unlocked." if done else "I couldn't restore it yet. I'll keep trying.", ephemeral=True)

    @app_commands.command(name="allow", description="Staff: allow or stop locking in a channel")
    async def allow(self, interaction: discord.Interaction, channel: VoiceLike):
        if not interaction.user.guild_permissions.manage_channels:
            return await interaction.response.send_message("You need Manage Channels.",
                                                           ephemeral=True)
        values, _ = toggled(self.store.config(interaction.guild_id, "voicelock")
                            .get("channels", []), channel.id)
        self.store.save_config(interaction.guild_id, "voicelock", channels=values)
        await interaction.response.send_message(f"Lockable channels: {mentions(values, '#')}",
                                                ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(VoiceLock(bot))
