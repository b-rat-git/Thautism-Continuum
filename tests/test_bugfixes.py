"""Regression tests for the bug-fix batch (spoiler, feedback, purge,
archive, warning IDs, API timeouts)."""

import asyncio
import os
import tempfile
import time
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import aiosqlite
import discord
from discord.ext import commands

import cogs.general as general
import cogs.fun as fun
from cogs.fun import Fun
from cogs.general import General
from cogs.moderation import Moderation
from database import DatabaseManager


def make_general():
    bot = NS(tree=NS(add_command=lambda c: None))
    return General(bot)


def capture_context(channel=None, **attrs):
    ctx = NS(
        send=AsyncMock(),
        author=NS(id=1),
        channel=channel or NS(id=31, purge=AsyncMock(return_value=[]), send=AsyncMock()),
        **attrs,
    )
    return ctx


class SpoilerAttachmentTests(unittest.IsolatedAsyncioTestCase):
    async def test_embeds_the_spoiler_attachment_not_the_last_one(self):
        cog = make_general()
        spoiler = NS(is_spoiler=lambda: True, url="https://spoiler.png")
        plain = NS(is_spoiler=lambda: False, url="https://plain.png")
        message = NS(content="||secret||", attachments=[plain, spoiler])
        interaction = NS(response=NS(send_message=AsyncMock()))
        await cog.remove_spoilers(interaction, message)
        embed = interaction.response.send_message.call_args.kwargs["embed"]
        self.assertEqual(embed.image.url, "https://spoiler.png")


class FeedbackDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, send):
        cog = make_general()
        owner = NS(send=send)
        cog.bot.application_info = AsyncMock(return_value=NS(owner=owner))
        return await cog.deliver_feedback(NS(id=5), "great bot")

    async def test_returns_true_and_dms_owner_on_success(self):
        sent = []

        async def send(embed):
            sent.append(embed)

        self.assertTrue(await self._run(send))
        self.assertEqual(len(sent), 1)

    async def test_returns_false_when_owner_dm_fails(self):
        async def send(embed):
            raise discord.HTTPException(Mock(), "cannot send")

        self.assertFalse(await self._run(send))


class PurgeBoundsTests(unittest.IsolatedAsyncioTestCase):
    async def _purge(self, amount, interaction=None):
        cog = Moderation(bot=None)
        ctx = capture_context()
        ctx.interaction = interaction
        await cog.purge.callback(cog, ctx, amount)
        return ctx

    async def test_rejects_zero_negative_and_over_100(self):
        for amount in (0, -5, 101):
            with self.subTest(amount=amount):
                ctx = await self._purge(amount)
                ctx.channel.purge.assert_not_awaited()
                embed = ctx.send.call_args.kwargs["embed"]
                self.assertIn("between 1 and 100", embed.description)

    async def test_prefix_purge_counts_both_overhead_messages(self):
        ctx = await self._purge(5, interaction=None)
        ctx.channel.purge.assert_awaited_once_with(limit=7)

    async def test_slash_purge_counts_one_overhead_message(self):
        ctx = await self._purge(5, interaction=NS())
        ctx.channel.purge.assert_awaited_once_with(limit=6)


class ArchiveTests(unittest.IsolatedAsyncioTestCase):
    def _cog_and_context(self, history):
        cog = Moderation(bot=None)
        channel = NS(id=31, history=history)
        guild = NS(id=1, __str__=lambda s: "Guild")
        ctx = NS(
            send=AsyncMock(), channel=channel, guild=guild, message=NS(id=99)
        )
        return cog, ctx

    def _recording_mkstemp(self, created):
        real_mkstemp = tempfile.mkstemp

        def recording(*args, **kwargs):
            fd, name = real_mkstemp(*args, **kwargs)
            created.append(name)
            return fd, name

        return recording

    async def test_uses_a_unique_temp_file_and_cleans_up_on_success(self):
        async def history(**kwargs):
            return
            yield  # pragma: no cover - makes history an async generator

        cog, ctx = self._cog_and_context(history)
        created = []
        with patch(
            "cogs.moderation.tempfile.mkstemp", self._recording_mkstemp(created)
        ):
            await cog.archive.callback(cog, ctx, 5)
        log_file = created[0]
        # unique per call, not the shared "{channel_id}.log"
        self.assertNotEqual(f"{ctx.channel.id}.log", os.path.basename(log_file))
        self.assertFalse(os.path.exists(log_file))

    async def test_removes_the_temp_file_when_history_fails(self):
        async def history(**kwargs):
            raise RuntimeError("history failed")
            yield  # pragma: no cover

        cog, ctx = self._cog_and_context(history)
        created = []
        with patch(
            "cogs.moderation.tempfile.mkstemp", self._recording_mkstemp(created)
        ):
            with self.assertRaises(RuntimeError):
                await cog.archive.callback(cog, ctx, 5)
        self.assertFalse(os.path.exists(created[0]))


class WarningIdTests(unittest.IsolatedAsyncioTestCase):
    async def _manager(self):
        db = await aiosqlite.connect(":memory:")
        unittest.addModuleCleanup(db.close)
        with open("database/schema.sql", encoding="utf-8") as f:
            await db.executescript(f.read())
        return DatabaseManager(connection=db), db

    async def test_concurrent_warnings_get_distinct_ids(self):
        manager, _ = await self._manager()
        ids = await asyncio.gather(
            manager.add_warn(1, 2, 3, "a"), manager.add_warn(1, 2, 3, "b")
        )
        self.assertEqual(sorted(ids), [1, 2])

    async def test_schema_rejects_duplicate_ids_per_user(self):
        manager, db = await self._manager()
        await manager.add_warn(1, 2, 3, "first")
        with self.assertRaises(aiosqlite.IntegrityError):
            await db.execute(
                "INSERT INTO warns(id, user_id, server_id, moderator_id, reason)"
                " VALUES (1, 1, 2, 3, 'duplicate')"
            )
            await db.commit()


class ApiTimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, module, callback):
        class FailingGet:
            async def __aenter__(self):
                raise asyncio.TimeoutError()

            async def __aexit__(self, *exc):
                return False

        class FakeSession:
            def __init__(self):
                self.get = lambda *a, **kw: FailingGet()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        with patch.object(module.aiohttp, "ClientSession", FakeSession):
            ctx = capture_context()
            await callback(ctx)
            return ctx

    async def test_bitcoin_reports_error_on_timeout(self):
        cog = make_general()
        ctx = await self._run(general, lambda ctx: cog.bitcoin.callback(cog, ctx))
        embed = ctx.send.call_args.kwargs["embed"]
        self.assertEqual(embed.title, "Error!")

    async def test_randomfact_reports_error_on_timeout(self):
        cog = Fun(bot=None)
        ctx = await self._run(fun, lambda ctx: cog.randomfact.callback(cog, ctx))
        embed = ctx.send.call_args.kwargs["embed"]
        self.assertEqual(embed.title, "Error!")


class LovenseMentionForms(unittest.TestCase):
    """Bug fix: nickname mentions (<@!123>) must be accepted like <@123>."""

    def _run_sync(self, mention):
        from tests.test_lovense_commands import LovenseCommands

        helper = LovenseCommands()
        bot = helper.make_bot()
        message = helper.make_message()
        asyncio.run(bot.handle_lovense_command(message, ["sync", mention, "12", "8"]))
        return bot, message

    def test_sync_accepts_legacy_mention_form(self):
        bot, message = self._run_sync("<@2>")
        bot._lovense_request.assert_awaited_once()
        message.reply.assert_awaited_once()

    def test_sync_accepts_nickname_mention_form(self):
        bot, message = self._run_sync("<@!2>")
        bot._lovense_request.assert_awaited_once()
        message.reply.assert_awaited_once()


class LovenseRouting(unittest.TestCase):
    """Bug fix: the !lovense interception must not shadow the succubus cog."""

    def _bot_and_helper(self):
        from tests.test_lovense_commands import LovenseCommands

        helper = LovenseCommands()
        bot = helper.make_bot()
        bot._lovense_request = AsyncMock(
            return_value={"data": {"toys": "{}"}}
        )
        bot.process_commands = AsyncMock()
        return bot, helper

    def _send(self, bot, helper, content):
        message = helper.make_message()
        message.content = content
        asyncio.run(bot.on_message(message))
        return message

    def test_only_the_three_subcommands_are_intercepted(self):
        bot, helper = self._bot_and_helper()
        for content in ("!lovensepair", "!lovensestatus", "!lovense"):
            with self.subTest(content=content):
                message = self._send(bot, helper, content)
                bot.process_commands.assert_any_await(message)
        bot.process_commands.reset_mock()
        self._send(bot, helper, "!lovense test")
        bot.process_commands.assert_not_awaited()

    def test_non_json_lovense_reply_reports_failure_instead_of_crashing(self):
        from tests.test_lovense_commands import LovenseCommands

        helper = LovenseCommands()
        bot = helper.make_bot()
        bot._lovense_request = AsyncMock(side_effect=ValueError("bad json"))
        message = helper.make_message()
        asyncio.run(bot.handle_lovense_command(message, ["stop"]))
        message.reply.assert_awaited_once()
        self.assertIn("Couldn't reach", message.reply.await_args.args[0])


if __name__ == "__main__":
    unittest.main()


class HardeningTests(unittest.IsolatedAsyncioTestCase):
    async def test_button_script_needs_a_label(self):
        from core.embeds import ScriptError, render

        with self.assertRaises(ScriptError):
            render("{button: danger}")
        with self.assertRaises(ScriptError):
            render("{button: link: Go}")

    async def test_sync_and_unsync_reject_guild_scope_in_a_dm(self):
        from cogs.owner import Owner

        cog = Owner(NS(tree=NS(add_command=lambda c: None)))
        for name in ("sync", "unsync"):
            command = getattr(cog, name)
            tree = NS(clear_commands=Mock(), sync=AsyncMock())
            ctx = NS(send=AsyncMock(), guild=None, bot=NS(tree=tree))
            await command.callback(cog, ctx, "guild")
            with self.subTest(command=name):
                ctx.send.assert_awaited_once()
                tree.clear_commands.assert_not_called()
                tree.sync.assert_not_awaited()

    async def test_serverinfo_only_works_in_a_server(self):
        cog = make_general()
        checks = cog.serverinfo.checks
        self.assertTrue(checks)
        with self.assertRaises(commands.NoPrivateMessage):
            for check in checks:
                result = check(NS(guild=None))
                if asyncio.isawaitable(result):
                    await result


class FeedbackModalTests(unittest.IsolatedAsyncioTestCase):
    async def test_form_has_a_timeout_and_defers_on_submit(self):
        from cogs.general import FeedbackForm

        form = FeedbackForm()
        self.assertIsNotNone(form.timeout)
        interaction = NS(response=NS(defer=AsyncMock()))
        await form.on_submit(interaction)
        interaction.response.defer.assert_awaited_once()

    async def test_dismissed_modal_is_silent(self):
        cog = make_general()
        modal = NS(wait=AsyncMock(return_value=False))  # never sets .interaction
        interaction = NS(
            response=NS(send_modal=AsyncMock()),
            followup=NS(send=AsyncMock()),
        )
        with patch.object(general, "FeedbackForm", return_value=modal):
            await cog.feedback._callback(cog, interaction)
        interaction.followup.send.assert_not_awaited()

    async def test_submitted_feedback_replies_over_followup(self):
        cog = make_general()
        submitted = NS(user=NS(id=1), followup=NS(send=AsyncMock()))
        modal = NS(
            wait=AsyncMock(return_value=True),
            interaction=submitted,
            answer="great bot",
        )
        interaction = NS(response=NS(send_modal=AsyncMock()))
        with patch.object(general, "FeedbackForm", return_value=modal), patch.object(
            cog, "deliver_feedback", AsyncMock(return_value=True)
        ):
            await cog.feedback._callback(cog, interaction)
        submitted.followup.send.assert_awaited_once()
        interaction.response.send_modal.assert_awaited_once_with(modal)


class PolishTests(unittest.IsolatedAsyncioTestCase):
    async def _db(self):
        db = await aiosqlite.connect(":memory:")
        unittest.addModuleCleanup(db.close)
        with open("database/schema.sql", encoding="utf-8") as f:
            await db.executescript(f.read())
        return DatabaseManager(connection=db)

    async def test_remove_warn_reports_missing_warning(self):
        manager = await self._db()
        total = await manager.remove_warn(1, 1, 1)
        self.assertIsNone(total)

    async def test_remove_warn_still_counts_remaining_warnings(self):
        manager = await self._db()
        await manager.add_warn(2, 3, 1, "first")  # user 2, server 3
        await manager.add_warn(2, 3, 1, "second")
        total = await manager.remove_warn(1, 2, 3)
        self.assertEqual(total, 1)

    async def test_missing_warning_command_replies_with_error(self):
        cog = Moderation(bot=None)
        cog.bot = NS(database=NS(remove_warn=AsyncMock(return_value=None)))
        user = NS(id=2)
        ctx = capture_context()
        ctx.guild = NS(id=1, get_member=Mock(return_value=None), fetch_member=AsyncMock())
        await cog.warning_remove.callback(cog, ctx, user, 1)
        ctx.send.assert_awaited_once()
        self.assertIn("no warning", ctx.send.call_args.kwargs["embed"].description)

    async def test_coinflip_ignores_other_members_clicks(self):
        view = fun.Choice(1)
        other = NS(user=NS(id=2), response=NS(send_message=AsyncMock()))
        self.assertFalse(await view.interaction_check(other))
        owner = NS(user=NS(id=1))
        self.assertTrue(await view.interaction_check(owner))

    async def test_coinflip_reports_a_missing_pick_instead_of_none(self):
        cog = Fun(bot=None)
        message = NS(edit=AsyncMock())
        expired = NS(wait=AsyncMock(return_value=True), value=None)  # never clicked
        ctx = capture_context()
        ctx.author = NS(id=1)
        with patch.object(fun, "Choice", return_value=expired):
            ctx.send = AsyncMock(return_value=message)
            await cog.coinflip.callback(cog, ctx)
        message.edit.assert_awaited_once()
        embed = message.edit.call_args.kwargs["embed"]
        self.assertIn("didn't pick", embed.description)

    async def test_voicelock_sweep_prunes_stale_tries(self):
        import cogs
        import cogs.voicelock as voicelock

        # The fake-Discord suite re-execs cogs.* via load_extension; undo
        # this import afterwards so it doesn't end up with two module
        # objects (one patched by tests, one actually running).
        self.addCleanup(sys.modules.pop, "cogs.voicelock", None)
        self.addCleanup(delattr, cogs, "voicelock")

        cog = voicelock.VoiceLock(NS(store=None, guilds=[]))
        now = time.monotonic()
        cog.tries[(31, 2)] = [now - voicelock.COOLDOWN - 60]
        cog.tries[(31, 3)] = [now]
        await cog.sweep.coro(cog)
        self.assertNotIn((31, 2), cog.tries)
        self.assertIn((31, 3), cog.tries)
