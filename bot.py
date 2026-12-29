"""
Copyright © Krypton 2019-Present - https://github.com/kkrypt0nn (https://krypton.ninja)
Description:
🐍 A simple template to start to code your own and personalized Discord bot in Python

Version: 6.6.0

Modified for Thautism-Continuum.
"""

import asyncio
import json
import logging
import os
import platform
import random
import re
import sys

import aiohttp
import aiosqlite
import discord
from discord.ext import commands, tasks
from discord.ext.commands import Context
from dotenv import load_dotenv

from core import server_config
from database import DatabaseManager
from database.store import Store

load_dotenv()

"""
Setup bot intents (events restrictions)
For more information about intents, please go to the following websites:
https://discordpy.readthedocs.io/en/latest/intents.html
https://discordpy.readthedocs.io/en/latest/intents.html#privileged-intents


Default Intents:
intents.bans = True
intents.dm_messages = True
intents.dm_reactions = True
intents.dm_typing = True
intents.emojis = True
intents.emojis_and_stickers = True
intents.guild_messages = True
intents.guild_reactions = True
intents.guild_scheduled_events = True
intents.guild_typing = True
intents.guilds = True
intents.integrations = True
intents.invites = True
intents.messages = True # `message_content` is required to get the content of the messages
intents.reactions = True
intents.typing = True
intents.voice_states = True
intents.webhooks = True

Privileged Intents (Needs to be enabled on developer portal of Discord), please use them only if you need them:
intents.members = True
intents.message_content = True
intents.presences = True
"""

intents = discord.Intents.default()
intents.members = True  # join roles and level roles

# Needed for !text commands and for message text in the server log. Set MESSAGE_CONTENT=0
# in .env to run without it; "@bot command" and slash commands still work.
intents.message_content = os.getenv("MESSAGE_CONTENT", "1") != "0"

# Setup both of the loggers


class LoggingFormatter(logging.Formatter):
    # Colors
    black = "\x1b[30m"
    red = "\x1b[31m"
    green = "\x1b[32m"
    yellow = "\x1b[33m"
    blue = "\x1b[34m"
    gray = "\x1b[38m"
    # Styles
    reset = "\x1b[0m"
    bold = "\x1b[1m"

    COLORS = {
        logging.DEBUG: gray + bold,
        logging.INFO: blue + bold,
        logging.WARNING: yellow + bold,
        logging.ERROR: red,
        logging.CRITICAL: red + bold,
    }

    def format(self, record):
        log_color = self.COLORS[record.levelno]
        format = "(black){asctime}(reset) (levelcolor){levelname:<8}(reset) (green){name}(reset) {message}"
        format = format.replace("(black)", self.black + self.bold)
        format = format.replace("(reset)", self.reset)
        format = format.replace("(levelcolor)", log_color)
        format = format.replace("(green)", self.green + self.bold)
        formatter = logging.Formatter(format, "%Y-%m-%d %H:%M:%S", style="{")
        return formatter.format(record)


logger = logging.getLogger("discord_bot")
logger.setLevel(logging.INFO)

# Console handler
console_handler = logging.StreamHandler()
console_handler.setFormatter(LoggingFormatter())
# File handler
file_handler = logging.FileHandler(filename="discord.log", encoding="utf-8", mode="w")
file_handler_formatter = logging.Formatter(
    "[{asctime}] [{levelname:<8}] {name}: {message}", "%Y-%m-%d %H:%M:%S", style="{"
)
file_handler.setFormatter(file_handler_formatter)

# Add the handlers
logger.addHandler(console_handler)
logger.addHandler(file_handler)


class DiscordBot(commands.Bot):
    def __init__(self) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned_or(os.getenv("PREFIX") or "!"),
            intents=intents,
            help_command=None,
            max_messages=10_000,  # how far back the server log can show deleted text
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False),
        )
        """
        This creates custom bot variables so that we can access these variables in cogs more easily.

        For example, The logger is available using the following code:
        - self.logger # In this class
        - bot.logger # In this file
        - self.bot.logger # In cogs
        """
        self.logger = logger
        self.database = None
        self.bot_prefix = os.getenv("PREFIX") or "!"
        self.store = Store()
        # Seed unset per-guild settings from data/server_config.json, so a
        # fresh database starts out configured from the first start.
        seeded = server_config.seed_from_file(self.store)
        if seeded:
            self.logger.info("Seeded %d settings from data/server_config.json", len(seeded))
        # The full config, for cogs that read texts, channels and rules from it.
        self.server_config = server_config.load_or_empty()
        self.invite_link = os.getenv("INVITE_LINK")
        # Lovense Standard API — see https://developers.lovense.com/
        # LOVENSE_ALLOWED_USER_IDS is a comma-separated list of Discord IDs.
        self.lovense_domain = os.getenv("LOVENSE_DOMAIN")
        try:
            self.lovense_port = int(os.getenv("LOVENSE_PORT") or 0)
        except ValueError:
            self.lovense_port = 0
        self.lovense_allowed_user_ids = frozenset(
            int(uid.strip())
            for uid in os.getenv("LOVENSE_ALLOWED_USER_IDS", "").split(",")
            if uid.strip().isdigit()
        )

    # Matches both mention forms Discord emits: <@123> and <@!123>.
    LOVENSE_MENTION = re.compile(r"^<@!?(\d+)>$")

    async def _lovense_request(self, payload: dict) -> dict:
        """
        POST one command to the Lovense Standard API and return its JSON reply.

        :param payload: The Lovense API command payload.
        :return: The parsed JSON response.
        """
        url = f"https://{self.lovense_domain}:{self.lovense_port}/command"
        async with aiohttp.ClientSession() as session:
            async with session.post(
                url, json=payload, timeout=aiohttp.ClientTimeout(total=10)
            ) as response:
                return await response.json(content_type=None)

    async def _lovense_target(self, message, raw_mention: str):
        """
        Resolve a mentioned member from either mention form.

        :param message: The message that invoked the command.
        :param raw_mention: The raw mention string, e.g. ``<@123>`` or ``<@!123>``.
        :return: The mentioned member, or None when the mention is invalid.
        """
        match = self.LOVENSE_MENTION.match(raw_mention or "")
        if match is None:
            return None
        target_id = int(match.group(1))
        return next((m for m in message.mentions if m.id == target_id), None)

    async def handle_lovense_command(self, message, args: list) -> None:
        """
        Handle a ``!lovense`` message: sync, test or stop.

        :param message: The message that invoked the command.
        :param args: The words after ``!lovense``.
        """
        if message.author.id not in self.lovense_allowed_user_ids:
            await message.reply("You're not allowed to use the lovense commands.")
            return
        if not args:
            await message.reply(
                "Usage: `!lovense sync <@user> <strength> [seconds]`, `!lovense test` or `!lovense stop`."
            )
            return
        subcommand, rest = args[0].lower(), args[1:]
        if subcommand == "sync":
            await self._lovense_sync(message, rest)
        elif subcommand == "test":
            await self._lovense_test(message)
        elif subcommand == "stop":
            await self._lovense_stop(message)
        else:
            await message.reply(
                "Unknown lovense command. Use `sync`, `test` or `stop`."
            )

    async def _lovense_sync(self, message, rest: list) -> None:
        """Vibrate every connected toy in sync after a voice-channel check."""
        usage = "Usage: `!lovense sync <@user> <strength> [seconds]`."
        if not rest:
            await message.reply(usage)
            return
        target = await self._lovense_target(message, rest[0])
        if target is None:
            await message.reply(f"That doesn't look like a member mention. {usage}")
            return
        author_channel = getattr(getattr(message.author, "voice", None), "channel", None)
        target_channel = getattr(getattr(target, "voice", None), "channel", None)
        if (
            author_channel is None
            or target_channel is None
            or author_channel.id != target_channel.id
        ):
            await message.reply(
                "You can only sync with someone in the same voice channel."
            )
            return
        try:
            strength = int(rest[1]) if len(rest) > 1 else 0
        except ValueError:
            await message.reply(f"Strength must be a number. {usage}")
            return
        try:
            seconds = int(rest[2]) if len(rest) > 2 else 10
        except ValueError:
            await message.reply(f"Seconds must be a number. {usage}")
            return
        # No "toy" key: the command is broadcast to every connected toy.
        payload = {
            "command": "Function",
            "action": f"Vibrate:{strength}",
            "timeSec": seconds,
            "stopPrevious": 1,
            "apiVer": 1,
        }
        try:
            await self._lovense_request(payload)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            await message.reply("Couldn't reach the toys right now. Try again later.")
            return
        await message.reply(f"Synced for {seconds}s at strength {strength}.")

    async def _lovense_test(self, message) -> None:
        """List the toys currently connected to the API."""
        try:
            response = await self._lovense_request({"command": "GetToys"})
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            await message.reply("Couldn't reach the toys right now. Try again later.")
            return
        toys_raw = (response.get("data") or {}).get("toys") or "{}"
        try:
            toys = json.loads(toys_raw) if isinstance(toys_raw, str) else toys_raw
        except ValueError:
            toys = {}
        await message.reply(
            f"{len(toys)} toy(s) connected."
            + ("" if toys else " Is the Lovense remote running?")
        )

    async def _lovense_stop(self, message) -> None:
        """Stop every connected toy."""
        payload = {
            "command": "Function",
            "action": "Stop",
            "timeSec": 0,
            "apiVer": 1,
        }
        try:
            await self._lovense_request(payload)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            await message.reply("Couldn't reach the toys right now. Try again later.")
            return
        await message.reply("Stopped all toys.")

    async def init_db(self) -> None:
        async with aiosqlite.connect(
            f"{os.path.realpath(os.path.dirname(__file__))}/database/database.db"
        ) as db:
            with open(
                f"{os.path.realpath(os.path.dirname(__file__))}/database/schema.sql",
                encoding="utf-8",
            ) as file:
                await db.executescript(file.read())
            await db.commit()

    async def load_cogs(self) -> None:
        """
        The code in this function is executed whenever the bot will start.
        """
        for file in os.listdir(f"{os.path.realpath(os.path.dirname(__file__))}/cogs"):
            if file.endswith(".py"):
                extension = file[:-3]
                try:
                    await self.load_extension(f"cogs.{extension}")
                    self.logger.info(f"Loaded extension '{extension}'")
                except Exception as e:
                    exception = f"{type(e).__name__}: {e}"
                    self.logger.error(
                        f"Failed to load extension {extension}\n{exception}"
                    )

    @tasks.loop(minutes=1.0)
    async def status_task(self) -> None:
        """
        Setup the game status task of the bot.
        """
        statuses = ["with you!", "with humans!"]
        await self.change_presence(activity=discord.Game(random.choice(statuses)))

    @status_task.before_loop
    async def before_status_task(self) -> None:
        """
        Before starting the status changing task, we make sure the bot is ready
        """
        await self.wait_until_ready()

    async def setup_hook(self) -> None:
        """
        This will just be executed when the bot starts the first time.
        """
        self.logger.info(f"Logged in as {self.user.name}")
        self.logger.info(f"discord.py API version: {discord.__version__}")
        self.logger.info(f"Python version: {platform.python_version()}")
        self.logger.info(
            f"Running on: {platform.system()} {platform.release()} ({os.name})"
        )
        self.logger.info("-------------------")
        await self.init_db()
        self.database = DatabaseManager(
            connection=await aiosqlite.connect(
                f"{os.path.realpath(os.path.dirname(__file__))}/database/database.db"
            )
        )
        await self.load_cogs()
        await self.sync_commands()
        self.status_task.start()

    async def sync_commands(self) -> None:
        """Register slash commands. With GUILD_ID set they appear at once."""
        guild_id = os.getenv("GUILD_ID")
        if guild_id:
            guild = discord.Object(id=int(guild_id))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()

    async def on_message(self, message: discord.Message) -> None:
        """
        The code in this event is executed every time someone sends a message, with or without the prefix

        :param message: The message that was sent.
        """
        if message.author == self.user or message.author.bot:
            return
        content = message.content or ""
        # Lovense commands are plain-text (`!lovense sync <@user> 12 8`) and
        # handled here, before regular command processing. Only the three
        # known subcommands are intercepted, so the succubus cog's
        # `!lovense` menu and `!lovensepair` / `!lovensestatus` still work.
        words = content.split()
        if (
            self.lovense_domain
            and self.lovense_port
            and len(words) > 1
            and words[0] == f"{self.bot_prefix}lovense"
            and words[1].lower() in ("sync", "test", "stop")
        ):
            await self.handle_lovense_command(message, words[1:])
            return
        await self.process_commands(message)

    async def on_command_completion(self, context: Context) -> None:
        """
        The code in this event is executed every time a normal command has been *successfully* executed.

        :param context: The context of the command that has been executed.
        """
        full_command_name = context.command.qualified_name
        split = full_command_name.split(" ")
        executed_command = str(split[0])
        if context.guild is not None:
            self.logger.info(
                f"Executed {executed_command} command in {context.guild.name} (ID: {context.guild.id}) by {context.author} (ID: {context.author.id})"
            )
        else:
            self.logger.info(
                f"Executed {executed_command} command by {context.author} (ID: {context.author.id}) in DMs"
            )

    async def on_command_error(self, context: Context, error) -> None:
        """
        The code in this event is executed every time a normal valid command catches an error.

        :param context: The context of the normal command that failed executing.
        :param error: The error that has been faced.
        """
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.CommandOnCooldown):
            minutes, seconds = divmod(error.retry_after, 60)
            hours, minutes = divmod(minutes, 60)
            hours = hours % 24
            embed = discord.Embed(
                description=f"**Please slow down** - You can use this command again in {f'{round(hours)} hours' if round(hours) > 0 else ''} {f'{round(minutes)} minutes' if round(minutes) > 0 else ''} {f'{round(seconds)} seconds' if round(seconds) > 0 else ''}.",
                color=0xE02B2B,
            )
            await context.send(embed=embed, ephemeral=True)
        elif isinstance(error, commands.NotOwner):
            embed = discord.Embed(
                description="You are not the owner of the bot!", color=0xE02B2B
            )
            await context.send(embed=embed, ephemeral=True)
            if context.guild:
                self.logger.warning(
                    f"{context.author} (ID: {context.author.id}) tried to execute an owner only command in the guild {context.guild.name} (ID: {context.guild.id}), but the user is not an owner of the bot."
                )
            else:
                self.logger.warning(
                    f"{context.author} (ID: {context.author.id}) tried to execute an owner only command in the bot's DMs, but the user is not an owner of the bot."
                )
        elif isinstance(error, commands.MissingPermissions):
            embed = discord.Embed(
                description="You are missing the permission(s) `"
                + ", ".join(error.missing_permissions)
                + "` to execute this command!",
                color=0xE02B2B,
            )
            await context.send(embed=embed, ephemeral=True)
        elif isinstance(error, commands.BotMissingPermissions):
            embed = discord.Embed(
                description="I am missing the permission(s) `"
                + ", ".join(error.missing_permissions)
                + "` to fully perform this command!",
                color=0xE02B2B,
            )
            await context.send(embed=embed, ephemeral=True)
        elif isinstance(error, commands.MissingRequiredArgument):
            embed = discord.Embed(
                title="Error!",
                # We need to capitalize because the command arguments have no capital letter in the code and they are the first word in the error message.
                description=str(error).capitalize(),
                color=0xE02B2B,
            )
            await context.send(embed=embed, ephemeral=True)
        elif isinstance(error, (commands.UserInputError, commands.CheckFailure)):
            await context.send(
                embed=discord.Embed(description=str(error) or "You can't use that here.",
                                    color=0xE02B2B), ephemeral=True)
        else:
            await context.send("Something went wrong. Check my permissions and role order, "
                               "then try again.", ephemeral=True)
            raise error


def main() -> None:
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Put DISCORD_TOKEN in a .env file first. See README.md.")
    try:
        DiscordBot().run(token)
    except discord.PrivilegedIntentsRequired:
        raise SystemExit(
            "In the Discord developer portal, open your app, then Bot, and turn on Server Members "
            "Intent and Message Content Intent. To run without text commands, set "
            "MESSAGE_CONTENT=0 in .env.") from None


if __name__ == "__main__":
    main()
