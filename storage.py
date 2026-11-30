"""/database: shows how much of the MongoDB Atlas free tier (512 MB) is used."""
from __future__ import annotations

import logging

from pyrogram import filters

from common import staff_filter
from text import esc
from ui import heading

log = logging.getLogger(__name__)
FREE_TIER_BYTES = 512 * 1024 * 1024
WARN_AT = 0.80
COLLECTIONS = (
    ("users", "👥 Users"), ("posts", "🎬 Posts"), ("views", "👁 View log"),
    ("viewstats", "📊 View counters"), ("daily", "⏳ Daily limits"), ("pairs", "🔗 Pairs"),
)


def megabytes(value: float) -> str:
    return f"{value / (1024 * 1024):.2f} MB"


def bar(fraction: float, width: int = 12) -> str:
    filled = min(max(round(fraction * width), 0), width)
    return "█" * filled + "░" * (width - filled)


def render(stats: dict, counts: dict, retention_days: int) -> str:
    data = float(stats.get("dataSize", 0))
    index = float(stats.get("indexSize", 0))
    used = data + index
    fraction = used / FREE_TIER_BYTES
    lines = [
        heading("🗄", "Database usage", "MongoDB Atlas · free M0 plan"),
        f"{bar(fraction)}  <b>{fraction * 100:.1f}%</b>",
        f"Used: <b>{megabytes(used)}</b> of {megabytes(FREE_TIER_BYTES)}",
        f"Free: <b>{megabytes(max(FREE_TIER_BYTES - used, 0))}</b>",
        "",
        f"▫️ Data: {megabytes(data)}",
        f"▫️ Indexes: {megabytes(index)}",
        "",
        "<b>Records</b>",
    ]
    lines += [f"{label}: <b>{counts.get(name, 0)}</b>" for name, label in COLLECTIONS]
    if fraction >= WARN_AT:
        lines += [
            "",
            "⚠️ <b>Storage is almost full.</b> Lower <code>VIEW_LOG_RETENTION_DAYS</code> in Heroku "
            f"(now {retention_days}) or move to a bigger Atlas plan.",
        ]
    else:
        lines += ["", "✅ Storage is healthy."]
    return "\n".join(lines)


def register(client, ctx) -> None:
    staff = staff_filter(ctx)

    @client.on_message(filters.private & filters.command("database") & staff)
    async def database_cmd(_, message):
        try:
            stats = await ctx.db.db.command("dbStats")
            counts = {}
            for name, _label in COLLECTIONS:
                counts[name] = await ctx.db.db[name].estimated_document_count()
        except Exception as exc:
            log.warning("dbStats failed: %s", exc)
            await message.reply_text(f"⚠️ Could not read the database size.\n<code>{esc(exc)}</code>")
            return
        await message.reply_text(render(stats, counts, ctx.settings.view_log_retention_days))
