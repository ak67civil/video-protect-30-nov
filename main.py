"""Application entry point."""
from __future__ import annotations

import asyncio
import logging

from pyrogram import Client, idle
from pyrogram.enums import ParseMode

from config import ConfigError, Settings
from context import Context
from clock import Clock
from db import Database
from handlers import register_all
from access import Access
from backup import auto_restore
from backup_setup import load_saved
from indexer import IndexService
from limits import LimitService
from peers import load_peers, peer_loop
from maintenance import backup_loop, catchup_loop, maintenance_loop, wake_pending
from publisher import Publisher
from support import SupportService

log = logging.getLogger("app")


async def main() -> None:
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        raise SystemExit(f"Configuration error: {exc}")
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("pyrogram").setLevel(logging.WARNING)

    clock = Clock(settings.timezone)
    db = Database(settings.mongo_uri, settings.db_name)
    await db.init()

    client = Client(
        "protection-bot",
        api_id=settings.api_id,
        api_hash=settings.api_hash,
        bot_token=settings.bot_token,
        in_memory=True,          # Heroku's disk is wiped on restart; the bot re-logs in with its token
        parse_mode=ParseMode.HTML,
        sleep_threshold=10,
    )
    ctx = Context(settings, clock, db, client)
    ctx.access = Access(settings.owner_id, db)
    ctx.limits = LimitService(db, clock, settings.warn_after_taps)
    ctx.publisher = Publisher(ctx)
    ctx.indexer = IndexService(ctx)
    ctx.support = SupportService(ctx)
    await load_saved(ctx)          # backup channel / interval chosen inside Telegram
    await ctx.limits.migrate_legacy()
    await ctx.access.load()
    await ctx.support.load()
    await ctx.reload_pairs()
    register_all(client, ctx)

    await client.start()
    ctx.bot_username = (await client.get_me()).username
    await load_peers(ctx)         # channel addresses survive restarts
    if await auto_restore(ctx):   # empty database + pinned backup -> recover by itself
        await ctx.access.load()
        await ctx.support.load()
        await ctx.reload_pairs()
    log.info("Started as @%s with %s pair(s)", ctx.bot_username, sum(len(v) for v in ctx.pairs_by_source.values()))
    await wake_pending(ctx)
    background = [asyncio.create_task(catchup_loop(ctx)), asyncio.create_task(maintenance_loop(ctx)),
                  asyncio.create_task(backup_loop(ctx)), asyncio.create_task(peer_loop(ctx))]
    try:
        await idle()
    finally:
        for task in background:
            task.cancel()
        await client.stop()


if __name__ == "__main__":
    asyncio.run(main())
