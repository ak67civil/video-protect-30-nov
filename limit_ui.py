"""Daily limit settings, one limit per channel pair."""
from __future__ import annotations

from pyrogram import filters

from common import staff_filter
from text import esc
from ui import btn, grid, heading, markup

CHOICES = (1, 2, 3, 5, 10)


def limit_label(pair: dict) -> str:
    value = int(pair.get("daily_limit", 0) or 0)
    return "no limit" if value <= 0 else f"{value} per day"


async def overview(ctx):
    pairs = await ctx.db.list_pairs()
    if not pairs:
        return f"{heading('⏳', 'Daily limits')}\nNo channels connected yet. Use /connect first.", markup([])
    lines = [
        heading("⏳", "Daily limits", "one limit for each channel"),
        "Pick a channel to change its limit, or type <code>/limit &lt;pair id&gt;</code>.",
        "",
    ]
    for pair in pairs:
        lines.append(f"<b>#{pair['_id']}</b> · {esc(pair['target_title'])} — <b>{limit_label(pair)}</b>")
    buttons = [btn(f"#{p['_id']}", f"lm:{p['_id']}") for p in pairs]
    return "\n".join(lines), markup(grid(buttons, 5))


async def panel(ctx, pair_id: int):
    pair = await ctx.db.get_pair(pair_id)
    if not pair:
        return f"❌ No pair with ID <code>{pair_id}</code>. See /pairs.", markup([[btn("⬅️ All limits", "lm:all")]])
    current = int(pair.get("daily_limit", 0) or 0)
    text = (
        f"{heading('⏳', f'Limit · Pair #{pair_id}')}\n"
        f"📤 <b>{esc(pair['target_title'])}</b>\n"
        f"Current: <b>{limit_label(pair)}</b>\n\n"
        "Each user can open this many <i>different</i> videos/PDFs per day from this channel. "
        "Re-opening an item already opened today is free. The day resets at midnight; "
        "owner and admins are never limited.\n\n"
        f"Choose a value, or type <code>/limit {pair_id} 4</code>."
    )
    row = [btn(("✅ " if current == n else "") + str(n), f"ls:{pair_id}:{n}") for n in CHOICES]
    keyboard = markup([
        row,
        [btn(("✅ " if current <= 0 else "") + "Unlimited", f"ls:{pair_id}:0")],
        [btn("⬅️ All limits", "lm:all")],
    ])
    return text, keyboard


def register(client, ctx) -> None:
    staff = staff_filter(ctx)

    @client.on_message(filters.private & filters.command("limit") & staff)
    async def limit_cmd(_, message):
        args = message.command[1:]
        if not args:
            text, keyboard = await overview(ctx)
            await message.reply_text(text, reply_markup=keyboard)
            return
        if not args[0].isdigit():
            await message.reply_text(
                "Usage:\n<code>/limit</code> — all channels\n<code>/limit 3</code> — open pair 3\n"
                "<code>/limit 3 2</code> — set pair 3 to 2 per day\n<code>/limit 3 off</code> — no limit"
            )
            return
        pair_id = int(args[0])
        if len(args) > 1 and await ctx.db.get_pair(pair_id):
            value = args[1].lower()
            if value in ("off", "unlimited"):
                await ctx.limits.set_limit(pair_id, 0)
            elif value.isdigit():
                await ctx.limits.set_limit(pair_id, int(value))
        text, keyboard = await panel(ctx, pair_id)
        await message.reply_text(text, reply_markup=keyboard)

    @client.on_callback_query(filters.regex(r"^lm:all$") & staff)
    async def all_cb(_, query):
        text, keyboard = await overview(ctx)
        await query.message.edit_text(text, reply_markup=keyboard)
        await query.answer()

    @client.on_callback_query(filters.regex(r"^lm:(\d+)$") & staff)
    async def open_cb(_, query):
        text, keyboard = await panel(ctx, int(query.data.split(":")[1]))
        await query.message.edit_text(text, reply_markup=keyboard)
        await query.answer()

    @client.on_callback_query(filters.regex(r"^ls:(\d+):(\d+)$") & staff)
    async def set_cb(_, query):
        _prefix, raw_pair, raw_value = query.data.split(":")
        pair_id = int(raw_pair)
        if not await ctx.db.get_pair(pair_id):
            await query.answer("This pair no longer exists.", show_alert=True)
            return
        await ctx.limits.set_limit(pair_id, int(raw_value))
        text, keyboard = await panel(ctx, pair_id)
        await query.message.edit_text(text, reply_markup=keyboard)
        await query.answer("Saved")
