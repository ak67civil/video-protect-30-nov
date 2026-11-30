import unittest
from datetime import datetime, timedelta

from stubs import install_stubs

install_stubs()

from config import ConfigError, Settings
from captions import IndexEntry, build_entries, leading_number, parse_section, render_pages
from clock import Clock, humanize_delta
from links import LinkError, parse_chat_reference, parse_links
from text import fold


class CaptionTests(unittest.TestCase):
    def test_package(self):
        self.assertEqual(parse_section("Package : Life Science\n1. Class"), ("package", "Life Science", None))

    def test_subject_and_topic(self):
        text = "Subject Name: Material Science\nTopic Name: Crystals"
        self.assertEqual(parse_section(text), ("subject", "Material Science", "Crystals"))

    def test_topic_icon_with_bracket_title(self):
        text = "🔖 Topic ➾ GATE Hindi\n🎦 Title ➾ (Analog Electronics) Lec-53 MOSFET.mp4"
        self.assertEqual(parse_section(text), ("subject", "GATE Hindi", "Analog Electronics"))

    def test_plain_colon_title_ignored(self):
        self.assertEqual(parse_section("Topic : NUMERICAL METHOD\nTitle : (X) a.mp4"), ("subject", "NUMERICAL METHOD", None))

    def test_small_caps_and_tag(self):
        self.assertEqual(parse_section("Tᴏᴘɪᴄ : Heat"), ("subject", "Heat", None))
        self.assertEqual(parse_section("🏷️ Heat Transfer | x"), ("subject", "Heat Transfer", None))

    def test_no_section(self):
        self.assertIsNone(parse_section("just a caption"))

    def test_leading_number(self):
        self.assertEqual(leading_number("662. CLASS 02"), 662)
        self.assertIsNone(leading_number("2nd Aug class"))
        self.assertIsNone(leading_number("Class 5"))

    def test_entries_only_on_change(self):
        posts = [
            {"target_msg_id": 1, "section": None},
            {"target_msg_id": 2, "section": ["package", "Physics", None]},
            {"target_msg_id": 3, "section": None},
            {"target_msg_id": 4, "section": ["package", "Chem", None]},
        ]
        entries = build_entries(posts)
        self.assertEqual([(e.title, e.target_msg_id) for e in entries], [("General", 1), ("Physics", 2), ("Chem", 4)])

    def test_subject_without_title_stays_in_section(self):
        posts = [
            {"target_msg_id": 1, "section": ["subject", "Heat", "Laws"]},
            {"target_msg_id": 2, "section": ["subject", "Heat", None]},
        ]
        self.assertEqual(len(build_entries(posts)), 1)

    def test_render_and_pagination(self):
        entries = [IndexEntry("package", f"Pkg {i}", None, i + 10) for i in range(400)]
        pages = render_pages(entries, -1001234567890, None)
        self.assertGreater(len(pages), 1)
        self.assertTrue(all(len(p) <= 4096 for p in pages))
        self.assertIn("https://t.me/c/1234567890/10", pages[0])
        self.assertIn("01. Pkg 0", pages[0])

    def test_render_subject_group(self):
        entries = [IndexEntry("subject", "Heat", "Laws", 5), IndexEntry("subject", "Heat", "Cycles", 9)]
        page = render_pages(entries, -1001, "chan")[0]
        self.assertEqual(page.count("01. Heat"), 1)
        self.assertIn("https://t.me/chan/9", page)


class LinkTests(unittest.TestCase):
    def test_links(self):
        self.assertEqual(parse_links("https://t.me/c/123456/78")[0].chat_id, -100123456)
        self.assertEqual(parse_links("t.me/mychannel/5")[0].username, "mychannel")
        self.assertEqual(parse_links("t.me/mychannel/5")[0].message_id, 5)

    def test_references(self):
        self.assertEqual(parse_chat_reference("-1001234567890").chat_id, -1001234567890)
        self.assertEqual(parse_chat_reference("1234567890").chat_id, -1001234567890)
        self.assertEqual(parse_chat_reference("@my_channel").username, "my_channel")
        self.assertIsNone(parse_chat_reference("hello there"))
        with self.assertRaises(LinkError):
            parse_chat_reference("https://t.me/+AbCdEf123")


class ClockAndConfigTests(unittest.TestCase):
    def test_day_rollover_ist(self):
        clock = Clock("Asia/Kolkata")
        self.assertEqual(clock.today(datetime(2026, 11, 30, 18, 29)), "2026-11-30")   # 23:59 IST
        self.assertEqual(clock.today(datetime(2026, 11, 30, 18, 31)), "2026-12-01")   # 00:01 IST
        self.assertEqual(clock.until_reset(datetime(2026, 11, 30, 18, 30)), timedelta(days=1))
        self.assertEqual(humanize_delta(timedelta(hours=3, minutes=5)), "3h 5m")

    def test_config(self):
        env = {"API_ID": "1", "API_HASH": "h", "BOT_TOKEN": "t", "OWNER_ID": "5", "MONGO_URI": "m"}
        s = Settings.from_env(env)
        self.assertEqual((s.db_name, s.order_quiet_seconds, s.backup_channel_id), ("protection_bot", 8.0, None))
        self.assertEqual(Settings.from_env({**env, "BACKUP_CHANNEL_ID": "-100123"}).backup_channel_id, -100123)
        with self.assertRaises(ConfigError):
            Settings.from_env({"API_ID": "1"})
        with self.assertRaises(ConfigError):
            Settings.from_env({**env, "API_ID": "abc"})

    def test_fold(self):
        self.assertEqual(fold("Ｔᴏᴘɪᴄ"), "Topic")


if __name__ == "__main__":
    unittest.main()
