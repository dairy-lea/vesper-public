import discord
from discord import app_commands
from discord.ext import commands


def register_sleepytime(
    bot: commands.Bot,
    *,
    guild_id: int,
    command_allowed,
    deny,
    dest_vc_id: int,
    announce_channel_id: int,
    log_channel_id: int,
):
    @bot.tree.command(
        name="sleepytime",
        description="who up falling asleep in vc again?",
        guild=discord.Object(id=guild_id),
    )
    @app_commands.describe(user="Who should be tucked into bed?")
    async def sleepytime_cmd(interaction: discord.Interaction, user: discord.Member):
        # Channel / permission rules
        if not command_allowed(interaction, "sleepytime"):
            await deny(interaction)
            return

        # Target must be in voice
        if not user.voice or not user.voice.channel:
            await interaction.response.send_message(
                f"❌ {user.display_name} isn’t in voice right now.",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("❌ Guild not found.", ephemeral=True)
            return

        dest_vc = guild.get_channel(dest_vc_id)
        if not isinstance(dest_vc, discord.VoiceChannel):
            await interaction.response.send_message(
                "❌ Sleepytime destination is not a voice channel.",
                ephemeral=True,
            )
            return

        from_vc = user.voice.channel

        # Attempt move
        try:
            await user.move_to(
                dest_vc,
                reason=f"/sleepytime by {interaction.user.display_name}",
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ I don’t have permission to move members (Move Members).",
                ephemeral=True,
            )
            return
        except Exception as e:
            await interaction.response.send_message(
                f"❌ Failed to move user: {e}",
                ephemeral=True,
            )
            return

        # Acknowledge command
        await interaction.response.send_message(
            f"Tucked {user.display_name} into bed.",
            ephemeral=True,
        )

        mover_name = interaction.user.display_name
        moved_name = user.display_name

        # Announcement message (no mentions)
        announce_text = (
            f"😴 {mover_name} has tucked you into bed.\n"
            f"We hope you sleep well, {moved_name} <3"
        )

        # Clean moderation log message
        log_text = f"{mover_name} used /sleepytime on {moved_name}"

        announce_ch = guild.get_channel(announce_channel_id)
        log_ch = guild.get_channel(log_channel_id)

        if isinstance(announce_ch, discord.TextChannel):
            try:
                await announce_ch.send(announce_text)
            except Exception:
                pass

        if isinstance(log_ch, discord.TextChannel):
            try:
                await log_ch.send(log_text)
            except Exception:
                pass
