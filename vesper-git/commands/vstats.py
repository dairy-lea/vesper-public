# commands/vstats.py
import os
import sqlite3
import time
import asyncio
from typing import Optional, Tuple, List

import discord

DB_PATH_DEFAULT = "/app/data/vesper_stats.sqlite"

CREATE_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS command_totals (
  command_name TEXT PRIMARY KEY,
  count        INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS user_totals (
  user_id INTEGER PRIMARY KEY,
  count   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS command_user_totals (
  command_name TEXT NOT NULL,
  user_id      INTEGER NOT NULL,
  count        INTEGER NOT NULL,
  PRIMARY KEY (command_name, user_id)
);

CREATE TABLE IF NOT EXISTS events (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  ts           INTEGER NOT NULL,
  guild_id     INTEGER,
  channel_id   INTEGER,
  user_id      INTEGER NOT NULL,
  command_name TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_events_cmd ON events(command_name);
CREATE INDEX IF NOT EXISTS idx_events_user ON events(user_id);
"""

def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def _init_db(db_path: str) -> None:
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = _connect(db_path)
    try:
        conn.executescript(CREATE_SQL)
        conn.commit()
    finally:
        conn.close()

def _meta_get(conn: sqlite3.Connection, key: str) -> Optional[str]:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None

def _meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )

def _record_command_sync(
    db_path: str,
    *,
    ts: int,
    guild_id: Optional[int],
    channel_id: Optional[int],
    user_id: int,
    command_name: str
) -> None:
    conn = _connect(db_path)
    try:
        conn.execute(
            "INSERT INTO events(ts,guild_id,channel_id,user_id,command_name) VALUES(?,?,?,?,?)",
            (ts, guild_id, channel_id, user_id, command_name),
        )

        conn.execute(
            "INSERT INTO command_totals(command_name,count) VALUES(?,1) "
            "ON CONFLICT(command_name) DO UPDATE SET count=count+1",
            (command_name,),
        )

        conn.execute(
            "INSERT INTO user_totals(user_id,count) VALUES(?,1) "
            "ON CONFLICT(user_id) DO UPDATE SET count=count+1",
            (user_id,),
        )

        conn.execute(
            "INSERT INTO command_user_totals(command_name,user_id,count) VALUES(?,?,1) "
            "ON CONFLICT(command_name,user_id) DO UPDATE SET count=count+1",
            (command_name, user_id),
        )

        conn.commit()
    finally:
        conn.close()

def _get_total_commands(conn: sqlite3.Connection) -> int:
    seed = _meta_get(conn, "seed_total_commands")
    seed_val = int(seed) if seed and seed.isdigit() else 0
    row = conn.execute("SELECT COALESCE(SUM(count),0) AS total FROM command_totals").fetchone()
    return int(row["total"]) + seed_val

def _top_users(conn: sqlite3.Connection, limit: int = 3) -> List[Tuple[int, int]]:
    rows = conn.execute(
        "SELECT user_id, count FROM user_totals ORDER BY count DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [(int(r["user_id"]), int(r["count"])) for r in rows]

def _top_commands(conn: sqlite3.Connection, limit: int = 5) -> List[Tuple[str, int]]:
    rows = conn.execute(
        "SELECT command_name, count FROM command_totals ORDER BY count DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [(str(r["command_name"]), int(r["count"])) for r in rows]

def _top_user_for_command(conn: sqlite3.Connection, command_name: str) -> Optional[Tuple[int, int]]:
    row = conn.execute(
        "SELECT user_id, count FROM command_user_totals WHERE command_name=? ORDER BY count DESC LIMIT 1",
        (command_name,),
    ).fetchone()
    if not row:
        return None
    return (int(row["user_id"]), int(row["count"]))

def _all_commands(conn: sqlite3.Connection) -> List[Tuple[str, int]]:
    rows = conn.execute(
        "SELECT command_name, count FROM command_totals ORDER BY count DESC, command_name ASC"
    ).fetchall()
    return [(str(r["command_name"]), int(r["count"])) for r in rows]

def _member_total(conn: sqlite3.Connection, user_id: int) -> int:
    row = conn.execute("SELECT count FROM user_totals WHERE user_id=?", (user_id,)).fetchone()
    return int(row["count"]) if row else 0

def _member_top_commands(conn: sqlite3.Connection, user_id: int, limit: int = 5) -> List[Tuple[str, int]]:
    rows = conn.execute(
        "SELECT command_name, count FROM command_user_totals WHERE user_id=? ORDER BY count DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    return [(str(r["command_name"]), int(r["count"])) for r in rows]

def _format_user(guild: Optional[discord.Guild], user_id: int) -> str:
    if guild:
        m = guild.get_member(user_id)
        if m:
            return f"{m.display_name} ({m.mention})"
    return f"<@{user_id}>"

def _is_admin(user_id: int, approved_user_ids: set[int]) -> bool:
    return user_id in approved_user_ids

async def _to_thread(func, *args, **kwargs):
    return await asyncio.to_thread(func, *args, **kwargs)

def register_vstats(
    bot: discord.Client,
    *,
    guild_id: Optional[int],
    approved_user_ids: set[int],
    db_path: str = DB_PATH_DEFAULT,
    seed_total_commands: Optional[int] = None,
):
    """
    Register vstats commands + global tracking.
    seed_total_commands is applied ONCE (first run only) if provided.
    """
    _init_db(db_path)

    # Apply seed ONCE
    if seed_total_commands is not None and seed_total_commands >= 0:
        conn = _connect(db_path)
        try:
            existing = _meta_get(conn, "seed_total_commands")
            if existing is None:
                _meta_set(conn, "seed_total_commands", str(int(seed_total_commands)))
                conn.commit()
        finally:
            conn.close()

    # Track every slash command use safely
        # Track every slash command AFTER it successfully completes
    @bot.event
    async def on_app_command_completion(interaction: discord.Interaction, command):
        try:
            # command is usually a discord.app_commands.Command-like object
            cmd_name = getattr(command, "qualified_name", None) or getattr(command, "name", None)
            if not cmd_name:
                # fallback (rare)
                if interaction.command:
                    cmd_name = interaction.command.qualified_name
                else:
                    return

            ts = int(time.time())
            gid = interaction.guild.id if interaction.guild else None
            cid = interaction.channel_id
            uid = interaction.user.id

            await _to_thread(
                _record_command_sync,
                db_path,
                ts=ts,
                guild_id=gid,
                channel_id=cid,
                user_id=uid,
                command_name=str(cmd_name),
            )
        except Exception:
            # Never break commands because stats failed
            return


    # /vstats
    @bot.tree.command(
        name="vstats",
        description="Vesper usage stats: total commands and top users",
        guild=discord.Object(id=guild_id) if guild_id else None,
    )
    async def vstats_cmd(interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        def query():
            conn = _connect(db_path)
            try:
                total = _get_total_commands(conn)
                top = _top_users(conn, 3)
                return total, top
            finally:
                conn.close()

        total, top = await _to_thread(query)

        lines = [f"**Total commands run:** `{total}`"]
        if not top:
            lines.append("\nNo user data yet (run a few commands and try again).")
        else:
            lines.append("\n**Top users:**")
            for i, (uid, cnt) in enumerate(top, start=1):
                lines.append(f"{i}. {_format_user(interaction.guild, uid)} — `{cnt}`")

        await interaction.followup.send("\n".join(lines), ephemeral=True)

    # /vstats-commands
    @bot.tree.command(
        name="vstats-commands",
        description="Top commands used and who uses each the most",
        guild=discord.Object(id=guild_id) if guild_id else None,
    )
    async def vstats_commands_cmd(interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        def query():
            conn = _connect(db_path)
            try:
                top_cmds = _top_commands(conn, 5)
                leaders = []
                for cmd, cnt in top_cmds:
                    top_user = _top_user_for_command(conn, cmd)
                    leaders.append((cmd, cnt, top_user))
                return leaders
            finally:
                conn.close()

        leaders = await _to_thread(query)

        if not leaders:
            await interaction.followup.send("No command data yet. Run a few commands and try again.", ephemeral=True)
            return

        lines = ["**Top 5 commands:**"]
        for i, (cmd, cnt, top_user) in enumerate(leaders, start=1):
            if top_user:
                uid, ucnt = top_user
                lines.append(f"{i}. `/{cmd}` — `{cnt}` total | top user: {_format_user(interaction.guild, uid)} (`{ucnt}`)")
            else:
                lines.append(f"{i}. `/{cmd}` — `{cnt}` total | top user: (no data)")

        await interaction.followup.send("\n".join(lines), ephemeral=True)

    # /vstats-full (admin only)
    @bot.tree.command(
        name="vstats-full",
        description="Full Vesper Stats",
        guild=discord.Object(id=guild_id) if guild_id else None,
    )
    async def vstats_full_cmd(interaction: discord.Interaction):
        if not _is_admin(interaction.user.id, approved_user_ids):
            await interaction.response.send_message("❌ Admin only.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        def query():
            conn = _connect(db_path)
            try:
                return _all_commands(conn)
            finally:
                conn.close()

        rows = await _to_thread(query)

        if not rows:
            await interaction.followup.send("No command data yet.", ephemeral=True)
            return

        header = "**All commands (most used first):**\n"
        chunks = []
        current = header
        for cmd, cnt in rows:
            line = f"`/{cmd}` — `{cnt}`\n"
            if len(current) + len(line) > 1800:
                chunks.append(current)
                current = ""
            current += line
        if current:
            chunks.append(current)

        for part in chunks:
            await interaction.followup.send(part, ephemeral=True)

    # /vstats-member
    @bot.tree.command(
        name="vstats-member",
        description="Stats for a member (defaults to you)",
        guild=discord.Object(id=guild_id) if guild_id else None,
    )
    async def vstats_member_cmd(interaction: discord.Interaction, member: Optional[discord.Member] = None):
        await interaction.response.defer(ephemeral=True)

        target = member or interaction.user
        target_id = target.id

        def query():
            conn = _connect(db_path)
            try:
                total = _member_total(conn, target_id)
                top_cmds = _member_top_commands(conn, target_id, 5)
                return total, top_cmds
            finally:
                conn.close()

        total, top_cmds = await _to_thread(query)

        lines = [f"**Member:** {_format_user(interaction.guild, target_id)}", f"**Total commands run:** `{total}`"]
        if top_cmds:
            lines.append("\n**Top commands used by this member:**")
            for i, (cmd, cnt) in enumerate(top_cmds, start=1):
                lines.append(f"{i}. `/{cmd}` — `{cnt}`")
        else:
            lines.append("\nNo command usage recorded for this member yet.")

        await interaction.followup.send("\n".join(lines), ephemeral=True)
