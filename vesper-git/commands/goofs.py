import os
import random
import json
import time
from pathlib import Path
from typing import Any, Dict, List

import discord


# ============================================================
# GLOBAL COOLDOWN CONFIG (LILY ONLY)
# ============================================================

GOOFS_COOLDOWNS_PATH = Path("/app/data/goofs_cooldowns.json")
LILY_COOLDOWN_SECONDS = 24 * 60 * 60  # 24 hours

PRIORITY_USER_ID = int(os.getenv("LILY_PRIORITY_USER_ID", "0") or "0")
PRIORITY_WINDOW_SECONDS = 120


def _load_goofs_cooldowns() -> Dict[str, Any]:
    try:
        if not GOOFS_COOLDOWNS_PATH.exists():
            return {}
        return json.loads(GOOFS_COOLDOWNS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_goofs_cooldowns(data: Dict[str, Any]) -> None:
    GOOFS_COOLDOWNS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = GOOFS_COOLDOWNS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(GOOFS_COOLDOWNS_PATH)


def _format_remaining(seconds_left: int) -> str:
    seconds_left = max(0, int(seconds_left))
    hours = seconds_left // 3600
    minutes = (seconds_left % 3600) // 60

    if hours > 0:
        h = f"{hours} hour" + ("s" if hours != 1 else "")
        m = f"{minutes} minute" + ("s" if minutes != 1 else "")
        return f"{h} {m}"

    return f"{minutes} minute" + ("s" if minutes != 1 else "")


def _is_exempt(interaction: discord.Interaction) -> bool:
    raw = (os.getenv("OWNER_USER_ID", "") or "").strip()
    if raw:
        try:
            return interaction.user.id == int(raw)
        except Exception:
            pass

    try:
        if interaction.guild and interaction.guild.owner_id:
            return interaction.user.id == interaction.guild.owner_id
    except Exception:
        pass

    return False


def _list_files_recursive(root: str) -> List[str]:
    out: List[str] = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in files:
            if fn.startswith("."):
                continue
            out.append(os.path.join(base, fn))
    return out


def _get_user_vc(interaction: discord.Interaction):
    try:
        return interaction.user.voice.channel
    except Exception:
        return None


# ============================================================

def register_goofs(
    bot: discord.Client,
    *,
    guild_id: int,
    media_dir: str,
    quotes_dir: str,
    command_allowed,
    deny,
    get_random_media,
    get_random_quote,
):

    # ============================================================
    # PARADISE POINTS RESET HOOK (LILY)
    # ============================================================

    def reset_lily_cooldown():
        data = _load_goofs_cooldowns()
        if not isinstance(data, dict):
            data = {}

        if "lily" in data:
            data["lily"]["last_ts"] = 0
            data["lily"]["priority_until"] = 0
            _save_goofs_cooldowns(data)

    if not hasattr(bot, "paradise_reset_callbacks"):
        bot.paradise_reset_callbacks = {}

    bot.paradise_reset_callbacks["reset_lily"] = reset_lily_cooldown

    # ============================================================
    # MEDIA COMMANDS
    # ============================================================

    def media_command(name, description, folder):
        @bot.tree.command(
            name=name,
            description=description,
            guild=discord.Object(id=guild_id),
        )
        async def _cmd(interaction: discord.Interaction):
            if not command_allowed(interaction, name):
                await deny(interaction)
                return

            await interaction.response.defer()
            path = get_random_media(f"{media_dir}/{folder}", f"media:{name}")
            if not path:
                await interaction.followup.send("No media found.", ephemeral=True)
                return
            await interaction.followup.send(file=discord.File(path))

        return _cmd

    media_command("luna", "zippy woah", "luna")
    media_command("getstupid", "get really fucking stupid bro", "getstupid")
    media_command("alice", "subject to DMCA", "alice")

    # ============================================================
    # CRUMB
    # ============================================================

    CRUMB_ROOT = "/mnt/deimos/shared-data/autofeed_media"

    CRUMB_ALLOWED_CHANNEL_IDS = {
        1173266285946228826,
        1170273353068720138,
    }

    @bot.tree.command(
        name="crumb",
        description="a crumb of pornography",
        guild=discord.Object(id=guild_id),
    )
    async def crumb_cmd(interaction: discord.Interaction):

        if interaction.channel_id not in CRUMB_ALLOWED_CHANNEL_IDS:
            await interaction.response.send_message(
                "Not in this channel bestie",
                ephemeral=True,
            )
            return

        await interaction.response.defer()

        if not os.path.isdir(CRUMB_ROOT):
            await interaction.followup.send("AutoFeed folder not found in container.")
            return

        files = _list_files_recursive(CRUMB_ROOT)
        if not files:
            await interaction.followup.send("No files found in AutoFeed folder.")
            return

        pick = random.choice(files)
        await interaction.followup.send(file=discord.File(pick))

    # ============================================================
    # LILY
    # ============================================================

    @bot.tree.command(
        name="lily",
        description="korton crit",
        guild=discord.Object(id=guild_id),
    )
    async def lily_cmd(interaction: discord.Interaction):

        if not command_allowed(interaction, "lily"):
            await deny(interaction)
            return

        # Must be in VC with at least 2 people
        vc = _get_user_vc(interaction)
        if not vc or len([m for m in vc.members if not m.bot]) < 2:
            await interaction.response.send_message(
                "You need at least 2 people in voice chat.",
                ephemeral=True,
            )
            return

        now = int(time.time())
        exempt = _is_exempt(interaction)

        data = _load_goofs_cooldowns()
        if not isinstance(data, dict):
            data = {}

        state = data.get("lily")
        if not isinstance(state, dict):
            state = {}

        last_ts = int(state.get("last_ts", 0) or 0)
        last_user_name = str(state.get("last_user_name", "") or "someone")
        priority_until = int(state.get("priority_until", 0) or 0)

        if not exempt:
            # --- Still on cooldown ---
            if last_ts and (now - last_ts) < LILY_COOLDOWN_SECONDS:
                remaining = LILY_COOLDOWN_SECONDS - (now - last_ts)
                remaining_str = _format_remaining(remaining)
                await interaction.response.send_message(
                    f"Lily will be available again in {remaining_str} — {last_user_name} used it.",
                )
                return

            # --- Cooldown just expired: open or extend priority window ---
            if last_ts and priority_until <= now:
                priority_until = now + PRIORITY_WINDOW_SECONDS
                state["priority_until"] = priority_until
                data["lily"] = state
                _save_goofs_cooldowns(data)

            # --- Inside priority window and not the priority user ---
            if now < priority_until and interaction.user.id != PRIORITY_USER_ID:
                remaining = priority_until - now
                remaining_str = _format_remaining(remaining)
                await interaction.response.send_message(
                    f"Lily is reserved for a moment. Try again in {remaining_str}.",
                    ephemeral=True,
                )
                return

        # --- All checks passed: send the image ---
        await interaction.response.defer()

        path = get_random_media(f"{media_dir}/lily", "media:lily")
        if not path:
            await interaction.followup.send("No media found.", ephemeral=True)
            return

        await interaction.followup.send(file=discord.File(path))

        # Save cooldown state and reset priority window
        data["lily"] = {
            "last_ts": now,
            "last_user_id": interaction.user.id,
            "last_user_name": interaction.user.display_name,
            "priority_until": 0,
        }
        _save_goofs_cooldowns(data)

    # ============================================================
    # EVERYTHING ELSE (UNCHANGED)
    # ============================================================

    media_command("cora", "secondary korton woah", "cora")
    media_command("billie", "tales from a divorcee", "billie")
    media_command("sahar", "ما شاء الله", "sahar")
    media_command("apollo", "A king doesn’t chase tribute. It arrives.", "apollo")
    media_command("sportsfan", "the damaging effects of poppers", "sportsfan")
    media_command("pix", "number one Kiw-e-bimbo", "pix")
    media_command("husband", "for the girlies and boylies", "husband")
    media_command("aww", "pick-me-up", "aww")
    media_command("portrait", "ping claire if you want one", "portrait")
    media_command("dgt", "chupie woah", "dgt")
    media_command("danielle", "tux woah", "danielle")
    media_command("chupie", "now in 3d!", "chupie")
    media_command("oil", "grease up brah", "oil")

    def quote_command(name, description, file):
        @bot.tree.command(
            name=name,
            description=description,
            guild=discord.Object(id=guild_id),
        )
        async def _cmd(interaction: discord.Interaction):

            if not command_allowed(interaction, name):
                await deny(interaction)
                return

            await interaction.response.defer()

            quote = get_random_quote(f"{quotes_dir}/{file}", f"quote:{name}")
            if not quote:
                await interaction.followup.send("No quotes found.", ephemeral=True)
                return

            await interaction.followup.send(quote)

        return _cmd

    quote_command("wankbattle", "wankbattle rules", "wb.txt")
    quote_command("sissytask", "sissy task", "sissytask.txt")

    # ============================================================
    # DMREQ
    # ============================================================

    @bot.tree.command(
        name="dmreq",
        description="random dm request",
        guild=discord.Object(id=guild_id),
    )
    async def dmreq_cmd(interaction: discord.Interaction):

        if not command_allowed(interaction, "dmreq"):
            await deny(interaction)
            return

        await interaction.response.defer()

        quote = get_random_quote("/app/quotes/dmreq.txt", "quote:dmreq")
        if not quote:
            await interaction.followup.send("❌ No dmreq quotes found.", ephemeral=True)
            return

        path = get_random_media("/app/media/dmreq", "media:dmreq")
        if not path:
            await interaction.followup.send("❌ No dmreq media found.", ephemeral=True)
            return

        await interaction.followup.send(
            content=quote,
            file=discord.File(path),
        )
    # ============================================================
    # MIXED
    # ============================================================

    def mixed_command(name, description, media_folder, quote_file):

        @bot.tree.command(
            name=name,
            description=description,
            guild=discord.Object(id=guild_id),
        )
        async def _cmd(interaction: discord.Interaction):

            if not command_allowed(interaction, name):
                await deny(interaction)
                return

            await interaction.response.defer()

            if random.choice([True, False]):
                path = get_random_media(f"{media_dir}/{media_folder}", f"mixed:{name}:media")
                if not path:
                    await interaction.followup.send("❌ No media found.", ephemeral=True)
                    return
                await interaction.followup.send(file=discord.File(path))
            else:
                quote = get_random_quote(f"{quotes_dir}/{quote_file}", f"mixed:{name}:quote")
                if not quote:
                    await interaction.followup.send("❌ No quotes found.", ephemeral=True)
                    return
                await interaction.followup.send(quote)

        return _cmd

    mixed_command("ujuj", "thronz ui bibbo", "ujuj", "ujuj.txt")
    mixed_command("iris", "Angel Puss dopamine button", "iris", "iris.txt")

    # ============================================================
    # ALLEGATIONS
    # ============================================================

    def allegations_command(name, description, quote_file):

        @bot.tree.command(
            name=name,
            description=description,
            guild=discord.Object(id=guild_id),
        )
        async def _cmd(interaction: discord.Interaction):

            if not command_allowed(interaction, name):
                await deny(interaction)
                return

            await interaction.response.defer()

            voice_members = []
            for vc in interaction.guild.voice_channels:
                voice_members.extend(vc.members)

            if not voice_members:
                await interaction.followup.send("❌ No one is in voice right now.", ephemeral=True)
                return

            target = random.choice(voice_members)

            allegation = get_random_quote(f"{quotes_dir}/{quote_file}", f"allegation:{name}")
            if not allegation:
                await interaction.followup.send("❌ No allegations found.", ephemeral=True)
                return

            await interaction.followup.send(f"**{target.display_name}** {allegation}")

        return _cmd

    allegations_command("allegations", "The truth will out", "allegations.txt")

    # ============================================================
    # ADD ALLEGATION
    # ============================================================

    @bot.tree.command(
        name="addallegation",
        description="Add a new allegation to the pool",
        guild=discord.Object(id=guild_id),
    )
    async def add_allegation_cmd(interaction: discord.Interaction, text: str):

        if not command_allowed(interaction, "addallegation"):
            await deny(interaction)
            return

        if len(text.strip()) < 5:
            await interaction.response.send_message("❌ That allegation is too short.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        allegations_file = f"{quotes_dir}/allegations.txt"
        os.makedirs(os.path.dirname(allegations_file), exist_ok=True)

        with open(allegations_file, "a", encoding="utf-8") as f:
            f.write("\n---\n")
            f.write(text.strip())
            f.write("\n")

        await interaction.followup.send("✅ Allegation added successfully.")

    # ============================================================
    # ADD DMREQ
    # ============================================================

    @bot.tree.command(
        name="adddmreq",
        description="Add a DM request",
        guild=discord.Object(id=guild_id),
    )
    async def add_dmreq(interaction: discord.Interaction, text: str):

        if not command_allowed(interaction, "adddmreq"):
            await deny(interaction)
            return

        if len(text.strip()) < 5:
            await interaction.response.send_message("❌ Too short.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        with open(f"{quotes_dir}/dmreq.txt", "a", encoding="utf-8") as f:
            f.write("\n---\n")
            f.write(text.strip())
            f.write("\n")

        await interaction.followup.send("✅ Added!")