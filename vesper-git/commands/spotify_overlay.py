import os
import json
import time
import asyncio
from pathlib import Path
from typing import Optional, Dict, Any, List

import spotipy
from spotipy.oauth2 import SpotifyOAuth

# Where the HTML reads from:
STATIC_DIR = Path("/app/web/static")
NOW_JSON = STATIC_DIR / "spotify_now.json"
QUEUE_JSON = STATIC_DIR / "spotify_queue.json"

# Where /queue logs "requested_by"
REQUESTS_FILE = Path("/app/data/spotify_requests.json")

# Persist token inside /app/data (your mounted folder)
SPOTIFY_CACHE_PATH = "/app/data/spotify_token.cache"


def _get_env(name: str) -> str:
    return os.getenv(name, "").strip()


def _atomic_write_json(path: Path, payload: Dict[str, Any]):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


def _load_requests_map() -> Dict[str, Any]:
    """
    Expected shape (you already write this in /queue):
      {
        "<track_id>": {"requested_by": "...", "user_id": "...", "ts": 123}
      }
    """
    try:
        if not REQUESTS_FILE.exists():
            return {}
        with open(REQUESTS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _build_spotify_client() -> spotipy.Spotify:
    client_id = _get_env("SPOTIFY_CLIENT_ID")
    client_secret = _get_env("SPOTIFY_CLIENT_SECRET")
    redirect_uri = _get_env("SPOTIFY_REDIRECT_URI")

    if not client_id or not client_secret or not redirect_uri:
        raise RuntimeError("Missing SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET / SPOTIFY_REDIRECT_URI in .env")

    # This scope set covers:
    # - now playing + playback state
    # - queue endpoint
    # - adding to queue (your /queue command)
    # - playlist adds (your /queue command)
    scope = " ".join([
        "user-read-playback-state",
        "user-read-currently-playing",
        "user-modify-playback-state",
        "playlist-modify-private",
        "playlist-modify-public",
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

    # Cached token must exist (you handle auth elsewhere via /spotify-auth)
    if not auth.get_cached_token():
        raise RuntimeError("Spotify is not authorized yet. Run /spotify-auth (admin) first.")

    return spotipy.Spotify(auth_manager=auth)


def _track_to_obj(t: Dict[str, Any]) -> Dict[str, Any]:
    if not t:
        return {}

    tid = t.get("id") or ""
    name = t.get("name") or "Unknown Track"
    artists = ", ".join([a.get("name", "") for a in (t.get("artists") or []) if a.get("name")]) or "Unknown Artist"

    # Prefer album images
    art_url = ""
    album = t.get("album") or {}
    images = album.get("images") or []
    if images and isinstance(images, list):
        # Usually [large, medium, small]
        art_url = images[0].get("url") or ""

    duration_ms = int(t.get("duration_ms") or 0)

    return {
        "id": tid,
        "name": name,
        "artists": artists,
        "art_url": art_url,
        "duration_ms": duration_ms,
    }


async def _to_thread(func, *args, **kwargs):
    return await asyncio.to_thread(func, *args, **kwargs)


async def _export_once(sp: spotipy.Spotify):
    ts = int(time.time())
    req_map = _load_requests_map()

    # -------------------------
    # NOW PLAYING
    # -------------------------
    now_payload: Dict[str, Any] = {"ok": True, "ts": ts, "playing": False, "track": None}

    try:
        playback = await _to_thread(sp.current_playback)
        if playback and playback.get("is_playing"):
            item = playback.get("item") or {}
            tr = _track_to_obj(item)

            progress_ms = int(playback.get("progress_ms") or 0)
            duration_ms = int(tr.get("duration_ms") or 0)
            remaining_ms = max(0, duration_ms - progress_ms) if duration_ms else 0

            now_payload["playing"] = True
            now_payload["track"] = {
                "id": tr.get("id"),
                "name": tr.get("name"),
                "artists": tr.get("artists"),
                "art_url": tr.get("art_url"),
                "duration_ms": duration_ms,
                "progress_ms": progress_ms,
                "remaining_ms": remaining_ms,
            }
    except Exception as e:
        now_payload = {"ok": False, "ts": ts, "error": str(e)}

    _atomic_write_json(NOW_JSON, now_payload)

    # -------------------------
    # LIVE QUEUE (NEXT 5)
    # -------------------------
    queue_payload: Dict[str, Any] = {"ok": True, "ts": ts, "items": []}

    try:
        # Spotipy method name depends on version; try both.
        def _get_queue():
            if hasattr(sp, "queue"):
                return sp.queue()
            if hasattr(sp, "current_user_queue"):
                return sp.current_user_queue()
            raise RuntimeError("Spotipy has no queue() method. Update spotipy in your image.")

        q = await _to_thread(_get_queue)

        # Spotify returns: {"currently_playing": {...}, "queue": [{track}, {track}, ...]}
        q_items = q.get("queue") or []
        items_out: List[Dict[str, Any]] = []

        for item in q_items[:3]:
            tr = _track_to_obj(item)
            tid = tr.get("id") or ""
            if not tid:
                continue

            out = {
                "id": tid,
                "name": tr.get("name"),
                "artists": tr.get("artists"),
                "art_url": tr.get("art_url"),
            }

            # If this track was requested via /queue and logged, attach it
            if tid in req_map and isinstance(req_map.get(tid), dict):
                rb = req_map[tid].get("requested_by")
                if rb:
                    out["requested_by"] = rb

            items_out.append(out)

        queue_payload["items"] = items_out

    except Exception as e:
        queue_payload = {"ok": False, "ts": ts, "error": str(e)}

    _atomic_write_json(QUEUE_JSON, queue_payload)


async def start_spotify_overlay_task(poll_seconds: float = 2.0):
    """
    Background task:
      - writes spotify_now.json and spotify_queue.json repeatedly
      - never throws (always keeps trying)
    """
    # Create client once (it refreshes tokens internally via SpotifyOAuth)
    try:
        sp = await _to_thread(_build_spotify_client)
    except Exception as e:
        # Write errors continuously until auth becomes valid
        while True:
            ts = int(time.time())
            err = {"ok": False, "ts": ts, "error": str(e)}
            _atomic_write_json(NOW_JSON, err)
            _atomic_write_json(QUEUE_JSON, err)
            await asyncio.sleep(max(2.0, poll_seconds))

    while True:
        try:
            await _export_once(sp)
        except Exception as e:
            ts = int(time.time())
            err = {"ok": False, "ts": ts, "error": str(e)}
            _atomic_write_json(NOW_JSON, err)
            _atomic_write_json(QUEUE_JSON, err)

        await asyncio.sleep(poll_seconds)
