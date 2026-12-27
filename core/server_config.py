"""Server configuration file: load, translate and seed.

``data/server_config.json`` (template: ``data/server_config.example.json``,
gitignored once filled in) holds a server's configuration: role and channel
ids, XP settings, moderation rules and member-facing texts. This module loads
and validates that file, converts SCNX-style ``%placeholders%`` to the embed
engine's ``{dotted.names}`` and seeds the per-guild settings in the store so
a fresh database starts out configured.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "data", "server_config.json")

# SCNX placeholder -> embed-engine placeholder.
SCNX_PLACEHOLDERS = {
    "%mention%": "{user.mention}",
    "%userMention%": "{user.mention}",
    "%clickUserMention%": "{click_user.mention}",
    "%username%": "{user.name}",
    "%user%": "{user.name}",
    "%name%": "{user.name}",
    "%tag%": "{user.tag}",
    "%userTag%": "{user.tag}",
    "%userid%": "{user.id}",
    "%memberProfilePictureUrl%": "{user.avatar_url}",
    "%guildMemberCount%": "{guild.member_count}",
    "%guildLevel%": "{guild.boost_level}",
    "%channel%": "{channel.mention}",
    "%date%": "{date}",
    "%newLevel%": "{level.new}",
    "%role%": "{role.mention}",
    "%count%": "{count}",
    "%level%": "{level}",
    "%xp%": "{xp}",
    "%userXP%": "{user.xp}",
    "%nextLevelXP%": "{level.next_xp}",
    "%required_level%": "{required_level}",
    "%reason%": "{reason}",
    "%t%": "{t}",
    "%mURL%": "{report.url}",
}

# Longest first so "%userMention%" is never cut short at "%user".
_SORTED_PLACEHOLDERS = sorted(SCNX_PLACEHOLDERS, key=len, reverse=True)

_SECTIONS = ("onboarding", "levels", "welcomer", "moderation")
_ROLE_KEYS = ("unverified_role", "verified_role", "level0_role", "level2_role",
              "level5_role", "level10_role")


class ConfigError(ValueError):
    """The server config file is not valid."""


def translate(text: str) -> str:
    """Convert SCNX placeholders in a config text to engine placeholders."""
    for token in _SORTED_PLACEHOLDERS:
        if token in text:
            text = text.replace(token, SCNX_PLACEHOLDERS[token])
    return text


def load(path: str | None = None) -> dict[str, Any]:
    """Load and validate the server config file."""
    path = path or os.getenv("SERVER_CONFIG_PATH") or DEFAULT_PATH
    with open(path, encoding="utf-8") as file:
        config = json.load(file)
    if not isinstance(config, dict):
        raise ConfigError("server config must be a JSON object")
    if not isinstance(config.get("guild_id"), int):
        raise ConfigError("guild_id must be an integer")
    for section in _SECTIONS:
        if not isinstance(config.get(section), dict):
            raise ConfigError(f"missing section: {section}")
    onboarding, levels = config["onboarding"], config["levels"]
    for key in ("unverified_role", "verified_role", "intro_channel"):
        if not isinstance(onboarding.get(key), int):
            raise ConfigError(f"onboarding.{key} must be an integer")
    for key in _ROLE_KEYS[2:]:
        if not isinstance(levels.get(key), int):
            raise ConfigError(f"levels.{key} must be an integer")
    return config


def settings_seed(config: dict[str, Any]) -> dict[str, int]:
    """Map the config file onto the store's per-guild settings keys."""
    onboarding, levels = config["onboarding"], config["levels"]
    seed = {
        "unverified_role": onboarding["unverified_role"],
        "verified_role": onboarding["verified_role"],
        "intro_channel": onboarding["intro_channel"],
        "level0_role": levels["level0_role"],
        "level2_role": levels["level2_role"],
        "level5_role": levels["level5_role"],
        "level10_role": levels["level10_role"],
    }
    if len(set(seed.values())) != len(seed):
        raise ConfigError("level, verify and unverified roles must be distinct")
    return seed


def seed(store, config: dict[str, Any]) -> dict[str, int]:
    """Fill unset store settings for the configured guild. Never overwrites."""
    current = store.settings(config["guild_id"])
    apply = {key: value for key, value in settings_seed(config).items()
             if current.get(key) is None}
    if apply:
        store.save_settings(config["guild_id"], **apply)
    return apply


def seed_from_file(store, path: str | None = None) -> dict[str, int]:
    """Seed from the config file; an absent file is not an error."""
    try:
        config = load(path)
    except FileNotFoundError:
        return {}
    return seed(store, config)


def load_or_empty(path: str | None = None) -> dict[str, Any]:
    """The parsed config, or an empty dict when no file is present."""
    try:
        return load(path)
    except FileNotFoundError:
        return {}
