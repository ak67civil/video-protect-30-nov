"""Builds the topic-wise index at the end of a target channel."""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Dict

from captions import build_entries, render_pages
from tg import with_retry

log = logging.getLogger(__name__)


class IndexService:
    def __init__(self, ctx):
        self.ctx = ctx
        self.locks: Dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def rebuild(self, pair_id: int) -> int:
        """Delete the previous index messages and post a fresh index. Returns page count."""
        async with self.locks[pair_id]:
            db, client = self.ctx.db, self.ctx.client
            pair = await db.get_pair(pair_id)
            if not pair:
                return 0
            posts = await db.published_posts(pair_id)
            entries = build_entries(posts, title_mode=pair.get("index_mode") == "title")
            if not entries:
                return 0
            pages = render_pages(entries, pair["target_id"], pair.get("target_username"))
            old = pair.get("index_ids") or []
            if old:
                try:
                    await with_retry(lambda: client.delete_messages(pair["target_id"], old), attempts=2)
                except Exception as exc:
                    log.warning("Could not delete the old index of pair %s: %s", pair_id, exc)
            new_ids = []
            for page in pages:
                sent = await with_retry(
                    lambda page=page: client.send_message(pair["target_id"], page, disable_web_page_preview=True)
                )
                new_ids.append(sent.id)
            await db.update_pair(pair_id, {"index_ids": new_ids})
            return len(pages)
