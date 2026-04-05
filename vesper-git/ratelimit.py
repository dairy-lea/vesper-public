import time
from collections import defaultdict, deque

import discord

RATE_LIMIT_MAX_CALLS = 5     # commands allowed per window
RATE_LIMIT_PERIOD    = 10.0  # sliding window in seconds


class RateLimiter:
    def __init__(self, max_calls: int = RATE_LIMIT_MAX_CALLS, period: float = RATE_LIMIT_PERIOD):
        self.max_calls = max_calls
        self.period = period
        self._calls: dict[int, deque[float]] = defaultdict(deque)

    def is_allowed(self, user_id: int) -> tuple[bool, float]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        calls = self._calls[user_id]
        cutoff = now - self.period
        while calls and calls[0] < cutoff:
            calls.popleft()
        if len(calls) >= self.max_calls:
            retry_after = calls[0] + self.period - now
            return False, max(retry_after, 0.0)
        calls.append(now)
        return True, 0.0

    def cleanup(self):
        """Remove entries for users with no recent calls."""
        now = time.monotonic()
        cutoff = now - self.period
        inactive = [uid for uid, calls in self._calls.items() if not calls or calls[-1] < cutoff]
        for uid in inactive:
            del self._calls[uid]


rate_limiter = RateLimiter()


class VesperCommandTree(discord.app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        try:
            import bot as _bot
            approved = getattr(_bot, "APPROVED_USER_IDS", set())
            if interaction.user.id in approved:
                return True
            allowed, retry_after = rate_limiter.is_allowed(interaction.user.id)
            if not allowed:
                await interaction.response.send_message(
                    f"Please don't spam commands! Try again in {retry_after:.1f}s.",
                    ephemeral=True,
                )
                return False
            return True
        except Exception:
            return True
