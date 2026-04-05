import os
import time
import json
import asyncio
import re
import urllib.request
import urllib.parse

from pathlib import Path
from typing import List, Optional, Tuple

import discord
from discord import app_commands
from discord.ext import commands
from obsws_python import ReqClient


VIDEO_EXTS = (".mp4", ".mkv", ".mov", ".m4v", ".avi", ".webm")

_IMDB_ID_RE = re.compile(r"/title/(tt\d{7,8})/")


def _norm_unc_join(base_unc: str, parts: List[str]) -> str:
    """
    Accepts base_unc from .env (often written with escaped backslashes like \\\\server\\\\share\\\\)
    and returns a real UNC path for OBS like \\server\share\path\to\file.
    """
    base = (base_unc or "").strip()

    # Normalize doubled backslashes down to singles
    while "\\\\" in base:
        base = base.replace("\\\\", "\\")

    # Ensure UNC begins with double backslash
    if not base.startswith("\\\\"):
        if base.startswith("\\"):
            base = "\\" + base
        else:
            base = "\\\\" + base.lstrip("\\/")

    if not base.endswith("\\"):
        base += "\\"

    cleaned = [p.strip("\\/") for p in parts if p]
    return base + "\\".join(cleaned)


def _write_movie_json(static_dir: Path, active: bool, title: str, start_ts: int, duration_s: int):
    payload = {
        "active": bool(active),
        "title": title,
        "start_ts": int(start_ts),
        "duration_s": int(duration_s),
        "ts": int(time.time()),
    }
    static_dir.mkdir(parents=True, exist_ok=True)
    out = static_dir / "movie.json"
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(out)


def _list_top_level_folders(movies_root: Path) -> List[str]:
    if not movies_root.is_dir():
        return []
    items = [p.name for p in movies_root.iterdir() if p.is_dir()]
    items.sort(key=lambda s: s.lower())
    return items


def _find_main_video_file(folder: Path, max_depth: int = 2) -> Optional[Path]:
    """
    Choose the "main" video file by picking the largest file found within max_depth.
    max_depth=0 => only inside folder
    max_depth=1 => folder + 1 level deep
    etc.
    """
    if not folder.is_dir():
        return None

    best: Optional[Tuple[int, Path]] = None

    queue: List[Tuple[Path, int]] = [(folder, 0)]
    while queue:
        cur, depth = queue.pop(0)

        try:
            for child in cur.iterdir():
                if child.is_file() and child.name.lower().endswith(VIDEO_EXTS):
                    try:
                        size = child.stat().st_size
                    except Exception:
                        size = 0
                    if best is None or size > best[0]:
                        best = (size, child)

                elif child.is_dir() and depth < max_depth:
                    queue.append((child, depth + 1))
        except Exception:
            continue

    return best[1] if best else None


def _parse_title_year(folder_name: str) -> tuple[str, str]:
    """
    Best effort parse for 'Title (2024)'.
    Returns (title, year_str_or_empty).
    """
    s = (folder_name or "").strip()
    m = re.match(r"^(.*)\s+\((\d{4})\)\s*$", s)
    if m:
        return m.group(1).strip(), m.group(2)
    return s, ""


def _load_imdb_cache(cache_file: Path) -> dict:
    try:
        if cache_file.is_file():
            return json.loads(cache_file.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_imdb_cache(cache_file: Path, data: dict) -> None:
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(cache_file)
    except Exception:
        pass


def _fetch_imdb_link_sync(query: str) -> str:
    """
    Fetch IMDb "find" results page and return first title URL if found.
    Runs synchronously; call via asyncio.to_thread().
    """
    q = urllib.parse.quote_plus(query)
    url = f"https://www.imdb.com/find/?q={q}&s=tt&ttype=ft"

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; VesperBot/1.0; +https://example.invalid)"
        },
        method="GET",
    )

    with urllib.request.urlopen(req, timeout=12) as resp:
        html = resp.read().decode("utf-8", errors="ignore")

    m = _IMDB_ID_RE.search(html)
    if not m:
        return ""
    ttid = m.group(1)
    return f"https://www.imdb.com/title/{ttid}/"


# ===========================
# VLC VIDEO SOURCE HELPERS
# ===========================

def _vlc_playlist_single(path: str) -> dict:
    """
    VLC Video Source uses a 'playlist' array (instead of 'local_file').
    """
    return {
        "playlist": [
            {
                "value": path,
                "hidden": False,
                "selected": True,
            }
        ],
        # You can omit these if you prefer controlling in OBS UI
        "loop": False,
        "shuffle": False,
    }


def register_movie(
    bot: commands.Bot,
    *,
    guild_id: int,
    command_allowed,
    deny,
    is_owner_user_id: int,
    obs_host: str,
    obs_port: int,
    obs_password: str,
    movies_root_in_container: str = "/movies",
    movies_unc_base: str = "",
    countdown_scene: str = "MovieCountdown",
    player_scene: str = "MoviePlayer",
    media_input_name: str = "MovieMedia",  # <-- VLC Video Source input name in OBS
    home_scene: str = "Hallievision - Home",
    countdown_seconds: int = 300,
    cache_ttl_seconds: int = 600,
    search_depth: int = 2,
):
    movies_root = Path(movies_root_in_container)
    static_dir = Path("/app/web/static")

    imdb_cache_file = Path("/app/data/imdb_cache.json")
    imdb_cache = _load_imdb_cache(imdb_cache_file)

    # In-memory folder cache (for autocomplete)
    cache = {"folders": [], "ts": 0.0}

    # Prevent overlapping movie tasks
    current_task: Optional[asyncio.Task] = None

    # Remember where to post "Now playing"
    last_movie_channel_id: Optional[int] = None

    def get_folders_cached() -> List[str]:
        now = time.time()
        if (now - cache["ts"]) > cache_ttl_seconds or not cache["folders"]:
            cache["folders"] = _list_top_level_folders(movies_root)
            cache["ts"] = now
        return cache["folders"]

    async def folder_autocomplete(interaction: discord.Interaction, current: str):
        folders = get_folders_cached()
        cur = (current or "").lower().strip()

        if cur:
            filtered = [f for f in folders if cur in f.lower()]
        else:
            filtered = folders

        return [app_commands.Choice(name=f, value=f) for f in filtered[:25]]

    async def _post_now_playing(folder_name: str):
        # Find the channel object again (Discord objects can go stale)
        if not last_movie_channel_id:
            return
        ch = bot.get_channel(last_movie_channel_id)
        if ch is None:
            return

        # Build IMDb link (cached, best effort)
        imdb_url = ""
        try:
            cache_key = folder_name
            imdb_url = imdb_cache.get(cache_key, "")

            if not imdb_url:
                title, year = _parse_title_year(folder_name)
                query = f"{title} {year}".strip()
                imdb_url = await asyncio.to_thread(_fetch_imdb_link_sync, query)

                if imdb_url:
                    imdb_cache[cache_key] = imdb_url
                    _save_imdb_cache(imdb_cache_file, imdb_cache)
        except Exception:
            imdb_url = ""

        # Output format requested:
        # <existing text>
        # <imdb link>
        if imdb_url:
            await ch.send(f"🎬 Now playing: {folder_name}\n{imdb_url}")
        else:
            await ch.send(f"🎬 Now playing: {folder_name}")

    async def run_movie_flow(folder_name: str):
        nonlocal current_task

        cl = ReqClient(host=obs_host, port=obs_port, password=obs_password)

        # 1) Switch to countdown scene + write overlay JSON
        start_ts = int(time.time())
        _write_movie_json(static_dir, True, folder_name, start_ts, countdown_seconds)
        cl.set_current_program_scene(countdown_scene)

        # 2) Wait countdown
        await asyncio.sleep(countdown_seconds)

        # 3) Find main movie file
        folder_path = movies_root / folder_name
        main_file = _find_main_video_file(folder_path, max_depth=search_depth)

        if not main_file:
            _write_movie_json(static_dir, False, "", 0, countdown_seconds)
            try:
                cl.set_current_program_scene(home_scene)
            except Exception:
                pass
            current_task = None
            return

        # 4) Translate to UNC path for Windows OBS
        rel_parts = list(main_file.relative_to(movies_root).parts)
        obs_file = _norm_unc_join(movies_unc_base, rel_parts)

        # 5) Switch to player scene, set VLC playlist, restart
        cl.set_current_program_scene(player_scene)

        # VLC Video Source: playlist instead of local_file
        cl.set_input_settings(
            media_input_name,
            _vlc_playlist_single(obs_file),
            overlay=True
        )

        try:
            cl.trigger_media_input_action(
                media_input_name,
                "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_RESTART"
            )
        except Exception:
            pass

        # 6) Post now playing + IMDb (after movie starts)
        try:
            await _post_now_playing(folder_name)
        except Exception:
            pass

        # 7) Mark overlay inactive (countdown is done)
        _write_movie_json(static_dir, False, "", 0, countdown_seconds)

        current_task = None

    @bot.tree.command(name="movie", description="Start a movie with a countdown", guild=discord.Object(id=guild_id))
    @app_commands.describe(name="Movie folder name")
    @app_commands.autocomplete(name=folder_autocomplete)
    async def movie_cmd(interaction: discord.Interaction, name: str):
        nonlocal current_task, last_movie_channel_id

        if interaction.user.id != is_owner_user_id:
            await interaction.response.send_message("Nope 🙂", ephemeral=True)
            return

        if not command_allowed(interaction, "movie"):
            await deny(interaction)
            return

        if current_task and not current_task.done():
            await interaction.response.send_message(
                "🎬 A movie is already queued/playing. Use /moviestop if you need to stop it.",
                ephemeral=True
            )
            return

        folder_path = movies_root / name
        if not folder_path.is_dir():
            await interaction.response.send_message("I can’t find that folder in /movies.", ephemeral=True)
            return

        # Remember where to post "Now playing"
        last_movie_channel_id = interaction.channel.id if interaction.channel else None

        # Ack immediately so Discord doesn't time out
        await interaction.response.send_message(
            f"🎟️ Movie queued: **{name}**\nStarting in **{countdown_seconds // 60} minutes**…",
            ephemeral=False
        )

        current_task = asyncio.create_task(run_movie_flow(name))

    @bot.tree.command(name="moviestop", description="Stop the current movie and return home", guild=discord.Object(id=guild_id))
    async def moviestop_cmd(interaction: discord.Interaction):
        nonlocal current_task

        if interaction.user.id != is_owner_user_id:
            await interaction.response.send_message("Nope 🙂", ephemeral=True)
            return

        if not command_allowed(interaction, "moviestop"):
            await deny(interaction)
            return

        # Cancel any running countdown/movie task
        if current_task and not current_task.done():
            current_task.cancel()
            try:
                await current_task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
            current_task = None

        cl = ReqClient(host=obs_host, port=obs_port, password=obs_password)

        # Stop playback if supported
        try:
            cl.trigger_media_input_action(
                media_input_name,
                "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_STOP"
            )
        except Exception:
            pass

        # Clear VLC playlist (removes it from the VLC source)
        try:
            cl.set_input_settings(
                media_input_name,
                {"playlist": []},
                overlay=True
            )
        except Exception:
            pass

        # Reset overlay JSON
        try:
            _write_movie_json(static_dir, False, "", 0, countdown_seconds)
        except Exception:
            pass

        # Switch back to home scene
        try:
            cl.set_current_program_scene(home_scene)
        except Exception:
            pass

        await interaction.response.send_message("🛑 Movie stopped and returned to home.", ephemeral=True)
