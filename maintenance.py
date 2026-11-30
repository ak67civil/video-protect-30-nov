"""Background loops: catching missed posts and daily housekeeping."""
from __future__ import annotations

import asyncio
import logging

from backup import automatic_backup
from ingest import SCAN_CHUNK, scan_range

log = logging.getLogger(__name__)
MAINTENANCE_KEY = "last_maintenance_day"


async def wake_pending(ctx) -> None:
    """Queue every pair that still has unpublished posts (used at start-up)."""
    for pair in await ctx.db.list_pairs():
        if pair.get("active", True) and await ctx.db.count_pending(pair["_id"]):
            ctx.publisher.notify(pair["_id"], immediate=True)


async def catchup_loop(ctx) -> None:
    """Every few seconds: look for posts the bot missed, then wake idle queues."""
    interval = ctx.settings.catchup_interval_seconds
    while True:
        await asyncio.sleep(interval)
        try:
            for pair in await ctx.reload_pairs():
                if not pair.get("active", True):
                    continue
                mark = pair.get("scan_from", 0)
                if mark:
                    await scan_range(ctx, pair, mark + 1, mark + SCAN_CHUNK)
                if not ctx.publisher.is_busy(pair["_id"]) and await ctx.db.count_pending(pair["_id"]):
                    ctx.publisher.notify(pair["_id"], immediate=True)
        except Exception:
            log.exception("Catch-up pass failed")


async def maintenance_loop(ctx) -> None:
    """Once per local day: purge old logs and send a backup."""
    while True:
        try:
            today = ctx.clock.today()
            if await ctx.db.get_setting(MAINTENANCE_KEY) != today:
                await ctx.db.set_setting(MAINTENANCE_KEY, today)
                removed = await ctx.db.purge_old(ctx.settings.view_log_retention_days, today)
                log.info("Maintenance: %s old view-log rows removed", removed)
                await automatic_backup(ctx)
        except Exception:
            log.exception("Maintenance failed")
        await asyncio.sleep(600)
