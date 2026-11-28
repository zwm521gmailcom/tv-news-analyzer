"""Tests for the topic browsing API and page (T4)."""
import asyncio
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CUTOFF = 1_795_600_000


def _seed(db_path):
    with sqlite3_connect(db_path) as conn:
        for i, (topic, title) in enumerate((
                ("crypto", "Bitcoin slides"),
                ("crypto", "Ethereum upgrade activates"),
                ("central_bank", "Fed holds rates"),
                ("commodity", "Crude inventories rise"))):
            eid = f"e{i}"
            conn.execute(
                """INSERT INTO raw_news (id, title, published, fetched_at, lang, market)
                   VALUES (?, ?, ?, ?, 'en', 'index')""",
                (f"n{i}", title, CUTOFF - 3600, CUTOFF - 3600))
            conn.execute(
                """INSERT INTO intel_event_labels
                   (event_id, title, topic, region, nature, gist, confidence,
                    source, created_at)
                   VALUES (?, ?, ?, 'US', 'fact', ?, 1.0, 'deterministic', ?)""",
                (eid, title, topic, f"{title} 的提炼", CUTOFF))
        conn.commit()


def sqlite3_connect(path):
    import sqlite3

    return sqlite3.connect(path)


class TopicsApiTest(unittest.TestCase):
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

    def test_summary_endpoint(self):
        r = self.client.get("/api/topics/summary")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["total"], 4)
        topics = {t["topic"]: t["count"] for t in d["topics"]}
        self.assertEqual(topics["crypto"], 2)

    def test_summary_sorted_by_count(self):
        d = self.client.get("/api/topics/summary").get_json()
        self.assertEqual(d["topics"][0]["topic"], "crypto")

    def test_events_endpoint_filters_by_topic(self):
        d = self.client.get("/api/topics/events?topic=crypto").get_json()
        self.assertTrue(d["ok"])
        self.assertEqual(len(d["events"]), 2)
        for e in d["events"]:
            self.assertEqual(e["topic"], "crypto")

    def test_events_endpoint_returns_all_without_filter(self):
        d = self.client.get("/api/topics/events").get_json()
        self.assertEqual(len(d["events"]), 4)

    def test_summary_carries_readable_samples(self):
        """Counting alone is useless: each topic must show what is inside."""
        d = self.client.get("/api/topics/summary").get_json()
        for t in d["topics"]:
            self.assertIn("samples", t)
        crypto = next(t for t in d["topics"] if t["topic"] == "crypto")
        self.assertTrue(crypto["samples"])
        self.assertTrue(crypto["samples"][0]["title"])

    def test_events_carry_display_and_day(self):
        d = self.client.get("/api/topics/events").get_json()
        for e in d["events"]:
            self.assertTrue(e["display"], "every event needs one readable line")
            self.assertRegex(e["day"], r"^\d{4}-\d{2}-\d{2}$")

    def test_event_carries_gist_and_title(self):
        d = self.client.get("/api/topics/events?topic=crypto").get_json()
        e = d["events"][0]
        self.assertTrue(e["gist"])
        self.assertTrue(e["title"])

    def test_display_falls_back_to_title_when_gist_missing(self):
        """Rule-classified events have no gist; the title must stand in."""
        import sqlite3

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE intel_event_labels SET gist='' WHERE topic='crypto'")
            conn.commit()
        d = self.client.get("/api/topics/events?topic=crypto").get_json()
        for e in d["events"]:
            self.assertTrue(e["display"])
            self.assertEqual(e["display"], e["title"])

    def test_unknown_topic_returns_empty_not_error(self):
        d = self.client.get("/api/topics/events?topic=nonexistent").get_json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["events"], [])

    def test_limit_respected(self):
        d = self.client.get("/api/topics/events?limit=1").get_json()
        self.assertLessEqual(len(d["events"]), 1)

    def test_topics_page_serves(self):
        self.assertEqual(self.client.get("/topics").status_code, 200)

    def test_read_only(self):
        import sqlite3

        with sqlite3.connect(self.db_path) as conn:
            before = conn.execute("SELECT COUNT(*) FROM intel_event_labels").fetchone()[0]
        self.client.get("/api/topics/summary")
        self.client.get("/api/topics/events")
        with sqlite3.connect(self.db_path) as conn:
            after = conn.execute("SELECT COUNT(*) FROM intel_event_labels").fetchone()[0]
        self.assertEqual(before, after)

    def test_no_credentials_leak(self):
        raw = self.client.get("/api/topics/summary").get_data(as_text=True)
        for needle in ("DASHSCOPE", "sk-"):
            self.assertNotIn(needle, raw)


class TopicsFrontendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = open(os.path.join(ROOT, "web", "topics.html"), encoding="utf-8").read()
        cls.js = open(os.path.join(ROOT, "web", "topics.js"), encoding="utf-8").read()

    def test_topic_labels_are_chinese(self):
        for label in ("加密", "央行", "商品", "宏观"):
            self.assertIn(label, self.js)

    def test_card_shows_samples_not_just_numbers(self):
        self.assertIn("sampleText", self.js)
        self.assertIn("samples", self.js)

    def test_detail_view_groups_by_day(self):
        self.assertIn("byDay", self.js)
        self.assertIn("day-head", self.html)

    def test_all_text_escaped(self):
        self.assertIn("function escapeHtml", self.js)
        self.assertIn("escapeHtml(text)", self.js)      # card samples
        self.assertIn("escapeHtml(e.title", self.js)    # detail titles
        self.assertIn("escapeHtml(e.display", self.js)  # detail lines

    def test_layout_conventions(self):
        self.assertIn("position: sticky", self.html)
        self.assertIn("min-height: 100vh", self.html)
        self.assertIn("@media (max-width: 640px)", self.html)

    def test_nav_and_i18n(self):
        nav = open(os.path.join(ROOT, "web", "shared-ui.js"), encoding="utf-8").read()
        self.assertIn("/topics", nav)
        i18n = open(os.path.join(ROOT, "web", "i18n.js"), encoding="utf-8").read()
        self.assertIn("topics: '话题'", i18n)
        self.assertIn("topics: 'Topics'", i18n)

    def test_empty_state_handled(self):
        self.assertIn("暂无", self.js)


class TopicDigestApiTest(unittest.TestCase):
    def setUp(self):
        import asyncio
        import sqlite3
        import tempfile

        from config import settings
        from db.database import init_db
        import web.server as server

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        server._settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """INSERT INTO intel_topic_digest
                   (window_hours, topic, headline, points, event_count, generated_at)
                   VALUES (6, 'crypto', '加密承压', ?, 409, 1795600000)""",
                ('["比特币下跌","ETF流出"]',))
            conn.execute(
                """INSERT INTO intel_topic_digest
                   (window_hours, topic, headline, points, event_count, generated_at)
                   VALUES (24, 'crypto', '24h 视角', ?, 999, 1795600000)""",
                ('["长期要点"]',))
            conn.commit()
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

    def test_digest_endpoint(self):
        d = self.client.get("/api/topics/digest?window=6").get_json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["window"], 6)
        self.assertEqual(d["digests"][0]["headline"], "加密承压")
        self.assertEqual(d["digests"][0]["label"], "加密")
        self.assertEqual(len(d["digests"][0]["points"]), 2)

    def test_window_isolated(self):
        d = self.client.get("/api/topics/digest?window=24").get_json()
        self.assertEqual(d["digests"][0]["headline"], "24h 视角")

    def test_invalid_window_falls_back(self):
        d = self.client.get("/api/topics/digest?window=999").get_json()
        self.assertEqual(d["window"], 6)

    def test_empty_is_ok(self):
        d = self.client.get("/api/topics/digest?window=12").get_json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["digests"], [])

    def test_sorted_by_volume(self):
        d = self.client.get("/api/topics/digest?window=6").get_json()
        counts = [x["event_count"] for x in d["digests"]]
        self.assertEqual(counts, sorted(counts, reverse=True))


class TopicsDigestFrontendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = open(os.path.join(ROOT, "web", "topics.html"), encoding="utf-8").read()
        cls.js = open(os.path.join(ROOT, "web", "topics.js"), encoding="utf-8").read()

    def test_digest_section_present(self):
        self.assertIn("digest-list", self.html)
        self.assertIn("/api/topics/digest", self.js)

    def test_window_switcher(self):
        for w in ("6", "12", "24"):
            self.assertIn(f'data-window="{w}"', self.html)

    def test_digest_text_escaped(self):
        self.assertIn("escapeHtml(d.headline)", self.js)
        self.assertIn("escapeHtml(p)", self.js)

    def test_cards_are_compact(self):
        self.assertIn("minmax(240px", self.html, "cards should be narrower now")


if __name__ == "__main__":
    unittest.main()