import os
import re
import asyncio
from typing import Optional

import discord
import spotipy
from spotipy.oauth2 import SpotifyOAuth

# Persist token inside /app/data (your mounted folder)
SPOTIFY_CACHE_PATH = "/app/data/spotify_token.cache"

TRACK_RE = re.compile(r"open\.spotify\.com/track/([A-Za-z0-9]+)")
URI_RE = re.compile(r"spotify:track:([A-Za-z0-9]+)")


def _get_env(name: str) -> str:
    return os.getenv(name, "").strip()


def _extract_track_id(s: str) -> Optional[str]:
    s = (s or "").strip()

    m = URI_RE.search(s)
    if m:
        return m.group(1)

    m = TRACK_RE.search(s)
    if m:
        return m.group(1)

    if "open.spotify.com/track/" in s:
        base = s.split("?")[0]
        m = TRACK_RE.search(base)
        if m:
            return m.group(1)

    return None


def _build_spotify_client() -> spotipy.Spotify:
    client_id = _get_env("SPOTIFY_CLIENT_ID")
    client_secret = _get_env("SPOTIFY_CLIENT_SECRET")
    redirect_uri = _get_env("SPOTIFY_REDIRECT_URI")

    if not client_id or not client_secret or not redirect_uri:
        raise RuntimeError(
            "Missing SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET / SPOTIFY_REDIRECT_URI in .env"
        )

    scope = " ".join([
    "playlist-modify-private",
    "playlist-modify-public",
    "user-read-playback-state",
    "user-modify-playback-state",
    "user-read-currently-playing",
    "playlist-read-private",
    "playlist-read-collaborative",
    ])


    auth = SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        scope=scope,
        cache_path=SPOTIFY_CACHE_PATH,
        open_browser=False,
    )

    # IMPORTANT: don't try interactive auth inside the bot
    if not auth.get_cached_token():
        raise RuntimeError("Spotify is not authorized yet. Run /spotify-auth (admin) first.")

    return spotipy.Spotify(auth_manager=auth)


async def _to_thread(func, *args, **kwargs):
    return await asyncio.to_thread(func, *args, **kwargs)


def register_spotify_queue(bot: discord.Client, *, guild_id: int, command_allowed, deny):
    @bot.tree.command(
        name="queue",
        description="Add a Spotify track to the queue",
        guild=discord.Object(id=guild_id),
    )
    async def queue_cmd(interaction: discord.Interaction, link: str):
        if not command_allowed(interaction, "queue"):
            await deny(interaction)
            return

        # PUBLIC by default (so the success message can be public)
        await interaction.response.defer()

        track_id = _extract_track_id(link)
        if not track_id:
            await interaction.followup.send(
                "❌ Please paste a Spotify **track** link.\nExample: https://open.spotify.com/track/<id>",
                ephemeral=True,
            )
            return

        playlist_id = _get_env("SPOTIFY_QUEUE_PLAYLIST_ID")
        if not playlist_id:
            await interaction.followup.send(
                "❌ Missing SPOTIFY_QUEUE_PLAYLIST_ID in .env (playlist where songs should be added).",
                ephemeral=True,
            )
            return

        try:
            sp = await _to_thread(_build_spotify_client)
        except Exception as e:
            await interaction.followup.send(f"❌ Spotify auth not ready: {e}", ephemeral=True)
            return

        track_uri = f"spotify:track:{track_id}"

        # Always add to playlist (persistent)
        try:
            await _to_thread(sp.playlist_add_items, playlist_id, [track_uri])

            # Record who requested this track (persists in /app/data)
            try:
                import json
                import time
                from pathlib import Path

                req_file = Path("/app/data/spotify_requests.json")

                if req_file.exists():
                    with open(req_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if not isinstance(data, dict):
                        data = {}
                else:
                    data = {}

                data[str(track_id)] = {
                    "requested_by": interaction.user.display_name,
                    "user_id": str(interaction.user.id),
                    "ts": int(time.time()),
                }

                req_file.parent.mkdir(parents=True, exist_ok=True)
                with open(req_file, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
            except Exception:
                # Don't break /queue if logging fails
                pass

        except Exception as e:
            await interaction.followup.send(
                f"❌ Added-to-playlist failed (check Spotify auth/scopes).\nError: {e}",
                ephemeral=True,
            )
            return


        # Best-effort: also add to live playback queue (silent; no user-facing message)
        try:
            playback = await _to_thread(sp.current_playback)
            if playback and playback.get("device") and playback["device"].get("id"):
                device_id = playback["device"]["id"]
                await _to_thread(sp.add_to_queue, track_uri, device_id=device_id)
        except Exception:
            # Common reasons: no Premium, no active device, or missing permissions
            pass

        # Public, single-line success message
        try:
            tr = await _to_thread(sp.track, track_id)
            name = tr.get("name", "Unknown Track")
            artists = ", ".join(
                [a.get("name", "") for a in tr.get("artists", []) if a.get("name")]
            ) or "Unknown Artist"

            await interaction.followup.send(
                f"🎶 {interaction.user.mention} added **{name}** — *{artists}* to the queue.",
                ephemeral=False,
            )
        except Exception:
            await interaction.followup.send(
                f"🎶 {interaction.user.mention} added a track to the queue.",
                ephemeral=False,
            )
