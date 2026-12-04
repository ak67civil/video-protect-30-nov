"""Support group with one forum topic per user.

Needs a supergroup with Topics enabled where the bot is an admin with the
"Manage Topics" right. Connect it by sending /setgroup inside the group."""
from __future__ import annotations

import asyncio
import logging
import random
from collections import defaultdict
from typing import Dict, Optional

from pyrogram.raw import functions
from pyrogram.raw.types import InputChannel

from text import esc
from tg import with_retry
from ui import btn, heading, markup

log = logging.getLogger(__name__)
SETTING_KEY = "support_group_id"


class SupportService:
    def __init__(self, ctx):
        self.ctx = ctx
        self.group_id: Optional[int] = None
        self.locks: Dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def load(self) -> None:
        value = await self.ctx.db.get_setting(SETTING_KEY)
        self.group_id = int(value) if value else None

    async def set_group(self, group_id: int) -> None:
        self.group_id = group_id
        await self.ctx.db.set_setting(SETTING_KEY, group_id)

    async def _create_topic(self, title: str) -> int:
        client = self.ctx.client
        peer = await client.resolve_peer(self.group_id)
        random_id = random.randint(0, 0x7FFFFFFFFFFFFFFF)
        # Current Telegram layers expose this call under "messages"; older ones under "channels".
        request = getattr(functions.messages, "CreateForumTopic", None)
        if request is not None:
            result = await client.invoke(request(peer=peer, title=title[:128], random_id=random_id))
        else:
            channel = InputChannel(channel_id=peer.channel_id, access_hash=peer.access_hash)
            result = await client.invoke(
                functions.channels.CreateForumTopic(channel=channel, title=title[:128], random_id=random_id)
            )
        for update in getattr(result, "updates", []):
            message = getattr(update, "message", None)
            if message is not None:
                return message.id
        raise RuntimeError("Telegram did not return the new topic ID")

    async def ensure_topic(self, user) -> Optional[int]:
        """Thread ID of the user's topic, created (with a "user joined" note) on first use."""
        if not self.group_id:
            return None
        async with self.locks[user.id]:
            doc = await self.ctx.db.get_topic(user.id)
            if doc and doc.get("thread_id") and doc.get("group_id") == self.group_id:
                return doc["thread_id"]
            name = user.first_name or "User"
            try:
                thread_id = await self._create_topic(f"{user.id} | {name}")
            except Exception as exc:
                log.error("Could not create a topic for %s: %s", user.id, exc)
                return None
            await self.ctx.db.save_topic(user.id, thread_id, self.group_id)
            handle = f"@{user.username}" if user.username else "—"
            header = (
                f"{heading('🆕', 'User joined')}\n"
                f"👤 <b>{esc(name)}</b>\n🔗 {esc(handle)}\n🆔 <code>{user.id}</code>\n\n"
                "<i>Reply inside this topic to message the user.</i>"
            )
            try:
                await self.ctx.client.send_message(
                    self.group_id, header, reply_to_message_id=thread_id,
                    reply_markup=markup([[btn("🚫 Block user", f"blk:{user.id}")]]),
                )
            except Exception as exc:
                log.error("Could not post the topic header for %s: %s", user.id, exc)
            return thread_id

    async def relay_to_group(self, message) -> bool:
        """Copy a user's private message into their topic."""
        user = message.from_user
        for _ in range(2):  # a second pass recreates a topic an admin deleted
            thread_id = await self.ensure_topic(user)
            if thread_id is None:
                return False
            try:
                await with_retry(lambda: message.copy(self.group_id, reply_to_message_id=thread_id))
                return True
            except Exception as exc:
                log.warning("Relay for %s failed (%s); recreating the topic", user.id, exc)
                await self.ctx.db.drop_topic(user.id)
        return False

    async def relay_to_user(self, message) -> Optional[int]:
        """Copy an admin reply from a topic to its user. Returns the user ID or None."""
        thread_id = message.reply_to_top_message_id or message.reply_to_message_id
        if not thread_id:
            return None
        doc = await self.ctx.db.topic_by_thread(thread_id)
        if not doc:
            return None
        try:
            await with_retry(lambda: message.copy(doc["_id"]))
        except Exception as exc:
            await message.reply_text(f"⚠️ Could not deliver this message: <code>{esc(exc)}</code>")
            return None
        return doc["_id"]
