import asyncio
import datetime as dt
from typing import Optional, Set, List, Tuple

import discord


def register_scorchedearth(
    bot: discord.Client,
    *,
    guild_id: int,
    allowed_user_ids: Set[int],
    admin_channel_id: int,
    excluded_channel_ids: Optional[Set[int]] = None,
    log_channel_id: Optional[int] = None,
):
    """
    /scorchedearth <user> <count> <confirm>

    Run ONLY in the admin channel, but deletes up to <count> messages
    by <user> across the server (text channels + threads).
    FULL scan of each channel/thread history.

    confirm must be exactly: BURN
    """

    excluded_channel_ids = excluded_channel_ids or set()

    def _is_allowed(interaction: discord.Interaction) -> bool:
        return bool(interaction.user and interaction.user.id in allowed_user_ids)

    def _is_admin_channel(interaction: discord.Interaction) -> bool:
        return interaction.channel_id == admin_channel_id

    async def _send_error(admin_ch: discord.TextChannel, text: str):
        # Errors are allowed as separate messages per your request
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
            # we purposely skip admin channel if excluded by you
            chans.append(ch)
        return chans

    async def _gather_threads(guild: discord.Guild, text_channels: List[discord.TextChannel], admin_ch: discord.TextChannel):
        """
        Returns: (active_threads, archived_threads)
        Includes:
          - active threads from guild.threads
          - archived public threads per text channel
          - archived private threads per text channel (bot needs perms)
        """
        active: List[discord.Thread] = []
        archived: List[discord.Thread] = []

        # Active threads (includes forum posts that are active)
        try:
            active = list(guild.threads)
        except Exception:
            active = []

        # Archived threads can be a lot. We fetch them channel-by-channel.
        for parent in text_channels:
            # Skip excluded parents
            if parent.id in excluded_channel_ids:
                continue

            # Public archived threads
            try:
                async for th in parent.archived_threads(limit=None):
                    archived.append(th)
            except Exception:
                # Don't spam; only errors
                await _send_error(admin_ch, f"Could not read archived public threads in #{parent.name} (missing perms or API error).")

            # Private archived threads (requires more perms; may fail often)
            try:
                async for th in parent.archived_threads(limit=None, private=True):
                    archived.append(th)
            except TypeError:
                # Some discord.py versions don’t support private=True here.
                pass
            except Exception:
                # Only errors
                await _send_error(admin_ch, f"Could not read archived private threads in #{parent.name} (likely missing perms).")

        # Remove any threads whose parent is excluded
        active = [t for t in active if getattr(t, "parent_id", None) not in excluded_channel_ids]
        archived = [t for t in archived if getattr(t, "parent_id", None) not in excluded_channel_ids]

        return active, archived

    async def _delete_from_messageable(
        target: discord.abc.Messageable,
        *,
        target_user_id: int,
        remaining: int,
        bulk_cutoff: dt.datetime,
    ) -> int:
        """
        FULL history scan. Deletes up to `remaining` messages from `target_user_id`.
        Returns deleted count for this channel/thread.
        """
        deleted_total = 0
        to_delete_bulk: List[discord.Message] = []
        to_delete_single: List[discord.Message] = []

        # FULL scan
        async for msg in target.history(limit=None, oldest_first=False):
            if msg.author.id != target_user_id:
                continue
            if msg.pinned:
                continue

            if (len(to_delete_bulk) + len(to_delete_single)) >= remaining:
                break

            created = msg.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=dt.timezone.utc)

            if created < bulk_cutoff:
                to_delete_single.append(msg)
            else:
                to_delete_bulk.append(msg)

        # Bulk delete newer messages (chunks of 100)
        # Note: Threads also support delete_messages in most cases (discord.py routes correctly)
        while to_delete_bulk:
            chunk = to_delete_bulk[:100]
            to_delete_bulk = to_delete_bulk[100:]
            try:
                # Some Messageable targets don’t have delete_messages; fall back to single delete
                if hasattr(target, "delete_messages"):
                    deleted = await target.delete_messages(chunk)  # type: ignore
                    deleted_total += len(deleted)
                else:
                    for m in chunk:
                        await m.delete()
                        deleted_total += 1
                await asyncio.sleep(1.0)
            except Exception:
                # Fall back to single deletes if bulk fails
                for m in chunk:
                    try:
                        await m.delete()
                        deleted_total += 1
                    except Exception:
                        pass
                    await asyncio.sleep(1.2)

        # Delete older messages one-by-one (slow)
        for m in to_delete_single:
            if deleted_total >= remaining:
                break
            try:
                await m.delete()
                deleted_total += 1
            except Exception:
                pass
            await asyncio.sleep(1.2)

        return deleted_total

    @bot.tree.command(
        name="scorchedearth",
        description="persona non grata a user.",
        guild=discord.Object(id=guild_id),
    )
    async def scorchedearth_cmd(
        interaction: discord.Interaction,
        user: discord.Member,
        count: int,
        confirm: str,
    ):
        # Permissions: who
        if not _is_allowed(interaction):
            await interaction.response.send_message("❌ You can't use this command.", ephemeral=True)
            return

        # Permissions: where
        if not _is_admin_channel(interaction):
            await interaction.response.send_message("❌ This command can only be used in the admin channel.", ephemeral=True)
            return

        # Validate
        if count < 1:
            await interaction.response.send_message("❌ Count must be at least 1.", ephemeral=True)
            return

        HARD_CAP = 5000
        if count > HARD_CAP:
            await interaction.response.send_message(f"❌ Count too high. Max is {HARD_CAP}.", ephemeral=True)
            return

        if confirm != "BURN":
            await interaction.response.send_message(
                "Safety check: type the confirm word exactly: **BURN**\n"
                "Example: `/scorchedearth @User 200 BURN`",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("❌ This must be used in a server.", ephemeral=True)
            return

        admin_ch = guild.get_channel(admin_channel_id)
        if not isinstance(admin_ch, discord.TextChannel):
            await interaction.response.send_message("❌ Admin channel is not a text channel (bad ID).", ephemeral=True)
            return

        # Respond quickly (no spam)
        await interaction.response.send_message("🔥 Scorch started. I’ll post one status message here and update it when finished.", ephemeral=True)

        # One status message (we will EDIT this at the end)
        status_msg = await admin_ch.send(
            f"**Scorched Earth started**\n"
            f"User: **{user}**\n"
            f"Deleting: **{count:,}** messages\n"
        )

        now = dt.datetime.now(dt.timezone.utc)
        bulk_cutoff = now - dt.timedelta(days=14)

        remaining = count
        deleted_total = 0

        text_channels = _eligible_text_channels(guild)

        # Gather threads (active + archived)
        active_threads, archived_threads = await _gather_threads(guild, text_channels, admin_ch)

        # Build scan targets (text channels first, then threads)
        scan_targets: List[Tuple[str, discord.abc.Messageable]] = []
        for ch in text_channels:
            # skip excluded here too, just in case
            if ch.id in excluded_channel_ids:
                continue
            scan_targets.append((f"#{ch.name}", ch))

        # Threads: skip any that are excluded by ID directly
        for th in active_threads:
            if th.id in excluded_channel_ids:
                continue
            scan_targets.append((f"🧵 {th.name}", th))

        for th in archived_threads:
            if th.id in excluded_channel_ids:
                continue
            scan_targets.append((f"🧵(archived) {th.name}", th))

        # Optional safety cap to prevent scanning thousands of archived threads by accident
        MAX_TARGETS = 5000
        if len(scan_targets) > MAX_TARGETS:
            scan_targets = scan_targets[:MAX_TARGETS]
            await _send_error(admin_ch, f"Safety cap: too many targets to scan. Limited to first {MAX_TARGETS} channels/threads.")

        # Sweep
        for label, target in scan_targets:
            if remaining <= 0:
                break

            try:
                # Permission sanity check for channels (threads rely on channel perms too)
                if isinstance(target, discord.TextChannel):
                    me = guild.me
                    if me is not None:
                        perms = target.permissions_for(me)
                        if not (perms.view_channel and perms.read_message_history and perms.manage_messages):
                            continue

                deleted_here = await _delete_from_messageable(
                    target,
                    target_user_id=user.id,
                    remaining=remaining,
                    bulk_cutoff=bulk_cutoff,
                )

                if deleted_here:
                    deleted_total += deleted_here
                    remaining -= deleted_here

            except discord.Forbidden:
                await _send_error(admin_ch, f"Missing perms in {label} (can't read/delete).")
                continue
            except Exception as e:
                await _send_error(admin_ch, f"Error in {label}: `{type(e).__name__}`")
                continue

        # Finish (edit the single status message)
        await status_msg.edit(
            content=(
                f"*Scorched Earth finished**\n"
                f"User: **{user}**\n"
                f"Deleted: **{deleted_total:,}** (requested {count:,})\n"
                f"Note: messages older than **14 days** are deleted one-by-one (slow).\n"
                f"Excluded channels/threads: **{len(excluded_channel_ids):,}**"
            )
        )

        await _log(
            guild,
            f"🔥 scorchedearth: {interaction.user} deleted {deleted_total} msgs from {user} (requested {count})",
        )
