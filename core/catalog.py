"""Loads data/catalog.json — the command body of the bot.

Every command the bot is planned to have lives in the catalog with its category,
description, and required permissions. Commands are marked implemented only when
a handler exists in the code.
"""

import functools
import json
import pathlib

import discord

ROOT = pathlib.Path(__file__).resolve().parent.parent
CATALOG_PATH = ROOT / "data" / "catalog.json"

# Evict permission name -> discord.py Permissions flag.
PERMISSION_ALIASES = {"manage_guild_expressions": "manage_expressions"}


class CatalogError(Exception):
    """The catalog file is broken or a handler does not match it."""


@functools.lru_cache(maxsize=1)
def catalog() -> dict:
    """Read and validate the catalog. Cached after the first read."""
    data = json.loads(CATALOG_PATH.read_text())
    paths = [c["path"] for c in data["commands"]]
    if len(set(paths)) != len(paths):
        raise CatalogError("catalog.json has duplicate command paths")
    for entry in data["commands"]:
        if entry["category"] not in data["categories"]:
            raise CatalogError(f"{entry['path']} has unknown category {entry['category']}")
    return data


@functools.lru_cache(maxsize=1)
def index() -> dict:
    """path -> catalog entry."""
    return {c["path"]: c for c in catalog()["commands"]}


def find(path: str):
    """The catalog entry for a command path, or None."""
    return index().get(path)


def categories() -> dict:
    return catalog()["categories"]


def entries_in(category: str) -> list:
    return [c for c in catalog()["commands"] if c["category"] == category]


def to_discord_permission(name: str) -> str:
    """Translate a catalog permission name to a discord.py Permissions flag."""
    name = PERMISSION_ALIASES.get(name, name)
    if name not in discord.Permissions.VALID_FLAGS:
        raise CatalogError(f"Unknown permission: {name}")
    return name
