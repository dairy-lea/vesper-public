import os
import json
import time
import discord


# ============================================================
# INVITE PERMISSIONS OVERRIDE
# ============================================================
# Anyone can run /invite in this channel (bypasses command_allowed)
INVITE_BYPASS_CHANNEL_ID = 1173391257175859210


def register_invites(
    bot: discord.Client,
    *,
    guild_id: int,
    data_dir: str,
    invite_log_channel_id: int,
    bot_invite_welcome_channel_id: int,
    command_allowed,
    deny,
    get_invite_channel,
):
    INVITES_FILE = f"{data_dir}/invites.json"

    invite_cache: dict[str, int] = {}

    def load_invites():
        if not os.path.isfile(INVITES_FILE):
            return {"invites": {}, "joins": []}
        with open(INVITES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)

    def save_invites(data):
        os.makedirs(os.path.dirname(INVITES_FILE), exist_ok=True)
        with open(INVITES_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

    async def _safe_deny(interaction: discord.Interaction):
        """
        Your existing deny() likely uses interaction.response.send_message().
        If we've already deferred, that will throw InteractionResponded.
        This wrapper avoids that.
        """
        try:
            if not interaction.response.is_done():
                await deny(interaction)
            else:
                await interaction.followup.send("❌ You aren't cool enough to run commands in this channel.", ephemeral=True)
        except Exception:
            try:
                await interaction.followup.send("❌ You aren't cool enough to run commands in this channel.", ephemeral=True)
            except Exception:
                pass

    @bot.listen()
    async def on_ready():
        # Seed invite cache so join tracking works
        g = bot.get_guild(guild_id)
        if not g:
            return
        try:
            invites = await g.invites()
            invite_cache.clear()
            invite_cache.update({i.code: i.uses for i in invites})
        except Exception:
            # If missing permissions, join tracking won't work, but bot still runs
            pass

    @bot.listen()
    async def on_member_join(member: discord.Member):
        if not member.guild or member.guild.id != guild_id:
            return

        # If cache isn't seeded (startup race), try a best-effort seed now
        try:
            global_invites = await member.guild.invites()
        except Exception:
            return

        # Find which invite increased
        used_code = None
        for inv in global_invites:
            if inv.uses > invite_cache.get(inv.code, 0):
                used_code = inv.code
                break

        # Refresh cache regardless
        invite_cache.clear()
        invite_cache.update({i.code: i.uses for i in global_invites})

        if not used_code:
            return

        data = load_invites()

        # Only record joins for invites created by /invite
        if used_code in data.get("invites", {}):
            entry = data["invites"][used_code]
            entry["uses"] = int(entry.get("uses", 0)) + 1

            data.setdefault("joins", []).append(
                {
                    "invite": used_code,
                    "joined_user_id": str(member.id),
                    "joined_user_name": member.display_name,
                    "timestamp": int(time.time()),
                }
            )

            save_invites(data)

            channel = member.guild.get_channel(bot_invite_welcome_channel_id)
            if channel:
                await channel.send(
                    f"hi {member.mention}, welcome in!! make sure to check out "
                    f"<#1170278101624823838> & grab your <#1297747229716774953> 💘 "
                    f"come say hi in <#1173443572809355267> 💕"
                )

    @bot.tree.command(
        name="invite",
        description="Invite your homie to GP",
        guild=discord.Object(id=guild_id),
    )
    async def invite_cmd(interaction: discord.Interaction):
        # ✅ Always ACK fast to avoid "Interaction Failed"
        try:
            await interaction.response.defer(ephemeral=True)
        except Exception:
            # If already responded somehow, ignore
            pass

        try:
            # ✅ Allow anyone in the bypass channel; otherwise use normal permission rules
            if interaction.channel_id != INVITE_BYPASS_CHANNEL_ID:
                if not command_allowed(interaction, "invite"):
                    await _safe_deny(interaction)
                    return

            if not interaction.guild:
                await interaction.followup.send("❌ This command must be used in the server.", ephemeral=True)
                return

            channel = get_invite_channel(interaction.guild)
            if not channel:
                await interaction.followup.send(
                    "❌ I couldn't find a channel where I can create an invite.",
                    ephemeral=True,
                )
                return

            # Create a 1-use invite
            try:
                invite = await channel.create_invite(max_uses=1, unique=True)
            except discord.Forbidden:
                await interaction.followup.send(
                    "❌ I don't have permission to create invites in that channel.\n"
                    "Give me **Create Invite** permission (or pick a different invite channel).",
                    ephemeral=True,
                )
                return
            except Exception as e:
                await interaction.followup.send(f"❌ Failed to create invite: {type(e).__name__}: {e}", ephemeral=True)
                return

            # Persist for join tracking
            data = load_invites()
            data.setdefault("invites", {})
            data["invites"][invite.code] = {
                "creator_id": str(interaction.user.id),
                "creator_name": interaction.user.display_name,
                "url": invite.url,
                "uses": 0,
                "created_at": int(time.time()),
            }
            save_invites(data)

            # Reply to the user
            await interaction.followup.send(invite.url, ephemeral=True)

            # Log
            log = interaction.guild.get_channel(invite_log_channel_id)
            if log:
                try:
                    await log.send(f"🧾 Invite by **{interaction.user.display_name}**\n{invite.url}")
                except Exception:
                    pass

        except Exception as e:
            # Last-resort: never leave the interaction hanging
            try:
                await interaction.followup.send(f"❌ /invite crashed: {type(e).__name__}: {str(e)[:300]}", ephemeral=True)
            except Exception:
                pass