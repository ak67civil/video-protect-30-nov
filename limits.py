"""Daily limit per channel: how many different items a user may open per day from one channel."""
from __future__ import annotations

from dataclasses import dataclass

from clock import humanize_delta

LEGACY_KEY = "daily_limit"     # the old global setting, only read once to migrate existing pairs


@dataclass
class Decision:
    status: str            # ok | again | staff | unlimited | limit
    limit: int = 0
    resets_in: str = ""
    warn: bool = False     # True exactly once per user, channel and day, on the warning tap

    @property
    def allowed(self) -> bool:
        return self.status != "limit"


class LimitService:
    def __init__(self, db, clock, warn_after_taps: int):
        self.db = db
        self.clock = clock
        self.warn_after = warn_after_taps

    async def migrate_legacy(self) -> None:
        legacy = int(await self.db.get_setting(LEGACY_KEY, 0) or 0)
        await self.db.migrate_pair_limits(legacy)

    async def set_limit(self, pair_id: int, value: int) -> None:
        """0 means unlimited."""
        await self.db.update_pair(pair_id, {"daily_limit": max(int(value), 0)})

    async def check(self, user_id: int, post_id: str, pair_id: int, limit: int, staff: bool) -> Decision:
        if staff:
            return Decision("staff")
        if limit <= 0:
            return Decision("unlimited")
        day = self.clock.today()
        outcome = await self.db.claim_slot(user_id, day, pair_id, post_id, limit)
        if outcome in ("ok", "again"):
            return Decision(outcome, limit)
        taps = await self.db.count_over_limit_tap(user_id, day, pair_id)
        return Decision("limit", limit, humanize_delta(self.clock.until_reset()), warn=taps == self.warn_after)

    async def release(self, user_id: int, post_id: str, pair_id: int) -> None:
        await self.db.release_slot(user_id, self.clock.today(), pair_id, post_id)
