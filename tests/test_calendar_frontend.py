"""Frontend contract tests for the calendar page (C1 Task 5).

The honesty rules are the point: an approximate date must be visibly marked,
and an unverified schedule must not be presented as fact.
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class CalendarFrontendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = open(os.path.join(ROOT, "web", "calendar.html"), encoding="utf-8").read()
        cls.js = open(os.path.join(ROOT, "web", "calendar.js"), encoding="utf-8").read()

    def test_approx_precision_renders_a_marker(self):
        self.assertIn("time_precision === 'approx'", self.js)
        self.assertIn("约", self.js)

    def test_needs_review_renders_a_badge(self):
        self.assertIn("needs_review", self.js)
        self.assertIn("待核实", self.js)

    def test_all_dynamic_text_is_escaped(self):
        self.assertIn("function escapeHtml", self.js)
        for field in ("item.title", "item.note", "g.date"):
            self.assertIn(f"escapeHtml({field})", self.js)

    def test_verification_point_filter_exists(self):
        self.assertIn("verify-toggle", self.html)
        self.assertIn("verification_only", self.js)

    def test_past_toggle_exists(self):
        self.assertIn("past-toggle", self.html)
        self.assertIn("include_past", self.js)

    def test_window_and_filters_present(self):
        for el in ("days-select", "category-select", "region-select"):
            self.assertIn(el, self.html)

    def test_notice_explains_derived_dates(self):
        self.assertIn("规律推导", self.js)

    def test_page_has_sticky_topbar_and_min_height(self):
        self.assertIn("position: sticky", self.html)
        self.assertIn("min-height: 100vh", self.html)

    def test_narrow_width_layout_handled(self):
        self.assertIn("@media (max-width: 640px)", self.html)

    def test_no_placeholder_code_left(self):
        self.assertNotIn("placeholder removed", self.js)
        self.assertNotIn("TODO", self.js)

    def test_nav_includes_calendar(self):
        nav = open(os.path.join(ROOT, "web", "shared-ui.js"), encoding="utf-8").read()
        self.assertIn("/calendar", nav)

    def test_i18n_has_calendar_in_both_locales(self):
        i18n = open(os.path.join(ROOT, "web", "i18n.js"), encoding="utf-8").read()
        self.assertIn("calendar: '时间表'", i18n)
        self.assertIn("calendar: 'Calendar'", i18n)


class CalendarLinkageFrontendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = open(os.path.join(ROOT, "web", "calendar.html"), encoding="utf-8").read()
        cls.js = open(os.path.join(ROOT, "web", "calendar.js"), encoding="utf-8").read()

    def test_related_threads_rendered(self):
        self.assertIn("related_thread_ids", self.js)
        self.assertIn("/intel#", self.js)

    def test_linkage_condition_is_escaped(self):
        self.assertIn("escapeHtml(cond)", self.js)
        self.assertIn("escapeHtml(r.label", self.js)

    def test_verification_badge_present(self):
        self.assertIn("验证点", self.js)

    def test_linkage_styles_exist(self):
        self.assertIn(".thread-link", self.html)


if __name__ == "__main__":
    unittest.main()