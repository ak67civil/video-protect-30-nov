"""Everything a normal user sees: /start, View links, support relay."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Dict

from pyrogram import filters

from text import esc
from ui import heading
from common import not_command, owner_filter, staff_filter
from delivery import MSG_BANNED, open_post

log = logging.getLogger(__name__)
ACK_EVERY = 600  # seconds between "message sent" confirmations per user

USER_WELCOME = (
    f"{heading('🔐', 'Protected Library')}\n"
    "Open any lesson from the channel with its <b>👁 View</b> button — it opens right here, protected.\n\n"
    "💬 Need help? Just send a message here and our team will reply."
)
STAFF_HELP = f"""{heading('🛠', 'Admin panel')}
<b>Channels</b>
/connect — connect a source and a target channel
/pairs — list pairs, join links, index, retry, remove
/index &lt;n&gt; — rebuild the index of pair n
/backfill &lt;n&gt; &lt;first&gt; &lt;last&gt; — import older uploads

<b>Join requests</b>
/accept_req — approve channel join requests by group

<b>Users</b>
/limit [pair id] — daily limit of each channel
/stats — statistics · /users — CSV export
/user &lt;id&gt; — user details · /block · /unblock
/broadcast — message every user

<b>Team</b>
/admins — list admins
/add &lt;id&gt; · /remove &lt;id&gt; — manage admins (owner)
/setgroup — connect the support group (send the group ID, link or any group message)
/backup · /restore — database backup (owner)
/setbackup — send inside the backup channel (owner)
/backupstatus — check the backup channel (owner)
/backupevery &lt;hours&gt; — backup interval (owner)
/cancel — stop the current step"""


def register(client, ctx) -> None:
    staff = staff_filter(ctx)
    owner = owner_filter(ctx)
    last_ack: Dict[int, float] = {}

    @client.on_message(filters.private & filters.command("start"))
    async def start(_, message):
        user = message.from_user
        is_new = await ctx.db.upsert_user(user.id, user.first_name or "", user.username)
        if is_new and ctx.support.group_id:
            asyncio.create_task(ctx.support.ensure_topic(user))
        payload = message.command[1] if len(message.command) > 1 else ""
        if payload.startswith("v_"):
            await open_post(ctx, message, payload[2:])
            return
        if ctx.access.is_staff(user.id):
            await message.reply_text(f"👋 Welcome, <b>{esc(user.first_name)}</b>!\n\n{STAFF_HELP}")
        else:
            await message.reply_text(USER_WELCOME)

    @client.on_message(filters.private & filters.command("help"))
    async def help_cmd(_, message):
        await message.reply_text(STAFF_HELP if ctx.access.is_staff(message.from_user.id) else USER_WELCOME)

    # ------------------------------------------------------------- support
    @client.on_message(filters.group, group=-5)
    async def trace_group_messages(_, message):
        sender = message.from_user.id if message.from_user else None
        log.info("Group message received: chat=%s sender=%s text=%r", message.chat.id, sender, (message.text or "")[:40])

    @client.on_message(filters.group & filters.command("setgroup"))
    async def set_group(_, message):
        try:
            await _set_group(message)
        except Exception as exc:  # report the real reason instead of staying silent
            log.exception("/setgroup failed")
            try:
                await message.reply_text(f"❌ /setgroup failed: <code>{esc(str(exc))[:300]}</code>")
            except Exception:
                pass

    async def _set_group(message):
        chat = message.chat
        sender = message.from_user
        if sender is None:
            await message.reply_text(
                "❌ I cannot see who sent this command because you are posting as an anonymous admin or as a channel.\n\n"
                "Open <b>Group info → Administrators →</b> your name and turn off <b>Remain Anonymous</b>, "
                "then send /setgroup again."
            )
            return
        if not ctx.access.is_owner(sender.id):
            await message.reply_text(
                "❌ Only the bot owner can use /setgroup.\n"
                f"Your Telegram ID is <code>{sender.id}</code>. It must match the <code>OWNER_ID</code> config var."
            )
            return
        if getattr(chat, "is_forum", None) is False:
            await message.reply_text("❌ Turn on <b>Topics</b> in the group settings first, then send /setgroup again.")
            return
        await ctx.support.set_group(chat.id)
        await message.reply_text(
            "✅ <b>Support group connected.</b>\nEvery new user gets a topic named with their ID. "
            "Replies you write inside a topic are delivered to that user.\n"
            "The bot needs the <i>Manage Topics</i> admin right."
        )

    @client.on_message(filters.group & ~filters.service, group=2)
    async def group_reply(_, message):
        if not ctx.support.group_id or message.chat.id != ctx.support.group_id:
            return
        sender = message.from_user
        if sender is None or sender.is_self or sender.is_bot:
            return
        if (message.text or "").startswith("/"):
            return
        await ctx.support.relay_to_user(message)

    @client.on_message(filters.private & ~staff & not_command & ~filters.service)
    async def user_message(_, message):
        user = message.from_user
        await ctx.db.upsert_user(user.id, user.first_name or "", user.username)
        record = await ctx.db.get_user(user.id)
        if record and record.get("banned"):
            await message.reply_text(MSG_BANNED)
            return
        if not ctx.support.group_id:
            await message.reply_text("💬 Support is not available right now. Please try again later.")
            return
        if await ctx.support.relay_to_group(message):
            now = time.monotonic()
            if now - last_ack.get(user.id, 0) > ACK_EVERY:
                last_ack[user.id] = now
                await message.reply_text("✅ Your message has been sent to our team. We will reply here.")
        else:
            await message.reply_text("⚠️ Your message could not be delivered. Please try again later.")
