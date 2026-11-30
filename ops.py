"""Owner/admin operations: limit, stats, users, broadcast, admins, backup."""
from __future__ import annotations

import asyncio
import csv
import io
import logging

from pyrogram import filters

from text import esc, shorten
from ui import btn, heading, markup
from common import (
    mention, not_command, owner_filter, parse_user_id, session_filter, staff_filter, user_line,
)
from backup import send_backup
from broadcast import progress_text, run_broadcast

log = logging.getLogger(__name__)
LIMIT_CHOICES = (1, 2, 3, 5, 10)


def limit_panel(limit: int):
    current = "Unlimited" if limit <= 0 else f"{limit} per day"
    text = (
        f"{heading('⏳', 'Daily limit')}\n"
        f"Current: <b>{current}</b>\n\n"
        "Each user can open this many <i>different</i> videos/PDFs per day. "
        "Re-opening an item already opened today is free. The day resets at midnight; "
        "owner and admins are never limited.\n\n"
        "Choose a value, or type <code>/limit 4</code>."
    )
    row = [btn(("✅ " if limit == n else "") + str(n), f"lim:{n}") for n in LIMIT_CHOICES]
    return text, markup([row, [btn(("✅ " if limit <= 0 else "") + "Unlimited", "lim:0")]])


def register(client, ctx) -> None:
    staff = staff_filter(ctx)
    owner = owner_filter(ctx)

    @client.on_callback_query(filters.regex(r"^noop$"))
    async def noop(_, query):
        await query.answer()

    # ---------------------------------------------------------------- limit
    @client.on_message(filters.private & filters.command("limit") & staff)
    async def limit_cmd(_, message):
        args = message.command[1:]
        if args:
            word = args[0].lower()
            if word in ("off", "unlimited"):
                await ctx.limits.set_limit(0)
            elif word.isdigit():
                await ctx.limits.set_limit(int(word))
            else:
                await message.reply_text("Usage: <code>/limit 3</code> or <code>/limit off</code>")
                return
        text, keyboard = limit_panel(await ctx.limits.get_limit())
        await message.reply_text(text, reply_markup=keyboard)

    @client.on_callback_query(filters.regex(r"^lim:(\d+)$") & staff)
    async def limit_cb(_, query):
        await ctx.limits.set_limit(int(query.data.split(":")[1]))
        text, keyboard = limit_panel(await ctx.limits.get_limit())
        await query.message.edit_text(text, reply_markup=keyboard)
        await query.answer("Saved")

    # ---------------------------------------------------------------- stats
    @client.on_message(filters.private & filters.command(["stats", "database"]) & staff)
    async def stats_cmd(_, message):
        clock = ctx.clock
        data = await ctx.db.overview(clock.day_start_utc(), clock.today())
        pairs = await ctx.db.list_pairs()
        top = await ctx.db.top_users(5)
        limit = await ctx.limits.get_limit()
        lines = [
            heading("📊", "Statistics", f"Day {clock.today()} · {clock.label}"),
            f"👥 Users: <b>{data['users']}</b>  (new today: <b>{data['new_today']}</b>)",
            f"🟢 Active today: <b>{data['active_today']}</b>",
            f"👁 Views: <b>{data['views_total']}</b>  (today: <b>{data['views_today']}</b>)",
            f"🚫 Blocked: <b>{data['banned']}</b>",
            f"⏳ Daily limit: <b>{'Unlimited' if limit <= 0 else limit}</b>",
        ]
        if pairs:
            lines += ["", "<b>📡 Views by channel</b>"]
            for pair in sorted(pairs, key=lambda p: p.get("views", 0), reverse=True)[:10]:
                lines.append(f"▫️ {esc(shorten(pair['target_title'], 32))} — <b>{pair.get('views', 0)}</b>")
        if top:
            lines += ["", "<b>🏆 Top viewers</b>"]
            for i, doc in enumerate(top, 1):
                lines.append(f"{i}. {mention(doc['_id'], doc.get('name'))} — <b>{doc.get('views', 0)}</b>")
        lines += ["", "/users exports every user as a CSV file · /user &lt;id&gt; shows one user."]
        await message.reply_text("\n".join(lines))

    @client.on_message(filters.private & filters.command("user") & staff)
    async def user_cmd(_, message):
        uid = parse_user_id(message)
        doc = await ctx.db.get_user(uid) if uid else None
        if not doc:
            await message.reply_text("Usage: <code>/user &lt;user id&gt;</code> (the user must have started the bot).")
            return
        pairs = {p["_id"]: p for p in await ctx.db.list_pairs()}
        breakdown = await ctx.db.user_breakdown(uid)
        lines = [
            heading("👤", "User details"),
            user_line(doc),
            f"📅 Joined: {ctx.clock.format(doc.get('joined_at'))}",
            f"🕒 Last seen: {ctx.clock.format(doc.get('last_seen'))}",
            f"👁 Views: <b>{doc.get('views', 0)}</b>",
            f"🚫 Blocked: <b>{'Yes' if doc.get('banned') else 'No'}</b>",
        ]
        if breakdown:
            lines += ["", "<b>Views by channel</b>"]
            for row in breakdown:
                pair = pairs.get(row["pair"])
                title = pair["target_title"] if pair else f"pair #{row['pair']}"
                lines.append(f"▫️ {esc(shorten(title, 32))} — <b>{row['count']}</b>")
        action = btn("✅ Unblock", f"ub:{uid}") if doc.get("banned") else btn("🚫 Block", f"blk:{uid}")
        await message.reply_text("\n".join(lines), reply_markup=markup([[action]]))

    @client.on_message(filters.private & filters.command("users") & staff)
    async def users_cmd(_, message):
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["user_id", "name", "username", "joined_at_utc", "views", "blocked"])
        async for doc in ctx.db.export_users():
            writer.writerow([
                doc["_id"], doc.get("name", ""), doc.get("username", ""),
                doc["joined_at"].isoformat(timespec="seconds") if doc.get("joined_at") else "",
                doc.get("views", 0), bool(doc.get("banned")),
            ])
        data = io.BytesIO(buffer.getvalue().encode("utf-8-sig"))
        data.name = "users.csv"
        await message.reply_document(data, caption="👥 All users who have used the bot.")

    # ---------------------------------------------------------------- block
    @client.on_message(filters.private & filters.command(["block", "unblock"]) & staff)
    async def block_cmd(_, message):
        uid = parse_user_id(message)
        if not uid or ctx.access.is_staff(uid):
            await message.reply_text("Usage: <code>/block &lt;user id&gt;</code> (staff cannot be blocked).")
            return
        banned = message.command[0].lower() == "block"
        await ctx.db.set_banned(uid, banned)
        await message.reply_text(f"{'🚫 Blocked' if banned else '✅ Unblocked'} <code>{uid}</code>.")

    @client.on_callback_query(filters.regex(r"^(blk|ub):(\d+)$") & staff)
    async def block_cb(_, query):
        action, raw = query.data.split(":")
        uid = int(raw)
        if ctx.access.is_staff(uid):
            await query.answer("Staff cannot be blocked.", show_alert=True)
            return
        banned = action == "blk"
        await ctx.db.set_banned(uid, banned)
        await query.answer("User blocked." if banned else "User unblocked.", show_alert=True)
        flip = btn("✅ Unblock", f"ub:{uid}") if banned else btn("🚫 Block", f"blk:{uid}")
        try:
            await query.message.edit_reply_markup(markup([[flip]]))
        except Exception:
            pass

    # ------------------------------------------------------------ broadcast
    @client.on_message(filters.private & filters.command("broadcast") & staff)
    async def broadcast_cmd(_, message):
        ctx.sessions[message.from_user.id] = {"flow": "broadcast"}
        await message.reply_text(
            f"{heading('📣', 'Broadcast')}\nSend the message you want to deliver to <b>all users</b> "
            "(text, photo, video, document — any format).\n/cancel to stop."
        )

    @client.on_message(filters.private & session_filter(ctx, "broadcast") & not_command & staff, group=1)
    async def broadcast_collect(_, message):
        total = await ctx.db.users.count_documents({"banned": {"$ne": True}, "unreachable": {"$ne": True}})
        ctx.sessions[message.from_user.id] = {"flow": "broadcast_confirm", "message": message}
        await message.reply_text(
            f"{heading('📣', 'Confirm broadcast')}\nThis message will be sent to <b>{total}</b> users.",
            reply_markup=markup([[btn("✅ Send now", "bc:go"), btn("✖️ Cancel", "bc:no")]]),
            reply_to_message_id=message.id,
        )

    @client.on_callback_query(filters.regex(r"^bc:(go|no)$") & staff)
    async def broadcast_confirm(_, query):
        session = ctx.sessions.pop(query.from_user.id, None)
        if query.data.endswith("no") or not session or session.get("flow") != "broadcast_confirm":
            await query.message.edit_text("Broadcast cancelled.")
            await query.answer()
            return
        await query.answer("Started")
        status = await query.message.edit_text(progress_text(0, 0, 0, 0))
        asyncio.create_task(run_broadcast(ctx, session["message"], status))

    # --------------------------------------------------------------- admins
    @client.on_message(filters.private & filters.command("add") & owner)
    async def add_admin(_, message):
        uid = parse_user_id(message)
        if not uid or uid <= 0:
            await message.reply_text("Usage: <code>/add &lt;user id&gt;</code>\nThe new admin can use every command except /add, /remove, /backup and /restore.")
            return
        created = await ctx.access.add(uid, message.from_user.id)
        await message.reply_text(
            f"✅ <code>{uid}</code> is now an admin." if created else f"ℹ️ <code>{uid}</code> is already an admin."
        )

    @client.on_message(filters.private & filters.command("remove") & owner)
    async def remove_admin(_, message):
        uid = parse_user_id(message)
        if not uid:
            await message.reply_text("Usage: <code>/remove &lt;user id&gt;</code>")
            return
        removed = await ctx.access.remove(uid)
        await message.reply_text(f"✅ Removed <code>{uid}</code>." if removed else "ℹ️ That user is not an admin.")

    @client.on_message(filters.private & filters.command("admins") & staff)
    async def list_admins(_, message):
        docs = await ctx.db.list_admins()
        lines = [heading("🛡", "Admins"), f"👑 Owner · <code>{ctx.settings.owner_id}</code>"]
        lines += [f"▫️ <code>{doc['_id']}</code> · added {ctx.clock.format(doc.get('added_at'))}" for doc in docs]
        if not docs:
            lines.append("\nNo extra admins. Owner can add one with /add &lt;user id&gt;.")
        await message.reply_text("\n".join(lines))

    # --------------------------------------------------------------- backup
    @client.on_message(filters.private & filters.command("backup") & owner)
    async def backup_cmd(_, message):
        status = await message.reply_text("⏳ Preparing the backup…")
        await send_backup(ctx, message.chat.id)
        channel = ctx.settings.backup_channel_id
        if channel:
            try:
                await send_backup(ctx, channel)
            except Exception as exc:
                await message.reply_text(f"⚠️ Could not post to the backup channel: <code>{esc(exc)}</code>")
        await status.delete()

    @client.on_message(filters.private & filters.command("restore") & owner)
    async def restore_cmd(_, message):
        ctx.sessions[message.from_user.id] = {"flow": "restore"}
        await message.reply_text(
            f"{heading('♻️', 'Restore backup')}\nSend a <code>.json.gz</code> backup file made by /backup. "
            "Existing records with the same ID are overwritten.\n/cancel to stop."
        )

    @client.on_message(filters.private & session_filter(ctx, "restore") & owner, group=1)
    async def restore_file(_, message):
        if not message.document:
            if not (message.text or "").startswith("/"):
                await message.reply_text("Please send the backup file itself.")
            return
        status = await message.reply_text("⏳ Restoring…")
        try:
            data = await message.download(in_memory=True)
            counts = await ctx.db.restore(bytes(data.getbuffer()))
        except Exception as exc:
            await status.edit_text(f"❌ Restore failed: <code>{esc(exc)}</code>")
            return
        ctx.sessions.pop(message.from_user.id, None)
        await ctx.access.load()
        await ctx.support.load()
        await ctx.reload_pairs()
        summary = "\n".join(f"▫️ {name}: {count}" for name, count in counts.items())
        await status.edit_text(f"✅ <b>Restore complete</b>\n{summary}")

    # --------------------------------------------------------------- cancel
    @client.on_message(filters.private & filters.command("cancel") & staff)
    async def cancel_cmd(_, message):
        had = ctx.sessions.pop(message.from_user.id, None)
        await message.reply_text("✖️ Cancelled." if had else "Nothing to cancel.")
