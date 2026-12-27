"""Timed roles, self-serve role buttons, and roles held only while in a voice channel."""
import logging
import secrets
import time
from typing import Optional

import discord
from discord.ext import commands, tasks

from helpers import RISKY, parse_duration, reply, role_problem, staff

log = logging.getLogger("discord_bot")
VoiceLike = discord.VoiceChannel | discord.StageChannel


def key_for(member_id: int, role_id: int) -> str:
    return f"{member_id}:{role_id}"


class RoleButton(discord.ui.DynamicItem[discord.ui.Button], template=r"temprole:(?P<id>[0-9a-f]+)"):
    """Works after a restart, because the rule is looked up from the button's ID."""

    def __init__(self, panel_id: str, text: str = "Get role"):
        self.panel_id = panel_id
        super().__init__(discord.ui.Button(label=text, style=discord.ButtonStyle.primary,
                                           custom_id=f"temprole:{panel_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["id"], item.label or "Get role")

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        cog = interaction.client.get_cog("temproles")
        text = await cog.press(interaction.user, self.panel_id) if cog else "That's off right now."
        await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


class TempRoles(commands.Cog, name="temproles"):
    def __init__(self, bot):
        self.bot = bot
        self.store = bot.store

    async def cog_load(self):
        self.bot.add_dynamic_items(RoleButton)
        self.sweep.start()

    async def cog_unload(self):
        self.bot.remove_dynamic_items(RoleButton)
        self.sweep.cancel()

    async def grant(self, member, role, seconds: int, swap=None) -> str:
        guild_id, key = member.guild.id, key_for(member.id, role.id)
        old = self.store.record(guild_id, "temprole", key)
        if old is None and role in member.roles:
            return "They already have that role permanently, so I left it alone."
        swap_id = (old or {}).get("swap") or (swap.id if swap and swap in member.roles else None)
        ends = int(time.time() + seconds)
        # Saved first, so the role can never be given without an end time.
        self.store.save_record(guild_id, "temprole", key, {
            "user": member.id, "role": role.id, "ends": ends, "fails": 0, "next": ends,
            "swap": swap_id})
        try:
            await member.add_roles(role, reason="Timed role")
            if swap and swap in member.roles:
                await member.remove_roles(swap, reason=f"Swapped for {role.name}")
        except discord.HTTPException:
            if old is None:
                # Let the sweep undo whatever part went through.
                record = self.store.record(guild_id, "temprole", key)
                self.store.save_record(guild_id, "temprole", key, record | {"next": 0, "ends": 0})
            return f"I couldn't change that role. Check my role is above {role.mention}."
        return f"{role.mention} given until <t:{ends}:f>."

    async def end(self, guild, key: str, record: dict) -> bool:
        """Remove an expired role and give back the one it replaced."""
        role, swap = guild.get_role(record["role"]), guild.get_role(record.get("swap") or 0)
        try:
            member = guild.get_member(record["user"]) or await guild.fetch_member(record["user"])
            held = self.store.isolated(guild.id, member.id)
            if held:  # jailed: change what they will get back instead
                roles = [r for r in held["roles"] if r != record["role"]]
                if swap and swap.id not in roles:
                    roles.append(swap.id)
                self.store.save_record(guild.id, "isolation", member.id, held | {"roles": roles})
            else:
                if swap and swap not in member.roles:
                    await member.add_roles(swap, reason="Timed role ended")
                if role and role in member.roles:
                    await member.remove_roles(role, reason="Timed role ended")
        except discord.NotFound:
            pass  # they left, and Discord dropped the role with them
        except discord.HTTPException:
            fails = record["fails"] + 1
            if fails in (1, 10):
                log.warning("Timed roles: could not end %s in %s. Retrying.", key, guild.id)
            self.store.save_record(guild.id, "temprole", key, record | {
                "fails": fails, "next": time.time() + min(3600, 30 * 2 ** min(fails, 7))})
            return False
        self.store.delete_record(guild.id, "temprole", key)
        return True

    @tasks.loop(seconds=30)
    async def sweep(self):
        for guild in self.bot.guilds:
            for key, record in self.store.records(guild.id, "temprole").items():
                if record["next"] <= time.time():
                    try:
                        await self.end(guild, key, record)
                    except Exception:
                        log.exception("Timed roles: %s failed", key)

    @sweep.before_loop
    async def before_sweep(self):
        await self.bot.wait_until_ready()

    async def press(self, member, panel_id: str) -> str:
        panel = self.store.record(member.guild.id, "rolepanel", panel_id)
        role = panel and member.guild.get_role(panel["role"])
        if role is None:
            return "This button isn't in use any more."
        if self.store.isolated(member.guild.id, member.id):
            return "You can't change roles right now."
        if any(getattr(role.permissions, name) for name in RISKY):
            return "That role now has staff permissions, so I won't hand it out."
        current = self.store.record(member.guild.id, "temprole", key_for(member.id, role.id))
        if current and role in member.roles:
            return f"You have {role.mention} until <t:{current['ends']}:f>."
        if role in member.roles:
            return f"You already have {role.mention}."
        swap = member.guild.get_role(panel.get("swap") or 0)
        if panel["seconds"]:
            return await self.grant(member, role, panel["seconds"], swap)
        try:
            await member.add_roles(role, reason="Role button")
            if swap and swap in member.roles:
                await member.remove_roles(swap, reason=f"Swapped for {role.name}")
        except discord.HTTPException:
            return "I couldn't change your roles. Please tell a moderator."
        return f"You now have {role.mention}."

    # Roles held only while in voice

    async def match_voice_role(self, member) -> None:
        rules = self.store.config(member.guild.id, "voiceroles").get("rules", {})
        if not rules or member.bot or self.store.isolated(member.guild.id, member.id):
            return
        here = str(member.voice.channel.id) if member.voice and member.voice.channel else None
        want = rules.get(here)
        managed = set(rules.values())
        held = {role.id for role in member.roles}
        try:
            if want and want not in held and (role := member.guild.get_role(want)):
                await member.add_roles(role, reason="Joined voice")
            extra = [r for r in member.roles if r.id in managed and r.id != want]
            if extra:
                await member.remove_roles(*extra, reason="Left voice")
        except discord.HTTPException:
            log.warning("Voice role: could not update %s", member.id)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if before.channel != after.channel:
            await self.match_voice_role(member)

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            managed = set(self.store.config(guild.id, "voiceroles").get("rules", {}).values())
            for member in guild.members if managed else []:
                if member.voice or any(r.id in managed for r in member.roles):
                    await self.match_voice_role(member)

    # Commands

    @commands.hybrid_group(name="temprole", description="Timed roles", fallback="list")
    @staff(manage_roles=True)
    async def temprole(self, ctx: commands.Context):
        rows = sorted(self.store.records(ctx.guild.id, "temprole").values(), key=lambda r: r["ends"])
        await reply(ctx, "\n".join(f"<@{r['user']}> <@&{r['role']}> until <t:{r['ends']}:f>"
                                   for r in rows[:25]) or "No timed roles are active.")

    @temprole.command(name="give", description="Give a role that ends by itself, like 8h or 7d")
    @staff(manage_roles=True)
    async def give(self, ctx: commands.Context, member: discord.Member, role: discord.Role,
                   duration: str):
        seconds = parse_duration(duration)
        problem = role_problem(ctx.author, role)
        if self.store.isolated(ctx.guild.id, member.id):
            problem = "They're in jail or a cage match. Do it after release."
        await ctx.defer(ephemeral=True)
        await reply(ctx, problem or await self.grant(member, role, seconds))

    @temprole.command(name="end", description="End someone's timed role now")
    @staff(manage_roles=True)
    async def end_now(self, ctx: commands.Context, member: discord.Member, role: discord.Role):
        key = key_for(member.id, role.id)
        record = self.store.record(ctx.guild.id, "temprole", key)
        problem = role_problem(ctx.author, role) or (None if record else "That isn't a timed role.")
        await ctx.defer(ephemeral=True)
        if problem is None:
            problem = "Ended." if await self.end(ctx.guild, key, record) else \
                "I couldn't remove it yet. I'll keep trying."
        await reply(ctx, problem)

    @temprole.command(name="panel", description="Post a button that gives members a role")
    @staff(manage_roles=True)
    async def panel(self, ctx: commands.Context, channel: discord.TextChannel, role: discord.Role,
                    duration: str = "forever", replaces: Optional[discord.Role] = None, *,
                    text: commands.Range[str, 1, 1500] = "Press the button to get this role."):
        seconds = 0 if duration.lower() == "forever" else parse_duration(duration)
        problem = role_problem(ctx.author, role) or \
            (role_problem(ctx.author, replaces) if replaces else None)
        if replaces == role:
            problem = "Pick two different roles."
        if any(getattr(role.permissions, name) for name in RISKY):
            problem = "That role has staff permissions, so it can't be self-serve."
        if not channel.permissions_for(ctx.author).send_messages:
            problem = "You can't post in that channel."
        if problem:
            return await reply(ctx, problem)
        panel_id = secrets.token_hex(6)
        view = discord.ui.View(timeout=None)
        view.add_item(RoleButton(panel_id, role.name[:80]))
        self.store.save_record(ctx.guild.id, "rolepanel", panel_id, {
            "role": role.id, "seconds": seconds, "swap": replaces.id if replaces else None})
        try:
            await channel.send(text, view=view, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            self.store.delete_record(ctx.guild.id, "rolepanel", panel_id)
            return await reply(ctx, f"I can't post in {channel.mention}.")
        await reply(ctx, "Posted. Delete the message to retire the button.")

    @temprole.command(name="voice", description="Role held only while in a voice channel")
    @staff(manage_roles=True)
    async def voice(self, ctx: commands.Context, channel: VoiceLike, role: discord.Role = None):
        """Leave the role empty to stop."""
        rules = dict(self.store.config(ctx.guild.id, "voiceroles").get("rules", {}))
        problem = role_problem(ctx.author, role) if role else None
        if problem:
            return await reply(ctx, problem)
        rules.pop(str(channel.id), None)
        if role:
            rules[str(channel.id)] = role.id
        self.store.save_config(ctx.guild.id, "voiceroles", rules=rules)
        await reply(ctx, f"{channel.mention} gives {role.mention} while people are in it. Use a "
                         "role nobody holds otherwise, because leaving removes it." if role
                    else f"{channel.mention} no longer gives a role.")


async def setup(bot) -> None:
    await bot.add_cog(TempRoles(bot))
