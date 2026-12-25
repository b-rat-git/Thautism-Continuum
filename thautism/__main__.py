"""Run with: python -m thautism"""
import importlib.util
import os

import discord
from discord.ext import commands
from dotenv import load_dotenv

from .levels import Levels
from .onboarding import Onboarding
from .store import Store


class Bot(commands.Bot):
    def __init__(self, store: Store):
        intents = discord.Intents.default()
        intents.members = True
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.store = store

    async def setup_hook(self):
        await self.add_cog(Onboarding(self))
        await self.add_cog(Levels(self))
        # Optional games are loaded when their folder is present.
        if importlib.util.find_spec("thautism.go") is not None:
            await self.load_extension("thautism.go")
        guild_id = os.getenv("GUILD_ID")
        if guild_id:
            guild = discord.Object(id=int(guild_id))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()


def main():
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Put DISCORD_TOKEN in a .env file first. See README.md.")
    Bot(Store()).run(token, root_logger=True)


if __name__ == "__main__":
    main()
