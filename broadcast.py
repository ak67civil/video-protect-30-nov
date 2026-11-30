"""Sending one message to every user who has used the bot."""
from __future__ import annotations

import asyncio
import logging
import time

from tg import safe_edit, user_unreachable, with_retry

log = logging.getLogger(__name__)
CHUNK = 25                  # messages sent at the same time (≈ Telegram's 30/s ceiling)
PROGRESS_EVERY = 3.0


def progress_text(done: int, total: int, sent: int, failed: int, finished: bool = False) -> str:
    head = "✅ <b>Broadcast finished</b>" if finished else "📣 <b>Broadcast running…</b>"
    return f"{head}\n\nProcessed: <b>{done}</b> / {total}\n✅ Delivered: <b>{sent}</b>\n❌ Failed: <b>{failed}</b>"


async def run_broadcast(ctx, source, status) -> dict:
    """Copy `source` (a message) to all reachable users."""
    total = await ctx.db.users.count_documents({"banned": {"$ne": True}, "unreachable": {"$ne": True}})
    sent = failed = done = 0
    last_edit = 0.0

    async def deliver(uid: int) -> bool:
        try:
            await with_retry(lambda: ctx.client.copy_message(uid, source.chat.id, source.id), attempts=3)
            return True
        except Exception as exc:
            if user_unreachable(exc):
                await ctx.db.mark_unreachable(uid)
            return False

    batch = []
    async for uid in ctx.db.broadcast_ids():
        batch.append(uid)
        if len(batch) >= CHUNK:
            started = time.monotonic()
            results = await asyncio.gather(*(deliver(u) for u in batch))
            sent += sum(results)
            failed += len(results) - sum(results)
            done += len(batch)
            batch = []
            await asyncio.sleep(max(1.0 - (time.monotonic() - started), 0))
            if time.monotonic() - last_edit > PROGRESS_EVERY:
                last_edit = time.monotonic()
                await safe_edit(status, progress_text(done, total, sent, failed))
    if batch:
        results = await asyncio.gather(*(deliver(u) for u in batch))
        sent += sum(results)
        failed += len(results) - sum(results)
        done += len(batch)
    await safe_edit(status, progress_text(done, total, sent, failed, finished=True))
    return {"sent": sent, "failed": failed, "total": total}
