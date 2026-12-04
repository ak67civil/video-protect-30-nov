"""Opening a protected video/PDF for a user (the 👁 View button)."""
from __future__ import annotations

import logging

from branding import CAPTION_LIMIT, with_brand
from text import esc
from ingest import media_of
from tg import user_unreachable, with_retry
from ui import btn, heading, markup

log = logging.getLogger(__name__)

MSG_BANNED = "🚫 <b>Access restricted</b>\nYour access to this bot has been restricted by the administrators."
MSG_MISSING = "⚠️ <b>Not available</b>\nThis item is no longer available."
MSG_ERROR = "⚠️ <b>Something went wrong</b>\nThe item could not be opened right now. Please try again in a moment."


def limit_message(limit: int, resets_in: str, label: str, channel: str = "") -> str:
    noun = "item" if limit == 1 else "items"
    where = f" from <b>{esc(channel)}</b>" if channel else ""
    return (
        f"{heading('⏳', 'Daily limit reached')}\n"
        f"You have already opened your {limit} {noun}{where} for today.\n\n"
        f"🔓 Access reopens at <b>midnight ({esc(label)})</b>, in about <b>{esc(resets_in)}</b>.\n"
        "Please come back tomorrow."
    )


async def _send(ctx, chat_id: int, post: dict, file_id: str, attempts: int) -> None:
    caption = with_brand(post.get("html") or "", post.get("caption") or "", ctx.settings.brand, CAPTION_LIMIT)
    sender = ctx.client.send_video if post["kind"] == "video" else ctx.client.send_document
    kwargs = {"caption": caption, "protect_content": True}
    if post["kind"] == "video":
        kwargs["supports_streaming"] = True
    await with_retry(lambda: sender(chat_id, file_id, **kwargs), attempts=attempts)


async def send_protected(ctx, chat_id: int, post: dict) -> None:
    """Send the file with forwarding and saving disabled.

    A Telegram file ID only works for the bot that saw the file. If it stops working
    (new bot token, new bot), the file ID is read again from the source post and the
    send is retried, so old buttons keep working as long as the bot is admin of the source."""
    try:
        await _send(ctx, chat_id, post, post["file_id"], attempts=2)
        return
    except Exception as first_error:
        if user_unreachable(first_error):
            raise
        pair = await ctx.db.get_pair(post["pair"])
        if not pair:
            raise
        try:
            source = await with_retry(lambda: ctx.client.get_messages(pair["source_id"], post["msg_id"]), attempts=2)
            media = media_of(source) if source and not getattr(source, "empty", False) else None
        except Exception:
            media = None
        if not media:
            raise first_error
        log.warning("Refreshed the file ID of %s from the source post", post["_id"])
        await ctx.db.posts.update_one({"_id": post["_id"]}, {"$set": {"file_id": media["file_id"]}})
        await _send(ctx, chat_id, post, media["file_id"], attempts=3)


async def open_post(ctx, message, post_id: str) -> None:
    user = message.from_user
    record = await ctx.db.get_user(user.id)
    if record and record.get("banned"):
        await message.reply_text(MSG_BANNED)
        return
    post = await ctx.db.get_post(post_id)
    if not post or post.get("status") != "published":
        await message.reply_text(MSG_MISSING)
        return

    if post.get("kind") in ("text", "image"):      # these have no View button
        await message.reply_text(MSG_MISSING)
        return
    pair = await ctx.db.get_pair(post["pair"])
    limit = int((pair or {}).get("daily_limit", 0) or 0)
    channel = (pair or {}).get("target_title", "")
    staff = ctx.access.is_staff(user.id)
    decision = await ctx.limits.check(user.id, post_id, post["pair"], limit, staff)
    if not decision.allowed:
        await message.reply_text(limit_message(decision.limit, decision.resets_in, ctx.clock.label, channel))
        if decision.warn:
            name = esc(user.first_name or "User")
            handle = f"@{user.username}" if user.username else "—"
            await ctx.notify_owner(
                f"{heading('🚨', 'Repeated access attempts')}\n"
                f"👤 <b>{name}</b>  {esc(handle)}\n🆔 <code>{user.id}</code>\n\n"
                f"This user keeps tapping after the daily limit ({decision.limit}) of <b>{esc(channel)}</b> was reached "
                f"({ctx.settings.warn_after_taps} attempts today).",
                markup([[btn("🚫 Block this user", f"blk:{user.id}")]]),
            )
        return

    try:
        await send_protected(ctx, user.id, post)
    except Exception as exc:
        log.error("Could not deliver %s to %s: %s", post_id, user.id, exc)
        if decision.status == "ok":
            await ctx.limits.release(user.id, post_id, post["pair"])
        await message.reply_text(MSG_ERROR)
        return
    if not staff:
        await ctx.db.log_view(user.id, post, ctx.clock.today())
