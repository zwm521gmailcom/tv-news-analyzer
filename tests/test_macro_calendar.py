"""Tests for the maintained builtin macro calendar (C1 Task 4).

The calendar exists because news alone cannot fill it: measured, only 2.2% of
recent rows carry a forward-looking cue, and recurring macro releases are
usually reported *after* they happen, not before.
"""
import os
import sys
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BJT = timezone(timedelta(hours=8))


class CalendarEntryShapeTest(unittest.TestCase):
    def test_every_entry_has_required_fields(self):
        from config.macro_calendar import CALENDAR

        self.assertTrue(CALENDAR)
        for entry in CALENDAR:
            for field in ("key", "title", "category", "importance", "region", "as_of"):
                self.assertIn(field, entry, f"{entry.get('key')} missing {field}")
            self.assertIn(entry["importance"], ("high", "medium", "low"))
            self.assertIn(entry["category"], ("macro", "policy", "market_ops"))

    def test_every_entry_declares_a_date_or_a_rule(self):
        from config.macro_calendar import CALENDAR

        for entry in CALENDAR:
            has_dates = bool(entry.get("dates"))
            has_rule = bool(entry.get("rule"))
            self.assertTrue(has_dates or has_rule,
                            f"{entry['key']} needs explicit dates or a rule")

    def test_as_of_is_a_real_date(self):
        from config.macro_calendar import CALENDAR

        for entry in CALENDAR:
            datetime.strptime(entry["as_of"], "%Y-%m-%d")

    def test_keys_are_unique(self):
        from config.macro_calendar import CALENDAR

        keys = [e["key"] for e in CALENDAR]
        self.assertEqual(len(keys), len(set(keys)))


class FixedDateExpansionTest(unittest.TestCase):
    def test_fixed_dates_expand_within_window(self):
        from config.macro_calendar import expand_calendar

        start = date(2026, 12, 1)
        end = date(2026, 12, 31)
        items = expand_calendar(start, end)
        self.assertTrue(items)
        for item in items:
            self.assertGreaterEqual(item["date"], start.isoformat())
            self.assertLessEqual(item["date"], end.isoformat())

    def test_out_of_window_dates_are_excluded(self):
        from config.macro_calendar import expand_calendar

        items = expand_calendar(date(2030, 1, 1), date(2030, 1, 2))
        self.assertEqual(items, [])

    def test_expanded_item_carries_provenance(self):
        from config.macro_calendar import expand_calendar

        items = expand_calendar(date(2026, 12, 1), date(2027, 1, 31))
        self.assertTrue(items)
        for item in items:
            self.assertEqual(item["origin"], "builtin")
            self.assertIn("as_of", item)
            self.assertIn("time_precision", item)


class RuleExpansionTest(unittest.TestCase):
    def test_first_friday_rule_resolves_correctly(self):
        from config.macro_calendar import resolve_rule

        # US nonfarm payrolls: first Friday of the month.
        out = resolve_rule({"kind": "first_weekday", "weekday": 4},
                           date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(out, ["2026-12-04"])
        self.assertEqual(date(2026, 12, 4).weekday(), 4)

    def test_nth_weekday_rule(self):
        from config.macro_calendar import resolve_rule

        out = resolve_rule({"kind": "nth_weekday", "weekday": 2, "n": 2},
                           date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(out, ["2026-12-09"])

    def test_day_of_month_rule(self):
        from config.macro_calendar import resolve_rule

        out = resolve_rule({"kind": "day_of_month", "day": 15},
                           date(2026, 12, 1), date(2027, 1, 31))
        self.assertEqual(out, ["2026-12-15", "2027-01-15"])

    def test_rule_spanning_multiple_months(self):
        from config.macro_calendar import resolve_rule

        out = resolve_rule({"kind": "first_weekday", "weekday": 4},
                           date(2026, 12, 1), date(2027, 2, 28))
        self.assertEqual(len(out), 3)

    def test_unknown_rule_kind_yields_nothing(self):
        """Never guess a date from an unrecognised rule."""
        from config.macro_calendar import resolve_rule

        self.assertEqual(resolve_rule({"kind": "made_up"},
                                      date(2026, 12, 1), date(2026, 12, 31)), [])


class StalenessTest(unittest.TestCase):
    def test_recent_as_of_does_not_need_review(self):
        from config.macro_calendar import needs_review

        today = date(2026, 11, 26)
        self.assertFalse(needs_review("2026-11-20", today))

    def test_old_as_of_needs_review(self):
        from config.macro_calendar import needs_review

        today = date(2026, 11, 26)
        self.assertTrue(needs_review("2026-01-01", today))

    def test_future_event_with_stale_as_of_is_flagged(self):
        """Macro schedules get moved; an unverified future date must be marked."""
        from config.macro_calendar import expand_calendar

        items = expand_calendar(date(2027, 6, 1), date(2027, 6, 30),
                                today=date(2026, 11, 26))
        for item in items:
            self.assertIn("needs_review", item)


class TimezoneTest(unittest.TestCase):
    def test_scheduled_at_is_shanghai_based(self):
        from config.macro_calendar import expand_calendar

        items = expand_calendar(date(2026, 12, 1), date(2026, 12, 31))
        self.assertTrue(items)
        for item in items:
            ts = item["scheduled_at"]
            local = datetime.fromtimestamp(ts, BJT)
            self.assertEqual(local.strftime("%Y-%m-%d"), item["date"])


class RuleHorizonTest(unittest.TestCase):
    """Rules must not project unverified dates into the far future."""

    def test_rules_stop_beyond_the_horizon(self):
        from config.macro_calendar import expand_calendar

        self.assertEqual(expand_calendar(date(2030, 1, 1), date(2030, 1, 31)), [])

    def test_near_term_rules_still_expand(self):
        from config.macro_calendar import expand_calendar

        items = expand_calendar(date(2026, 12, 1), date(2026, 12, 31))
        self.assertTrue(items)


class CalendarReviewStatusTest(unittest.TestCase):
    """Unverified macro schedules must be surfaced, not silently trusted."""

    def test_status_reports_as_of_and_days(self):
        from config.macro_calendar import calendar_review_status

        st = calendar_review_status(today=date(2026, 11, 28))
        self.assertIn("as_of", st)
        self.assertIn("days_since_review", st)
        self.assertIn("needs_review", st)
        self.assertIn("entries_total", st)

    def test_fresh_calendar_is_not_flagged(self):
        from config.macro_calendar import CALENDAR_AS_OF, calendar_review_status

        checked = datetime.strptime(CALENDAR_AS_OF, "%Y-%m-%d").date()
        st = calendar_review_status(today=checked)
        self.assertFalse(st["needs_review"])
        self.assertEqual(st["days_since_review"], 0)

    def test_old_calendar_is_flagged(self):
        from config.macro_calendar import CALENDAR_AS_OF, calendar_review_status

        checked = datetime.strptime(CALENDAR_AS_OF, "%Y-%m-%d").date()
        later = checked + timedelta(days=200)
        st = calendar_review_status(today=later)
        self.assertTrue(st["needs_review"], "200 days unverified must be flagged")

    def test_entries_needing_review_counted(self):
        from config.macro_calendar import calendar_review_status

        far = date(2030, 1, 1)
        st = calendar_review_status(today=far)
        self.assertGreater(st["entries_needing_review"], 0)


if __name__ == "__main__":
    unittest.main()