import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from cogs.moderation import Moderation


def make_cog(words=("banana",), action="kick", guild_id=1, log_channel=8):
    config = {
        "guild_id": guild_id,
        "moderation": {"blacklisted_words": list(words),
                       "action_on_blacklisted_word": action,
                       "log_channel": log_channel},
    }
    return Moderation(NS(server_config=config))


def make_message(content, *, guild_id=1, admin=False, bot=False, with_log=True):
    log_channel = NS(send=AsyncMock())
    member = NS(id=5, bot=bot, mention="<@5>",
                guild_permissions=NS(administrator=admin),
                kick=AsyncMock())
    channel = NS(id=7, mention="<#7>")
    guild = NS(id=guild_id, get_channel=lambda i: log_channel if i == 8 and with_log else None)
    return NS(content=content, author=member, channel=channel, guild=guild,
              delete=AsyncMock())


class Blacklist(unittest.TestCase):
    def test_blacklisted_word_kicks_and_logs(self):
        cog = make_cog()
        message = make_message("you are a BANANA")
        asyncio.run(cog.on_message(message))
        message.author.kick.assert_awaited_once()
        message.delete.assert_awaited_once()
        self.assertTrue(message.guild.get_channel(8).send.await_count >= 1)

    def test_clean_message_is_ignored(self):
        cog = make_cog()
        message = make_message("nice server")
        asyncio.run(cog.on_message(message))
        message.author.kick.assert_not_awaited()

    def test_admins_and_bots_are_exempt(self):
        cog = make_cog()
        message = make_message("banana", admin=True)
        asyncio.run(cog.on_message(message))
        message.author.kick.assert_not_awaited()
        message = make_message("banana", bot=True)
        asyncio.run(cog.on_message(message))
        message.author.kick.assert_not_awaited()

    def test_other_guilds_and_empty_configs_are_ignored(self):
        cog = make_cog(guild_id=1)
        message = make_message("banana", guild_id=2)
        asyncio.run(cog.on_message(message))
        message.author.kick.assert_not_awaited()
        cog = make_cog(words=())
        message = make_message("banana")
        asyncio.run(cog.on_message(message))
        message.author.kick.assert_not_awaited()

    def test_missing_log_channel_does_not_block_the_kick(self):
        cog = make_cog()
        message = make_message("banana", with_log=False)
        asyncio.run(cog.on_message(message))
        message.author.kick.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
