"""MongoDB access layer (Motor). Every query in the bot lives here."""
from __future__ import annotations

import gzip
import json
import logging
from datetime import datetime, timedelta
from typing import AsyncIterator, Dict, List, Optional

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ASCENDING, DESCENDING, ReturnDocument, UpdateOne
from pymongo.errors import BulkWriteError, DuplicateKeyError

from clock import utcnow

log = logging.getLogger(__name__)

BACKUP_COLLECTIONS = ("pairs", "admins", "users", "viewstats", "topics", "settings", "counters", "posts", "req_groups")


class Database:
    def __init__(self, uri: str, name: str):
        self.client = AsyncIOMotorClient(uri, serverSelectionTimeoutMS=20000)
        self.db = self.client[name]
        self.users = self.db["users"]
        self.admins = self.db["admins"]
        self.pairs = self.db["pairs"]
        self.posts = self.db["posts"]
        self.views = self.db["views"]
        self.viewstats = self.db["viewstats"]
        self.daily = self.db["daily"]
        self.topics = self.db["topics"]
        self.settings = self.db["settings"]
        self.counters = self.db["counters"]
        self.req_groups = self.db["req_groups"]
        self.join_requests = self.db["join_requests"]

    async def init(self) -> None:
        await self.client.admin.command("ping")
        await self.posts.create_index([("pair", ASCENDING), ("status", ASCENDING), ("msg_id", ASCENDING)])
        await self.posts.create_index([("pair", ASCENDING), ("target_msg_id", ASCENDING)])
        await self.views.create_index([("at", ASCENDING)])
        await self.views.create_index([("user", ASCENDING), ("at", DESCENDING)])
        await self.users.create_index([("joined_at", ASCENDING)])
        await self.users.create_index([("views", DESCENDING)])
        await self.topics.create_index([("thread_id", ASCENDING)])
        await self.pairs.create_index([("source_id", ASCENDING)])
        await self.daily.create_index([("day", ASCENDING)])
        await self.join_requests.create_index([("chat_id", ASCENDING)])

    # ---------------------------------------------------------------- settings
    async def get_setting(self, key: str, default=None):
        doc = await self.settings.find_one({"_id": key})
        return doc["value"] if doc and "value" in doc else default

    async def set_setting(self, key: str, value) -> None:
        await self.settings.update_one({"_id": key}, {"$set": {"value": value}}, upsert=True)

    # ------------------------------------------------------------------ admins
    async def list_admins(self) -> List[dict]:
        return await self.admins.find().sort("added_at", ASCENDING).to_list(None)

    async def add_admin(self, user_id: int, added_by: int) -> bool:
        res = await self.admins.update_one(
            {"_id": user_id}, {"$setOnInsert": {"added_by": added_by, "added_at": utcnow()}}, upsert=True
        )
        return res.upserted_id is not None

    async def remove_admin(self, user_id: int) -> bool:
        return (await self.admins.delete_one({"_id": user_id})).deleted_count > 0

    # ------------------------------------------------------------------- users
    async def upsert_user(self, user_id: int, name: str, username: Optional[str]) -> bool:
        """Create or refresh a user. Returns True when the user is new."""
        res = await self.users.update_one(
            {"_id": user_id},
            {
                "$set": {"name": name, "username": username or "", "last_seen": utcnow(), "unreachable": False},
                "$setOnInsert": {"joined_at": utcnow(), "views": 0, "banned": False},
            },
            upsert=True,
        )
        return res.upserted_id is not None

    async def get_user(self, user_id: int) -> Optional[dict]:
        return await self.users.find_one({"_id": user_id})

    async def set_banned(self, user_id: int, banned: bool) -> None:
        await self.users.update_one({"_id": user_id}, {"$set": {"banned": banned}}, upsert=True)

    async def mark_unreachable(self, user_id: int) -> None:
        await self.users.update_one({"_id": user_id}, {"$set": {"unreachable": True}})

    async def broadcast_ids(self) -> AsyncIterator[int]:
        cursor = self.users.find({"banned": {"$ne": True}, "unreachable": {"$ne": True}}, {"_id": 1})
        async for doc in cursor:
            yield doc["_id"]

    async def export_users(self) -> AsyncIterator[dict]:
        async for doc in self.users.find().sort("joined_at", ASCENDING):
            yield doc

    # ------------------------------------------------------------------- pairs
    async def next_pair_id(self) -> int:
        doc = await self.counters.find_one_and_update(
            {"_id": "pair"}, {"$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER
        )
        return doc["seq"]

    async def insert_pair(self, doc: dict) -> None:
        await self.pairs.insert_one(doc)

    async def list_pairs(self) -> List[dict]:
        return await self.pairs.find().sort("_id", ASCENDING).to_list(None)

    async def get_pair(self, pair_id: int) -> Optional[dict]:
        return await self.pairs.find_one({"_id": pair_id})

    async def find_pair(self, source_id: int, target_id: int) -> Optional[dict]:
        return await self.pairs.find_one({"source_id": source_id, "target_id": target_id})

    async def update_pair(self, pair_id: int, fields: dict) -> None:
        await self.pairs.update_one({"_id": pair_id}, {"$set": fields})

    async def raise_scan_mark(self, pair_id: int, msg_id: int) -> None:
        await self.pairs.update_one({"_id": pair_id}, {"$max": {"scan_from": msg_id}})

    async def delete_pair(self, pair_id: int) -> int:
        removed = (await self.posts.delete_many({"pair": pair_id})).deleted_count
        await self.pairs.delete_one({"_id": pair_id})
        await self.viewstats.delete_many({"pair": pair_id})
        return removed

    # ------------------------------------------------------------------- posts
    async def insert_posts(self, docs: List[dict]) -> int:
        """Insert posts that do not exist yet (idempotent). Returns how many were new."""
        if not docs:
            return 0
        ops = [UpdateOne({"_id": d["_id"]}, {"$setOnInsert": d}, upsert=True) for d in docs]
        res = await self.posts.bulk_write(ops, ordered=False)
        return res.upserted_count

    async def get_post(self, post_id: str) -> Optional[dict]:
        return await self.posts.find_one({"_id": post_id})

    async def pending_posts(self, pair_id: int, limit: int = 500) -> List[dict]:
        return await self.posts.find({"pair": pair_id, "status": "pending"}).sort("msg_id", ASCENDING).limit(limit).to_list(None)

    async def count_pending(self, pair_id: int) -> int:
        return await self.posts.count_documents({"pair": pair_id, "status": "pending"})

    async def mark_published(self, post_id: str, target_msg_id: int) -> None:
        await self.posts.update_one(
            {"_id": post_id},
            {"$set": {"status": "published", "target_msg_id": target_msg_id, "published_at": utcnow()}},
        )

    async def mark_failed(self, post_id: str, reason: str) -> None:
        await self.posts.update_one({"_id": post_id}, {"$set": {"status": "failed", "error": reason[:200]}})

    async def retry_failed(self, pair_id: int) -> int:
        res = await self.posts.update_many({"pair": pair_id, "status": "failed"}, {"$set": {"status": "pending"}})
        return res.modified_count

    async def published_posts(self, pair_id: int) -> List[dict]:
        cursor = self.posts.find(
            {"pair": pair_id, "status": "published", "kind": {"$ne": "image"}},   # photos are not indexed
            {"target_msg_id": 1, "section": 1, "caption": 1},
        ).sort("target_msg_id", ASCENDING)
        return await cursor.to_list(None)

    async def pair_post_counts(self, pair_id: int) -> Dict[str, int]:
        out: Dict[str, int] = {}
        async for row in self.posts.aggregate(
            [{"$match": {"pair": pair_id}}, {"$group": {"_id": "$status", "n": {"$sum": 1}}}]
        ):
            out[row["_id"]] = row["n"]
        return out

    # ------------------------------------------------------------ daily limits
    async def claim_slot(self, user_id: int, day: str, pair_id: int, post_id: str, limit: int) -> str:
        """Atomically take one of the user's daily slots for one channel (pair).

        Returns "again" (already opened today, free), "ok" (slot taken) or "limit"."""
        key = f"{user_id}:{day}:{pair_id}"
        try:  # make sure today's record exists; a parallel tap may create it first
            await self.daily.update_one(
                {"_id": key},
                {"$setOnInsert": {"user": user_id, "day": day, "pair": pair_id, "taps_over": 0, "items": []}},
                upsert=True,
            )
        except DuplicateKeyError:
            pass
        doc = await self.daily.find_one({"_id": key}, {"items": 1})
        if doc and post_id in doc.get("items", []):
            return "again"
        # "items.<limit-1>" does not exist  <=>  fewer than `limit` items are stored
        result = await self.daily.update_one(
            {"_id": key, "items": {"$ne": post_id}, f"items.{limit - 1}": {"$exists": False}},
            {"$addToSet": {"items": post_id}},
        )
        return "ok" if result.modified_count else "limit"

    async def release_slot(self, user_id: int, day: str, pair_id: int, post_id: str) -> None:
        await self.daily.update_one({"_id": f"{user_id}:{day}:{pair_id}"}, {"$pull": {"items": post_id}})

    async def count_over_limit_tap(self, user_id: int, day: str, pair_id: int) -> int:
        doc = await self.daily.find_one_and_update(
            {"_id": f"{user_id}:{day}:{pair_id}"}, {"$inc": {"taps_over": 1}}, return_document=ReturnDocument.AFTER
        )
        return int(doc.get("taps_over", 0)) if doc else 0

    async def migrate_pair_limits(self, default: int) -> int:
        """One-time step: pairs created before per-channel limits get the old global value."""
        res = await self.pairs.update_many({"daily_limit": {"$exists": False}}, {"$set": {"daily_limit": default}})
        return res.modified_count

    # ------------------------------------------------------------------- views
    async def log_view(self, user_id: int, post: dict, day: str) -> None:
        now = utcnow()
        await self.views.insert_one(
            {"user": user_id, "post": post["_id"], "pair": post["pair"], "day": day, "at": now}
        )
        await self.viewstats.update_one(
            {"_id": f"{user_id}:{post['pair']}"},
            {"$inc": {"count": 1}, "$set": {"last": now}, "$setOnInsert": {"user": user_id, "pair": post["pair"]}},
            upsert=True,
        )
        await self.users.update_one({"_id": user_id}, {"$inc": {"views": 1}, "$set": {"last_view": now}})
        await self.posts.update_one({"_id": post["_id"]}, {"$inc": {"views": 1}})
        await self.pairs.update_one({"_id": post["pair"]}, {"$inc": {"views": 1}})

    async def purge_old(self, retention_days: int, keep_day: str) -> int:
        cutoff = utcnow() - timedelta(days=retention_days)
        removed = (await self.views.delete_many({"at": {"$lt": cutoff}})).deleted_count
        await self.daily.delete_many({"day": {"$lt": keep_day}})
        return removed

    # ------------------------------------------------------------------- stats
    async def overview(self, day_start: datetime, day: str) -> dict:
        total_users = await self.users.count_documents({})
        new_today = await self.users.count_documents({"joined_at": {"$gte": day_start}})
        banned = await self.users.count_documents({"banned": True})
        views_total = 0
        async for row in self.users.aggregate([{"$group": {"_id": None, "v": {"$sum": "$views"}}}]):
            views_total = row["v"]
        views_today = await self.views.count_documents({"at": {"$gte": day_start}})
        active_today = 0
        async for row in self.views.aggregate(
            [{"$match": {"at": {"$gte": day_start}}}, {"$group": {"_id": "$user"}}, {"$count": "n"}]
        ):
            active_today = row["n"]
        return {
            "users": total_users, "new_today": new_today, "banned": banned,
            "views_total": views_total, "views_today": views_today, "active_today": active_today,
        }

    async def top_users(self, limit: int = 10) -> List[dict]:
        return await self.users.find({"views": {"$gt": 0}}).sort("views", DESCENDING).limit(limit).to_list(None)

    async def user_breakdown(self, user_id: int) -> List[dict]:
        return await self.viewstats.find({"user": user_id}).sort("count", DESCENDING).to_list(None)

    async def recent_views(self, user_id: int, limit: int = 5) -> List[dict]:
        return await self.views.find({"user": user_id}).sort("at", DESCENDING).limit(limit).to_list(None)

    # ------------------------------------------------------------------ topics
    async def get_topic(self, user_id: int) -> Optional[dict]:
        return await self.topics.find_one({"_id": user_id})

    async def topic_by_thread(self, thread_id: int) -> Optional[dict]:
        return await self.topics.find_one({"thread_id": thread_id})

    async def save_topic(self, user_id: int, thread_id: int, group_id: int) -> None:
        await self.topics.update_one(
            {"_id": user_id}, {"$set": {"thread_id": thread_id, "group_id": group_id}}, upsert=True
        )

    async def drop_topic(self, user_id: int) -> None:
        await self.topics.delete_one({"_id": user_id})

    # ------------------------------------------------------ join-request groups
    async def list_req_groups(self) -> List[dict]:
        return await self.req_groups.find().sort("_id", ASCENDING).to_list(None)

    async def get_req_group(self, group_id: int) -> Optional[dict]:
        return await self.req_groups.find_one({"_id": group_id})

    async def create_req_group(self, name: str, created_by: int) -> dict:
        doc = await self.counters.find_one_and_update(
            {"_id": "req_group"}, {"$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER
        )
        group = {"_id": doc["seq"], "name": name, "channels": [], "created_by": created_by, "created_at": utcnow()}
        await self.req_groups.insert_one(group)
        return group

    async def rename_req_group(self, group_id: int, name: str) -> None:
        await self.req_groups.update_one({"_id": group_id}, {"$set": {"name": name}})

    async def delete_req_group(self, group_id: int) -> None:
        await self.req_groups.delete_one({"_id": group_id})

    async def add_req_channel(self, group_id: int, channel: dict) -> None:
        await self.req_groups.update_one({"_id": group_id}, {"$push": {"channels": channel}})

    async def set_req_channel_link(self, group_id: int, channel_id: int, link: str) -> None:
        await self.req_groups.update_one(
            {"_id": group_id, "channels.id": channel_id}, {"$set": {"channels.$.link": link}}
        )

    async def remove_req_channel(self, group_id: int, channel_id: int) -> None:
        await self.req_groups.update_one({"_id": group_id}, {"$pull": {"channels": {"id": channel_id}}})

    async def save_join_request(self, record: dict) -> None:
        key = f"{record['chat_id']}_{record['user_id']}"
        await self.join_requests.update_one({"_id": key}, {"$set": {**record, "_id": key}}, upsert=True)

    async def get_join_request(self, chat_id: int, user_id: int) -> Optional[dict]:
        return await self.join_requests.find_one({"_id": f"{chat_id}_{user_id}"})

    async def delete_join_request(self, chat_id: int, user_id: int) -> None:
        await self.join_requests.delete_one({"_id": f"{chat_id}_{user_id}"})

    async def count_join_requests(self, chat_id: int) -> int:
        return await self.join_requests.count_documents({"chat_id": chat_id})

    # ------------------------------------------------------------------ backup
    async def dump(self) -> bytes:
        payload: Dict[str, list] = {}
        for name in BACKUP_COLLECTIONS:
            payload[name] = [doc async for doc in self.db[name].find()]
        raw = json.dumps(payload, default=_encode, ensure_ascii=False).encode()
        return gzip.compress(raw)

    async def restore(self, data: bytes) -> Dict[str, int]:
        payload = json.loads(gzip.decompress(data).decode(), object_hook=_decode)
        counts: Dict[str, int] = {}
        for name in BACKUP_COLLECTIONS:
            docs = payload.get(name) or []
            counts[name] = len(docs)
            for start in range(0, len(docs), 1000):
                ops = [UpdateOne({"_id": d["_id"]}, {"$set": d}, upsert=True) for d in docs[start : start + 1000]]
                try:
                    await self.db[name].bulk_write(ops, ordered=False)
                except BulkWriteError as exc:
                    log.warning("Restore of %s had errors: %s", name, exc.details.get("writeErrors", [])[:1])
        return counts


def _encode(value):
    if isinstance(value, datetime):
        return {"$dt": value.isoformat()}
    raise TypeError(f"Cannot serialise {type(value)!r}")


def _decode(obj):
    if "$dt" in obj and len(obj) == 1:
        return datetime.fromisoformat(obj["$dt"])
    return obj
