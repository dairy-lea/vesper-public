import discord
import time

from commands.paradise_points import load_data

RELAPSE_THRESHOLD = 12 * 3600
VESPER_ANNOUNCE_CHANNEL_ID = 1173266285946228826


def format_time(seconds):
    seconds = int(seconds)

    days = seconds // 86400
    hours = (seconds % 86400) // 3600
    minutes = (seconds % 3600) // 60

    parts = []

    if days > 0:
        parts.append(f"{days}d")
    if hours > 0 or days > 0:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")

    return " ".join(parts)


async def handle_relapse(bot, interaction: discord.Interaction, user_data):
    last_spin = user_data.get("last_spin")

    if last_spin is None:
        return

    try:
        last_spin = float(last_spin)
    except (ValueError, TypeError):
        return

    diff = time.time() - last_spin

    if diff >= RELAPSE_THRESHOLD:
        channel = bot.get_channel(VESPER_ANNOUNCE_CHANNEL_ID)
        if channel:
            await channel.send(
                f"{interaction.user.mention} has relapsed after {format_time(diff)} of sobriety."
            )


def register_sobriety(bot, guild_id):

    @bot.tree.command(
        name="streaks",
        description="Top users by time since last roulette spin",
        guild=discord.Object(id=guild_id)
    )
    async def streaks(interaction: discord.Interaction):

        # ✅ Instant response (prevents timeout)
        await interaction.response.send_message("Calculating streaks...")

        try:
            data = load_data()
            users = data.get("users", {})

            leaderboard = []

            for user_id, user_data in users.items():
                if not isinstance(user_data, dict):
                    continue

                last_spin = user_data.get("last_spin")
                if last_spin is None:
                    continue

                try:
                    last_spin = float(last_spin)
                except (ValueError, TypeError):
                    continue

                diff = time.time() - last_spin
                leaderboard.append((user_id, diff))

            leaderboard.sort(key=lambda x: x[1], reverse=True)

            if not leaderboard:
                content = "No users with spin data found."
            else:
                lines = []

                for i, (user_id, diff) in enumerate(leaderboard[:10]):

                    # ✅ Get username safely (NO mention)
                    user = bot.get_user(int(user_id))
                    if user:
                        name = getattr(user, "display_name", user.name)
                    else:
                        name = f"User {user_id}"

                    time_str = format_time(diff)

                    lines.append(
                        f"{i + 1}. {name} — {time_str} since last spin"
                    )

                content = "**Longest Without Spinning**\n\n" + "\n".join(lines)

            await interaction.edit_original_response(
                content=content,
                allowed_mentions=discord.AllowedMentions.none()
            )

        except Exception as e:
            await interaction.edit_original_response(
                content=f"Error: {e}",
                allowed_mentions=discord.AllowedMentions.none()
            )