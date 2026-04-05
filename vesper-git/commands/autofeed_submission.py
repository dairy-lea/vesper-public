import os
import re
import time
import asyncio
import hashlib
import sqlite3
from pathlib import Path
from typing import List, Tuple, Dict, Optional

import discord


def register_autofeed_submission(
    bot: discord.Client,
    *,
    guild_id: int,
    command_allowed,
    deny,
):
    # ============================================================
    # CONFIG
    # ============================================================

    AUTOFEED_MEDIA_DIR = Path("/mnt/deimos/shared-data/autofeed_media")

    INSTRUCTIONS_IMAGE_PATH = Path("/app/media/feedsubmissions.png")

    TAG = "feed"

    MAX_ATTACHMENTS_PER_DM = 10
    MAX_FILE_BYTES = 40 * 1024 * 1024  # 40MB

    # /feedsubmissions can be run only in these channels
    ALLOWED_FEEDSUBMISSIONS_CHANNEL_IDS = {
        1170273353068720138,
        1173266285946228826,
        1173443572809355267,
    }

    # /uploadstats can be run by anyone, but only in these channels
    ALLOWED_UPLOADSTATS_CHANNEL_IDS = {
        1173443572809355267,
        1173266285946228826,
    }

    # Optional manual rehash command can run only in these channels
    ALLOWED_REHASH_CHANNEL_IDS = {
        1402368218286522583,
        1173266285946228826,
    }

    # Log channel
    LOG_CHANNEL_ID = 1402368218286522583

    # manual uploads attributed to owner
    FALLBACK_USER_ID = int(os.getenv("OWNER_USER_ID", "0") or "0")

    # Hash DB
    HASH_DB_PATH = Path("/app/data/autofeed_hashes.sqlite")

    # Progress logging interval for scans
    SCAN_PROGRESS_EVERY = 100

    # Images + gifs only (no videos)
    ALLOWED_EXTS = {
        ".jpg", ".jpeg", ".png", ".webp", ".gif",
        ".apng", ".bmp", ".tiff", ".tif", ".avif",
    }

    VIDEO_EXTS = {
        ".mp4", ".mov", ".webm", ".mkv", ".avi", ".wmv", ".flv", ".m4v",
    }

    # ============================================================
    # UPLOAD COUNT CACHE
    # ============================================================

    _counts_ready: bool = False
    _upload_counts: Dict[int, int] = {}

    def _try_parse_user_id_from_filename(filename: str) -> Optional[int]:
        """
        Expected format from this bot:
            <ts>_<author_id>_<originalname>
        We parse the second underscore-separated token as user id.
        """
        try:
            parts = filename.split("_", 2)
            if len(parts) < 2:
                return None
            uid = int(parts[1])
            if uid <= 0:
                return None
            return uid
        except Exception:
            return None

    def _iter_all_files(root: Path) -> List[Path]:
        out: List[Path] = []
        if not root.is_dir():
            return out
        for p in root.rglob("*"):
            if p.is_file() and not p.name.startswith("."):
                out.append(p)
        return out

    def _ensure_counts_loaded():
        nonlocal _counts_ready, _upload_counts
        if _counts_ready:
            return

        _upload_counts = {}
        try:
            AUTOFEED_MEDIA_DIR.mkdir(parents=True, exist_ok=True)
            for p in _iter_all_files(AUTOFEED_MEDIA_DIR):
                uid = _try_parse_user_id_from_filename(p.name)
                if uid is None:
                    uid = FALLBACK_USER_ID
                _upload_counts[uid] = _upload_counts.get(uid, 0) + 1
        except Exception:
            pass

        _counts_ready = True

    def _inc_user_count(user_id: int, n: int = 1):
        _ensure_counts_loaded()
        _upload_counts[user_id] = _upload_counts.get(user_id, 0) + n

    def _get_user_total(user_id: int) -> int:
        _ensure_counts_loaded()
        return int(_upload_counts.get(user_id, 0))

    def _get_global_total() -> int:
        _ensure_counts_loaded()
        return int(sum(_upload_counts.values()))

    def _get_all_counts_sorted() -> List[Tuple[int, int]]:
        _ensure_counts_loaded()
        items = list(_upload_counts.items())
        items.sort(key=lambda x: x[1], reverse=True)
        return items

    # ============================================================
    # HELPERS
    # ============================================================

    def _is_dm(message: discord.Message) -> bool:
        return message.guild is None and isinstance(message.channel, discord.DMChannel)

    def _safe_filename(name: str) -> str:
        name = name.strip().replace(" ", "_")
        name = re.sub(r"[^A-Za-z0-9._-]+", "", name)
        return name or "upload"

    def _ext(name: str) -> str:
        return Path(name).suffix.lower()

    def _fmt_mb(nbytes: int) -> str:
        return f"{nbytes / (1024 * 1024):.1f}MB"

    def _user_label(user: discord.abc.User) -> str:
        # Username only, no mention/ping.
        return str(user)

    async def _get_log_channel() -> discord.abc.Messageable | None:
        g = bot.get_guild(guild_id)
        if not g:
            return None
        return g.get_channel(LOG_CHANNEL_ID)

    async def _log(msg: str):
        ch = await _get_log_channel()
        if not ch:
            return
        try:
            await ch.send(msg, allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            pass

    async def _dm_send(channel: discord.DMChannel, text: str):
        try:
            await channel.send(text)
        except Exception:
            pass

    async def _ensure_dir() -> bool:
        try:
            AUTOFEED_MEDIA_DIR.mkdir(parents=True, exist_ok=True)
            return True
        except Exception:
            return False

    async def _best_effort_username(guild: Optional[discord.Guild], user_id: int) -> str:
        """
        Return a non-pingable username string.
        Prefer cached member -> fetch member -> fallback to raw user id.
        """
        if guild is None:
            return f"user {user_id}"

        m = guild.get_member(user_id)
        if m is not None:
            return m.display_name

        try:
            m2 = await guild.fetch_member(user_id)
            if m2 is not None:
                return m2.display_name
        except Exception:
            pass

        return f"user {user_id}"

    def _is_allowed_media_file(p: Path) -> bool:
        return p.is_file() and p.suffix.lower() in ALLOWED_EXTS and not p.name.startswith(".")

    # ============================================================
    # HASH DB
    # ============================================================

    _hash_db_lock = asyncio.Lock()
    _hash_db_ready = False

    def _db_connect() -> sqlite3.Connection:
        conn = sqlite3.connect(str(HASH_DB_PATH), timeout=30, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _db_init_sync():
        HASH_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = _db_connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS media_hashes (
                    hash TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    ts INTEGER NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    async def _db_init():
        nonlocal _hash_db_ready
        if _hash_db_ready:
            return
        async with _hash_db_lock:
            if _hash_db_ready:
                return
            await asyncio.to_thread(_db_init_sync)
            _hash_db_ready = True

    def _sha256_bytes(data: bytes) -> str:
        h = hashlib.sha256()
        h.update(data)
        return h.hexdigest()

    def _sha256_file_sync(path: Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while True:
                chunk = f.read(1024 * 1024)  # 1MB
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()

    def _db_get_by_hash_sync(digest: str) -> Optional[Tuple[str, int, int]]:
        conn = _db_connect()
        try:
            row = conn.execute(
                "SELECT filename, user_id, ts FROM media_hashes WHERE hash = ? LIMIT 1",
                (digest,),
            ).fetchone()
            if not row:
                return None
            return (str(row[0]), int(row[1]), int(row[2]))
        finally:
            conn.close()

    def _db_put_hash_sync(digest: str, filename: str, user_id: int, ts: int) -> bool:
        """
        Returns True if inserted, False if it already existed.
        """
        conn = _db_connect()
        try:
            cur = conn.execute(
                "INSERT OR IGNORE INTO media_hashes(hash, filename, user_id, ts) VALUES(?,?,?,?)",
                (digest, filename, int(user_id), int(ts)),
            )
            conn.commit()
            return cur.rowcount == 1
        finally:
            conn.close()

    async def _hash_exists(digest: str) -> Optional[Tuple[str, int, int]]:
        await _db_init()
        return await asyncio.to_thread(_db_get_by_hash_sync, digest)

    async def _hash_insert(digest: str, filename: str, user_id: int, ts: int) -> bool:
        await _db_init()
        return await asyncio.to_thread(_db_put_hash_sync, digest, filename, int(user_id), int(ts))

    async def _rehash_existing_folder(log_prefix: str = "🔎 AutoFeed hash scan") -> Tuple[int, int, int]:
        """
        Scan existing files in AUTOFEED_MEDIA_DIR, hash them, and insert into DB.
        Logs progress every SCAN_PROGRESS_EVERY files.
        Returns: (scanned_files, inserted, already_known)
        """
        await _db_init()
        try:
            AUTOFEED_MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        except Exception:
            return (0, 0, 0)

        files = [p for p in _iter_all_files(AUTOFEED_MEDIA_DIR) if _is_allowed_media_file(p)]
        total = len(files)

        scanned = 0
        inserted = 0
        known = 0

        # One "start" log so you know it's doing something
        if total > 0:
            await _log(f"{log_prefix}: starting — {total} file(s) to scan…")

        for p in files:
            scanned += 1

            try:
                digest = await asyncio.to_thread(_sha256_file_sync, p)
            except Exception:
                # Still log progress; just skip this file
                digest = None

            if digest:
                uid = _try_parse_user_id_from_filename(p.name)
                if uid is None:
                    uid = FALLBACK_USER_ID

                try:
                    ts = int(p.stat().st_mtime)
                except Exception:
                    ts = int(time.time())

                ok = await _hash_insert(digest, p.name, uid, ts)
                if ok:
                    inserted += 1
                else:
                    known += 1

            if SCAN_PROGRESS_EVERY > 0 and scanned % SCAN_PROGRESS_EVERY == 0:
                await _log(f"{log_prefix}: {scanned}/{total} scanned… (indexed {inserted}, known {known})")

        if total > 0:
            await _log(f"{log_prefix}: done — scanned {scanned}, indexed {inserted}, already-known {known}.")

        return (scanned, inserted, known)

    async def _startup_rehash_task():
        # Wait until bot is ready so guild/log channel exists
        try:
            await bot.wait_until_ready()
        except Exception:
            return

        try:
            await _rehash_existing_folder(log_prefix="🔎 AutoFeed hash scan")
        except Exception as e:
            await _log(f"⚠️ AutoFeed hash scan failed: `{type(e).__name__}`")

    # Kick off the startup scan
    try:
        bot.loop.create_task(_startup_rehash_task())
    except Exception:
        # If bot.loop is unavailable for some reason, fail silently
        pass

    # ============================================================
    # SAVE ATTACHMENT 
    # ============================================================

    async def _save_attachment(att: discord.Attachment, author_id: int) -> Tuple[bool, str]:
        filename = _safe_filename(att.filename)
        ext = _ext(filename)
        ct = (att.content_type or "").lower()

        # Video warning
        if ext in VIDEO_EXTS or ct.startswith("video/"):
            return (False, f"Video detected: `{att.filename}` (images/gifs only).")

        # Allowed types
        if ext not in ALLOWED_EXTS:
            return (False, f"Unsupported type: `{att.filename}` (images/gifs only).")

        # Size warning
        if att.size and att.size > MAX_FILE_BYTES:
            return (False, f"Too large: `{att.filename}` is {_fmt_mb(att.size)} (max 40.0MB).")

        if not await _ensure_dir():
            return (False, "Cannot write to autofeed folder (not writable).")

        try:
            data = await att.read()
        except Exception as e:
            return (False, f"Failed to read `{att.filename}`: `{type(e).__name__}`")

        # Extra safety: enforce size even if Discord reports wrong
        if len(data) > MAX_FILE_BYTES:
            return (False, f"Too large: `{att.filename}` is {_fmt_mb(len(data))} (max 40.0MB).")

        digest = _sha256_bytes(data)
        existing = await _hash_exists(digest)
        if existing is not None:
            existing_name, _uid, _ts = existing
            return (False, f"Duplicate detected: `{att.filename}` already exists as `{existing_name}`.")

        ts = int(time.time())
        out_name = f"{ts}_{author_id}_{filename}"
        out_path = AUTOFEED_MEDIA_DIR / out_name

        # Write to disk atomically-ish (tmp then replace)
        try:
            tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")

            def _write_bytes():
                with open(tmp_path, "wb") as f:
                    f.write(data)
                os.replace(tmp_path, out_path)

            await asyncio.to_thread(_write_bytes)
        except PermissionError:
            return (False, "Permission error writing autofeed folder (mounted read-only?).")
        except Exception as e:
            return (False, f"Save failed for `{att.filename}`: `{type(e).__name__}`")

        # Insert hash mapping AFTER file save
        inserted = await _hash_insert(digest, out_name, author_id, ts)
        if not inserted:
            # rare race case
            return (False, f"Duplicate detected late: `{att.filename}` already existed. (Saved as `{out_name}`)")

        _inc_user_count(author_id, 1)
        return (True, out_name)

    # ============================================================
    # SLASH COMMAND: /feedsubmissions (EPHEMERAL)
    # ============================================================

    @bot.tree.command(
        name="feedsubmissions",
        description="How to submit images/gifs to AutoFeed (DM-only)",
        guild=discord.Object(id=guild_id),
    )
    async def feedsubmissions_cmd(interaction: discord.Interaction):
        if interaction.channel_id not in ALLOWED_FEEDSUBMISSIONS_CHANNEL_IDS:
            allowed_list = "\n".join(f"• <#{cid}>" for cid in sorted(ALLOWED_FEEDSUBMISSIONS_CHANNEL_IDS))
            await interaction.response.send_message(
                "Please run **/feedsubmissions** in one of these channels:\n" + allowed_list,
                ephemeral=True,
            )
            return

        # Keep your existing gate
        if not command_allowed(interaction, "feedsubmissions"):
            await deny(interaction)
            return

        await _log(f"📥 /feedsubmissions used by **{_user_label(interaction.user)}** in <#{interaction.channel_id}>")

        embed = discord.Embed(
            title="📥 Submit media for AutoFeed",
            description=(
                "To keep the server clean, submissions happen in **DMs**.\n\n"
                "**Send me a DM with:**\n"
                f"1) The tag: `{TAG}`\n"
                f"2) Up to **{MAX_ATTACHMENTS_PER_DM}** attached **images/gifs**\n\n"
                "**Example DM:**\n"
                f"`{TAG}` + attach your files\n\n"
                "Allowed: images + gifs\n"
                "Not allowed: videos (anything you have to click play)\n"
                "Max size: **40MB** per file\n\n"
                "**DMs must be open**\n"
                "**Server Settings → Privacy → Allow direct messages from server members**"
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Tip: Tag is case-insensitive (feed/Feed/FEED all work).")

        if INSTRUCTIONS_IMAGE_PATH.is_file():
            filename = INSTRUCTIONS_IMAGE_PATH.name
            embed.set_image(url=f"attachment://{filename}")
            file = discord.File(str(INSTRUCTIONS_IMAGE_PATH), filename=filename)
            await interaction.response.send_message(embed=embed, file=file, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)

    # ============================================================
    # SLASH COMMAND: /uploadstats
    # ============================================================

    @bot.tree.command(
        name="uploadstats",
        description="AutoFeed stats",
        guild=discord.Object(id=guild_id),
    )
    async def uploadstats_cmd(interaction: discord.Interaction):
        if interaction.channel_id not in ALLOWED_UPLOADSTATS_CHANNEL_IDS:
            allowed_list = "\n".join(f"• <#{cid}>" for cid in sorted(ALLOWED_UPLOADSTATS_CHANNEL_IDS))
            await interaction.response.send_message(
                "Please run **/uploadstats** in one of these channels:\n" + allowed_list,
                ephemeral=True,
            )
            return

        await interaction.response.defer()

        items = _get_all_counts_sorted()
        if not items:
            await interaction.followup.send(
                "No uploads found yet.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        g = bot.get_guild(guild_id)
        total_files = sum(c for _, c in items)

        lines: List[str] = []
        for uid, count in items[:50]:
            name = await _best_effort_username(g, uid)
            lines.append(f"{name} — {count}")

        if len(items) > 50:
            lines.append(f"... and {len(items) - 50} more")

        text = f"**Total files:** {total_files}\n\n" + "\n".join(lines)

        await interaction.followup.send(
            text,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    # ============================================================
    # SLASH COMMAND: /rehashfeed
    # ============================================================

    @bot.tree.command(
        name="rehashfeed",
        description="rebuild hashdb",
        guild=discord.Object(id=guild_id),
    )
    async def rehashfeed_cmd(interaction: discord.Interaction):
        if interaction.channel_id not in ALLOWED_REHASH_CHANNEL_IDS:
            allowed_list = "\n".join(f"• <#{cid}>" for cid in sorted(ALLOWED_REHASH_CHANNEL_IDS))
            await interaction.response.send_message(
                "Please run **/rehashfeed** in one of these channels:\n" + allowed_list,
                ephemeral=True,
            )
            return

        if not command_allowed(interaction, "rehashfeed"):
            await deny(interaction)
            return

        await interaction.response.defer(ephemeral=True)

        await _log(f"/rehashfeed by **{_user_label(interaction.user)}** — starting…")
        scanned, inserted, known = await _rehash_existing_folder(log_prefix="/rehashfeed progress")
        await _log(f"/rehashfeed by **{_user_label(interaction.user)}** — done (scanned {scanned}, indexed {inserted}, known {known}).")

        await interaction.followup.send(
            f"Rehash complete.\nScanned: {scanned}\nIndexed: {inserted}\nAlready-known: {known}",
            ephemeral=True,
        )

    # ============================================================
    # DM LISTENER: handle "feed" + attachments
    # ============================================================

    async def _on_message(message: discord.Message):
        if message.author.bot:
            return
        if not _is_dm(message):
            return

        content = (message.content or "").strip().lower()

        if content == "list":
            await _dm_send(message.channel, f"Available submission tags: `{TAG}`")
            return

        if not content:
            return

        first_word = content.split()[0]
        if first_word != TAG:
            return

        if not message.attachments:
            await _dm_send(
                message.channel,
                f"I see the `{TAG}` tag, but no files were attached.\n"
                f"Attach up to **{MAX_ATTACHMENTS_PER_DM}** images/gifs and try again."
            )
            return

        attachments = message.attachments[:MAX_ATTACHMENTS_PER_DM]
        extra = len(message.attachments) - len(attachments)

        accepted_names: List[str] = []
        rejected_notes: List[str] = []

        for att in attachments:
            ok, note = await _save_attachment(att, message.author.id)
            if ok:
                accepted_names.append(note)
            else:
                if "Too large" in note:
                    note += " Try compressing/resizing it."
                if "Video detected" in note:
                    note += " Please send a still image or gif instead."
                rejected_notes.append(note)

        if extra > 0:
            rejected_notes.append(
                f"You attached **{extra}** extra file(s). Max per message is **{MAX_ATTACHMENTS_PER_DM}**."
            )

        # Totals (after successful saves in this DM)
        user_total = _get_user_total(message.author.id)
        global_total = _get_global_total()
        percent = (user_total / global_total * 100.0) if global_total > 0 else 0.0

        if accepted_names:
            await _dm_send(
                message.channel,
                "**Accepted:**\n"
                + "\n".join(f"✅ `{n}`" for n in accepted_names)
                + f"\n\nYou have added **{user_total}** file(s) out of **{global_total}**\n"
                + f"That's **{percent:.2f}%** !!!!!!!\n"
                + f"This was added just for iris."
            )
        if rejected_notes:
            await _dm_send(message.channel, "**Not accepted:**\n" + "\n".join(rejected_notes))
        if accepted_names and not rejected_notes:
            await _dm_send(
                message.channel,
                "Thanks! Your media has been added to the autofeed bot, thanks for making our community a better place"
            )

        user = _user_label(message.author)
        total = len(message.attachments)
        acc = len(accepted_names)
        rej = len(rejected_notes)

        if total > 0:
            if acc > 0 and rej == 0:
                await _log(
                    f"AutoFeed submit: **{user}** accepted {acc}/{total} file(s): "
                    + ", ".join(f"`{n}`" for n in accepted_names[:8])
                    + (" …" if len(accepted_names) > 8 else "")
                )
            elif acc == 0 and rej > 0:
                await _log(
                    f"AutoFeed submit: **{user}** rejected {rej}/{total} file(s). Top reason: {rejected_notes[0]}"
                )
            else:
                await _log(f"AutoFeed submit: **{user}** accepted {acc}/{total} file(s), rejected {rej}/{total}.")

    bot.add_listener(_on_message, "on_message")
