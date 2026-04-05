import os
import discord
import random
import asyncio
import time
from datetime import timedelta


def register_gamba(bot, guild_id):

    TARGET_VOICE_CHANNEL_ID = 1173266285946228826
    COOLDOWN_SECONDS = 1956
    SPARE_CHANCE = 0.05
    OWNER_USER_ID = int(os.getenv("OWNER_USER_ID", "0") or "0")

    last_used = 0
    original_names = {}

    if not hasattr(bot, "silenced_users"):
        bot.silenced_users = set()

    silenced_users = bot.silenced_users

    def get_remaining_cooldown():
        nonlocal last_used
        now = time.time()
        remaining = COOLDOWN_SECONDS - (now - last_used)
        return max(0, int(remaining))

    def format_time(seconds):
        minutes = seconds // 60
        secs = seconds % 60
        return f"{minutes}m {secs}s"

    async def restore_nickname(member: discord.Member, delay: int):
        await asyncio.sleep(delay)

        original = original_names.get(member.id)

        if member.id not in original_names:
            return

        try:
            await member.edit(nick=original)
        except Exception:
            pass

        original_names.pop(member.id, None)

    async def remove_silence(user_id, delay):
        await asyncio.sleep(delay)
        silenced_users.discard(user_id)

    # =========================
    # RESET HOOK (FIXED)
    # =========================
    def reset_gamba_cooldown():
        nonlocal last_used
        last_used = 0

    if not hasattr(bot, "paradise_reset_callbacks"):
        bot.paradise_reset_callbacks = {}

    bot.paradise_reset_callbacks["reset_gamba"] = reset_gamba_cooldown

    # =========================
    # JOIN VIEW
    # =========================
    class GambaJoinView(discord.ui.View):
        def __init__(self, starter: discord.Member, timeout=60):
            super().__init__(timeout=timeout)
            self.players = set([starter.id])
            self.starter = starter

        @discord.ui.button(label="Join Gamba", style=discord.ButtonStyle.primary)
        async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
            user = interaction.user

            if user.id in self.players:
                await interaction.response.send_message("You are already in.", ephemeral=True)
                return

            if not user.voice or user.voice.channel != self.starter.voice.channel:
                await interaction.response.send_message(
                    "You must be in the same voice channel to join.", ephemeral=True
                )
                return

            self.players.add(user.id)

            try:
                await interaction.message.edit(
                    content=f"Gamba starting... Players: {len(self.players)}",
                    view=self
                )
            except:
                pass

            await interaction.response.send_message("You have joined the gamba.", ephemeral=True)

    # =========================
    # MAIN COMMAND
    # =========================
    async def gamba(interaction: discord.Interaction):
        nonlocal last_used

        guild = interaction.guild

        if not guild:
            await interaction.response.send_message("This command only works in a server.", ephemeral=True)
            return

        real_remaining = get_remaining_cooldown()

        if real_remaining > 0:
            if interaction.user.id == OWNER_USER_ID:
                await interaction.response.send_message(
                    f"(Real) cooldown remaining: {format_time(real_remaining)}",
                    ephemeral=True
                )
                return

            fake_remaining = random.randint(60, COOLDOWN_SECONDS)

            await interaction.response.send_message(
                f"The wheel is recharging...\nTry again in {format_time(fake_remaining)}"
            )
            return

        voice_channel = guild.get_channel(TARGET_VOICE_CHANNEL_ID)

        if not voice_channel or not isinstance(voice_channel, discord.VoiceChannel):
            await interaction.response.send_message("Voice channel not found.", ephemeral=True)
            return

        if not interaction.user.voice or interaction.user.voice.channel != voice_channel:
            await interaction.response.send_message(
                "You must be in the target voice channel.", ephemeral=True
            )
            return

        view = GambaJoinView(interaction.user, timeout=60)

        await interaction.response.send_message(
            f"{interaction.user.display_name} has started a gamba.\n\n"
            f"Click the button to join. Rolling in 60 seconds.\nPlayers: 1",
            view=view
        )

        await asyncio.sleep(60)
        view.stop()

        members = []
        for user_id in view.players:
            member = guild.get_member(user_id)
            if member and not member.bot:
                members.append(member)

        if not members:
            await interaction.followup.send("No participants.")
            return

        last_used = time.time()

        msg = await interaction.original_response()

        await msg.edit(content=f"{interaction.user.display_name} has rolled the gamba...\n\nSpinning...")

        delay = 0.1
        for _ in range(15):
            current = random.choice(members)
            await msg.edit(
                content=f"{interaction.user.display_name} has rolled the gamba...\n\n{current.display_name}"
            )
            await asyncio.sleep(delay)
            delay += 0.03

        await asyncio.sleep(1.5)

        if random.random() < SPARE_CHANCE:
            await msg.edit(
                content=f"{interaction.user.display_name} has rolled the gamba...\n\nThe wheel shows mercy."
            )
            return

        victim = random.choice(members)

        await msg.edit(
            content=f"{interaction.user.display_name} has rolled the gamba...\n\nThe wheel chooses {victim.display_name}"
        )

        roll = random.random()
        results = []

        original_names[victim.id] = victim.nick

        if roll < 0.25:
            await interaction.followup.send(f"No punishment for {victim.display_name}. Now thank me.")
            silenced_users.add(victim.id)
            bot.loop.create_task(remove_silence(victim.id, 300))
            return

        elif roll < 0.55:
            try:
                await victim.timeout(timedelta(minutes=5))
                results.append("timed out")
            except:
                results.append("timeout failed")

        elif roll < 0.8:
            try:
                await victim.edit(mute=True)
                results.append("server muted")

                async def unmute():
                    await asyncio.sleep(300)
                    try:
                        await victim.edit(mute=False)
                    except:
                        pass

                bot.loop.create_task(unmute())
            except:
                results.append("mute failed")

        else:
            try:
                await victim.edit(deafen=True)
                results.append("server deafened")

                async def undeafen():
                    await asyncio.sleep(300)
                    try:
                        await victim.edit(deafen=False)
                    except:
                        pass

                bot.loop.create_task(undeafen())
            except:
                results.append("deafen failed")

        try:
            await victim.edit(nick=f"{interaction.user.display_name}'s bitch")
            results.append("renamed")
            bot.loop.create_task(restore_nickname(victim, 300))
        except:
            results.append("rename failed")

        await interaction.followup.send(f"Punishment result: {' + '.join(results)}")

    async def gamba_reset(interaction: discord.Interaction):
        nonlocal last_used

        if interaction.user.id != OWNER_USER_ID:
            await interaction.response.send_message("You cannot do that.", ephemeral=True)
            return

        last_used = 0

        await interaction.response.send_message(
            f"{interaction.user.display_name} reset the gamba cooldown."
        )

    bot.tree.add_command(
        discord.app_commands.Command(name="gamba", description="Spin the wheel", callback=gamba),
        guild=discord.Object(id=guild_id),
    )

    bot.tree.add_command(
        discord.app_commands.Command(name="gambareset", description="Reset the gamba cooldown", callback=gamba_reset),
        guild=discord.Object(id=guild_id),
    )