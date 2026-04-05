import discord
import random
import asyncio
import time
import os

from commands.paradise_points import load_data, save_data, get_user

BASE_JACKPOT = 2500
HAPPY_HOUR_DURATION = 3600
HAPPY_HOUR_MIN_INTERVAL = 86400
HAPPY_HOUR_CHECK_INTERVAL = 300
HAPPY_HOUR_TRIGGER_CHANCE = 0.10
HAPPY_HOUR_CHANNEL_ID = 1173266285946228826
RELAPSE_THRESHOLD = 21600  # 6 hours


class DoubleOrNothingView(discord.ui.View):
    def __init__(self, user_id: int, winnings: int):
        super().__init__(timeout=30)
        self.user_id = user_id
        self.winnings = winnings

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Not your gamble.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Double", style=discord.ButtonStyle.danger)
    async def double(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        user_data = get_user(data, interaction.user.id)

        user_data["points"] -= self.winnings

        if random.random() < 0.5:
            new_amount = self.winnings * 2
            user_data["points"] += new_amount
            result = f"DOUBLE. You now have {new_amount} points."
        else:
            result = "You lost it all."

        save_data(data)
        await interaction.response.edit_message(content=result, view=None)

    @discord.ui.button(label="Bank", style=discord.ButtonStyle.success)
    async def bank(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="You kept your winnings.", view=None)

    @discord.ui.button(label="Auto Double: OFF", style=discord.ButtonStyle.secondary)
    async def auto(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        auto_data = data.setdefault("auto_double", {})

        current = auto_data.get(str(interaction.user.id), False)
        new_state = not current

        auto_data[str(interaction.user.id)] = new_state
        save_data(data)

        button.label = f"Auto Double: {'ON' if new_state else 'OFF'}"
        await interaction.response.edit_message(view=self)


class ShareImageView(discord.ui.View):
    def __init__(self, user_id: int, img_path: str):
        super().__init__(timeout=120)
        self.user_id = user_id
        self.img_path = img_path

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Not your image.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Share with the class", style=discord.ButtonStyle.primary)
    async def share(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(view=None)
        if interaction.channel:
            await interaction.channel.send(
                content=f"{interaction.user.display_name} shared their winnings with the class",
                file=discord.File(self.img_path)
            )


def register_russianroulette(bot, guild_id):

    COOLDOWN_SECONDS = 60
    ROULETTE_IMAGE_FOLDER = "/app/media/roulette"

    user_cooldowns = {}

    def get_remaining_cooldown(user_id):
        now = time.time()
        last = user_cooldowns.get(user_id, 0)
        return max(0, int(COOLDOWN_SECONDS - (now - last)))

    def format_time(seconds):
        return f"{seconds//60}m {seconds%60}s"

    def get_random_image():
        if not os.path.isdir(ROULETTE_IMAGE_FOLDER):
            return None

        files = [
            os.path.join(ROULETTE_IMAGE_FOLDER, f)
            for f in os.listdir(ROULETTE_IMAGE_FOLDER)
            if f.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp"))
        ]

        return random.choice(files) if files else None

    def get_fake_option():
        roll = random.random()

        if roll < 0.6:
            return f"{random.randint(10, 99)} points"
        elif roll < 0.85:
            return "Iris Image"
        elif roll < 0.98:
            return "Mute"
        else:
            return "5000 points"

    def get_jackpot(data):
        spins = data.get("roulette_spins", 578)
        return BASE_JACKPOT + (spins * 10)

    def increment_spins(data):
        data["roulette_spins"] = data.get("roulette_spins", 578) + 1

    def reset_jackpot(data):
        data["roulette_spins"] = 0

    def happy_hour_active(data):
        return time.time() < data.get("happy_hour_until", 0)

    async def find_announcement_channel(guild: discord.Guild):
        if guild.system_channel and guild.system_channel.permissions_for(guild.me).send_messages:
            return guild.system_channel

        for channel in guild.text_channels:
            if channel.permissions_for(guild.me).send_messages:
                return channel

        return None

    async def happy_hour_loop():
        await bot.wait_until_ready()

        while not bot.is_closed():
            try:
                await asyncio.sleep(HAPPY_HOUR_CHECK_INTERVAL)

                guild = bot.get_guild(guild_id)
                if not guild:
                    continue

                data = load_data()
                now = time.time()

                if now < data.get("happy_hour_until", 0):
                    continue

                if now - data.get("happy_hour_last_started", 0) < HAPPY_HOUR_MIN_INTERVAL:
                    continue

                vc_users = sum(len([m for m in vc.members if not m.bot]) for vc in guild.voice_channels)

                if vc_users < 3:
                    continue

                if random.random() >= HAPPY_HOUR_TRIGGER_CHANCE:
                    continue

                data["happy_hour_until"] = now + HAPPY_HOUR_DURATION
                data["happy_hour_last_started"] = now
                save_data(data)

                channel = guild.get_channel(HAPPY_HOUR_CHANNEL_ID)

                if channel and channel.permissions_for(guild.me).send_messages:
                    await channel.send(
                        "HAPPY HOUR has begun\nAll gambling winnings are doubled for 1 hour"
                    )

            except Exception:
                pass

    async def russianroulette(interaction: discord.Interaction):

        if not interaction.guild:
            await interaction.response.send_message("Server only command.", ephemeral=True)
            return

        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("You need to be in a voice channel to play.", ephemeral=True)
            return

        remaining = get_remaining_cooldown(interaction.user.id)

        if remaining > 0:
            await interaction.response.send_message(
                f"The gun jams. Try again in {format_time(remaining)}",
                ephemeral=True
            )
            return

        user_cooldowns[interaction.user.id] = time.time()

        data = load_data()
        user_data = get_user(data, interaction.user.id)

        if user_data["points"] < 10:
            await interaction.response.send_message("You need 10 points.", ephemeral=True)
            return

        user_data["points"] -= 10
        increment_spins(data)

        # SOBRIETY TRACKING
        now = time.time()
        user_data.setdefault("spins", 0)
        user_data.setdefault("last_spin", None)

        user_data["spins"] += 1

        last_spin = user_data["last_spin"]
        if last_spin:
            diff = now - last_spin
            if diff >= RELAPSE_THRESHOLD:
                h = int(diff // 3600)
                m = int((diff % 3600) // 60)
                if interaction.channel:
                    msg = f"{interaction.user.display_name} relapsed after {h}h {m}m"
                    if diff >= 86400:
                        img_path = "/app/media/good_morning_gambler.png"
                        await interaction.channel.send(
                            content=msg,
                            file=discord.File(img_path)
                        )
                    else:
                        await interaction.channel.send(msg)

        user_data["last_spin"] = now
        save_data(data)

        await interaction.response.send_message("Spinning...", ephemeral=True)

        for d in [0.2, 0.3, 0.4, 0.5, 0.7, 1.0]:
            await asyncio.sleep(d)
            await interaction.edit_original_response(content=get_fake_option())

        roll = random.random()
        jackpot = get_jackpot(data)
        is_happy_hour = happy_hour_active(data)

        if roll < 0.0002:
            if is_happy_hour:
                jackpot *= 2

            user_data["points"] += jackpot
            reset_jackpot(data)
            save_data(data)

            await interaction.followup.send(
                f"{interaction.user.display_name} hit the jackpot: {jackpot}"
            )

            await interaction.followup.send(
                "Jackpot! What now?",
                view=DoubleOrNothingView(interaction.user.id, jackpot),
                ephemeral=True
            )
            return

        elif roll < 0.4:
            winnings = random.randint(10, 99)

            if is_happy_hour:
                winnings *= 2

            auto_enabled = data.get("auto_double", {}).get(str(interaction.user.id), False)

            if auto_enabled:
                if random.random() < 0.5:
                    winnings *= 2
                    user_data["points"] += winnings
                    msg = f"AUTO DOUBLE SUCCESS: {winnings}"
                else:
                    msg = "AUTO DOUBLE FAILED. You lost it."

                save_data(data)
                await interaction.edit_original_response(content=msg)
                return

            user_data["points"] += winnings
            save_data(data)

            await interaction.edit_original_response(content=f"You win {winnings}")

            await interaction.followup.send(
                "Choose your fate:",
                view=DoubleOrNothingView(interaction.user.id, winnings),
                ephemeral=True
            )
            return

        elif roll < 0.9:
            img = get_random_image()
            await interaction.edit_original_response(content="Iris Image")

            if img:
                await interaction.followup.send(
                    file=discord.File(img),
                    view=ShareImageView(interaction.user.id, img),
                    ephemeral=True
                )
            return

        else:
            try:
                await interaction.user.edit(mute=True)

                async def unmute():
                    await asyncio.sleep(60)
                    try:
                        await interaction.user.edit(mute=False)
                    except Exception:
                        pass

                asyncio.create_task(unmute())
                msg = "muted (1 min)"
            except Exception:
                msg = "mute failed"

            await interaction.edit_original_response(content=f"Punished: {msg}")

    # ✅ Jackpot command
    @bot.tree.command(
        name="jackpot",
        description="View the current roulette jackpot",
        guild=discord.Object(id=guild_id)
    )
    async def jackpot_command(interaction: discord.Interaction):
        data = load_data()
        jackpot = get_jackpot(data)

        now = time.time()
        happy_until = data.get("happy_hour_until", 0)
        is_happy = now < happy_until

        message = f"Current jackpot: {jackpot}"

        if is_happy:
            remaining = int(happy_until - now)
            mins = remaining // 60
            message += f"\nHappy hour active ({mins}m remaining, rewards doubled)"

        await interaction.response.send_message(message)

    # SAFE LOOP START
    if not hasattr(bot, "_russianroulette_happy_hour_started"):
        bot._russianroulette_happy_hour_started = True

        async def start_loop():
            asyncio.create_task(happy_hour_loop())

        bot.add_listener(start_loop, "on_ready")

    bot.tree.add_command(
        discord.app_commands.Command(
            name="russianroulette",
            description="Pull the trigger",
            callback=russianroulette,
        ),
        guild=discord.Object(id=guild_id),
    )