"""Backups of the database to a private Telegram channel (and on demand to the owner)."""
from __future__ import annotations

import io
import logging

log = logging.getLogger(__name__)


async def send_backup(ctx, chat_id: int, note: str = "") -> int:
    data = await ctx.db.dump()
    stamp = ctx.clock.local().strftime("%Y-%m-%d_%H%M")
    buffer = io.BytesIO(data)
    buffer.name = f"protection-bot-backup-{stamp}.json.gz"
    size_kb = max(len(data) // 1024, 1)
    caption = f"💾 <b>Backup</b> · {stamp}\nSize: {size_kb} KB{note}"
    await ctx.client.send_document(chat_id, buffer, caption=caption)
    return len(data)


async def automatic_backup(ctx) -> None:
    channel = ctx.settings.backup_channel_id
    if not channel:
        return
    try:
        await send_backup(ctx, channel)
    except Exception as exc:
        log.error("Automatic backup failed: %s", exc)
        await ctx.notify_owner(f"⚠️ Automatic backup failed: <code>{exc}</code>")
