"""The brand mark added to captions, and caption length handling."""
from __future__ import annotations

import html
import re

from text import esc, shorten

TAG_RE = re.compile(r"<[^>]+>")
CAPTION_LIMIT = 1024        # Telegram limit for the caption of a photo, video or document
MESSAGE_LIMIT = 4000        # a text message allows 4096 characters; keep a margin


def visible_length(markup: str) -> int:
    """Length of the text a reader sees (Telegram counts it without the HTML tags)."""
    return len(html.unescape(TAG_RE.sub("", markup or "")))


def fit(html_text: str, plain_text: str, limit: int) -> str:
    """Return the caption unchanged when it fits, otherwise a plain shortened copy."""
    if visible_length(html_text) <= limit:
        return html_text
    return esc(shorten(plain_text or html.unescape(TAG_RE.sub("", html_text)), limit))


def with_brand(html_text: str, plain_text: str, brand: str, limit: int) -> str:
    """Append the brand mark as the last line. The caption is shortened only when it would not fit."""
    brand = (brand or "").strip()
    body = html_text or ""
    if not brand:
        return fit(body, plain_text, limit)
    if brand.lower() in html.unescape(TAG_RE.sub("", body)).lower():
        return fit(body, plain_text, limit)       # never add the mark twice
    line = f"<b>{esc(brand)}</b>"
    room = limit - visible_length(line) - 2
    if body.strip():
        body = fit(body, plain_text, room)
        return f"{body}\n\n{line}"
    return line
