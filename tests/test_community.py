import os
import re
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import discord
from discord.ext import commands

from cogs.serverlog import pack
from fake_discord import BOT, GUILD, OWNER, STAFF, FakeDiscord, overwrite
from helpers import parse_duration

VIEW, CONNECT = 1024, 1 << 20


class Case(unittest.IsolatedAsyncioTestCase):
    extensions = ()

    async def asyncSetUp(self):
        self.d = await FakeDiscord().start(*self.extensions)
        self.addAsyncCleanup(self.d.stop)
        self.guild, self.store = self.d.guild, self.d.bot.store

    def cog(self, name):
        return self.d.bot.get_cog(name)

    async def run_text(self, uid, text, wait=0.05, channel=31):
        # Mentions need full-length IDs, so the short test IDs are sent as names.
        prefix = f"<@{BOT}> "
        head, text = (prefix, text[len(prefix):]) if text.startswith(prefix) else ("", text)
        text = re.sub(r"<@(\d+)>", r"user\1", text)
        text = re.sub(r"<@&(\d+)>", lambda m: self.d.roles[m[1]]["name"], text)
        text = head + re.sub(r"<#(\d+)>", lambda m: self.d.channels[int(m[1])]["name"], text)
        before = len(self.d.texts(channel))
        self.d.say(uid, channel, text)
        await self.d.settle(wait)
        return "\n".join(self.d.texts(channel)[before + 1:])

    def connect(self, cid):
        return {int(o["id"]): (bool(int(o["allow"]) & CONNECT), bool(int(o["deny"]) & CONNECT))
                for o in self.d.channels[cid]["permission_overwrites"]}


class Basics(unittest.TestCase):
    def test_durations(self):
        self.assertEqual([parse_duration(t) for t in ("30m", "8h", "1d12h", "1w")],
                         [1800, 28800, 129600, 604800])
        for bad in ("", "8", "abc", "8h!", "0m", "9999d"):
            with self.assertRaises(commands.BadArgument):
                parse_duration(bad)

    def test_log_batches_fit_discord_limits(self):
        groups = pack([discord.Embed(description="x" * 2500) for _ in range(5)]
                      + [discord.Embed(description="y") for _ in range(25)])
        self.assertEqual(sum(map(len, groups)), 30)
        for group in groups:
            self.assertLessEqual(len(group), 10)
            self.assertLessEqual(sum(map(len, group)), 6000)


class TextCommands(Case):
    extensions = ("camera", "serverlog", "syncguard", "sticky", "voicelock", "temproles", "jail",
                  "channels", "general", "moderation", "levels", "onboarding")

    async def test_text_runs_the_same_command_and_checks_permissions(self):
        await self.run_text(13, "!camera on")
        self.assertFalse(self.store.config(GUILD, "camera"))
        self.assertIn("is on", await self.run_text(STAFF, "!camera on"))
        self.assertIn("is off", await self.run_text(STAFF, f"<@{BOT}> camera off"))

    async def test_every_staff_command_is_gated(self):
        open_to_all = {"channels"}
        for name in ("camera", "serverlog", "syncguard", "sticky", "temproles", "jail", "channels"):
            for command in self.cog(name).walk_commands():
                if command.qualified_name in open_to_all:
                    continue
                self.assertGreaterEqual(len(command.checks), 2, command.qualified_name)

    async def test_unknown_command_is_quiet_and_bad_input_is_explained(self):
        self.assertEqual(await self.run_text(13, "!!! wow"), "")
        await self.run_text(STAFF, "!camera timing 5 0")
        self.assertFalse(self.store.config(GUILD, "camera"))

    async def test_help_fits_in_one_message(self):
        await self.run_text(13, "!help")
        embed = [m for m in self.d.messages.values() if m["embeds"]][-1]["embeds"][0]
        self.assertLessEqual(len(embed["fields"]), 25)
        self.assertLessEqual(max(len(f["value"]) for f in embed["fields"]), 1024)
        self.assertLessEqual(len(discord.Embed.from_dict(embed)), 6000)


class SlashAndButtons(Case):
    extensions = ("camera", "temproles", "jail", "voicelock")

    async def slash(self, uid, name, sub=None, *options):
        options = list(options)
        if sub:
            options = [{"name": sub, "type": 1, "options": options}]
        self.d.interact(uid, 2, {"id": "1", "name": name, "type": 1, "options": options})
        await self.d.settle()
        return str(self.d.replies)

    async def test_slash_checks_permissions_and_replies_privately(self):
        self.assertIn("missing the permission", await self.slash(13, "camera", "on"))
        self.assertFalse(self.store.config(GUILD, "camera"))
        self.assertIn("is on", await self.slash(STAFF, "camera", "on"))
        self.assertIn("'flags': 64", str(self.d.replies))
        self.assertIn("5", await self.slash(STAFF, "camera", "timing",
                                            {"name": "grace", "type": 4, "value": 5},
                                            {"name": "warning", "type": 4, "value": 1}))

    async def test_voice_lock_opens_a_password_form(self):
        self.d.join_voice(13, 33)
        self.assertIn("isn't allowed", await self.slash(13, "vc", "lock"))
        self.store.save_config(GUILD, "voicelock", channels=[33])
        self.assertIn("Choose a password", await self.slash(13, "vc", "lock"))

    async def test_saved_buttons_still_work(self):
        self.store.save_record(GUILD, "rolepanel", "abc123", {"role": 21, "seconds": 0, "swap": 20})
        self.d.interact(14, 3, {"custom_id": "temprole:abc123", "component_type": 2})
        await self.d.settle()
        self.assertEqual(self.d.role_ids(14), [21])
        await self.run_text(STAFF, "!jail setup", 0.2)
        await self.run_text(STAFF, "!cage <@13> <@14>", 0.1)
        match = next(iter(self.store.records(GUILD, "cage")))
        for uid in (13, 14):
            self.d.interact(uid, 3, {"custom_id": f"cage:{match}", "component_type": 2})
            await self.d.settle(0.05)
        self.assertEqual((self.d.role_ids(13), self.d.role_ids(14)), ([20, 21], [21]))
        self.d.interact(13, 3, {"custom_id": "thautism:appeal", "component_type": 2})
        await self.d.settle()
        self.assertIn("for people in jail", str(self.d.replies))


class CameraTests(Case):
    extensions = ("camera",)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.cog("camera").minute = 0.05
        self.store.save_config(GUILD, "camera", enabled=True, channels=[33], grace=1, warning=1)

    def in_voice(self, uid):
        return bool(self.d.voice[uid]["channel_id"])

    async def test_warns_then_disconnects(self):
        self.d.join_voice(13, 33)
        await self.d.settle(0.08)
        self.assertEqual(len(self.d.texts(33)), 1)
        self.assertTrue(self.in_voice(13))
        await self.d.settle(0.08)
        self.assertFalse(self.in_voice(13))
        self.assertEqual(self.cog("camera").timers, {})

    async def test_camera_on_exempt_or_elsewhere_is_left_alone(self):
        self.store.save_config(GUILD, "camera", exempt=[22])
        self.d.join_voice(13, 33)
        self.d.join_voice(STAFF, 33)
        self.d.join_voice(14, 34)
        await self.d.settle(0.08)
        self.d.join_voice(13, 33, video=True)
        await self.d.settle(0.15)
        self.assertTrue(all(map(self.in_voice, (13, STAFF, 14))))
        self.assertEqual(len(self.d.texts(33)), 1)

    async def test_nobody_is_removed_when_discord_or_the_warning_fails(self):
        self.d.fail = lambda m, p: 500 if "voice-states" in p else 0
        self.d.join_voice(13, 33)
        await self.d.settle(0.2)
        self.assertTrue(self.in_voice(13))
        self.d.fail = lambda m, p: 403 if p.endswith("/messages") else 0
        self.d.join_voice(14, 33)
        await self.d.settle(0.2)
        self.assertTrue(self.in_voice(14))

    async def test_zero_grace_is_kept(self):
        self.store.save_config(GUILD, "camera", grace=0)
        self.d.join_voice(13, 33)
        await self.d.settle(0.03)
        self.assertEqual(len(self.d.texts(33)), 1)


class ServerLogTests(Case):
    extensions = ("serverlog",)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.store.save_config(GUILD, "serverlog", channel=35)

    async def lines(self):
        await self.d.settle()
        await self.cog("serverlog").flush.coro(self.cog("serverlog"))
        return [e["title"] + " " + e["description"] for m in self.d.messages.values()
                if m["channel_id"] == "35" for e in m["embeds"]]

    async def test_deletes_edits_voice_and_audit(self):
        mid = self.d.say(13, 31, "original words")
        self.d.event("MESSAGE_UPDATE", self.d.messages[mid] | {
            "guild_id": str(GUILD), "content": "new words",
            "edited_timestamp": "2026-12-26T00:01:00+00:00"})
        self.d.event("MESSAGE_DELETE", {"id": str(mid), "channel_id": "31", "guild_id": str(GUILD)})
        self.d.join_voice(13, 33)
        self.d.event("GUILD_AUDIT_LOG_ENTRY_CREATE", {
            "guild_id": str(GUILD), "id": "77", "user_id": str(STAFF), "target_id": "14",
            "action_type": 22, "reason": "spam"})
        self.d.event("GUILD_AUDIT_LOG_ENTRY_CREATE", {
            "guild_id": str(GUILD), "id": "78", "user_id": str(STAFF), "target_id": "31",
            "action_type": 11, "changes": [{"key": "name", "old_value": "a", "new_value": "b"}]})
        self.d.event("GUILD_AUDIT_LOG_ENTRY_CREATE", {
            "guild_id": str(GUILD), "id": "79", "user_id": str(STAFF), "target_id": "20",
            "action_type": 31, "changes": [
                {"key": "permissions", "old_value": "0", "new_value": "4"}]})
        text = "\n".join(await self.lines())
        for part in ("original words", "new words", "Message deleted", "Joined voice", "Ban",
                     "spam", "user12", "name: a → b", "none → ban_members"):
            self.assertIn(part, text)

    async def test_ignored_channels_and_muted_events(self):
        self.store.save_config(GUILD, "serverlog", ignored=[30], muted=["voice"])
        mid = self.d.say(13, 31, "x")
        self.d.event("MESSAGE_DELETE", {"id": str(mid), "channel_id": "31", "guild_id": str(GUILD)})
        self.d.join_voice(13, 33)
        self.assertEqual(await self.lines(), [])

    async def test_failed_post_does_not_stop_the_log(self):
        self.d.fail = lambda m, p: 500
        self.d.join_voice(13, 33)
        await self.lines()
        self.d.fail = None
        self.d.join_voice(13, None)
        self.assertEqual(len(await self.lines()), 1)


class SyncGuardTests(Case):
    extensions = ("syncguard",)

    async def test_fixes_drift_but_never_opens_a_private_channel(self):
        self.assertIn("1 channel", await self.run_text(STAFF, "!syncguard on"))
        self.d.set_overwrites(31, [overwrite(GUILD, deny=2048)])
        await self.d.settle()
        self.assertEqual(self.d.channels[31]["permission_overwrites"], [])
        await self.cog("syncguard").check_guild(self.guild)
        self.assertEqual(len(self.d.channels[32]["permission_overwrites"]), 1)

    async def test_follows_the_category_and_skips_new_private_and_locked_channels(self):
        await self.run_text(STAFF, "!syncguard on")
        self.d.set_overwrites(30, [overwrite(20, allow=2048)])
        await self.d.settle()
        self.assertEqual(self.d.channels[31]["permission_overwrites"][0]["id"], "20")
        new = self.d.channel(40, "new-private", 0, 30, [overwrite(GUILD, deny=VIEW)])
        self.d.event("CHANNEL_CREATE", new)
        self.store.save_record(GUILD, "vclock", 31, {})
        self.d.set_overwrites(31, [overwrite(GUILD, deny=CONNECT)])
        await self.d.settle()
        await self.cog("syncguard").check_guild(self.guild)
        for cid in (31, 40):
            self.assertEqual(self.d.channels[cid]["permission_overwrites"][0]["id"], str(GUILD))

    async def test_channel_made_private_while_off_stays_private(self):
        await self.run_text(STAFF, "!syncguard on")
        await self.run_text(STAFF, "!syncguard off")
        self.d.set_overwrites(31, [overwrite(GUILD, deny=VIEW)])
        await self.run_text(STAFF, "!syncguard on", channel=35)
        self.assertEqual(len(self.d.channels[31]["permission_overwrites"]), 1)


class StickyTests(Case):
    extensions = ("sticky",)

    async def test_moves_to_the_bottom_once_and_ignores_bots(self):
        cog = self.cog("sticky")
        cog.delay = 0.05
        await self.run_text(STAFF, "!sticky set <#35> Read\nthe rules", 0.05)
        self.assertEqual(self.d.texts(35), ["Read\nthe rules"])
        for word in ("a", "b", "c"):
            self.d.say(13, 35, word)
        await self.d.settle(0.12)
        self.assertEqual(self.d.texts(35), ["a", "b", "c", "Read\nthe rules"])
        calls = len(self.d.calls)
        self.d.say(BOT, 35, "bot post")
        await self.d.settle(0.1)
        self.assertEqual(len(self.d.calls), calls)
        await self.run_text(STAFF, "!sticky remove <#35>")
        self.assertNotIn("Read\nthe rules", self.d.texts(35))

    async def test_old_copy_stays_when_repost_fails(self):
        await self.cog("sticky").save(self.guild.get_channel(35), "hello")
        self.d.fail = lambda m, p: 500 if m == "POST" else 0
        self.assertFalse(await self.cog("sticky").post(self.guild.get_channel(35)))
        self.assertEqual(self.d.texts(35), ["hello"])


class VoiceLockTests(Case):
    extensions = ("voicelock",)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.original = [overwrite(20, allow=CONNECT), overwrite(21, allow=1 << 21)]
        self.d.set_overwrites(33, list(self.original))
        self.d.join_voice(13, 33)
        self.channel = self.guild.get_channel(33)
        self.host, self.guest = self.guild.get_member(13), self.guild.get_member(14)

    async def lock(self):
        return await self.cog("voicelock").lock(self.channel, self.host, "hunter2")

    async def test_lock_enter_and_exact_restore(self):
        self.assertIn("Locked", await self.lock())
        self.assertFalse(self.channel.permissions_for(self.guest).connect)
        self.assertTrue(self.channel.permissions_for(self.host).connect)
        self.assertTrue(self.connect(33)[BOT][0])
        record = str(self.store.record(GUILD, "vclock", 33))
        self.assertNotIn("hunter2", record)
        cog = self.cog("voicelock")
        self.assertEqual(await cog.enter(self.channel, self.guest, "nope"), "Wrong password.")
        self.assertIn("You're in", await cog.enter(self.channel, self.guest, "hunter2"))
        self.assertTrue(self.channel.permissions_for(self.guest).connect)
        self.assertTrue(await cog.unlock(self.channel, "test"))
        key = lambda o: o["id"]
        self.assertEqual(sorted(({k: str(v) for k, v in o.items()} for o in
                                 self.d.channels[33]["permission_overwrites"]), key=key),
                         [{k: str(v) for k, v in o.items()} for o in self.original])

    async def test_five_wrong_guesses_even_in_parallel(self):
        import asyncio
        await self.lock()
        cog = self.cog("voicelock")
        results = await asyncio.gather(*(cog.enter(self.channel, self.guest, "bad")
                                         for _ in range(8)))
        self.assertEqual(results.count("Wrong password."), 5)
        self.assertIn("Too many", await cog.enter(self.channel, self.guest, "hunter2"))

    async def test_failed_restore_is_retried(self):
        await self.lock()
        self.d.fail = lambda m, p: 500 if m == "PATCH" else 0
        self.assertFalse(await self.cog("voicelock").unlock(self.channel, "x"))
        self.assertIsNotNone(self.store.record(GUILD, "vclock", 33))
        self.d.fail = None
        self.assertTrue(await self.cog("voicelock").unlock(self.channel, "x"))

    async def test_unused_access_expires_and_host_leaving_unlocks(self):
        import cogs.voicelock as module
        await self.lock()
        cog = self.cog("voicelock")
        await cog.enter(self.channel, self.guest, "hunter2")
        record = self.store.record(GUILD, "vclock", 33)
        record["waiting"]["14"] = 0
        self.store.save_record(GUILD, "vclock", 33, record)
        await cog.drop_unused(self.channel)
        self.assertFalse(self.channel.permissions_for(self.guest).connect)
        module.HOST_GRACE, old = 0, module.HOST_GRACE
        self.addCleanup(setattr, module, "HOST_GRACE", old)
        self.d.join_voice(13, None)
        await self.d.settle(0.05)
        self.assertIsNone(self.store.record(GUILD, "vclock", 33))
        self.assertTrue(self.channel.permissions_for(self.guest).connect)


class TempRoleTests(Case):
    extensions = ("temproles",)

    async def expire(self):
        for key, r in self.store.records(GUILD, "temprole").items():
            self.store.save_record(GUILD, "temprole", key, r | {"next": 0})
        cog = self.cog("temproles")
        await cog.sweep.coro(cog)

    async def test_give_and_expire_with_swap_and_retry(self):
        cog = self.cog("temproles")
        text = await cog.grant(self.guild.get_member(14), self.guild.get_role(21), 3600,
                               self.guild.get_role(20))
        self.assertIn("until", text)
        self.assertEqual(self.d.role_ids(14), [21])
        self.d.fail = lambda m, p: 500
        await self.expire()
        self.assertEqual(len(self.store.records(GUILD, "temprole")), 1)
        self.d.fail = None
        await self.expire()
        self.assertEqual(self.d.role_ids(14), [20])
        self.assertEqual(self.store.records(GUILD, "temprole"), {})

    async def test_permanent_role_is_not_made_temporary(self):
        await self.run_text(STAFF, "!temprole give <@13> <@&20> 1h")
        await self.expire()
        self.assertIn(20, self.d.role_ids(13))

    async def test_hierarchy_and_risky_panels(self):
        await self.run_text(STAFF, "!temprole give <@14> <@&22> 1h")
        self.assertEqual(self.d.role_ids(14), [20])
        self.assertIn("staff permissions",
                      await self.run_text(STAFF, "!temprole panel <#35> <@&24> forever"))

    async def test_panel_button(self):
        await self.run_text(STAFF, "!temprole panel <#35> <@&21> 8h Pick me")
        self.assertEqual(self.d.texts(35), ["Pick me"])
        panel = next(iter(self.store.records(GUILD, "rolepanel")))
        text = await self.cog("temproles").press(self.guild.get_member(15), panel)
        self.assertIn("until", text)
        self.assertEqual(self.d.role_ids(15), [21])

    async def test_voice_role(self):
        await self.run_text(STAFF, "!temprole voice <#33> <@&21>")
        self.d.join_voice(15, 33)
        await self.d.settle()
        self.assertEqual(self.d.role_ids(15), [21])
        self.d.join_voice(15, 34)
        await self.d.settle()
        self.assertEqual(self.d.role_ids(15), [])


class JailTests(Case):
    extensions = ("jail", "temproles")

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.reply = await self.run_text(STAFF, "!jail setup", 0.2)
        self.config = self.store.config(GUILD, "jail")

    async def tick(self):
        cog = self.cog("jail")
        await cog.timer.coro(cog)
        await self.d.settle()

    async def test_setup_hides_everything_else(self):
        self.assertEqual(self.reply, "Jail is ready.")
        await self.run_text(STAFF, "!jail add <@13> 2h spam")
        self.assertEqual(self.d.role_ids(13), [self.config["role"]])
        member = self.guild.get_member(13)
        seen = [c.id for c in self.guild.channels if c.permissions_for(member).view_channel]
        self.assertEqual(seen, [self.config["channel"]])
        channels = len(self.d.channels)
        await self.run_text(STAFF, "!jail setup", 0.2)
        self.assertEqual(len(self.d.channels), channels)

    async def test_release_returns_roles_and_retries_after_failure(self):
        await self.run_text(STAFF, "!jail add <@13>")
        self.d.fail = lambda m, p: 500 if m == "PATCH" else 0
        await self.run_text(STAFF, "!jail release <@13>")
        self.assertIsNotNone(self.store.isolated(GUILD, 13))
        self.d.fail = None
        await self.tick()
        self.assertEqual(self.d.role_ids(13), [20, 21])
        self.assertIsNone(self.store.isolated(GUILD, 13))

    async def test_lost_reply_never_loses_roles(self):
        self.d.fail = lambda m, p: -500 if m == "PATCH" and "/members/" in p else 0
        await self.run_text(STAFF, "!jail add <@13>")
        self.assertEqual(self.d.role_ids(13), [self.config["role"]])
        self.d.fail = None
        await self.tick()
        self.assertEqual(self.d.role_ids(13), [20, 21])

    async def test_new_roles_wait_and_hand_removal_releases(self):
        await self.run_text(STAFF, "!jail add <@14>")
        self.d.set_roles(14, [self.config["role"], 21])
        await self.d.settle()
        self.assertEqual(self.d.role_ids(14), [self.config["role"]])
        self.d.set_roles(14, [])
        await self.d.settle()
        self.assertEqual(self.d.role_ids(14), [20, 21])

    async def test_rejoin_stays_jailed_and_late_rejoin_gets_roles(self):
        await self.run_text(STAFF, "!jail add <@13> 1h")
        self.d.leave(13)
        self.d.rejoin(13)
        await self.d.settle()
        self.assertEqual(self.d.role_ids(13), [self.config["role"]])
        self.d.leave(13)
        self.store.save_record(GUILD, "isolation", 13,
                               self.store.isolated(GUILD, 13) | {"ends": 1})
        await self.tick()
        self.d.rejoin(13)
        await self.d.settle()
        self.assertEqual(self.d.role_ids(13), [20, 21])

    async def test_who_can_be_jailed(self):
        for target in (OWNER, BOT, STAFF):
            await self.run_text(STAFF, f"!jail add <@{target}>")
        await self.run_text(13, "!jail add <@14>")
        self.assertEqual(self.store.records(GUILD, "isolation"), {})

    async def test_timed_role_that_ends_in_jail_does_not_come_back(self):
        await self.cog("temproles").grant(self.guild.get_member(15), self.guild.get_role(21), 3600)
        await self.run_text(STAFF, "!jail add <@15>")
        key, record = next(iter(self.store.records(GUILD, "temprole").items()))
        await self.cog("temproles").end(self.guild, key, record)
        await self.run_text(STAFF, "!jail release <@15>")
        self.assertEqual(self.d.role_ids(15), [])

    async def test_chat_is_cleared_only_after_it_was_copied(self):
        await self.run_text(STAFF, "!jail add <@13>")
        jail, log = self.config["channel"], self.config["log"]
        self.d.say(13, jail, "let me out")
        self.d.fail = lambda m, p: 500 if m == "POST" and f"/{log}/" in p else 0
        await self.run_text(STAFF, "!jail release <@13>")
        self.assertIn("let me out", self.d.texts(jail))
        self.d.fail = None
        await self.run_text(STAFF, "!jail add <@13>")
        await self.run_text(STAFF, "!jail release <@13>", 0.1)
        self.assertNotIn("let me out", self.d.texts(jail))
        self.assertEqual(len(self.d.texts(jail)), 1)  # the pinned note with the Appeal button
        self.assertTrue(any("let me out" in m.get("file", "") for m in self.d.messages.values()))

    async def test_one_appeal(self):
        await self.run_text(STAFF, "!jail add <@13>")
        cog, member = self.cog("jail"), self.guild.get_member(13)
        self.assertEqual(await cog.appeal(member, "sorry"), "Sent to staff.")
        self.assertIn("already", await cog.appeal(member, "again"))

    async def test_cage_match_until_everyone_agrees(self):
        self.d.join_voice(13, 33)
        self.assertIn("started", await self.run_text(STAFF, "!cage <@13> <@14> shouting", 0.1))
        cage = self.config["cage_channel"]
        self.assertEqual(self.d.role_ids(13), [self.config["cage_role"]])
        self.assertEqual(self.d.voice[13]["channel_id"], str(cage))
        match = next(iter(self.store.records(GUILD, "cage")))
        cog = self.cog("jail")
        self.assertIn("for the people", await cog.agree(self.guild.get_member(15), match))
        self.assertIn("1 more", await cog.agree(self.guild.get_member(13), match))
        self.assertIn("1 more", await cog.agree(self.guild.get_member(13), match))
        await cog.agree(self.guild.get_member(14), match)
        self.assertEqual((self.d.role_ids(13), self.d.role_ids(14)), ([20, 21], [20]))

    async def test_fighter_who_leaves_gets_roles_back_on_return(self):
        await self.run_text(STAFF, "!cage <@13> <@14>", 0.1)
        self.d.leave(13)
        await self.d.settle()
        self.assertEqual(self.d.role_ids(14), [20])
        self.d.rejoin(13)
        await self.d.settle()
        self.assertEqual(self.d.role_ids(13), [20, 21])


class ChannelTests(Case):
    extensions = ("channels",)

    async def test_hidden_channels_stay_hidden_and_text_goes_to_dm(self):
        self.assertEqual(await self.run_text(13, "!channels"), "")
        dm = self.d.texts(9999)[0]
        self.assertIn("<#31>", dm)
        self.assertNotIn("<#32>", dm)
        await self.run_text(13, "!channels export")
        self.assertEqual(len(self.d.texts(9999)), 1)


class Storage(Case):
    async def test_servers_are_separate_and_read_errors_do_not_look_empty(self):
        self.store.save_config(1, "camera", enabled=True)
        self.store.save_config(2, "camera", enabled=False)
        self.assertTrue(self.store.config(1, "camera")["enabled"])
        self.store.db.execute("DROP TABLE feature_config")
        with self.assertRaises(Exception):
            self.store.config(1, "camera")


if __name__ == "__main__":
    unittest.main()
