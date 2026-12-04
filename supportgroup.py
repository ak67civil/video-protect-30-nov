"""Connect the support group from inside the bot (no command needed in the group).

The owner can send /setgroup in a private chat with the bot and then give the group in
any of these ways: its numeric ID, a t.me link or @username, a forwarded message from
the group, or simply any message written inside the group while the bot is waiting."""
from __future__ import annotations

import logging
import re
from typing import Optional, Tuple, Union

from pyrogram import filters

import peers
from common import not_command, owner_filter, session_filter
from text import esc
from ui import heading

log = logging.getLogger(__name__)
FLOW = "sgroup"

PROMPT = (
    f"{heading('💬', 'Connect the support group')}\n"
    "Send me <b>one</b> of the following:\n\n"
    "1️⃣ the group <b>ID</b> (for example <code>-1001234567890</code>)\n"
    "2️⃣ the group <b>link</b> or <b>@username</b>\n"
    "3️⃣ a <b>forwarded message</b> from the group\n"
    "4️⃣ or simply write <b>any message inside the group</b> — I am listening there now\n\n"
    "Requirements: the bot is an <b>admin</b> of the group with <b>Manage Topics</b>, and <b>Topics</b> is switched on.\n"
    "/cancel to stop."
)

Target = Union[int, str]


def parse_target(text: str) -> Optional[Target]:
    """A chat ID or username found in the text, or None."""
    text = (text or "").strip()
    if not text:
        return None
    match = re.search(r"t\.me/c/(\d{5,15})", text)
    if match:
        return int(f"-100{match.group(1)}")
    match = re.search(r"(?:t\.me/|@)([A-Za-z][A-Za-z0-9_]{3,31})\b", text)
    if match and not text.lstrip("-").isdigit():
        return match.group(1)
    if re.fullmatch(r"-?\d{5,15}", text):
        value = int(text)
        if value > 0:
            return int(f"-100{value}")           # raw channel ID copied from a link
        return value if str(value).startswith("-100") else int(f"-100{abs(value)}")
    return None


async def check_group(ctx, target: Target) -> Tuple[Optional[object], str]:
    """(chat, "") when usable, otherwise (None, reason in plain English)."""
    client = ctx.client
    try:
        chat = await client.get_chat(target)
    except Exception as exc:
        return None, (
            "I cannot open that group. Make sure the bot is a member of it, then write any message "
            "inside the group and try again.\n"
            f"<i>{esc(type(exc).__name__)}: {esc(str(exc))[:160]}</i>"
        )
    if getattr(chat, "is_forum", None) is False:
        return None, "That group does not have <b>Topics</b> enabled. Turn it on in the group settings and send it again."
    try:
        member = await client.get_chat_member(chat.id, "me")
    except Exception as exc:
        return None, f"The bot is not a member of that group yet. Add it as an admin first.\n<i>{esc(str(exc))[:160]}</i>"
    status = str(getattr(member, "status", "")).upper()
    if "ADMINISTRATOR" not in status and "OWNER" not in status:
        return None, "The bot must be an <b>admin</b> of that group with the <b>Manage Topics</b> right."
    privileges = getattr(member, "privileges", None)
    if privileges is not None and getattr(privileges, "can_manage_topics", True) is False:
        return None, "The bot is an admin, but it needs the <b>Manage Topics</b> right. Enable it and send the group again."
    return chat, ""


async def connect(ctx, message, target: Target) -> bool:
    chat, reason = await check_group(ctx, target)
    if chat is None:
        await message.reply_text(f"❌ {reason}\n\nSend another group, or /cancel.")
        return False
    await ctx.support.set_group(chat.id)
    await peers.remember(ctx, chat.id)
    await message.reply_text(
        f"✅ <b>Support group connected.</b>\n{esc(chat.title or '')}\n<code>{chat.id}</code>\n\n"
        "Every new user gets a topic named with their ID. Replies you write inside a topic are delivered to that user."
    )
    return True


def register(client, ctx) -> None:
    owner = owner_filter(ctx)

    @client.on_message(filters.private & filters.command(["setgroup", "supportgroup"]) & owner, group=-1)
    async def start_flow(_, message):
        ctx.sessions[message.from_user.id] = {"flow": FLOW}
        await message.reply_text(PROMPT)
        message.stop_propagation()

    @client.on_message(filters.private & session_filter(ctx, FLOW) & owner & ~filters.command(["cancel"]), group=1)
    async def receive(_, message):
        user_id = message.from_user.id
        target: Optional[Target] = None
        origin = getattr(message, "forward_from_chat", None)
        if origin is None:
            fwd = getattr(message, "forward_origin", None)
            origin = getattr(fwd, "chat", None) or getattr(fwd, "sender_chat", None)
        if origin is not None:
            target = origin.id
        else:
            target = parse_target(message.text or message.caption or "")
        if target is None:
            await message.reply_text(
                "❌ I could not find a group in that message.\nSend the group <b>ID</b>, its <b>link</b>, "
                "or write any message inside the group. /cancel to stop."
            )
            message.stop_propagation()
            return
        if await connect(ctx, message, target):
            ctx.sessions.pop(user_id, None)
        message.stop_propagation()

    @client.on_message(filters.group & ~filters.service, group=-4)
    async def listen_in_group(_, message):
        """While the owner is connecting a group, any message from them inside a group selects it."""
        sender = message.from_user
        waiting = [uid for uid, s in ctx.sessions.items() if s.get("flow") == FLOW]
        if not waiting:
            message.continue_propagation()
            return
        if sender is not None and sender.id not in waiting:
            message.continue_propagation()
            return
        # sender is None for an anonymous admin: only the owner is waiting, so accept it
        owner_id = sender.id if sender is not None else waiting[0]
        chat, reason = await check_group(ctx, message.chat.id)
        if chat is None:
            try:
                await message.reply_text(f"❌ {reason}")
            except Exception:
                pass
            message.continue_propagation()
            return
        await ctx.support.set_group(chat.id)
        await peers.remember(ctx, chat.id)
        ctx.sessions.pop(owner_id, None)
        text = (
            f"✅ <b>Support group connected.</b>\n{esc(chat.title or '')}\n<code>{chat.id}</code>\n\n"
            "Every new user gets a topic named with their ID. Replies you write inside a topic are delivered to that user."
        )
        try:
            await message.reply_text(text)
        except Exception:
            pass
        try:
            await client.send_message(owner_id, text)
        except Exception:
            pass
        message.continue_propagation()
