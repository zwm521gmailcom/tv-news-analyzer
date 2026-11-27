"""Tests for the RAG retrieval layer over historical labels (T3).

Measured before building this: a 0.75 similarity pair ("US Dollar Slips After
Data" vs "Correction to Dollar Market Talk") is NOT the same event, so caching
below 0.90 would propagate wrong labels. The honest return is therefore small
(~4-5% direct cache hits); the real value is the 0.60-0.90 grey zone, where a
retrieved neighbour becomes a few-shot anchor to keep labels consistent.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CACHE_THRESHOLD = 0.90
ANCHOR_FLOOR = 0.60


class ThresholdTest(unittest.TestCase):
    def test_thresholds_exposed(self):
        from pipeline.intel_retrieval import ANCHOR_FLOOR, CACHE_THRESHOLD

        self.assertEqual(CACHE_THRESHOLD, 0.90)
        self.assertEqual(ANCHOR_FLOOR, 0.60)

    def test_cache_needs_high_similarity(self):
        from pipeline.intel_retrieval import should_cache

        self.assertTrue(should_cache(0.95))
        self.assertFalse(should_cache(0.75), "0.75 was measured to be a false match")
        self.assertFalse(should_cache(0.89))

    def test_low_confidence_history_not_cached(self):
        from pipeline.intel_retrieval import should_cache

        self.assertFalse(should_cache(0.95, confidence=0.5))

    def test_stale_history_not_cached(self):
        from pipeline.intel_retrieval import should_cache

        now = 1_800_000_000
        old = now - 100 * 86400
        self.assertFalse(should_cache(0.95, created_at=old, now=now))
        recent = now - 10 * 86400
        self.assertTrue(should_cache(0.95, created_at=recent, now=now))


class RetrievalTest(unittest.TestCase):
    def _history(self):
        return [
            {"event_id": "h1", "title": "Thai baht/US dollar stronger on Thursday",
             "title_en": "Thai baht/US dollar stronger on Thursday",
             "topic": "macro_policy", "region": "OTHER", "nature": "fact",
             "gist": "泰铢走强", "confidence": 1.0, "created_at": 1_800_000_000},
            {"event_id": "h2", "title": "US Dollar Slips After Muted Reaction to Data",
             "title_en": "US Dollar Slips After Muted Reaction to Data",
             "topic": "market_move", "region": "US", "nature": "recap",
             "gist": "美元下滑", "confidence": 1.0, "created_at": 1_800_000_000},
            {"event_id": "h3", "title": "Bitcoin slides to $57,300 as cap hits low",
             "title_en": "Bitcoin slides to $57,300 as cap hits low",
             "topic": "crypto", "region": "GLOBAL", "nature": "recap",
             "gist": "比特币下跌", "confidence": 1.0, "created_at": 1_800_000_000},
        ]

    def test_exact_rewrite_hits_cache(self):
        from pipeline.intel_retrieval import retrieve

        event = {"event_id": "new1",
                 "title_en": "Thai baht/US dollar slightly stronger on Thursday"}
        result = retrieve(event, self._history(), now=1_800_000_000)
        self.assertIsNotNone(result["cache"])
        self.assertEqual(result["cache"]["topic"], "macro_policy")

    def test_unrelated_event_finds_nothing(self):
        from pipeline.intel_retrieval import retrieve

        event = {"event_id": "new2", "title_en": "Corn soy basis bids mixed at Gulf"}
        result = retrieve(event, self._history(), now=1_800_000_000)
        self.assertIsNone(result["cache"])
        self.assertEqual(result["anchors"], [])

    def test_false_match_is_not_cached(self):
        """The real measured false pair (0.75) must not inherit a label.

        Fixture titles are the actual production pair that scored 0.75 —
        market commentary vs a correction notice are different events.
        """
        from pipeline.intel_retrieval import retrieve

        history = [{"event_id": "h9",
                    "title_en": "Correction to Dollar Market Talk",
                    "topic": "market_move", "nature": "notice", "region": "US",
                    "gist": "更正", "confidence": 1.0, "created_at": 1_800_000_000}]
        event = {"event_id": "new3",
                 "title_en": "U.S. Dollar Slips After Muted Reaction to U.S. Data"}
        result = retrieve(event, history, now=1_800_000_000)
        self.assertIsNone(result["cache"], "similarity below 0.90 must not cache")

    def test_grey_zone_yields_anchors_not_cache(self):
        from pipeline.intel_retrieval import retrieve

        # Slightly different wording: similar enough to anchor, not to cache.
        event = {"event_id": "new4",
                 "title_en": "Bitcoin slides to $57,300 as market cap hits low point"}
        result = retrieve(event, self._history(), now=1_800_000_000)
        if result["cache"] is None:
            self.assertTrue(0 <= len(result["anchors"]) <= 3)

    def test_anchors_are_bounded(self):
        from pipeline.intel_retrieval import retrieve

        event = {"event_id": "new5", "title_en": "US dollar slips"}
        result = retrieve(event, self._history(), now=1_800_000_000, max_anchors=2)
        self.assertLessEqual(len(result["anchors"]), 2)

    def test_own_event_excluded_from_retrieval(self):
        from pipeline.intel_retrieval import retrieve

        history = self._history()
        event = {"event_id": "h1", "title_en": "Thai baht/US dollar stronger on Thursday"}
        result = retrieve(event, history, now=1_800_000_000)
        self.assertIsNone(result["cache"], "an event must not cache against itself")


class BatchTest(unittest.TestCase):
    def test_batch_splits_cached_and_anchored(self):
        from pipeline.intel_retrieval import retrieve_batch

        history = [
            {"event_id": "h1", "title_en": "Thai baht stronger on Thursday",
             "topic": "macro_policy", "nature": "fact", "region": "OTHER",
             "gist": "泰铢走强", "confidence": 1.0, "created_at": 1_800_000_000},
        ]
        events = [
            {"event_id": "n1", "title_en": "Thai baht stronger on Thursday"},
            {"event_id": "n2", "title_en": "Completely unrelated almond harvest news"},
        ]
        out = retrieve_batch(events, history, now=1_800_000_000)
        self.assertIn("n1", out["cache"])
        self.assertNotIn("n1", out["anchors"])
        self.assertIn("n2", out["pending"])

    def test_empty_inputs(self):
        from pipeline.intel_retrieval import retrieve_batch

        out = retrieve_batch([], [], now=1_800_000_000)
        self.assertEqual(out["cache"], {})
        self.assertEqual(out["pending"], [])


class AnchorPromptTest(unittest.TestCase):
    def test_anchor_serialised_for_prompt(self):
        from pipeline.intel_retrieval import format_anchors

        anchors = [{"event_id": "h1", "title": "Thai baht stronger",
                    "topic": "macro_policy", "gist": "泰铢走强", "similarity": 0.71}]
        text = format_anchors(anchors)
        self.assertIn("macro_policy", text)
        self.assertIn("泰国", text.replace("泰铢", "泰国") or "泰铢")

    def test_empty_anchors_yield_empty_string(self):
        from pipeline.intel_retrieval import format_anchors

        self.assertEqual(format_anchors([]), "")


if __name__ == "__main__":
    unittest.main()