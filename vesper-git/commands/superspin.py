import discord
import random
import time

from commands.paradise_points import load_data, save_data, get_user

SUPERSPIN_COOLDOWN = 86400
global_last_used = 0


def register_superspin(bot, guild_id):

    async def superspin(interaction: discord.Interaction):
        global global_last_used

        now = time.time()

        # GLOBAL COOLDOWN
        if now - global_last_used < SUPERSPIN_COOLDOWN:
            remaining = int(SUPERSPIN_COOLDOWN - (now - global_last_used))
            await interaction.response.send_message(
                f"Superspin already used. Try again in {remaining//3600}h {(remaining%3600)//60}m",
                ephemeral=True
            )
            return

        data = load_data()
        user = get_user(data, interaction.user.id)

        # COST
        if user["points"] < 1000:
            await interaction.response.send_message(
                "You need 1000 points.",
                ephemeral=True
            )
            return

        user["points"] -= 1000
        save_data(data)

        global_last_used = now

        await interaction.response.send_message("Superspin...")

        roll = random.random()

        # -------------------------
        # 10% → 500 + extra spin
        # -------------------------
        if roll < 0.10:
            user["points"] += 500
            save_data(data)

            await interaction.edit_original_response(
                content="Won 500 points and an extra spin"
            )
            return

        # -------------------------
        # 50% → 500–1500 points
        # -------------------------
        elif roll < 0.60:
            amount = random.randint(500, 1500)
            user["points"] += amount
            save_data(data)

            await interaction.edit_original_response(
                content=f"Won {amount} points"
            )
            return

        # -------------------------
        # 39% → special rewards
        # -------------------------
        elif roll < 0.99:
            reward = random.choice([
                "reset sonic",
                "reset gamba",
                "mute user",
                "embarrassing role"
            ])

            await interaction.edit_original_response(
                content=f"You won: {reward}"
            )
            return

        # -------------------------
        # 1% → jackpot
        # -------------------------
        else:
            user["points"] += 15000
            save_data(data)

            await interaction.followup.send(
                f"{interaction.user.display_name} hit the superspin jackpot: 15000 points"
            )

    # =========================
    # REGISTER COMMAND (FIX)
    # =========================
    bot.tree.add_command(
        discord.app_commands.Command(
            name="superspin",
            description="Daily global spin",
            callback=superspin,
        ),
        guild=discord.Object(id=guild_id),
    )