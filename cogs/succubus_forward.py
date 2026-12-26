"""
Succubus-style forward commands + Lovense integration for Thautism-Continuum.

Every command is HYBRID: /hug @user and !hug @user run the same code,
in text channels and in voice-channel chat.
"""

import asyncio
import hashlib
import hmac
import json
import os
import time
from typing import Optional

import aiohttp
import aiosqlite
import discord
from aiohttp import web
from discord import app_commands
from discord.ext import commands

ACTIONS = {
    "hug": "hugs", "kiss": "kisses", "pat": "pats", "poke": "pokes",
    "slap": "slaps", "tickle": "tickles", "cuddle": "cuddles",
    "feed": "feeds", "bite": "bites", "handhold": "holds hands with",
    "highfive": "high-fives", "wave": "waves at", "yeet": "yeets",
    "punch": "punches", "kick": "kicks", "peck": "pecks",
}
REACTIONS = ["blush", "cry", "laugh", "happy", "smug", "pout", "shrug",
             "dance", "sleep", "wink", "facepalm", "bored", "stare", "think"]
GIF_API = "https://nekos.best/api/v2/{}"

LOVENSE_TOKEN = os.getenv("LOVENSE_DEV_TOKEN")
LOVENSE_SALT = os.getenv("LOVENSE_SALT", "change-me")
LOVENSE_BASE = os.getenv("LOVENSE_API_BASE", "https://api.lovense-api.com/api/lan")
CALLBACK_PORT = int(os.getenv("LOVENSE_CALLBACK_PORT", "8080"))
MAX_BODY = 16 * 1024
DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "database", "lovense.db")

LOVENSE_PATTERNS = [
    ("Pulse", "pulse", "Short rhythmic beats"),
    ("Wave", "wave", "Slow rise and fall"),
    ("Fireworks", "fireworks", "Building bursts"),
    ("Earthquake", "earthquake", "Deep rumble"),
    ("Rest", "stop", "Stop / pause"),
]
LEVELS = [str(i) for i in range(1, 6)]


# ------------------------------------------------------------ GIF helpers
async def fetch_gif(name: str) -> Optional[str]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(GIF_API.format(name),
                             timeout=aiohttp.ClientTimeout(total=8)) as r:
                if r.status == 200:
                    return (await r.json())["results"][0]["url"]
    except Exception:
        pass
    return None


def embed_for(text: str, gif: Optional[str]) -> discord.Embed:
    e = discord.Embed(description=text, color=0xB5179E)
    if gif:
        e.set_image(url=gif)
    return e


def make_action(name: str, verb: str) -> commands.HybridCommand:
    @commands.hybrid_command(name=name, description=f"{name.title()} someone with an anime GIF")
    @app_commands.describe(member="Who gets it")
    @commands.guild_only()
    async def _cmd(ctx: commands.Context, member: discord.Member):
        gif = await fetch_gif(name)
        await ctx.send(embed=embed_for(
            f"**{ctx.author.display_name}** {verb} **{member.display_name}**", gif))
    return _cmd


def make_reaction(name: str) -> commands.HybridCommand:
    @commands.hybrid_command(name=name, description=f"React: {name}")
    @app_commands.describe(caption="Optional caption")
    async def _cmd(ctx: commands.Context, *, caption: Optional[str] = None):
        gif = await fetch_gif(name)
        text = f"**{ctx.author.display_name}** is {name}ing" + (f": {caption}" if caption else "")
        await ctx.send(embed=embed_for(text, gif))
    return _cmd


# ---------------------------------------------------------- Lovense helpers
def utoken(uid: str) -> str:
    return hashlib.md5(f"{uid}{LOVENSE_SALT}".encode()).hexdigest()


async def lovense_post(path: str, payload: dict) -> dict:
    """Never raises: failures come back as a dict with result=False."""
    payload["token"] = LOVENSE_TOKEN
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(f"{LOVENSE_BASE}/{path}", json=payload,
                              timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status != 200:
                    return {"result": False, "code": r.status, "message": f"HTTP {r.status}"}
                return await r.json(content_type=None)
    except asyncio.TimeoutError:
        return {"result": False, "message": "timeout"}
    except (aiohttp.ClientError, ValueError) as e:
        return {"result": False, "message": str(e)}


async def is_paired(uid: int) -> bool:
    try:
        async with aiosqlite.connect(DB_PATH, timeout=5) as db:
            cur = await db.execute("SELECT 1 FROM lovense_paired WHERE uid=?", (str(uid),))
            return await cur.fetchone() is not None
    except Exception:
        return False


async def send_to_lovense(target_id: int, pattern: str, level: int, seconds: int = 10) -> bool:
    """False means roleplay only: no token, not paired, or the API call failed."""
    if not LOVENSE_TOKEN or not await is_paired(target_id):
        return False
    if pattern == "stop":
        body = {"command": "Function", "action": "Stop", "timeSec": 0}
    elif pattern in ("pulse", "wave", "fireworks", "earthquake"):
        body = {"command": "Preset", "name": pattern, "timeSec": seconds}
    else:
        body = {"command": "Function", "action": f"Vibrate:{level * 4}", "timeSec": seconds}
    body.update({"uid": str(target_id), "apiVer": 1})
    res = await lovense_post("v2/command", body)
    return res.get("code") == 200 or res.get("result") is True


# ------------------------------------------------------------------ views
class ConsentView(discord.ui.View):
    def __init__(self, target, sender, pattern, level):
        super().__init__(timeout=120)
        self.target, self.sender, self.pattern, self.level = target, sender, pattern, level

    async def _guard(self, i: discord.Interaction) -> bool:
        if i.user.id != self.target.id:
            await i.response.send_message("Only the person this was sent to can answer.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, i: discord.Interaction, _):
        if not await self._guard(i):
            return
        live = await send_to_lovense(self.target.id, self.pattern, self.level)
        note = " (device command sent)" if live else " (roleplay only)"
        await i.response.edit_message(
            content=f"{self.target.mention} accepted **{self.pattern}** at level {self.level}{note}.",
            view=None)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, i: discord.Interaction, _):
        if not await self._guard(i):
            return
        await i.response.edit_message(content=f"{self.target.mention} declined.", view=None)


class LovenseView(discord.ui.View):
    def __init__(self, author, target):
        super().__init__(timeout=120)
        self.author, self.target = author, target
        self.pattern: Optional[str] = None
        self.level = 1

    async def _mine(self, i: discord.Interaction) -> bool:
        if i.user.id != self.author.id:
            await i.response.send_message("This menu isn't yours.", ephemeral=True)
            return False
        return True

    @discord.ui.select(placeholder="Pick a pattern...", options=[
        discord.SelectOption(label=l, value=v, description=d) for l, v, d in LOVENSE_PATTERNS])
    async def pick_pattern(self, i: discord.Interaction, sel: discord.ui.Select):
        if await self._mine(i):
            self.pattern = sel.values[0]
            await i.response.defer()

    @discord.ui.select(placeholder="Pick an intensity (1-5)...", options=[
        discord.SelectOption(label=f"Level {n}", value=n) for n in LEVELS])
    async def pick_level(self, i: discord.Interaction, sel: discord.ui.Select):
        if await self._mine(i):
            self.level = int(sel.values[0])
            await i.response.defer()

    @discord.ui.button(label="Send", style=discord.ButtonStyle.primary)
    async def send(self, i: discord.Interaction, _):
        if not await self._mine(i):
            return
        if not self.pattern:
            return await i.response.send_message("Pick a pattern first.", ephemeral=True)
        who = self.target or self.author
        if who.id == self.author.id:
            live = await send_to_lovense(who.id, self.pattern, self.level)
            return await i.response.edit_message(
                content=f"**{self.pattern}** at level {self.level}"
                        + (" sent." if live else " (roleplay only; use /lovensepair to link a toy)."),
                view=None)
        await i.response.edit_message(content="Request sent.", view=None)
        await i.channel.send(
            f"{who.mention}, {self.author.display_name} wants to send you "
            f"**{self.pattern}** (level {self.level}). Do you consent?",
            view=ConsentView(who, self.author, self.pattern, self.level))


# -------------------------------------------------------------------- cog
class SuccubusForward(commands.Cog, name="succubus_forward"):
    def __init__(self, bot):
        self.bot = bot
        self._added: list = []
        self.runner: Optional[web.AppRunner] = None

    async def cog_load(self):
        for n, v in ACTIONS.items():
            self._add(make_action(n, v))
        for n in REACTIONS:
            self._add(make_reaction(n))

        try:
            async with aiosqlite.connect(DB_PATH, timeout=5) as db:
                await db.execute(
                    "CREATE TABLE IF NOT EXISTS lovense_paired ("
                    "uid TEXT PRIMARY KEY, toys TEXT, domain TEXT, "
                    "https_port INTEGER, updated REAL)")
                await db.commit()
        except Exception:
            self.bot.logger.exception("Lovense: could not prepare the database")
            return

        if LOVENSE_TOKEN:
            try:
                app = web.Application(client_max_size=MAX_BODY)
                app.router.add_post("/lovense/callback", self.callback)
                self.runner = web.AppRunner(app)
                await self.runner.setup()
                await web.TCPSite(self.runner, "0.0.0.0", CALLBACK_PORT).start()
                self.bot.logger.info(f"Lovense callback listening on :{CALLBACK_PORT}")
            except OSError as e:
                self.bot.logger.error(
                    f"Lovense callback could not start on :{CALLBACK_PORT} ({e}). "
                    "Toy pairing is disabled; the rest of the cog still works.")
                if self.runner:
                    await self.runner.cleanup()
                self.runner = None

    def _add(self, cmd):
        if self.bot.get_command(cmd.name) is None:
            self.bot.add_command(cmd)
            self._added.append(cmd)

    async def cog_unload(self):
        for c in self._added:
            self.bot.remove_command(c.name)
        if self.runner:
            await self.runner.cleanup()

    async def callback(self, request: web.Request) -> web.Response:
        log = self.bot.logger
        try:
            if request.content_length and request.content_length > MAX_BODY:
                return web.json_response({"ok": False, "error": "too large"}, status=413)
            raw = await request.content.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY:
                return web.json_response({"ok": False, "error": "too large"}, status=413)
            try:
                data = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                return web.json_response({"ok": False, "error": "bad json"}, status=400)
            if not isinstance(data, dict):
                return web.json_response({"ok": False, "error": "bad payload"}, status=400)

            uid = str(data.get("uid", "")).strip()
            if not uid.isdigit():
                return web.json_response({"ok": False, "error": "bad uid"}, status=400)
            if not hmac.compare_digest(str(data.get("utoken", "")), utoken(uid)):
                log.warning(f"Lovense callback rejected for uid={uid} from {request.remote}")
                return web.json_response({"ok": False, "error": "forbidden"}, status=403)

            toys = data.get("toys", {})
            if not isinstance(toys, dict):
                toys = {}
            https_port = data.get("httpsPort")
            https_port = https_port if isinstance(https_port, int) else None

            try:
                async with aiosqlite.connect(DB_PATH, timeout=5) as db:
                    await db.execute(
                        "INSERT INTO lovense_paired (uid, toys, domain, https_port, updated) "
                        "VALUES (?,?,?,?,?) ON CONFLICT(uid) DO UPDATE SET toys=excluded.toys, "
                        "domain=excluded.domain, https_port=excluded.https_port, "
                        "updated=excluded.updated",
                        (uid, json.dumps(toys), str(data.get("domain") or "")[:255],
                         https_port, time.time()))
                    await db.commit()
            except Exception:
                log.exception("Lovense callback: database write failed")
                return web.json_response({"ok": False, "error": "server error"}, status=500)

            log.info(f"Lovense paired uid={uid} toys={len(toys)}")
            return web.json_response({"ok": True})
        except Exception:
            log.exception("Lovense callback: unexpected error")
            return web.json_response({"ok": False, "error": "server error"}, status=500)

    @commands.hybrid_command(name="lovense", description="Open the Lovense pattern menu")
    @app_commands.describe(member="Optional: who it's for (they must accept)")
    async def lovense(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        await ctx.send("Choose a pattern and intensity, then press Send.",
                       view=LovenseView(ctx.author, member), ephemeral=True)

    @commands.hybrid_command(name="lovensepair", description="Pair your Lovense toy (private)")
    async def lovensepair(self, ctx: commands.Context):
        if not LOVENSE_TOKEN:
            return await ctx.send("Lovense isn't configured.", ephemeral=True)
        uid = str(ctx.author.id)
        res = await lovense_post("getQrCode", {
            "uid": uid, "uname": ctx.author.display_name, "utoken": utoken(uid), "v": 2})
        qr = (res.get("data") or {}).get("qr")
        if not qr:
            return await ctx.send(
                f"Couldn't get a QR code ({res.get('message', 'unknown error')}). "
                "Check that the Callback URL is set in the Lovense dashboard.", ephemeral=True)
        e = discord.Embed(title="Scan with Lovense Remote",
                          description="Afterwards, run /lovensestatus to confirm.", color=0xB5179E)
        e.set_image(url=qr)
        await ctx.send(embed=e, ephemeral=True)

    @commands.hybrid_command(name="lovensestatus", description="Check whether your toy is paired")
    async def lovensestatus(self, ctx: commands.Context):
        ok = await is_paired(ctx.author.id)
        await ctx.send("Paired." if ok else "Not paired. Use /lovensepair.", ephemeral=True)

    @commands.hybrid_command(name="scmenu", description="List every forward command")
    async def scmenu(self, ctx: commands.Context):
        e = discord.Embed(title="Forward commands", color=0xB5179E)
        e.add_field(name="Actions", value=", ".join(f"`{n}`" for n in ACTIONS), inline=False)
        e.add_field(name="Reactions", value=", ".join(f"`{n}`" for n in REACTIONS), inline=False)
        e.add_field(name="Toys", value="`lovense`, `lovensepair`, `lovensestatus`", inline=False)
        e.set_footer(text=f"Use / or {ctx.prefix}")
        await ctx.send(embed=e, ephemeral=True)


async def setup(bot):
    await bot.add_cog(SuccubusForward(bot))
