"""Global daily limit: how many different items a user may open per day."""
from __future__ import annotations

from dataclasses import dataclass

from clock import humanize_delta

SETTING_KEY = "daily_limit"


@dataclass
class Decision:
    status: str            # ok | again | staff | unlimited | limit
    limit: int = 0
    resets_in: str = ""
    warn: bool = False     # True exactly once per user per day, on the warning tap

    @property
    def allowed(self) -> bool:
        return self.status != "limit"


class LimitService:
    def __init__(self, db, clock, warn_after_taps: int):
        self.db = db
        self.clock = clock
        self.warn_after = warn_after_taps

    async def get_limit(self) -> int:
        """0 means unlimited."""
        return int(await self.db.get_setting(SETTING_KEY, 0) or 0)

    async def set_limit(self, value: int) -> None:
        await self.db.set_setting(SETTING_KEY, max(int(value), 0))

    async def check(self, user_id: int, post_id: str, staff: bool) -> Decision:
        if staff:
            return Decision("staff")
        limit = await self.get_limit()
        if limit <= 0:
            return Decision("unlimited")
        day = self.clock.today()
        outcome = await self.db.claim_slot(user_id, day, post_id, limit)
        if outcome in ("ok", "again"):
            return Decision(outcome, limit)
        taps = await self.db.count_over_limit_tap(user_id, day)
        return Decision(
            "limit", limit, humanize_delta(self.clock.until_reset()), warn=taps == self.warn_after
        )

    async def release(self, user_id: int, post_id: str) -> None:
        await self.db.release_slot(user_id, self.clock.today(), post_id)
