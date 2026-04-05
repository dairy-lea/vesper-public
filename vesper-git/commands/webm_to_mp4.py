import re
import asyncio
import time
from pathlib import Path
from typing import Optional, Set

import discord


def register_webm_to_mp4(
    bot: discord.Client,
    *,
    guild_id: int,
    data_dir: str,
    excluded_channel_ids: Optional[Set[int]] = None,
    log_channel_id: int = 1402368218286522583,
    max_attachment_mb: int = 45,
):
    excluded_channel_ids = excluded_channel_ids or set()

    work_dir = Path(data_dir) / "webm_to_mp4"
    work_dir.mkdir(parents=True, exist_ok=True)

    BOT_FILENAME_TAG = "[webm→mp4]"

    async def log_line(text: str):
        try:
            ch = bot.get_channel(log_channel_id)
            if ch is None:
                ch = await bot.fetch_channel(log_channel_id)
            await ch.send(text)
        except Exception:
            pass

    def chan_label(channel: discord.abc.GuildChannel) -> str:
        try:
            return f"#{channel.name}"
        except Exception:
            return str(channel)

    def is_target_webm(att: discord.Attachment) -> bool:
        name = (att.filename or "").lower()
        if name.endswith(".webm"):
            return True
        ct = (att.content_type or "").lower()
        return "video/webm" in ct or ct.endswith("/webm")

    def _safe_stem_and_suffix(filename: str) -> tuple[str, str]:

        p = Path(filename or "upload.webm")
        stem = p.stem or "upload"
        suffix = p.suffix or ".webm"

        # Keep letters/numbers/._- and replace everything else with _
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._")
        if not stem:
            stem = "upload"

        suffix = re.sub(r"[^A-Za-z0-9.]+", "", suffix)
        if not suffix.startswith("."):
            suffix = f".{suffix}" if suffix else ".webm"

        return stem, suffix.lower()

    def _build_unique_names(original_filename: str, user_id: int) -> tuple[str, str]:

        stem, suffix = _safe_stem_and_suffix(original_filename)
        unique = int(time.time() * 1000)

        input_name = f"{stem}_{user_id}_{unique}{suffix}"
        output_name = f"{stem}_{user_id}_{unique}.mp4"
        return input_name, output_name

    async def run_ffmpeg(in_path: Path, out_path: Path) -> tuple[int, str]:
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(in_path),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(out_path),
        ]

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, stderr_b = await proc.communicate()
        out = (stdout_b or b"").decode("utf-8", "ignore") + (stderr_b or b"").decode("utf-8", "ignore")
        return proc.returncode or 0, out.strip()

    async def handle_message(message: discord.Message):
        if not message.guild or message.guild.id != guild_id:
            return
        if message.author.bot:
            return
        if message.channel.id in excluded_channel_ids:
            return
        if message.content and BOT_FILENAME_TAG in message.content:
            return
        if not message.attachments:
            return

        channel_name = chan_label(message.channel)

        for att in message.attachments:
            if not is_target_webm(att):
                continue

            if att.size and att.size > max_attachment_mb * 1024 * 1024:
                await log_line(
                    f"failed to convert {att.filename} in {channel_name}: file too large ({att.size/1024/1024:.1f}MB > {max_attachment_mb}MB)"
                )
                continue

            in_name, out_name = _build_unique_names(att.filename or "upload.webm", message.author.id)
            in_path = work_dir / in_name
            out_path = work_dir / out_name

            try:
                await att.save(in_path)

                code, ffmpeg_out = await run_ffmpeg(in_path, out_path)
                if code != 0 or not out_path.exists() or out_path.stat().st_size == 0:
                    reason = "ffmpeg conversion failed"
                    if ffmpeg_out:
                        reason = (ffmpeg_out.strip().splitlines()[-1] or reason)[:400]
                    await log_line(f"failed to convert {att.filename} in {channel_name}: {reason}")
                    continue

                try:
                    note = f"{BOT_FILENAME_TAG} converted `{att.filename}` → `{out_name}`"
                    await message.reply(
                        content=note,
                        file=discord.File(str(out_path), filename=out_name),
                        mention_author=False,
                    )
                except discord.HTTPException as e:
                    mp4_mb = out_path.stat().st_size / 1024 / 1024
                    txt = (getattr(e, "text", "") or str(e) or "upload failed")[:400]
                    await log_line(
                        f"failed to convert {att.filename} in {channel_name}: upload failed ({mp4_mb:.1f}MB): {txt}"
                    )
                    continue

                await log_line(f"converted {att.filename} to {out_name} in {channel_name}")

            except FileNotFoundError:
                await log_line(f"failed to convert {att.filename} in {channel_name}: ffmpeg not installed in container")
                return
            except Exception as e:
                await log_line(f"failed to convert {att.filename} in {channel_name}: {type(e).__name__}: {str(e)[:400]}")
            finally:
                try:
                    if in_path.exists():
                        in_path.unlink()
                except Exception:
                    pass
                try:
                    if out_path.exists():
                        out_path.unlink()
                except Exception:
                    pass

    bot.add_listener(handle_message, "on_message")