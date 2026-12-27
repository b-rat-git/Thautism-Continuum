"""A small in-memory Discord. The bot runs on the real discord.py library, and only
network requests are answered here, so roles, overwrites and events behave normally."""
import asyncio
import itertools
import json
from types import SimpleNamespace

import discord
from discord.ext import commands

from bot import DiscordBot
from database.store import Store

GUILD, OWNER, BOT, STAFF = 1, 10, 11, 12
ALL = discord.Permissions.all().value
BASE = discord.Permissions(view_channel=True, send_messages=True, connect=True,
                           read_message_history=True).value


def user(uid):
    return {"id": str(uid), "username": f"user{uid}", "discriminator": "0", "avatar": None,
            "global_name": None, "bot": uid == BOT}


def role(rid, name, position, permissions=0):
    return {"id": str(rid), "name": name, "position": position, "permissions": str(permissions),
            "color": 0, "colors": {"primary_color": 0}, "hoist": False, "managed": False,
            "mentionable": False, "flags": 0}


def overwrite(target, kind="role", allow=0, deny=0):
    return {"id": str(target), "type": 0 if kind == "role" else 1,
            "allow": str(allow), "deny": str(deny)}


class FakeDiscord:
    def __init__(self):
        self.ids = itertools.count(5000)
        self.roles = {r["id"]: r for r in [
            role(GUILD, "@everyone", 0, BASE), role(20, "Red", 1), role(21, "Blue", 2),
            role(22, "Staff", 5, discord.Permissions(
                manage_guild=True, moderate_members=True, manage_roles=True, manage_messages=True,
                manage_channels=True).value),
            role(23, "Bot", 9, ALL), role(24, "Danger", 1, discord.Permissions(
                ban_members=True).value)]}
        self.members = {}
        for uid, roles in {OWNER: [], BOT: [23], STAFF: [22], 13: [20, 21], 14: [20], 15: []}.items():
            self.members[uid] = self.member(uid, roles)
        self.channels = {}
        for cid, name, kind, parent in ((30, "cat", 4, None), (31, "general", 0, 30),
                                        (32, "secret", 0, 30), (33, "voice", 2, None),
                                        (34, "other voice", 2, None), (35, "log", 0, None)):
            self.channel(cid, name, kind, parent)
        hide = [overwrite(GUILD, deny=1024)]
        self.channels[32]["permission_overwrites"] = hide
        self.messages, self.voice, self.calls, self.fail = {}, {}, [], None

    def member(self, uid, roles):
        return {"user": user(uid), "roles": [str(r) for r in roles], "flags": 0, "deaf": False,
                "mute": False, "joined_at": "2026-01-01T00:00:00+00:00", "nick": None}

    def channel(self, cid, name, kind, parent=None, overwrites=()):
        self.channels[cid] = {"id": str(cid), "name": name, "type": kind, "position": cid,
                              "guild_id": str(GUILD), "nsfw": False, "bitrate": 64000,
                              "user_limit": 0, "parent_id": str(parent) if parent else None,
                              "permission_overwrites": list(overwrites)}
        return self.channels[cid]

    async def start(self, *extensions):
        self.bot = bot = DiscordBot()
        bot.store = Store(":memory:")
        bot.http.request = self.request
        self.state = state = bot._connection
        loop = asyncio.get_running_loop()
        bot.loop = bot.http.loop = state.loop = loop
        state.user = bot._connection.user = discord.ClientUser(state=state, data=user(BOT))
        state.application_id = BOT
        bot._ready = asyncio.Event()  # never set, so timers wait and tests drive them directly
        self.event("GUILD_CREATE", {
            "id": str(GUILD), "name": "Test", "owner_id": str(OWNER), "member_count": 6,
            "roles": list(self.roles.values()), "members": list(self.members.values()),
            "channels": list(self.channels.values()), "voice_states": [], "presences": [],
            "threads": [], "emojis": [], "stickers": [], "features": [], "premium_tier": 0,
            "stage_instances": [], "guild_scheduled_events": [], "soundboard_sounds": [],
            "verification_level": 0, "default_message_notifications": 0, "nsfw_level": 0,
            "explicit_content_filter": 0, "mfa_level": 0, "system_channel_flags": 0,
            "preferred_locale": "en-US", "afk_timeout": 60, "large": False, "unavailable": False})
        for name in extensions:
            await bot.load_extension(f"cogs.{name}")
        self.guild = bot.get_guild(GUILD)
        return self

    async def stop(self):
        for name in list(self.bot.extensions):
            await self.bot.unload_extension(name)
        self.bot.store.db.close()

    def event(self, name, data):
        self.state.parsers[name](json.loads(json.dumps(data)))

    async def settle(self, seconds=0.03):
        await asyncio.sleep(seconds)

    # Things people do

    def join_voice(self, uid, cid, video=False):
        data = {"guild_id": str(GUILD), "channel_id": str(cid) if cid else None,
                "user_id": str(uid), "session_id": "s", "deaf": False, "mute": False,
                "self_deaf": False, "self_mute": False, "self_video": video, "suppress": False,
                "request_to_speak_timestamp": None, "member": self.members[uid]}
        self.voice[uid] = data
        self.event("VOICE_STATE_UPDATE", data)

    def say(self, uid, cid, text):
        message = self.message(uid, cid, text)
        self.event("MESSAGE_CREATE", message | {
            "guild_id": str(GUILD), "member": {k: v for k, v in self.members[uid].items()
                                               if k != "user"}})
        return int(message["id"])

    def interact(self, uid, kind, data):
        """A slash command (kind 2) or a button press (kind 3). Replies land in self.replies."""
        self.replies = []

        async def answer(adapter, route, session=None, *, payload=None, multipart=None, **kwargs):
            for part in multipart or []:
                if part["name"] == "payload_json":
                    payload = json.loads(part["value"])
            self.replies.append(payload or {})
            if "callback" in route.url:
                return {"interaction": {"id": "1", "type": kind}}
            return self.message(BOT, 31, (payload or {}).get("content"), payload)

        discord.webhook.async_.AsyncWebhookAdapter.request = answer
        allowed = sum({int(self.roles[r]["permissions"]) for r in self.members[uid]["roles"]})
        now = discord.utils.time_snowflake(discord.utils.utcnow())  # old ones count as expired
        body = {"id": str(now), "application_id": str(BOT), "type": kind, "data": data,
                "guild_id": str(GUILD), "channel_id": "31", "channel": self.channels[31],
                "member": self.members[uid] | {"permissions": str(allowed)}, "token": "t",
                "version": 1, "app_permissions": str(ALL), "locale": "en-US",
                "guild_locale": "en-US", "entitlements": [], "attachment_size_limit": 1,
                "authorizing_integration_owners": {}, "context": 0}
        if kind == 3:
            body["message"] = self.message(BOT, 31, "panel", {"components": [
                {"type": 1, "components": [{"type": 2, "style": 1, "label": "x",
                                            "custom_id": data["custom_id"]}]}]})
        self.event("INTERACTION_CREATE", body)

    def message(self, uid, cid, text, payload=None):
        mid = next(self.ids)
        self.messages[mid] = {
            "id": str(mid), "channel_id": str(cid), "author": user(uid), "content": text or "",
            "timestamp": "2026-12-26T00:00:00+00:00", "edited_timestamp": None, "tts": False,
            "mention_everyone": False, "mentions": [], "mention_roles": [], "attachments": [],
            "embeds": (payload or {}).get("embeds", []), "pinned": False, "type": 0,
            "components": (payload or {}).get("components", [])}
        return self.messages[mid]

    def texts(self, cid):
        return [m["content"] for m in self.messages.values() if m["channel_id"] == str(cid)]

    def role_ids(self, uid):
        return sorted(int(r) for r in self.members[uid]["roles"])

    def set_roles(self, uid, roles):
        self.members[uid]["roles"] = [str(r) for r in roles]
        self.event("GUILD_MEMBER_UPDATE", self.members[uid] | {"guild_id": str(GUILD)})

    def leave(self, uid):
        gone = self.members.pop(uid)
        self.event("GUILD_MEMBER_REMOVE", {"guild_id": str(GUILD), "user": gone["user"]})

    def rejoin(self, uid):
        self.members[uid] = self.member(uid, [])
        self.event("GUILD_MEMBER_ADD", self.members[uid] | {"guild_id": str(GUILD)})

    def set_overwrites(self, cid, values):
        self.channels[cid]["permission_overwrites"] = values
        self.event("CHANNEL_UPDATE", self.channels[cid])

    # The API

    def error(self, status, code=0):
        kind = {403: discord.Forbidden, 404: discord.NotFound}.get(
            status, discord.DiscordServerError if status >= 500 else discord.HTTPException)
        return kind(SimpleNamespace(status=status, reason="test"), {"code": code, "message": "test"})

    async def request(self, route, *, files=None, form=None, **kwargs):
        await asyncio.sleep(0)
        path, body = route.url.split("/v10")[1].split("?")[0], kwargs.get("json") or {}
        for part in form or []:
            if part["name"] == "payload_json":
                body = json.loads(part["value"])
        body = json.loads(json.dumps(body))
        self.calls.append((route.method, path, body))
        late = None
        if self.fail and (status := self.fail(route.method, path)):
            if status > 0:
                raise self.error(status)
            late = self.error(-status)  # Discord applies it, then the reply is lost
        result = self.answer(route.method, path.strip("/").split("/"), body, files, kwargs)
        if late:
            raise late
        return result

    def answer(self, method, p, body, files, kwargs):
        if p[:1] == ["users"]:
            return {"id": "9999", "type": 1, "recipients": [user(int(body["recipient_id"]))]}
        if p[0] == "guilds" and p[2] == "voice-states":
            state = self.voice.get(int(p[3]))
            if not state or not state["channel_id"]:
                raise self.error(404)
            return state
        if p[0] == "guilds" and p[2] == "members":
            uid = int(p[3])
            if uid not in self.members:
                raise self.error(404)
            if len(p) == 6:
                roles = [r for r in self.members[uid]["roles"] if r != p[5]]
                self.set_roles(uid, roles + [p[5]] if method == "PUT" else roles)
            elif method == "PATCH":
                if "roles" in body:
                    self.set_roles(uid, body["roles"])
                if "channel_id" in body:
                    self.join_voice(uid, body["channel_id"] and int(body["channel_id"]))
            return self.members[uid]
        if p[0] == "guilds" and p[2] == "roles":
            if method == "POST":
                new = role(next(self.ids), body["name"], 1)
                self.roles[new["id"]] = new
                self.event("GUILD_ROLE_CREATE", {"guild_id": str(GUILD), "role": new})
                return new
            return list(self.roles.values())
        if p[0] == "guilds" and p[2] == "channels":
            cid = next(self.ids)
            new = self.channel(cid, body["name"], body["type"], body.get("parent_id"),
                               body.get("permission_overwrites") or [])
            self.event("CHANNEL_CREATE", new)
            return new
        cid = int(p[1])
        if len(p) == 2:
            if method == "PATCH":
                for o in body.get("permission_overwrites") or []:
                    o["id"] = str(o["id"])
                self.channels[cid].update(body)
                self.event("CHANNEL_UPDATE", self.channels[cid])
            return self.channels[cid]
        if p[2] == "permissions":
            rest = [o for o in self.channels[cid]["permission_overwrites"] if o["id"] != p[3]]
            self.set_overwrites(cid, rest + [body | {"id": p[3]}] if method == "PUT" else rest)
            return None
        if p[2] == "pins" or p[2:4] == ["messages", "pins"]:
            return None
        if p[2] == "messages":
            if method == "POST" and p[-1] == "bulk-delete":
                for mid in body["messages"]:
                    self.messages.pop(int(mid), None)
                return None
            if method == "POST":
                sent = self.message(BOT, cid, body.get("content"), body)
                if files:
                    sent["file"] = files[0].fp.read().decode()
                return {k: v for k, v in sent.items() if k != "file"}
            if method == "DELETE":
                self.messages.pop(int(p[3]), None)
                return None
            params = kwargs.get("params", {})
            rows = [m for m in self.messages.values() if m["channel_id"] == str(cid)
                    and int(params.get("after", 0)) < int(m["id"]) < int(params.get("before", 1e30))]
            rows.sort(key=lambda m: -int(m["id"]))
            if params.get("after") is not None:
                return rows[-params["limit"]:]
            return rows[:params["limit"]]
        raise AssertionError(f"Unhandled request: {method} {p}")


__all__ = ["FakeDiscord", "commands", "overwrite", "GUILD", "OWNER", "BOT", "STAFF"]
