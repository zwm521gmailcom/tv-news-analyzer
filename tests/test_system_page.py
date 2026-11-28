"""Contract tests for the /system page job list and intel status panel."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SystemJobListTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = open(os.path.join(ROOT, "web", "system.js"), encoding="utf-8").read()
        cls.html = open(os.path.join(ROOT, "web", "system.html"), encoding="utf-8").read()

    def test_no_reference_to_removed_ai_cleanup(self):
        """The AI modules are gone and db_cleanup.py does not exist."""
        self.assertNotIn("db_cleanup", self.js)
        self.assertNotIn("清理 AI 残留", self.js)

    def test_no_deletion_automation_listed(self):
        """'Never delete data' is a project red line: purge must not be a goal."""
        self.assertNotIn("30 天清理", self.js)

    def test_intel_pipeline_is_visible(self):
        for name in ("事件聚类与打分", "话题分类", "事件全景注入", "宏观日历展开",
                     "情景过期标记", "叙事推演"):
            self.assertIn(name, self.js, name)

    def test_every_status_has_a_label(self):
        """An unmapped status renders the raw word (e.g. 'semi') to the user."""
        labels_block = re.search(r"const labels = \{(.*?)\};", self.js, re.S).group(1)
        declared = set(re.findall(r"(\w+):\s*t\(", labels_block))
        used = set(re.findall(r"status: '([a-z_]+)'", self.js))
        missing = used - declared
        self.assertFalse(missing, f"statuses without a label: {missing}")

    def test_status_has_css(self):
        for status in ("active", "partial", "manual", "missing"):
            self.assertIn(f".logic-status.{status}", self.html, status)

    def test_intel_auto_panel_present(self):
        for el in ("intelAutoEnabled", "intelAutoLastAt", "intelAutoStatus"):
            self.assertIn(el, self.html, el)


class AiStatusChannelTest(unittest.TestCase):
    """The page must report the channel actually in use, not a retired one."""

    def setUp(self):
        import asyncio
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

    def test_reports_qianwen_not_minimax(self):
        d = self.client.get("/api/system/ai_status").get_json()
        self.assertEqual(d["provider"], "Qianwen Token Plan")
        self.assertIn("flash", d["model"])
        self.assertNotEqual(d["provider"], "MiniMax")

    def test_retired_channel_is_labelled(self):
        d = self.client.get("/api/system/ai_status").get_json()
        self.assertIn("legacy", d)
        self.assertEqual(d["legacy"]["provider"], "MiniMax")
        self.assertEqual(d["legacy"]["status"], "retired")

    def test_key_never_exposed(self):
        raw = self.client.get("/api/system/ai_status").get_data(as_text=True)
        self.assertNotIn("DASHSCOPE_API_KEY=", raw)
        import re
        self.assertIsNone(re.search(r"sk-[A-Za-z0-9]{20,}", raw))

    def test_frontend_renders_legacy_note(self):
        js = open(os.path.join(ROOT, "web", "system.js"), encoding="utf-8").read()
        self.assertIn("aiLegacy", js)
        self.assertIn("已退役", js)


class BackupDescriptionTest(unittest.TestCase):
    def test_retention_is_not_claimed(self):
        """Backups are never auto-deleted; claiming '7 day retention' is wrong."""
        js = open(os.path.join(ROOT, "web", "system.js"), encoding="utf-8").read()
        self.assertNotIn("自动清理过期", js)
        self.assertIn("永不自动删除", js)


if __name__ == "__main__":
    unittest.main()
