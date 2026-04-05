import asyncio
import json
import sqlite3
import time
import urllib.parse
import urllib.request
import re
from datetime import datetime
from pathlib import Path

import discord

WATCHED_VC_ID = 1173266285946228826
DB_PATH = Path("/app/data/watched.db")
IMDB_CACHE_PATH = Path("/app/data/imdb_cache.json")
ENTRIES_PER_PAGE = 5

_IMDB_ID_RE = re.compile(r"/title/(tt\d{7,8})/")


# ── Database ─────────────────────────────────────────────────────────────────

def _connect():
    uri = f"file:{DB_PATH}?nolock=1"
    return sqlite3.connect(uri, uri=True)


def _init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = _connect()
    con.execute("""
        CREATE TABLE IF NOT EXISTS watched (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            title       TEXT NOT NULL,
            imdb_url    TEXT NOT NULL DEFAULT '',
            watched_at  INTEGER NOT NULL,
            added_by    INTEGER NOT NULL,
            attendees   TEXT NOT NULL DEFAULT '[]'
        )
    """)
    con.commit()
    con.close()


def _insert(title: str, imdb_url: str, added_by: int, attendees: list[int]) -> int:
    con = _connect()
    cur = con.execute(
        "INSERT INTO watched (title, imdb_url, watched_at, added_by, attendees) VALUES (?, ?, ?, ?, ?)",
        (title, imdb_url, int(time.time()), added_by, json.dumps(attendees)),
    )
    row_id = cur.lastrowid
    con.commit()
    con.close()
    return row_id


def _fetch_all() -> list[dict]:
    con = _connect()
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT * FROM watched ORDER BY watched_at DESC").fetchall()
    con.close()
    return [dict(r) for r in rows]


def _search(query: str) -> list[dict]:
    con = _connect()
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT * FROM watched WHERE lower(title) LIKE ? ORDER BY watched_at DESC",
        (f"%{query.lower()}%",),
    ).fetchall()
    con.close()
    return [dict(r) for r in rows]


def _fetch_stats() -> dict:
    con = _connect()
    total = con.execute("SELECT COUNT(*) FROM watched").fetchone()[0]
    rows = con.execute("SELECT attendees FROM watched").fetchall()
    con.close()

    counts: dict[int, int] = {}
    for (attendees_json,) in rows:
        for uid in json.loads(attendees_json):
            counts[uid] = counts.get(uid, 0) + 1

    return {"total": total, "attendee_counts": counts}


# ── IMDb helpers ──────────────────────────────────────────────────────────────

def _load_imdb_cache() -> dict:
    try:
        if IMDB_CACHE_PATH.is_file():
            return json.loads(IMDB_CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_imdb_cache(data: dict):
    try:
        IMDB_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = IMDB_CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(IMDB_CACHE_PATH)
    except Exception:
        pass


def _fetch_imdb_sync(query: str) -> str:
    try:
        q = urllib.parse.quote_plus(query)
        url = f"https://www.imdb.com/find/?q={q}&s=tt&ttype=ft"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            html = resp.read().decode("utf-8", errors="replace")
        m = _IMDB_ID_RE.search(html)
        if not m:
            return ""
        return f"https://www.imdb.com/title/{m.group(1)}/"
    except Exception:
        return ""


async def _get_imdb_url(title: str) -> str:
    cache = _load_imdb_cache()
    key = title.lower().strip()
    if key in cache:
        return cache[key]
    url = await asyncio.to_thread(_fetch_imdb_sync, title)
    if url:
        cache[key] = url
        _save_imdb_cache(cache)
    return url


# ── Formatting ────────────────────────────────────────────────────────────────

def _format_entry(entry: dict, guild: discord.Guild) -> str:
    title = entry["title"]
    imdb_url = entry.get("imdb_url", "")
    date = datetime.utcfromtimestamp(entry["watched_at"]).strftime("%b %d, %Y")
    attendees = json.loads(entry["attendees"])

    names = []
    for uid in attendees:
        member = guild.get_member(uid)
        names.append(member.display_name if member else f"Unknown ({uid})")

    attendee_str = ", ".join(names) if names else "No attendees recorded"

    lines = [f"**{title}**  —  {date}"]
    if imdb_url:
        lines.append(imdb_url)
    lines.append(f"👥 {attendee_str}")
    return "\n".join(lines)


def _build_page(entries: list[dict], guild: discord.Guild, page: int, total_pages: int) -> str:
    start = page * ENTRIES_PER_PAGE
    chunk = entries[start : start + ENTRIES_PER_PAGE]
    body = "\n\n".join(_format_entry(e, guild) for e in chunk)
    return f"{body}\n\nPage {page + 1} of {total_pages}"


# ── Pagination view ───────────────────────────────────────────────────────────

class WatchedView(discord.ui.View):
    def __init__(self, entries: list[dict], guild: discord.Guild, page: int = 0):
        super().__init__(timeout=120)
        self.entries = entries
        self.guild = guild
        self.page = page
        self.total_pages = max(1, (len(entries) + ENTRIES_PER_PAGE - 1) // ENTRIES_PER_PAGE)
        self._sync_buttons()

    def _sync_buttons(self):
        self.prev_btn.disabled = self.page == 0
        self.next_btn.disabled = self.page >= self.total_pages - 1

    def current_content(self) -> str:
        return _build_page(self.entries, self.guild, self.page, self.total_pages)

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        self._sync_buttons()
        await interaction.response.edit_message(content=self.current_content(), view=self)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        self._sync_buttons()
        await interaction.response.edit_message(content=self.current_content(), view=self)


# ── Registration ──────────────────────────────────────────────────────────────

def register_watched(bot, guild_id: int, trusted_user_ids: list[int]):
    _init_db()

    guild_obj = discord.Object(id=guild_id)

    @bot.tree.command(
        name="addwatched",
        description="Add a movie to the watched list",
        guild=guild_obj,
    )
    @discord.app_commands.describe(title="Movie title")
    async def addwatched(interaction: discord.Interaction, title: str):
        if interaction.user.id not in trusted_user_ids:
            await interaction.response.send_message("You don't have permission to do that.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        vc = guild.get_channel(WATCHED_VC_ID)
        attendees = [m.id for m in vc.members if not m.bot] if vc and hasattr(vc, "members") else []

        imdb_url = await _get_imdb_url(title)
        _insert(title, imdb_url, interaction.user.id, attendees)

        guild_obj_full = bot.get_guild(guild_id)
        names = []
        for uid in attendees:
            member = guild_obj_full.get_member(uid) if guild_obj_full else None
            names.append(member.display_name if member else str(uid))

        attendee_str = ", ".join(names) if names else "nobody in VC"
        msg = f"Added **{title}** to the watched list."
        if imdb_url:
            msg += f"\n{imdb_url}"
        msg += f"\n👥 {attendee_str}"

        await interaction.followup.send(msg, ephemeral=True)

    @bot.tree.command(
        name="watched",
        description="Browse movies we've watched, or search by title",
        guild=guild_obj,
    )
    @discord.app_commands.describe(title="Search for a specific movie (optional)")
    async def watched(interaction: discord.Interaction, title: str = ""):
        guild = bot.get_guild(guild_id)

        if title:
            entries = _search(title)
            if not entries:
                await interaction.response.send_message(f"No results for \"{title}\".", ephemeral=True)
                return
            content = "\n\n".join(_format_entry(e, guild) for e in entries)
            if len(content) > 2000:
                content = content[:1997] + "..."
            await interaction.response.send_message(content)
            return

        entries = _fetch_all()
        if not entries:
            await interaction.response.send_message("Nothing watched yet.")
            return

        view = WatchedView(entries, guild)
        await interaction.response.send_message(content=view.current_content(), view=view)

    @bot.tree.command(
        name="watchedstats",
        description="Stats about our movie watching history",
        guild=guild_obj,
    )
    async def watchedstats(interaction: discord.Interaction):
        stats = _fetch_stats()
        guild = bot.get_guild(guild_id)

        lines = [f"**{stats['total']}** movies watched in total\n"]

        if stats["attendee_counts"]:
            sorted_counts = sorted(stats["attendee_counts"].items(), key=lambda x: x[1], reverse=True)
            lines.append("**Most present:**")
            for uid, count in sorted_counts[:10]:
                member = guild.get_member(uid) if guild else None
                name = member.display_name if member else str(uid)
                lines.append(f"  {name} — {count} movie{'s' if count != 1 else ''}")

        await interaction.response.send_message("\n".join(lines))
