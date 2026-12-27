"""Jail and Cage Match: hold members in one place, then give every role back.

One saved record per held member lists the roles to return. It is written before
any role is removed and deleted only after the roles are back.
"""
import asyncio
import io
import logging
import secrets
import time
from collections import defaultdict
from typing import Optional

import discord
from discord.ext import commands, tasks

from helpers import NO_PINGS, parse_duration, reply, staff

log = logging.getLogger("discord_bot")
KEEP_AWAY = 30 * 86400
HIDDEN = {"view_channel": False, "connect": False, "send_messages": False}


def target_problem(author, member, me) -> str | None:
    if member.bot:
        return "I can't hold bots."
    if member == author:
        return "You can't do that to yourself."
    if member.id == member.guild.owner_id or member.guild_permissions.administrator:
        return f"{member.mention} is an administrator, so channel locks wouldn't hold them."
    if author.id != member.guild.owner_id and member.top_role >= author.top_role:
        return f"{member.mention} is not below you in the role list."
    if member.top_role >= me.top_role:
        return f"Drag my role above {member.mention}'s highest role."
    return None


class AppealForm(discord.ui.Modal, title="Appeal"):
    text = discord.ui.TextInput(label="What should staff know?", style=discord.TextStyle.long,
                                max_length=1500)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(
            await interaction.client.get_cog("jail").appeal(interaction.user, self.text.value),
            ephemeral=True)


class AppealView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Appeal", style=discord.ButtonStyle.secondary,
                       custom_id="thautism:appeal")
    async def appeal(self, interaction: discord.Interaction, button):
        held = interaction.client.store.isolated(interaction.guild_id, interaction.user.id)
        if not held or held["mode"] != "jail":
            return await interaction.response.send_message("This is for people in jail.",
                                                           ephemeral=True)
        await interaction.response.send_modal(AppealForm())


class AgreeButton(discord.ui.DynamicItem[discord.ui.Button], template=r"cage:(?P<id>[0-9a-f]+)"):
    def __init__(self, match_id: str):
        self.match_id = match_id
        super().__init__(discord.ui.Button(label="We're done", style=discord.ButtonStyle.success,
                                           custom_id=f"cage:{match_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["id"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        text = await interaction.client.get_cog("jail").agree(interaction.user, self.match_id)
        await interaction.followup.send(text, ephemeral=True)


class Jail(commands.Cog, name="jail"):
    def __init__(self, bot):
        self.bot = bot
        self.store = bot.store
        self.locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def cog_load(self):
        self.bot.add_view(AppealView())
        self.bot.add_dynamic_items(AgreeButton)
        self.timer.start()
        self.lock_sweep.start()

    async def cog_unload(self):
        self.bot.remove_dynamic_items(AgreeButton)
        self.timer.cancel()
        self.lock_sweep.cancel()

    def config(self, guild) -> dict:
        return self.store.config(guild.id, "jail")

    def hold_role(self, guild, mode: str):
        return guild.get_role(self.config(guild).get("role" if mode == "jail" else "cage_role") or 0)

    async def note(self, guild, text: str, **kwargs) -> bool:
        channel = guild.get_channel(self.config(guild).get("log") or 0)
        try:
            if channel:
                await channel.send(text[:2000], allowed_mentions=NO_PINGS, **kwargs)
                return True
        except discord.HTTPException:
            log.warning("Jail: could not post in the jail log of %s", guild.id)
        return False

    # Holding and releasing. Callers must have the guild lock.

    async def strip(self, member, record: dict) -> bool:
        """Save every removable role, then swap them all for the holding role in one step."""
        guild = member.guild
        role = self.hold_role(guild, record["mode"])
        if role is None:
            return False
        removable = [r for r in member.roles if r.is_assignable() and r != role]
        # Voice-channel roles come back by themselves, so they are not saved.
        voice = self.store.config(guild.id, "voiceroles").get("rules", {}).values()
        record["roles"] = list(dict.fromkeys(
            [*record["roles"], *(r.id for r in removable if r.id not in voice)]))
        self.store.save_record(guild.id, "isolation", member.id, record)
        keep = [r for r in member.roles if r not in removable and r != guild.default_role]
        if role not in keep:
            keep.append(role)
        await member.edit(roles=keep, reason=f"{record['mode'].capitalize()}: {record['reason']}"[:500])
        return True

    async def hold(self, member, record: dict) -> str | None:
        """Returns a problem, or None when the member is held."""
        guild_id = member.guild.id
        if self.store.isolated(guild_id, member.id):
            return f"{member.mention} is already in jail or a cage match."
        try:
            if await self.strip(member, record):
                return None
        except discord.HTTPException as error:
            log.warning("Jail: could not hold %s", member.id, exc_info=True)
            if not isinstance(error, (discord.Forbidden, discord.NotFound)):
                # Discord may have applied it anyway. The timer puts the roles back.
                self.store.save_record(guild_id, "isolation", member.id, record | {"due": True})
                return f"Discord had a problem, so I'm undoing the hold on {member.mention}."
        self.store.delete_record(guild_id, "isolation", member.id)
        return f"I couldn't change {member.mention}'s roles. Check Manage Roles and my role order."

    async def release(self, guild, user_id: int, reason: str) -> str:
        """Give the roles back. On failure the record stays and the timer retries."""
        record = self.store.isolated(guild.id, user_id)
        if record is None:
            return "They aren't being held."
        # Marked first, so a failed or interrupted release is always picked up again.
        record["due"] = True
        self.store.save_record(guild.id, "isolation", user_id, record)
        member = guild.get_member(user_id)
        if member is None:
            return "They're not in the server. They'll get their roles back if they rejoin."
        hold = {self.config(guild).get("role"), self.config(guild).get("cage_role")}
        current = [r for r in member.roles if r.id not in hold and r != guild.default_role]
        back, stuck = [], []
        for role_id in record["roles"]:
            role = guild.get_role(role_id)
            if role and role not in current and role.id not in hold:
                (back if role.is_assignable() else stuck).append(role)
        try:
            await member.edit(roles=[*current, *back], reason=reason[:500])
        except discord.HTTPException:
            log.warning("Jail: could not release %s. Retrying.", user_id, exc_info=True)
            return f"I couldn't give <@{user_id}> their roles back yet. I'll keep trying."
        self.store.delete_record(guild.id, "isolation", user_id)
        extra = f" I couldn't return: {', '.join(r.name for r in stuck)}." if stuck else ""
        await self.note(guild, f"Released <@{user_id}>. {reason}.{extra}")
        if record["mode"] == "jail":
            await self.archive_chat(guild)
        return f"Released <@{user_id}>.{extra}"

    async def archive_chat(self, guild) -> None:
        """When jail is empty, copy its chat to the log, then clear only what was copied."""
        if any(r["mode"] == "jail" for r in self.store.records(guild.id, "isolation").values()):
            return
        channel = guild.get_channel(self.config(guild).get("channel") or 0)
        if channel is None or not self.bot.intents.message_content:
            return  # without message text the copy would be blank, so keep the original
        try:
            messages = [m async for m in channel.history(limit=1000, oldest_first=True)
                        if m.author != guild.me]
            if not messages:
                return
            lines = [f"[{m.created_at:%Y-%m-%d %H:%M} UTC] {m.author} ({m.author.id}): {m.content}"
                     + "".join(f" [file: {a.filename}]" for a in m.attachments) for m in messages]
            file = discord.File(io.BytesIO("\n".join(lines).encode()), "jail-chat.txt")
            if not await self.note(guild, "Jail chat:", file=file):
                return
            copied = {m.id for m in messages}
            await channel.purge(limit=1000, check=lambda m: m.id in copied,
                                reason="Copied to the jail log")
        except discord.HTTPException:
            log.warning("Jail: could not archive chat in %s", guild.id, exc_info=True)

    async def appeal(self, member, text: str) -> str:
        async with self.locks[member.guild.id]:
            record = self.store.isolated(member.guild.id, member.id)
            if not record or record["mode"] != "jail":
                return "You're not in jail."
            if record.get("appealed"):
                return "Staff already have your appeal."
            quoted = "> " + text.replace("\n", "\n> ")
            if not await self.note(member.guild, f"**Appeal** from {member.mention}\n{quoted}\n"
                                                 "To let them out: `/jail release`"):
                return "I couldn't reach staff. Please message a moderator."
            self.store.save_record(member.guild.id, "isolation", member.id,
                                   record | {"appealed": True})
            return "Sent to staff."

    # Cage Match

    async def start_match(self, guild, author, members: list, reason: str) -> str:
        members = list({m.id: m for m in members}.values())
        if not 2 <= len(members) <= 4:
            return "Pick 2 to 4 different people."
        async with self.locks[guild.id]:
            channel = guild.get_channel(self.config(guild).get("cage_channel") or 0)
            if channel is None or self.hold_role(guild, "cage") is None:
                return "Run `/jail setup` first."
            for m in members:
                problem = target_problem(author, m, guild.me)
                if self.store.isolated(guild.id, m.id):
                    problem = f"{m.mention} is already being held."
                if problem:
                    return problem
            match_id = secrets.token_hex(6)
            self.store.save_record(guild.id, "cage", match_id,
                                   {"fighters": [m.id for m in members], "agreed": []})
            for m in members:
                problem = await self.hold(m, {"mode": "cage", "roles": [], "reason": reason,
                                              "by": author.id, "ends": None, "match": match_id})
                if problem:
                    await self.finish_match(guild, match_id, "Could not start")
                    return problem
            for m in members:
                if m.voice:
                    await self.move(m, channel)
            view = discord.ui.View(timeout=None)
            view.add_item(AgreeButton(match_id))
            try:
                await channel.send(
                    " ".join(m.mention for m in members) + "\nTalk it out here. When everyone "
                    "presses the button, you all get your roles back.", view=view,
                    allowed_mentions=discord.AllowedMentions(users=True))
            except discord.HTTPException:
                await self.finish_match(guild, match_id, "Could not post the button")
                return "I couldn't post in the cage, so I let everyone go."
            await self.note(guild, f"Cage match `{match_id}`: {' '.join(m.mention for m in members)}"
                                   f" by {author.mention}. Reason: {reason}")
            return f"Cage match started in {channel.mention}."

    async def move(self, member, channel) -> None:
        try:
            await member.move_to(channel, reason="Cage match")
        except discord.HTTPException:
            log.warning("Cage: could not move %s", member.id)

    async def finish_match(self, guild, match_id: str, reason: str) -> list[str]:
        match = self.store.record(guild.id, "cage", match_id)
        if match is None:
            return []
        results = []
        for user_id in match["fighters"]:
            held = self.store.isolated(guild.id, user_id)
            if held and held.get("match") == match_id:
                results.append(await self.release(guild, user_id, reason))
        self.store.delete_record(guild.id, "cage", match_id)
        return results

    async def agree(self, member, match_id: str) -> str:
        guild = member.guild
        async with self.locks[guild.id]:
            match = self.store.record(guild.id, "cage", match_id)
            if match is None:
                return "That match is over."
            if member.id not in match["fighters"]:
                return "This button is for the people in the match."
            if member.id not in match["agreed"]:
                match["agreed"].append(member.id)
                self.store.save_record(guild.id, "cage", match_id, match)
            left = len(match["fighters"]) - len(match["agreed"])
            if left:
                return f"Noted. Waiting for {left} more."
            return "\n".join(await self.finish_match(guild, match_id, "Everyone agreed"))

    # Keeping people held

    @commands.Cog.listener()
    async def on_member_update(self, before, after):
        if before.roles == after.roles or not self.store.isolated(after.guild.id, after.id):
            return
        async with self.locks[after.guild.id]:
            record = self.store.isolated(after.guild.id, after.id)
            member = after.guild.get_member(after.id)
            if not record or record.get("due") or member is None:
                return
            role = self.hold_role(after.guild, record["mode"])
            if role is None:
                return
            if role in before.roles and role not in member.roles:
                # Staff took the role off by hand: treat it as a release.
                if record["mode"] == "cage":
                    await self.finish_match(after.guild, record["match"], "Cage role was removed")
                else:
                    await self.release(after.guild, after.id, "Jail role was removed by hand")
            elif any(r.is_assignable() and r != role for r in member.roles):
                try:
                    await self.strip(member, record)  # new roles wait until release
                except discord.HTTPException:
                    log.warning("Jail: could not hold new roles for %s", after.id)

    @commands.Cog.listener()
    async def on_member_join(self, member):
        async with self.locks[member.guild.id]:
            record = self.store.isolated(member.guild.id, member.id)
            if record is None:
                return
            if record.get("due"):
                await self.release(member.guild, member.id, "Rejoined after their time was up")
                return
            try:
                await self.strip(member, record)
                await self.note(member.guild, f"{member.mention} rejoined and is still in jail.")
            except discord.HTTPException:
                log.warning("Jail: could not hold %s after rejoin", member.id)

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        async with self.locks[member.guild.id]:
            record = self.store.isolated(member.guild.id, member.id)
            if record and record["mode"] == "cage" and record.get("match"):
                await self.finish_match(member.guild, record["match"], "Someone left the server")

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if after.channel is None or before.channel == after.channel:
            return
        record = self.store.isolated(member.guild.id, member.id)
        if record and record["mode"] == "cage" and not record.get("due"):
            cage = member.guild.get_channel(self.config(member.guild).get("cage_channel") or 0)
            if cage and after.channel != cage:
                await self.move(member, cage)

    @tasks.loop(seconds=30)
    async def timer(self):
        for guild in self.bot.guilds:
            for key, record in self.store.records(guild.id, "isolation").items():
                try:
                    async with self.locks[guild.id]:
                        await self.check_time(guild, int(key))
                except Exception:
                    log.exception("Jail timer failed for %s", key)

    async def check_time(self, guild, user_id: int) -> None:
        record = self.store.isolated(guild.id, user_id)
        if record is None:
            return
        now = time.time()
        over = record.get("ends") and record["ends"] <= now
        if not (over or record.get("due")):
            return
        if guild.get_member(user_id) is None:
            since = record.setdefault("away_since", now)
            if now - since > KEEP_AWAY:
                self.store.delete_record(guild.id, "isolation", user_id)
            else:
                self.store.save_record(guild.id, "isolation", user_id, record | {"due": True})
            return
        await self.release(guild, user_id, "Time is up" if over else "Finishing an earlier release")

    # Locking the holding roles out of every other channel

    async def lock_channel(self, channel) -> bool:
        config = self.config(channel.guild)
        own = {config.get(k) for k in ("category", "channel", "log", "cage_channel")}
        if channel.id in own:
            return True
        for key in ("role", "cage_role"):
            role = channel.guild.get_role(config.get(key) or 0)
            if role is None:
                continue
            overwrite = channel.overwrites_for(role)
            if all(getattr(overwrite, name) is False for name in HIDDEN):
                continue
            overwrite.update(**HIDDEN)
            try:
                await channel.set_permissions(role, overwrite=overwrite, reason="Jail lock")
            except discord.HTTPException:
                return False
        return True

    async def lock_guild(self, guild) -> list:
        """Categories first, so synced channels stay equal to them. Returns channels that failed."""
        if not self.config(guild).get("role"):
            return []
        ordered = sorted(guild.channels, key=lambda c: not isinstance(c, discord.CategoryChannel))
        return [c for c in ordered if not await self.lock_channel(c)]

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        await self.lock_channel(channel)

    @tasks.loop(minutes=5)
    async def lock_sweep(self):
        for guild in self.bot.guilds:
            try:
                await self.lock_guild(guild)
            except Exception:
                log.exception("Jail lock sweep failed for %s", guild.id)

    @timer.before_loop
    @lock_sweep.before_loop
    async def before_loops(self):
        await self.bot.wait_until_ready()

    async def build(self, guild, staff_role) -> None:
        """Create whatever is missing. Safe to run again."""
        config = self.config(guild)
        Allow = discord.PermissionOverwrite
        me, everyone = guild.me, guild.default_role

        def save(**values):
            config.update(self.store.save_config(guild.id, "jail", **values))

        if staff_role:
            save(staff=staff_role.id)
        staff_role = staff_role or guild.get_role(config.get("staff") or 0)
        for key, name in (("role", "Jailed"), ("cage_role", "Cage Match")):
            if guild.get_role(config.get(key) or 0) is None:
                save(**{key: (await guild.create_role(
                    name=name, permissions=discord.Permissions.none(), reason="Jail setup")).id})
        jailed, caged = guild.get_role(config["role"]), guild.get_role(config["cage_role"])
        jailed = jailed or next(r for r in await guild.fetch_roles() if r.id == config["role"])
        caged = caged or next(r for r in await guild.fetch_roles() if r.id == config["cage_role"])

        private = {everyone: Allow(view_channel=False),
                   me: Allow(view_channel=True, send_messages=True, connect=True,
                             manage_messages=True, read_message_history=True, embed_links=True,
                             attach_files=True)}
        if staff_role:
            private[staff_role] = Allow(view_channel=True, send_messages=True, connect=True,
                                        speak=True, read_message_history=True)
        jail_perms = private | {jailed: Allow(view_channel=True, send_messages=True,
                                              read_message_history=True)}
        cage_perms = private | {caged: Allow(view_channel=True, connect=True, speak=True,
                                             send_messages=True, read_message_history=True)}
        category = guild.get_channel(config.get("category") or 0)
        if category is None:
            category = await guild.create_category("jail", overwrites=private, reason="Jail setup")
            save(category=category.id)
        if guild.get_channel(config.get("channel") or 0) is None:
            channel = await guild.create_text_channel("jail", category=category,
                                                      overwrites=jail_perms, reason="Jail setup")
            save(channel=channel.id)
            message = await channel.send("You're here while staff sort something out. Your roles "
                                         "are saved and come back when you're released. If you "
                                         "think this is wrong, send one appeal.", view=AppealView())
            await message.pin()
        if guild.get_channel(config.get("log") or 0) is None:
            save(log=(await guild.create_text_channel("jail-log", category=category,
                                                      overwrites=private, reason="Jail setup")).id)
        if guild.get_channel(config.get("cage_channel") or 0) is None:
            save(cage_channel=(await guild.create_voice_channel(
                "cage match", category=category, overwrites=cage_perms, reason="Jail setup")).id)

    # Commands

    @commands.hybrid_group(name="jail", description="Hold a member in one channel", fallback="list")
    @staff(moderate_members=True)
    async def jail(self, ctx: commands.Context):
        lines = []
        for key, r in self.store.records(ctx.guild.id, "isolation").items():
            state = "waiting to get roles back" if r.get("due") else \
                f"until <t:{int(r['ends'])}:f>" if r.get("ends") else "until released"
            lines.append(f"<@{key}> ({r['mode']}) {state}. {r['reason'][:80]}")
        await reply(ctx, "\n".join(lines[:20]) or "Nobody is being held.")

    @jail.command(name="setup", description="Create or repair the jail roles and channels")
    @staff(manage_guild=True)
    async def setup_command(self, ctx: commands.Context, staff_role: discord.Role = None):
        needs = [n for n in ("manage_roles", "manage_channels", "move_members", "manage_messages")
                 if not getattr(ctx.guild.me.guild_permissions, n)]
        if needs:
            return await reply(ctx, f"I need: {', '.join(needs).replace('_', ' ')}.")
        await ctx.defer(ephemeral=True)
        async with self.locks[ctx.guild.id]:
            try:
                await self.build(ctx.guild, staff_role)
            except discord.HTTPException as error:
                return await reply(ctx, f"Setup stopped: {error.text or error}. Fix that and run "
                                        "it again.")
            failed = await self.lock_guild(ctx.guild)
        await reply(ctx, "Jail is ready." if not failed else
                    "Jail is set up, but I can't lock these channels, so held members may still "
                    f"see them: {' '.join(c.mention for c in failed[:30])}")

    @jail.command(name="add", description="Jail a member, for a time like 2h or 'open'")
    @staff(moderate_members=True)
    async def add(self, ctx: commands.Context, member: discord.Member, duration: str = "open", *,
                  reason: commands.Range[str, 1, 400] = "No reason given"):
        seconds = None if duration.lower() == "open" else parse_duration(duration)
        problem = target_problem(ctx.author, member, ctx.guild.me)
        if self.hold_role(ctx.guild, "jail") is None:
            problem = "Run `/jail setup` first."
        if problem:
            return await reply(ctx, problem)
        await ctx.defer(ephemeral=True)
        ends = int(time.time() + seconds) if seconds else None
        async with self.locks[ctx.guild.id]:
            problem = await self.hold(member, {"mode": "jail", "roles": [], "reason": reason,
                                               "by": ctx.author.id, "ends": ends})
            if problem:
                return await reply(ctx, problem)
            if member.voice:
                try:
                    await member.move_to(None, reason="Jailed")
                except discord.HTTPException:
                    log.warning("Jail: could not disconnect %s", member.id)
            until = f"until <t:{ends}:f>" if ends else "until released"
            await self.note(ctx.guild, f"{ctx.author.mention} jailed {member.mention} {until}. "
                                       f"Reason: {reason}")
        await reply(ctx, f"{member.mention} is in jail {until}.")

    @jail.command(name="release", description="Release a member and give their roles back")
    @staff(moderate_members=True)
    async def release_command(self, ctx: commands.Context, user: discord.User):
        await ctx.defer(ephemeral=True)
        async with self.locks[ctx.guild.id]:
            record = self.store.isolated(ctx.guild.id, user.id)
            if user.id == ctx.author.id:
                text = "You can't release yourself."
            elif record and record["mode"] == "cage":
                text = "\n".join(await self.finish_match(ctx.guild, record["match"],
                                                         f"Ended by {ctx.author}")) \
                    or await self.release(ctx.guild, user.id, f"Ended by {ctx.author}")
            else:
                text = await self.release(ctx.guild, user.id, f"By {ctx.author}")
        await reply(ctx, text)

    @commands.hybrid_command(name="cage", description="Put 2 to 4 members in a cage match")
    @staff(moderate_members=True)
    async def cage(self, ctx: commands.Context, first: discord.Member, second: discord.Member,
                   third: Optional[discord.Member] = None,
                   fourth: Optional[discord.Member] = None, *,
                   reason: commands.Range[str, 1, 400] = "Sort it out"):
        await ctx.defer(ephemeral=True)
        members = [m for m in (first, second, third, fourth) if m]
        await reply(ctx, await self.start_match(ctx.guild, ctx.author, members, reason))


async def setup(bot) -> None:
    await bot.add_cog(Jail(bot))
