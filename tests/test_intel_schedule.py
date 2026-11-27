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

    # Pin "today" for validation so the test does not rot: once the real date
    # passes 2026-11-26, a Friday event would be rejected as already past.
    TODAY = date(2026, 11, 26)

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

        out = validate_extracted(self._payload(), self._rows(), today=self.TODAY)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["origin"], "news_extracted")
        self.assertEqual(out[0]["date"], "2026-11-27")

    def test_unknown_source_id_rejected(self):
        from pipeline.intel_schedule import validate_extracted

        self.assertEqual(validate_extracted(self._payload(source_news_id="ghost"), self._rows(), today=self.TODAY), [])

    def test_bad_date_rejected(self):
        from pipeline.intel_schedule import validate_extracted

        self.assertEqual(validate_extracted(self._payload(scheduled_date="2026-13-45"), self._rows(), today=self.TODAY), [])

    def test_missing_date_rejected(self):
        from pipeline.intel_schedule import validate_extracted

        p = self._payload()
        del p["events"][0]["scheduled_date"]
        self.assertEqual(validate_extracted(p, self._rows(), today=self.TODAY), [])

    def test_past_event_rejected(self):
        """A schedule board shows what is coming, not what already happened."""
        from pipeline.intel_schedule import validate_extracted

        out = validate_extracted(self._payload(scheduled_date="2026-11-20"), self._rows(),
                                 today=date(2026, 11, 26))
        self.assertEqual(out, [])

    def test_invalid_precision_normalised_to_approx(self):
        from pipeline.intel_schedule import validate_extracted

        out = validate_extracted(self._payload(time_precision="whenever"), self._rows(), today=self.TODAY)
        self.assertEqual(out[0]["time_precision"], "approx")

    def test_invalid_category_defaults(self):
        from pipeline.intel_schedule import validate_extracted

        out = validate_extracted(self._payload(category="nonsense"), self._rows(), today=self.TODAY)
        self.assertEqual(out[0]["category"], "market_ops")

    def test_empty_payload_is_safe(self):
        from pipeline.intel_schedule import validate_extracted

        self.assertEqual(validate_extracted({}, self._rows(), today=self.TODAY), [])
        self.assertEqual(validate_extracted({"events": []}, self._rows(), today=self.TODAY), [])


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


class LinkageTest(unittest.TestCase):
    """Calendar ↔ narrative: a dated trigger is a scenario's reveal moment."""

    def _scenario(self, trigger="2026-12-09 FOMC 将目标利率上调 25 个基点", due="2026-12-10"):
        return {"thread_id": "th_fed", "run_id": "r1", "label": "基准",
                "probability": 0.6, "trigger_conditions": [trigger],
                "falsifiers": ["维持不变"], "due_date": due}

    def _schedule(self, iso="2026-12-09", title="美联储 FOMC 利率决议"):
        ts = int(datetime.strptime(iso, "%Y-%m-%d").replace(tzinfo=BJT).timestamp())
        return {"schedule_id": f"builtin_us_fomc_{iso}", "title": title, "date": iso,
                "scheduled_at": ts, "time_precision": "day", "category": "macro",
                "importance": "high", "region": "US", "origin": "builtin",
                "source_news_id": None, "affected_symbols": [],
                "related_thread_ids": [], "is_verification_point": 0,
                "note": "", "as_of": "2026-11-26", "needs_review": 0}

    def test_explicit_date_in_trigger_links_to_that_day(self):
        from pipeline.intel_schedule import link_scenarios_to_schedule

        items = [self._schedule()]
        out = link_scenarios_to_schedule(items, [self._scenario()])
        self.assertEqual(len(out[0]["related_thread_ids"]), 1)
        self.assertEqual(out[0]["related_thread_ids"][0]["thread_id"], "th_fed")
        self.assertTrue(out[0]["is_verification_point"])

    def test_due_date_used_when_trigger_has_no_date(self):
        from pipeline.intel_schedule import link_scenarios_to_schedule

        sc = self._scenario(trigger="FOMC 加息 25 个基点", due="2026-12-09")
        out = link_scenarios_to_schedule([self._schedule()], [sc])
        self.assertTrue(out[0]["is_verification_point"])

    def test_unrelated_scenario_does_not_link(self):
        from pipeline.intel_schedule import link_scenarios_to_schedule

        sc = self._scenario(trigger="2027-05-01 某事件发生", due="2027-05-01")
        out = link_scenarios_to_schedule([self._schedule()], [sc])
        self.assertFalse(out[0]["is_verification_point"])
        self.assertEqual(out[0]["related_thread_ids"], [])

    def test_link_carries_scenario_label_and_condition(self):
        from pipeline.intel_schedule import link_scenarios_to_schedule

        out = link_scenarios_to_schedule([self._schedule()], [self._scenario()])
        rel = out[0]["related_thread_ids"][0]
        self.assertIn("label", rel)
        self.assertIn("condition", rel)

    def test_multiple_threads_on_one_event(self):
        from pipeline.intel_schedule import link_scenarios_to_schedule

        a = self._scenario()
        b = dict(a, thread_id="th_other", label="下行")
        out = link_scenarios_to_schedule([self._schedule()], [a, b])
        self.assertEqual(len(out[0]["related_thread_ids"]), 2)

    def test_linkage_does_not_mutate_input(self):
        from pipeline.intel_schedule import link_scenarios_to_schedule

        items = [self._schedule()]
        snapshot = json.dumps(items, sort_keys=True)
        link_scenarios_to_schedule(items, [self._scenario()])
        self.assertEqual(json.dumps(items, sort_keys=True), snapshot)

    def test_empty_inputs_are_safe(self):
        from pipeline.intel_schedule import link_scenarios_to_schedule

        self.assertEqual(link_scenarios_to_schedule([], []), [])


class LinkageTopicGuardTest(unittest.TestCase):
    """Same date is necessary but not sufficient for a verification link."""

    def _item(self, title, key, iso="2026-12-09"):
        ts = int(datetime.strptime(iso, "%Y-%m-%d").replace(tzinfo=BJT).timestamp())
        return {"schedule_id": f"builtin_{key}_{iso}", "key": key, "title": title,
                "date": iso, "scheduled_at": ts, "time_precision": "day",
                "category": "macro", "importance": "high", "region": "US",
                "origin": "builtin", "source_news_id": None, "affected_symbols": [],
                "related_thread_ids": [], "is_verification_point": 0,
                "note": "", "as_of": "2026-11-26", "needs_review": 0}

    def test_fed_scenario_not_linked_to_china_cpi(self):
        from pipeline.intel_schedule import link_scenarios_to_schedule

        items = [self._item("美联储 FOMC 利率决议", "us_fomc"),
                 self._item("中国 CPI / PPI", "cn_cpi")]
        sc = {"thread_id": "th_fed-december-hike-repricing", "label": "基准",
              "probability": 0.65, "due_date": "2026-12-10",
              "trigger_conditions": ["2026-12-09 FOMC 声明将目标利率上调 25 个基点"],
              "falsifiers": ["维持不变"]}
        out = link_scenarios_to_schedule(items, [sc])
        fomc = next(i for i in out if i["key"] == "us_fomc")
        cn = next(i for i in out if i["key"] == "cn_cpi")
        self.assertTrue(fomc["is_verification_point"])
        self.assertFalse(cn["is_verification_point"],
                         "a Fed scenario must not attach to China's CPI on the same day")

    def test_matching_subject_still_links(self):
        from pipeline.intel_schedule import link_scenarios_to_schedule

        items = [self._item("美国 CPI 通胀数据", "us_cpi")]
        sc = {"thread_id": "th_us-inflation", "label": "基准", "probability": 1.0,
              "due_date": "2026-12-09",
              "trigger_conditions": ["2026-12-09 CPI 同比低于 3%"],
              "falsifiers": ["CPI 高于 3.5%"]}
        out = link_scenarios_to_schedule(items, [sc])
        self.assertTrue(out[0]["is_verification_point"])


if __name__ == "__main__":
    unittest.main()