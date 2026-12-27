"""SQLite storage: per-server settings and per-member activity."""
import json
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
            CREATE TABLE IF NOT EXISTS feature_config (
                guild_id INTEGER, feature TEXT, data TEXT NOT NULL,
                PRIMARY KEY (guild_id, feature));
            CREATE TABLE IF NOT EXISTS records (
                guild_id INTEGER, kind TEXT, key TEXT, data TEXT NOT NULL,
                PRIMARY KEY (guild_id, kind, key));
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

    # Community tools. Every row belongs to one server, so saving one server's
    # settings can never touch another's. Read errors are raised, never treated as "empty".

    def config(self, guild_id: int, feature: str) -> dict:
        row = self.db.execute("SELECT data FROM feature_config WHERE guild_id=? AND feature=?",
                              (guild_id, feature)).fetchone()
        return json.loads(row["data"]) if row else {}

    def save_config(self, guild_id: int, feature: str, **changes) -> dict:
        """Merge changes into a server's settings for one feature."""
        data = self.config(guild_id, feature) | changes
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO feature_config VALUES (?, ?, ?)",
                            (guild_id, feature, json.dumps(data)))
        return data

    def record(self, guild_id: int, kind: str, key) -> dict | None:
        row = self.db.execute("SELECT data FROM records WHERE guild_id=? AND kind=? AND key=?",
                              (guild_id, kind, str(key))).fetchone()
        return json.loads(row["data"]) if row else None

    def save_record(self, guild_id: int, kind: str, key, data: dict) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO records VALUES (?, ?, ?, ?)",
                            (guild_id, kind, str(key), json.dumps(data)))

    def delete_record(self, guild_id: int, kind: str, key) -> None:
        with self.db:
            self.db.execute("DELETE FROM records WHERE guild_id=? AND kind=? AND key=?",
                            (guild_id, kind, str(key)))

    def records(self, guild_id: int, kind: str) -> dict[str, dict]:
        rows = self.db.execute("SELECT key, data FROM records WHERE guild_id=? AND kind=?",
                               (guild_id, kind))
        return {row["key"]: json.loads(row["data"]) for row in rows}

    def isolated(self, guild_id: int, user_id: int) -> dict | None:
        """The member's jail or cage record, if they are in one."""
        return self.record(guild_id, "isolation", user_id)
