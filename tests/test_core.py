import unittest

import discord

from core import catalog, dispatcher
from core.embeds import ScriptError, parse, render


class CatalogTest(unittest.TestCase):
    def test_loads_every_command(self):
        data = catalog.catalog()
        self.assertGreater(len(data["commands"]), 1500)
        paths = [c["path"] for c in data["commands"]]
        self.assertEqual(len(paths), len(set(paths)))

    def test_find_ban(self):
        entry = catalog.find("ban")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["category"], "Moderation")
        self.assertIn("ban_members", entry["permissions"])

    def test_every_permission_name_is_valid(self):
        for entry in catalog.catalog()["commands"]:
            for name in entry["permissions"]:
                catalog.to_discord_permission(name)  # raises on an unknown name

    def test_embed_send_is_implemented(self):
        self.assertTrue(catalog.find("utility embed send")["implemented"])


class DispatcherTest(unittest.TestCase):
    def test_handlers_are_in_the_catalog(self):
        import cogs.embeds  # noqa: F401 — registers its handler on import
        for path in dispatcher.handled_paths():
            self.assertIsNotNone(catalog.find(path))

    def test_requires_builds_a_permission_check(self):
        import cogs.embeds  # noqa: F401
        check = dispatcher.requires("ban")
        self.assertIsNotNone(check)


WELCOME = """{embed}
{title: Welcome to {guild.name}}
{description: Hello {user.mention}! Read {channel.mention} before posting.}
{color: #5F828D}
{thumbnail: {user.display_avatar}}
{field: Joined && {user.joined_at} && inline}
{field: Members && {guild.count} && inline}
{footer: {guild.name}}
{timestamp}"""

VARIABLES = {"guild.name": "THOT or NAUT", "user.mention": "<@1>",
             "channel.mention": "<#2>", "user.display_avatar": "http://x/a.png",
             "user.joined_at": "2026-01-01", "guild.count": "10"}


class ParseTest(unittest.TestCase):
    def test_delete_after_is_read_anywhere(self):
        self.assertEqual(parse("hi --delete_after 30").delete_after, 30)
        self.assertIsNone(parse("hi").delete_after)

    def test_placeholders_and_text(self):
        parsed = parse("Hello {user.mention}!")
        self.assertEqual(parsed.tokens, ["Hello ", ("placeholder", "user.mention"), "!"])

    def test_node_with_nested_placeholder(self):
        parsed = parse("{title: Welcome to {guild.name}}")
        node = parsed.tokens[0]
        self.assertEqual((node.name, node.value), ("title", "Welcome to {guild.name}"))


class RenderTest(unittest.TestCase):
    def test_welcome_example(self):
        out = render(WELCOME, VARIABLES)
        self.assertEqual(len(out.embeds), 1)
        embed = out.embeds[0]
        self.assertEqual(embed.title, "Welcome to THOT or NAUT")
        self.assertEqual(embed.description, "Hello <@1>! Read <#2> before posting.")
        self.assertEqual(embed.colour, discord.Color(0x5F828D))
        self.assertEqual(embed.thumbnail.url, "http://x/a.png")
        self.assertEqual(len(embed.fields), 2)
        self.assertTrue(embed.fields[0].inline)
        self.assertEqual(embed.fields[0].name, "Joined")
        self.assertEqual(embed.fields[0].value, "2026-01-01")
        self.assertEqual(embed.footer.text, "THOT or NAUT")
        self.assertIsNotNone(embed.timestamp)

    def test_two_embeds(self):
        out = render("{embed}\n{title: First}\n{embed}\n{title: Second}")
        self.assertEqual([e.title for e in out.embeds], ["First", "Second"])

    def test_first_embed_node_opens_an_embed(self):
        out = render("{title: Hello}")
        self.assertEqual(len(out.embeds), 1)
        self.assertEqual(out.embeds[0].title, "Hello")

    def test_one_line_script_with_escaped_newline(self):
        out = render("{content: line one\\nline two}")
        self.assertEqual(out.content, "line one\nline two")

    def test_content_aliases(self):
        for name in ("content", "message", "msg"):
            self.assertEqual(render(f"{{{name}: hi}}").content, "hi")

    def test_plain_text_becomes_content(self):
        self.assertEqual(render("Just saying hi").content, "Just saying hi")

    def test_button_key_value_form(self):
        out = render("{button: label: Open rules && style: link && url: https://example.com/rules && emoji: 📘}")
        button = out.buttons[0]
        self.assertEqual(button.style, discord.ButtonStyle.link)
        self.assertEqual(button.label, "Open rules")
        self.assertEqual(button.url, "https://example.com/rules")

    def test_button_positional_form(self):
        out = render("{button: danger && Panic && https://example.com && 🔴 && true}")
        button = out.buttons[0]
        self.assertEqual(button.style, discord.ButtonStyle.danger)
        self.assertTrue(button.disabled)

    def test_unknown_placeholder_is_kept(self):
        self.assertEqual(render("Hi {user.unknown}").content, "Hi {user.unknown}")

    def test_invalid_image_url_is_ignored(self):
        out = render("{embed}\n{thumbnail: not a url}")
        self.assertIsNone(out.embeds[0].thumbnail.url)

    def test_invalid_color_raises(self):
        with self.assertRaises(ScriptError):
            render("{color: not-a-color}")

    def test_field_needs_two_parts(self):
        with self.assertRaises(ScriptError):
            render("{field: only a name}")

    def test_more_than_ten_embeds_are_capped(self):
        out = render(" ".join(["{embed}"] * 12))
        self.assertEqual(len(out.embeds), 10)

    def test_author_with_null_parts(self):
        out = render("{author: Name && null && https://example.com}")
        self.assertEqual(out.embeds[0].author.name, "Name")
        self.assertIsNone(out.embeds[0].author.icon_url)
        self.assertEqual(out.embeds[0].author.url, "https://example.com")


if __name__ == "__main__":
    unittest.main()
