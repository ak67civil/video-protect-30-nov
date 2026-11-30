"""Time helpers. The database stores naive UTC datetimes; users see local time."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


def utcnow() -> datetime:
    """Naive UTC "now", the format used for every stored timestamp."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Clock:
    def __init__(self, tz_name: str):
        self.tz = ZoneInfo(tz_name)
        self.label = "IST" if tz_name == "Asia/Kolkata" else tz_name

    def local(self, moment: datetime | None = None) -> datetime:
        base = (moment or utcnow()).replace(tzinfo=timezone.utc)
        return base.astimezone(self.tz)

    def today(self, moment: datetime | None = None) -> str:
        """Day key such as "2026-11-30", rolling over at local midnight."""
        return self.local(moment).strftime("%Y-%m-%d")

    def day_start_utc(self, moment: datetime | None = None) -> datetime:
        local = self.local(moment).replace(hour=0, minute=0, second=0, microsecond=0)
        return local.astimezone(timezone.utc).replace(tzinfo=None)

    def until_reset(self, moment: datetime | None = None) -> timedelta:
        local = self.local(moment)
        nxt = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return nxt - local

    def format(self, moment: datetime | None) -> str:
        if not moment:
            return "—"
        return self.local(moment).strftime("%d %b %Y, %I:%M %p ") + self.label


def humanize_delta(delta: timedelta) -> str:
    seconds = max(int(delta.total_seconds()), 0)
    hours, rest = divmod(seconds, 3600)
    minutes = rest // 60
    if hours:
        return f"{hours}h {minutes}m"
    return f"{max(minutes, 1)}m"
