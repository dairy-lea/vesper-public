import discord


def register_help(bot: discord.Client, *, guild_id: int):
    @bot.tree.command(
        name="vhelp",
        description="Show bot commands",
        guild=discord.Object(id=guild_id),
    )
    async def help_cmd(interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        embed = discord.Embed(title="📘 Bot Commands", color=discord.Color.blurple())

        # ============================================================
        # SHOW ONLY THESE COMMANDS (everything else = admin/hidden)
        # ============================================================

        sections = [
            ("🔗 Invite - invite-your-homies", ["invite"]),
            ("❓ Help - works anywhere", ["vhelp"]),
            (
                "Emoji Stats - works in chitchat",
                ["bottom", "emoji", "emoji-leaderboard", "emoji-query", "emoji-reacts", "emoji-usage"],
            ),
            ("AutoFeed - goonchat vc", ["autofeed-start", "autofeed-stop"]),
            ("Add goonfuel - chitchat, kinda sfw vc, goon vc", ["feedsubmissions"]),
            ("Music & Queue - hallievision", ["queue"]),
            (
                "Media & Goofs - kinda-sfw vc only",
                [
                    "adbreak",
                    "alice",
                    "allegations",
                    "apollo",
                    "aww",
                    "billie",
                    "danielle",
                    "dgt",
                    "getstupid",
                    "husband",
                    "iris",
                    "lily",
                    "luna",
                    "movie",
                    "moviestop",
                    "pix",
                    "portrait",
                    "sahar",
                    "sissytask",
                    "sleepytime",
                    "sonic",
                    "sportsfan",
                    "status",
                    "submission",
                    "supersonic",
                    "timer",
                    "ujuj",
                    "wankbattle",
                ],
            ),
            ("Add your own goofs", ["adddmreq", "addallegation"]),
        ]

        # Get the actual registered slash commands (guild-scoped)
        registered = {c.name for c in bot.tree.get_commands(guild=discord.Object(id=guild_id))}

        def fmt(cmd_name: str) -> str:
            return f"/{cmd_name}"

        # Add fields in your desired order.
        # Only include commands that are actually registered (prevents dead entries).
        for title, names in sections:
            present = [n for n in names if n in registered]
            if not present:
                continue
            embed.add_field(name=title, value="\n".join(fmt(n) for n in present), inline=False)

        await interaction.followup.send(embed=embed, ephemeral=True)
