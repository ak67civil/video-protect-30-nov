"""Remembers channel access hashes so the bot can reach its channels after a restart.

Heroku wipes the disk on every restart and the bot logs in with an in-memory session,
so Telegram's address book of channels is empty at start-up. A private channel cannot be
found by its ID alone: the bot also needs the channel's access hash. The hashes are kept
in MongoDB and loaded again on every start."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Dict, Optional, Set

from pyrogram import filters
from pyrogram.raw import functions
from pyrogram.raw.types import InputChannel

from common import staff_filter
from text import esc

log = logging.getLogger(__name__)
PEER_LOOP_SECONDS = 120
_stored: Dict[int, int] = {}   # chat id -> access hash already saved in this process


def _raw_id(chat_id: int) -> int:
    text = str(chat_id)
    return int(text[4:]) if text.startswith("-100") else abs(int(chat_id))


async def seed(client, chat_id: int, access_hash: int) -> bool:
    """Teach the running client how to reach a channel."""
    try:
        result = await client.invoke(
            functions.channels.GetChannels(id=[InputChannel(channel_id=_raw_id(chat_id), access_hash=access_hash)])
        )
        await client.fetch_peers(result.chats)
        return True
    except Exception as exc:
        log.warning("Could not load channel %s: %s", chat_id, exc)
        return False


async def remember(ctx, chat_id: int) -> Optional[int]:
    """Save the access hash of a channel the bot can currently reach."""
    try:
        peer = await ctx.client.resolve_peer(chat_id)
    except Exception:
        return None
    access_hash = getattr(peer, "access_hash", None)
    if access_hash is None:
        return None
    if _stored.get(chat_id) != access_hash:
        await ctx.db.db["peers"].update_one({"_id": chat_id}, {"$set": {"hash": access_hash}}, upsert=True)
        _stored[chat_id] = access_hash
    return access_hash


async def known_ids(ctx) -> Set[int]:
    ids: Set[int] = set()
    for pair in await ctx.db.list_pairs():
        ids.update((pair["source_id"], pair["target_id"]))
    for group in await ctx.db.list_req_groups():
        ids.update(channel["id"] for channel in group.get("channels", []))
    if ctx.support.group_id:
        ids.add(ctx.support.group_id)
    if ctx.settings.backup_channel_id:
        ids.add(ctx.settings.backup_channel_id)
    return ids


async def load_peers(ctx) -> int:
    """Called once at start-up, before anything is sent."""
    hashes: Dict[int, int] = {}
    for doc in await ctx.db.db["peers"].find().to_list(None):
        hashes[doc["_id"]] = doc["hash"]
    fallback = (os.environ.get("BACKUP_CHANNEL_HASH") or "").strip()
    if ctx.settings.backup_channel_id and fallback.lstrip("-").isdigit():
        hashes.setdefault(ctx.settings.backup_channel_id, int(fallback))
    loaded = 0
    for chat_id, access_hash in hashes.items():
        if await seed(ctx.client, chat_id, access_hash):
            _stored[chat_id] = access_hash
            loaded += 1
    log.info("Loaded %s/%s saved channel addresses", loaded, len(hashes))
    return loaded


async def peer_loop(ctx) -> None:
    """Keep saving the address of every channel the bot works with."""
    while True:
        try:
            for chat_id in await known_ids(ctx):
                await remember(ctx, chat_id)
        except Exception:
            log.exception("Peer loop failed")
        await asyncio.sleep(PEER_LOOP_SECONDS)


def register(client, ctx) -> None:
    staff = staff_filter(ctx)

    @client.on_message(filters.channel, group=-2)
    async def remember_on_post(_, message):
        """Any post seen in a channel the bot works with teaches it that channel's address."""
        if message.chat and message.chat.id in await known_ids(ctx):
            await remember(ctx, message.chat.id)
        message.continue_propagation()

    @client.on_message(filters.private & staff & filters.forwarded, group=3)
    async def remember_forward(_, message):
        chat = getattr(message, "forward_from_chat", None)
        if chat is None:
            return
        access_hash = await remember(ctx, chat.id)
        if access_hash is None or ctx.sessions.get(message.from_user.id):
            return   # unknown channel, or the admin is inside a wizard: stay quiet
        text = f"🔑 <b>Channel remembered</b>\n{esc(chat.title)}\n<code>{chat.id}</code>"
        if chat.id == ctx.settings.backup_channel_id:
            text += (
                "\n\nFor recovery after a total data loss, also add this Heroku Config Var:\n"
                f"<code>BACKUP_CHANNEL_HASH</code> = <code>{access_hash}</code>"
            )
        await message.reply_text(text)
