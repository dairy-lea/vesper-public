import os
import re
import asyncio
import sqlite3
from typing import Optional, Set

import discord


# ============================================================
# EMOJI STATS USER MERGES
# ============================================================
# Each entry: (from_id, to_id) — from's stats are folded into to's
MERGES: list[tuple[str, str]] = [
    (
        os.getenv("EMOJI_MERGE_FROM_USER_ID", "388717781635432451"),
        os.getenv("EMOJI_MERGE_TO_USER_ID", "459570695987265548"),
    ),
    ("539110342597279790", "1477240425038348382"),
    ("1239612679971143791", "1476168160037048353"),
]


def canonical_user_id(uid: str) -> str:
    uid = str(uid)
    for f, t in MERGES:
        if uid == f:
            return t
    return uid


def merged_uid_case() -> str:
    """Inline CASE expression that folds all from-IDs into their to-IDs."""
    whens = " ".join(f"WHEN user_id = '{f}' THEN '{t}'" for f, t in MERGES)
    return f"CASE {whens} ELSE user_id END"


def _user_filter_for(uid: str) -> tuple[str, tuple]:
    """Return (sql_fragment, params) matching a user and all their aliases."""
    canonical = canonical_user_id(str(uid))
    ids = {canonical}
    for f, t in MERGES:
        if t == canonical:
            ids.add(f)
    placeholders = ",".join("?" * len(ids))
    return f"user_id IN ({placeholders})", tuple(ids)


def register_emoji_stats(
    bot: discord.Client,
    *,
    guild_id: int,
    command_allowed,
    deny,
    excluded_channel_ids: Optional[Set[int]] = None,
):
    # ============================================================
    # CONFIG
    # ============================================================
    EMOJI_DB_PATH = os.getenv("EMOJI_DB_PATH", "/app/meridian-data/emojis.db")
    EXCLUDED_CHANNEL_IDS: Set[int] = set(excluded_channel_ids or set())

    # ✅ Display-only excludes for /emoji -> Top Channels (data still collected)
    EMOJI_CHANNEL_EXCLUDE: Set[str] = {
        "1176278442078122036",
        "1438659544900440094",
        "1185634884153249854",
        "1170273353068720138",
        "1407771323148537908",
    }

    def fmt(n: int) -> str:
        return f"{int(n):,}"

    # ============================================================
    # DB HELPERS (READS)
    # ============================================================
    def db_query(sql: str, params: tuple = ()):
        if not os.path.isfile(EMOJI_DB_PATH):
            raise FileNotFoundError(f"Emoji database not found at {EMOJI_DB_PATH}")

        uri = f"file:{EMOJI_DB_PATH}?nolock=1"
        con = sqlite3.connect(uri, uri=True, timeout=15)
        try:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA busy_timeout=15000;")

            cur = con.execute(sql, params)
            rows = cur.fetchall()
            cur.close()
            return rows
        finally:
            con.close()

    async def db_query_async(sql: str, params: tuple = ()):
        return await asyncio.to_thread(db_query, sql, params)

    # ============================================================
    # MEMBER NAME CACHE (for leaderboards)
    # ============================================================
    _MEMBER_NAME_CACHE: dict[int, str] = {}

    async def resolve_member_name(guild: discord.Guild, uid: int) -> Optional[str]:
        # merged display id
        uid = int(canonical_user_id(str(uid)))

        if uid in _MEMBER_NAME_CACHE:
            return _MEMBER_NAME_CACHE[uid]

        m = guild.get_member(uid)
        if m is not None:
            _MEMBER_NAME_CACHE[uid] = m.display_name
            return m.display_name

        try:
            m = await guild.fetch_member(uid)
            _MEMBER_NAME_CACHE[uid] = m.display_name
            return m.display_name
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return None

    def resolve_colon_label_to_mention(guild: discord.Guild, label: str) -> str:
        """
        If user types :name: (and DB stored :name:), convert to real emoji mention if possible.
        Searches the current guild first, then all guilds the bot is in (for cross-server emojis).
        Otherwise return label as-is.
        """
        m = re.fullmatch(r":([a-zA-Z0-9_]{2,32}):", (label or "").strip())
        if not m:
            return label
        name = m.group(1)
        for e in guild.emojis:
            if e.name == name:
                anim = "a" if e.animated else ""
                return f"<{anim}:{e.name}:{e.id}>"
        # Fallback: search emojis from all guilds the bot is in
        for e in bot.emojis:
            if e.name == name:
                anim = "a" if e.animated else ""
                return f"<{anim}:{e.name}:{e.id}>"
        return label

    def channel_name_from_id(guild: discord.Guild, channel_id_str: str) -> str:
        try:
            cid = int(channel_id_str)
        except Exception:
            return f"<#{channel_id_str}>"
        ch = guild.get_channel(cid)
        if ch is None:
            return f"<#{cid}>"
        return ch.mention

    # ============================================================
    # SLASH COMMANDS
    # ============================================================

    @bot.tree.command(
        name="emoji",
        description="Show a user's emoji usage (top emojis + channels)",
        guild=discord.Object(id=guild_id),
    )
    async def emoji_user(interaction: discord.Interaction, user: discord.Member):
        if not command_allowed(interaction, "emoji"):
            await deny(interaction)
            return

        await interaction.response.defer()

        user_filter_sql, user_filter_params = _user_filter_for(str(user.id))

        emoji_sql = f"""
        SELECT emoji_label, SUM(count) AS total
        FROM emoji_usage
        WHERE guild_id = ? AND {user_filter_sql}
        GROUP BY emoji_label
        ORDER BY total DESC
        LIMIT 10
        """

        channels_sql = f"""
        SELECT channel_id, SUM(count) AS total
        FROM emoji_usage
        WHERE guild_id = ? AND {user_filter_sql}
          AND channel_id NOT IN ({",".join("?" for _ in EMOJI_CHANNEL_EXCLUDE)})
        GROUP BY channel_id
        ORDER BY total DESC
        LIMIT 10
        """

        try:
            emoji_rows = await db_query_async(emoji_sql, (str(guild_id), *user_filter_params))
            channel_rows = await db_query_async(
                channels_sql,
                (str(guild_id), *user_filter_params, *EMOJI_CHANNEL_EXCLUDE),
            )
        except Exception as e:
            await interaction.followup.send(f"Emoji DB error: {e}", ephemeral=True)
            return

        if not emoji_rows:
            await interaction.followup.send("No emoji usage data found for this user.", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"Emoji Usage — {user.display_name}",
            color=discord.Color.blurple(),
        )

        embed.add_field(
            name="Top Emojis",
            value="\n".join(
                f"**{i}.** {resolve_colon_label_to_mention(interaction.guild, r['emoji_label'])} — `{fmt(r['total'])}`"
                for i, r in enumerate(emoji_rows, 1)
            ),
            inline=False,
        )

        if channel_rows:
            embed.add_field(
                name="Top Channels",
                value="\n".join(
                    f"**{i}.** {channel_name_from_id(interaction.guild, r['channel_id'])} — `{fmt(r['total'])}`"
                    for i, r in enumerate(channel_rows, 1)
                ),
                inline=False,
            )
        else:
            embed.add_field(
                name="Top Channels",
                value="(Hidden channels excluded) No remaining channel data found.",
                inline=False,
            )

        await interaction.followup.send(embed=embed)

    @bot.tree.command(
        name="emoji-usage",
        description="Top 10 emojis used in the server",
        guild=discord.Object(id=guild_id),
    )
    async def emoji_usage(interaction: discord.Interaction):
        if not command_allowed(interaction, "emoji-usage"):
            await deny(interaction)
            return

        await interaction.response.defer()

        sql = """
        SELECT emoji_label, SUM(count) AS total
        FROM emoji_usage
        WHERE guild_id = ?
        GROUP BY emoji_label
        ORDER BY total DESC
        LIMIT 10
        """
        try:
            rows = await db_query_async(sql, (str(guild_id),))
        except Exception as e:
            await interaction.followup.send(f"Emoji DB error: {e}", ephemeral=True)
            return

        if not rows:
            await interaction.followup.send("No emoji usage data found.", ephemeral=True)
            return

        embed = discord.Embed(title="Server Emoji Usage — Top 10", color=discord.Color.blurple())
        embed.description = "\n".join(
            f"**{i}.** {resolve_colon_label_to_mention(interaction.guild, r['emoji_label'])} — `{fmt(r['total'])}`"
            for i, r in enumerate(rows, 1)
        )
        await interaction.followup.send(embed=embed)

    @bot.tree.command(
        name="emoji-leaderboard",
        description="Top 10 emoji users (current members only)",
        guild=discord.Object(id=guild_id),
    )
    async def emoji_leaderboard(interaction: discord.Interaction):
        if not command_allowed(interaction, "emoji-leaderboard"):
            await deny(interaction)
            return

        await interaction.response.defer()

        totals_sql = f"""
        SELECT {merged_uid_case()} AS user_id, SUM(count) AS total
        FROM emoji_usage
        WHERE guild_id = ?
        GROUP BY user_id
        ORDER BY total DESC
        LIMIT 300
        """
        try:
            totals_rows = await db_query_async(totals_sql, (str(guild_id),))
        except Exception as e:
            await interaction.followup.send(f"Emoji DB error: {e}", ephemeral=True)
            return

        top_users: list[tuple[int, int, str]] = []
        for r in totals_rows:
            uid = int(r["user_id"])
            total = int(r["total"] or 0)
            name = await resolve_member_name(interaction.guild, uid)
            if name:
                top_users.append((uid, total, name))
            if len(top_users) >= 10:
                break

        if not top_users:
            await interaction.followup.send("No leaderboard data found (no current members matched).", ephemeral=True)
            return

        placeholders = ",".join("?" for _ in top_users)
        top_emoji_sql = f"""
        SELECT {merged_uid_case()} AS user_id, emoji_label, SUM(count) AS cnt
        FROM emoji_usage
        WHERE guild_id = ?
          AND ({merged_uid_case()}) IN ({placeholders})
        GROUP BY user_id, emoji_label
        ORDER BY user_id ASC, cnt DESC
        """
        params = (
            str(guild_id),
            *[str(uid) for uid, _, _ in top_users],
        )

        try:
            emoji_rows = await db_query_async(top_emoji_sql, params)
        except Exception as e:
            await interaction.followup.send(f"Emoji DB error: {e}", ephemeral=True)
            return

        top_emoji_map: dict[int, tuple[str, int]] = {}
        for r in emoji_rows:
            uid = int(r["user_id"])
            if uid not in top_emoji_map:
                top_emoji_map[uid] = (r["emoji_label"], int(r["cnt"] or 0))

        lines = []
        for i, (uid, total, name) in enumerate(top_users, 1):
            emoji_label, emoji_cnt = top_emoji_map.get(uid, ("—", 0))
            emoji_label = resolve_colon_label_to_mention(interaction.guild, emoji_label)
            lines.append(f"**{i}.** {name} — `{fmt(total)}` | top: {emoji_label} `{fmt(emoji_cnt)}`")

        embed = discord.Embed(
            title="Emoji Leaderboard — Top 10",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await interaction.followup.send(embed=embed)

    @bot.tree.command(
        name="emoji-reacts",
        description="Top 10 people who react the most",
        guild=discord.Object(id=guild_id),
    )
    async def emoji_reacts(interaction: discord.Interaction):
        if not command_allowed(interaction, "emoji-reacts"):
            await deny(interaction)
            return

        await interaction.response.defer()

        totals_sql = f"""
        SELECT {merged_uid_case()} AS user_id, SUM(count) AS total
        FROM emoji_usage
        WHERE guild_id = ? AND source='reaction'
        GROUP BY user_id
        ORDER BY total DESC
        LIMIT 300
        """
        try:
            totals_rows = await db_query_async(totals_sql, (str(guild_id),))
        except Exception as e:
            await interaction.followup.send(f"Emoji DB error: {e}", ephemeral=True)
            return

        top_users: list[tuple[int, int, str]] = []
        for r in totals_rows:
            uid = int(r["user_id"])
            total = int(r["total"] or 0)
            name = await resolve_member_name(interaction.guild, uid)
            if name:
                top_users.append((uid, total, name))
            if len(top_users) >= 10:
                break

        if not top_users:
            await interaction.followup.send("No reaction leaderboard data found.", ephemeral=True)
            return

        placeholders = ",".join("?" for _ in top_users)
        top_emoji_sql = f"""
        SELECT {merged_uid_case()} AS user_id, emoji_label, SUM(count) AS cnt
        FROM emoji_usage
        WHERE guild_id = ? AND source='reaction'
          AND ({merged_uid_case()}) IN ({placeholders})
        GROUP BY user_id, emoji_label
        ORDER BY user_id ASC, cnt DESC
        """
        params = (
            str(guild_id),
            *[str(uid) for uid, _, _ in top_users],
        )

        try:
            emoji_rows = await db_query_async(top_emoji_sql, params)
        except Exception as e:
            await interaction.followup.send(f"Emoji DB error: {e}", ephemeral=True)
            return

        top_emoji_map: dict[int, tuple[str, int]] = {}
        for r in emoji_rows:
            uid = int(r["user_id"])
            if uid not in top_emoji_map:
                top_emoji_map[uid] = (r["emoji_label"], int(r["cnt"] or 0))

        lines = []
        for i, (uid, total, name) in enumerate(top_users, 1):
            emoji_label, emoji_cnt = top_emoji_map.get(uid, ("—", 0))
            emoji_label = resolve_colon_label_to_mention(interaction.guild, emoji_label)
            lines.append(f"**{i}.** {name} — `{fmt(total)}` | top: {emoji_label} `{fmt(emoji_cnt)}`")

        embed = discord.Embed(
            title="Reaction Emoji Leaderboard — Top 10",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await interaction.followup.send(embed=embed)

    @bot.tree.command(
        name="bottom",
        description="Goonette Paradise's Biggest Bottoms",
        guild=discord.Object(id=guild_id),
    )
    async def bottom(interaction: discord.Interaction):
        if not command_allowed(interaction, "bottom"):
            await deny(interaction)
            return

        await interaction.response.defer()

        sql = f"""
        SELECT {merged_uid_case()} AS user_id, SUM(count) AS total
        FROM emoji_usage
        WHERE guild_id = ?
          AND (
            emoji_label = '🥺'
            OR LOWER(emoji_label) LIKE '%plead%'
          )
        GROUP BY user_id
        ORDER BY total DESC
        LIMIT 300
        """
        try:
            rows = await db_query_async(sql, (str(guild_id),))
        except Exception as e:
            await interaction.followup.send(f"Emoji DB error: {e}", ephemeral=True)
            return

        ranked: list[tuple[str, int]] = []
        for r in rows:
            uid = int(r["user_id"])
            total = int(r["total"] or 0)
            name = await resolve_member_name(interaction.guild, uid)
            if name:
                ranked.append((name, total))
            if len(ranked) >= 5:
                break

        if not ranked:
            await interaction.followup.send("No pleading emoji usage found (for current members).", ephemeral=True)
            return

        lines = [f"**{i}.** {name} | 🥺 `{fmt(total)}`" for i, (name, total) in enumerate(ranked, 1)]

        embed = discord.Embed(
            title="Goonette Paradise's Biggest Bottoms",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await interaction.followup.send(embed=embed)

    @bot.tree.command(
        name="emoji-query",
        description="Show the top 5 current members who use a specific emoji",
        guild=discord.Object(id=guild_id),
    )
    async def emoji_query(interaction: discord.Interaction, emoji: str):
        if not command_allowed(interaction, "emoji-query"):
            await deny(interaction)
            return

        await interaction.response.defer()

        raw = (emoji or "").strip()
        if not raw:
            await interaction.followup.send("Please provide an emoji to search for.", ephemeral=True)
            return

        name_match = re.fullmatch(r":([a-zA-Z0-9_]+):", raw)
        is_name_only = bool(name_match)
        name_only = name_match.group(1).lower() if name_match else None

        try:
            if is_name_only:
                sql = f"""
                SELECT {merged_uid_case()} AS user_id, SUM(count) AS total
                FROM emoji_usage
                WHERE guild_id = ?
                  AND emoji_label LIKE '<%:%:%>'
                  AND LOWER(emoji_label) LIKE ?
                GROUP BY user_id
                ORDER BY total DESC
                LIMIT 300
                """
                like_pattern = f"%:{name_only}:%"
                rows = await db_query_async(sql, (str(guild_id), like_pattern))
                display_label = f":{name_only}:"
            else:
                sql = f"""
                SELECT {merged_uid_case()} AS user_id, SUM(count) AS total
                FROM emoji_usage
                WHERE guild_id = ? AND emoji_label = ?
                GROUP BY user_id
                ORDER BY total DESC
                LIMIT 300
                """
                rows = await db_query_async(sql, (str(guild_id), raw))
                display_label = raw

        except Exception as e:
            await interaction.followup.send(f"Emoji DB error: {e}", ephemeral=True)
            return

        if not rows:
            await interaction.followup.send("No data found for that emoji.", ephemeral=True)
            return

        top: list[tuple[str, int]] = []
        for r in rows:
            uid = int(r["user_id"])
            total = int(r["total"] or 0)
            name = await resolve_member_name(interaction.guild, uid)
            if name:
                top.append((name, total))
            if len(top) >= 5:
                break

        if not top:
            await interaction.followup.send(
                "Data exists, but none of the top users are still in the server.",
                ephemeral=True,
            )
            return

        lines = [f"**{i}.** {name} — `{fmt(total)}`" for i, (name, total) in enumerate(top, 1)]

        embed = discord.Embed(
            title=f"Top users for {resolve_colon_label_to_mention(interaction.guild, display_label)}",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await interaction.followup.send(embed=embed)

    merge_summary = ", ".join(f"{f} -> {t}" for f, t in MERGES)
    print(f"[emoji_stats] Registered emoji commands (merges: {merge_summary})")