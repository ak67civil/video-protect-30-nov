"""Channel pairs: the connect wizard, /pairs, index and removal."""
from __future__ import annotations

import logging

from pyrogram import filters

from clock import utcnow
from links import LinkError
from text import esc
from ui import btn, grid, heading, markup, nav_row, page_count
from common import not_command, session_filter, staff_filter
from backup import log_event
from channels import join_link, missing_rights, resolve_channel
from limit_ui import limit_label
from ingest import scan_range

log = logging.getLogger(__name__)
PAGE_SIZE = 6
MAX_BACKFILL = 5000

ASK_SOURCE = (
    f"{heading('🔗', 'Connect channels', 'Step 1 of 2')}\n"
    "Send the <b>source</b> channel (where you upload normal videos and PDFs).\n\n"
    "• Forward any message from it, or\n• send a message link, an @username or the channel ID.\n\n"
    "The bot must be an admin of the channel.  /cancel to stop."
)
ASK_TARGET = (
    f"{heading('🔗', 'Connect channels', 'Step 2 of 2')}\n"
    "✅ Source saved: <b>{source}</b>\n\n"
    "Now send the <b>target</b> channel (where protected posts with the 👁 View button are published).\n"
    "The bot needs the <i>Post messages</i> and <i>Delete messages</i> rights there.  /cancel to stop."
)


def _link_line(label: str, title: str, url) -> str:
    if url:
        return f'{label} <a href="{url}">{esc(title)}</a>\n      <code>{esc(url)}</code>'
    return f"{label} <b>{esc(title)}</b>\n      <i>no join link available</i>"


def index_mode_label(pair: dict) -> str:
    return "Topic + Title" if pair.get("index_mode") == "title" else "Topics only"


def pair_block(pair: dict, number: int) -> str:
    return (
        f"<b>{number:02d}.</b> Pair <code>#{pair['_id']}</code>\n"
        f"{_link_line('📥', pair['source_title'], pair.get('source_link'))}\n"
        f"{_link_line('📤', pair['target_title'], pair.get('target_link'))}\n"
        f"      👁 {pair.get('views', 0)} views · ⏳ {limit_label(pair)}"
    )


async def render_list(ctx, page: int):
    pairs = await ctx.db.list_pairs()
    if not pairs:
        return (
            f"{heading('🔗', 'Channel pairs')}\nNo channels connected yet.\nUse /connect to add your first pair.",
            markup([]),
        )
    pages = page_count(len(pairs), PAGE_SIZE)
    page = min(max(page, 0), pages - 1)
    chunk = pairs[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
    blocks = [pair_block(p, page * PAGE_SIZE + i + 1) for i, p in enumerate(chunk)]
    text = f"{heading('🔗', 'Channel pairs', f'{len(pairs)} connected')}\n\n" + "\n\n".join(blocks)
    buttons = [btn(f"{page * PAGE_SIZE + i + 1:02d}", f"pm:{p['_id']}") for i, p in enumerate(chunk)]
    rows = grid(buttons, 6) + [nav_row("pg", page, pages)]
    return text, markup(rows)


async def render_detail(ctx, pair_id: int):
    pair = await ctx.db.get_pair(pair_id)
    if not pair:
        return "This pair no longer exists.", markup([[btn("⬅️ Back", "pg:0")]])
    counts = await ctx.db.pair_post_counts(pair_id)
    error = f"\n⚠️ Last error: <code>{esc(pair['last_error'])}</code>" if pair.get("last_error") else ""
    text = (
        f"{heading('🔗', f'Pair #{pair_id}')}\n"
        f"{_link_line('📥', pair['source_title'], pair.get('source_link'))}\n"
        f"{_link_line('📤', pair['target_title'], pair.get('target_link'))}\n\n"
        f"✅ Published: <b>{counts.get('published', 0)}</b>\n"
        f"⏳ Waiting: <b>{counts.get('pending', 0)}</b>\n"
        f"❌ Failed: <b>{counts.get('failed', 0)}</b>\n"
        f"👁 Views: <b>{pair.get('views', 0)}</b>\n"
        f"⏳ Daily limit: <b>{limit_label(pair)}</b>\n"
        f"🗂 Index style: <b>{index_mode_label(pair)}</b>\n"
        f"🗓 Added: {ctx.clock.format(pair.get('created_at'))}{error}"
    )
    keyboard = markup([
        [btn("🗂 Rebuild index", f"pi:{pair_id}"), btn("🔁 Retry failed", f"pr:{pair_id}")],
        [btn("⏳ Change limit", f"lm:{pair_id}"), btn("🗂 Index style", f"px:{pair_id}")],
        [btn("🗑 Remove pair", f"pd:{pair_id}")],
        [btn("⬅️ Back to list", "pg:0")],
    ])
    return text, keyboard


def register(client, ctx) -> None:
    staff = staff_filter(ctx)

    @client.on_message(filters.private & filters.command(["connect", "addpair"]) & staff)
    async def connect_cmd(_, message):
        ctx.sessions[message.from_user.id] = {"flow": "connect", "step": "source"}
        await message.reply_text(ASK_SOURCE)

    @client.on_message(filters.private & session_filter(ctx, "connect") & not_command & staff, group=1)
    async def connect_step(_, message):
        session = ctx.sessions[message.from_user.id]
        need_post = session["step"] == "target"
        try:
            chat = await resolve_channel(client, message)
            missing = await missing_rights(client, chat, need_post)
        except LinkError as exc:
            await message.reply_text(f"❌ {esc(exc)}")
            return
        if missing:
            await message.reply_text(
                f"❌ The bot must <b>{' and '.join(missing)}</b> in <b>{esc(chat.title)}</b>.\n"
                "Fix the admin rights and send the channel again."
            )
            return
        info = {"id": chat.id, "title": chat.title, "username": getattr(chat, "username", None)}
        if session["step"] == "source":
            session.update(step="target", source=info)
            await message.reply_text(ASK_TARGET.format(source=esc(chat.title)))
            return
        source = session["source"]
        if source["id"] == info["id"]:
            await message.reply_text("❌ Source and target must be different channels. Send the target channel.")
            return
        if await ctx.db.find_pair(source["id"], info["id"]):
            ctx.sessions.pop(message.from_user.id, None)
            await message.reply_text("ℹ️ These two channels are already connected. See /pairs.")
            return
        source_chat = await client.get_chat(source["id"])
        pair_id = await ctx.db.next_pair_id()
        pair = {
            "_id": pair_id,
            "source_id": source["id"], "source_title": source["title"], "source_username": source["username"],
            "source_link": await join_link(client, source_chat),
            "target_id": info["id"], "target_title": info["title"], "target_username": info["username"],
            "target_link": await join_link(client, chat),
            "created_at": utcnow(), "created_by": message.from_user.id,
            "active": True, "views": 0, "scan_from": 0, "index_ids": [], "daily_limit": 0,
        }
        await ctx.db.insert_pair(pair)
        await ctx.reload_pairs()
        ctx.sessions.pop(message.from_user.id, None)
        await log_event(
            ctx,
            f"🆕 <b>New pair #{pair_id}</b>\n🆔 Pair ID: <code>{pair_id}</code>\n"
            f"📥 Source: {esc(pair['source_title'])}\n      <code>{pair['source_id']}</code> · {esc(pair['source_link'] or 'no link')}\n"
            f"📤 Target: {esc(pair['target_title'])}\n      <code>{pair['target_id']}</code> · {esc(pair['target_link'] or 'no link')}\n"
            f"🗓 {ctx.clock.format(pair['created_at'])}",
        )
        await message.reply_text(
            f"{heading('✅', 'Pair connected')}\n🆔 Pair ID: <code>{pair_id}</code>\n"
            f"{_link_line('📥', pair['source_title'], pair['source_link'])}\n"
            f"{_link_line('📤', pair['target_title'], pair['target_link'])}\n\n"
            "From now on every new video or PDF in the source is published in the target with a 👁 View button.\n\n"
            "⚠️ In the <b>target</b> channel open <i>Manage channel → Restrict saving content</i> and turn it ON, "
            "so the channel posts themselves cannot be forwarded.\n"
            "Keep the source posts in place; use /backfill to import older uploads.\n"
            f"⏳ Daily limit is <b>off</b> for this channel. Change it any time with <code>/limit {pair_id}</code>.",
            reply_markup=markup([[btn("⏳ Set daily limit", f"lm:{pair_id}")]]),
        )

    @client.on_message(filters.private & filters.command("pairs") & staff)
    async def pairs_cmd(_, message):
        text, keyboard = await render_list(ctx, 0)
        await message.reply_text(text, reply_markup=keyboard, disable_web_page_preview=True)

    @client.on_callback_query(filters.regex(r"^pg:(\d+)$") & staff)
    async def pairs_page(_, query):
        text, keyboard = await render_list(ctx, int(query.data.split(":")[1]))
        await query.message.edit_text(text, reply_markup=keyboard, disable_web_page_preview=True)
        await query.answer()

    @client.on_callback_query(filters.regex(r"^pm:(\d+)$") & staff)
    async def pair_detail(_, query):
        text, keyboard = await render_detail(ctx, int(query.data.split(":")[1]))
        await query.message.edit_text(text, reply_markup=keyboard, disable_web_page_preview=True)
        await query.answer()

    async def rebuild_index(pair_id: int) -> str:
        pages = await ctx.indexer.rebuild(pair_id)
        return f"✅ Index rebuilt ({pages} page{'s' if pages != 1 else ''})." if pages else "ℹ️ Nothing to index yet."

    @client.on_callback_query(filters.regex(r"^pi:(\d+)$") & staff)
    async def index_cb(_, query):
        await query.answer("Building the index…")
        result = await rebuild_index(int(query.data.split(":")[1]))
        await query.message.reply_text(result)

    @client.on_message(filters.private & filters.command("index") & staff)
    async def index_cmd(_, message):
        if len(message.command) < 2 or not message.command[1].isdigit():
            await message.reply_text("Usage: <code>/index &lt;pair number&gt;</code>  (see /pairs)")
            return
        await message.reply_text(await rebuild_index(int(message.command[1])))

    @client.on_callback_query(filters.regex(r"^px:(\d+)$") & staff)
    async def index_style_panel(_, query):
        pair_id = int(query.data.split(":")[1])
        pair = await ctx.db.get_pair(pair_id)
        if not pair:
            await query.answer("This pair no longer exists.", show_alert=True)
            return
        title_on = pair.get("index_mode") == "title"
        text = (
            f"{heading('🗂', f'Index style · Pair #{pair_id}')}\n"
            f"Current: <b>{index_mode_label(pair)}</b>\n\n"
            "Applies to captions in the <i>Title: … / Topic: …</i> format.\n\n"
            "📑 <b>Topics only</b> — the index lists just the topic name.\n"
            "🏷 <b>Topic + Title</b> — the topic name, with the first word of the title listed under it."
        )
        keyboard = markup([
            [btn(("✅ " if not title_on else "") + "📑 Topics only", f"pxs:{pair_id}:t"),
             btn(("✅ " if title_on else "") + "🏷 Topic + Title", f"pxs:{pair_id}:w")],
            [btn("⬅️ Back", f"pm:{pair_id}")],
        ])
        await query.message.edit_text(text, reply_markup=keyboard)
        await query.answer()

    @client.on_callback_query(filters.regex(r"^pxs:(\d+):([tw])$") & staff)
    async def index_style_set(_, query):
        _prefix, raw_pair, choice = query.data.split(":")
        pair_id = int(raw_pair)
        if not await ctx.db.get_pair(pair_id):
            await query.answer("This pair no longer exists.", show_alert=True)
            return
        await ctx.db.update_pair(pair_id, {"index_mode": "title" if choice == "w" else "topic"})
        await query.answer("Saved. Rebuilding the index…")
        result = await rebuild_index(pair_id)
        text, keyboard = await render_detail(ctx, pair_id)
        await query.message.edit_text(text, reply_markup=keyboard, disable_web_page_preview=True)
        await query.message.reply_text(result)

    @client.on_callback_query(filters.regex(r"^pr:(\d+)$") & staff)
    async def retry_cb(_, query):
        pair_id = int(query.data.split(":")[1])
        count = await ctx.db.retry_failed(pair_id)
        if count:
            ctx.publisher.notify(pair_id, immediate=True)
        await query.answer(f"{count} post(s) queued again." if count else "No failed posts.", show_alert=True)

    @client.on_callback_query(filters.regex(r"^pd:(\d+)$") & staff)
    async def remove_ask(_, query):
        pair_id = int(query.data.split(":")[1])
        await query.message.edit_text(
            f"{heading('🗑', 'Remove pair?')}\nPair <b>#{pair_id}</b> and its stored posts will be deleted.\n"
            "Posts already published in the target channel stay there, but their 👁 View buttons will stop working.",
            reply_markup=markup([[btn("✅ Yes, remove", f"pdy:{pair_id}"), btn("↩️ Keep", f"pm:{pair_id}")]]),
        )
        await query.answer()

    @client.on_callback_query(filters.regex(r"^pdy:(\d+)$") & staff)
    async def remove_do(_, query):
        pair_id = int(query.data.split(":")[1])
        removed = await ctx.db.delete_pair(pair_id)
        await log_event(ctx, f"🗑 <b>Pair #{pair_id} removed</b> ({removed} stored posts deleted).")
        await ctx.reload_pairs()
        text, keyboard = await render_list(ctx, 0)
        await query.answer(f"Removed pair #{pair_id} ({removed} posts).", show_alert=True)
        await query.message.edit_text(text, reply_markup=keyboard, disable_web_page_preview=True)

    @client.on_message(filters.private & filters.command("backfill") & staff)
    async def backfill_cmd(_, message):
        args = message.command[1:]
        if len(args) != 3 or not all(a.isdigit() for a in args):
            await message.reply_text(
                "Usage: <code>/backfill &lt;pair number&gt; &lt;first message ID&gt; &lt;last message ID&gt;</code>\n"
                "Imports older videos/PDFs from the source channel (message IDs are the numbers at the end "
                "of a message link)."
            )
            return
        pair_id, first, last = map(int, args)
        pair = await ctx.db.get_pair(pair_id)
        if not pair:
            await message.reply_text("❌ No such pair. See /pairs.")
            return
        if first > last or last - first >= MAX_BACKFILL:
            await message.reply_text(f"❌ Use a range of at most {MAX_BACKFILL} messages.")
            return
        status = await message.reply_text("⏳ Reading the source channel…")
        found = await scan_range(ctx, pair, first, last)
        await status.edit_text(f"✅ {found} new video/PDF post(s) queued for publishing.")
