import discord
from health import snapshot


def _fmt_gb(x):
    if x is None:
        return "n/a"
    return f"{x:.2f} GB"


def register_status(
    bot: discord.Client,
    *,
    guild_id: int,
    owner_user_id: int,
):
    @bot.tree.command(
        name="status",
        description="Show Vesper health",
        guild=discord.Object(id=guild_id),
    )
    async def status_cmd(interaction: discord.Interaction):
        # 🔒 HARD OWNER LOCK
        if interaction.user.id != int(owner_user_id):
            await interaction.response.send_message(
                "hallie only, loser",
                ephemeral=True,
            )
            return

        s = snapshot(bot)

        checks_lines = []
        for name, (ok, err) in s["checks"].items():
            if ok:
                checks_lines.append(f"✅ {name}")
            else:
                checks_lines.append(f"❌ {name} — {err}")

        proc = s["proc"] or {}
        disk = s["disk_app_data"] or {}

        recent = s["recent_errors"][:5]
        if recent:
            err_lines = [
                f"- {e['time']} • **{e['where']}** • `{e['type']}` • {e['msg']}"
                for e in recent
            ]
            errors_block = "\n".join(err_lines)
            errors_title = f"⚠️ Recent errors (last {len(s['recent_errors'])}, showing 5)"
        else:
            errors_block = "✅ None recorded since startup."
            errors_title = "Recent errors"

        embed = discord.Embed(
            title="Vesper Status",
            description="Bot health snapshot",
            color=discord.Color.blurple(),
        )

        embed.add_field(
            name="Uptime",
            value=f"**{s['uptime_human']}**\nStarted: `{s['started_utc']}`",
            inline=False,
        )

        embed.add_field(
            name="Discord",
            value=(
                f"Latency: **{s['latency_ms']} ms**\n"
                f"Guilds: **{s['guild_count']}**\n"
                f"Slash cmds: **{s['cmd_count']}**"
            ),
            inline=True,
        )

        loadavg = proc.get("loadavg")
        loadavg_str = " / ".join(f"{x:.2f}" for x in loadavg) if loadavg else "n/a"

        rss_mb = proc.get("rss_mb")
        rss_str = f"{rss_mb:.1f} MB" if isinstance(rss_mb, (int, float)) else "n/a"

        embed.add_field(
            name="Process",
            value=(
                f"RAM (RSS): **{rss_str}**\n"
                f"Threads: **{proc.get('threads') or 'n/a'}**\n"
                f"Loadavg: **{loadavg_str}**"
            ),
            inline=True,
        )

        if disk:
            embed.add_field(
                name="/app/data disk",
                value=(
                    f"Total: **{_fmt_gb(disk.get('total_gb'))}**\n"
                    f"Used: **{_fmt_gb(disk.get('used_gb'))}**\n"
                    f"Free: **{_fmt_gb(disk.get('free_gb'))}**"
                ),
                inline=True,
            )
        else:
            embed.add_field(name="/app/data disk", value="n/a", inline=True)

        embed.add_field(name="Checks", value="\n".join(checks_lines), inline=False)
        embed.add_field(name=errors_title, value=errors_block, inline=False)

        embed.set_footer(text=f"Python {s['python']} • {s['platform']}")

        await interaction.response.send_message(embed=embed, ephemeral=True)
