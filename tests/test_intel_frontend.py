"""Tests for the narrative intelligence page and its API (P3 Task 11)."""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CUTOFF = 1_795_600_000


def _seed(db_path):
    with sqlite3.connect(db_path) as conn:
        for nid, title in (("n1", "Fed holds rates"), ("n2", "CPI cools")):
            conn.execute(
                """INSERT INTO raw_news (id, title, published, fetched_at, lang, market)
                   VALUES (?, ?, ?, ?, 'en', 'index')""",
                (nid, title, CUTOFF - 3600, CUTOFF - 3600))
        conn.execute(
            """INSERT INTO intel_threads
               (thread_id, slug, title, status, first_run_id, last_run_id, created_at,
                updated_at, summary, mechanism, affected_symbols, watch_points)
               VALUES ('th_fed-path','fed-path','美联储政策路径','developing','r1','r1',
                       ?, ?, '通胀回落但就业韧性使节奏存疑。','利率预期传导至美元。', ?, ?)""",
            (CUTOFF, CUTOFF,
             json.dumps([{"symbol": "TVC:DXY", "direction": "down",
                          "channel": "rate expectations", "confidence": 0.6}]),
             json.dumps(["下次 CPI"])))
        conn.execute(
            """INSERT INTO intel_links
               (thread_id, run_id, seq, kind, claim, evidence_news_ids, confidence, created_at)
               VALUES ('th_fed-path','r1',1,'trigger','CPI 回落', ?, 0.8, ?)""",
            (json.dumps(["n2"]), CUTOFF))
        conn.execute(
            """INSERT INTO intel_scenarios
               (thread_id, run_id, label, probability, narrative, trigger_conditions,
                falsifiers, due_date, outcome, created_at)
               VALUES ('th_fed-path','r1','基准',0.6,'渐进降息', ?, ?, '2026-12-15','pending', ?)""",
            (json.dumps(["下次 CPI 同比低于 3%"]), json.dumps(["下次 CPI 同比高于 3.5%"]), CUTOFF))
        conn.commit()


class IntelNarrativeApiTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db
        import web.server as server

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        server._settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        _seed(self.db_path)
        self.server = server
        server.app.config["TESTING"] = True
        self.client = server.app.test_client()

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        self.server._settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_threads_endpoint_returns_ok(self):
        r = self.client.get("/api/intel/threads")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertTrue(d["ok"])
        self.assertEqual(len(d["threads"]), 1)

    def test_thread_includes_links_and_scenarios(self):
        d = self.client.get("/api/intel/threads").get_json()
        th = d["threads"][0]
        self.assertEqual(len(th["links"]), 1)
        self.assertEqual(len(th["scenarios"]), 1)
        self.assertEqual(th["links"][0]["evidence_news_ids"], ["n2"])

    def test_evidence_titles_are_resolved(self):
        d = self.client.get("/api/intel/threads").get_json()
        ev = d["threads"][0]["links"][0]["evidence"]
        self.assertTrue(ev)
        self.assertEqual(ev[0]["id"], "n2")
        self.assertIn("title", ev[0])

    def test_scenario_exposes_triggers_and_falsifiers(self):
        d = self.client.get("/api/intel/threads").get_json()
        sc = d["threads"][0]["scenarios"][0]
        self.assertTrue(sc["trigger_conditions"])
        self.assertTrue(sc["falsifiers"])
        self.assertEqual(sc["outcome"], "pending")

    def test_status_filter(self):
        d = self.client.get("/api/intel/threads?status=emerging").get_json()
        self.assertEqual(d["threads"], [])

    def test_single_thread_endpoint(self):
        d = self.client.get("/api/intel/threads/th_fed-path").get_json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["thread"]["slug"], "fed-path")

    def test_unknown_thread_is_404(self):
        self.assertEqual(self.client.get("/api/intel/threads/nope").status_code, 404)

    def test_read_only(self):
        with sqlite3.connect(self.db_path) as conn:
            before = conn.execute("SELECT COUNT(*) FROM intel_threads").fetchone()[0]
        self.client.get("/api/intel/threads")
        with sqlite3.connect(self.db_path) as conn:
            after = conn.execute("SELECT COUNT(*) FROM intel_threads").fetchone()[0]
        self.assertEqual(before, after)

    def test_no_credentials_leak(self):
        raw = self.client.get("/api/intel/threads").get_data(as_text=True)
        for needle in ("DASHSCOPE", "MINIMAX_API_KEY", "sk-"):
            self.assertNotIn(needle, raw)

    def test_intel_page_serves(self):
        self.assertEqual(self.client.get("/intel").status_code, 200)

    def test_empty_db_is_not_an_error(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM intel_scenarios")
            conn.execute("DELETE FROM intel_links")
            conn.execute("DELETE FROM intel_threads")
            conn.commit()
        d = self.client.get("/api/intel/threads").get_json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["threads"], [])


class IntelFrontendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = open(os.path.join(ROOT, "web", "intel.html"), encoding="utf-8").read()
        cls.js = open(os.path.join(ROOT, "web", "intel.js"), encoding="utf-8").read()

    def test_evidence_ids_render_as_references(self):
        self.assertIn("evidence", self.js)
        self.assertIn("/api/news", self.js + self.html)

    def test_scenarios_show_triggers_and_falsifiers(self):
        self.assertIn("trigger_conditions", self.js)
        self.assertIn("falsifiers", self.js)
        self.assertIn("反证", self.js)

    def test_probabilities_displayed(self):
        self.assertIn("probability", self.js)

    def test_stale_banner_present(self):
        self.assertIn("is_stale", self.js)
        self.assertIn("历史", self.js)

    def test_all_model_text_escaped(self):
        self.assertIn("function escapeHtml", self.js)
        for field in ("th.title", "th.summary", "link.claim"):
            self.assertIn(f"escapeHtml({field})", self.js)

    def test_causal_chain_kinds_labelled(self):
        for kind in ("trigger", "mechanism", "impact", "second_order"):
            self.assertIn(kind, self.js)

    def test_layout_conventions(self):
        self.assertIn("position: sticky", self.html)
        self.assertIn("min-height: 100vh", self.html)
        self.assertIn("@media (max-width: 640px)", self.html)

    def test_nav_includes_intel(self):
        nav = open(os.path.join(ROOT, "web", "shared-ui.js"), encoding="utf-8").read()
        self.assertIn("/intel", nav)

    def test_i18n_both_locales(self):
        i18n = open(os.path.join(ROOT, "web", "i18n.js"), encoding="utf-8").read()
        self.assertIn("intel: '情报'", i18n)
        self.assertIn("intel: 'Intelligence'", i18n)


class IntelReviewFrontendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = open(os.path.join(ROOT, "web", "intel.html"), encoding="utf-8").read()
        cls.js = open(os.path.join(ROOT, "web", "intel.js"), encoding="utf-8").read()

    def test_review_summary_slot_exists(self):
        self.assertIn("review-summary", self.html)
        self.assertIn("/api/intel/review", self.js)

    def test_outcome_labels_cover_all_states(self):
        for label in ("待验证", "已证实", "已推翻", "已过期"):
            self.assertIn(label, self.js)

    def test_review_failure_does_not_block_main_view(self):
        self.assertIn("never block the main view", self.js)


class IntelFoldingTest(unittest.TestCase):
    """Threads default collapsed; inner chain/scenarios fold separately."""

    @classmethod
    def setUpClass(cls):
        cls.js = open(os.path.join(ROOT, "web", "intel.js"), encoding="utf-8").read()
        cls.html = open(os.path.join(ROOT, "web", "intel.html"), encoding="utf-8").read()

    def test_thread_is_collapsible(self):
        self.assertIn('data-toggle="thread"', self.js)
        self.assertIn(".thread-body { display: none; }", self.html)
        self.assertIn(".thread.open > .thread-body { display: block; }", self.html)

    def test_inner_sections_fold_independently(self):
        self.assertIn('data-toggle="chain"', self.js)
        self.assertIn('data-toggle="scenarios"', self.js)

    def test_caret_rotates_when_open(self):
        self.assertIn(".thread.open > .thread-head .caret", self.html)

    def test_headers_show_counts_while_collapsed(self):
        """A collapsed thread must still tell the reader what is inside."""
        self.assertIn("环节", self.js)
        self.assertIn("情景", self.js)

    def test_keyboard_accessible(self):
        self.assertIn("tabindex", self.js)
        self.assertIn('e.key !== "Enter"', self.js.replace("'", '"'))

    def test_expand_all_button(self):
        self.assertIn("expand-all", self.html)
        self.assertIn("全部展开", self.js)

    def test_click_is_delegated(self):
        """Content re-renders on filter change, so handlers must be delegated."""
        self.assertIn("document.addEventListener('click'", self.js)


if __name__ == "__main__":
    unittest.main()