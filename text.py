"""Small text utilities shared by every layer."""
from __future__ import annotations

import html
import unicodedata

# Small-caps lookalikes are not folded by NFKC, so they are mapped explicitly.
SMALL_CAPS = str.maketrans(
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡʏᴢ",
    "abcdefghijklmnopqrstuvwyz",
)
SMALL_CAPS[ord("ғ")] = "f"


def fold(line: str) -> str:
    """Fold fancy fonts (full-width, bold, small caps) to plain text."""
    return unicodedata.normalize("NFKC", line).translate(SMALL_CAPS)


def clean(value: str) -> str:
    """Trim and collapse repeated whitespace."""
    return " ".join(value.split())


def esc(value: object) -> str:
    return html.escape(str(value), quote=False)


def shorten(value: str, limit: int) -> str:
    value = value or ""
    return value if len(value) <= limit else value[: max(limit - 1, 0)].rstrip() + "…"


def plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"
