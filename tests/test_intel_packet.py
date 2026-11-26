"""Tests for the intelligence task packet (P2 Task 7)."""
import json
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _news(nid="n1", title="Fed holds rates", published=1_795_600_000, **kw):
    row = {"id": nid, "title": title, "published": published,
           "provider": kw.get("provider", "Reuters"), "market": kw.get("market", "index"),
           "lang": kw.get("lang", "en"), "urgency": kw.get("urgency", 2),
           "story_body": kw.get("body", "body text"), "symbols": kw.get("symbols", [])}
    return row


def _event(eid="ev1", members=None, **kw):
    return {
        "event_id": eid,
        "first_seen": kw.get("first_seen", 1_795_600_000),
        "last_seen": kw.get("last_seen", 1_795_600_000),
        "title_norm": kw.get("title", "fed holds rates"),
        "title_en": kw.get("title", "Fed holds rates"),
        "title_zh": "",
        "member_ids": members or ["n1"],
        "symbols": kw.get("symbols", []),
        "markets": kw.get("markets", ["index"]),
        "countries": [],
        "providers": kw.get("providers", ["Reuters"]),
        "urgency_max": kw.get("urgency", 2),
        "score": kw.get("score", 3.0),
        "score_breakdown": {"is_urgent": 0.0, "member_count": 1.04},
        "is_selected": 1,
    }


class PacketShapeTest(unittest.TestCase):
    def _packet(self, **overrides):
        from pipeline.intel_packet import build_task_packet

        payload = {
            "run_id": "run-1",
            "business_date": "2026-11-26",
            "input_cutoff": 1_795_600_000,
            "news": [_news()],
            "events": [_event()],
            "thread_history": [],
            "data_gap": {"has_news": True, "is_stale": False, "gap_hours": 0.1,
                         "coverage_gaps": [], "newest_news_at": 1_795_599_900,
                         "note": "fresh"},
        }
        payload.update(overrides)
        return build_task_packet(**payload)

    def test_hash_is_stable_for_same_input(self):
        self.assertEqual(self._packet()["input_hash"], self._packet()["input_hash"])

    def test_hash_changes_when_evidence_changes(self):
        a = self._packet()
        b = self._packet(news=[_news(nid="n2", title="Different story")])
        self.assertNotEqual(a["input_hash"], b["input_hash"])

    def test_news_text_carries_absolute_and_relative_time(self):
        p = self._packet()
        line = p["news_text"]
        self.assertIn("·", line)
        self.assertIn("小时前", line)
        self.assertIn("ts=", line)

    def test_thread_history_is_a_separate_section(self):
        p = self._packet(thread_history=[{"thread_id": "t1", "title": "Prior thread"}])
        self.assertIn("thread_history", p)
        self.assertEqual(p["thread_history"][0]["thread_id"], "t1")

    def test_data_gap_and_coverage_gaps_present(self):
        gap = {"has_news": True, "is_stale": True, "gap_hours": 900.0,
               "coverage_gaps": [{"start": 1, "end": 2, "days": 40.0}],
               "newest_news_at": 1, "note": "historical only"}
        p = self._packet(data_gap=gap)
        self.assertTrue(p["data_gap"]["is_stale"])
        self.assertEqual(len(p["data_gap"]["coverage_gaps"]), 1)

    def test_non_finite_numbers_rejected(self):
        with self.assertRaises(ValueError):
            self._packet(events=[_event(score=math.nan)])

    def test_input_rows_are_not_mutated(self):
        rows = [_news()]
        snapshot = json.dumps(rows, sort_keys=True)
        self._packet(news=rows)
        self.assertEqual(json.dumps(rows, sort_keys=True), snapshot)

    def test_protocol_and_versions_present(self):
        p = self._packet()
        self.assertEqual(p["protocol"], "tv-news-intel-task/v1")
        self.assertIn("schema_version", p)
        self.assertIn("prompt_version", p)

    def test_events_are_ordered_by_score(self):
        p = self._packet(events=[_event(eid="lo", score=1.0), _event(eid="hi", score=9.0)])
        self.assertEqual(p["events"][0]["event_id"], "hi")


class SchemaContractTest(unittest.TestCase):
    def test_task_schema_validates_a_built_packet(self):
        import jsonschema

        from pipeline.intel_packet import build_task_packet

        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        schema = json.load(open(os.path.join(root, "schemas", "intel_task.schema.json"),
                                encoding="utf-8"))
        packet = build_task_packet(
            run_id="r", business_date="2026-11-26", input_cutoff=1_795_600_000,
            news=[_news()], events=[_event()], thread_history=[],
            data_gap={"has_news": True, "is_stale": False, "gap_hours": 0.0,
                      "coverage_gaps": [], "newest_news_at": 1_795_600_000, "note": "ok"},
        )
        jsonschema.validate(packet, schema)

    def test_narrative_schema_requires_evidence_and_falsifiers(self):
        import jsonschema

        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        schema = json.load(open(os.path.join(root, "schemas", "intel_narrative.schema.json"),
                                encoding="utf-8"))
        good = {
            "protocol": "tv-news-intel-narrative/v1",
            "run_id": "r", "input_hash": "a" * 64,
            "generated_at": 1_795_600_100,
            "threads": [{
                "slug": "fed-path", "title": "Fed path",
                "status": "developing", "summary": "s", "mechanism": "m",
                "affected_symbols": [],
                "watch_points": ["next CPI"],
                "links": [{"seq": 1, "kind": "trigger", "claim": "c",
                           "evidence_news_ids": ["n1"], "confidence": 0.7}],
                "scenarios": [{"label": "base", "probability": 1.0, "narrative": "n",
                               "trigger_conditions": ["CPI above 3%"],
                               "falsifiers": ["CPI below 2%"],
                               "due_date": "2026-12-15"}],
            }],
        }
        jsonschema.validate(good, schema)

        for field in ("trigger_conditions", "falsifiers"):
            bad = json.loads(json.dumps(good))
            bad["threads"][0]["scenarios"][0][field] = []
            with self.assertRaises(jsonschema.ValidationError, msg=field):
                jsonschema.validate(bad, schema)

        bad = json.loads(json.dumps(good))
        bad["threads"][0]["links"][0]["evidence_news_ids"] = []
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(bad, schema)

    def test_narrative_schema_rejects_extra_fields(self):
        import jsonschema

        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        schema = json.load(open(os.path.join(root, "schemas", "intel_narrative.schema.json"),
                                encoding="utf-8"))
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({"protocol": "tv-news-intel-narrative/v1", "surprise": 1}, schema)


class PromptBudgetTest(unittest.TestCase):
    """Prompt size is a hard cost driver: measured 40k tokens for one run."""

    def test_long_body_is_truncated_in_packet(self):
        from pipeline.intel_packet import build_task_packet
        from config import intel_weights

        long_body = "HEAD " + ("x" * 8000) + " TAIL"
        packet = build_task_packet(
            run_id="r", business_date="2026-11-26", input_cutoff=1_795_600_000,
            news=[{"id": "n1", "title": "T", "published": 1_795_600_000,
                   "provider": "Reuters", "market": "index", "story_body": long_body}],
            events=[_event()], thread_history=[],
            data_gap={"has_news": True, "is_stale": False, "gap_hours": 0.0,
                      "coverage_gaps": [], "newest_news_at": 1_795_600_000, "note": "ok"},
        )
        self.assertLess(len(packet["news_text"]), intel_weights.BODY_TRUNCATE_CHARS + 200)
        self.assertIn("HEAD", packet["news_text"])
        self.assertIn("TAIL", packet["news_text"])

    def test_short_body_untouched(self):
        from pipeline.intel_packet import build_task_packet

        packet = build_task_packet(
            run_id="r", business_date="2026-11-26", input_cutoff=1_795_600_000,
            news=[{"id": "n1", "title": "T", "published": 1_795_600_000,
                   "story_body": "short body here"}],
            events=[_event()], thread_history=[],
            data_gap={"has_news": True, "is_stale": False, "gap_hours": 0.0,
                      "coverage_gaps": [], "newest_news_at": 1_795_600_000, "note": "ok"},
        )
        self.assertIn("short body here", packet["news_text"])


if __name__ == "__main__":
    unittest.main()