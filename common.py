"""Filters and formatting helpers shared by the handlers."""
from __future__ import annotations

from pyrogram import filters

from text import esc


def staff_filter(ctx):
    async def check(_, __, update) -> bool:
        user = getattr(update, "from_user", None)
        return bool(user and ctx.access.is_staff(user.id))
    return filters.create(check, "staff")


def owner_filter(ctx):
    async def check(_, __, update) -> bool:
        user = getattr(update, "from_user", None)
        return bool(user and ctx.access.is_owner(user.id))
    return filters.create(check, "owner")


def session_filter(ctx, flow: str):
    async def check(_, __, message) -> bool:
        user = getattr(message, "from_user", None)
        session = ctx.sessions.get(user.id) if user else None
        return bool(session and session.get("flow") == flow)
    return filters.create(check, f"session_{flow}")


async def _plain(_, __, message) -> bool:
    text = getattr(message, "text", None) or ""
    return not text.startswith("/")


not_command = filters.create(_plain, "not_command")


def mention(user_id: int, name: str) -> str:
    return f'<a href="tg://user?id={user_id}">{esc(name or user_id)}</a>'


def user_line(doc: dict) -> str:
    handle = f" @{doc['username']}" if doc.get("username") else ""
    return f"{mention(doc['_id'], doc.get('name') or 'User')}{esc(handle)} · <code>{doc['_id']}</code>"


def parse_user_id(message) -> int | None:
    """A user ID given as the first argument, or taken from a replied message."""
    args = message.command[1:] if getattr(message, "command", None) else []
    if args and args[0].lstrip("-").isdigit():
        return int(args[0])
    reply = getattr(message, "reply_to_message", None)
    if reply is not None and reply.from_user and not reply.from_user.is_self:
        return reply.from_user.id
    return None
