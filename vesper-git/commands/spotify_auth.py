import os
import re
import urllib.parse
import discord
import spotipy
from spotipy.oauth2 import SpotifyOAuth

SPOTIFY_CACHE_PATH = "/app/data/spotify_token.cache"

def _get_env(name: str) -> str:
    return os.getenv(name, "").strip()

def _make_oauth() -> SpotifyOAuth:
    client_id = _get_env("SPOTIFY_CLIENT_ID")
    client_secret = _get_env("SPOTIFY_CLIENT_SECRET")
    redirect_uri = _get_env("SPOTIFY_REDIRECT_URI")

    if not client_id or not client_secret or not redirect_uri:
        raise RuntimeError("Missing SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET / SPOTIFY_REDIRECT_URI in .env")

    scope = " ".join([
    "playlist-modify-private",
    "playlist-modify-public",
    "user-read-playback-state",
    "user-modify-playback-state",
    "user-read-currently-playing",
    "playlist-read-private",
    "playlist-read-collaborative",
    ])


    return SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        scope=scope,
        cache_path=SPOTIFY_CACHE_PATH,
        open_browser=False,
    )

def _extract_code_from_redirect_url(url: str) -> str:
    url = (url or "").strip()
    if not url.startswith("http"):
        raise ValueError("That doesn't look like a URL.")

    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.query)
    code = qs.get("code", [None])[0]
    err = qs.get("error", [None])[0]
    if err:
        raise ValueError(f"Spotify returned error: {err}")
    if not code:
        raise ValueError("No `code=` found in that URL.")
    return code

def register_spotify_auth(bot: discord.Client, *, guild_id: int, approved_user_ids: set[int]):
    @bot.tree.command(
        name="spotify-auth",
        description="(Admin) Start Spotify login for Vesper",
        guild=discord.Object(id=guild_id),
    )
    async def spotify_auth_cmd(interaction: discord.Interaction):
        if interaction.user.id not in approved_user_ids:
            await interaction.response.send_message("❌ Admin only.", ephemeral=True)
            return

        try:
            oauth = _make_oauth()
        except Exception as e:
            await interaction.response.send_message(f"❌ Spotify config error: {e}", ephemeral=True)
            return

        # If already authorized, say so
        cached = oauth.get_cached_token()
        if cached:
            await interaction.response.send_message("✅ Spotify is already authorized.", ephemeral=True)
            return

        url = oauth.get_authorize_url()
        await interaction.response.send_message(
            "1) Open this link and log in:\n"
            f"{url}\n\n"
            "2) After approving, you’ll land on your redirect URL.\n"
            "Copy the FULL final URL from your browser’s address bar and run:\n"
            "`/spotify-auth-complete <that_url>`",
            ephemeral=True,
        )

    @bot.tree.command(
        name="spotify-auth-complete",
        description="(Admin) Finish Spotify login by pasting the redirect URL",
        guild=discord.Object(id=guild_id),
    )
    async def spotify_auth_complete_cmd(interaction: discord.Interaction, redirected_url: str):
        if interaction.user.id not in approved_user_ids:
            await interaction.response.send_message("❌ Admin only.", ephemeral=True)
            return

        try:
            oauth = _make_oauth()
            code = _extract_code_from_redirect_url(redirected_url)
        except Exception as e:
            await interaction.response.send_message(f"❌ Could not parse that URL: {e}", ephemeral=True)
            return

        try:
            # This writes the token cache to SPOTIFY_CACHE_PATH automatically
            oauth.get_access_token(code, as_dict=False, check_cache=False)
        except Exception as e:
            await interaction.response.send_message(
                "❌ Spotify token exchange failed.\n"
                f"Error: {e}\n\n"
                "Common causes:\n"
                "- Redirect URI in Spotify Developer Dashboard doesn’t EXACTLY match SPOTIFY_REDIRECT_URI\n"
                "- You pasted the wrong URL (must contain `?code=`)\n",
                ephemeral=True,
            )
            return

        await interaction.response.send_message("✅ Spotify authorized! `/queue` should now work.", ephemeral=True)
