"""Telegram call helpers: retries, flood waits, safe edits."""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

from pyrogram.errors import FloodWait, RPCError

log = logging.getLogger(__name__)

# Errors that retrying cannot fix.
PERMANENT = {
    "ChatWriteForbidden", "ChatAdminRequired", "ChannelPrivate", "ChannelInvalid", "PeerIdInvalid",
    "UserIsBlocked", "InputUserDeactivated", "UserDeactivated", "UserDeactivatedBan",
    "MessageIdInvalid", "MessageNotModified", "ChatIdInvalid", "BotMethodInvalid",
    "ChatSendMediaForbidden", "UserIsBot", "ChatRestricted", "TopicDeleted", "TopicClosed",
    "ChatSendPlainForbidden", "BotsTooMuch", "FileReferenceExpired", "MediaEmpty",
}
UNREACHABLE = {"UserIsBlocked", "InputUserDeactivated", "UserDeactivated", "UserDeactivatedBan", "PeerIdInvalid"}


def error_name(exc: BaseException) -> str:
    return type(exc).__name__


def user_unreachable(exc: BaseException) -> bool:
    return error_name(exc) in UNREACHABLE


async def with_retry(factory: Callable[[], Awaitable], attempts: int = 5):
    """Run an API call, honouring FloodWait and retrying transient failures."""
    for attempt in range(1, attempts + 1):
        try:
            return await factory()
        except FloodWait as exc:
            log.warning("FloodWait: sleeping %ss", exc.value)
            await asyncio.sleep(exc.value + 1)
        except RPCError as exc:
            if error_name(exc) in PERMANENT or attempt == attempts:
                raise
            await asyncio.sleep(2 * attempt)
        except (asyncio.TimeoutError, ConnectionError, OSError):
            if attempt == attempts:
                raise
            await asyncio.sleep(2 * attempt)
    raise RuntimeError("Retry limit exceeded")


async def safe_edit(message, text: str, **kwargs) -> None:
    try:
        await message.edit_text(text, **kwargs)
    except FloodWait as exc:
        await asyncio.sleep(exc.value)
    except RPCError:
        pass
