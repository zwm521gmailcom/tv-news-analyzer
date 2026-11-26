"""Lifecycle tests for the intelligence cycle (P2 Task 9)."""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CUTOFF = 1_795_600_000


def _seed_news(db_path, n=6):
    with sqlite3.connect(db_path) as conn:
        for i in range(n):
            conn.execute(
                """INSERT INTO raw_news
                   (id, title, published, fetched_at, lang, market, urgency, provider,
                    symbols, story_body, raw_json)
                   VALUES (?, ?, ?, ?, 'en', ?, ?, ?, '[]', ?, '{}')""",
                (f"n{i}", f"Distinct macro subject number {i} on rates", CUTOFF - 600 * i,
                 CUTOFF - 600 * i, ["index", "futures", "forex"][i % 3],
                 1 if i < 2 else 2, ["Reuters", "Dow Jones Newswires", "PANews"][i % 3],
                 "body " * 200))
        conn.commit()


def _good_result(packet):
    ids = [r["id"] for r in packet["news"]][:2]
    return {
        "protocol": "tv-news-intel-narrative/v1",
        "run_id": packet["run_id"],
        "input_hash": packet["input_hash"],
        "generated_at": packet["input_cutoff"] + 60,
        "threads": [{
            "slug": "rate-path", "title": "利率路径", "status": "developing",
            "summary": "通胀与就业信号分歧。", "mechanism": "利率预期传导至美元。",
            "affected_symbols": [], "watch_points": ["下次 CPI"],
            "links": [{"seq": 1, "kind": "trigger", "claim": "数据分歧",
                       "evidence_news_ids": ids, "confidence": 0.7}],
            "scenarios": [{"label": "基准", "probability": 1.0, "narrative": "渐进宽松",
                           "trigger_conditions": ["CPI 同比低于 3%"],
                           "falsifiers": ["CPI 同比高于 3.5%"], "due_date": "2026-12-15"}],
        }],
    }


class CycleTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.task_root = tempfile.mkdtemp(prefix="intel-jobs-")
        self._old_db = settings.DB_PATH
        self._old_root = getattr(settings, "INTEL_TASK_ROOT", "")
        settings.DB_PATH = self.db_path
        settings.INTEL_TASK_ROOT = self.task_root
        asyncio.run(init_db())
        _seed_news(self.db_path)

    def tearDown(self):
        import shutil

        from config import settings

        settings.DB_PATH = self._old_db
        settings.INTEL_TASK_ROOT = self._old_root
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass
        shutil.rmtree(self.task_root, ignore_errors=True)

    def test_prepare_writes_task_atomically(self):
        from pipeline.intel_cycle import prepare_run

        out = prepare_run(business_date="2026-11-26", input_cutoff=CUTOFF)
        self.assertTrue(out["ok"])
        self.assertTrue(os.path.exists(out["task_path"]))
        packet = json.load(open(out["task_path"], encoding="utf-8"))
        self.assertEqual(packet["input_hash"], out["input_hash"])
        self.assertTrue(packet["news"])
        self.assertIn("data_gap", packet)

    def test_prepare_is_idempotent_for_same_key(self):
        from pipeline.intel_cycle import prepare_run

        a = prepare_run(business_date="2026-11-26", input_cutoff=CUTOFF)
        b = prepare_run(business_date="2026-11-26", input_cutoff=CUTOFF)
        self.assertEqual(a["run_id"], b["run_id"])
        self.assertEqual(a["input_hash"], b["input_hash"])

    def test_reason_captures_raw_output_on_success(self):
        from pipeline import intel_cycle

        prepared = intel_cycle.prepare_run(business_date="2026-11-26", input_cutoff=CUTOFF)
        packet = json.load(open(prepared["task_path"], encoding="utf-8"))
        reply = _good_result(packet)
        with patch.object(intel_cycle.qianwen_client, "complete",
                          return_value={"content": json.dumps(reply), "raw": {"id": "resp"},
                                        "model": "deepseek-v4.1-flash-1017", "usage": {}}):
            out = intel_cycle.reason_run(prepared["run_id"])
        self.assertTrue(out["ok"])
        self.assertTrue(os.path.exists(out["result_path"]))
        self.assertTrue(os.path.exists(out["raw_path"]))

    def test_reason_keeps_artifacts_on_failure(self):
        from pipeline import intel_cycle

        prepared = intel_cycle.prepare_run(business_date="2026-11-26", input_cutoff=CUTOFF)
        with patch.object(intel_cycle.qianwen_client, "complete",
                          return_value={"content": "not json", "raw": {"id": "r"},
                                        "model": "m", "usage": {}}):
            out = intel_cycle.reason_run(prepared["run_id"])
        self.assertFalse(out["ok"])
        self.assertTrue(os.path.exists(out["raw_path"]), "raw reply must survive a failure")

    def test_commit_validates_then_writes_receipt(self):
        from pipeline import intel_cycle

        prepared = intel_cycle.prepare_run(business_date="2026-11-26", input_cutoff=CUTOFF)
        packet = json.load(open(prepared["task_path"], encoding="utf-8"))
        with patch.object(intel_cycle.qianwen_client, "complete",
                          return_value={"content": json.dumps(_good_result(packet)),
                                        "raw": {}, "model": "m", "usage": {}}):
            intel_cycle.reason_run(prepared["run_id"])
        out = intel_cycle.commit_run(prepared["run_id"])
        self.assertTrue(out["ok"])
        self.assertTrue(os.path.exists(out["receipt_path"]))
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM intel_threads").fetchone()[0], 1)

    def test_commit_rejects_bad_result_without_writing(self):
        from pipeline import intel_cycle

        prepared = intel_cycle.prepare_run(business_date="2026-11-26", input_cutoff=CUTOFF)
        path = os.path.join(self.task_root, prepared["run_id"], "result.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"protocol": "tv-news-intel-narrative/v1", "run_id": "wrong"}, f)
        out = intel_cycle.commit_run(prepared["run_id"])
        self.assertFalse(out["ok"])
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM intel_threads").fetchone()[0], 0)

    def test_status_does_not_mutate(self):
        from pipeline import intel_cycle

        prepared = intel_cycle.prepare_run(business_date="2026-11-26", input_cutoff=CUTOFF)
        before = os.listdir(os.path.join(self.task_root, prepared["run_id"]))
        intel_cycle.run_status(prepared["run_id"])
        after = os.listdir(os.path.join(self.task_root, prepared["run_id"]))
        self.assertEqual(sorted(before), sorted(after))

    def test_full_cycle_rerun_is_idempotent(self):
        from pipeline import intel_cycle

        prepared = intel_cycle.prepare_run(business_date="2026-11-26", input_cutoff=CUTOFF)
        packet = json.load(open(prepared["task_path"], encoding="utf-8"))
        fake = {"content": json.dumps(_good_result(packet)), "raw": {}, "model": "m", "usage": {}}
        with patch.object(intel_cycle.qianwen_client, "complete", return_value=fake):
            intel_cycle.reason_run(prepared["run_id"])
        intel_cycle.commit_run(prepared["run_id"])
        intel_cycle.commit_run(prepared["run_id"])
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM intel_scenarios").fetchone()[0], 1)

    def test_artifacts_live_under_task_root(self):
        from pipeline import intel_cycle

        prepared = intel_cycle.prepare_run(business_date="2026-11-26", input_cutoff=CUTOFF)
        self.assertTrue(prepared["task_path"].startswith(self.task_root))


class EvidenceDedupeTest(unittest.TestCase):
    """One full body per event; other reports keep their citation."""

    def test_duplicate_bodies_collapse_but_ids_survive(self):
        from pipeline.intel_cycle import _dedupe_evidence

        rows = [
            {"id": "a", "title": "Story", "story_body": "short"},
            {"id": "b", "title": "Story", "story_body": "much longer body " * 40},
            {"id": "c", "title": "Story", "story_body": "medium body"},
        ]
        events = [{"event_id": "e1", "member_ids": ["a", "b", "c"]}]
        out = _dedupe_evidence(rows, events)
        self.assertEqual({r["id"] for r in out}, {"a", "b", "c"})
        bodies = {r["id"]: (r.get("story_body") or "") for r in out}
        self.assertTrue(bodies["b"], "longest report keeps its body")
        self.assertEqual(bodies["a"], "")
        self.assertEqual(bodies["c"], "")

    def test_single_member_event_keeps_body(self):
        from pipeline.intel_cycle import _dedupe_evidence

        rows = [{"id": "a", "title": "Story", "story_body": "only one"}]
        out = _dedupe_evidence(rows, [{"event_id": "e1", "member_ids": ["a"]}])
        self.assertEqual(out[0]["story_body"], "only one")

    def test_unknown_member_ignored(self):
        from pipeline.intel_cycle import _dedupe_evidence

        out = _dedupe_evidence([{"id": "a", "story_body": "x"}],
                               [{"event_id": "e1", "member_ids": ["a", "ghost"]}])
        self.assertEqual([r["id"] for r in out], ["a"])


if __name__ == "__main__":
    unittest.main()