import re
import asyncio
import discord
from discord import app_commands


_DURATION_RE = re.compile(r"^\s*(\d+)\s*([smhSMH])\s*$")


def _parse_duration_to_seconds(s: str) -> int:
    """
    Accepts: '30s', '5m', '2h' (case-insensitive, spaces ok)
    Returns seconds as int. Raises ValueError if invalid.
    """
    m = _DURATION_RE.match(s or "")
    if not m:
        raise ValueError("Invalid duration format")

    n = int(m.group(1))
    unit = m.group(2).lower()

    if n <= 0:
        raise ValueError("Duration must be > 0")

    if unit == "s":
        return n
    if unit == "m":
        return n * 60
    if unit == "h":
        return n * 3600

    raise ValueError("Invalid duration unit")


def register_timer(
    bot: discord.Client,
    *,
    guild_id: int,
    command_allowed,
    deny,
):
    async def _run_timer_and_announce(channel: discord.abc.Messageable, timer_name: str, seconds: int):
        await asyncio.sleep(seconds)
        # Post the final message publicly
        await channel.send(f"⚠️ {timer_name} now starting ⚠️")

    @bot.tree.command(
        name="timer",
        description="Start a named timer",
        guild=discord.Object(id=guild_id),
    )
    @app_commands.describe(
        name="Name of the timer",
        duration="Duration like 30s, 5m, 2h",
    )
    async def timer_cmd(interaction: discord.Interaction, name: str, duration: str):
        if not command_allowed(interaction, "timer"):
            await deny(interaction)
            return

        timer_name = (name or "").strip()
        if not timer_name:
            await interaction.response.send_message("❌ Timer name can’t be empty.", ephemeral=True)
            return

        try:
            seconds = _parse_duration_to_seconds(duration)
        except ValueError:
            await interaction.response.send_message(
                "❌ Duration must look like `30s`, `5m`, or `2h`.",
                ephemeral=True,
            )
            return

        # ACK quickly so the command doesn't time out
        await interaction.response.send_message(
            f"⏱️ Timer started: **{timer_name}** ({duration}). I’ll announce when it’s done.",
            ephemeral=True,
        )

        # Start the background timer
        bot.loop.create_task(_run_timer_and_announce(interaction.channel, timer_name, seconds))
