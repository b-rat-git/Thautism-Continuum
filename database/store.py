"""SQLite storage: per-server settings and per-member activity."""
import os
import sqlite3

SETTINGS = ("unverified_role", "verified_role", "level0_role", "level2_role",
            "level5_role", "level10_role", "intro_channel")


class Store:
    def __init__(self, path: str = os.getenv("STORE_PATH", "thautism.db")):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        columns = ", ".join(f"{name} INTEGER" for name in SETTINGS)
        self.db.executescript(f"""
            CREATE TABLE IF NOT EXISTS settings (guild_id INTEGER PRIMARY KEY, {columns});
            CREATE TABLE IF NOT EXISTS members (
                guild_id INTEGER, user_id INTEGER,
                messages INTEGER NOT NULL DEFAULT 0,
                intro INTEGER NOT NULL DEFAULT 0,
                since_intro INTEGER NOT NULL DEFAULT 0,
                voice_minutes INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id));
        """)

    def settings(self, guild_id: int) -> dict:
        row = self.db.execute("SELECT * FROM settings WHERE guild_id=?", (guild_id,)).fetchone()
        return dict(row) if row else {name: None for name in SETTINGS}

    def save_settings(self, guild_id: int, **values: int) -> None:
        unknown = set(values) - set(SETTINGS)
        if unknown:
            raise ValueError(f"Unknown settings: {unknown}")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO settings (guild_id) VALUES (?)", (guild_id,))
            for name, value in values.items():
                self.db.execute(f"UPDATE settings SET {name}=? WHERE guild_id=?", (value, guild_id))

    def track(self, guild_id: int, user_id: int) -> None:
        """Start counting a member. Only members who join while the bot runs are tracked."""
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO members (guild_id, user_id) VALUES (?, ?)",
                            (guild_id, user_id))

    def member(self, guild_id: int, user_id: int):
        return self.db.execute("SELECT * FROM members WHERE guild_id=? AND user_id=?",
                               (guild_id, user_id)).fetchone()

    def add_message(self, guild_id: int, user_id: int, is_intro: bool) -> None:
        with self.db:
            # since_intro reads the old intro flag, so the intro post itself is not counted.
            self.db.execute(
                "UPDATE members SET messages=messages+1, since_intro=since_intro+intro, "
                "intro=MAX(intro, ?) WHERE guild_id=? AND user_id=?",
                (int(is_intro), guild_id, user_id))

    def add_voice_minute(self, guild_id: int, user_id: int) -> None:
        with self.db:
            self.db.execute("UPDATE members SET voice_minutes=voice_minutes+1 "
                            "WHERE guild_id=? AND user_id=?", (guild_id, user_id))
