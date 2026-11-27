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


if __name__ == "__main__":
    unittest.main()
