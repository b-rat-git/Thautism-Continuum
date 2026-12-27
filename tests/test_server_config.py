import os
import re
import tempfile
import unittest

from core import server_config
from database.store import SETTINGS, Store

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLE = os.path.join(REPO, "data", "server_config.example.json")


class TranslateTest(unittest.TestCase):
    def test_simple_placeholder(self):
        self.assertEqual(server_config.translate("hi %mention%!"),
                         "hi {user.mention}!")

    def test_longest_match_wins(self):
        # "%userMention%" must not be eaten by a shorter "%user" token.
        self.assertEqual(server_config.translate("%clickUserMention% welcomes %userMention%"),
                         "{click_user.mention} welcomes {user.mention}")

    def test_several_placeholders_in_one_text(self):
        self.assertEqual(
            server_config.translate("Level %newLevel%! You received %role%."),
            "Level {level.new}! You received {role.mention}.")

    def test_unknown_placeholder_is_left_alone(self):
        self.assertEqual(server_config.translate("%whatever% stays"),
                         "%whatever% stays")


class LoadTest(unittest.TestCase):
    def test_example_config_loads(self):
        config = server_config.load(EXAMPLE)
        self.assertIsInstance(config["guild_id"], int)
        for section in ("onboarding", "levels", "welcomer", "moderation"):
            self.assertIn(section, config)

    def test_example_texts_only_use_known_placeholders(self):
        with open(EXAMPLE, encoding="utf-8") as file:
            raw = file.read()
        used = set(re.findall(r"%[A-Za-z_]+%", raw))
        unknown = used - set(server_config.SCNX_PLACEHOLDERS)
        self.assertEqual(unknown, set(),
                         f"unmapped placeholders in the example: {sorted(unknown)}")

    def test_rejects_config_without_guild(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as file:
            file.write('{"onboarding": {}, "levels": {}, "welcomer": {}, "moderation": {}}')
            path = file.name
        self.addCleanup(os.remove, path)
        with self.assertRaises(server_config.ConfigError):
            server_config.load(path)


class SeedTest(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.config = server_config.load(EXAMPLE)

    def test_settings_seed_maps_the_store_keys(self):
        seed = server_config.settings_seed(self.config)
        self.assertEqual(set(seed), set(SETTINGS))

    def test_seed_fills_an_empty_store(self):
        applied = server_config.seed(self.store, self.config)
        self.assertEqual(len(applied), len(SETTINGS))
        saved = self.store.settings(self.config["guild_id"])
        self.assertEqual(saved["unverified_role"],
                         self.config["onboarding"]["unverified_role"])
        self.assertEqual(saved["level10_role"], self.config["levels"]["level10_role"])

    def test_seed_never_overwrites_existing_settings(self):
        guild = self.config["guild_id"]
        self.store.save_settings(guild, level2_role=999)
        applied = server_config.seed(self.store, self.config)
        self.assertNotIn("level2_role", applied)
        self.assertEqual(self.store.settings(guild)["level2_role"], 999)

    def test_seed_from_missing_file_is_a_noop(self):
        self.assertEqual(server_config.seed_from_file(self.store, "/nonexistent.json"), {})


if __name__ == "__main__":
    unittest.main()
