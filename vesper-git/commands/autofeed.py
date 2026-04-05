import time
import random
import asyncio
from collections import deque
from pathlib import Path
from typing import Optional, Deque, Set, List

import discord


def register_autofeed(
    bot: discord.Client,
    *,
    guild_id: int,
    data_dir: str,  # kept for consistency
    command_allowed,  # not used for autofeed start/stop (public)
    deny,             # not used for autofeed start/stop (public)
):
    # ============================================================
    # CONFIG (EDIT THESE)
    # ============================================================

    # Where ALL messages/posts go (you provided this)
    AUTOFEED_TEXT_CHANNEL_ID = 1170273353068720138

    # The VOICE channel that triggers/keeps autofeed alive
    AUTOFEED_VOICE_CHANNEL_ID = 1170273353068720138  # <-- SET THIS

    # Media directory INSIDE the container
    AUTOFEED_MEDIA_DIR = "/mnt/deimos/shared-data/autofeed_media"

    POST_INTERVAL_SECONDS = 30
    PROMPT_COOLDOWN_SECONDS = 120
    DUPE_WINDOW = 50
    MAX_EMPTY_START_POSTS = 5

    # Images + gifs only (no videos)
    ALLOWED_EXTS = {
        ".jpg", ".jpeg", ".png", ".webp", ".gif",
        ".apng", ".bmp", ".tiff", ".tif", ".avif",
    }

    # ============================================================
    # STATE
    # ============================================================

    class _State:
        def __init__(self):
            self.enabled: bool = False
            self.task: Optional[asyncio.Task] = None
            self.lock: asyncio.Lock = asyncio.Lock()

            self.recent: Deque[str] = deque(maxlen=DUPE_WINDOW)

            self.last_prompt_ts: float = 0.0
            self.empty_post_count: int = 0

            # Media list cache
            self._media_cache: List[Path] = []
            self._media_cache_ts: float = 0.0

    state = _State()

    # ============================================================
    # HELPERS
    # ============================================================

    def _now() -> float:
        return time.time()

    async def _get_guild() -> Optional[discord.Guild]:
        return bot.get_guild(guild_id)

    async def _get_text_channel() -> Optional[discord.abc.Messageable]:
        g = await _get_guild()
        if not g:
            return None
        return g.get_channel(AUTOFEED_TEXT_CHANNEL_ID)

    async def _get_voice_channel() -> Optional[discord.abc.GuildChannel]:
        if not AUTOFEED_VOICE_CHANNEL_ID:
            return None
        g = await _get_guild()
        if not g:
            return None
        return g.get_channel(AUTOFEED_VOICE_CHANNEL_ID)

    async def _voice_member_count() -> int:
        vc = await _get_voice_channel()
        if not vc:
            return 0
        if isinstance(vc, (discord.VoiceChannel, discord.StageChannel)):
            return sum(1 for m in vc.members if not m.bot)
        return 0

    def _media_dir() -> Path:
        return Path(AUTOFEED_MEDIA_DIR)

    def _is_allowed(path: Path) -> bool:
        return path.is_file() and path.suffix.lower() in ALLOWED_EXTS

    def _key_for(path: Path) -> str:
        try:
            return str(path.relative_to(_media_dir()))
        except Exception:
            return path.name

    def _refresh_media_cache_if_needed():
        now = _now()
        if now - state._media_cache_ts < 60 and state._media_cache:
            return

        base = _media_dir()
        if not base.exists():
            state._media_cache = []
            state._media_cache_ts = now
            return

        files: List[Path] = []
        try:
            for p in base.rglob("*"):
                if _is_allowed(p):
                    files.append(p)
        except Exception:
            files = []

        state._media_cache = files
        state._media_cache_ts = now

    def _pick_next_media() -> Optional[Path]:
        _refresh_media_cache_if_needed()
        files = state._media_cache
        if not files:
            return None

        recent_set: Set[str] = set(state.recent)

        for _ in range(60):
            p = random.choice(files)
            if _key_for(p) not in recent_set:
                return p

        return random.choice(files)

    async def _send_text(msg: str):
        ch = await _get_text_channel()
        if not ch:
            return
        try:
            await ch.send(msg)
        except Exception:
            pass

    async def _send_media(path: Path):
        ch = await _get_text_channel()
        if not ch:
            return
        try:
            await ch.send(file=discord.File(str(path)))
        except Exception as e:
            await _send_text(f"⚠️ AutoFeed couldn’t send `{path.name}`: `{type(e).__name__}`")

    async def _stop_locked():
        """
        Stop the feed. Caller must already hold state.lock.
        Does NOT announce. (Announcing is handled by the caller to avoid duplicates.)
        """
        state.enabled = False
        state.empty_post_count = 0

        if state.task and not state.task.done():
            state.task.cancel()

        state.task = None

    async def _announce_stop(reason: str):
        # Always public in the autofeed channel
        await _send_text(reason)

    # ============================================================
    # auto embed
    # ============================================================

    class AutoFeedView(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=300)  # 5 minutes

        @discord.ui.button(label="Start AutoFeed", style=discord.ButtonStyle.success, emoji="✅")
        async def start_btn(self, interaction: discord.Interaction, _button: discord.ui.Button):
            async with state.lock:
                if state.enabled:
                    # start acknowledgement can be ephemeral
                    try:
                        await interaction.response.send_message("Already running", ephemeral=True)
                    except Exception:
                        pass
                    return

                state.enabled = True
                state.empty_post_count = 0
                state.task = asyncio.create_task(_feed_loop())

            try:
                await interaction.response.send_message("AutoFeed started", ephemeral=True)
            except Exception:
                pass

        @discord.ui.button(label="Stop AutoFeed", style=discord.ButtonStyle.danger, emoji="🛑")
        async def stop_btn(self, interaction: discord.Interaction, _button: discord.ui.Button):
            async with state.lock:
                if not state.enabled:
                    try:
                        await interaction.response.send_message("Not running right now.", ephemeral=True)
                    except Exception:
                        pass
                    return

                await _stop_locked()

            # STOP = PUBLIC message (no ephemeral)
            try:
                await interaction.response.send_message("🛑 AutoFeed stopped.")
            except Exception:
                # fallback: at least announce in channel
                await _announce_stop("🛑 AutoFeed stopped.")

        @discord.ui.button(label="Dismiss", style=discord.ButtonStyle.secondary, emoji="❌")
        async def dismiss_btn(self, interaction: discord.Interaction, _button: discord.ui.Button):
            try:
                await interaction.response.defer(ephemeral=True)
            except Exception:
                pass
            try:
                if interaction.message:
                    await interaction.message.delete()
            except Exception:
                pass

    async def _maybe_prompt():
        if not AUTOFEED_VOICE_CHANNEL_ID:
            return
        if state.enabled:
            return

        now = _now()
        if now - state.last_prompt_ts < PROMPT_COOLDOWN_SECONDS:
            return
        state.last_prompt_ts = now

        ch = await _get_text_channel()
        if not ch:
            return

        embed = discord.Embed(
            title="**AutoFeed™**",
            description=(
                "wanna be fed while you goon?\n"
                "Vesper will feed the chat every 30 seconds.\n\n"
                "**Stop anytime:** `/autofeed-stop`"
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Buttons work for everyone. Cooldown: 2 minutes.")

        try:
            await ch.send(embed=embed, view=AutoFeedView())
        except Exception:
            pass

    # ============================================================
    # FEED LOOP
    # ============================================================

    async def _feed_loop():
        """
        auto feeding gooners since 2026
        """
        try:
            await _send_text("AutoFeed started")
            while True:
                count = await _voice_member_count()

                if count <= 0:
                    state.empty_post_count += 1
                else:
                    state.empty_post_count = 0

                if state.empty_post_count >= MAX_EMPTY_START_POSTS:
                    async with state.lock:
                        await _stop_locked()
                    await _announce_stop("AutoFeed stopping (voice channel empty)")
                    return

                media = _pick_next_media()
                if not media:
                    async with state.lock:
                        await _stop_locked()
                    await _announce_stop(
                        "❌ AutoFeed couldn’t find any images/gifs in the media folder.\n"
                        f"Folder inside container: `{AUTOFEED_MEDIA_DIR}`"
                    )
                    return

                key = _key_for(media)
                state.recent.append(key)
                await _send_media(media)

                await asyncio.sleep(POST_INTERVAL_SECONDS)

        except asyncio.CancelledError:
            return
        except Exception as e:
            async with state.lock:
                await _stop_locked()
            await _announce_stop(f"⚠️ AutoFeed crashed: `{type(e).__name__}`")
            return

    # ============================================================
    # VOICE EVENT HOOK
    # ============================================================

    async def _on_voice_state_update(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        if member.guild.id != guild_id:
            return
        if member.bot:
            return
        if not AUTOFEED_VOICE_CHANNEL_ID:
            return

        before_id = before.channel.id if before and before.channel else None
        after_id = after.channel.id if after and after.channel else None

        if after_id == AUTOFEED_VOICE_CHANNEL_ID and before_id != after_id:
            await _maybe_prompt()

    bot.add_listener(_on_voice_state_update, "on_voice_state_update")

    # ============================================================
    # SLASH COMMANDS (PUBLIC)
    # ============================================================

    @bot.tree.command(
        name="autofeed-start",
        description="Start AutoFeed",
        guild=discord.Object(id=guild_id),
    )
    async def autofeed_start(interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        async with state.lock:
            if state.enabled:
                await interaction.followup.send("Already running", ephemeral=True)
                return

            state.enabled = True
            state.empty_post_count = 0
            state.task = asyncio.create_task(_feed_loop())

        await interaction.followup.send("AutoFeed started", ephemeral=True)

    @bot.tree.command(
        name="autofeed-stop",
        description="Stop AutoFeed",
        guild=discord.Object(id=guild_id),
    )
    async def autofeed_stop(interaction: discord.Interaction):
        async with state.lock:
            if not state.enabled:
                # Not a "stoppage" (nothing to stop), but keep it friendly + minimal
                await interaction.response.send_message("Not running right now.", ephemeral=True)
                return

            await _stop_locked()

        # STOP = PUBLIC message (no ephemeral)
        # If they run the command in the same channel, this is exactly what you want.
        try:
            await interaction.response.send_message("🛑 AutoFeed stopped.")
        except Exception:
            await _announce_stop("🛑 AutoFeed stopped.")
