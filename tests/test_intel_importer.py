"""Safety tests for narrative validation and transactional import (P2 Task 8).

The importer is the only write boundary. Model output is untrusted: anything
that cannot be tied to the exact packet, or that would put an unverifiable claim
in front of a user, must be rejected before a single row lands.
"""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CUTOFF = 1_795_600_000


def _packet(**overrides):
    from pipeline.intel_packet import build_task_packet

    payload = {
        "run_id": "run-1",
        "business_date": "2026-11-26",
        "input_cutoff": CUTOFF,
        "news": [
            {"id": "n1", "title": "Fed holds rates", "published": CUTOFF - 3600,
             "provider": "Reuters", "market": "index", "story_body": "body"},
            {"id": "n2", "title": "CPI cools", "published": CUTOFF - 7200,
             "provider": "Reuters", "market": "economic", "story_body": "body"},
        ],
        "events": [{"event_id": "ev1", "member_ids": ["n1"], "score": 3.0}],
        "thread_history": [],
        "data_gap": {"has_news": True, "is_stale": False, "gap_hours": 1.0,
                     "coverage_gaps": [], "newest_news_at": CUTOFF - 3600, "note": "fresh"},
    }
    payload.update(overrides)
    return build_task_packet(**payload)


def _result(packet, **overrides):
    base = {
        "protocol": "tv-news-intel-narrative/v1",
        "run_id": packet["run_id"],
        "input_hash": packet["input_hash"],
        "generated_at": CUTOFF + 60,
        "threads": [{
            "slug": "fed-path",
            "title": "美联储政策路径",
            "status": "developing",
            "summary": "通胀回落但就业韧性使降息节奏存疑。",
            "mechanism": "利率预期通过美元与实际利率传导至风险资产。",
            "affected_symbols": [{"symbol": "TVC:DXY", "direction": "down",
                                  "channel": "rate expectations", "confidence": 0.6}],
            "watch_points": ["下次 CPI"],
            "links": [
                {"seq": 1, "kind": "trigger", "claim": "CPI 回落",
                 "evidence_news_ids": ["n2"], "confidence": 0.8},
                {"seq": 2, "kind": "impact", "claim": "美元承压",
                 "evidence_news_ids": ["n1"], "confidence": 0.6},
            ],
            "scenarios": [
                {"label": "基准", "probability": 0.6, "narrative": "渐进降息",
                 "trigger_conditions": ["下次 CPI 同比低于 3%"],
                 "falsifiers": ["下次 CPI 同比高于 3.5%"], "due_date": "2026-12-15"},
                {"label": "下行", "probability": 0.4, "narrative": "暂停降息",
                 "trigger_conditions": ["非农新增高于 20 万"],
                 "falsifiers": ["非农新增低于 10 万"], "due_date": "2026-12-15"},
            ],
        }],
    }
    base.update(overrides)
    return base


class ValidationRejectionTest(unittest.TestCase):
    def setUp(self):
        self.packet = _packet()

    def _reject(self, result, needle=None):
        from pipeline.intel_importer import IntelValidationError, validate_result

        with self.assertRaises(IntelValidationError) as ctx:
            validate_result(self.packet, result)
        if needle:
            self.assertIn(needle, str(ctx.exception).lower())

    def test_valid_result_passes(self):
        from pipeline.intel_importer import validate_result

        out = validate_result(self.packet, _result(self.packet))
        self.assertEqual(out["run_id"], "run-1")

    def test_hash_mismatch_rejected(self):
        self._reject(_result(self.packet, input_hash="b" * 64), "hash")

    def test_run_id_mismatch_rejected(self):
        self._reject(_result(self.packet, run_id="other"), "run_id")

    def test_unknown_news_id_rejected(self):
        r = _result(self.packet)
        r["threads"][0]["links"][0]["evidence_news_ids"] = ["does-not-exist"]
        self._reject(r, "news")

    def test_time_reversal_rejected(self):
        self._reject(_result(self.packet, generated_at=CUTOFF - 10), "cutoff")

    def test_probabilities_not_summing_to_one_rejected(self):
        r = _result(self.packet)
        r["threads"][0]["scenarios"][0]["probability"] = 0.9
        self._reject(r, "probabilit")

    def test_empty_trigger_conditions_rejected(self):
        r = _result(self.packet)
        r["threads"][0]["scenarios"][0]["trigger_conditions"] = []
        self._reject(r)

    def test_empty_falsifiers_rejected(self):
        r = _result(self.packet)
        r["threads"][0]["scenarios"][0]["falsifiers"] = []
        self._reject(r)

    def test_unfalsifiable_wording_rejected(self):
        """'Sentiment improves' cannot be observed, so it is not a scenario."""
        r = _result(self.packet)
        r["threads"][0]["scenarios"][0]["trigger_conditions"] = ["市场情绪转好"]
        self._reject(r, "observ")

    def test_extra_top_level_field_rejected(self):
        self._reject(_result(self.packet, surprise={"x": 1}))

    def test_empty_threads_rejected(self):
        self._reject(_result(self.packet, threads=[]))

    def test_duplicate_scenario_label_rejected(self):
        r = _result(self.packet)
        r["threads"][0]["scenarios"][1]["label"] = "基准"
        self._reject(r)

    def test_link_seq_must_be_contiguous(self):
        r = _result(self.packet)
        r["threads"][0]["links"][1]["seq"] = 5
        self._reject(r)

    def test_stale_data_forbids_current_tense(self):
        stale = _packet(data_gap={"has_news": True, "is_stale": True, "gap_hours": 900.0,
                                  "coverage_gaps": [], "newest_news_at": CUTOFF - 900 * 3600,
                                  "note": "historical only"})
        from pipeline.intel_importer import IntelValidationError, validate_result

        r = _result(stale)
        r["threads"][0]["summary"] = "当前市场正在定价降息。"
        with self.assertRaises(IntelValidationError):
            validate_result(stale, r)


class TransactionalImportTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        with sqlite3.connect(self.db_path) as conn:
            for nid, title in (("n1", "Fed holds rates"), ("n2", "CPI cools")):
                conn.execute(
                    """INSERT INTO raw_news (id, title, published, fetched_at, lang, market)
                       VALUES (?, ?, ?, ?, 'en', 'index')""",
                    (nid, title, CUTOFF - 3600, CUTOFF - 3600))
            conn.commit()
        self.packet = _packet()

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def _counts(self):
        with sqlite3.connect(self.db_path) as conn:
            return tuple(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                         for t in ("intel_threads", "intel_links", "intel_scenarios"))

    def test_import_writes_all_three_tables(self):
        from pipeline.intel_importer import import_narrative

        out = asyncio.run(import_narrative(self.packet, _result(self.packet)))
        self.assertTrue(out["ok"])
        threads, links, scenarios = self._counts()
        self.assertEqual(threads, 1)
        self.assertEqual(links, 2)
        self.assertEqual(scenarios, 2)

    def test_reimport_same_run_is_idempotent(self):
        from pipeline.intel_importer import import_narrative

        asyncio.run(import_narrative(self.packet, _result(self.packet)))
        first = self._counts()
        asyncio.run(import_narrative(self.packet, _result(self.packet)))
        self.assertEqual(self._counts(), first)

    def test_late_failure_rolls_back_everything(self):
        from unittest.mock import patch

        from pipeline import intel_importer

        real = intel_importer._insert_scenarios

        def boom(*a, **kw):
            raise RuntimeError("simulated late failure")

        with patch.object(intel_importer, "_insert_scenarios", side_effect=boom):
            with self.assertRaises(RuntimeError):
                asyncio.run(intel_importer.import_narrative(self.packet, _result(self.packet)))
        self.assertEqual(self._counts(), (0, 0, 0), "rollback must leave no partial rows")

    def test_invalid_result_writes_nothing(self):
        from pipeline.intel_importer import IntelValidationError, import_narrative

        bad = _result(self.packet, input_hash="c" * 64)
        with self.assertRaises(IntelValidationError):
            asyncio.run(import_narrative(self.packet, bad))
        self.assertEqual(self._counts(), (0, 0, 0))

    def test_raw_news_is_never_modified(self):
        from pipeline.intel_importer import import_narrative

        with sqlite3.connect(self.db_path) as conn:
            before = conn.execute("SELECT COUNT(*) FROM raw_news").fetchone()[0]
        asyncio.run(import_narrative(self.packet, _result(self.packet)))
        with sqlite3.connect(self.db_path) as conn:
            after = conn.execute("SELECT COUNT(*) FROM raw_news").fetchone()[0]
        self.assertEqual(before, after)

    def test_second_run_appends_new_version(self):
        from pipeline.intel_importer import import_narrative

        asyncio.run(import_narrative(self.packet, _result(self.packet)))
        p2 = _packet(run_id="run-2")
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE raw_news SET published=? WHERE id='n1'", (CUTOFF - 1800,))
            conn.commit()
        asyncio.run(import_narrative(p2, _result(p2)))
        with sqlite3.connect(self.db_path) as conn:
            runs = {r[0] for r in conn.execute("SELECT DISTINCT run_id FROM intel_links")}
            threads = conn.execute("SELECT COUNT(*) FROM intel_threads").fetchone()[0]
        self.assertEqual(runs, {"run-1", "run-2"})
        self.assertEqual(threads, 1, "same slug continues one thread across runs")


class ObservabilityRegressionTest(unittest.TestCase):
    """Four production rejections of verifiable conditions; all must pass now.

    Each was once "fixed" by adding verbs to a whitelist, and the next run found
    a new blind spot. The check is now a mood blacklist plus a vagueness floor.
    """

    def test_all_historical_false_positives_are_accepted(self):
        from pipeline.intel_importer import _is_observable

        for text in (
            "公开宣布推迟或取消原定AI相关债券发行",
            "英国央行明确称AI融资未对主权债市场产生可观测外溢",
            "无任何书面贸易协议",
            "BOE后续金融稳定报告不再扩大AI融资风险表述",
            "标普在2026-12-31前撤销英伟达信用观察负面并确认投资级评级",
            "OPEC+会议决定维持现有产量配额",
            "美国贸易代表办公室宣布最终税率",
            "2027-01-31前英伟达评级未被下调",
        ):
            self.assertTrue(_is_observable(text), text)

    def test_mood_statements_rejected(self):
        from pipeline.intel_importer import _is_observable

        for text in ("市场情绪转好", "投资者信心恢复", "sentiment improves",
                     "氛围改善", "风险偏好回升", "market mood brightens"):
            self.assertFalse(_is_observable(text), text)

    def test_unanchored_one_liners_rejected(self):
        from pipeline.intel_importer import _is_observable

        for text in ("情况变好", "形势变化", "变好了", "ok", "市场好转"):
            self.assertFalse(_is_observable(text), text)

    def test_short_but_specific_conditions_accepted(self):
        """Short is not the same as vague: '利率不变或上调' is checkable."""
        from pipeline.intel_importer import _is_observable

        for text in ("利率不变或上调", "CPI 低于 3%", "布伦特突破 100 美元"):
            self.assertTrue(_is_observable(text), text)

    def test_empty_rejected(self):
        from pipeline.intel_importer import _is_observable

        self.assertFalse(_is_observable(""))
        self.assertFalse(_is_observable("   "))

if __name__ == "__main__":
    unittest.main()