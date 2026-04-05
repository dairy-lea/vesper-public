import os
import time
import shutil
import platform
import traceback
from collections import deque
from datetime import datetime, timezone

START_TS = time.time()
_RECENT_ERRORS = deque(maxlen=25)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def record_error(where: str, exc: BaseException):
    try:
        _RECENT_ERRORS.appendleft(
            {
                "time": _utc_now_iso(),
                "where": where,
                "type": type(exc).__name__,
                "msg": str(exc)[:400],
                "trace": "".join(
                    traceback.format_exception(type(exc), exc, exc.__traceback__)
                )[-2000:],
            }
        )
    except Exception:
        pass


def _format_uptime(seconds: int) -> str:
    days, rem = divmod(seconds, 86400)
    hrs, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    if days:
        return f"{days}d {hrs:02}h {mins:02}m {secs:02}s"
    return f"{hrs:02}h {mins:02}m {secs:02}s"


def _proc_stats():
    rss_mb = None
    threads = None
    loadavg = None

    try:
        with open("/proc/self/statm", "r") as f:
            parts = f.read().strip().split()
        resident_pages = int(parts[1])
        page_size = os.sysconf("SC_PAGE_SIZE")
        rss_mb = (resident_pages * page_size) / (1024 * 1024)
    except Exception:
        pass

    try:
        with open("/proc/self/status", "r") as f:
            for line in f:
                if line.startswith("Threads:"):
                    threads = int(line.split(":")[1].strip())
                    break
    except Exception:
        pass

    try:
        loadavg = os.getloadavg()
    except Exception:
        pass

    return {"rss_mb": rss_mb, "threads": threads, "loadavg": loadavg}


def _disk_stats(path: str):
    try:
        total, used, free = shutil.disk_usage(path)
        gb = 1024 ** 3
        return {
            "total_gb": total / gb,
            "used_gb": used / gb,
            "free_gb": free / gb,
        }
    except Exception:
        return None


def _check_writable_dir(path: str):
    try:
        os.makedirs(path, exist_ok=True)
        testfile = os.path.join(path, ".vesper_health_write_test")
        with open(testfile, "w") as f:
            f.write("ok\n")
        os.remove(testfile)
        return True, None
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def snapshot(bot) -> dict:
    now = time.time()
    uptime_s = int(now - START_TS)

    proc = _proc_stats()
    disk = _disk_stats("/app/data")

    data_ok, data_err = _check_writable_dir("/app/data")
    movies_exists = os.path.exists("/movies")
    overlay_exists = os.path.exists("/app/web/static")

    cmd_count = None
    try:
        cmds = bot.tree.get_commands()
        cmd_count = len(cmds)
    except Exception:
        pass

    latency_ms = None
    try:
        latency_ms = int(getattr(bot, "latency", 0.0) * 1000)
    except Exception:
        pass

    return {
        "uptime_s": uptime_s,
        "uptime_human": _format_uptime(uptime_s),
        "started_utc": datetime.fromtimestamp(START_TS, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S UTC"
        ),
        "latency_ms": latency_ms,
        "guild_count": len(getattr(bot, "guilds", [])) if hasattr(bot, "guilds") else None,
        "cmd_count": cmd_count,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "proc": proc,
        "disk_app_data": disk,
        "checks": {
            "/app/data writable": (data_ok, data_err),
            "/movies mounted": (movies_exists, None if movies_exists else "Missing /movies mount"),
            "/app/web/static exists": (overlay_exists, None if overlay_exists else "Missing /app/web/static"),
        },
        "recent_errors": list(_RECENT_ERRORS),
    }
