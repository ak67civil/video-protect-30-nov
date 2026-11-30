"""Parsing of t.me links and chat identifiers sent by admins."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional

TME_LINK_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:t|telegram)\.(?:me|dog)/(?P<path>[^\s?#<>()]+)", re.IGNORECASE
)
INVITE_LINK_RE = re.compile(r"(?:t|telegram)\.(?:me|dog)/(?:\+|joinchat)", re.IGNORECASE)
USERNAME_RE = re.compile(r"^@?([A-Za-z][A-Za-z0-9_]{3,31})$")
NUMERIC_ID_RE = re.compile(r"^-?\d{5,15}$")
RESERVED = {
    "joinchat", "addstickers", "addemoji", "share", "proxy", "socks", "setlanguage",
    "login", "addtheme", "boost", "invoice", "m", "iv", "i", "b",
}
MAX_LINKS = 20


class LinkError(Exception):
    """A link or ID could not be used. The text is safe to show to the admin."""


@dataclass
class LinkRef:
    chat_id: Optional[int] = None
    username: Optional[str] = None
    message_id: Optional[int] = None

    @property
    def target(self):
        return self.chat_id if self.chat_id is not None else self.username


def parse_links(text: str) -> List[LinkRef]:
    """Find t.me links: t.me/c/<id>/<msg>, t.me/<name>/<msg>, t.me/<name>."""
    refs: List[LinkRef] = []
    for match in TME_LINK_RE.finditer(text or ""):
        parts = [p for p in match.group("path").rstrip(".,;:!").split("/") if p]
        if parts and parts[0].lower() == "s":
            parts = parts[1:]
        if not parts:
            continue
        if parts[0].lower() == "c":
            if len(parts) >= 2 and parts[1].isdigit():
                msg = int(parts[-1]) if len(parts) > 2 and parts[-1].isdigit() else None
                refs.append(LinkRef(chat_id=int(f"-100{parts[1]}"), message_id=msg))
        elif USERNAME_RE.match(parts[0]) and parts[0].lower() not in RESERVED:
            msg = int(parts[-1]) if len(parts) > 1 and parts[-1].isdigit() else None
            refs.append(LinkRef(username=parts[0], message_id=msg))
    return refs[:MAX_LINKS]


def parse_chat_reference(text: str) -> Optional[LinkRef]:
    """Accept a message link, channel link, @username or numeric ID."""
    text = (text or "").strip()
    if not text:
        return None
    if INVITE_LINK_RE.search(text):
        raise LinkError(
            "Invite links cannot be used. Forward any message from the channel, "
            "or send the link of one of its messages."
        )
    refs = parse_links(text)
    if refs:
        return refs[0]
    if NUMERIC_ID_RE.match(text):
        value = int(text)
        if value > 0:
            value = int(f"-100{value}")
        return LinkRef(chat_id=value)
    match = USERNAME_RE.match(text)
    if match:
        return LinkRef(username=match.group(1))
    return None
