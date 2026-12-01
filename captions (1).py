"""Caption parsing and index rendering.

A post caption may announce the section (package / subject / topic) it belongs
to. Sections drive the topic-wise index posted at the end of the target channel.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple

from text import clean, fold

DEFAULT_PACKAGE = "General"
INDEX_TITLE = "📂 <b>INDEX</b>"
MESSAGE_LIMIT = 3900
SHOW_TITLE_BRACKETS = False

PACKAGE_RE = re.compile(r"^\s*package\s*[:：]\s*(.+?)\s*$", re.IGNORECASE)
SUBJECT_RE = re.compile(r"^\s*subject\s*name\s*[:：]\s*(.+?)\s*$", re.IGNORECASE)
TOPIC_RE = re.compile(r"^\s*topic\s*name\s*[:：]\s*(.+?)\s*$", re.IGNORECASE)
# "🔖 Topic ➾ GATE Hindi" and "Topic : NUMERICAL METHOD" ("Topic Name:" never matches).
TOPIC_ONLY_RE = re.compile(r"^\W*topic\s*[^\w\s]+\s*(.+?)\s*$", re.IGNORECASE)
# "🏷️ Heat Transfer | ..."
TAG_RE = re.compile(r"^\s*\U0001F3F7️?\s*([^|]+?)\s*(?:\|.*)?$")
# "🎦 Title ➾ (Analog Electronics) Lec-53 ..."; a plain colon title is ignored on purpose.
TITLE_ICON_RE = re.compile(r"^\W*title\s*(?![:：])[^\w\s]+\s*(.+?)\s*$", re.IGNORECASE)
# "Title: Spatial Aptitude Part III.pdf" (plain colon). Only used together with a "Topic:" line.
TITLE_PLAIN_RE = re.compile(r"^\s*title\s*[:：]\s*(.+?)\s*$", re.IGNORECASE)
FIRST_WORD_RE = re.compile(r"[^\W\d_][\w'’-]*")
BRACKET_RE = re.compile(r"\(([^()]+)\)")
LEADING_NUMBER_RE = re.compile(r"^\W*(\d+)(?!\w)")

# (kind, title, topic): kind is "package" or "subject"
Section = Tuple[str, str, Optional[str]]
DEFAULT_SECTION: Section = ("package", DEFAULT_PACKAGE, None)


@dataclass
class IndexEntry:
    kind: str
    title: str
    topic: Optional[str]
    target_msg_id: int


def bracket_title(title: str) -> Optional[str]:
    match = BRACKET_RE.search(title)
    if match and match.group(1).strip():
        inner = clean(match.group(1))
        return f"({inner})" if SHOW_TITLE_BRACKETS else inner
    return None


def first_word(title: str) -> Optional[str]:
    """"Spatial Aptitude Part III.pdf" -> "Spatial". A leading serial number is skipped."""
    match = FIRST_WORD_RE.search(title or "")
    return match.group(0) if match else None


def parse_section(text: str) -> Optional[Section]:
    """Detect the caption format and return (kind, title, topic), or None."""
    subject = topic = package = topic_only = title = tag = plain_title = None
    for raw in (text or "").splitlines():
        line = fold(raw)
        if m := SUBJECT_RE.match(line):
            subject = clean(m.group(1))
        elif m := TOPIC_RE.match(line):
            topic = clean(m.group(1))
        elif m := PACKAGE_RE.match(line):
            package = clean(m.group(1))
        elif m := TOPIC_ONLY_RE.match(line):
            topic_only = clean(m.group(1))
        elif m := TITLE_ICON_RE.match(line):
            title = clean(m.group(1))
        elif m := TITLE_PLAIN_RE.match(line):
            plain_title = clean(m.group(1))
        elif m := TAG_RE.match(line):
            tag = clean(m.group(1))
    if subject:
        return "subject", subject, topic
    if package:
        return "package", package, None
    heading = topic_only or tag
    if heading:
        if title:
            return "subject", heading, bracket_title(title)
        if topic_only and plain_title:
            return "subject_title", heading, first_word(plain_title)
        return "subject", heading, None
    return None


def leading_number(text: str) -> Optional[int]:
    """"662. CLASS 02" -> 662. "2nd Aug ..." has no serial number."""
    match = LEADING_NUMBER_RE.match(fold((text or "")[:80]))
    return int(match.group(1)) if match else None


def build_entries(posts: Iterable[dict], title_mode: bool = False) -> List[IndexEntry]:
    """Turn published posts (in publishing order) into index entries.

    Each post dict needs "target_msg_id" and an optional "section" (and, when
    available, the "caption", which is parsed again so older posts follow the
    current rules). A new entry starts only when the section changes; posts
    without a recognisable caption stay in the current section.

    "Title: ... / Topic: ..." captions give a "subject_title" section: with
    title_mode off only the topic is indexed, with it on the first word of the
    title is listed under the topic."""
    entries: List[IndexEntry] = []
    current: Section = DEFAULT_SECTION
    for post in posts:
        caption = post.get("caption")
        found = parse_section(caption) if caption is not None else post.get("section")
        key: Section = tuple(found) if found else current  # type: ignore[assignment]
        if key[0] == "subject_title":
            key = ("subject", key[1], key[2] if title_mode else None)
        if key[0] == "subject" and key[2] is None and current[:2] == key[:2]:
            key = current
        if key != current or not entries:
            entries.append(IndexEntry(key[0], key[1], key[2], post["target_msg_id"]))
        current = key
    return entries


def message_link(chat_id: int, username: Optional[str], msg_id: int) -> str:
    if username:
        return f"https://t.me/{username}/{msg_id}"
    internal = str(chat_id)
    internal = internal[4:] if internal.startswith("-100") else internal.lstrip("-")
    return f"https://t.me/c/{internal}/{msg_id}"


def render_pages(entries: List[IndexEntry], chat_id: int, username: Optional[str]) -> List[str]:
    """Render entries as Telegram-sized HTML pages, numbered 01, 02 ...

    Subject format: numbered subject followed by its topics.
    Package/topic format: numbered name followed by an Index link.
    A group that spills onto the next page repeats its heading as "(contd.)"."""
    groups: List[Tuple[str, List[str]]] = []
    previous: Optional[Tuple[str, str]] = None
    number = 0
    for entry in entries:
        url = message_link(chat_id, username, entry.target_msg_id)
        index_link = f'📑 <a href="{url}">Index</a>'
        group_key = (entry.kind, entry.title)
        topic_line = f'▫️ <a href="{url}">{html.escape(entry.topic or "")}</a>'
        if entry.kind == "subject" and group_key == previous:
            groups[-1][1].append(topic_line if entry.topic else index_link)
        else:
            number += 1
            heading = f"<b>{number:02d}. {html.escape(entry.title)}</b>"
            groups.append((heading, [topic_line if (entry.kind == "subject" and entry.topic) else index_link]))
        previous = group_key

    pages: List[str] = []
    buffer = INDEX_TITLE
    for heading, lines in groups:
        shown = False
        continued = False
        for line in lines:
            head = f"{heading} <i>(contd.)</i>" if continued else heading
            cost = len(line) + 1 + (0 if shown else len(head) + 2)
            if buffer and len(buffer) + cost > MESSAGE_LIMIT:
                pages.append(buffer)
                buffer, shown, continued = "", False, True
                head = f"{heading} <i>(contd.)</i>"
            if not shown:
                buffer += ("\n\n" if buffer else "") + head
                shown = True
            buffer += "\n" + line
    if buffer:
        pages.append(buffer)
    return pages
