import os
import time
import discord


def _owner_user_id() -> int:
    return int(os.getenv("OWNER_USER_ID", "0") or "0")


def _supersonic_supporter_ids() -> set[int]:
    raw = os.getenv("SUPERSONIC_SUPPORTER_IDS", "")
    return {int(x.strip()) for x in raw.split(",") if x.strip().isdigit()}


def register_sonic(
    bot: discord.Client,
    *,
    guild_id: int,
    media_dir: str,
    command_allowed,
    deny,
    is_approved_user,
    load_cooldowns,
    save_cooldowns,
    get_random_media,
):
    # ------------------------------------------------------------------
    # /sonic
    # ------------------------------------------------------------------
    @bot.tree.command(name="sonic", description="back by demand", guild=discord.Object(id=guild_id))
    async def sonic_cmd(interaction: discord.Interaction):
        if not command_allowed(interaction, "sonic"):
            await deny(interaction)
            return

        now = int(time.time())
        data = load_cooldowns()
        uid = str(interaction.user.id)
        user_data = data.get(uid, {})

        # --- Supersonic credit system ---
        credits = int(user_data.get("supersonic_uses", 0) or 0)
        if credits > 0:
            user_data["supersonic_uses"] = credits - 1
            user_data["sonic"] = now

            data[uid] = user_data
            save_cooldowns(data)

            await interaction.response.defer()
            path = get_random_media(f"{media_dir}/sonic", "media:sonic")
            if not path:
                await interaction.followup.send("❌ No images found.", ephemeral=True)
                return
            await interaction.followup.send(file=discord.File(path))
            return

        # Normal 6h cooldown
        cooldown = 6 * 3600
        last = int(user_data.get("sonic", 0) or 0)
        remaining = cooldown - (now - last)

        if remaining > 0:
            h, rem = divmod(remaining, 3600)
            m = rem // 60
            await interaction.response.send_message(
                f"🕒 You can use **/sonic** again in **{h}h {m}m**",
                ephemeral=True,
            )
            data[uid] = user_data
            save_cooldowns(data)
            return

        user_data["sonic"] = now
        data[uid] = user_data
        save_cooldowns(data)

        await interaction.response.defer()
        path = get_random_media(f"{media_dir}/sonic", "media:sonic")
        if not path:
            await interaction.followup.send("❌ No images found.", ephemeral=True)
            return

        await interaction.followup.send(file=discord.File(path))

    # ------------------------------------------------------------------
    # /supersonic
    # ------------------------------------------------------------------
    @bot.tree.command(
        name="supersonic",
        description="Grant a user 10 /sonic uses",
        guild=discord.Object(id=guild_id),
    )
    async def supersonic_cmd(interaction: discord.Interaction, user: discord.Member):
        supporter_ids = _supersonic_supporter_ids()
        if not (is_approved_user(interaction) or interaction.user.id in supporter_ids):
            await deny(interaction)
            return

        now = int(time.time())
        admin_uid = str(interaction.user.id)
        target_uid = str(user.id)

        data = load_cooldowns()

        is_super_admin = interaction.user.id == _owner_user_id()

        # --- Admin cooldown (12h) unless super admin ---
        if not is_super_admin:
            admin_data = data.get(admin_uid, {})
            last_grant = int(admin_data.get("supersonic_grant", 0) or 0)
            admin_cooldown = 12 * 3600

            remaining = admin_cooldown - (now - last_grant)
            if remaining > 0:
                h, rem = divmod(remaining, 3600)
                m = rem // 60
                await interaction.response.send_message(
                    f"🕒 You can grant **/supersonic** again in **{h}h {m}m**.",
                    ephemeral=True,
                )
                return

            admin_data["supersonic_grant"] = now
            data[admin_uid] = admin_data

        user_data = data.get(target_uid, {})

        existing = int(user_data.get("supersonic_uses", 0) or 0)
        if existing > 0:
            await interaction.response.send_message(
                f"⚡ **{user.display_name}** already has **{existing}** supersonic uses remaining.",
                ephemeral=True,
            )
            return

        user_data["supersonic_uses"] = 10
        data[target_uid] = user_data

        save_cooldowns(data)

        # 🔥 Public message
        await interaction.response.send_message(
            f"⚡ **SUPERSONIC GRANTED** ⚡\n"
            f"{interaction.user.mention} has blessed {user.mention} with **10 free sonic uses**"
        )
