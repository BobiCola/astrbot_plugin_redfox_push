import random
import sys
import types
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if "aiohttp" not in sys.modules:
    sys.modules["aiohttp"] = types.ModuleType("aiohttp")

from redfox import (
    Work,
    build_request,
    is_published_today,
    normalize_works,
    parse_publish_datetime,
)
from scheduling import next_fixed_time, next_random_time


class RedFoxCoreTests(unittest.TestCase):
    def test_selectable_order_is_descending(self):
        payload = {
            "code": 2000,
            "data": {
                "list": [
                    {"workId": "low", "workTitle": "低", "workLikedCount": 2},
                    {"workId": "high", "workTitle": "高", "workLikedCount": "1,200"},
                ]
            },
        }
        works = normalize_works("xiaohongshu", payload)
        self.assertEqual(["high", "low"], [work.work_id for work in works])

    def test_bilibili_request_limits_page_size(self):
        request = build_request(
            "bilibili",
            {"keyword": "AI", "page": 0, "page_size": 200, "order": "like"},
        )
        self.assertEqual("1", request["page"])
        self.assertEqual(50, request["pageSize"])

    def test_fixed_schedule_moves_to_next_day(self):
        now = datetime(2026, 7, 23, 21, 0)
        result = next_fixed_time(now, "09:00,20:00")
        self.assertEqual(datetime(2026, 7, 24, 9, 0), result)

    def test_random_schedule_respects_window(self):
        now = datetime(2026, 7, 23, 23, 0)
        result = next_random_time(now, "08:00", "22:00", 10, 20, random.Random(1))
        self.assertEqual(24, result.day)
        self.assertGreaterEqual(result.hour, 8)
        self.assertLessEqual(result.hour, 22)

    def test_publish_time_supports_epoch_seconds(self):
        now = datetime.now().astimezone().replace(
            year=2026, month=7, day=23, hour=12, minute=0, second=0, microsecond=0
        )
        timestamp = int(now.timestamp())
        parsed = parse_publish_datetime(str(timestamp), now)
        self.assertIsNotNone(parsed)
        self.assertEqual(now.date(), parsed.date())

    def test_only_today_work_is_eligible(self):
        now = datetime.now().astimezone().replace(
            year=2026, month=7, day=23, hour=12, minute=0, second=0, microsecond=0
        )
        today = Work("douyin", "1", "today", "", "", "", "", "2026-07-23 08:00:00", 10)
        old = Work("douyin", "2", "old", "", "", "", "", "2026-07-22 23:59:59", 999)
        self.assertTrue(is_published_today(today, now))
        self.assertFalse(is_published_today(old, now))


if __name__ == "__main__":
    unittest.main()
