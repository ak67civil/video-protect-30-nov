"""Opening a protected video/PDF for a user (the 👁 View button)."""
from __future__ import annotations

import logging

from text import esc
from tg import with_retry
from ui import btn, heading, markup

log = logging.getLogger(__name__)

MSG_BANNED = "🚫 <b>Access restricted</b>\nYour access to this bot has been restricted by the administrators."
MSG_MISSING = "⚠️ <b>Not available</b>\nThis item is no longer available."
MSG_ERROR = "⚠️ <b>Something went wrong</b>\nThe item could not be opened right now. Please try again in a moment."


def limit_message(limit: int, resets_in: str, label: str) -> str:
    noun = "item" if limit == 1 else "items"
    return (
        f"{heading('⏳', 'Daily limit reached')}\n"
        f"You have already opened your {limit} {noun} for today.\n\n"
        f"🔓 Access reopens at <b>midnight ({esc(label)})</b>, in about <b>{esc(resets_in)}</b>.\n"
        "Please come back tomorrow."
    )


async def send_protected(ctx, chat_id: int, post: dict) -> None:
    """Send the file with forwarding and saving disabled."""
    caption = post.get("html") or ""
    sender = ctx.client.send_video if post["kind"] == "video" else ctx.client.send_document
    kwargs = {"caption": caption, "protect_content": True}
    if post["kind"] == "video":
        kwargs["supports_streaming"] = True
    await with_retry(lambda: sender(chat_id, post["file_id"], **kwargs))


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

    staff = ctx.access.is_staff(user.id)
    decision = await ctx.limits.check(user.id, post_id, staff)
    if not decision.allowed:
        await message.reply_text(limit_message(decision.limit, decision.resets_in, ctx.clock.label))
        if decision.warn:
            name = esc(user.first_name or "User")
            handle = f"@{user.username}" if user.username else "—"
            await ctx.notify_owner(
                f"{heading('🚨', 'Repeated access attempts')}\n"
                f"👤 <b>{name}</b>  {esc(handle)}\n🆔 <code>{user.id}</code>\n\n"
                f"This user keeps tapping after today's limit ({decision.limit}) was reached "
                f"({ctx.settings.warn_after_taps} attempts today).",
                markup([[btn("🚫 Block this user", f"blk:{user.id}")]]),
            )
        return

    try:
        await send_protected(ctx, user.id, post)
    except Exception as exc:
        log.error("Could not deliver %s to %s: %s", post_id, user.id, exc)
        if decision.status == "ok":
            await ctx.limits.release(user.id, post_id)
        await message.reply_text(MSG_ERROR)
        return
    if not staff:
        await ctx.db.log_view(user.id, post, ctx.clock.today())
