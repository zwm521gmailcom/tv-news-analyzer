"""Tests for the topic digest (定时话题简介).

Why this exists: the topic cards stacked vertically were hard to scan. A written
digest, refreshed on the same cadence as classification, lets the reader see
"what is roughly happening in each topic" at a glance.

Key constraint discovered by measurement: rule-classified events (crypto 3%,
central_bank 6%) have NO gist. A digest built only from gists would be nearly
empty for exactly the topics with the most volume — so the model is fed titles.
"""
import asyncio
import json
import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DIGEST_WINDOWS = (6, 12, 24)


class SamplingTest(unittest.TestCase):
    def test_samples_do_not_depend_on_gist(self):
        """Titles must be usable even when no gist exists."""
        from pipeline.intel_digest import collect_topic_samples

        labels = [
            {"topic": "crypto", "title": "Bitcoin slides to $57,300", "gist": ""},
            {"topic": "crypto", "title": "Ethereum upgrade activates", "gist": ""},
        ]
        out = collect_topic_samples(labels)
        self.assertIn("crypto", out)
        self.assertEqual(len(out["crypto"]), 2)

    def test_gist_preferred_over_title_when_present(self):
        from pipeline.intel_digest import collect_topic_samples

        labels = [{"topic": "crypto", "title": "Original title", "gist": "提炼过的"}]
        out = collect_topic_samples(labels)
        self.assertEqual(out["crypto"][0]["text"], "提炼过的")

    def test_samples_are_bounded_per_topic(self):
        from pipeline.intel_digest import collect_topic_samples

        labels = [{"topic": "crypto", "title": f"Story {i}", "gist": ""} for i in range(100)]
        out = collect_topic_samples(labels, per_topic=8)
        self.assertLessEqual(len(out["crypto"]), 8)

    def test_empty_input(self):
        from pipeline.intel_digest import collect_topic_samples

        self.assertEqual(collect_topic_samples([]), {})

    def test_missing_title_and_gist_skipped(self):
        from pipeline.intel_digest import collect_topic_samples

        out = collect_topic_samples([{"topic": "crypto", "title": "", "gist": ""}])
        self.assertEqual(out, {})


class ParseTest(unittest.TestCase):
    def _payload(self):
        return {"digests": [
            {"topic": "crypto", "headline": "加密市场承压，比特币跌破关键位",
             "points": ["比特币跌至 57300 美元", "交易所升级密集"]},
        ]}

    def test_valid_parsed(self):
        from pipeline.intel_digest import parse_digests

        out = parse_digests(self._payload(), known_topics={"crypto"})
        self.assertIn("crypto", out)
        self.assertIn("比特币", out["crypto"]["headline"])
        self.assertEqual(len(out["crypto"]["points"]), 2)

    def test_unknown_topic_dropped(self):
        from pipeline.intel_digest import parse_digests

        out = parse_digests(self._payload(), known_topics={"commodity"})
        self.assertEqual(out, {})

    def test_empty_headline_dropped(self):
        from pipeline.intel_digest import parse_digests

        p = self._payload()
        p["digests"][0]["headline"] = "   "
        self.assertEqual(parse_digests(p, known_topics={"crypto"}), {})

    def test_points_capped(self):
        from pipeline.intel_digest import parse_digests

        p = self._payload()
        p["digests"][0]["points"] = [f"point {i}" for i in range(20)]
        out = parse_digests(p, known_topics={"crypto"})
        self.assertLessEqual(len(out["crypto"]["points"]), 5)

    def test_garbage_payload_is_safe(self):
        from pipeline.intel_digest import parse_digests

        for bad in (None, {}, {"digests": "x"}, {"digests": [1, 2]}):
            self.assertEqual(parse_digests(bad, known_topics={"crypto"}), {})


class PersistTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db

        import tempfile

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_save_and_load(self):
        from pipeline.intel_digest import load_digests, save_digests

        digests = {"crypto": {"headline": "加密承压", "points": ["a", "b"],
                              "event_count": 5, "model": "m"}}
        save_digests(6, digests)
        back = load_digests(6)
        self.assertEqual(back["crypto"]["headline"], "加密承压")
        self.assertEqual(back["crypto"]["points"], ["a", "b"])

    def test_resave_overwrites(self):
        from pipeline.intel_digest import load_digests, save_digests

        save_digests(6, {"crypto": {"headline": "旧", "points": [], "event_count": 1}})
        save_digests(6, {"crypto": {"headline": "新", "points": [], "event_count": 2}})
        self.assertEqual(load_digests(6)["crypto"]["headline"], "新")

    def test_windows_isolated(self):
        from pipeline.intel_digest import load_digests, save_digests

        save_digests(6, {"crypto": {"headline": "六小时", "points": [], "event_count": 1}})
        save_digests(24, {"crypto": {"headline": "二十四小时", "points": [], "event_count": 9}})
        self.assertEqual(load_digests(6)["crypto"]["headline"], "六小时")
        self.assertEqual(load_digests(24)["crypto"]["headline"], "二十四小时")

    def test_load_missing_window_is_empty(self):
        from pipeline.intel_digest import load_digests

        self.assertEqual(load_digests(12), {})


class GenerateOnceTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db

        import sqlite3
        import tempfile

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        now = int(time.time())
        with sqlite3.connect(self.db_path) as conn:
            for i, (topic, title) in enumerate((
                    ("crypto", "Bitcoin slides to 57300"),
                    ("crypto", "Ethereum upgrade activates"),
                    ("commodity", "Crude inventories rise"))):
                conn.execute(
                    """INSERT INTO intel_event_labels
                       (event_id, title, topic, nature, gist, confidence, source, created_at)
                       VALUES (?, ?, ?, 'fact', '', 1.0, 'deterministic', ?)""",
                    (f"e{i}", title, topic, now - 600))
            conn.commit()

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def _reply(self):
        return {"content": json.dumps({"digests": [
            {"topic": "crypto", "headline": "加密走弱", "points": ["比特币下滑"]},
            {"topic": "commodity", "headline": "原油库存上升", "points": ["库存增加"]},
        ]}, ensure_ascii=False), "raw": {}, "model": "test-model", "usage": {}}

    def test_generates_and_persists(self):
        from pipeline import intel_digest

        with patch.object(intel_digest.qianwen_client, "complete",
                          return_value=self._reply()):
            out = intel_digest.generate_once(window_hours=6)
        self.assertTrue(out["ok"])
        self.assertEqual(out["topics"], 2)
        self.assertIn("crypto", intel_digest.load_digests(6))

    def test_no_data_makes_no_call(self):
        """Empty window must not spend a model call."""
        import sqlite3

        from pipeline import intel_digest

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM intel_event_labels")
            conn.commit()
        with patch.object(intel_digest.qianwen_client, "complete",
                          side_effect=AssertionError("should not call")):
            out = intel_digest.generate_once(window_hours=6)
        self.assertTrue(out["ok"])
        self.assertEqual(out["topics"], 0)

    def test_llm_failure_contained(self):
        from pipeline import intel_digest

        with patch.object(intel_digest.qianwen_client, "complete",
                          side_effect=intel_digest.qianwen_client.QianwenError("boom")):
            out = intel_digest.generate_once(window_hours=6)
        self.assertFalse(out["ok"])
        self.assertIn("boom", out["error"])

    def test_event_counts_recorded(self):
        from pipeline import intel_digest

        with patch.object(intel_digest.qianwen_client, "complete",
                          return_value=self._reply()):
            intel_digest.generate_once(window_hours=6)
        digs = intel_digest.load_digests(6)
        self.assertEqual(digs["crypto"]["event_count"], 2)


class PromptTest(unittest.TestCase):
    def test_prompt_includes_titles_and_rules(self):
        from pipeline.intel_digest import build_digest_prompt

        samples = {"crypto": [{"text": "Bitcoin slides"}, {"text": "Ethereum upgrade"}]}
        prompt = build_digest_prompt(samples)
        self.assertIn("Bitcoin slides", prompt)
        self.assertIn("crypto", prompt)
        self.assertIn("不要", prompt)


if __name__ == "__main__":
    unittest.main()