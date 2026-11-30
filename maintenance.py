"""Background loops: catching missed posts, periodic backups and daily housekeeping."""
from __future__ import annotations

import asyncio
import logging
import time

from backup import automatic_backup
from ingest import SCAN_CHUNK, scan_range

log = logging.getLogger(__name__)
MAINTENANCE_KEY = "last_maintenance_day"
BACKUP_KEY = "last_backup_ts"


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


async def backup_loop(ctx) -> None:
    """Send a backup to the backup channel at the configured interval (read live, so /setbackup applies at once)."""
    while True:
        try:
            if not ctx.settings.backup_channel_id:
                await asyncio.sleep(60)
                continue
            interval = ctx.settings.backup_every_hours * 3600
            last = float(await ctx.db.get_setting(BACKUP_KEY, 0) or 0)
            wait = last + interval - time.time()
            if wait > 0:
                await asyncio.sleep(min(wait, 600))
                continue
            await automatic_backup(ctx)
            await ctx.db.set_setting(BACKUP_KEY, time.time())
        except Exception:
            log.exception("Backup loop failed")
            await asyncio.sleep(300)


async def maintenance_loop(ctx) -> None:
    """Once per local day: purge old logs."""
    while True:
        try:
            today = ctx.clock.today()
            if await ctx.db.get_setting(MAINTENANCE_KEY) != today:
                await ctx.db.set_setting(MAINTENANCE_KEY, today)
                removed = await ctx.db.purge_old(ctx.settings.view_log_retention_days, today)
                log.info("Maintenance: %s old view-log rows removed", removed)
        except Exception:
            log.exception("Maintenance failed")
        await asyncio.sleep(600)
