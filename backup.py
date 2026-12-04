"""Backups of the database to a private Telegram channel, and automatic recovery."""
from __future__ import annotations

import io
import logging
from typing import Dict, Optional

log = logging.getLogger(__name__)
BACKUP_PREFIX = "protection-bot-backup"


async def _database_is_empty(ctx) -> bool:
    return not (
        await ctx.db.users.estimated_document_count() or await ctx.db.pairs.estimated_document_count()
    )


async def send_backup(ctx, chat_id: int, note: str = "") -> int:
    """Send a compressed backup. In the backup channel it is also pinned, so the
    bot can find the newest one by itself after a data loss."""
    data = await ctx.db.dump()
    stamp = ctx.clock.local().strftime("%Y-%m-%d_%H%M")
    buffer = io.BytesIO(data)
    buffer.name = f"{BACKUP_PREFIX}-{stamp}.json.gz"
    size_kb = max(len(data) // 1024, 1)
    sent = await ctx.client.send_document(
        chat_id, buffer, caption=f"💾 <b>Backup</b> · {stamp}\nSize: {size_kb} KB{note}"
    )
    if chat_id == ctx.settings.backup_channel_id:
        try:
            await ctx.client.pin_chat_message(chat_id, sent.id, disable_notification=True)
        except Exception as exc:
            log.warning("Could not pin the backup (give the bot the 'Pin messages' right): %s", exc)
    return len(data)


async def log_event(ctx, text: str) -> None:
    """Post a short note (new pair, removed pair) to the backup channel, if one is set."""
    channel = ctx.settings.backup_channel_id
    if not channel:
        return
    try:
        await ctx.client.send_message(channel, text, disable_web_page_preview=True)
    except Exception as exc:
        log.warning("Could not write to the backup channel: %s", exc)


async def automatic_backup(ctx) -> None:
    channel = ctx.settings.backup_channel_id
    if not channel:
        return
    if await _database_is_empty(ctx):
        return  # never overwrite a good backup with an empty database
    try:
        await send_backup(ctx, channel)
    except Exception as exc:
        log.error("Automatic backup failed: %s", exc)
        await ctx.notify_owner(
            f"⚠️ Automatic backup failed: <code>{exc}</code>\n"
            "Check with /backupstatus. If the channel is unreachable, make the bot an admin there and "
            "post /setbackup inside the channel again."
        )


async def auto_restore(ctx) -> Optional[Dict[str, int]]:
    """If the database is empty, restore it from the backup pinned in the backup channel."""
    channel = ctx.settings.backup_channel_id
    if not channel or not await _database_is_empty(ctx):
        return None
    try:
        chat = await ctx.client.get_chat(channel)
        pinned = getattr(chat, "pinned_message", None)
        document = getattr(pinned, "document", None)
        if not document or not (document.file_name or "").startswith(BACKUP_PREFIX):
            await ctx.notify_owner(
                "⚠️ <b>The database is empty and no pinned backup was found.</b>\n"
                "If this is a new setup, ignore this. Otherwise send the backup file with /restore."
            )
            return None
        data = await ctx.client.download_media(pinned, in_memory=True)
        counts = await ctx.db.restore(bytes(data.getbuffer()))
    except Exception as exc:
        log.error("Automatic restore failed: %s", exc)
        await ctx.notify_owner(f"❌ Automatic restore failed: <code>{exc}</code>\nUse /restore with a backup file.")
        return None
    summary = ", ".join(f"{name}: {count}" for name, count in counts.items())
    await ctx.notify_owner(f"♻️ <b>Database was empty — restored from the latest backup.</b>\n<code>{summary}</code>")
    return counts
