import asyncio
import types
import unittest

from stubs import install_stubs

install_stubs()

from config import Settings
from clock import Clock
from ingest import build_post, media_of
from limits import LimitService
from publisher import Publisher, order_posts, render_post_text


class FakeDB:
    """In-memory stand-in with the same semantics as the Mongo methods."""

    def __init__(self):
        self.slots, self.over = {}, {}
        self.posts, self.pair = {}, {"_id": 1, "target_id": -1001, "target_title": "T"}
        self.updates = []

    async def get_setting(self, key, default=None):
        return getattr(self, "limit", default)

    async def claim_slot(self, user, day, post, limit):
        items = self.slots.setdefault((user, day), [])
        if post in items:
            return "again"
        if len(items) >= limit:
            return "limit"
        items.append(post)
        return "ok"

    async def count_over_limit_tap(self, user, day):
        self.over[(user, day)] = self.over.get((user, day), 0) + 1
        return self.over[(user, day)]

    async def get_pair(self, pid):
        return self.pair

    async def pending_posts(self, pid, limit=500):
        return sorted((p for p in self.posts.values() if p["status"] == "pending"), key=lambda p: p["msg_id"])

    async def count_pending(self, pid):
        return sum(p["status"] == "pending" for p in self.posts.values())

    async def mark_published(self, post_id, target_msg_id):
        self.posts[post_id].update(status="published", target_msg_id=target_msg_id)

    async def mark_failed(self, post_id, reason):
        self.posts[post_id].update(status="failed", error=reason)

    async def update_pair(self, pid, fields):
        self.updates.append(fields)


class LimitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = FakeDB()
        self.db.limit = 1
        self.svc = LimitService(self.db, Clock("Asia/Kolkata"), warn_after_taps=5)

    async def test_one_per_day_and_reopen_free(self):
        self.assertEqual((await self.svc.check(1, "a", False)).status, "ok")
        self.assertEqual((await self.svc.check(1, "a", False)).status, "again")
        self.assertEqual((await self.svc.check(1, "b", False)).status, "limit")

    async def test_warning_exactly_once_on_fifth_tap(self):
        await self.svc.check(1, "a", False)
        warns = [(await self.svc.check(1, "b", False)).warn for _ in range(8)]
        self.assertEqual(warns, [False, False, False, False, True, False, False, False])

    async def test_staff_and_unlimited(self):
        self.assertEqual((await self.svc.check(9, "a", True)).status, "staff")
        self.db.limit = 0
        self.assertEqual((await self.svc.check(1, "a", False)).status, "unlimited")

    async def test_users_are_independent(self):
        await self.svc.check(1, "a", False)
        self.assertEqual((await self.svc.check(2, "a", False)).status, "ok")


def post(msg_id, number=None, status="pending", caption=""):
    return {"_id": f"1_{msg_id}", "pair": 1, "msg_id": msg_id, "number": number, "status": status,
            "html": caption, "caption": caption, "kind": "video"}


class OrderingTests(unittest.TestCase):
    def test_numbered_posts_sorted_by_number(self):
        ordered = order_posts([post(10, 3), post(11, 1), post(12, 2)])
        self.assertEqual([p["number"] for p in ordered], [1, 2, 3])

    def test_unnumbered_keep_upload_order(self):
        ordered = order_posts([post(12, 2), post(10), post(11, 1)])
        self.assertEqual([p["msg_id"] for p in ordered], [10, 11, 12])

    def test_fallback_text(self):
        self.assertIn("Video", render_post_text(post(1)))
        self.assertEqual(render_post_text(post(1, caption="<b>Hi</b>")), "<b>Hi</b>")


class PublisherFlow(unittest.IsolatedAsyncioTestCase):
    async def test_out_of_order_uploads_are_published_in_sequence(self):
        db = FakeDB()
        sent = []
        counter = iter(range(100, 200))

        async def send_message(chat, text, **kw):
            sent.append((chat, text, kw))
            return types.SimpleNamespace(id=next(counter))

        rebuilt = []

        async def rebuild(pid):
            rebuilt.append(pid)

        settings = Settings.from_env({"API_ID": "1", "API_HASH": "h", "BOT_TOKEN": "t", "OWNER_ID": "5",
                                      "MONGO_URI": "m", "ORDER_QUIET_SECONDS": "0.2", "ORDER_MAX_HOLD_SECONDS": "5"})
        ctx = types.SimpleNamespace(
            db=db, settings=settings, client=types.SimpleNamespace(send_message=send_message),
            indexer=types.SimpleNamespace(rebuild=rebuild), view_link=lambda pid: f"https://t.me/b?start=v_{pid}",
            notify_owner=lambda *a, **k: asyncio.sleep(0),
        )
        pub = Publisher(ctx)
        for msg_id, number in [(10, 3), (11, 1), (12, 2)]:   # uploads arrive scrambled
            db.posts[f"1_{msg_id}"] = post(msg_id, number, caption=f"{number}. Lecture")
            pub.notify(1)
        await asyncio.wait_for(pub.tasks[1], 10)
        self.assertEqual([s[1] for s in sent], ["1. Lecture", "2. Lecture", "3. Lecture"])
        self.assertTrue(all(s[2]["protect_content"] for s in sent))
        self.assertEqual(rebuilt, [1])
        self.assertTrue(all(p["status"] == "published" for p in db.posts.values()))
        self.assertEqual([db.posts[k]["target_msg_id"] for k in ("1_11", "1_12", "1_10")], [100, 101, 102])

    async def test_pair_level_error_marks_remaining_failed(self):
        from pyrogram.errors import ChatWriteForbidden
        db = FakeDB()
        notified = []

        async def send_message(*a, **k):
            raise ChatWriteForbidden("no rights")

        async def notify(text, markup=None):
            notified.append(text)

        settings = Settings.from_env({"API_ID": "1", "API_HASH": "h", "BOT_TOKEN": "t", "OWNER_ID": "5",
                                      "MONGO_URI": "m", "ORDER_QUIET_SECONDS": "0"})
        ctx = types.SimpleNamespace(db=db, settings=settings, client=types.SimpleNamespace(send_message=send_message),
                                    indexer=None, view_link=lambda p: "x", notify_owner=notify)
        pub = Publisher(ctx)
        for i in (1, 2):
            db.posts[f"1_{i}"] = post(i)
        pub.notify(1)
        await asyncio.wait_for(pub.tasks[1], 10)
        self.assertTrue(all(p["status"] == "failed" for p in db.posts.values()))
        self.assertEqual(len(notified), 1)


class IngestTests(unittest.TestCase):
    def msg(self, **kw):
        base = dict(id=7, video=None, document=None, caption=None)
        base.update(kw)
        return types.SimpleNamespace(**base)

    def test_video(self):
        cap = type("Cap", (str,), {"html": "<b>12. Lec</b>"})("12. Lec")
        doc = build_post(3, self.msg(video=types.SimpleNamespace(file_id="F", file_name="a.mp4"), caption=cap))
        self.assertEqual((doc["_id"], doc["kind"], doc["number"], doc["html"]), ("3_7", "video", 12, "<b>12. Lec</b>"))

    def test_pdf_and_rejects(self):
        pdf = types.SimpleNamespace(file_id="P", file_name="n.pdf", mime_type="application/pdf")
        self.assertEqual(media_of(self.msg(document=pdf))["kind"], "pdf")
        zipf = types.SimpleNamespace(file_id="Z", file_name="a.zip", mime_type="application/zip")
        self.assertIsNone(media_of(self.msg(document=zipf)))
        self.assertIsNone(build_post(1, self.msg()))


class SmokeTests(unittest.TestCase):
    def test_everything_imports_and_registers(self):
        from unittest.mock import MagicMock
        import main  # noqa: F401
        from handlers import register_all
        register_all(MagicMock(), MagicMock())


if __name__ == "__main__":
    unittest.main()
