"""Ordered publishing of posts into target channels.

Uploads can reach the bot out of order. Each pair has its own queue: new posts
are collected until the channel has been quiet for ORDER_QUIET_SECONDS (or the
oldest has waited ORDER_MAX_HOLD_SECONDS), then the batch is sorted and posted
one by one. Different pairs run in parallel. When a pair's queue is empty the
topic-wise index is rebuilt at the end of the target channel."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Dict, List, Set

from branding import CAPTION_LIMIT, MESSAGE_LIMIT, fit, with_brand
from text import esc, shorten
from tg import error_name, with_retry
from ui import link_btn, markup

log = logging.getLogger(__name__)

PAIR_LEVEL_ERRORS = {"ChatWriteForbidden", "ChannelPrivate", "ChatAdminRequired", "PeerIdInvalid", "ChannelInvalid"}
HTML_LIMIT = 3500
FALLBACK_TITLE = {"video": "🎬 <b>Video</b>", "video_file": "🎬 <b>Video</b>", "pdf": "📄 <b>PDF</b>"}


def order_posts(posts: List[dict]) -> List[dict]:
    """Sort by the serial number at the start of the caption when every post has
    one, otherwise by upload (message ID) order."""
    if posts and all(p.get("number") is not None for p in posts):
        return sorted(posts, key=lambda p: (p["number"], p["msg_id"]))
    return sorted(posts, key=lambda p: p["msg_id"])


def render_post_text(post: dict, brand: str = "") -> str:
    """The text of a video/PDF post in the target channel, with the brand mark as its last line."""
    html = post.get("html") or ""
    if len(html) > HTML_LIMIT:
        html = esc(shorten(post.get("caption", ""), HTML_LIMIT))
    if not html.strip():
        name = post.get("file_name")
        title = FALLBACK_TITLE.get(post.get("kind"), "📁 <b>File</b>")
        html = f"{title}\n{esc(name)}" if name else title
    if brand:
        return with_brand(html, post.get("caption", ""), brand, MESSAGE_LIMIT)
    return html


def text_chunks(post: dict) -> List[str]:
    """A plain-text post as one or more messages (Telegram allows 4096 characters)."""
    html = post.get("html") or ""
    if 0 < len(html) <= 4000:
        return [html]
    plain = post.get("caption") or ""
    return [esc(plain[i : i + 4000]) for i in range(0, len(plain), 4000)] or [esc(plain)]


class Publisher:
    def __init__(self, ctx):
        self.ctx = ctx
        self.tasks: Dict[int, asyncio.Task] = {}
        self.dirty: Dict[int, bool] = {}
        self.first: Dict[int, float] = {}
        self.last: Dict[int, float] = {}
        self.published_since_index: Set[int] = set()

    def notify(self, pair_id: int, immediate: bool = False) -> None:
        """A post for this pair is waiting. Safe to call repeatedly."""
        settings = self.ctx.settings
        now = time.monotonic()
        if immediate:
            self.first.setdefault(pair_id, now - settings.order_max_hold_seconds)
            self.last[pair_id] = now - settings.order_quiet_seconds
        else:
            self.first.setdefault(pair_id, now)
            self.last[pair_id] = now
        self.dirty[pair_id] = True
        task = self.tasks.get(pair_id)
        if task is None or task.done():
            self.tasks[pair_id] = asyncio.create_task(self._run(pair_id))

    def is_busy(self, pair_id: int) -> bool:
        task = self.tasks.get(pair_id)
        return bool(task and not task.done())

    async def _wait_quiet(self, pair_id: int) -> None:
        quiet = self.ctx.settings.order_quiet_seconds
        hold = self.ctx.settings.order_max_hold_seconds
        while True:
            now = time.monotonic()
            wait = min(quiet - (now - self.last.get(pair_id, now)), hold - (now - self.first.get(pair_id, now)))
            if wait <= 0:
                return
            await asyncio.sleep(min(wait, 2.0))

    async def _run(self, pair_id: int) -> None:
        db = self.ctx.db
        try:
            while True:
                self.dirty[pair_id] = False
                await self._wait_quiet(pair_id)
                self.first.pop(pair_id, None)
                pair = await db.get_pair(pair_id)
                if not pair:
                    return
                while True:
                    posts = await db.pending_posts(pair_id)
                    if not posts:
                        break
                    await self._publish(pair, order_posts(posts))
                if pair_id in self.published_since_index and await db.count_pending(pair_id) == 0:
                    self.published_since_index.discard(pair_id)
                    await self.ctx.indexer.rebuild(pair_id)
                if not self.dirty.get(pair_id):
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Publisher crashed for pair %s", pair_id)
        finally:
            if self.tasks.get(pair_id) is asyncio.current_task():
                self.tasks.pop(pair_id, None)

    async def _publish(self, pair: dict, posts: List[dict]) -> None:
        client, db = self.ctx.client, self.ctx.db
        target = pair["target_id"]
        done, failed, reason = 0, 0, ""
        for index, post in enumerate(posts):
            kind = post.get("kind")
            is_text = kind == "text"
            chunks = text_chunks(post) if is_text else [render_post_text(post, self.ctx.settings.brand)]
            keyboard = None if is_text else markup([[link_btn("👁 View", self.ctx.view_link(post["_id"]))]])
            try:
                sent = None
                if kind == "image":
                    # Photos are posted as they are: a normal photo with its caption and no View button.
                    caption = fit(post.get("html") or "", post.get("caption") or "", CAPTION_LIMIT) or None
                    sent = await with_retry(
                        lambda post=post, caption=caption: client.send_photo(
                            target, post["file_id"], caption=caption, protect_content=True
                        )
                    )
                else:
                    for chunk in chunks:
                        message = await with_retry(
                            lambda chunk=chunk, keyboard=keyboard: client.send_message(
                                target, chunk, reply_markup=keyboard, protect_content=True, disable_web_page_preview=True
                            )
                        )
                        sent = sent or message
            except Exception as exc:
                reason = f"{error_name(exc)}: {exc}"[:200]
                log.error("Pair %s: could not publish %s (%s)", pair["_id"], post["_id"], reason)
                if error_name(exc) in PAIR_LEVEL_ERRORS:
                    for rest in posts[index:]:
                        await db.mark_failed(rest["_id"], reason)
                    failed += len(posts) - index
                    break
                await db.mark_failed(post["_id"], reason)
                failed += 1
                continue
            await db.mark_published(post["_id"], sent.id)
            done += 1
        if done:
            self.published_since_index.add(pair["_id"])
            await db.update_pair(pair["_id"], {"last_published": time.time(), "last_error": ""})
        if failed:
            await db.update_pair(pair["_id"], {"last_error": reason})
            await self.ctx.notify_owner(
                f"⚠️ <b>Publishing problem</b>\n\nPair <b>#{pair['_id']}</b> ({esc(pair.get('target_title', ''))}): "
                f"{failed} post(s) could not be published.\n<code>{esc(reason)}</code>\n\n"
                "Fix the cause (usually bot rights), then use /pairs → Retry failed."
            )
