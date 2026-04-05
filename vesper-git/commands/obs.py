import time
import asyncio
import json
from pathlib import Path

import discord


MOVIE_STATE_FILE = Path("/app/web/static/movie.json")


def _movie_is_playing() -> bool:
    """
    Returns True if movie.json exists and has {"active": true}.
    Safe defaults: if missing or unreadable, treat as not playing.
    """
    try:
        if not MOVIE_STATE_FILE.is_file():
            return False
        data = json.loads(MOVIE_STATE_FILE.read_text(encoding="utf-8"))
        return bool(data.get("active", False))
    except Exception:
        return False


def register_obs(
    bot: discord.Client,
    *,
    guild_id: int,
    is_approved_user,
    command_allowed,
    deny,
    load_cooldowns,
    save_cooldowns,
    obs_adbreak_run_and_return,
):
    @bot.tree.command(
        name="adbreak",
        description="Run a random ad break (1h global cooldown; admins bypass)",
        guild=discord.Object(id=guild_id),
    )
    async def adbreak_cmd(interaction: discord.Interaction):
        if not command_allowed(interaction, "adbreak"):
            await deny(interaction)
            return

        # Disable adbreak while movie is active
        if _movie_is_playing():
            await interaction.response.send_message(
                "A movie is currently active — **/adbreak** is disabled right now.",
                ephemeral=True,
            )
            return

        now = int(time.time())
        is_admin = is_approved_user(interaction)

        if not is_admin:
            cooldown = 60 * 60

            data = load_cooldowns()
            last = int(data.get("_global", {}).get("adbreak", 0) or 0)
            remaining = cooldown - (now - last)

            if remaining > 0:
                m, s = divmod(remaining, 60)
                await interaction.response.send_message(
                    f"🕒 **/adbreak** is on global cooldown for **{m}m {s}s**.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)

            try:
                await asyncio.to_thread(obs_adbreak_run_and_return)
            except Exception as e:
                await interaction.followup.send(f"❌ OBS error: {e}", ephemeral=True)
                return

            data.setdefault("_global", {})["adbreak"] = now
            save_cooldowns(data)

            await interaction.followup.send("📺 Ad break triggered.", ephemeral=True)
            return

        # --- admin bypass ---
        await interaction.response.defer(ephemeral=True)
        try:
            await asyncio.to_thread(obs_adbreak_run_and_return)
        except Exception as e:
            await interaction.followup.send(f"❌ OBS error: {e}", ephemeral=True)
            return

        await interaction.followup.send("📺 Ad break triggered (admin bypass).", ephemeral=True)
