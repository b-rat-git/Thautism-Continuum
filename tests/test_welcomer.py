import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from cogs.welcomer import Welcomer, member_variables
from database.store import Store

GUILD_ID = 1


def make_config(**welcomer):
    return {"guild_id": GUILD_ID, "welcomer": welcomer or {
        "welcome_channel": 11,
        "random_messages": {"join": ["Welcome %mention%!"], "leave": []},
        "welcome_button": {"label": "Say hi", "channel": 11,
                           "message": "%clickUserMention% welcomes %userMention%"},
        "unboost_message": "Bye %mention%, level %guildLevel% for %guildMemberCount%.",
        "unboost_channel": 11,
        "boost": {"role": 3, "channel": 12, "message": "Thanks %mention%!"},
        "options": {"delete_welcome_message": True},
    }}


class Channel:
    def __init__(self, id):
        self.id, self.sent, self.send = id, [], AsyncMock(side_effect=self._send)

    async def _send(self, **kwargs):
        message = NS(id=len(self.sent) + 1, delete=AsyncMock(), **kwargs)
        self.sent.append(message)
        return message


class Member:
    def __init__(self, id=5, bot=False, premium_since=None, roles=(), mention=None):
        self.id, self.bot, self.premium_since = id, bot, premium_since
        self.name, self.roles = f"member{id}", list(roles)
        self.mention = mention or f"<@{id}>"
        self.display_avatar = NS(url=f"avatar{id}")
        self.guild = NS(id=GUILD_ID, member_count=42, premium_tier=2,
                        get_channel=lambda i: None)
        self.add_roles = AsyncMock()

    def __str__(self):
        return f"member{self.id}"


def make_cog(config, store=None):
    bot = NS(server_config=config, get_cog=lambda name: None, add_view=lambda v: None,
             store=store if store is not None else Store(":memory:"))
    cog = Welcomer(bot)
    return cog


class Join(unittest.TestCase):
    def test_posts_a_random_welcome_to_the_configured_channel(self):
        cog = make_cog(make_config())
        channel = Channel(11)
        guild = NS(id=GUILD_ID, member_count=42, premium_tier=2,
                    get_channel=lambda i: channel if i == 11 else None)
        member = Member()
        member.guild = guild
        asyncio.run(cog.on_member_join(member))
        self.assertEqual(len(channel.sent), 1)
        self.assertIn("<@5>", channel.sent[0].content)
        self.assertIn(cog.welcomed[channel.sent[0].id][0].id, [member.id])

    def test_silent_without_a_config_or_channel(self):
        cog = make_cog({})
        asyncio.run(cog.on_member_join(Member()))  # no config: no error, no post
        cog = make_cog(make_config(welcome_channel=99))
        asyncio.run(cog.on_member_join(Member()))  # channel missing: no error

    def test_bots_are_not_welcomed(self):
        cog = make_cog(make_config())
        member = Member(bot=True)
        member.guild = NS(id=GUILD_ID, member_count=42, premium_tier=2, get_channel=lambda i: Channel(11))
        asyncio.run(cog.on_member_join(member))
        self.assertEqual(member.guild.get_channel(11).sent, [])


class SayHi(unittest.TestCase):
    def test_welcome_carries_the_button_and_clicking_posts_the_message(self):
        from cogs.welcomer import say_hi
        cog = make_cog(make_config())
        channel = Channel(11)
        member = Member()
        member.guild = NS(id=GUILD_ID, member_count=42, premium_tier=2,
                          get_channel=lambda i: channel)
        asyncio.run(cog.on_member_join(member))
        message = channel.sent[0]
        self.assertIsNotNone(message.view)
        clicker = Member(id=6)
        clicker.guild = member.guild
        # Only the cog's real registered name may resolve — "Welcomer" must not.
        interaction = NS(client=NS(get_cog=lambda name: cog if name == "welcomer" else None),
                         guild=member.guild, user=clicker, message=message)
        asyncio.run(say_hi(interaction))
        self.assertEqual(len(channel.sent), 2)
        self.assertEqual(channel.sent[1].content, "<@6> welcomes <@5>")

    def test_say_hi_survives_a_restart(self):
        from cogs.welcomer import say_hi
        store = Store(":memory:")
        cog = make_cog(make_config(), store=store)
        channel = Channel(11)
        member = Member()
        guild = NS(id=GUILD_ID, member_count=42, premium_tier=2,
                   get_channel=lambda i: channel,
                   get_member=lambda i: member if i == member.id else None)
        member.guild = guild
        asyncio.run(cog.on_member_join(member))
        message = channel.sent[0]

        # Restart: a fresh cog with the same persisted store, nothing in memory.
        restarted = make_cog(make_config(), store=store)
        self.assertEqual(len(restarted.welcomed), 0)
        clicker = Member(id=6)
        clicker.guild = guild
        interaction = NS(client=NS(get_cog=lambda name: restarted if name == "welcomer" else None),
                         guild=guild, user=clicker, message=message)
        asyncio.run(say_hi(interaction))
        self.assertEqual(len(channel.sent), 2)
        self.assertEqual(channel.sent[1].content, "<@6> welcomes <@5>")

    def test_say_hi_is_silent_when_neither_memory_nor_store_knows_the_message(self):
        from cogs.welcomer import say_hi
        cog = make_cog(make_config())
        channel = Channel(11)
        clicker = Member(id=6)
        clicker.guild = NS(id=GUILD_ID, get_channel=lambda i: channel, get_member=lambda i: None)
        interaction = NS(client=NS(get_cog=lambda name: cog if name == "welcomer" else None),
                         guild=clicker.guild, user=clicker,
                         message=NS(id=999, view=None))
        asyncio.run(say_hi(interaction))
        self.assertEqual(len(channel.sent), 0)


class Leave(unittest.TestCase):
    def joined(self):
        cog = make_cog(make_config())
        channel = Channel(11)
        guild = NS(id=GUILD_ID, member_count=42, premium_tier=2, get_channel=lambda i: channel)
        member = Member()
        member.guild = guild
        asyncio.run(cog.on_member_join(member))
        return cog, channel, member

    def test_deletes_the_welcome_message_when_configured(self):
        cog, channel, member = self.joined()
        asyncio.run(cog.on_member_remove(member))
        self.assertEqual(len(cog.welcomed), 0)
        channel.sent[0].delete.assert_awaited_once()

    def test_keeps_the_message_when_not_configured(self):
        cog, channel, member = self.joined()
        cog.config()["options"]["delete_welcome_message"] = False
        asyncio.run(cog.on_member_remove(member))
        channel.sent[0].delete.assert_not_awaited()


class Boost(unittest.TestCase):
    def test_boost_posts_the_message_and_gives_the_role(self):
        cog = make_cog(make_config())
        role = NS(id=3)
        boost_channel = Channel(12)
        guild = NS(id=GUILD_ID, member_count=42, premium_tier=2,
                   get_channel=lambda i: boost_channel if i == 12 else None,
                   get_role=lambda i: role if i == 3 else None)
        before = Member(premium_since=None)
        after = Member(premium_since="now")
        for member in (before, after):
            member.guild = guild
        asyncio.run(cog.on_member_update(before, after))
        self.assertEqual(len(boost_channel.sent), 1)
        self.assertIn("Thanks <@5>!", boost_channel.sent[0].content)
        after.add_roles.assert_awaited_once()

    def test_unboost_posts_the_message(self):
        config = make_config()
        cog = make_cog(config)
        channel = Channel(11)
        guild = NS(id=GUILD_ID, member_count=42, premium_tier=2, get_channel=lambda i: channel, get_role=lambda i: None)
        before = Member(premium_since="now")
        after = Member(premium_since=None)
        for member in (before, after):
            member.guild = guild
        asyncio.run(cog.on_member_update(before, after))
        self.assertEqual(len(channel.sent), 1)
        self.assertIn("level 2 for 42", channel.sent[0].content)

    def test_no_event_when_premium_since_is_unchanged(self):
        cog = make_cog(make_config())
        guild = NS(id=GUILD_ID, member_count=42, premium_tier=2, get_channel=lambda i: Channel(11), get_role=lambda i: None)
        before = after = Member(premium_since="now")
        before.guild = after.guild = guild
        asyncio.run(cog.on_member_update(before, after))
        self.assertEqual(guild.get_channel(11).sent, [])


class Variables(unittest.TestCase):
    def test_member_variables(self):
        member = Member()
        variables = member_variables(member)
        self.assertEqual(variables["user.mention"], "<@5>")
        self.assertEqual(variables["user.tag"], "member5")
        self.assertEqual(variables["guild.member_count"], "42")
        self.assertEqual(variables["guild.boost_level"], "2")


if __name__ == "__main__":
    unittest.main()
