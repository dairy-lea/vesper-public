import discord


def register_submission(
    bot: discord.Client,
    *,
    guild_id: int,
    command_allowed,
    deny,
    categories: dict,
    allowed_exts: set,
):
    @bot.tree.command(
        name="submission",
        description="How to submit media to Vesper (DM-only, no server spam)",
        guild=discord.Object(id=guild_id),
    )
    async def submission_cmd(interaction: discord.Interaction):
        if not command_allowed(interaction, "submission"):
            await deny(interaction)
            return

        lines = []
        for key, info in categories.items():
            desc = (info.get("desc") or "").strip() or "No description set yet."
            lines.append(f"• **{key}** — {desc}")

        types_str = ", ".join(sorted(allowed_exts)) if allowed_exts else "None configured"

        embed = discord.Embed(
            title="📥 How to submit media to Vesper",
            description=(
                "To keep the server clean, submissions happen in **DMs**.\n\n"
                "**Steps:**\n"
                "1) Open a DM with me\n"
                "2) Attach your image/video\n"
                "3) Type a tag in the message text (example: `luna`)\n\n"
                "**Example DM:**\n"
                "`luna` + attach your file\n\n"
                "Type **`list`** in my DMs to see all folders you can submit to.\n\n"
                "⚠️ **Important – DMs must be open**\n"
                "If you can’t message me, enable:\n"
                "**Server Settings → Privacy → Allow direct messages from server members**\n\n"
                "_If you want to be difficult then you can DM Hallie the content, I guess._"
            ),
            color=discord.Color.blurple(),
        )

        embed.add_field(
            name="Available tags",
            value="\n".join(lines) if lines else "No categories configured.",
            inline=False,
        )

        embed.add_field(
            name="Supported file types",
            value=types_str,
            inline=False,
        )

        embed.set_footer(text="Tip: Tag is case-insensitive (luna/Luna/LUNA all work).")

        await interaction.response.send_message(embed=embed, ephemeral=True)
