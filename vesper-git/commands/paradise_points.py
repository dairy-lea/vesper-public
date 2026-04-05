import os
import discord
import time
import json
import random
import asyncio
from pathlib import Path

DATA_FILE = Path("data/paradise_points.json")

# ========================
# CONFIG
# ========================

OWNER_USER_ID = int(os.getenv("OWNER_USER_ID", "0") or "0")
SLEEPYTIME_VC_ID = 1176066073582391306
EMBARRASSING_ROLE_ID = 1485036363622645830

STEAL_COST = 1000
MIN_STEAL_TARGET = 5000
STEAL_COOLDOWN = 86400
HIDING_DURATION = 259200
PROTECTION_DURATION = 604800

REACTION_POINTS = 2
REPLY_POINTS = 3
REPLIED_TO_POINTS = 2

SHOP_ITEMS = {
    "reset_sonic": {"label": "Reset Sonic", "cost": 1500, "target_required": False},
    "reset_gamba": {"label": "Reset Gamba", "cost": 2500, "target_required": False},
    "protection": {"label": "Steal Protection", "cost": 3000, "target_required": False},
    "reset_lily": {"label": "Reset Lily", "cost": 5000, "target_required": False},
    "textjam": {"label": "Text Jam User", "cost": 5000, "target_required": True},
    "mute": {"label": "Mute User", "cost": 10000, "target_required": True},
    "temprole": {"label": "Embarrassing Role", "cost": 12500, "target_required": True},
    "rename": {"label": "Rename User", "cost": 20000, "target_required": True},
    "custom_role_self": {"label": "Custom Role For Self", "cost": 80000, "target_required": False},
    "custom_role_other": {"label": "Custom Role For Someone Else", "cost": 150000, "target_required": True},
    "steal": {"label": "Steal Points", "cost": 1000, "target_required": True},
}

ACTION_COOLDOWNS = {
    "steal": STEAL_COOLDOWN,
    "mute": 600,
    "textjam": 600,
    "temprole": 1800,
    "rename": 3600,
}
# ========================
# TRANSFER MODAL (NEW)
# ========================

class TransferModal(discord.ui.Modal, title="Transfer Points"):
    amount = discord.ui.TextInput(
        label="Amount to transfer",
        required=True
    )

    message = discord.ui.TextInput(
        label="Optional message",
        required=False,
        max_length=200,
        placeholder="Say something cute..."
    )

    def __init__(self, target_id: int):
        super().__init__()
        self.target_id = target_id

    async def on_submit(self, interaction: discord.Interaction):
        try:
            amount = int(self.amount.value)
        except:
            await interaction.response.send_message("Invalid amount.", ephemeral=True)
            return

        if amount <= 0:
            await interaction.response.send_message("Amount must be positive.", ephemeral=True)
            return

        if self.target_id == interaction.user.id:
            await interaction.response.send_message("You cannot transfer to yourself.", ephemeral=True)
            return

        data = load_data()
        sender = get_user(data, interaction.user.id)
        receiver = get_user(data, self.target_id)

        if sender["points"] < amount:
            await interaction.response.send_message("Not enough points.", ephemeral=True)
            return

        sender["points"] -= amount
        receiver["points"] += amount
        save_data(data)

        # =========================
        # SEND DM TO RECEIVER
        # =========================
        try:
            target_user = await interaction.client.fetch_user(self.target_id)

            custom_msg = self.message.value.strip() if self.message.value else None

            if custom_msg:
                dm_text = (
                    f"You received {amount} points from {interaction.user.display_name}.\n\n"
                    f"Message:\n{custom_msg}"
                )
            else:
                dm_text = (
                    f"You received {amount} points from {interaction.user.display_name}."
                )

            await target_user.send(dm_text)

        except Exception:
            # DM failed (user has DMs closed)
            pass

        await interaction.response.send_message(
            f"Transferred {amount} points.",
            ephemeral=True
        )
# ========================
# SAFE INTERACTION HELPERS
# ========================

async def safe_edit(interaction: discord.Interaction, *, content: str, view=None):
    try:
        if interaction.response.is_done():
            await interaction.followup.edit_message(
                message_id=interaction.message.id,
                content=content,
                view=view,
            )
        else:
            await interaction.response.edit_message(
                content=content,
                view=view,
            )
    except Exception:
        try:
            if not interaction.response.is_done():
                await interaction.response.send_message(content, ephemeral=True)
            else:
                await interaction.followup.send(content, ephemeral=True)
        except Exception:
            pass


# ========================
# DATA HELPERS
# ========================

def load_data():
    if not DATA_FILE.exists():
        return {"users": {}, "reaction_awards": {}}
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        try:
            data = json.load(f)
        except Exception:
            return {"users": {}, "reaction_awards": {}}

    if not isinstance(data, dict):
        return {"users": {}, "reaction_awards": {}}

    data.setdefault("users", {})
    data.setdefault("reaction_awards", {})
    return data


def save_data(data):
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def get_user(data, user_id):
    uid = str(user_id)
    if uid not in data["users"]:
        data["users"][uid] = {
            "points": 0,
            "last_steal": 0,
            "hiding_until": 0,
            "protected_until": 0,
            "voice_session_start": 0,
            "voice_minutes_awarded": 0,
            "cooldowns": {}
        }
    return data["users"][uid]


def format_duration(seconds):
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)

    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes or not parts:
        parts.append(f"{minutes}m")
    return " ".join(parts)


def get_cooldown_remaining(user, action):
    expires_at = user.get("cooldowns", {}).get(action, 0)
    return max(0, int(expires_at - time.time()))


def set_cooldown(user, action):
    seconds = ACTION_COOLDOWNS.get(action, 0)
    if seconds > 0:
        user.setdefault("cooldowns", {})[action] = time.time() + seconds


# ========================
# POINT CALCULATION
# ========================

def points_for_session_minute(minute_number: int) -> int:
    points = 1
    hour_index = ((minute_number - 1) // 60) + 1

    if hour_index >= 2 and minute_number % 10 == 0:
        points += (hour_index - 1)

    return points


def calculate_normal_vc_points(last_awarded_minute: int, current_elapsed_minutes: int) -> int:
    total = 0
    for minute_number in range(last_awarded_minute + 1, current_elapsed_minutes + 1):
        total += points_for_session_minute(minute_number)
    return total


def calculate_sleepytime_points(last_awarded_minute: int, current_elapsed_minutes: int) -> int:
    previous_blocks = last_awarded_minute // 10
    current_blocks = current_elapsed_minutes // 10
    return max(0, current_blocks - previous_blocks)


# ========================
# BACKGROUND TASKS
# ========================

async def points_loop(bot, guild_id):
    await bot.wait_until_ready()

    while not bot.is_closed():
        data = load_data()
        guild = bot.get_guild(guild_id)

        if guild is None:
            await asyncio.sleep(60)
            continue

        now = time.time()

        for member in guild.members:
            if member.bot:
                continue

            user = get_user(data, member.id)

            if member.voice and member.voice.channel:
                if user["voice_session_start"] == 0:
                    user["voice_session_start"] = now
                    user["voice_minutes_awarded"] = 0

                elapsed_minutes = int((now - user["voice_session_start"]) // 60)
                last_awarded = int(user.get("voice_minutes_awarded", 0))

                if elapsed_minutes > last_awarded:
                    if member.voice.channel.id == SLEEPYTIME_VC_ID:
                        earned = calculate_sleepytime_points(last_awarded, elapsed_minutes)
                    else:
                        earned = calculate_normal_vc_points(last_awarded, elapsed_minutes)

                    if earned > 0:
                        user["points"] += earned

                    user["voice_minutes_awarded"] = elapsed_minutes

            else:
                user["voice_session_start"] = 0
                user["voice_minutes_awarded"] = 0

        save_data(data)
        await asyncio.sleep(60)


async def unmute_after(member: discord.Member, seconds: int):
    await asyncio.sleep(seconds)
    try:
        await member.edit(mute=False)
    except Exception:
        pass


async def remove_role_after(member: discord.Member, role: discord.Role, seconds: int):
    await asyncio.sleep(seconds)
    try:
        await member.remove_roles(role)
    except Exception:
        pass


async def remove_textjam_after(bot, user_id: int, seconds: int):
    await asyncio.sleep(seconds)
    if hasattr(bot, "paradise_textjam"):
        bot.paradise_textjam.pop(user_id, None)


# ========================
# UI VIEWS
# ========================

class MainView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="Balance", style=discord.ButtonStyle.primary)
    async def balance(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        user = get_user(data, interaction.user.id)

        protection_remaining = max(0, int(user.get("protected_until", 0) - time.time()))
        steal_cd_remaining = get_cooldown_remaining(user, "steal")

        lines = [f"You have {user['points']} points."]

        if protection_remaining > 0:
            lines.append(f"Steal protection: {format_duration(protection_remaining)} remaining")

        if steal_cd_remaining > 0:
            lines.append(f"Steal cooldown: {format_duration(steal_cd_remaining)} remaining")

        await safe_edit(
            interaction,
            content="\n".join(lines),
            view=self,
        )

    @discord.ui.button(label="Redeem", style=discord.ButtonStyle.success)
    async def redeem(self, interaction: discord.Interaction, button: discord.ui.Button):

        await interaction.response.send_message(
            "Select an item to redeem.",
            view=RedeemView(interaction.user.id),
            ephemeral=True
        )
    @discord.ui.button(label="Transfer", style=discord.ButtonStyle.secondary)
    async def transfer(self, interaction: discord.Interaction, button: discord.ui.Button):

        vc = interaction.user.voice.channel if interaction.user.voice else None

        if not vc:
            await safe_edit(interaction, content="You must be in VC to transfer.", view=self)
            return

        options = [
            discord.SelectOption(label=m.display_name, value=str(m.id))
            for m in vc.members if not m.bot and m.id != interaction.user.id
        ]

        if not options:
            await safe_edit(interaction, content="No valid users in your VC.", view=self)
            return

        class TransferSelect(discord.ui.Select):
            def __init__(self):
                super().__init__(placeholder="Choose user...", options=options[:25])

            async def callback(self, interaction2: discord.Interaction):
                await interaction2.response.send_modal(
                    TransferModal(int(self.values[0]))
                )

        view = discord.ui.View()
        view.add_item(TransferSelect())

        await interaction.response.send_message(
            "Select user to transfer to:",
            view=view,
            ephemeral=True
        )
    @discord.ui.button(label="Help", style=discord.ButtonStyle.secondary)
    async def help(self, interaction: discord.Interaction, button: discord.ui.Button):
        text = (
            "Paradise Points\n\n"
            "You earn points by:\n"
            "- being in VC\n"
            "- staying in VC longer for bonus gains\n"
            "- reactions on your messages\n"
            "- replying to others and being replied to\n\n"
            "Sleepytime is an AFK channel and earns at a slower rate.\n"
            "Some shop items target users in your current VC."
        )
        await safe_edit(
            interaction,
            content=text,
            view=self,
        )


class RedeemSelect(discord.ui.Select):
    def __init__(self, user_id: int):
        data = load_data()
        user = get_user(data, user_id)
        points = user["points"]

        options = []
        for key, item in SHOP_ITEMS.items():
            if points >= item["cost"]:
                options.append(
                    discord.SelectOption(
                        label=f"{item['label']} ({item['cost']})",
                        value=key
                    )
                )

        if not options:
            options = [
                discord.SelectOption(
                    label="Nothing affordable right now",
                    value="none"
                )
            ]

        super().__init__(
            placeholder="Choose an item...",
            options=options[:25]
        )

    async def callback(self, interaction: discord.Interaction):
        action = self.values[0]

        if action == "none":
            await safe_edit(
                interaction,
                content="You cannot currently afford any shop items.",
                view=MainView(),
            )
            return

        if SHOP_ITEMS[action]["target_required"]:
            await safe_edit(
                interaction,
                content="Select a target from your current VC.",
                view=TargetView(interaction, action),
            )
            return

        await safe_edit(
            interaction,
            content=f"Confirm purchase: {SHOP_ITEMS[action]['label']} for {SHOP_ITEMS[action]['cost']} points?",
            view=ConfirmView(action, None),
        )


class RedeemView(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=180)
        self.add_item(RedeemSelect(user_id))


class TargetSelect(discord.ui.Select):
    def __init__(self, interaction: discord.Interaction, action: str):
        self.action = action

        vc = interaction.user.voice.channel if interaction.user.voice else None
        options = []

        if vc:
            for member in vc.members:
                if not member.bot and member.id != interaction.user.id:
                    options.append(
                        discord.SelectOption(
                            label=member.display_name,
                            value=str(member.id)
                        )
                    )

        if not options:
            options = [discord.SelectOption(label="No valid targets", value="none")]

        super().__init__(
            placeholder="Choose a target...",
            options=options[:25]
        )

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            await safe_edit(
                interaction,
                content="No valid targets were found in your VC.",
                view=MainView(),
            )
            return

        target_id = int(self.values[0])

        await safe_edit(
            interaction,
            content=f"Confirm purchase: {SHOP_ITEMS[self.action]['label']} for {SHOP_ITEMS[self.action]['cost']} points?",
            view=ConfirmView(self.action, target_id),
        )


class TargetView(discord.ui.View):
    def __init__(self, interaction: discord.Interaction, action: str):
        super().__init__(timeout=180)
        self.add_item(TargetSelect(interaction, action))


class RenameModal(discord.ui.Modal, title="Rename User"):
    new_name = discord.ui.TextInput(
        label="New nickname",
        max_length=32,
        required=True
    )

    def __init__(self, action: str, target_id: int):
        super().__init__()
        self.action = action
        self.target_id = target_id

    async def on_submit(self, interaction: discord.Interaction):
        await process_shop_action(interaction, self.action, self.target_id, rename_value=str(self.new_name))


class CustomRoleModal(discord.ui.Modal, title="Custom Role Request"):
    role_name = discord.ui.TextInput(
        label="Requested role name",
        max_length=100,
        required=True
    )

    role_notes = discord.ui.TextInput(
        label="Notes / color / idea",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=500
    )

    def __init__(self, action: str, target_id: int | None):
        super().__init__()
        self.action = action
        self.target_id = target_id

    async def on_submit(self, interaction: discord.Interaction):
        await process_shop_action(
            interaction,
            self.action,
            self.target_id,
            custom_role_name=str(self.role_name),
            custom_role_notes=str(self.role_notes)
        )


class ConfirmView(discord.ui.View):
    def __init__(self, action: str, target_id: int | None):
        super().__init__(timeout=180)
        self.action = action
        self.target_id = target_id

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.action == "rename":
            await interaction.response.send_modal(RenameModal(self.action, self.target_id))
            return

        if self.action in {"custom_role_self", "custom_role_other"}:
            await interaction.response.send_modal(CustomRoleModal(self.action, self.target_id))
            return

        await process_shop_action(interaction, self.action, self.target_id)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await safe_edit(
            interaction,
            content="Cancelled.",
            view=MainView(),
        )


# ========================
# SHOP ACTION EXECUTION
# ========================

async def process_shop_action(
    interaction: discord.Interaction,
    action: str,
    target_id: int | None,
    rename_value: str | None = None,
    custom_role_name: str | None = None,
    custom_role_notes: str | None = None
):
    data = load_data()
    now = time.time()

    buyer = get_user(data, interaction.user.id)
    cost = SHOP_ITEMS[action]["cost"]

    if buyer["points"] < cost:
        await safe_edit(interaction, content="You do not have enough points.", view=MainView())
        return

    cooldown_remaining = get_cooldown_remaining(buyer, action)
    if cooldown_remaining > 0:
        await safe_edit(
            interaction,
            content=f"This item is on cooldown for you. Remaining: {format_duration(cooldown_remaining)}",
            view=MainView(),
        )
        return

    target_member = None
    target_user = None

    if target_id is not None:
        target_member = interaction.guild.get_member(target_id)
        if target_member is None:
            await safe_edit(interaction, content="Target is no longer available.", view=MainView())
            return

        target_user = get_user(data, target_member.id)

        if not interaction.user.voice or not interaction.user.voice.channel:
            await safe_edit(interaction, content="You must be in VC to target someone.", view=MainView())
            return

        if not target_member.voice or target_member.voice.channel != interaction.user.voice.channel:
            await safe_edit(interaction, content="That user must still be in your VC.", view=MainView())
            return

    # ------------------------
    # RESET CALLBACKS
    # ------------------------
    if action in {"reset_sonic", "reset_gamba", "reset_lily"}:
        callbacks = getattr(interaction.client, "paradise_reset_callbacks", {})
        callback = callbacks.get(action)

        if callback is None:
            await safe_edit(interaction, content="That reset item is not wired yet.", view=MainView())
            return

        try:
            callback()
        except Exception:
            await safe_edit(interaction, content="That reset could not be completed.", view=MainView())
            return

        buyer["points"] -= cost
        save_data(data)
        await safe_edit(
            interaction,
            content=f"Purchase complete: {SHOP_ITEMS[action]['label']}.",
            view=MainView(),
        )
        return

    # ------------------------
    # PROTECTION
    # ------------------------
    if action == "protection":
        buyer["points"] -= cost
        buyer["protected_until"] = now + PROTECTION_DURATION
        save_data(data)

        await safe_edit(
            interaction,
            content=f"Purchase complete: steal protection is active for {format_duration(PROTECTION_DURATION)}.",
            view=MainView(),
        )
        return

    # ------------------------
    # STEAL
    # ------------------------
    if action == "steal":
        if target_member.id == interaction.user.id:
            await safe_edit(interaction, content="You cannot steal from yourself.", view=MainView())
            return

        if target_user["points"] < MIN_STEAL_TARGET:
            await safe_edit(interaction, content="Target does not have enough points to steal from.", view=MainView())
            return

        if target_user["protected_until"] > now:
            buyer["points"] -= cost
            set_cooldown(buyer, "steal")
            save_data(data)

            await safe_edit(
                interaction,
                content="Target is protected. Your attempt failed and the cost was consumed.",
                view=MainView(),
            )
            return

        if target_user["hiding_until"] > now:
            await safe_edit(interaction, content="Target is currently hiding and cannot be tracked.", view=MainView())
            return

        buyer["points"] -= cost
        set_cooldown(buyer, "steal")

        if random.random() < 0.60:
            percent = random.uniform(0.05, 0.30)
            amount = int(target_user["points"] * percent)
            amount = max(1, amount)

            target_user["points"] -= amount
            buyer["points"] += amount
            target_user["hiding_until"] = now + HIDING_DURATION

            result = f"Steal successful. You took {amount} points from {target_member.display_name}. They are now hiding for {format_duration(HIDING_DURATION)}."
        else:
            result = "Steal failed."

        save_data(data)
        await safe_edit(interaction, content=result, view=MainView())
        return

    # ------------------------
    # TEXT JAM
    # ------------------------
    if action == "textjam":
        if not hasattr(interaction.client, "paradise_textjam"):
            interaction.client.paradise_textjam = {}

        interaction.client.paradise_textjam[target_member.id] = now + 120
        asyncio.create_task(remove_textjam_after(interaction.client, target_member.id, 120))

        buyer["points"] -= cost
        set_cooldown(buyer, "textjam")
        save_data(data)

        await safe_edit(
            interaction,
            content=f"Purchase complete: {target_member.display_name} is text jammed for 2 minutes.",
            view=MainView(),
        )
        return

    # ------------------------
    # MUTE
    # ------------------------
    if action == "mute":
        try:
            await target_member.edit(mute=True)
        except Exception:
            await safe_edit(interaction, content="Mute failed.", view=MainView())
            return

        asyncio.create_task(unmute_after(target_member, 300))

        buyer["points"] -= cost
        set_cooldown(buyer, "mute")
        save_data(data)

        await safe_edit(
            interaction,
            content=f"Purchase complete: {target_member.display_name} has been muted for 5 minutes.",
            view=MainView(),
        )
        return

    # ------------------------
    # EMBARRASSING ROLE
    # ------------------------
    if action == "temprole":
        role = interaction.guild.get_role(EMBARRASSING_ROLE_ID)
        if role is None:
            await safe_edit(interaction, content="Embarrassing role is not configured.", view=MainView())
            return

        try:
            await target_member.add_roles(role)
        except Exception:
            await safe_edit(interaction, content="Could not assign the role.", view=MainView())
            return

        asyncio.create_task(remove_role_after(target_member, role, 3600))

        buyer["points"] -= cost
        set_cooldown(buyer, "temprole")
        save_data(data)

        await safe_edit(
            interaction,
            content=f"Purchase complete: {target_member.display_name} now has the embarrassing role for 1 hour.",
            view=MainView(),
        )
        return

    # ------------------------
    # RENAME
    # ------------------------
    if action == "rename":
        if not rename_value:
            await safe_edit(interaction, content="No nickname was provided.", view=MainView())
            return

        try:
            await target_member.edit(nick=rename_value)
        except Exception:
            await safe_edit(interaction, content="Rename failed.", view=MainView())
            return

        buyer["points"] -= cost
        set_cooldown(buyer, "rename")
        save_data(data)

        await safe_edit(
            interaction,
            content=f"Purchase complete: {target_member.display_name} was renamed.",
            view=MainView(),
        )
        return

    # ------------------------
    # CUSTOM ROLE REQUESTS
    # ------------------------
    if action in {"custom_role_self", "custom_role_other"}:
        owner_user = None
        try:
            owner_user = await interaction.client.fetch_user(OWNER_USER_ID)
        except Exception:
            owner_user = None

        requested_target = interaction.user if action == "custom_role_self" else target_member

        buyer["points"] -= cost
        save_data(data)

        if owner_user is not None:
            message = (
                "Custom role redemption\n\n"
                f"Buyer: {interaction.user.display_name} ({interaction.user.id})\n"
                f"Target: {requested_target.display_name} ({requested_target.id})\n"
                f"Cost: {cost}\n"
                f"Requested role name: {custom_role_name or 'Not provided'}\n"
                f"Notes: {custom_role_notes or 'None'}"
            )
            try:
                await owner_user.send(message)
            except Exception:
                pass

        await safe_edit(
            interaction,
            content="Purchase complete: your custom role request was submitted.",
            view=MainView(),
        )
        return

    await safe_edit(
        interaction,
        content="That purchase is not implemented yet.",
        view=MainView(),
    )


# ========================
# REGISTRATION
# ========================

def register_paradise_points(bot, guild_id, approved_user_ids):
    if not hasattr(bot, "paradise_textjam"):
        bot.paradise_textjam = {}

    if not hasattr(bot, "paradise_reset_callbacks"):
        bot.paradise_reset_callbacks = {}

    if not hasattr(bot, "_paradise_points_loop_started"):
        bot._paradise_points_loop_started = False

    # ========================
    # START POINT LOOP
    # ========================

    async def start_points_loop():
        if bot._paradise_points_loop_started:
            return
        bot._paradise_points_loop_started = True
        asyncio.create_task(points_loop(bot, guild_id))

    bot.add_listener(start_points_loop, "on_ready")

    # ========================
    # COMMANDS
    # ========================

    @bot.tree.command(
        name="paradisepoints",
        description="Open the Paradise Points panel",
        guild=discord.Object(id=guild_id)
    )
    async def paradisepoints(interaction: discord.Interaction):
        await interaction.response.send_message(
            "Paradise Points",
            view=MainView(),
            ephemeral=True
        )

    @bot.tree.command(
        name="pointsleaderboard",
        description="Show the top 10 point holders",
        guild=discord.Object(id=guild_id)
    )
    async def pointsleaderboard(interaction: discord.Interaction):
        data = load_data()

        ranking = sorted(
            [(int(uid), user_data.get("points", 0)) for uid, user_data in data.get("users", {}).items()],
            key=lambda x: x[1],
            reverse=True
        )[:10]

        if not ranking:
            await interaction.response.send_message("No points data yet.")
            return

        lines = []
        for idx, (uid, points) in enumerate(ranking, start=1):
            member = interaction.guild.get_member(uid)
            name = member.display_name if member else f"User {uid}"
            lines.append(f"{idx}. {name} - {points}")

        await interaction.response.send_message("\n".join(lines))

    @bot.tree.command(
        name="addpoints",
        description="Admin add points",
        guild=discord.Object(id=guild_id)
    )
    async def addpoints(interaction: discord.Interaction, user: discord.Member, amount: int):
        if interaction.user.id not in approved_user_ids:
            await interaction.response.send_message("No permission.", ephemeral=True)
            return

        data = load_data()
        target = get_user(data, user.id)
        target["points"] += max(0, amount)
        save_data(data)

        await interaction.response.send_message(
            f"Added {max(0, amount)} points to {user.display_name}.",
            ephemeral=True
        )

    @bot.tree.command(
        name="removepoints",
        description="Admin remove points",
        guild=discord.Object(id=guild_id)
    )
    async def removepoints(interaction: discord.Interaction, user: discord.Member, amount: int):
        if interaction.user.id not in approved_user_ids:
            await interaction.response.send_message("No permission.", ephemeral=True)
            return

        data = load_data()
        target = get_user(data, user.id)
        target["points"] = max(0, target["points"] - max(0, amount))
        save_data(data)

        await interaction.response.send_message(
            f"Removed {max(0, amount)} points from {user.display_name}.",
            ephemeral=True
        )

    # ------------------------
    # REACTION REWARDS
    # ------------------------
    async def paradise_on_reaction_add(reaction, user):
        if user.bot:
            return

        try:
            message = reaction.message
            author = message.author

            if author.bot:
                return

            if author.id == user.id:
                return

            data = load_data()
            reaction_awards = data.setdefault("reaction_awards", {})

            message_id = str(message.id)
            message_awards = reaction_awards.setdefault(
                message_id,
                {
                    "author_awarded": False,
                    "reactor_ids": []
                }
            )

            changed = False

            if not message_awards.get("author_awarded", False):
                author_user = get_user(data, author.id)
                author_user["points"] += 1
                message_awards["author_awarded"] = True
                changed = True

            reactor_ids = set(str(uid) for uid in message_awards.get("reactor_ids", []))
            if str(user.id) not in reactor_ids:
                reactor_user = get_user(data, user.id)
                reactor_user["points"] += 1
                reactor_ids.add(str(user.id))
                message_awards["reactor_ids"] = list(reactor_ids)
                changed = True

            if changed:
                save_data(data)
        except Exception:
            pass

    # ------------------------
    # MESSAGE REWARDS + TEXT JAM
    # ------------------------
    async def paradise_on_message(message: discord.Message):
        if message.author.bot:
            return

        jam_data = getattr(bot, "paradise_textjam", {})
        until = jam_data.get(message.author.id, 0)
        if until > time.time():
            try:
                await message.delete()
            except Exception:
                pass
            return
        elif message.author.id in jam_data:
            jam_data.pop(message.author.id, None)

        if message.reference and message.reference.message_id:
            try:
                referenced = await message.channel.fetch_message(message.reference.message_id)
                if referenced.author and not referenced.author.bot and referenced.author.id != message.author.id:
                    data = load_data()
                    sender = get_user(data, message.author.id)
                    receiver = get_user(data, referenced.author.id)

                    sender["points"] += REPLY_POINTS
                    receiver["points"] += REPLIED_TO_POINTS

                    save_data(data)
            except Exception:
                pass

    bot.add_listener(paradise_on_reaction_add, "on_reaction_add")
    bot.add_listener(paradise_on_message, "on_message")