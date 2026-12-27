"""Routes catalog commands to handler functions.

A handler is any async function tagged with the catalog path it implements:

    @handles("ban")
    @requires("ban")
    async def ban(context, member, reason=None): ...

`requires` builds the Discord permission check from the catalog entry, so the
permissions in data/catalog.json are the single source of truth.
"""

import discord
from discord.ext import commands

from . import catalog

_HANDLERS: dict = {}


class CatalogError(Exception):
    """A handler does not match the catalog."""


def handles(path: str):
    """Register the function below as the handler for a catalog path."""
    def decorator(function):
        if catalog.find(path) is None:
            raise CatalogError(f"Handler '{path}' is not in the catalog")
        _HANDLERS[path] = function
        return function
    return decorator


def get(path: str):
    return _HANDLERS.get(path)


def handled_paths() -> list:
    return sorted(_HANDLERS)


def requires(path: str):
    """Permission check for a catalog command, from its catalog entry."""
    permissions = {}
    for name in catalog.find(path)["permissions"]:
        permissions[catalog.to_discord_permission(name)] = True
    if not permissions:
        return lambda function: function
    return commands.has_permissions(**permissions)
