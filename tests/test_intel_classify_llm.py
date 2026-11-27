"""Tests for LLM batch classification and gist extraction (T2).

Only events the deterministic layer could not classify are sent. The LLM must
return strict JSON; anything malformed is dropped rather than guessed, and a
partial batch failure must not lose the events that did succeed.
"""
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _event(eid, title, markets=None, symbols=None):
    return {"event_id": eid, "title_en": title, "title_zh": "",
            "markets": markets or [], "symbols": symbols or [],
            "providers": ["Reuters"], "score": 2.0, "member_ids": [eid]}


def _reply(items):
    return {"content": json.dumps({"labels": items}, ensure_ascii=False),
            "raw": {"ok": True}, "model": "deepseek-v4.1-flash-1017", "usage": {}}


class BatchPromptTest(unittest.TestCase):
    def test_prompt_contains_ids_and_titles_only(self):
        from pipeline.intel_classify_llm import build_classify_prompt

        events = [_event("e1", "Canada payrolls climb"),
                  _event("e2", "Mexico raises growth forecast")]
        prompt = build_classify_prompt(events)
        self.assertIn("e1", prompt)
        self.assertIn("Canada payrolls climb", prompt)
        self.assertIn("e2", prompt)

    def test_prompt_lists_allowed_topics(self):
        from pipeline.intel_classify_llm import build_classify_prompt

        prompt = build_classify_prompt([_event("e1", "x")])
        for topic in ("macro_policy", "central_bank", "crypto", "commodity"):
            self.assertIn(topic, prompt)

    def test_prompt_forbids_fabrication(self):
        from pipeline.intel_classify_llm import build_classify_prompt

        prompt = build_classify_prompt([_event("e1", "x")])
        self.assertIn("不要", prompt)


class ParsingTest(unittest.TestCase):
    def test_valid_reply_parsed(self):
        from pipeline.intel_classify_llm import parse_labels

        out = parse_labels({"labels": [
            {"event_id": "e1", "topic": "macro_policy", "region": "OTHER",
             "nature": "fact", "gist": "加拿大9月就业增长"},
        ]}, known_ids={"e1"})
        self.assertIn("e1", out)
        self.assertEqual(out["e1"]["topic"], "macro_policy")
        self.assertEqual(out["e1"]["source"], "llm")

    def test_unknown_event_id_dropped(self):
        from pipeline.intel_classify_llm import parse_labels

        out = parse_labels({"labels": [
            {"event_id": "ghost", "topic": "crypto", "nature": "fact", "gist": "x"}]},
            known_ids={"e1"})
        self.assertEqual(out, {})

    def test_invalid_topic_dropped(self):
        from pipeline.intel_classify_llm import parse_labels

        out = parse_labels({"labels": [
            {"event_id": "e1", "topic": "nonsense", "nature": "fact", "gist": "x"}]},
            known_ids={"e1"})
        self.assertEqual(out, {})

    def test_invalid_nature_defaults_to_fact(self):
        from pipeline.intel_classify_llm import parse_labels

        out = parse_labels({"labels": [
            {"event_id": "e1", "topic": "crypto", "nature": "weird", "gist": "x"}]},
            known_ids={"e1"})
        self.assertEqual(out["e1"]["nature"], "fact")

    def test_gist_length_capped(self):
        from pipeline.intel_classify_llm import parse_labels

        out = parse_labels({"labels": [
            {"event_id": "e1", "topic": "crypto", "nature": "fact",
             "gist": "很长的提炼" * 30}]}, known_ids={"e1"})
        self.assertLessEqual(len(out["e1"]["gist"]), 60)

    def test_missing_gist_is_allowed_but_marked(self):
        from pipeline.intel_classify_llm import parse_labels

        out = parse_labels({"labels": [
            {"event_id": "e1", "topic": "crypto", "nature": "fact"}]}, known_ids={"e1"})
        self.assertEqual(out["e1"]["gist"], "")

    def test_non_dict_reply_yields_nothing(self):
        from pipeline.intel_classify_llm import parse_labels

        self.assertEqual(parse_labels(None, known_ids={"e1"}), {})
        self.assertEqual(parse_labels({"labels": "nope"}, known_ids={"e1"}), {})


class BatchRunTest(unittest.TestCase):
    def test_only_unclassified_events_are_sent(self):
        from pipeline import intel_classify_llm

        events = [_event("e1", "Bitcoin slides", markets=["crypto"]),
                  _event("e2", "Something ambiguous")]
        already = {"e1": {"topic": "crypto"}}
        sent_batches = []

        def fake_complete(messages, **kw):
            sent_batches.append(messages[0]["content"])
            return _reply([{"event_id": "e2", "topic": "other", "nature": "fact",
                            "gist": "某事件"}])

        with patch.object(intel_classify_llm.qianwen_client, "complete",
                          side_effect=fake_complete):
            out = intel_classify_llm.classify_with_llm(events, existing=already)

        self.assertEqual(len(out), 1)
        self.assertIn("e2", out)
        self.assertNotIn("e1", "".join(sent_batches).replace("e1 ", ""))

    def test_batches_are_chunked(self):
        from pipeline import intel_classify_llm

        events = [_event(f"e{i}", f"Story {i}") for i in range(25)]
        calls = []

        def fake_complete(messages, **kw):
            calls.append(1)
            return _reply([])

        with patch.object(intel_classify_llm.qianwen_client, "complete",
                          side_effect=fake_complete):
            intel_classify_llm.classify_with_llm(events, existing={}, batch_size=10)
        self.assertEqual(len(calls), 3)

    def test_failed_batch_does_not_lose_others(self):
        from pipeline import intel_classify_llm

        events = [_event(f"e{i}", f"Story {i}") for i in range(4)]
        state = {"n": 0}

        def flaky(messages, **kw):
            state["n"] += 1
            if state["n"] == 1:
                return _reply([{"event_id": "e0", "topic": "crypto",
                                "nature": "fact", "gist": "a"}])
            raise intel_classify_llm.qianwen_client.QianwenError("boom")

        with patch.object(intel_classify_llm.qianwen_client, "complete", side_effect=flaky):
            out = intel_classify_llm.classify_with_llm(events, existing={}, batch_size=2)
        self.assertIn("e0", out, "successful batch must survive a later failure")

    def test_empty_input_makes_no_call(self):
        from pipeline import intel_classify_llm

        def boom(*a, **kw):
            raise AssertionError("should not call the model")

        with patch.object(intel_classify_llm.qianwen_client, "complete", side_effect=boom):
            self.assertEqual(intel_classify_llm.classify_with_llm([], existing={}), {})

    def test_all_already_classified_makes_no_call(self):
        from pipeline import intel_classify_llm

        events = [_event("e1", "Bitcoin slides", markets=["crypto"])]
        with patch.object(intel_classify_llm.qianwen_client, "complete",
                          side_effect=AssertionError("should not call")):
            out = intel_classify_llm.classify_with_llm(
                events, existing={"e1": {"topic": "crypto"}})
        self.assertEqual(out, {})

    def test_model_and_usage_recorded(self):
        from pipeline import intel_classify_llm

        with patch.object(intel_classify_llm.qianwen_client, "complete",
                          return_value=_reply([{"event_id": "e1", "topic": "other",
                                                "nature": "fact", "gist": "g"}])):
            out = intel_classify_llm.classify_with_llm([_event("e1", "x")], existing={})
        self.assertEqual(out["e1"]["model"], "deepseek-v4.1-flash-1017")


class TokenBudgetRegressionTest(unittest.TestCase):
    """100 events at max_tokens=8000 returned an EMPTY answer in production:
    thinking consumed the whole shared budget. The request must scale."""

    def test_budget_scales_with_batch_size(self):
        from pipeline import intel_classify_llm

        seen = {}

        def capture(messages, **kw):
            seen.update(kw)
            return _reply([])

        events = [_event(f"e{i}", f"Story {i}") for i in range(100)]
        with patch.object(intel_classify_llm.qianwen_client, "complete",
                          side_effect=capture):
            intel_classify_llm.classify_with_llm(events, existing={}, batch_size=100)
        self.assertGreater(seen.get("max_tokens", 0), 8000,
                           "100-event batch needs more than the flat 8000 that failed")

    def test_empty_reply_triggers_smaller_retry(self):
        from pipeline import intel_classify_llm

        calls = []

        def flaky(messages, **kw):
            calls.append(len(messages[0]["content"]))
            if len(calls) == 1:
                return _reply([])           # empty, as production did
            return _reply([{"event_id": "e0", "topic": "crypto",
                            "nature": "fact", "gist": "g"}])

        events = [_event(f"e{i}", f"Story {i}") for i in range(20)]
        with patch.object(intel_classify_llm.qianwen_client, "complete", side_effect=flaky):
            out = intel_classify_llm.classify_with_llm(events, existing={}, batch_size=20)
        self.assertGreaterEqual(len(calls), 2, "empty reply must be retried smaller")
        self.assertIn("e0", out)

    def test_small_batch_empty_reply_not_retried_forever(self):
        from pipeline import intel_classify_llm

        calls = []

        def always_empty(messages, **kw):
            calls.append(1)
            return _reply([])

        events = [_event(f"e{i}", f"Story {i}") for i in range(5)]
        with patch.object(intel_classify_llm.qianwen_client, "complete",
                          side_effect=always_empty):
            out = intel_classify_llm.classify_with_llm(events, existing={}, batch_size=5)
        self.assertEqual(out, {})
        self.assertEqual(len(calls), 1, "a tiny batch should not loop")


if __name__ == "__main__":
    unittest.main()