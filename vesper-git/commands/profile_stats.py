"""
commands/profile_stats.py

Profile stat card backed by Meridian's databases (messages.db, voice.db, emojis.db).
Renders dynamic data onto a static template PNG selected by the user's role.
Tracking is handled entirely by Meridian — this module is read-only queries + rendering.
"""

import asyncio
import io
import os
import re
import sqlite3
import datetime
import urllib.request
from pathlib import Path
from typing import List, Optional, Set, Tuple

import emoji as _emoji_lib
import discord
from PIL import Image, ImageDraw, ImageFont
from pilmoji import Pilmoji


# ============================================================
# ROLE → TEMPLATE MAPPING
# ============================================================

# Ordered list of (role_id, template) — first matching role wins.
ROLE_TEMPLATE_MAP: list[tuple[int, str]] = [
    (1170852914307285144, "profile-template-special.png"),      # special — checked first, overrides gender roles
    (1172719205976649779, "profile-template-female.png"),       # female
    (1172719456477270078, "profile-template-genderfluid.png"),  # genderfluid
    (1172719316370731019, "profile-template-nb.png"),           # nb
    (1172719270728310864, "profile-template-male.png"),         # male
]

DEFAULT_TEMPLATE = "profile-template-noroles.png"
TEMPLATE_DIR = Path(__file__).parent.parent / "profile-templates"
MOD_ROLE_ID = 1170852914307285144   # special/mod role — pink username
MOD_NAME_COLOUR = (0xFF, 0x7A, 0xCC, 0xFF)


def _pick_template(member: discord.Member) -> Path:
    role_ids = {role.id for role in member.roles}
    for rid, tpl in ROLE_TEMPLATE_MAP:
        if rid in role_ids:
            return TEMPLATE_DIR / tpl
    return TEMPLATE_DIR / DEFAULT_TEMPLATE


# ============================================================
# COORDINATE MAP  (1280 × 1151 canvas)
# ============================================================

# ── Header ──
AV_X, AV_Y, AV_W, AV_H      = 17, 18, 99, 97    # avatar
ICON_X, ICON_Y, ICON_S       = 125, 74, 38        # server icon (small box left of server name)
NAME_X,   NAME_Y             = 125, 31            # display name
UNAME_X,  UNAME_Y            = 339, 31            # @username
SERVER_X, SERVER_Y           = 178, 82            # server name text
CREATED_X, CREATED_Y         = 730, 62            # account created date
JOINED_X,  JOINED_Y          = 1016, 62           # server joined date

# ── Server Ranks panel ──
MSG_RANK_X,   MSG_RANK_Y     = 395, 227
VOICE_RANK_X, VOICE_RANK_Y   = 395, 315

# ── Messages panel — value centres ──
M_VALUE_X  = 725
M_1D_Y     = 218
M_7D_Y     = 270
M_ALL_Y    = 328

# ── Voice panel — value centres ──
V_VALUE_X  = 1145
V_1D_Y     = 218
V_7D_Y     = 270
V_ALL_Y    = 328

# ── Channel rows (numbers rendered by template — do NOT draw our own) ──
CHAN_NAME_X   = 215                               # in the lighter-grey content area
CHAN_COUNT_RX = 570                               # post count right-align boundary

CHAN_ROW_Y = [488, 548, 609, 670, 731, 792, 853, 914, 975, 1036]

# ── Emoji rows ──
EMOJI_LABEL_X  = 700
EMOJI_IMG_SIZE = 22                               # custom Discord emoji image size (px)
EMOJI_TEXT_RX  = 995
EMOJI_REACT_RX = 1155

EMOJI_ROW_Y = CHAN_ROW_Y


# ============================================================
# FONTS
# ============================================================

def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for p in paths:
        try:
            return ImageFont.truetype(p, size=size)
        except Exception:
            pass
    return ImageFont.load_default()


# ============================================================
# DRAW HELPERS
# ============================================================

def _tlen(draw: ImageDraw.ImageDraw, text: str, font) -> float:
    try:
        return float(draw.textlength(text, font=font))
    except Exception:
        return float(len(text) * getattr(font, "size", 14) * 0.6)


def _fit(draw, text: str, font, max_w: int) -> str:
    if _tlen(draw, text, font) <= max_w:
        return text
    lo, hi, best = 0, len(text), "…"
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = text[:mid].rstrip() + "…"
        if _tlen(draw, cand, font) <= max_w:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _draw_right(draw, right_x: int, y: int, text: str, font, fill):
    w = int(_tlen(draw, text, font))
    draw.text((right_x - w, y), text, font=font, fill=fill)


def _draw_center(draw, cx: int, cy: int, text: str, font, fill):
    w = int(_tlen(draw, text, font))
    h = getattr(font, "size", 14)
    draw.text((cx - w // 2, cy - h // 2), text, font=font, fill=fill)


def _circle_mask(size: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    return mask


def _round_mask(w: int, h: int, r: int = 14) -> Image.Image:
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=r, fill=255)
    return mask


# ============================================================
# DATA FORMATTING
# ============================================================

def _fmt_count(n: int) -> str:
    if n >= 1_000_000:
        return f"{n/1_000_000:.1f}M"
    if n >= 10_000:
        return f"{n/1_000:.1f}k"
    if n >= 1_000:
        return f"{n/1_000:.2f}k"
    return f"{n:,}"


def _fmt_hours(seconds: int) -> str:
    h = seconds / 3600.0
    if h >= 1000:
        return f"{h:,.0f}h"
    if h >= 100:
        return f"{h:,.1f}h"
    return f"{h:.2f}h"


def _utc_today() -> str:
    return datetime.datetime.now(tz=datetime.timezone.utc).strftime("%Y-%m-%d")


def _utc_7d_start() -> str:
    today = datetime.datetime.now(tz=datetime.timezone.utc).date()
    return (today - datetime.timedelta(days=6)).strftime("%Y-%m-%d")


def _parse_custom_emoji(label: str) -> tuple[str, str] | None:
    """Return (emoji_id, ext) if label is a custom Discord emoji, else None."""
    m = re.match(r"<(a?):([^:]+):(\d+)>", label)
    if m:
        ext = "gif" if m.group(1) == "a" else "png"
        return m.group(3), ext
    return None


def _emoji_display_label(label: str) -> tuple[str, bool]:
    """Return (display_text, is_custom). Custom emojis become :name: text."""
    m = re.match(r"<a?:([^:]+):\d+>", label)
    if m:
        return f":{m.group(1)}:", True
    return label, False


def _shorten_emoji_name(name: str) -> str:
    """Strip noisy prefixes from emoji :names:.
    - Removes 'face_with_' prefix  (e.g. :face_with_spiral_eyes: → :spiral_eyes:)
    - Removes short all-lowercase letter prefix before _ (e.g. :rrr_foo: → :foo:, :a_bar: → :bar:)
    """
    inner = name.strip(":")
    inner = re.sub(r"^face_with_", "", inner)
    inner = re.sub(r"^[a-z]{1,4}_", "", inner)
    return f":{inner}:"


def _twemoji_url(char: str) -> str:
    """Return the twemoji CDN URL for a Unicode emoji character/sequence."""
    cps = [f"{ord(c):x}" for c in char if ord(c) != 0xfe0f]  # strip VS-16
    return f"https://cdn.jsdelivr.net/npm/twemoji@latest/assets/72x72/{'-'.join(cps)}.png"


# ============================================================
# CUSTOM DISCORD EMOJI IMAGE FETCHING
# ============================================================

def _fetch_url_image_sync(url: str, size: int) -> Image.Image | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Vesper/1.0"})
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = resp.read()
        img = Image.open(io.BytesIO(data)).convert("RGBA")
        return img.resize((size, size), Image.LANCZOS)
    except Exception:
        return None


async def _prefetch_emoji_images(top_emojis: list, size: int = EMOJI_IMG_SIZE) -> list:
    """Fetch images for all emoji entries — Discord CDN for custom, twemoji for unicode."""
    tasks = []
    for entry in top_emojis:
        parsed = _parse_custom_emoji(entry["label"])
        if parsed:
            eid, ext = parsed
            url = f"https://cdn.discordapp.com/emojis/{eid}.{ext}?size=32"
        else:
            url = _twemoji_url(entry["label"])
        tasks.append(asyncio.to_thread(_fetch_url_image_sync, url, size))
    results = await asyncio.gather(*tasks, return_exceptions=True)
    return [r if isinstance(r, Image.Image) else None for r in results]


# ============================================================
# MERIDIAN READER
# ============================================================

def _ro_conn(db_path: str) -> sqlite3.Connection:
    uri = f"file:{db_path}?nolock=1"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


class MeridianReader:
    def __init__(self, messages_db: str, voice_db: str, emoji_db: str) -> None:
        self._msg   = messages_db
        self._voice = voice_db
        self._emoji = emoji_db

    def get_message_counts(self, guild_id: str, user_id: str) -> Tuple[int, int, int]:
        today, d7 = _utc_today(), _utc_7d_start()
        con = _ro_conn(self._msg)
        try:
            one  = con.execute("SELECT COALESCE(SUM(count),0) n FROM message_counts WHERE guild_id=? AND user_id=? AND day=?",  (guild_id, user_id, today)).fetchone()["n"]
            sev  = con.execute("SELECT COALESCE(SUM(count),0) n FROM message_counts WHERE guild_id=? AND user_id=? AND day>=?", (guild_id, user_id, d7)).fetchone()["n"]
            all_ = con.execute("SELECT COALESCE(SUM(count),0) n FROM message_counts WHERE guild_id=? AND user_id=?",            (guild_id, user_id)).fetchone()["n"]
            return int(one), int(sev), int(all_)
        finally:
            con.close()

    def get_message_rank(self, guild_id: str, user_id: str) -> int:
        con = _ro_conn(self._msg)
        try:
            my = con.execute("SELECT COALESCE(SUM(count),0) n FROM message_counts WHERE guild_id=? AND user_id=?", (guild_id, user_id)).fetchone()["n"]
            return int(con.execute("SELECT COUNT(*)+1 rank FROM (SELECT user_id FROM message_counts WHERE guild_id=? GROUP BY user_id HAVING SUM(count)>?)", (guild_id, my)).fetchone()["rank"])
        finally:
            con.close()

    def get_top_channels(self, guild_id: str, user_id: str, limit: int = 10) -> List[Tuple[str, int]]:
        con = _ro_conn(self._msg)
        try:
            rows = con.execute("SELECT channel_id, COALESCE(SUM(count),0) c FROM message_counts WHERE guild_id=? AND user_id=? GROUP BY channel_id ORDER BY c DESC LIMIT ?", (guild_id, user_id, limit)).fetchall()
            return [(r["channel_id"], int(r["c"])) for r in rows]
        finally:
            con.close()

    def get_voice_counts(self, guild_id: str, user_id: str) -> Tuple[int, int, int]:
        today, d7 = _utc_today(), _utc_7d_start()
        now = int(datetime.datetime.now(tz=datetime.timezone.utc).timestamp())
        today_ts = int(datetime.datetime.strptime(today, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc).timestamp())
        d7_ts    = int(datetime.datetime.strptime(d7,    "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc).timestamp())
        con = _ro_conn(self._voice)
        try:
            one  = con.execute("SELECT COALESCE(SUM(seconds),0) n FROM voice_sessions WHERE guild_id=? AND user_id=? AND day=?",  (guild_id, user_id, today)).fetchone()["n"]
            sev  = con.execute("SELECT COALESCE(SUM(seconds),0) n FROM voice_sessions WHERE guild_id=? AND user_id=? AND day>=?", (guild_id, user_id, d7)).fetchone()["n"]
            all_ = con.execute("SELECT COALESCE(SUM(seconds),0) n FROM voice_sessions WHERE guild_id=? AND user_id=?",            (guild_id, user_id)).fetchone()["n"]
            # Add time from any ongoing live session (not yet committed to voice_sessions)
            live = con.execute(
                "SELECT joined_at FROM voice_live WHERE guild_id=? AND user_id=?",
                (guild_id, user_id),
            ).fetchone()
            if live:
                j = int(live["joined_at"])
                all_ += now - j
                sev  += now - max(j, d7_ts)
                one  += now - max(j, today_ts)
            return max(0, int(one)), max(0, int(sev)), max(0, int(all_))
        finally:
            con.close()

    def get_voice_rank(self, guild_id: str, user_id: str) -> int:
        con = _ro_conn(self._voice)
        try:
            my = con.execute("SELECT COALESCE(SUM(seconds),0) n FROM voice_sessions WHERE guild_id=? AND user_id=?", (guild_id, user_id)).fetchone()["n"]
            return int(con.execute("SELECT COUNT(*)+1 rank FROM (SELECT user_id FROM voice_sessions WHERE guild_id=? GROUP BY user_id HAVING SUM(seconds)>?)", (guild_id, my)).fetchone()["rank"])
        finally:
            con.close()

    def get_top_emojis(self, guild_id: str, user_id: str, limit: int = 10) -> List[dict]:
        con = _ro_conn(self._emoji)
        try:
            rows = con.execute(
                """SELECT emoji_label,
                          SUM(CASE WHEN source='text'     THEN count ELSE 0 END) text_count,
                          SUM(CASE WHEN source='reaction' THEN count ELSE 0 END) react_count,
                          SUM(count) total
                   FROM emoji_usage WHERE guild_id=? AND user_id=?
                   GROUP BY emoji_key ORDER BY total DESC LIMIT ?""",
                (guild_id, user_id, limit),
            ).fetchall()
            return [{"label": r["emoji_label"], "text_count": int(r["text_count"]), "react_count": int(r["react_count"])} for r in rows]
        finally:
            con.close()


# ============================================================
# GUILD ICON FETCH
# ============================================================

async def _fetch_guild_icon(guild: Optional[discord.Guild]) -> Optional[Image.Image]:
    if guild is None or guild.icon is None:
        return None
    try:
        data = await guild.icon.with_size(64).read()
        img  = Image.open(io.BytesIO(data)).convert("RGBA")
        return img.resize((ICON_S, ICON_S), Image.LANCZOS)
    except Exception:
        return None


# ============================================================
# STAT CARD RENDERER
# ============================================================

WHITE = (255, 255, 255, 255)
LIGHT = (220, 220, 220, 255)
MUTED = (160, 160, 160, 255)


async def render_statcard(
    *,
    member: discord.Member,
    guild_name: str,
    guild_icon: Optional[Image.Image],
    created_on: str,
    joined_on: str,
    messages: Tuple[int, int, int],
    voice_seconds: Tuple[int, int, int],
    msg_rank: int,
    voice_rank: int,
    top_channels: List[Tuple[str, int]],
    top_emojis: List[dict],
    emoji_images: List[Optional[Image.Image]],
    debug: bool = False,
) -> io.BytesIO:

    # ── Fonts ──
    f_name  = _font(26, bold=True)
    f_sub   = _font(18)
    f_date  = _font(22, bold=True)
    f_stat  = _font(26, bold=True)
    f_rank  = _font(28, bold=True)
    f_chan  = _font(20)
    f_count = _font(19)

    # ── Load template ──
    tpl_path = _pick_template(member)
    img = Image.open(tpl_path).convert("RGBA")
    d   = ImageDraw.Draw(img, "RGBA")

    # ── Avatar ──
    av_bytes = await member.display_avatar.with_size(128).read()
    av_img   = Image.open(io.BytesIO(av_bytes)).convert("RGBA").resize((AV_W, AV_H), Image.LANCZOS)
    img.paste(av_img, (AV_X, AV_Y), _round_mask(AV_W, AV_H, r=14))

    # ── Server icon (square with slight rounding to fill the template box) ──
    if guild_icon is not None:
        si = guild_icon.resize((ICON_S, ICON_S), Image.LANCZOS)
        img.paste(si, (ICON_X, ICON_Y), _round_mask(ICON_S, ICON_S, r=4))

    role_ids = {role.id for role in member.roles}
    name_fill = MOD_NAME_COLOUR if MOD_ROLE_ID in role_ids else WHITE

    # ── All text drawn via Pilmoji so Unicode emoji render as colour images ──
    with Pilmoji(img) as pm:
        # Header
        pm.text((NAME_X, NAME_Y), _fit(d, member.display_name, f_name, 208), font=f_name, fill=name_fill)

        uname = getattr(member, "name", "")
        if uname:
            pm.text((UNAME_X, UNAME_Y), _fit(d, f"@{uname}", f_sub, 200), font=f_sub, fill=LIGHT)

        pm.text((SERVER_X, SERVER_Y), _fit(d, guild_name, f_sub, 337), font=f_sub, fill=LIGHT)

        # Dates (plain ASCII — draw directly for speed)
        d.text((CREATED_X, CREATED_Y), created_on, font=f_date, fill=WHITE)
        d.text((JOINED_X,  JOINED_Y),  joined_on,  font=f_date, fill=WHITE)

        # Ranks
        _draw_right(d, MSG_RANK_X,   MSG_RANK_Y   - f_rank.size // 2, f"#{msg_rank}",   f_rank, WHITE)
        _draw_right(d, VOICE_RANK_X, VOICE_RANK_Y - f_rank.size // 2, f"#{voice_rank}", f_rank, WHITE)

        # Messages
        m1, m7, mall = messages
        _draw_center(d, M_VALUE_X, M_1D_Y,  _fmt_count(m1),   f_stat, WHITE)
        _draw_center(d, M_VALUE_X, M_7D_Y,  _fmt_count(m7),   f_stat, WHITE)
        _draw_center(d, M_VALUE_X, M_ALL_Y, _fmt_count(mall),  f_stat, WHITE)

        # Voice
        v1, v7, vall = voice_seconds
        _draw_center(d, V_VALUE_X, V_1D_Y,  _fmt_hours(v1),   f_stat, WHITE)
        _draw_center(d, V_VALUE_X, V_7D_Y,  _fmt_hours(v7),   f_stat, WHITE)
        _draw_center(d, V_VALUE_X, V_ALL_Y, _fmt_hours(vall),  f_stat, WHITE)

        # Top channels — pilmoji renders any emoji in the channel name
        for i, (ch_name, cnt) in enumerate(top_channels[:10]):
            y      = CHAN_ROW_Y[i]
            fy     = y - f_chan.size // 2
            cnt_str = _fmt_count(cnt)
            cnt_w   = int(_tlen(d, cnt_str, f_count))
            avail   = CHAN_COUNT_RX - CHAN_NAME_X - cnt_w - 16
            pm.text((CHAN_NAME_X, fy), _fit(d, ch_name, f_chan, avail), font=f_chan, fill=WHITE)
            _draw_right(d, CHAN_COUNT_RX, fy, cnt_str, f_count, LIGHT)

        # Emoji usage — [image] [:short_name:] | text_count | react_count
        for i, entry in enumerate(top_emojis[:10]):
            if i >= len(EMOJI_ROW_Y):
                break
            y      = EMOJI_ROW_Y[i]
            fy     = y - f_chan.size // 2
            img_y  = y - EMOJI_IMG_SIZE // 2

            emoji_img = emoji_images[i] if i < len(emoji_images) else None
            label_raw, is_custom = _emoji_display_label(entry["label"])

            if emoji_img is not None:
                # Paste image (custom Discord emoji or twemoji for unicode) — consistent centering
                img.paste(emoji_img, (EMOJI_LABEL_X, img_y), emoji_img)
                name_x = EMOJI_LABEL_X + EMOJI_IMG_SIZE + 4
            else:
                # Image fetch failed — fall back to pilmoji for unicode, plain text for custom
                if not is_custom:
                    pm.text((EMOJI_LABEL_X, fy), label_raw, font=f_chan, fill=WHITE)
                name_x = EMOJI_LABEL_X + f_chan.size + 4

            # :short_name: label
            if is_custom:
                display_name = _shorten_emoji_name(label_raw)
            else:
                display_name = _shorten_emoji_name(_emoji_lib.demojize(label_raw))
            avail = EMOJI_TEXT_RX - name_x - int(_tlen(d, _fmt_count(entry["text_count"]), f_count)) - 8
            d.text((name_x, fy), _fit(d, display_name, f_count, avail), font=f_count, fill=LIGHT)

            _draw_right(d, EMOJI_TEXT_RX,  fy, _fmt_count(entry["text_count"]),  f_count, WHITE)
            _draw_right(d, EMOJI_REACT_RX, fy, _fmt_count(entry["react_count"]), f_count, WHITE)

    # ── Debug overlay ──
    if debug:
        gf = _font(11)
        for x in range(0, 1281, 50):
            d.line((x, 0, x, 1151), fill=(255, 255, 255, 22))
            d.text((x + 1, 2), str(x), font=gf, fill=(255, 255, 0, 180))
        for y in range(0, 1152, 50):
            d.line((0, y, 1280, y), fill=(255, 255, 255, 22))
            d.text((2, y + 1), str(y), font=gf, fill=(255, 255, 0, 180))
        for label, (ax, ay) in {
            "av":      (AV_X, AV_Y),
            "icon":    (ICON_X, ICON_Y),
            "name":    (NAME_X, NAME_Y),
            "created": (CREATED_X, CREATED_Y),
            "joined":  (JOINED_X, JOINED_Y),
            "m_rank":  (MSG_RANK_X, MSG_RANK_Y),
            "v_rank":  (VOICE_RANK_X, VOICE_RANK_Y),
            "m1":      (M_VALUE_X, M_1D_Y),
            "v1":      (V_VALUE_X, V_1D_Y),
            "ch1":     (CHAN_NAME_X, CHAN_ROW_Y[0]),
            "em1":     (EMOJI_LABEL_X, EMOJI_ROW_Y[0]),
        }.items():
            d.ellipse((ax-4, ay-4, ax+4, ay+4), fill=(255, 80, 80, 220))
            d.text((ax + 6, ay - 8), label, font=gf, fill=(255, 80, 80, 220))

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return buf


# ============================================================
# REGISTER
# ============================================================

def register_profile_stats(
    bot: discord.Client,
    *,
    guild_id: int,
    messages_db_path: str,
    voice_db_path: str,
    emoji_db_path: str,
    command_allowed,
    deny,
    allowed_user_ids: Optional[Set[int]] = None,
):
    guild_id_str = str(guild_id)
    reader  = MeridianReader(messages_db_path, voice_db_path, emoji_db_path)
    allowed = {int(x) for x in allowed_user_ids} if allowed_user_ids else None

    async def _build(interaction: discord.Interaction, target: discord.Member, *, debug: bool) -> discord.File:
        uid = str(target.id)

        created_on = target.created_at.strftime("%-d %b %Y")
        joined_on  = target.joined_at.strftime("%-d %b %Y") if target.joined_at else "Unknown"

        messages      = reader.get_message_counts(guild_id_str, uid)
        voice_seconds = reader.get_voice_counts(guild_id_str, uid)
        msg_rank      = reader.get_message_rank(guild_id_str, uid)
        voice_rank    = reader.get_voice_rank(guild_id_str, uid)

        raw_channels = reader.get_top_channels(guild_id_str, uid, limit=10)
        top_channels: List[Tuple[str, int]] = []
        for ch_id, cnt in raw_channels:
            ch = interaction.guild.get_channel(int(ch_id)) if interaction.guild else None
            name = f"#{ch.name}" if ch and hasattr(ch, "name") else f"#{ch_id}"
            top_channels.append((name, cnt))

        top_emojis = reader.get_top_emojis(guild_id_str, uid, limit=10)

        emoji_images, guild_icon = await asyncio.gather(
            _prefetch_emoji_images(top_emojis, size=EMOJI_IMG_SIZE),
            _fetch_guild_icon(interaction.guild),
        )

        buf = await render_statcard(
            member=target,
            guild_name=interaction.guild.name if interaction.guild else "Server",
            guild_icon=guild_icon,
            created_on=created_on,
            joined_on=joined_on,
            messages=messages,
            voice_seconds=voice_seconds,
            msg_rank=msg_rank,
            voice_rank=voice_rank,
            top_channels=top_channels,
            top_emojis=top_emojis,
            emoji_images=emoji_images,
            debug=debug,
        )
        return discord.File(buf, filename="profile_debug.png" if debug else "profile.png")

    def _ok(interaction: discord.Interaction) -> bool:
        if allowed is not None and int(interaction.user.id) not in allowed:
            return False
        return command_allowed(interaction, "profile")

    @bot.tree.command(
        name="profile",
        description="Show a stat card for a server member.",
        guild=discord.Object(id=guild_id),
    )
    async def profile_cmd(interaction: discord.Interaction, user: Optional[discord.Member] = None):
        if not _ok(interaction):
            await deny(interaction)
            return
        await interaction.response.defer(ephemeral=False)
        target: discord.Member = user or interaction.user  # type: ignore
        if not isinstance(target, discord.Member):
            await interaction.followup.send("❌ Could not resolve that user.")
            return
        try:
            await interaction.followup.send(file=await _build(interaction, target, debug=False))
        except Exception as e:
            await interaction.followup.send(f"❌ Profile failed: `{e}`")

    @bot.tree.command(
        name="profiledebug",
        description="Profile card with coordinate grid overlay.",
        guild=discord.Object(id=guild_id),
    )
    async def profiledebug_cmd(interaction: discord.Interaction, user: Optional[discord.Member] = None):
        if not _ok(interaction):
            await deny(interaction)
            return
        await interaction.response.defer(ephemeral=True)
        target: discord.Member = user or interaction.user  # type: ignore
        if not isinstance(target, discord.Member):
            await interaction.followup.send("❌ Could not resolve that user.", ephemeral=True)
            return
        try:
            await interaction.followup.send(file=await _build(interaction, target, debug=True), ephemeral=True)
        except Exception as e:
            await interaction.followup.send(f"❌ Debug failed: `{e}`", ephemeral=True)

    print("[profile_stats] Registered /profile + /profiledebug")
