# ============================================================
# IMPORTS
# ============================================================

import os
import json
import time
import random
import threading
import re
import asyncio
from pathlib import Path
import uuid

import emoji as emoji_lib
import discord
from discord.ext import commands

from commands.vstats import register_vstats
from commands.spotify_queue import register_spotify_queue
from commands.spotify_auth import register_spotify_auth
from commands.spotify_overlay import start_spotify_overlay_task
from commands.goofs import register_goofs
from commands.emoji_stats import register_emoji_stats
from commands.profile_stats import register_profile_stats
from commands.sonic import register_sonic
from commands.help import register_help
from commands.obs import register_obs
from commands.timer import register_timer
from commands.sleepytime import register_sleepytime
from commands.autofeed_submission import register_autofeed_submission
from commands.webm_to_mp4 import register_webm_to_mp4
from commands.gamba import register_gamba
from commands.russianroulette import register_russianroulette
from commands.paradise_points import register_paradise_points
from commands.paradisepoll import register_paradisepoll
from commands.sobriety import register_sobriety
from health import record_error
from commands.status import register_status
from commands.watched import register_watched

# /submission instructions command
from commands.submission import register_submission

import web.server as webserver


# ============================================================
# BASIC CONFIG — EDIT THESE
# ============================================================

GUILD_ID = 1170273352489910323
TOKEN = os.getenv("DISCORD_TOKEN", "").strip()

BASE_DIR = Path(__file__).parent

MEDIA_DIR = Path(os.getenv("MEDIA_DIR", "/app/shared/media"))

# ============================================================
# DM MEDIA SUBMISSIONS (users DM attachments + a tag like "luna")
# ============================================================

ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".webm"}
MAX_SUBMISSION_BYTES = 45 * 1024 * 1024  # 45MB
MAX_ATTACHMENTS_PER_DM = 10

# Logs channel (where submission logs get posted)
MEDIA_SUBMISSION_LOG_CHANNEL_ID = 1402368218286522583

MEDIA_CATEGORIES = {
    "luna": {
        "folder": f"{MEDIA_DIR}/luna",
        "desc": "Bratty Luna content",
    },
    "alice": {
        "folder": f"{MEDIA_DIR}/alice",
        "desc": "Alice Delish content",
    },
    "aww": {
        "folder": f"{MEDIA_DIR}/aww",
        "desc": "Cute, wholesome animal content",
    },
    "portrait": {
        "folder": f"{MEDIA_DIR}/portrait",
        "desc": "For Claire's portraits",
    },
    "sonic": {
        "folder": f"{MEDIA_DIR}/sonic",
        "desc": "Sonic porn, unironically",
    },
    "sportsfan": {
        "folder": f"{MEDIA_DIR}/sportsfan",
        "desc": "Screenshots of crazy sportsfan interactions",
    },
    "husband": {
        "folder": f"{MEDIA_DIR}/husband",
        "desc": "Pictures of possums for King Possum",
    },
    "danielle": {
        "folder": f"{MEDIA_DIR}/danielle",
        "desc": "Danielle Mercedie Content",
    },
    "sahar": {
        "folder": f"{MEDIA_DIR}/sahar",
        "desc": "Saharbby Content",
    },
        "chupie": {
        "folder": f"{MEDIA_DIR}/chupie",
        "desc": "foods or drinks that rotate",
    },
        "dmreq": {
        "folder": f"{MEDIA_DIR}/dmreq",
        "desc": "hung daddies desperate for dms",
    },
        "oil": {
        "folder": f"{MEDIA_DIR}/oil",
        "desc": "any oilers?",
    },
}

QUOTES_DIR = BASE_DIR / "quotes"
DATA_DIR = BASE_DIR / "data"
os.makedirs(DATA_DIR, exist_ok=True)

VSTATS_DB_PATH = DATA_DIR / "vesper_stats.sqlite"
VSTATS_SEED_TOTAL_COMMANDS = 2716  # <-- CHANGE THIS to your starting total


# ============================================================
# CONTROL PANEL (LOCAL WEB UI PASSWORD)
# ============================================================

CONTROL_PASSWORD = os.getenv("CONTROL_PASSWORD", "").strip()



# ============================================================
# OBS WEBSOCKET CONFIG
# ============================================================

OBS_HOST = "192.168.1.44"     # PC
OBS_PORT = 4455              # default for OBS 28+
OBS_PASSWORD = "k0J5QXHhSse6r3Qf"

OBS_ADBREAK_SCENE = "AdBreak"
OBS_ADBREAK_INPUT = "AdBreakVLC"  # your VLC input name in OBS
OBS_ADBREAK_VLC_SOURCE = OBS_ADBREAK_INPUT

ADBREAK_VIDEO_SECONDS = 13
STINGER_SECONDS = 2


# ============================================================
# MASTER CONTROL
# ============================================================

OWNER_USER_ID = int(os.getenv("OWNER_USER_ID", "0") or "0")
_admin_ids_raw = os.getenv("ADMIN_USER_IDS", "")
ADMIN_USER_IDS = {int(x.strip()) for x in _admin_ids_raw.split(",") if x.strip().isdigit()}
APPROVED_USER_IDS = {OWNER_USER_ID} | ADMIN_USER_IDS

_supersonic_raw = os.getenv("SUPERSONIC_SUPPORTER_IDS", "")
SUPERSONIC_SUPPORTER_IDS = {int(x.strip()) for x in _supersonic_raw.split(",") if x.strip().isdigit()}

LILY_PRIORITY_USER_ID = int(os.getenv("LILY_PRIORITY_USER_ID", "0") or "0")
MAIN_COMMAND_CHANNEL_ID = 1173266285946228826
INVITE_CHANNEL_ID = 123456789012345678
INVITE_LOG_CHANNEL_ID = 1174819679559241818
BOT_INVITE_WELCOME_CHANNEL_ID = 1170273352489910326
EMOJI_COMMAND_CHANNEL_ID = 1173443572809355267

# ✅ Emoji live tracker status messages will go here (safe default)
STATUS_CHANNEL_ID = MEDIA_SUBMISSION_LOG_CHANNEL_ID


# ============================================================
# ACCESS HELPERS
# ============================================================

def is_approved_user(interaction: discord.Interaction) -> bool:
    return interaction.user.id in APPROVED_USER_IDS

def command_allowed(interaction: discord.Interaction, command_name: str) -> bool:
    if is_approved_user(interaction):
        return True

    cid = interaction.channel.id

    if cid == INVITE_CHANNEL_ID:
        return command_name == "invite"

    emoji_cmds = {
        "emoji",
        "emoji-query",
        "emoji-leaderboard",
        "emoji-reacts",
        "emoji-usage",
        "bottom",
    }
    if cid == EMOJI_COMMAND_CHANNEL_ID and command_name in emoji_cmds:
        return True

    return cid == MAIN_COMMAND_CHANNEL_ID

async def deny(interaction: discord.Interaction):
    await interaction.response.send_message(
        "You aren't cool enough to run commands in this channel. "
        "https://throne.com/silly_hallie if you want to be cool",
        ephemeral=True
    )


# ============================================================
# DISCORD SETUP
# ============================================================

intents = discord.Intents.default()
intents.voice_states = True
intents.members = True
intents.guilds = True

# ✅ Needed for emoji tracking in message text.
# Also requires enabling "Message Content Intent" in Discord Developer Portal.
intents.message_content = True

# These are safe; default() usually already includes them, but leaving as-is.
intents.messages = True
intents.reactions = True

from ratelimit import VesperCommandTree, rate_limiter
bot = commands.Bot(command_prefix="!", intents=intents, tree_cls=VesperCommandTree)


# ============================================================
# DM SUBMISSION HELPERS
# ============================================================

async def _log_media_submission(user: discord.User, tag: str, saved_filename: str):
    try:
        ch = bot.get_channel(int(MEDIA_SUBMISSION_LOG_CHANNEL_ID))
        if not ch:
            return
        await ch.send(
            f"<{user}> added a file **{saved_filename}** to **{tag}**"
        )
    except Exception:
        pass


def _dm_submission_help_text(extra: str = "") -> str:
    tags = "\n".join(
        f"• `{k}` — {(MEDIA_CATEGORIES[k].get('desc') or '').strip() or 'No description set yet.'}"
        for k in sorted(MEDIA_CATEGORIES.keys())
    ) or "No categories configured."

    types_str = ", ".join(sorted(ALLOWED_EXTS)) if ALLOWED_EXTS else "None configured"

    parts = []
    if extra:
        parts.append(extra)

    parts.append(
        "📥 To submit media:\n"
        "1) Attach an image/video\n"
        "2) In the message text, type a tag like `luna`\n\n"
        f"**Supported file types:** {types_str}\n\n"
        f"**Available tags:**\n{tags}"
    )
    return "\n\n".join(parts)


async def handle_dm_media_submission(message: discord.Message) -> bool:
    # Only DMs
    if message.guild is not None:
        return False

    if message.author.bot:
        return False

    # ---- NEW: "list" command in DMs ----
    content = (message.content or "").strip()
    if content and content.lower() == "list":
        await message.channel.send(_dm_submission_help_text())
        return True

    # Must include at least one attachment to be treated as a submission
    if not message.attachments:
        return False

    # Need a tag in message text
    if not content:
        await message.channel.send(
            _dm_submission_help_text(extra="🛑 Please include a tag in your message text.")
        )
        return True

    # Tag is first word, case-insensitive. Anything after it is ignored.
        # Tag is first word, case-insensitive. Anything after it is ignored.
    tag = content.split()[0].strip().lower()

    # ✅ Don't clash with AutoFeed submissions (handled by commands/autofeed_submission.py)
    # If the user DM's "feed" + attachments, ignore it here so the autofeed listener can process it.
    if tag == "feed":
        return False

    if tag not in MEDIA_CATEGORIES:
        await message.channel.send(_dm_submission_help_text(extra=f"🛑 Unknown tag: `{tag}`"))
        return True


    # Require the user to be in your server (prevents random DM spam from strangers)
    guild = bot.get_guild(GUILD_ID)
    if guild is not None:
        member = guild.get_member(message.author.id)
        if member is None:
            await message.channel.send("🛑 You need to be in the server to submit media.")
            return True

    dest_folder = Path(MEDIA_CATEGORIES[tag]["folder"])
    dest_folder.mkdir(parents=True, exist_ok=True)

    atts = message.attachments[:MAX_ATTACHMENTS_PER_DM]
    saved_names = []

    for att in atts:
        filename = (att.filename or "upload").strip()
        ext = os.path.splitext(filename)[1].lower()

        if ext not in ALLOWED_EXTS:
            await message.channel.send(_dm_submission_help_text(extra=f"🛑 Unsupported file type: `{ext}`"))
            return True

        if att.size and att.size > MAX_SUBMISSION_BYTES:
            await message.channel.send(
                _dm_submission_help_text(
                    extra=f"🛑 File too large: {att.size/1024/1024:.1f}MB (max {MAX_SUBMISSION_BYTES/1024/1024:.0f}MB)"
                )
            )
            return True

        ts = int(time.time())
        shortid = uuid.uuid4().hex[:10]
        safe_name = f"vesper_{tag}_{ts}_{message.author.id}_{shortid}{ext}"
        save_path = dest_folder / safe_name

        try:
            await att.save(save_path)
        except Exception as e:
            await message.channel.send(f"❌ Save failed: {type(e).__name__}: {e}")
            return True

        saved_names.append(safe_name)
        await _log_media_submission(message.author, tag, safe_name)

    preview = "\n".join(f"• `{n}`" for n in saved_names[:3])
    if len(saved_names) > 3:
        preview += f"\n• …and {len(saved_names) - 3} more"

    await message.channel.send(
        f"✅ Saved **{len(saved_names)}** file(s) to `{tag}`. Thanks!\n{preview}"
    )
    return True



# ============================================================
# WEB SERVER (OBS OVERLAY + CONTROL PANEL)
# ============================================================

webserver.set_control(bot, guild_id=GUILD_ID, password=CONTROL_PASSWORD)
threading.Thread(target=webserver.run, daemon=True).start()

VOICE_FILE = BASE_DIR / "web/static/voice_state.json"

NOODLE_GUILD_ID   = 925078129419104266
NOODLE_CHANNEL_ID = 1202056476026216448
NOODLE_FILE       = BASE_DIR / "web/static/voice_state_noodle.json"


# ============================================================
# ANTI-DUPE CACHE (LAST 10)
# ============================================================

RECENT_CACHE_SIZE = 10
recent_cache = {}

def _pick_nodupe(key, pool):
    if not pool:
        return None

    used = recent_cache.setdefault(key, [])

    choices = [x for x in pool if x not in used]
    if not choices:
        used.clear()
        choices = pool.copy()

    choice = random.choice(choices)
    used.append(choice)

    if len(used) > RECENT_CACHE_SIZE:
        used.pop(0)

    return choice


# ============================================================
# RANDOM HELPERS
# ============================================================

def get_random_media(folder, cache_key):
    if not os.path.isdir(folder):
        return None

    files = [
        os.path.join(folder, f)
        for f in os.listdir(folder)
        if f.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".mp3"))
    ]
    return _pick_nodupe(cache_key, files)

def get_random_quote(file_path, cache_key):
    if not os.path.isfile(file_path):
        return None

    with open(file_path, "r", encoding="utf-8") as f:
        blocks = [b.strip() for b in f.read().split("---") if b.strip()]
    return _pick_nodupe(cache_key, blocks)

def get_invite_channel(guild: discord.Guild):
    for channel in guild.text_channels:
        if channel.permissions_for(guild.me).create_instant_invite:
            return channel
    return None

def obs_adbreak_run_and_return():
    import time
    from obsws_python import ReqClient

    cl = ReqClient(host=OBS_HOST, port=OBS_PORT, password=OBS_PASSWORD)

    prev_scene = cl.get_current_program_scene().current_program_scene_name
    cl.set_current_program_scene(OBS_ADBREAK_SCENE)

    restarted = False
    try:
        cl.trigger_media_input_action(
            OBS_ADBREAK_VLC_SOURCE,
            "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_RESTART"
        )
        restarted = True
    except Exception:
        restarted = False

    if not restarted:
        try:
            item_id = cl.get_scene_item_id(OBS_ADBREAK_SCENE, OBS_ADBREAK_VLC_SOURCE).scene_item_id
            cl.set_scene_item_enabled(OBS_ADBREAK_SCENE, item_id, False)
            time.sleep(0.15)
            cl.set_scene_item_enabled(OBS_ADBREAK_SCENE, item_id, True)
        except Exception:
            pass

    wait_s = STINGER_SECONDS + ADBREAK_VIDEO_SECONDS + 0.25
    time.sleep(wait_s)

    cl.set_current_program_scene(prev_scene)


# ============================================================
# COOLDOWNS (shared by obs + sonic)
# ============================================================

COOLDOWN_FILE = f"{DATA_DIR}/cooldowns.json"

def load_cooldowns():
    if not os.path.isfile(COOLDOWN_FILE):
        return {}
    with open(COOLDOWN_FILE, "r", encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return {}

def save_cooldowns(data):
    with open(COOLDOWN_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


# ============================================================
# REGISTER COMMAND MODULES
# ============================================================
register_paradisepoll(
    bot,
    guild_id=GUILD_ID
)
register_sobriety(
    bot,
    guild_id=GUILD_ID
)
register_paradise_points(
    bot,
    guild_id=GUILD_ID,
    approved_user_ids=APPROVED_USER_IDS,
)
register_vstats(
    bot,
    guild_id=GUILD_ID,
    approved_user_ids=APPROVED_USER_IDS,
    db_path=VSTATS_DB_PATH,
    seed_total_commands=VSTATS_SEED_TOTAL_COMMANDS,
)
register_spotify_queue(
    bot,
    guild_id=GUILD_ID,
    command_allowed=command_allowed,
    deny=deny,
)
register_spotify_auth(
    bot,
    guild_id=GUILD_ID,
    approved_user_ids=APPROVED_USER_IDS,
)

register_goofs(
    bot,
    guild_id=GUILD_ID,
    media_dir=MEDIA_DIR,
    quotes_dir=QUOTES_DIR,
    command_allowed=command_allowed,
    deny=deny,
    get_random_media=get_random_media,
    get_random_quote=get_random_quote,
)

register_emoji_stats(
    bot,
    guild_id=GUILD_ID,
    command_allowed=command_allowed,
    deny=deny,
    excluded_channel_ids=set(),  # add channel IDs here later if you WANT to exclude
)


register_sonic(
    bot,
    guild_id=GUILD_ID,
    media_dir=MEDIA_DIR,
    command_allowed=command_allowed,
    deny=deny,
    is_approved_user=is_approved_user,
    load_cooldowns=load_cooldowns,
    save_cooldowns=save_cooldowns,
    get_random_media=get_random_media,
)

register_help(
    bot,
    guild_id=GUILD_ID,
)

register_obs(
    bot,
    guild_id=GUILD_ID,
    is_approved_user=is_approved_user,
    command_allowed=command_allowed,
    deny=deny,
    load_cooldowns=load_cooldowns,
    save_cooldowns=save_cooldowns,
    obs_adbreak_run_and_return=obs_adbreak_run_and_return,
)



register_timer(
    bot,
    guild_id=GUILD_ID,
    command_allowed=command_allowed,
    deny=deny,
)
register_gamba(
    bot,
    guild_id=GUILD_ID,
)
register_russianroulette(
    bot,
    guild_id=GUILD_ID,
)

SLEEPYTIME_DEST_VC_ID = int(os.getenv("SLEEPYTIME_DEST_VC_ID", "0") or "0")
SLEEPYTIME_ANNOUNCE_CHANNEL_ID = int(os.getenv("SLEEPYTIME_ANNOUNCE_CHANNEL_ID", "0") or "0")
SLEEPYTIME_LOG_CHANNEL_ID = int(os.getenv("SLEEPYTIME_LOG_CHANNEL_ID", "0") or "0")

register_sleepytime(
    bot,
    guild_id=GUILD_ID,
    command_allowed=command_allowed,
    deny=deny,
    dest_vc_id=SLEEPYTIME_DEST_VC_ID,
    announce_channel_id=SLEEPYTIME_ANNOUNCE_CHANNEL_ID,
    log_channel_id=SLEEPYTIME_LOG_CHANNEL_ID,
)

register_status(
    bot,
    guild_id=GUILD_ID,
    owner_user_id=OWNER_USER_ID,
)

register_watched(
    bot,
    guild_id=GUILD_ID,
    trusted_user_ids=[OWNER_USER_ID],
)

register_submission(
    bot,
    guild_id=GUILD_ID,
    command_allowed=command_allowed,
    deny=deny,
    categories=MEDIA_CATEGORIES,
    allowed_exts=ALLOWED_EXTS,
)


register_autofeed_submission(
    bot,
    guild_id=1170273352489910323,
    command_allowed=command_allowed,
    deny=deny,
)
register_webm_to_mp4(
    bot,
    guild_id=1170273352489910323,
    data_dir=DATA_DIR,
    log_channel_id=1402368218286522583,
    max_attachment_mb=45,
)
register_profile_stats(
    bot,
    guild_id=GUILD_ID,
    messages_db_path=os.getenv("MESSAGES_DB_PATH", "/app/meridian-data/messages.db"),
    voice_db_path=os.getenv("VOICE_DB_PATH", "/app/meridian-data/voice.db"),
    emoji_db_path=os.getenv("EMOJI_DB_PATH", "/app/meridian-data/emojis.db"),
    command_allowed=command_allowed,
    deny=deny,
)


# ============================================================
# OBS OVERLAY — VOICE STATE EXPORT
# ============================================================

def write_voice_state(guild: discord.Guild):
    voice_data = []

    for vc in guild.voice_channels:
        if not vc.members:
            continue

        members = []
        for m in vc.members:
            vs = m.voice
            members.append({
                "name": m.display_name,
                "avatar": str(m.display_avatar.url) if m.display_avatar else "",
                "self_mute": vs.self_mute if vs else False,
                "self_deaf": vs.self_deaf if vs else False,
                "server_mute": vs.mute if vs else False,
                "server_deaf": vs.deaf if vs else False,
                "streaming": vs.self_stream if vs else False,
            })

        voice_data.append({
            "channel": vc.name,
            "members": members
        })

    VOICE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = VOICE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(voice_data, f, indent=2)
    tmp.replace(VOICE_FILE)

def write_noodle_voice_state(guild: discord.Guild):
    channel = guild.get_channel(NOODLE_CHANNEL_ID)
    members = []
    if channel:
        for m in channel.members:
            vs = m.voice
            members.append({
                "name": m.display_name,
                "streaming": vs.self_stream if vs else False,
            })

    data = {"count": len(members), "streamers": [m["name"] for m in members if m["streaming"]]}
    NOODLE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = NOODLE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    tmp.replace(NOODLE_FILE)


@bot.event
async def on_voice_state_update(member, before, after):
    if member.guild and member.guild.id == GUILD_ID:
        write_voice_state(member.guild)
    if member.guild and member.guild.id == NOODLE_GUILD_ID:
        write_noodle_voice_state(member.guild)
    if hasattr(bot, "paradise_on_voice_update"):
        await bot.paradise_on_voice_update(member, before, after)


# ============================================================
# MESSAGE HANDLER (DM submissions first, then server logic)
# ============================================================

@bot.event
async def on_message(message: discord.Message):
    global _last_sonic_ts

    # -------------------------
    # Gamba shadow silence
    # -------------------------
    if hasattr(bot, "silenced_users") and message.author.id in bot.silenced_users:
        try:
            await message.delete()
        except:
            pass
        return

    # ✅ DM submissions first
    try:
        handled = await handle_dm_media_submission(message)
        if handled:
            return
    except Exception as e:
        record_error("dm_media_submission", e)

    # --- Existing server-only logic below ---
    if not message.guild or message.guild.id != GUILD_ID:
        await bot.process_commands(message)
        return

    if message.author.bot:
        return

    content = (message.content or "")
    content_l = content.lower()

    await bot.process_commands(message)


# ============================================================
# READY
# ============================================================

@bot.event
async def on_ready():
    guild = bot.get_guild(GUILD_ID)
    if guild:
        write_voice_state(guild)

    webserver.set_bot_loop(asyncio.get_event_loop())

    noodle = bot.get_guild(NOODLE_GUILD_ID)
    if noodle:
        write_noodle_voice_state(noodle)

    asyncio.create_task(start_spotify_overlay_task(poll_seconds=15.0))

    async def _cleanup_ratelimiter():
        while not bot.is_closed():
            await asyncio.sleep(600)
            rate_limiter.cleanup()
    asyncio.create_task(_cleanup_ratelimiter())

    guild_obj = discord.Object(id=GUILD_ID)

    await bot.tree.sync(guild=guild_obj)

    print("==== REGISTERED COMMANDS ====")
    for cmd in bot.tree.get_commands(guild=guild_obj):
        print(f"CMD: {cmd.name}")

    print(f"✅ Logged in as {bot.user}")

@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: Exception):
    record_error("app_command", error)
    try:
        if interaction.response.is_done():
            await interaction.followup.send("❌ Command error (logged).", ephemeral=True)
        else:
            await interaction.response.send_message("❌ Command error (logged).", ephemeral=True)
    except Exception:
        pass

@bot.event
async def on_error(event_method: str, *args, **kwargs):
    import sys
    exc = sys.exc_info()[1]
    if exc:
        record_error(f"event:{event_method}", exc)


# ============================================================
# START BOT
# ============================================================

bot.run(TOKEN)