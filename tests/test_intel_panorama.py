"""Tests for the classified-events panorama injected into the reasoning prompt (T5).

Before this, reasoning only saw the top 40 events — 3% of the day. The panorama
gives it the shape of the whole day: how many events per topic, and which
representative stories sit in each. Cost is bounded (~3-4k tokens) by sending
gists, not bodies.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _label(eid, topic, gist, title=None, score=None):
    return {"event_id": eid, "topic": topic, "gist": gist,
            "title": title or f"Title {eid}", "score": score}


class PanoramaTest(unittest.TestCase):
    def test_counts_every_event_including_unselected(self):
        from pipeline.intel_panorama import build_panorama

        labels = [_label(f"e{i}", "crypto", f"加密事件 {i}") for i in range(10)]
        labels += [_label(f"m{i}", "macro_policy", f"宏观事件 {i}") for i in range(3)]
        out = build_panorama(labels)
        self.assertEqual(out["total"], 13)
        counts = {t["topic"]: t["count"] for t in out["topics"]}
        self.assertEqual(counts["crypto"], 10)
        self.assertEqual(counts["macro_policy"], 3)

    def test_topics_sorted_by_volume(self):
        from pipeline.intel_panorama import build_panorama

        labels = ([_label(f"a{i}", "crypto", "x") for i in range(5)]
                  + [_label(f"b{i}", "commodity", "y") for i in range(9)])
        out = build_panorama(labels)
        self.assertEqual(out["topics"][0]["topic"], "commodity")

    def test_representatives_are_limited_per_topic(self):
        from pipeline.intel_panorama import build_panorama

        labels = [_label(f"e{i}", "crypto", f"gist {i}") for i in range(20)]
        out = build_panorama(labels, per_topic=5)
        crypto = next(t for t in out["topics"] if t["topic"] == "crypto")
        self.assertLessEqual(len(crypto["samples"]), 5)

    def test_only_labelled_events_with_gist_are_sampled(self):
        from pipeline.intel_panorama import build_panorama

        labels = [_label("e1", "crypto", "有提炼"), _label("e2", "crypto", "")]
        out = build_panorama(labels)
        crypto = next(t for t in out["topics"] if t["topic"] == "crypto")
        self.assertEqual(len(crypto["samples"]), 1)

    def test_render_is_text_and_bounded(self):
        from pipeline.intel_panorama import build_panorama, render_panorama

        labels = [_label(f"e{i}", "crypto", f"加密事件{i}") for i in range(40)]
        text = render_panorama(build_panorama(labels, per_topic=3))
        self.assertIn("加密", text)
        self.assertLess(len(text), 4000, "panorama must stay compact")

    def test_render_mentions_total(self):
        from pipeline.intel_panorama import build_panorama, render_panorama

        labels = [_label("e1", "crypto", "x")]
        text = render_panorama(build_panorama(labels))
        self.assertIn("1", text)

    def test_empty_labels_yield_empty_text(self):
        from pipeline.intel_panorama import build_panorama, render_panorama

        out = build_panorama([])
        self.assertEqual(out["total"], 0)
        self.assertEqual(render_panorama(out), "")

    def test_topic_names_translated(self):
        from pipeline.intel_panorama import TOPIC_ZH

        self.assertEqual(TOPIC_ZH["central_bank"], "央行")
        self.assertEqual(TOPIC_ZH["crypto"], "加密")


class PanoramaInPacketTest(unittest.TestCase):
    def test_prompt_includes_panorama_when_present(self):
        from pipeline.intel_cycle import _build_prompt
        from pipeline.intel_panorama import build_panorama

        packet = {
            "run_id": "r1", "input_hash": "a" * 64, "input_cutoff": 1,
            "business_date": "2026-11-27",
            "data_gap": {"has_news": True, "is_stale": False, "gap_hours": 0,
                         "coverage_gaps": [], "note": "ok"},
            "events": [], "news_text": "",
            "panorama": build_panorama([_label("e1", "crypto", "加密事件")]),
        }
        prompt = _build_prompt(packet)
        self.assertIn("全景", prompt)
        self.assertIn("加密事件", prompt)

    def test_prompt_without_panorama_still_works(self):
        from pipeline.intel_cycle import _build_prompt

        packet = {
            "run_id": "r1", "input_hash": "a" * 64, "input_cutoff": 1,
            "business_date": "2026-11-27",
            "data_gap": {"has_news": True, "is_stale": False, "gap_hours": 0,
                         "coverage_gaps": [], "note": "ok"},
            "events": [], "news_text": "",
        }
        prompt = _build_prompt(packet)
        self.assertNotIn("全景", prompt)


if __name__ == "__main__":
    unittest.main()