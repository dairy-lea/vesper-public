import os
import re
import time
import queue
import threading
import sqlite3
from typing import Optional, Set, List, Tuple

import discord
import emoji as emoji_lib  # pip install emoji


CUSTOM_EMOJI_RE = re.compile(r"<a?:([a-zA-Z0-9_]+):(\d+)>")

def register_emoji_live(
    bot: discord.Client,
    *,
    guild_id: int,
    data_dir: str = "/app/data",
    excluded_channel_ids: Optional[Set[int]] = None,
    status_channel_id: Optional[int] = None,
):
    """
    Live emoji tracking (no extra deps), writing into existing schema:

    emoji_events(
      id, ts, guild_id, channel_id, message_id, user_id,
      emoji_key, emoji_label, source
    )

    - emoji_key: stable identifier (:name:id for custom, or unicode char)
    - emoji_label: friendly label (:name: for custom, or unicode char)
    - source: "text" or "reaction"
    """

    excluded_channel_ids = set(excluded_channel_ids or set())
    os.makedirs(data_dir, exist_ok=True)
    db_path = os.path.join(data_dir, "vesper_emoji.sqlite")

    q: "queue.Queue[tuple]" = queue.Queue(maxsize=50_000)
    writer_thread: Optional[threading.Thread] = None
    writer_stop = threading.Event()

    def _status(msg: str):
        if not status_channel_id:
            return
        ch = bot.get_channel(int(status_channel_id))
        if not isinstance(ch, discord.TextChannel):
            return
        try:
            bot.loop.create_task(ch.send(msg))
        except Exception:
            pass

    def _ensure_table(con: sqlite3.Connection):
        """
        Ensure emoji_events exists with the columns your DB actually uses.
        We DO NOT rename or drop anything.
        """
        con.execute("PRAGMA journal_mode=WAL;")
        con.execute("PRAGMA synchronous=NORMAL;")
        con.execute("PRAGMA busy_timeout=10000;")

        con.execute(
            """
            CREATE TABLE IF NOT EXISTS emoji_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts INTEGER NOT NULL,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                emoji_key TEXT NOT NULL,
                emoji_label TEXT NOT NULL,
                source TEXT NOT NULL
            );
            """
        )
        con.execute("CREATE INDEX IF NOT EXISTS idx_emoji_events_ts ON emoji_events(ts);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_emoji_events_user ON emoji_events(user_id);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_emoji_events_chan ON emoji_events(channel_id);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_emoji_events_key ON emoji_events(emoji_key);")
        con.commit()

        # sanity write test
        try:
            con.execute(
                "INSERT INTO emoji_events (ts,guild_id,channel_id,message_id,user_id,emoji_key,emoji_label,source) VALUES (?,?,?,?,?,?,?,?)",
                (int(time.time()), int(guild_id), 0, 0, 0, "__vesper_write_test__", "__vesper_write_test__", "text"),
            )
            con.commit()
            con.execute("DELETE FROM emoji_events WHERE emoji_key='__vesper_write_test__'")
            con.commit()
        except Exception as e:
            _status(f"⚠️ Emoji DB not writable at `{db_path}`: `{type(e).__name__}: {e}`")

    def _normalize_custom(name: str, eid: str) -> Tuple[str, str]:
        # key is stable; label is friendly
        key = f":{name}:{eid}"
        label = f":{name}:"
        return key, label

    def _extract_emojis_from_text(text: str) -> List[Tuple[str, str]]:
        """
        Returns list of (emoji_key, emoji_label)
        """
        out: List[Tuple[str, str]] = []
        text = text or ""

        # Custom emojis
        for m in CUSTOM_EMOJI_RE.finditer(text):
            out.append(_normalize_custom(m.group(1), m.group(2)))

        # Unicode emojis
        for item in emoji_lib.emoji_list(text):
            e = item.get("emoji")
            if e:
                out.append((e, e))

        return out

    def _writer():
        try:
            con = sqlite3.connect(db_path, timeout=10, check_same_thread=False)
            _ensure_table(con)
        except Exception as e:
            _status(f"⚠️ Emoji live writer failed to open DB `{db_path}`: `{type(e).__name__}: {e}`")
            return

        batch: List[tuple] = []
        last_flush = time.time()

        while not writer_stop.is_set():
            try:
                item = q.get(timeout=1.0)
                batch.append(item)
            except queue.Empty:
                pass

            now = time.time()
            if batch and (len(batch) >= 250 or (now - last_flush) >= 2.0):
                try:
                    con.executemany(
                        "INSERT INTO emoji_events (ts,guild_id,channel_id,message_id,user_id,emoji_key,emoji_label,source) VALUES (?,?,?,?,?,?,?,?)",
                        batch,
                    )
                    con.commit()
                except Exception:
                    time.sleep(0.25)
                batch.clear()
                last_flush = now

        # final flush
        if batch:
            try:
                con.executemany(
                    "INSERT INTO emoji_events (ts,guild_id,channel_id,message_id,user_id,emoji_key,emoji_label,source) VALUES (?,?,?,?,?,?,?,?)",
                    batch,
                )
                con.commit()
            except Exception:
                pass

        try:
            con.close()
        except Exception:
            pass

    def _ensure_writer_started():
        nonlocal writer_thread
        if writer_thread is not None:
            return
        writer_thread = threading.Thread(target=_writer, daemon=True)
        writer_thread.start()
        _status(f"✅ Emoji live tracking active. DB: `{db_path}`")

    def _enqueue(*, channel_id: int, message_id: int, user_id: int, pairs: List[Tuple[str, str]], source: str):
        ts = int(time.time())
        for key, label in pairs:
            row = (ts, int(guild_id), int(channel_id), int(message_id), int(user_id), str(key), str(label), str(source))
            try:
                q.put_nowait(row)
            except queue.Full:
                return

    async def _on_ready():
        _ensure_writer_started()

    async def _on_message(message: discord.Message):
        if not message.guild or int(message.guild.id) != int(guild_id):
            return
        if message.author.bot:
            return
        if int(message.channel.id) in excluded_channel_ids:
            return

        pairs = _extract_emojis_from_text(message.content or "")
        if pairs:
            _enqueue(
                channel_id=message.channel.id,
                message_id=message.id,
                user_id=message.author.id,
                pairs=pairs,
                source="text",
            )

    async def _on_raw_reaction_add(payload: discord.RawReactionActionEvent):
        if int(payload.guild_id or 0) != int(guild_id):
            return
        if int(payload.channel_id) in excluded_channel_ids:
            return

        e = payload.emoji
        if getattr(e, "id", None):
            key, label = _normalize_custom(e.name, str(e.id))
        else:
            key, label = (str(e), str(e))

        _enqueue(
            channel_id=payload.channel_id,
            message_id=payload.message_id,
            user_id=payload.user_id,
            pairs=[(key, label)],
            source="reaction",
        )

    # add_listener avoids overriding your existing @bot.event on_message
    bot.add_listener(_on_ready, "on_ready")
    bot.add_listener(_on_message, "on_message")
    bot.add_listener(_on_raw_reaction_add, "on_raw_reaction_add")
