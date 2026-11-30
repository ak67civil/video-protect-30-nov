"""Reusable pieces of the bot's interface."""
from __future__ import annotations

from typing import List, Sequence

from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

DIVIDER = "━━━━━━━━━━━━━━━━━━━━"


def heading(icon: str, title: str, subtitle: str = "") -> str:
    text = f"{icon} <b>{title}</b>\n{DIVIDER}"
    return f"{text}\n<i>{subtitle}</i>" if subtitle else text


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


def link_btn(text: str, url: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, url=url)


def markup(rows: Sequence[Sequence[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([list(row) for row in rows if row])


def grid(buttons: List[InlineKeyboardButton], per_row: int = 4) -> List[List[InlineKeyboardButton]]:
    return [buttons[i : i + per_row] for i in range(0, len(buttons), per_row)]


def page_count(total: int, size: int) -> int:
    return max((total + size - 1) // size, 1)


def nav_row(prefix: str, page: int, pages: int) -> List[InlineKeyboardButton]:
    row: List[InlineKeyboardButton] = []
    if page > 0:
        row.append(btn("⬅️ Prev", f"{prefix}:{page - 1}"))
    if pages > 1:
        row.append(btn(f"{page + 1}/{pages}", "noop"))
    if page < pages - 1:
        row.append(btn("Next ➡️", f"{prefix}:{page + 1}"))
    return row
