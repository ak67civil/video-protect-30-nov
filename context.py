"""Shared runtime state passed to every handler and service."""
from __future__ import annotations

import logging
from typing import Dict, List

log = logging.getLogger(__name__)


class Context:
    """Holds the long-lived objects of the bot. Services are attached in main.py."""

    def __init__(self, settings, clock, db, client):
        self.settings = settings
        self.clock = clock
        self.db = db
        self.client = client
        self.bot_username: str = ""
        self.access = None
        self.limits = None
        self.publisher = None
        self.indexer = None
        self.support = None
        self.sessions: Dict[int, dict] = {}          # admin id -> wizard state
        self.pairs_by_source: Dict[int, List[dict]] = {}

    async def reload_pairs(self) -> List[dict]:
        pairs = await self.db.list_pairs()
        index: Dict[int, List[dict]] = {}
        for pair in pairs:
            if pair.get("active", True):
                index.setdefault(pair["source_id"], []).append(pair)
        self.pairs_by_source = index
        return pairs

    async def notify_owner(self, text: str, reply_markup=None) -> None:
        try:
            await self.client.send_message(
                self.settings.owner_id, text, reply_markup=reply_markup, disable_web_page_preview=True
            )
        except Exception as exc:  # the owner may not have started the bot yet
            log.warning("Could not notify the owner: %s", exc)

    def view_link(self, post_id: str) -> str:
        return f"https://t.me/{self.bot_username}?start=v_{post_id}"
