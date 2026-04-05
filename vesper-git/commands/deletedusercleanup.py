import asyncio
import datetime as dt
from typing import Optional, Set, Dict, List, Tuple

import discord


def _months_ago_utc(months: int) -> dt.datetime:
    """
    Returns an approximate UTC datetime for 'months ago'.
    Uses 30 days per month to keep dependencies simple.
    """
    if months < 1:
        months = 1
    return dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=months * 30)


def register_deletedusercleanup(
    bot: discord.Client,
    *,
    guild_id: int,
    allowed_user_ids: Set[int],
    admin_channel_id: int,
    excluded_channel_ids: Optional[Set[int]] = None,
    log_channel_id: Optional[int] = None,
):
    """
    /deletedusercleanup <months>

    Scans text channels + threads (active + archived) for messages within the last <months> months
    and deletes messages authored by DELETED accounts. Deletes one-by-one.

    Only runnable by allowed_user_ids and ONLY inside admin_channel_id.
    """

    excluded_channel_ids = excluded_channel_ids or set()

    def _is_allowed(interaction: discord.Interaction) -> bool:
        return bool(interaction.user and interaction.user.id in allowed_user_ids)

    def _is_admin_channel(interaction: discord.Interaction) -> bool:
        return interaction.channel_id == admin_channel_id

    async def _send_error(admin_ch: discord.TextChannel, text: str):
        # Only errors get posted (per your request)
        try:
            await admin_ch.send(f"⚠️ {text}")
        except Exception:
            pass

    async def _log(guild: discord.Guild, text: str):
        if not log_channel_id:
            return
        ch = guild.get_channel(log_channel_id)
        if isinstance(ch, discord.TextChannel):
            try:
                await ch.send(text)
            except Exception:
                pass

    def _eligible_text_channels(guild: discord.Guild) -> List[discord.TextChannel]:
        chans: List[discord.TextChannel] = []
        for ch in guild.text_channels:
            if ch.id in excluded_channel_ids:
                continue
            chans.append(ch)
        return chans

    async def _gather_threads(
        guild: discord.Guild,
        text_channels: List[discord.TextChannel],
        admin_ch: discord.TextChannel,
    ) -> Tuple[List[discord.Thread], List[discord.Thread]]:
        """
        Returns: (active_threads, archived_threads)
        Tries to include archived threads per text channel.
        """
        active: List[discord.Thread] = []
        archived: List[discord.Thread] = []

        # Active threads (includes active forum posts)
        try:
            active = list(guild.threads)
        except Exception:
            active = []

        # Archived threads channel-by-channel
        for parent in text_channels:
            if parent.id in excluded_channel_ids:
                continue

            # Public archived threads
            try:
                async for th in parent.archived_threads(limit=None):
                    archived.append(th)
            except Exception:
                await _send_error(admin_ch, f"Could not read archived threads in #{parent.name} (missing perms or API error).")

            # Private archived threads (may not be supported by your discord.py version)
            try:
                async for th in parent.archived_threads(limit=None, private=True):
                    archived.append(th)
            except TypeError:
                # Older discord.py: no private=True
                pass
            except Exception:
                # Often permission-related; keep it to a single error message
                await _send_error(admin_ch, f"Could not read archived private threads in #{parent.name} (likely missing perms).")

        # Filter out threads whose parent channel is excluded
        active = [t for t in active if getattr(t, "parent_id", None) not in excluded_channel_ids]
        archived = [t for t in archived if getattr(t, "parent_id", None) not in excluded_channel_ids]

        return active, archived

    async def _is_deleted_account(user_id: int, cache: Dict[int, bool]) -> bool:
        """
        Returns True if the user_id appears to belong to a deleted account (Discord 404 on fetch_user).
        Cached so we only check each ID once.
        """
        if user_id in cache:
            return cache[user_id]

        try:
            await bot.fetch_user(user_id)
            cache[user_id] = False
            return False
        except discord.NotFound:
            cache[user_id] = True
            return True
        except discord.HTTPException:
            # If Discord errors, assume NOT deleted so we don't accidentally wipe messages
            cache[user_id] = False
            return False

    async def _scan_and_delete_deleted_users(
        target: discord.abc.Messageable,
        *,
        label: str,
        after_dt: dt.datetime,
        deleted_cache: Dict[int, bool],
        admin_ch: discord.TextChannel,
    ) -> Tuple[int, int]:
        """
        Scans messages after 'after_dt' and deletes those from deleted accounts.
        Returns (scanned_messages, deleted_messages).
        """
        scanned = 0
        deleted = 0

        # Track if we already reported an error for this target, to avoid spam
        error_reported = False

        try:
            async for msg in target.history(limit=None, after=after_dt, oldest_first=False):
                scanned += 1

                # Skip bot messages/webhooks (not "deleted user" cleanups)
                if getattr(msg.author, "bot", False):
                    continue

                uid = msg.author.id

                # Check if the account is deleted (cached)
                is_deleted = await _is_deleted_account(uid, deleted_cache)
                if not is_deleted:
                    continue

                # Delete one-by-one (as requested)
                try:
                    await msg.delete()
                    deleted += 1
                except discord.Forbidden:
                    if not error_reported:
                        await _send_error(admin_ch, f"Missing delete perms in {label} (Forbidden).")
                        error_reported = True
                except discord.HTTPException:
                    # Rate limit / transient error — just keep going slowly
                    pass

                # Gentle pacing (helps avoid hard rate limits)
                await asyncio.sleep(1.1)

        except discord.Forbidden:
            await _send_error(admin_ch, f"Missing read/history perms in {label} (Forbidden).")
        except Exception as e:
            await _send_error(admin_ch, f"Error scanning {label}: `{type(e).__name__}`")

        return scanned, deleted

    @bot.tree.command(
        name="deletedusercleanup",
        description="Delete messages from deleted accounts",
        guild=discord.Object(id=guild_id),
    )
    async def deletedusercleanup_cmd(
        interaction: discord.Interaction,
        months: int = 6,
    ):
        # Who can run it
        if not _is_allowed(interaction):
            await interaction.response.send_message("You can't use this command.", ephemeral=True)
            return

        # Where it can run
        if not _is_admin_channel(interaction):
            await interaction.response.send_message("This command can only be used in the admin channel.", ephemeral=True)
            return

        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("This must be used in a server.", ephemeral=True)
            return

        admin_ch = guild.get_channel(admin_channel_id)
        if not isinstance(admin_ch, discord.TextChannel):
            await interaction.response.send_message("Admin channel ID is wrong (not a text channel).", ephemeral=True)
            return

        # Quick ack (no spam)
        await interaction.response.send_message(
            "Deleted user cleanup started. I’ll post one status message here and update it when finished.",
            ephemeral=True,
        )

        after_dt = _months_ago_utc(months)

        status_msg = await admin_ch.send(
            f"**deletedusercleanup started**\n"
            f"Scope: **all text channels + threads**\n"
            f"Window: last **{months}** month(s) (~{months*30} days)\n"
            f"Deleting: messages from **deleted accounts** (one-by-one)\n"
            f"Excluded targets: **{len(excluded_channel_ids)}**"
        )

        # Cache of user_id -> is_deleted
        deleted_cache: Dict[int, bool] = {}

        total_scanned = 0
        total_deleted = 0

        text_channels = _eligible_text_channels(guild)
        active_threads, archived_threads = await _gather_threads(guild, text_channels, admin_ch)

        # Build scan targets
        scan_targets: List[Tuple[str, discord.abc.Messageable]] = []
        for ch in text_channels:
            if ch.id in excluded_channel_ids:
                continue
            scan_targets.append((f"#{ch.name}", ch))

        for th in active_threads:
            if th.id in excluded_channel_ids:
                continue
            scan_targets.append((f"🧵 {th.name}", th))

        for th in archived_threads:
            if th.id in excluded_channel_ids:
                continue
            scan_targets.append((f"🧵(archived) {th.name}", th))

        # Safety cap: if you have *insane* archived thread volume
        MAX_TARGETS = 8000
        if len(scan_targets) > MAX_TARGETS:
            scan_targets = scan_targets[:MAX_TARGETS]
            await _send_error(admin_ch, f"Safety cap hit: too many targets. Limited to first {MAX_TARGETS} channels/threads.")

        # Run sweep
        for label, target in scan_targets:
            scanned, deleted = await _scan_and_delete_deleted_users(
                target,
                label=label,
                after_dt=after_dt,
                deleted_cache=deleted_cache,
                admin_ch=admin_ch,
            )
            total_scanned += scanned
            total_deleted += deleted

        await status_msg.edit(
            content=(
                f"**deletedusercleanup finished**\n"
                f"Window: last **{months}** month(s) (~{months*30} days)\n"
                f"Scanned messages: **{total_scanned:,}**\n"
                f"Deleted messages: **{total_deleted:,}**\n"
                f"Unique authors checked: **{len(deleted_cache):,}**\n"
                f"Excluded targets: **{len(excluded_channel_ids)}**"
            )
        )

        await _log(
            guild,
            f"🧹 deletedusercleanup: {interaction.user} deleted {total_deleted} msgs from deleted accounts (months={months}).",
        )
