import discord
import random
import time
from PIL import Image, ImageDraw, ImageFont

from commands.paradise_points import load_data, save_data, get_user

ORB_IMAGE_PATH = "assets/Palantir.webp"
FONT_PATH = "assets/font.ttf"

COOLDOWN = 900  # 15 minutes
last_used = 0


# =========================
# IMAGE GENERATION
# =========================

def generate_orb(text):
    img = Image.open(ORB_IMAGE_PATH).convert("RGBA")
    draw = ImageDraw.Draw(img)

    try:
        font = ImageFont.truetype(FONT_PATH, 42)
    except:
        font = ImageFont.load_default()

    width, height = img.size

    # simple word wrap
    words = text.split()
    lines = []
    current = ""

    for word in words:
        if len(current + " " + word) < 22:
            current += " " + word
        else:
            lines.append(current.strip())
            current = word
    lines.append(current.strip())

    # better vertical placement (inside orb)
    y_offset = int(height * 0.55) - (len(lines) * 30)

    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        w = bbox[2] - bbox[0]

        x = (width - w) // 2

        # glow / shadow
        for dx in [-2, -1, 0, 1, 2]:
            for dy in [-2, -1, 0, 1, 2]:
                draw.text(
                    (x + dx, y_offset + dy),
                    line,
                    font=font,
                    fill=(0, 0, 0)
                )

        # main text
        draw.text(
            (x, y_offset),
            line,
            font=font,
            fill=(200, 220, 255)
        )

        y_offset += 50

    output = "orb_output.png"
    img.save(output)
    return output


# =========================
# REGISTER COMMAND
# =========================

def register_orb(bot, guild_id):

    async def orb(interaction: discord.Interaction):
        global last_used

        now = time.time()

        # COOLDOWN
        if now - last_used < COOLDOWN:
            msg = random.choice([
                "the orb is busy",
                "the orb shows nothing"
            ])

            path = generate_orb(msg)

            await interaction.response.send_message(
                file=discord.File(path)
            )
            return

        last_used = now

        data = load_data()

        outcome = random.random()

        channel = interaction.channel
        members = [m for m in channel.members if not m.bot]

        text = ""

        # =========================
        # GIVE POINTS TO ALL
        # =========================
        if outcome < 0.25:
            amount = random.randint(20, 100)

            for m in members:
                user = get_user(data, m.id)
                user["points"] += amount

            text = f"the orb blesses all\n+{amount}"

        # =========================
        # STEAL FROM ONE USER
        # =========================
        elif outcome < 0.45 and members:
            target = random.choice(members)
            loss = random.randint(50, 150)

            user = get_user(data, target.id)
            user["points"] = max(0, user["points"] - loss)

            text = f"{target.display_name}\n-{loss}"

        # =========================
        # ROULETTE BOOST
        # =========================
        elif outcome < 0.65:
            data["roulette_boost_until"] = time.time() + 600

            text = "roulette is doubled\n10 minutes"

        # =========================
        # FLAVOR EVENTS
        # =========================
        elif outcome < 0.85:
            text = random.choice([
                "say something nice\nto iris",
                "hydrate",
                "vesper is watching",
                "this feels important",
                "you already know"
            ])

        # =========================
        # NOTHING
        # =========================
        else:
            text = "the orb is silent"

        save_data(data)

        path = generate_orb(text)

        await interaction.response.send_message(
            file=discord.File(path)
        )

    # register
    bot.tree.add_command(
        discord.app_commands.Command(
            name="orb",
            description="Consult the orb",
            callback=orb,
        ),
        guild=discord.Object(id=guild_id),
    )