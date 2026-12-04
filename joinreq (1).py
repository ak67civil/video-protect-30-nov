"""/accept_req: named groups of channels, and approving join requests in a whole group at once.

An admin builds a group (for example four channels of one course). Later, to let a user in, the admin
picks the group and sends the user's ID: the bot approves that user's pending join request in every
channel of the group where a request is waiting, and reports what happened in each channel."""
from __future__ import annotations

import logging
import re
from typing import Dict, List, Optional, Tuple

from pyrogram import filters
from pyrogram.raw import functions, types

from channels import resolve_channel
from common import not_command, session_filter, staff_filter
from links import LinkError
from peers import remember
from text import clean, esc
from tg import error_name, with_retry
from ui import btn, heading, link_btn, markup

log = logging.getLogger(__name__)

MAX_IDS = 100              # user IDs accepted in one message
MESSAGE_LIMIT = 3800
NAME_MAX = 40
ID_RE = re.compile(r"(?<!\d)\d{5,15}(?!\d)")

APPROVED, NO_REQUEST, FAILED = "approved", "none", "failed"
REASONS = {
    "ChatAdminRequired": "the bot is not an admin here, or lacks the “Invite users” right",
    "ChannelPrivate": "the bot cannot access this channel (removed from it?)",
    "ChannelInvalid": "the bot cannot access this channel — add it again",
    "PeerIdInvalid": "the bot cannot access this channel — add it again",
    "UserAlreadyParticipant": "the user is already a member",
}


def reason_for(exc: BaseException) -> str:
    name = error_name(exc)
    return REASONS.get(name) or f"{name}: {str(exc)[:120]}"


# ---------------------------------------------------------------- telegram calls
# A bot cannot list the pending join requests of a channel (Telegram answers BOT_METHOD_INVALID).
# It is told about each request the moment it is sent, so the bot records them in the database and
# approves from that record later.
def record_from_update(update, users) -> Optional[dict]:
    """Turn Telegram's "user asked to join" update into a stored record (None for any other update)."""
    if type(update).__name__ != "UpdateBotChatInviteRequester":
        return None
    user = (users or {}).get(update.user_id)
    channel_id = getattr(update.peer, "channel_id", None)
    if user is None or channel_id is None:
        return None
    return {
        "chat_id": int(f"-100{channel_id}"),
        "user_id": update.user_id,
        "hash": getattr(user, "access_hash", 0),
        "name": " ".join(filter(None, [getattr(user, "first_name", ""), getattr(user, "last_name", "")])).strip(),
        "date": getattr(update, "date", 0),
    }


async def approve_request(client, chat_id: int, user_id: int, access_hash: int) -> None:
    peer = await client.resolve_peer(chat_id)
    await with_retry(
        lambda: client.invoke(functions.messages.HideChatJoinRequest(
            peer=peer, user_id=types.InputUser(user_id=user_id, access_hash=access_hash), approved=True,
        ))
    )


Outcome = Tuple[dict, str, str]     # (channel, status, detail)


async def approve_in_group(ctx, group: dict, user_ids: List[int]) -> Dict[int, List[Outcome]]:
    """Approve every given user in every channel of the group where the bot has recorded a request."""
    results: Dict[int, List[Outcome]] = {uid: [] for uid in user_ids}
    for channel in group.get("channels", []):
        for uid in user_ids:
            record = await ctx.db.get_join_request(channel["id"], uid)
            if record is None:
                results[uid].append((channel, NO_REQUEST, ""))
                continue
            try:
                await approve_request(ctx.client, channel["id"], uid, record["hash"])
                await ctx.db.delete_join_request(channel["id"], uid)
                results[uid].append((channel, APPROVED, ""))
            except Exception as exc:
                if error_name(exc) in ("HideRequesterMissing", "UserNotParticipant", "UserAlreadyParticipant"):
                    await ctx.db.delete_join_request(channel["id"], uid)    # handled elsewhere already
                    results[uid].append((channel, NO_REQUEST, ""))
                else:
                    results[uid].append((channel, FAILED, reason_for(exc)))
    return results


# --------------------------------------------------------------------- rendering
def render_report(group: dict, results: Dict[int, List[Outcome]]) -> List[str]:
    """The result as one or more messages, each within Telegram's length limit."""
    total_channels = len(group.get("channels", []))
    approved_users = sum(1 for outcomes in results.values() if any(o[1] == APPROVED for o in outcomes))
    head = (
        f"{heading('✅', 'Join requests', esc(group['name']))}\n"
        f"Users checked: <b>{len(results)}</b> · approved in at least one channel: <b>{approved_users}</b>\n"
        f"Channels in group: <b>{total_channels}</b>"
    )
    blocks: List[str] = []
    for uid, outcomes in results.items():
        done = sum(1 for o in outcomes if o[1] == APPROVED)
        lines = [f"👤 <code>{uid}</code> — approved in <b>{done}</b> of {len(outcomes)}"]
        for channel, status, detail in outcomes:
            title = esc(channel.get("title", channel["id"]))
            if status == APPROVED:
                lines.append(f"   ✅ {title}")
            elif status == NO_REQUEST:
                lines.append(f"   ➖ {title} — no request recorded")
            else:
                lines.append(f"   ❌ {title} — {esc(detail)}")
        blocks.append("\n".join(lines))
    blocks.append(
        "<i>The bot records a request when the user sends it. A request sent before this feature was "
        "switched on cannot be seen: ask that user to cancel and send the request again.</i>"
    )
    messages: List[str] = []
    buffer = head
    for block in blocks:
        if len(buffer) + len(block) + 2 > MESSAGE_LIMIT:
            messages.append(buffer)
            buffer = block
        else:
            buffer += "\n\n" + block
    messages.append(buffer)
    return messages


async def request_links(ctx, group: dict) -> List[Tuple[dict, Optional[str], str]]:
    """A join-request link for every channel of the group: (channel, link or None, error).

    Links are created once (they ask the user to request access, which the bot then approves) and
    stored, so the same link is reused every time."""
    out: List[Tuple[dict, Optional[str], str]] = []
    for channel in group.get("channels", []):
        link = channel.get("link")
        if link:
            out.append((channel, link, ""))
            continue
        try:
            created = await with_retry(lambda channel=channel: ctx.client.create_chat_invite_link(
                channel["id"], name=group["name"][:32], creates_join_request=True))
            link = created.invite_link
            await ctx.db.set_req_channel_link(group["_id"], channel["id"], link)
            channel["link"] = link
            out.append((channel, link, ""))
        except Exception as exc:
            out.append((channel, None, reason_for(exc)))
    return out


def render_links(group: dict, links: List[Tuple[dict, Optional[str], str]]) -> Tuple[str, List[List]]:
    """The links as one message (name + link for every channel) and one URL button per channel."""
    lines = [heading("🔗", "Request links", esc(group["name"])),
             "Tap a channel name to open its link. Users who open it send a join request, "
             "which you then approve with <b>Approve user</b>.\n"]
    rows = []
    for number, (channel, link, error) in enumerate(links, start=1):
        title = esc(channel.get("title", channel["id"]))
        if link:
            lines.append(f'{number}. <a href="{link}">{title}</a>\n<code>{link}</code>')
            rows.append([link_btn(f"🔗 {channel.get('title', channel['id'])}"[:60], link)])
        else:
            lines.append(f"{number}. ❌ {title} — {esc(error)}")
    return "\n".join(lines), rows


def parse_user_ids(text: str) -> List[int]:
    seen: Dict[int, None] = {}
    for raw in ID_RE.findall(text or ""):
        seen.setdefault(int(raw), None)
    return list(seen)[:MAX_IDS]


def group_text(group: dict, pending: Optional[Dict[int, int]] = None) -> str:
    channels = group.get("channels", [])
    lines = [heading("📂", esc(group["name"]), f"{len(channels)} channel(s)")]
    if channels:
        for i, c in enumerate(channels, start=1):
            waiting = (pending or {}).get(c["id"])
            lines.append(f"{i}. {esc(c['title'])}" + (f" · ⏳ {waiting} waiting" if waiting else ""))
    else:
        lines.append("No channels yet. Tap <b>Add channel</b> to start.")
    lines.append("\n<b>Request links</b> gives every channel's join link with its name.")
    lines.append("<b>Add channel</b> can be used again at any time to add more channels to this group.")
    lines.append("To let a user in, tap <b>Approve user</b> and send the user ID.")
    return "\n".join(lines)


def group_keyboard(group: dict):
    gid = group["_id"]
    return markup([
        [btn("✅ Approve user", f"ar:go:{gid}"), btn("🔗 Request links", f"ar:lk:{gid}")],
        [btn("➕ Add channel", f"ar:add:{gid}"), btn("➖ Remove channel", f"ar:rm:{gid}")],
        [btn("✏️ Rename", f"ar:rn:{gid}"), btn("🗑 Delete group", f"ar:del:{gid}")],
        [btn("⬅️ All groups", "ar:home")],
    ])


async def home(ctx):
    groups = await ctx.db.list_req_groups()
    lines = [heading("✅", "Join requests", "approve users in a whole group of channels")]
    if groups:
        lines.append("Pick a group, or create a new one.\n")
        lines += [f"▫️ <b>{esc(g['name'])}</b> · {len(g.get('channels', []))} channel(s)" for g in groups]
    else:
        lines.append("No groups yet. Create one, add its channels, then approve users with their ID.")
    rows = [[btn(f"📂 {g['name']}", f"ar:g:{g['_id']}")] for g in groups]
    rows.append([btn("➕ New group", "ar:new")])
    return "\n".join(lines), markup(rows)


async def lacks_invite_right(client, chat) -> Optional[str]:
    """What the bot is missing in the channel to approve join requests (None = nothing missing)."""
    try:
        member = await with_retry(lambda: client.get_chat_member(chat.id, "me"))
    except Exception:
        return "be an admin of the channel"
    privileges = getattr(member, "privileges", None)
    if privileges is None:
        return "be an admin of the channel"
    if not getattr(privileges, "can_invite_users", False):
        return "have the <i>Invite users via link</i> admin right"
    return None


# ------------------------------------------------------------------------ handlers
def register(client, ctx) -> None:
    staff = staff_filter(ctx)

    def start_session(user_id: int, step: str, gid: int = 0) -> None:
        ctx.sessions[user_id] = {"flow": "areq", "step": step, "gid": gid}

    async def show_group(query_or_message, group: dict, edit: bool) -> None:
        pending = {c["id"]: await ctx.db.count_join_requests(c["id"]) for c in group.get("channels", [])}
        text, keyboard = group_text(group, pending), group_keyboard(group)
        if edit:
            await query_or_message.edit_text(text, reply_markup=keyboard)
        else:
            await query_or_message.reply_text(text, reply_markup=keyboard)

    async def name_taken(name: str, except_id: int = 0) -> bool:
        wanted = name.casefold()
        return any(g["name"].casefold() == wanted and g["_id"] != except_id for g in await ctx.db.list_req_groups())

    @client.on_raw_update(group=-3)
    async def record_join_request(_, update, users, chats):
        """Remember every join request the moment a user sends it (see the note above)."""
        record = record_from_update(update, users)
        if record is None:
            return
        try:
            await ctx.db.save_join_request(record)
        except Exception:
            log.exception("Could not store a join request")

    @client.on_message(filters.private & filters.command(["accept_req", "acceptreq"]) & staff)
    async def accept_req_cmd(_, message):
        ctx.sessions.pop(message.from_user.id, None)
        text, keyboard = await home(ctx)
        await message.reply_text(text, reply_markup=keyboard)

    @client.on_callback_query(filters.regex(r"^ar:") & staff)
    async def callbacks(_, query):
        user_id = query.from_user.id
        parts = query.data.split(":")
        action = parts[1]
        gid = int(parts[2]) if len(parts) > 2 and parts[2].lstrip("-").isdigit() else 0

        if action == "home":
            ctx.sessions.pop(user_id, None)
            text, keyboard = await home(ctx)
            await query.message.edit_text(text, reply_markup=keyboard)
            await query.answer()
            return
        if action == "new":
            start_session(user_id, "name")
            await query.message.edit_text(
                f"{heading('➕', 'New group')}\nSend a <b>name</b> for the group (for example <i>Course A</i>).\n/cancel to stop."
            )
            await query.answer()
            return

        group = await ctx.db.get_req_group(gid)
        if not group:
            await query.answer("This group no longer exists.", show_alert=True)
            text, keyboard = await home(ctx)
            await query.message.edit_text(text, reply_markup=keyboard)
            return

        if action == "g":
            ctx.sessions.pop(user_id, None)
            await show_group(query.message, group, edit=True)
        elif action == "add":
            start_session(user_id, "channel", gid)
            await query.message.edit_text(
                f"{heading('➕', 'Add channel', esc(group['name']))}\n"
                "Send the channel: forward any message from it, or send a message link, an @username or the channel ID.\n"
                "The bot must be an admin there with the <i>Invite users via link</i> right.\n\n"
                "You can send several channels one after another. Tap <b>Done</b> when finished.",
                reply_markup=markup([[btn("✅ Done", f"ar:g:{gid}")]]),
            )
        elif action == "rm":
            channels = group.get("channels", [])
            if not channels:
                await query.answer("This group has no channels.", show_alert=True)
                return
            rows = [[btn(f"➖ {c['title']}", f"ar:rc:{gid}:{c['id']}")] for c in channels]
            rows.append([btn("⬅️ Back", f"ar:g:{gid}")])
            await query.message.edit_text(
                f"{heading('➖', 'Remove channel', esc(group['name']))}\nTap the channel to remove from this group.",
                reply_markup=markup(rows),
            )
        elif action == "rc":
            channel_id = int(parts[3])
            await ctx.db.remove_req_channel(gid, channel_id)
            group = await ctx.db.get_req_group(gid)
            await query.answer("Removed.")
            await show_group(query.message, group, edit=True)
            return
        elif action == "rn":
            start_session(user_id, "rename", gid)
            await query.message.edit_text(
                f"{heading('✏️', 'Rename group')}\nCurrent name: <b>{esc(group['name'])}</b>\nSend the new name.  /cancel to stop."
            )
        elif action == "del":
            await query.message.edit_text(
                f"{heading('🗑', 'Delete group?')}\nThe group <b>{esc(group['name'])}</b> will be deleted. "
                "The channels themselves are not touched.",
                reply_markup=markup([[btn("✅ Yes, delete", f"ar:dely:{gid}"), btn("↩️ Keep", f"ar:g:{gid}")]]),
            )
        elif action == "dely":
            await ctx.db.delete_req_group(gid)
            text, keyboard = await home(ctx)
            await query.answer("Group deleted.", show_alert=True)
            await query.message.edit_text(text, reply_markup=keyboard)
            return
        elif action == "lk":
            if not group.get("channels"):
                await query.answer("Add at least one channel to this group first.", show_alert=True)
                return
            await query.answer("Preparing the links…")
            text, rows = render_links(group, await request_links(ctx, group))
            rows.append([btn("⬅️ Back to group", f"ar:g:{gid}")])
            await query.message.reply_text(text, reply_markup=markup(rows), disable_web_page_preview=True)
            return
        elif action == "go":
            if not group.get("channels"):
                await query.answer("Add at least one channel to this group first.", show_alert=True)
                return
            start_session(user_id, "user", gid)
            await query.message.edit_text(
                f"{heading('✅', 'Approve user', esc(group['name']))}\n"
                f"Send the <b>user ID</b> (or several, one per line). The bot approves their join request "
                f"in the {len(group['channels'])} channel(s) of this group, only where it has recorded a request.\n\n"
                "Send more IDs any time, or tap Back.",
                reply_markup=markup([[btn("⬅️ Back", f"ar:g:{gid}")]]),
            )
        await query.answer()

    @client.on_message(filters.private & session_filter(ctx, "areq") & not_command & staff, group=1)
    async def wizard(_, message):
        user_id = message.from_user.id
        session = ctx.sessions[user_id]
        step, gid = session["step"], session.get("gid", 0)
        text = (message.text or "").strip()

        if step in ("name", "rename"):
            name = clean(text)
            if not 2 <= len(name) <= NAME_MAX:
                await message.reply_text(f"❌ Send a name of 2 to {NAME_MAX} characters.")
                return
            if await name_taken(name, gid if step == "rename" else 0):
                await message.reply_text("❌ A group with this name already exists. Send a different name.")
                return
            if step == "name":
                group = await ctx.db.create_req_group(name, user_id)
                start_session(user_id, "channel", group["_id"])
                await message.reply_text(
                    f"✅ Group <b>{esc(name)}</b> created.\nNow send its channels one by one (forward a message, a link, "
                    "@username or ID). The bot must be an admin of each with the <i>Invite users via link</i> right.",
                    reply_markup=markup([[btn("✅ Done", f"ar:g:{group['_id']}")]]),
                )
            else:
                await ctx.db.rename_req_group(gid, name)
                ctx.sessions.pop(user_id, None)
                await show_group(message, await ctx.db.get_req_group(gid), edit=False)
            return

        group = await ctx.db.get_req_group(gid)
        if not group:
            ctx.sessions.pop(user_id, None)
            await message.reply_text("This group no longer exists. Send /accept_req to start again.")
            return

        if step == "channel":
            try:
                chat = await resolve_channel(client, message)
            except LinkError as exc:
                await message.reply_text(f"❌ {esc(exc)}")
                return
            missing = await lacks_invite_right(client, chat)
            if missing:
                await message.reply_text(
                    f"❌ The bot must <b>{missing}</b> in <b>{esc(chat.title)}</b>.\nFix the admin rights and send the channel again."
                )
                return
            if any(c["id"] == chat.id for c in group.get("channels", [])):
                await message.reply_text(f"ℹ️ <b>{esc(chat.title)}</b> is already in this group.")
                return
            await remember(ctx, chat.id)
            await ctx.db.add_req_channel(gid, {"id": chat.id, "title": chat.title})
            count = len(group.get("channels", [])) + 1
            await message.reply_text(
                f"✅ Added <b>{esc(chat.title)}</b> ({count} in this group).\nSend the next channel, or tap Done.",
                reply_markup=markup([[btn("✅ Done", f"ar:g:{gid}")]]),
            )
            return

        if step == "user":
            ids = parse_user_ids(text)
            if not ids:
                await message.reply_text("❌ Send numeric Telegram user IDs, one per line.")
                return
            status = await message.reply_text(
                f"⏳ Approving in {len(group['channels'])} channel(s) for {len(ids)} user(s)…"
            )
            results = await approve_in_group(ctx, group, ids)
            pages = render_report(group, results)
            keyboard = markup([[btn("⬅️ Back to group", f"ar:g:{gid}")]])
            await status.edit_text(pages[0], reply_markup=keyboard if len(pages) == 1 else None)
            for index, page in enumerate(pages[1:], start=2):
                await message.reply_text(page, reply_markup=keyboard if index == len(pages) else None)
