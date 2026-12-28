"""Rendering engine for embed scripts.

Parses a script of plain text, placeholders and nodes and renders it to a
message. Syntax follows the collected reference:

- A node is ``{name: value}``; a flag node is ``{name}``.
- A placeholder is ``{user.mention}`` — dotted, no colon — replaced from the
  variables the caller passes in.
- ``&&`` separates the parts of multi-part nodes such as fields and buttons.
- ``\\n`` is a line break inside a node written on one line.
- ``--delete_after <seconds>`` anywhere deletes the sent message after a delay.
"""

from __future__ import annotations

import dataclasses
import datetime
import re

import discord

_DELETE_RE = re.compile(r"--delete_after\s+(\d+)")
_NAME_VALUE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):(.*)$", re.S)
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\}")
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$")
_HEX_COLOR_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")

COLOR_NAMES = {
    "default": None,
    "invisible": 0x2B2D31,
    "transparent": 0x2B2D31,
    "blurple": 0x5865F2,
    "blue": 0x3498DB,
    "green": 0x57F287,
    "red": 0xED4245,
    "white": 0xFFFFFF,
    "black": 0x000000,
}

BUTTON_STYLES = {
    "link": discord.ButtonStyle.link,
    "primary": discord.ButtonStyle.primary,
    "blue": discord.ButtonStyle.blurple,
    "blurple": discord.ButtonStyle.blurple,
    "success": discord.ButtonStyle.success,
    "green": discord.ButtonStyle.success,
    "secondary": discord.ButtonStyle.secondary,
    "grey": discord.ButtonStyle.secondary,
    "gray": discord.ButtonStyle.secondary,
    "danger": discord.ButtonStyle.danger,
    "red": discord.ButtonStyle.danger,
}

FLAG_NODES = ("embed", "timestamp")
EMBED_NODES = ("title", "description", "url", "color", "colour", "thumbnail", "image",
               "field", "footer", "author", "author_icon", "author_url")
MESSAGE_NODES = ("content", "message", "msg")


class ScriptError(ValueError):
    """The script could not be rendered."""


@dataclasses.dataclass
class Node:
    name: str
    value: str | None


@dataclasses.dataclass
class ParsedScript:
    tokens: list
    delete_after: int | None


@dataclasses.dataclass
class RenderedMessage:
    content: str = ""
    embeds: list = dataclasses.field(default_factory=list)
    buttons: list = dataclasses.field(default_factory=list)
    stickers: list = dataclasses.field(default_factory=list)
    delete_after: int | None = None

    def view(self):
        if not self.buttons:
            return None
        view = discord.ui.View()
        for button in self.buttons[:25]:
            view.add_item(button)
        return view

    async def send(self, channel, **kwargs):
        return await channel.send(content=self.content or None, embeds=self.embeds or None,
                                  view=self.view(), delete_after=self.delete_after, **kwargs)


def parse(script: str) -> ParsedScript:
    """Parse a script into tokens and its delete_after delay.

    Tokens are plain text strings, Node objects, ("placeholder", name) for
    dotted placeholders, and ("literal", text) for braced text that is neither.
    """
    match = _DELETE_RE.search(script)
    delete_after = int(match.group(1)) if match else None
    script = _DELETE_RE.sub("", script)
    tokens, i = [], 0
    while i < len(script):
        if script[i] == "{":
            depth, j = 1, i + 1
            while j < len(script) and depth:
                if script[j] == "{":
                    depth += 1
                elif script[j] == "}":
                    depth -= 1
                j += 1
            if depth:  # unclosed brace: keep it as plain text
                tokens.append(script[i])
                i += 1
                continue
            inner = script[i + 1:j - 1]
            name_value = _NAME_VALUE_RE.match(inner)
            if name_value:
                value = name_value.group(2)
                if value.startswith(" "):
                    value = value[1:]
                tokens.append(Node(name_value.group(1), value))
            elif _PLACEHOLDER_RE.fullmatch(script[i:j]):
                tokens.append(("placeholder", inner))
            else:
                tokens.append(("literal", script[i:j]))
            i = j
        else:
            start = i
            while i < len(script) and script[i] != "{":
                i += 1
            tokens.append(script[start:i])
    return ParsedScript(tokens, delete_after)


def _substitute(value: str, variables: dict) -> str:
    def replace(match):
        return str(variables.get(match.group(1), match.group(0)))
    return _PLACEHOLDER_RE.sub(replace, value)


def _parts(value: str) -> list:
    return [part.strip() for part in value.split("&&")]


def _color(value: str):
    name = value.strip().lower()
    if name == "random":
        return discord.Color.random()
    if name in COLOR_NAMES:
        return None if COLOR_NAMES[name] is None else discord.Color(COLOR_NAMES[name])
    if _HEX_COLOR_RE.match(value.strip()):
        return discord.Color(int(value.strip().lstrip("#"), 16))
    raise ScriptError(f"Unknown color: {value}")


def _image_url(value: str):
    url = value.strip()
    return url if url.startswith(("http://", "https://", "attachment://")) else None


def _button(value: str) -> discord.ui.Button:
    parts = _parts(value)
    if any(re.match(r"^(label|style|url|emoji|disabled):", part) for part in parts):
        given = {}
        for part in parts:
            key, _, rest = part.partition(":")
            given[key.strip()] = rest.strip()
        style = BUTTON_STYLES.get(given.get("style", "secondary"), discord.ButtonStyle.secondary)
        url = given.get("url") if style is discord.ButtonStyle.link else None
        return discord.ui.Button(style=style, label=given.get("label"), url=url,
                                 emoji=given.get("emoji") or None,
                                 disabled=given.get("disabled") == "true")
    if len(parts) < 2:
        raise ScriptError("{button} needs a label (and a style before it)")
    style = BUTTON_STYLES.get(parts[0].lower(), discord.ButtonStyle.secondary)
    if style is discord.ButtonStyle.link and len(parts) < 3:
        raise ScriptError("a link {button} needs a url after the label")
    url = parts[2] if len(parts) > 2 and style is discord.ButtonStyle.link else None
    return discord.ui.Button(style=style, label=parts[1], url=url,
                             emoji=parts[3] if len(parts) > 3 and parts[3] else None,
                             disabled=len(parts) > 4 and parts[4] == "true")


def _apply(embed: discord.Embed, node: Node):
    name, value = node.name, node.value
    if name == "title":
        embed.title = value
    elif name == "description":
        embed.description = value
    elif name == "url":
        embed.url = value
    elif name in ("color", "colour"):
        embed.colour = _color(value)
    elif name == "thumbnail":
        if url := _image_url(value):
            embed.set_thumbnail(url=url)
    elif name == "image":
        if url := _image_url(value):
            embed.set_image(url=url)
    elif name == "field":
        parts = _parts(value)
        if len(parts) < 2:
            raise ScriptError("{field} needs a name and a value")
        inline = parts[-1].lower() == "inline" and len(parts) > 2
        field_value = " ".join(parts[1:-1]) if inline and len(parts) > 3 else parts[1]
        embed.add_field(name=parts[0], value=field_value, inline=inline)
    elif name == "footer":
        parts = _parts(value)
        embed.set_footer(text=parts[0], icon_url=parts[1] if len(parts) > 1 else None)
    elif name == "author":
        parts = _parts(value)
        embed.set_author(name=parts[0],
                         icon_url=None if len(parts) < 2 or parts[1] == "null" else parts[1],
                         url=None if len(parts) < 3 or parts[2] == "null" else parts[2])
    elif name == "author_icon":
        embed.set_author(name=embed.author.name, icon_url=_image_url(value),
                         url=embed.author.url)
    elif name == "author_url":
        embed.set_author(name=embed.author.name, icon_url=embed.author.icon_url, url=value)


def _apply_flag(embed: discord.Embed | None, name: str, out: RenderedMessage):
    """Handle {embed} and {timestamp} flag nodes. Returns the open embed."""
    if name == "embed":
        embed = discord.Embed()
        out.embeds.append(embed)
        return embed
    if embed is None:  # {timestamp} opens an embed when none is open
        embed = discord.Embed()
        out.embeds.append(embed)
    embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
    return embed


def render(script: str, variables: dict | None = None) -> RenderedMessage:
    """Render a script to a message using the given placeholder variables."""
    variables = variables or {}
    parsed = parse(script)
    out = RenderedMessage(delete_after=parsed.delete_after)
    embed = None
    text = []
    for token in parsed.tokens:
        if isinstance(token, Node):
            name, value = token.name, token.value
            if value is not None:
                value = _substitute(value, variables).replace("\\n", "\n")
            if name in MESSAGE_NODES:
                text.append(value)
            elif name == "embed" or name == "timestamp":
                embed = _apply_flag(embed, name, out)
            elif name in EMBED_NODES:
                if embed is None:
                    embed = _apply_flag(embed, "embed", out)
                _apply(embed, Node(name, value))
            elif name == "button":
                out.buttons.append(_button(value))
            elif name == "sticker":
                out.stickers.append(value.strip())
            # Unknown nodes are ignored, mirroring the reference behaviour.
        elif isinstance(token, tuple):
            kind, inner = token
            if kind == "placeholder":
                text.append(str(variables.get(inner, f"{{{inner}}}")))
            elif inner[1:-1] in FLAG_NODES:  # literal token holding a flag node
                embed = _apply_flag(embed, inner[1:-1], out)
            else:
                text.append(inner)
        else:
            text.append(_substitute(token, variables).replace("\\n", "\n"))
    out.content = "".join(text).strip()
    out.embeds = out.embeds[:10]
    return out
