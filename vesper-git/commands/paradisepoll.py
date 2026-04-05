import discord
import time
import asyncio

from commands.paradise_points import load_data, save_data, get_user


# =========================
# TEXT BUILDER
# =========================

def build_poll_text(poll):
    lines = [poll["question"], ""]

    for option, bets in poll["options"].items():
        total = sum(bets.values())
        lines.append(f"{option} — {total}")

    lines.append("")
    lines.append(f"Total Pool: {poll['total_pool']}")

    remaining = int(poll["ends_at"] - time.time())
    if remaining > 0:
        lines.append(f"Time remaining: {remaining//60}m {remaining%60}s")

    return "\n".join(lines)


# =========================
# AUTO CLOSE (REFUND)
# =========================

async def auto_close_poll(bot, poll_id):
    while True:
        data = load_data()
        poll = data["polls"].get(poll_id)

        if not poll or not poll["active"]:
            return

        if time.time() >= poll["ends_at"]:
            refunded_total = 0

            for option in poll["options"]:
                for uid, amount in poll["options"][option].items():
                    user = get_user(data, int(uid))
                    user["points"] += amount
                    refunded_total += amount

            poll["active"] = False
            save_data(data)
            return

        await asyncio.sleep(5)


# =========================
# CREATE MODAL
# =========================

class PollCreateModal(discord.ui.Modal, title="Create Poll"):
    question = discord.ui.TextInput(label="Poll question", max_length=200)
    option1 = discord.ui.TextInput(label="Option 1", max_length=50)
    option2 = discord.ui.TextInput(label="Option 2", max_length=50)
    duration = discord.ui.TextInput(label="Duration (minutes)")

    async def on_submit(self, interaction: discord.Interaction):
        data = load_data()
        user = get_user(data, interaction.user.id)

        if user["points"] < 50:
            await interaction.response.send_message("Need 50 points.", ephemeral=True)
            return

        try:
            duration_minutes = int(self.duration.value)
        except:
            await interaction.response.send_message("Invalid duration.", ephemeral=True)
            return

        if duration_minutes < 1 or duration_minutes > 60:
            await interaction.response.send_message("Duration must be 1–60 minutes.", ephemeral=True)
            return

        user["points"] -= 50

        poll_id = str(int(time.time()))
        end_time = time.time() + (duration_minutes * 60)

        data.setdefault("polls", {})[poll_id] = {
            "creator": interaction.user.id,
            "question": str(self.question),
            "options": {
                str(self.option1): {},
                str(self.option2): {}
            },
            "total_pool": 0,
            "active": True,
            "ends_at": end_time
        }

        save_data(data)

        await interaction.response.send_message(
            f"{interaction.user.display_name} started a poll\n\n" +
            build_poll_text(data["polls"][poll_id]),
            view=PollView(poll_id)
        )

        interaction.client.loop.create_task(auto_close_poll(interaction.client, poll_id))


# =========================
# BET MODAL
# =========================

class PollBetModal(discord.ui.Modal):
    amount = discord.ui.TextInput(label="Points to bet")

    def __init__(self, poll_id, option):
        super().__init__(title=f"Bet on {option}")
        self.poll_id = poll_id
        self.option = option

    async def on_submit(self, interaction: discord.Interaction):
        try:
            amount = int(self.amount.value)
        except:
            await interaction.response.send_message("Invalid amount.", ephemeral=True)
            return

        if amount <= 0:
            await interaction.response.send_message("Must be positive.", ephemeral=True)
            return

        data = load_data()
        user = get_user(data, interaction.user.id)
        poll = data["polls"][self.poll_id]

        if not poll["active"]:
            await interaction.response.send_message("Poll closed.", ephemeral=True)
            return

        for opt in poll["options"]:
            if str(interaction.user.id) in poll["options"][opt]:
                await interaction.response.send_message("You already bet.", ephemeral=True)
                return

        if user["points"] < amount:
            await interaction.response.send_message("Not enough points.", ephemeral=True)
            return

        user["points"] -= amount
        poll["options"][self.option][str(interaction.user.id)] = amount
        poll["total_pool"] += amount

        save_data(data)

        await interaction.response.edit_message(
            content=build_poll_text(poll),
            view=PollView(self.poll_id)
        )


# =========================
# BUTTONS
# =========================

class PollButton(discord.ui.Button):
    def __init__(self, poll_id, option):
        super().__init__(label=option, style=discord.ButtonStyle.primary)
        self.poll_id = poll_id
        self.option = option

    async def callback(self, interaction: discord.Interaction):
        data = load_data()
        poll = data["polls"][self.poll_id]

        if not poll["active"]:
            await interaction.response.send_message("Poll closed.", ephemeral=True)
            return

        await interaction.response.send_modal(PollBetModal(self.poll_id, self.option))


class ClosePollButton(discord.ui.Button):
    def __init__(self, poll_id):
        super().__init__(label="Close Poll", style=discord.ButtonStyle.danger)
        self.poll_id = poll_id

    async def callback(self, interaction: discord.Interaction):
        data = load_data()
        poll = data["polls"][self.poll_id]

        if interaction.user.id != poll["creator"]:
            await interaction.response.send_message("Not your poll.", ephemeral=True)
            return

        poll["active"] = False
        save_data(data)

        await interaction.response.edit_message(
            content="Select winning option:",
            view=WinnerSelectView(self.poll_id)
        )


class AdminClosePollButton(discord.ui.Button):
    def __init__(self, poll_id):
        super().__init__(label="Admin Close (Refund)", style=discord.ButtonStyle.secondary)
        self.poll_id = poll_id

    async def callback(self, interaction: discord.Interaction):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("Admin only.", ephemeral=True)
            return

        data = load_data()
        poll = data["polls"].get(self.poll_id)

        if not poll or not poll["active"]:
            await interaction.response.send_message("Poll already closed.", ephemeral=True)
            return

        refunded_total = 0

        for option in poll["options"]:
            for uid, amount in poll["options"][option].items():
                user = get_user(data, int(uid))
                user["points"] += amount
                refunded_total += amount

        poll["active"] = False
        save_data(data)

        await interaction.response.edit_message(
            content=(
                f"Poll closed by admin\n\n"
                f"{poll['question']}\n\n"
                f"All points refunded\n"
                f"Total refunded: {refunded_total}"
            ),
            view=None
        )


# =========================
# WINNER
# =========================

class WinnerButton(discord.ui.Button):
    def __init__(self, poll_id, option):
        super().__init__(label=option, style=discord.ButtonStyle.success)
        self.poll_id = poll_id
        self.option = option

    async def callback(self, interaction: discord.Interaction):
        data = load_data()
        poll = data["polls"][self.poll_id]

        winners = poll["options"][self.option]
        total_pool = poll["total_pool"]

        if not winners:
            await interaction.response.send_message("No winners.", ephemeral=True)
            return

        split = total_pool // len(winners)

        winner_names = []

        for uid in winners:
            user = get_user(data, int(uid))
            user["points"] += split

            member = interaction.guild.get_member(int(uid))
            if member:
                winner_names.append(member.display_name)

        save_data(data)

        await interaction.response.edit_message(
            content=(
                f"Poll result: {poll['question']}\n\n"
                f"Winner: {self.option}\n"
                f"Total Pool: {total_pool}\n"
                f"Winners: {len(winners)}\n"
                f"Payout per winner: {split}\n\n"
                f"{', '.join(winner_names)}"
            ),
            view=None
        )


class WinnerSelectView(discord.ui.View):
    def __init__(self, poll_id):
        super().__init__()
        self.poll_id = poll_id

        data = load_data()
        poll = data["polls"][poll_id]

        for option in poll["options"]:
            self.add_item(WinnerButton(poll_id, option))


# =========================
# VIEW
# =========================

class PollView(discord.ui.View):
    def __init__(self, poll_id):
        super().__init__(timeout=None)
        self.poll_id = poll_id

        data = load_data()
        poll = data["polls"][poll_id]

        for option in poll["options"]:
            self.add_item(PollButton(poll_id, option))

        self.add_item(ClosePollButton(poll_id))
        self.add_item(AdminClosePollButton(poll_id))


# =========================
# REGISTER
# =========================

def register_paradisepoll(bot, guild_id):

    @bot.tree.command(
        name="paradisepoll",
        description="twitch style gamba poll",
        guild=discord.Object(id=guild_id)
    )
    async def paradisepoll(interaction: discord.Interaction):
        await interaction.response.send_modal(PollCreateModal())