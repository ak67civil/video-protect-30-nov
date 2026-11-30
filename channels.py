"""Resolving and validating channels sent by admins."""
from __future__ import annotations

import logging
from typing import List, Optional

from pyrogram.errors import FloodWait, RPCError

from links import LinkError, parse_chat_reference
from tg import error_name, with_retry

log = logging.getLogger(__name__)

NOT_FOUND = (
    "The bot cannot open that channel. Add the bot as an admin of the channel first. "
    "Then forward any message from the channel here, or send a message link."
)
KNOWN_ERRORS = {
    "UsernameNotOccupied": "That channel username does not exist.",
    "UsernameInvalid": "That username is not valid.",
}


async def resolve_channel(client, message):
    """The channel a message points to: a forwarded post, a link, @username or ID."""
    forwarded = getattr(message, "forward_from_chat", None)
    if forwarded is not None:
        chat_ref = forwarded.id
    else:
        ref = parse_chat_reference(message.text or message.caption or "")
        if ref is None:
            raise LinkError(
                "Forward a message from the channel, or send a message link, an @username or the channel ID."
            )
        chat_ref = ref.target
    try:
        chat = await with_retry(lambda: client.get_chat(chat_ref))
    except RPCError as exc:
        raise LinkError(KNOWN_ERRORS.get(error_name(exc), NOT_FOUND)) from exc
    if getattr(getattr(chat, "type", None), "name", "") != "CHANNEL":
        raise LinkError("That is not a channel. Only channels can be connected.")
    return chat


async def missing_rights(client, chat, need_post: bool) -> List[str]:
    """Rights the bot still lacks in the channel (empty list = all good)."""
    try:
        member = await with_retry(lambda: client.get_chat_member(chat.id, "me"))
    except RPCError:
        return ["be an admin of the channel"]
    privileges = getattr(member, "privileges", None)
    if privileges is None:
        return ["be an admin of the channel"]
    missing: List[str] = []
    if need_post:
        if not getattr(privileges, "can_post_messages", False):
            missing.append("post messages")
        if not getattr(privileges, "can_delete_messages", False):
            missing.append("delete messages")
    return missing


async def join_link(client, chat) -> Optional[str]:
    """Public channels: t.me/username. Private channels: an invite link made by the bot."""
    username = getattr(chat, "username", None)
    if username:
        return f"https://t.me/{username}"
    existing = getattr(chat, "invite_link", None)
    if existing:
        return existing
    try:
        return await with_retry(lambda: client.export_chat_invite_link(chat.id), attempts=3)
    except (RPCError, FloodWait) as exc:
        log.warning("Could not create an invite link for %s: %s", chat.id, exc)
        return None
