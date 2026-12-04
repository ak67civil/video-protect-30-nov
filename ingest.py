"""Turning source-channel messages into stored posts."""
from __future__ import annotations

import logging
from typing import List, Optional

from captions import leading_number, parse_section
from clock import utcnow
from text import esc
from tg import with_retry

log = logging.getLogger(__name__)
SCAN_CHUNK = 100


def media_of(message) -> Optional[dict]:
    """Return {"kind", "file_id", "file_name"} for a video, PDF or photo message, else None.
    Plain text messages are handled separately in build_post."""
    video = getattr(message, "video", None)
    if video is not None:
        return {"kind": "video", "file_id": video.file_id, "file_name": getattr(video, "file_name", None)}
    document = getattr(message, "document", None)
    if document is not None:
        mime = (getattr(document, "mime_type", None) or "").lower()
        name = getattr(document, "file_name", None) or ""
        if mime == "application/pdf" or name.lower().endswith(".pdf"):
            return {"kind": "pdf", "file_id": document.file_id, "file_name": name}
        if mime.startswith("video/"):
            return {"kind": "video_file", "file_id": document.file_id, "file_name": name}
    photo = getattr(message, "photo", None)
    if photo is not None and getattr(photo, "file_id", None):
        return {"kind": "image", "file_id": photo.file_id, "file_name": None}
    return None


def build_post(pair_id: int, message) -> Optional[dict]:
    media = media_of(message)
    caption = getattr(message, "caption", None)
    if media is None:
        text = getattr(message, "text", None)
        if not text:
            return None
        media = {"kind": "text", "file_id": None, "file_name": None}
        caption = text
    plain = str(caption) if caption else ""
    html = getattr(caption, "html", None) if caption else None
    section = parse_section(plain)
    return {
        "_id": f"{pair_id}_{message.id}",
        "pair": pair_id,
        "msg_id": message.id,
        **media,
        "caption": plain,
        "html": html if html is not None else esc(plain),
        "number": leading_number(plain),
        "section": list(section) if section else None,
        "status": "pending",
        "views": 0,
        "created_at": utcnow(),
    }


async def ingest(ctx, pair: dict, messages: List) -> int:
    """Store the video/PDF messages (idempotent) and wake the publisher."""
    docs = [doc for doc in (build_post(pair["_id"], m) for m in messages) if doc]
    highest = max((m.id for m in messages), default=0)
    new = await ctx.db.insert_posts(docs)
    if highest > pair.get("scan_from", 0):
        pair["scan_from"] = highest
        await ctx.db.raise_scan_mark(pair["_id"], highest)
    if new:
        ctx.publisher.notify(pair["_id"])
    return new


async def scan_range(ctx, pair: dict, first: int, last: int) -> int:
    """Read source messages first..last from Telegram and ingest the new ones."""
    total = 0
    for start in range(first, last + 1, SCAN_CHUNK):
        ids = list(range(start, min(start + SCAN_CHUNK, last + 1)))
        try:
            fetched = await with_retry(lambda ids=ids: ctx.client.get_messages(pair["source_id"], ids))
        except Exception as exc:
            log.warning("Scan of pair %s failed: %s", pair["_id"], exc)
            break
        existing = [m for m in fetched if m and not getattr(m, "empty", False)]
        if existing:
            total += await ingest(ctx, pair, existing)
    return total
