"""Tests for news-extracted schedule events and dual-source merge (C2 Task 10).

Measured baseline to hold: extracting from 10 real rows produced 8 events with
every date and every source id correct, including the relative-date conversion
"本周五" published on Thursday 11-26 -> 2026-11-27.
"""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BJT = timezone(timedelta(hours=8))
# 2026-11-26 is a Thursday.
THU = int(datetime(2026, 11, 26, 16, 4, tzinfo=BJT).timestamp())


def _news(nid, title, published, body=""):
    return {"id": nid, "title": title, "published": published,
            "story_body": body, "provider": "PANews", "market": "crypto",
            "symbols": [], "lang": "zh-Hans"}


class RelativeDateTest(unittest.TestCase):
    def test_this_friday_resolves_against_publish_date(self):
        from pipeline.intel_schedule import resolve_relative_date

        self.assertEqual(resolve_relative_date("本周五", THU), "2026-11-27")

    def test_today_resolves_to_publish_day(self):
        from pipeline.intel_schedule import resolve_relative_date

        self.assertEqual(resolve_relative_date("今天", THU), "2026-11-26")

    def test_tomorrow(self):
        from pipeline.intel_schedule import resolve_relative_date

        self.assertEqual(resolve_relative_date("明天", THU), "2026-11-27")

    def test_explicit_month_day_uses_publish_year(self):
        from pipeline.intel_schedule import resolve_relative_date

        self.assertEqual(resolve_relative_date("12月5日", THU), "2026-12-05")

    def test_month_day_already_past_rolls_to_next_year(self):
        from pipeline.intel_schedule import resolve_relative_date

        self.assertEqual(resolve_relative_date("1月25日", THU), "2027-01-25")

    def test_unparseable_returns_none(self):
        """Never invent a date when the text gives no usable cue."""
        from pipeline.intel_schedule import resolve_relative_date

        self.assertIsNone(resolve_relative_date("soon", THU))
        self.assertIsNone(resolve_relative_date("", THU))


class ExtractionValidationTest(unittest.TestCase):
    def _rows(self):
        return [_news("n1", "比特币期权将于本周五到期交割", THU)]

    def _payload(self, **over):
        item = {
            "title": "比特币期权到期交割",
            "scheduled_date": "2026-11-27",
            "time_precision": "day",
            "category": "crypto",
            "importance": "high",
            "source_news_id": "n1",
            "affected_symbols": ["BITSTAMP:BTCUSD"],
            "note": "名义 76 亿美元",
        }
        item.update(over)
        return {"events": [item]}

    def test_valid_extraction_accepted(self):
        from pipeline.intel_schedule import validate_extracted

        out = validate_extracted(self._payload(), self._rows())
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["origin"], "news_extracted")
        self.assertEqual(out[0]["date"], "2026-11-27")

    def test_unknown_source_id_rejected(self):
        from pipeline.intel_schedule import validate_extracted

        self.assertEqual(validate_extracted(self._payload(source_news_id="ghost"), self._rows()), [])

    def test_bad_date_rejected(self):
        from pipeline.intel_schedule import validate_extracted

        self.assertEqual(validate_extracted(self._payload(scheduled_date="2026-13-45"), self._rows()), [])

    def test_missing_date_rejected(self):
        from pipeline.intel_schedule import validate_extracted

        p = self._payload()
        del p["events"][0]["scheduled_date"]
        self.assertEqual(validate_extracted(p, self._rows()), [])

    def test_past_event_rejected(self):
        """A schedule board shows what is coming, not what already happened."""
        from pipeline.intel_schedule import validate_extracted

        out = validate_extracted(self._payload(scheduled_date="2026-11-20"), self._rows(),
                                 today=date(2026, 11, 26))
        self.assertEqual(out, [])

    def test_invalid_precision_normalised_to_approx(self):
        from pipeline.intel_schedule import validate_extracted

        out = validate_extracted(self._payload(time_precision="whenever"), self._rows())
        self.assertEqual(out[0]["time_precision"], "approx")

    def test_invalid_category_defaults(self):
        from pipeline.intel_schedule import validate_extracted

        out = validate_extracted(self._payload(category="nonsense"), self._rows())
        self.assertEqual(out[0]["category"], "market_ops")

    def test_empty_payload_is_safe(self):
        from pipeline.intel_schedule import validate_extracted

        self.assertEqual(validate_extracted({}, self._rows()), [])
        self.assertEqual(validate_extracted({"events": []}, self._rows()), [])


class MergeTest(unittest.TestCase):
    def _builtin(self, title="美国 CPI 通胀数据", iso="2026-12-09"):
        ts = int(datetime.strptime(iso, "%Y-%m-%d").replace(tzinfo=BJT).timestamp())
        return {"schedule_id": f"builtin_us_cpi_{iso}", "title": title, "date": iso,
                "scheduled_at": ts, "time_precision": "approx", "category": "macro",
                "importance": "high", "region": "US", "origin": "builtin",
                "source_news_id": None, "affected_symbols": ["TVC:DXY"],
                "related_thread_ids": [], "is_verification_point": 0,
                "note": "", "as_of": "2026-11-26", "needs_review": 0}

    def _extracted(self, title="美国 CPI 数据公布", iso="2026-12-09", nid="n9"):
        ts = int(datetime.strptime(iso, "%Y-%m-%d").replace(tzinfo=BJT).timestamp())
        return {"schedule_id": f"news_{nid}", "title": title, "date": iso,
                "scheduled_at": ts, "time_precision": "day", "category": "macro",
                "importance": "medium", "region": None, "origin": "news_extracted",
                "source_news_id": nid, "affected_symbols": [],
                "related_thread_ids": [], "is_verification_point": 0,
                "note": "新闻预告", "as_of": None, "needs_review": 0}

    def test_same_event_keeps_builtin_authority_and_news_link(self):
        from pipeline.intel_schedule import merge_schedule

        merged = merge_schedule([self._builtin()], [self._extracted()])
        self.assertEqual(len(merged), 1)
        item = merged[0]
        self.assertEqual(item["origin"], "builtin")
        self.assertEqual(item["source_news_id"], "n9", "news evidence must be retained")
        self.assertEqual(item["importance"], "high", "builtin importance wins")

    def test_distinct_events_both_kept(self):
        from pipeline.intel_schedule import merge_schedule

        merged = merge_schedule([self._builtin()],
                                [self._extracted(title="Coinbase 系统升级", iso="2026-12-05")])
        self.assertEqual(len(merged), 2)

    def test_builtin_date_never_overwritten_by_model_guess(self):
        from pipeline.intel_schedule import merge_schedule

        b = self._builtin(iso="2026-12-09")
        e = self._extracted(iso="2026-12-09")
        e["scheduled_at"] += 7 * 86400      # model claims a different moment
        merged = merge_schedule([b], [e])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["scheduled_at"], b["scheduled_at"])

    def test_merge_is_sorted_by_time(self):
        from pipeline.intel_schedule import merge_schedule

        merged = merge_schedule([self._builtin(iso="2026-12-09")],
                                [self._extracted(title="Earlier thing", iso="2026-12-01")])
        dates = [i["date"] for i in merged]
        self.assertEqual(dates, sorted(dates))


class PromptTest(unittest.TestCase):
    def test_prompt_states_publish_dates_and_forbids_invention(self):
        from pipeline.intel_schedule import build_extraction_prompt

        rows = [_news("n1", "期权将于本周五到期", THU)]
        prompt = build_extraction_prompt(rows, today=date(2026, 11, 26))
        self.assertIn("2026-11-26", prompt)
        self.assertIn("n1", prompt)
        self.assertIn("发布", prompt)
        self.assertIn("不", prompt)   # explicit prohibition wording


if __name__ == "__main__":
    unittest.main()