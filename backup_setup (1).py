"""Connect the backup channel from inside Telegram, like /setgroup does for the support group.

Send /setbackup (optionally with the interval in hours, e.g. /setbackup 3) as a post inside the
private backup channel. The bot must be an admin there. Because the bot receives that post, Telegram
hands it the channel's access hash, which is the piece a bare channel ID cannot provide."""
from __future__ import annotations

import logging
import time
from dataclasses import replace
from datetime import datetime, timezone

from pyrogram import filters
from pyrogram.enums import ChatMemberStatus, ChatMembersFilter

from backup import send_backup
from common import owner_filter
from maintenance import BACKUP_KEY
from peers import remember
from text import esc

log = logging.getLogger(__name__)
CHANNEL_KEY = "backup_channel"
HOURS_KEY = "backup_hours"
MIN_HOURS, MAX_HOURS = 1.0, 168.0


def parse_hours(raw: str):
    """Return a valid interval in hours, or None."""
    try:
        value = float(raw.replace(",", "."))
    except ValueError:
        return None
    return value if MIN_HOURS <= value <= MAX_HOURS else None


def hours_label(hours: float) -> str:
    return f"{hours:g} hour" + ("" if hours == 1 else "s")


async def load_saved(ctx) -> None:
    """Apply the backup channel and interval chosen inside Telegram (they override environment values)."""
    channel = await ctx.db.get_setting(CHANNEL_KEY)
    hours = await ctx.db.get_setting(HOURS_KEY)
    changes = {}
    if channel:
        changes["backup_channel_id"] = int(channel)
    if hours:
        changes["backup_every_hours"] = float(hours)
    if changes:
        ctx.settings = replace(ctx.settings, **changes)


async def _owner_runs_channel(ctx, chat_id: int):
    """Return (ok, reason). The administrator list is read from the channel itself, so this works even
    right after a restart, when the bot has not yet met the owner in the current session."""
    owner = ctx.settings.owner_id
    try:
        async for member in ctx.client.get_chat_members(chat_id, filter=ChatMembersFilter.ADMINISTRATORS):
            user = getattr(member, "user", None)
            if user is not None and user.id == owner:
                return True, ""
        return False, "your account (OWNER_ID) is not an administrator of this channel"
    except Exception as exc:
        log.info("Administrator list unavailable (%s); trying a direct lookup", exc)
    try:
        member = await ctx.client.get_chat_member(chat_id, owner)
    except Exception as exc:
        return False, f"the bot could not check your rights ({esc(exc)}). Make the bot an admin of the channel"
    if member.status in (ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR):
        return True, ""
    return False, "your account (OWNER_ID) is not an administrator of this channel"


def register(client, ctx) -> None:
    owner = owner_filter(ctx)

    @client.on_message(filters.channel & filters.command("setbackup"))
    async def set_backup_channel(_, message):
        chat = message.chat
        ok, reason = await _owner_runs_channel(ctx, chat.id)
        if not ok:   # only a channel the owner administers may become the backup channel
            await ctx.notify_owner(
                f"⚠️ <b>/setbackup was ignored</b> in <b>{esc(chat.title)}</b>\nReason: {reason}.\n"
                "Make the bot an admin (with Post and Pin rights) and post /setbackup again."
            )
            return
        hours = ctx.settings.backup_every_hours
        if len(message.command) > 1:
            parsed = parse_hours(message.command[1])
            if parsed is None:
                await ctx.notify_owner(f"❌ Backup interval must be between {MIN_HOURS:g} and {MAX_HOURS:g} hours.")
                return
            hours = parsed
        await remember(ctx, chat.id)
        await ctx.db.set_setting(CHANNEL_KEY, chat.id)
        await ctx.db.set_setting(HOURS_KEY, hours)
        ctx.settings = replace(ctx.settings, backup_channel_id=chat.id, backup_every_hours=hours)
        try:
            await message.delete()
        except Exception:
            pass
        try:
            size = await send_backup(ctx, chat.id)
            await ctx.db.set_setting(BACKUP_KEY, time.time())
            result = f"✅ First backup sent and pinned ({max(size // 1024, 1)} KB)."
        except Exception as exc:
            result = f"⚠️ Channel saved, but the first backup failed: <code>{esc(exc)}</code>"
        await ctx.notify_owner(
            f"🗄 <b>Backup channel connected</b>\n{esc(chat.title)} · <code>{chat.id}</code>\n"
            f"A backup is sent every {hours_label(hours)}.\n{result}\n\n"
            "Change the interval any time with /backupevery &lt;hours&gt;."
        )

    @client.on_message(filters.private & filters.command("backupstatus") & owner)
    async def backup_status(_, message):
        channel = ctx.settings.backup_channel_id
        last = float(await ctx.db.get_setting(BACKUP_KEY, 0) or 0)
        lines = [
            "🗄 <b>Backup status</b>",
            f"Interval: every <b>{hours_label(ctx.settings.backup_every_hours)}</b>",
            "Last backup: " + (ctx.clock.format(datetime.fromtimestamp(last, timezone.utc)) if last else "never"),
        ]
        if not channel:
            lines.append("Channel: <b>not connected</b>\nPost /setbackup inside your private backup channel (the bot must be an admin).")
            await message.reply_text("\n".join(lines))
            return
        lines.append(f"Channel ID: <code>{channel}</code>")
        try:
            chat = await ctx.client.get_chat(channel)
            lines.append(f"Channel: <b>{esc(chat.title)}</b> ✅ reachable")
            member = await ctx.client.get_chat_member(channel, "me")
            rights = getattr(member, "privileges", None)
            post_ok = bool(rights and getattr(rights, "can_post_messages", False))
            pin_ok = bool(rights and getattr(rights, "can_pin_messages", False))
            lines.append(f"Bot can post: {'✅' if post_ok else '❌'} · can pin: {'✅' if pin_ok else '❌'}")
            pinned = getattr(chat, "pinned_message", None)
            lines.append("Pinned backup: " + ("✅ found" if getattr(pinned, "document", None) else "❌ none yet"))
        except Exception as exc:
            lines.append(f"Channel: ❌ <b>not reachable</b> — <code>{esc(exc)}</code>")
            lines.append("\nFix: make sure the bot is an admin there, then post /setbackup inside the channel again.")
        lines.append("\nSend /backup to create a backup now.")
        await message.reply_text("\n".join(lines))

    @client.on_message(filters.private & filters.command("backupevery") & owner)
    async def set_backup_hours(_, message):
        current = ctx.settings.backup_every_hours
        if len(message.command) < 2:
            await message.reply_text(
                f"Backups run every <b>{hours_label(current)}</b>.\n"
                f"To change it: <code>/backupevery 3</code> ({MIN_HOURS:g} to {MAX_HOURS:g} hours)."
            )
            return
        hours = parse_hours(message.command[1])
        if hours is None:
            await message.reply_text(f"❌ Please send a number between {MIN_HOURS:g} and {MAX_HOURS:g}.")
            return
        await ctx.db.set_setting(HOURS_KEY, hours)
        ctx.settings = replace(ctx.settings, backup_every_hours=hours)
        where = "" if ctx.settings.backup_channel_id else "\nNo backup channel yet: send /setbackup inside the channel."
        await message.reply_text(f"✅ Backups will run every <b>{hours_label(hours)}</b>.{where}")
