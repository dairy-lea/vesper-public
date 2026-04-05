# Vesper

A feature-rich Discord bot built with [discord.py](https://github.com/Rapptz/discord.py) for community server management, entertainment, and stats. Designed to run alongside **Meridian**, a companion stats-tracking bot that handles message, voice, and emoji data collection.

---

## Features

### 📊 Stats & Profiles
- **`/profile`** — Renders a personalised stat card image showing message counts, voice activity, server rank, top channels, and most-used emoji. Template is selected based on the user's server roles.
- **`/emoji`** — Per-user emoji usage breakdown.
- **`/emoji-leaderboard`** — Server-wide emoji leaderboard.
- **`/vstats`** — Bot command usage statistics.

### 🎵 Spotify
- **`/queue`** — Adds a Spotify track to a shared queue playlist.
- **`/spotify-auth`** — OAuth flow for authorising the Spotify integration.
- Live now-playing overlay exported to JSON for use in OBS browser sources.

### 🎮 Games & Economy
- **`/gamba`** — Spin a punishment wheel in voice chat.
- **`/russianroulette`** — Russian roulette with timeout consequences and a growing jackpot.
- **`/superspin`** — High-stakes points spin with a server-wide cooldown.
- **`/paradisepoll`** — Create a points-betting poll with a timed window.
- **`/paradisepoints`** — View balance, transfer points, and redeem from the shop.
- **`/sobriety`** — Track and announce sobriety streaks.

### 🖼️ Media Commands
- Random media commands pulling from categorised, non-repeating pools.
- DM submission system — users DM the bot with an attachment and a tag to submit media to categorised folders.
- **AutoFeed** — Automatically posts user-submitted images to a channel when people are active in voice.

### 🛠️ Utilities
- **`/timer`** — Set a named countdown timer with a channel announcement.
- **`/sleepytime`** — Move a user to the AFK voice channel.
- **`/obs`** / **`/adbreak`** — Trigger OBS scene switches and ad breaks via WebSocket.
- **`/movie`** — Start a movie night with a countdown scene and IMDb link.
- **`/webm-to-mp4`** — Convert uploaded WebM attachments to MP4 via ffmpeg.
- **`/watched`** — Track movies and shows watched by the server.
- **`/invite`** — Generate a tracked one-time server invite.
- **`/status`** — Bot health snapshot (uptime, latency, RAM, errors).
- **`/help`** — Command reference.

### 🔒 Admin / Moderation
- **`/scorchedearth`** — Bulk delete messages from a user across all channels.
- **`/deletedusercleanup`** — Remove messages from accounts that no longer exist in the server.

---

## Meridian Integration

Vesper reads stats from three SQLite databases maintained by Meridian (mounted read-only):

| Database | Contents |
|---|---|
| `emojis.db` | Per-user emoji usage counts |
| `messages.db` | Per-user message counts by channel, day, and hour |
| `voice.db` | Per-user voice session time by channel and day |

---

## Deployment

### Prerequisites
- Docker
- A Discord application with **Server Members Intent** and **Message Content Intent** enabled
- A Spotify application (for queue/overlay features)
- Meridian running and sharing its data volume

### Setup

```bash
cp .env.example .env
# Edit .env with your values
docker build -t vesper .
docker run -d \
  --name vesper \
  --restart unless-stopped \
  -p 8088:5000 \
  -v /path/to/meridian-data:/app/meridian-data:ro \
  -v /path/to/vesper/data:/app/data \
  -v /path/to/media:/app/media \
  --env-file .env \
  vesper
```

### Environment Variables

Copy `.env.example` to `.env`. Key variables:

| Variable | Description |
|---|---|
| `DISCORD_TOKEN` | Bot token from the Discord Developer Portal |
| `SPOTIFY_CLIENT_ID` | Spotify application client ID |
| `SPOTIFY_CLIENT_SECRET` | Spotify application client secret |
| `SPOTIFY_REDIRECT_URI` | OAuth callback URL |
| `SPOTIFY_QUEUE_PLAYLIST_ID` | Spotify playlist ID for `/queue` |
| `OWNER_USER_ID` | Discord user ID with full bot access |
| `ADMIN_USER_IDS` | Comma-separated Discord user IDs with admin access |
| `EMOJI_DB_PATH` | Path to Meridian's `emojis.db` |
| `MESSAGES_DB_PATH` | Path to Meridian's `messages.db` |
| `VOICE_DB_PATH` | Path to Meridian's `voice.db` |
| `SLEEPYTIME_DEST_VC_ID` | Voice channel ID for the sleepytime feature |
| `MEDIA_DIR` | Path to the media directory |

See `.env.example` for the full list.

---

## Profile Card Templates

Role-based profile card templates live in `profile-templates/`. The bot selects a template based on the user's highest-priority server role. Canvas size is **1280 × 1151 px**.

| File | Role |
|---|---|
| `profile-template-special.png` | Special/mod role (highest priority) |
| `profile-template-female.png` | Female role |
| `profile-template-genderfluid.png` | Genderfluid role |
| `profile-template-nb.png` | Non-binary role |
| `profile-template-male.png` | Male role |
| `profile-template-noroles.png` | Default fallback |

Role IDs are configured in `commands/profile_stats.py` under `ROLE_TEMPLATE_MAP`.

---

## Requirements

See `requirements.txt`. Key dependencies:

| Package | Purpose |
|---|---|
| `discord.py` | Discord API |
| `Pillow` | Profile card image rendering |
| `pilmoji` | Colour emoji rendering in Pillow |
| `spotipy` | Spotify API |
| `obsws-python` | OBS WebSocket client |
| `flask` | Local web server for OBS overlays |
| `emoji` | Emoji name lookup |
| `ffmpeg` (system) | WebM to MP4 conversion |
