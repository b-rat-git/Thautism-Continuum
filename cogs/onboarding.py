"""Join roles, the Verify button and the /setup commands."""
import logging

import discord
from discord import app_commands
from discord.ext import commands

log = logging.getLogger(__name__)

RULES_PROMPT = ("Read the server rules, then press **Verify** to agree and open up the rest "
                "of the server.")
WELCOME = "You're in. Nothing else is needed, so go say hi when you're ready."


class VerifyView(discord.ui.View):
    """Persistent, so the button keeps working after a restart."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Verify", style=discord.ButtonStyle.success, custom_id="thautism:verify")
    async def verify(self, interaction: discord.Interaction, button: discord.ui.Button):
        await verify_member(interaction)


async def verify_member(interaction: discord.Interaction) -> None:
    config = interaction.client.store.settings(interaction.guild_id)
    member = interaction.user
    verified = interaction.guild.get_role(config["verified_role"] or 0)
    if verified is None:
        await interaction.response.send_message(
            "Verification is not set up yet. Please tell a moderator.", ephemeral=True)
        return
    try:
        await member.add_roles(verified, reason="Pressed Verify")
        unverified = [r for r in member.roles if r.id == config["unverified_role"]]
        if unverified:
            await member.remove_roles(*unverified, reason="Verified")
    except discord.HTTPException:
        log.warning("Could not verify %s", member.id, exc_info=True)
        await interaction.response.send_message(
            "That didn't work on our end, not yours. Please tell a moderator.", ephemeral=True)
        return
    await interaction.response.send_message(WELCOME, ephemeral=True)


@app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
class Onboarding(commands.GroupCog, name="onboarding", group_name="setup",
                  group_description="Configure the bot"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.store = bot.store

    async def cog_load(self):
        self.bot.add_view(VerifyView())

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        self.store.track(member.guild.id, member.id)
        if self.store.isolated(member.guild.id, member.id):
            return  # the jail module handles members who rejoin while jailed
        config = self.store.settings(member.guild.id)
        roles = [member.guild.get_role(config[k] or 0) for k in ("unverified_role", "level0_role")]
        roles = [role for role in roles if role]
        if roles:
            try:
                await member.add_roles(*roles, reason="New member")
            except discord.HTTPException:
                log.warning("Could not give join roles to %s", member.id, exc_info=True)

    @app_commands.command(description="Choose the roles the bot manages")
    async def roles(self, interaction: discord.Interaction, unverified: discord.Role,
                    verified: discord.Role, level0: discord.Role, level2: discord.Role,
                    level5: discord.Role, level10: discord.Role):
        chosen = {"unverified_role": unverified, "verified_role": verified, "level0_role": level0,
                  "level2_role": level2, "level5_role": level5, "level10_role": level10}
        if len({role.id for role in chosen.values()}) != len(chosen):
            await interaction.response.send_message("Pick a different role for each.", ephemeral=True)
            return
        blocked = [r.name for r in chosen.values() if not r.is_assignable()]
        if blocked:
            await interaction.response.send_message(
                f"I can't assign: {', '.join(blocked)}. Give me Manage Roles and drag my role "
                "above them.", ephemeral=True)
            return
        self.store.save_settings(interaction.guild_id, **{k: r.id for k, r in chosen.items()})
        await interaction.response.send_message("Roles saved.", ephemeral=True)

    @app_commands.command(description="Choose the introductions channel")
    async def intros(self, interaction: discord.Interaction,
                     channel: discord.TextChannel | discord.ForumChannel):
        self.store.save_settings(interaction.guild_id, intro_channel=channel.id)
        await interaction.response.send_message(f"Intros: {channel.mention}", ephemeral=True)

    @app_commands.command(description="Post the Verify button")
    async def panel(self, interaction: discord.Interaction, channel: discord.TextChannel):
        try:
            await channel.send(RULES_PROMPT, view=VerifyView())
        except discord.Forbidden:
            await interaction.response.send_message("I can't post there.", ephemeral=True)
            return
        await interaction.response.send_message("Posted.", ephemeral=True)

    @app_commands.command(description="Check what is still missing")
    async def status(self, interaction: discord.Interaction):
        problems = setup_problems(interaction.guild, self.store.settings(interaction.guild_id))
        await interaction.response.send_message(
            "\n".join(f"- {p}" for p in problems) or "Everything is set up.", ephemeral=True)


def setup_problems(guild: discord.Guild, config: dict) -> list[str]:
    """Plain-language list of what would stop the bot from working."""
    problems = []
    if not guild.me.guild_permissions.manage_roles:
        problems.append("Give me the Manage Roles permission.")
    for key, value in config.items():
        label = key.removesuffix("_role").removesuffix("_channel")
        if key == "intro_channel":
            if value is None or guild.get_channel(value) is None:
                problems.append("Pick the intro channel with `/setup intros`.")
        elif value is None or guild.get_role(value) is None:
            problems.append(f"The {label} role is not set. Use `/setup roles`.")
        elif not guild.get_role(value).is_assignable():
            problems.append(f"Drag my role above the {label} role.")
    return problems


async def setup(bot) -> None:
    await bot.add_cog(Onboarding(bot))
