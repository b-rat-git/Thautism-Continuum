import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from bot import DiscordBot


class LovenseCommands(unittest.TestCase):
    def make_bot(self):
        bot = DiscordBot()
        bot.lovense_domain = "remote.example"
        bot.lovense_port = 34567
        bot.lovense_allowed_user_ids = frozenset({1, 2})
        bot._lovense_request = AsyncMock()
        return bot

    def make_message(self, same_voice=True):
        voice_channel = NS(id=10)
        other_channel = NS(id=11)
        author = NS(id=1, bot=False, voice=NS(channel=voice_channel))
        target = NS(
            id=2,
            bot=False,
            voice=NS(channel=voice_channel if same_voice else other_channel),
        )
        message = NS(
            content="!lovense test",
            author=author,
            mentions=[target],
            guild=NS(),
            reply=AsyncMock(),
        )
        return message

    def test_sync_sends_one_broadcast_command_after_voice_check(self):
        bot = self.make_bot()
        message = self.make_message()
        asyncio.run(bot.handle_lovense_command(message, ["sync", "<@2>", "12", "8"]))
        bot._lovense_request.assert_awaited_once_with(
            {
                "command": "Function",
                "action": "Vibrate:12",
                "timeSec": 8,
                "stopPrevious": 1,
                "apiVer": 1,
            }
        )
        self.assertNotIn("toy", bot._lovense_request.await_args.args[0])

    def test_sync_rejects_tagged_member_outside_voice_channel(self):
        bot = self.make_bot()
        message = self.make_message(same_voice=False)
        asyncio.run(bot.handle_lovense_command(message, ["sync", "<@2>", "12"]))
        bot._lovense_request.assert_not_awaited()
        message.reply.assert_awaited_once()

    def test_commands_require_allowlisted_users(self):
        bot = self.make_bot()
        message = self.make_message()
        message.author.id = 99
        asyncio.run(bot.handle_lovense_command(message, ["test"]))
        bot._lovense_request.assert_not_awaited()
        message.reply.assert_awaited_once()

    def test_test_and_stop_commands_use_documented_api_requests(self):
        bot = self.make_bot()
        bot._lovense_request = AsyncMock(
            return_value={"data": {"toys": '{"toy-a": {}, "toy-b": {}}'}}
        )
        test_message = self.make_message()
        asyncio.run(bot.on_message(test_message))
        bot._lovense_request.assert_awaited_once_with({"command": "GetToys"})
        self.assertIn("2 toy(s)", test_message.reply.await_args.args[0])

        bot._lovense_request.reset_mock()
        stop_message = self.make_message()
        asyncio.run(bot.handle_lovense_command(stop_message, ["stop"]))
        bot._lovense_request.assert_awaited_once_with(
            {
                "command": "Function",
                "action": "Stop",
                "timeSec": 0,
                "apiVer": 1,
            }
        )
