import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from bot import DiscordBot

from cogs.levels import Levels, earned_level
from cogs.onboarding import setup_problems, verify_member
from database.store import Store


class Member:
    def __init__(self, user_id, roles, guild=None, days=0, bot=False):
        self.id, self.roles, self.guild, self.bot = user_id, list(roles), guild, bot
        self.joined_at = datetime.now(timezone.utc) - timedelta(days=days)

    async def add_roles(self, *roles, reason=None):
        self.roles += roles

    async def remove_roles(self, *roles, reason=None):
        self.roles = [r for r in self.roles if r not in roles]


ROLES = {i: NS(id=i) for i in range(1, 7)}  # unverified, verified, level 0/2/5/10
CONFIG = dict(unverified_role=1, verified_role=2, level0_role=3, level2_role=4,
              level5_role=5, level10_role=6)


def setup():
    store = Store(":memory:")
    unittest.addModuleCleanup(store.db.close)
    store.save_settings(1, intro_channel=9, **CONFIG)
    guild = NS(id=1, get_role=ROLES.get, afk_channel=None, voice_channels=[], stage_channels=[])
    return store, guild


def ids(member):
    return sorted(r.id for r in member.roles)


class Rules(unittest.TestCase):
    def test_thresholds(self):
        cases = [((59, 0, False, 0, 0), 0), ((60, 0, False, 0, 0), 2),
                 ((0, 30, False, 30, 0), 0), ((0, 31, True, 30, 0), 2),
                 ((0, 100, False, 0, 13), 0), ((0, 100, False, 0, 14), 5),
                 ((1500, 0, False, 0, 14), 5), ((2999, 0, False, 0, 0), 2),
                 ((3000, 0, False, 0, 0), 10)]
        for args, level in cases:
            self.assertEqual(earned_level(*args), level, args)

    def test_intro_post_is_not_counted_as_after_intro(self):
        store, _ = setup()
        store.track(1, 5)
        store.add_message(1, 5, True)
        store.add_message(1, 5, False)
        self.assertEqual(store.member(1, 5)["since_intro"], 1)


class Roles(unittest.TestCase):
    def run_update(self, start, voice):
        store, guild = setup()
        store.track(1, 5)
        for _ in range(voice):
            store.add_voice_minute(1, 5)
        member = Member(5, [ROLES[i] for i in start], guild)
        asyncio.run(Levels(NS(store=store)).update_roles(member))
        return ids(member)

    def test_new_level_replaces_lower(self):
        self.assertEqual(self.run_update([2, 3], 60), [2, 4])

    def test_never_lowers(self):
        self.assertEqual(self.run_update([2, 6], 60), [2, 6])

    def test_voice_needs_two_people_outside_afk(self):
        store, guild = setup()
        for user in (5, 6, 7):
            store.track(1, user)
        afk = NS(members=[Member(5, []), Member(6, [])])
        alone = NS(members=[Member(7, []), Member(8, [], bot=True)])
        guild.afk_channel, guild.voice_channels = afk, [afk, alone]
        cog = Levels(NS(store=store))
        asyncio.run(cog.count_voice_minute(guild))
        guild.afk_channel = None
        asyncio.run(cog.count_voice_minute(guild))
        self.assertEqual([store.member(1, u)["voice_minutes"] for u in (5, 6, 7)], [1, 1, 0])


class Verify(unittest.TestCase):
    def test_swaps_unverified_for_verified_and_keeps_level0(self):
        store, guild = setup()
        member = Member(5, [ROLES[1], ROLES[3]], guild)
        interaction = NS(client=NS(store=store), guild_id=1, guild=guild, user=member,
                         response=NS(send_message=AsyncMock()))
        asyncio.run(verify_member(interaction))
        self.assertEqual(ids(member), [2, 3])
        self.assertTrue(interaction.response.send_message.call_args.kwargs["ephemeral"])


class Status(unittest.TestCase):
    def guild(self, assignable=True):
        return NS(me=NS(guild_permissions=NS(manage_roles=True)), get_channel=lambda i: NS(),
                  get_role=lambda i: NS(is_assignable=lambda: assignable))

    def test_reports_nothing_when_ready(self):
        self.assertEqual(setup_problems(self.guild(), dict(CONFIG, intro_channel=9)), [])

    def test_reports_missing_intro_and_role_order(self):
        problems = setup_problems(self.guild(False), dict(CONFIG, intro_channel=None))
        self.assertEqual(len(problems), 7)


class Template(unittest.TestCase):
    def test_every_cog_loads_and_help_lists_them(self):
        async def run():
            bot = DiscordBot()
            bot.store = Store(":memory:")
            try:
                await bot.load_cogs()
                for name in bot.cogs:
                    self.assertIsNotNone(bot.get_cog(name))
                self.assertEqual(len(bot.cogs), 10)
                cog_names = {
                    path.stem
                    for path in (Path(__file__).resolve().parent.parent / "cogs").glob("*.py")
                }
                self.assertEqual(set(bot.cogs), cog_names)
                context = NS(author=NS(id=1), send=AsyncMock())
                bot.is_owner = AsyncMock(return_value=False)
                await bot.get_cog("general").help.callback(bot.get_cog("general"), context)
                names = [f.name for f in context.send.call_args.kwargs["embed"].fields]
                self.assertIn("Onboarding", names)
            finally:
                for extension in list(bot.extensions):
                    await bot.unload_extension(extension)
                bot.store.db.close()
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
