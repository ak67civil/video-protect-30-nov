"""Posts arriving in source channels."""
from __future__ import annotations

import logging

from pyrogram import filters

from ingest import ingest

log = logging.getLogger(__name__)


def register(client, ctx) -> None:
    @client.on_message(filters.channel & (filters.video | filters.document | filters.photo | filters.text), group=-1)
    async def source_post(_, message):
        pairs = ctx.pairs_by_source.get(message.chat.id)
        if not pairs:
            return
        for pair in pairs:
            try:
                await ingest(ctx, pair, [message])
            except Exception:
                log.exception("Could not store post %s of pair %s", message.id, pair["_id"])
