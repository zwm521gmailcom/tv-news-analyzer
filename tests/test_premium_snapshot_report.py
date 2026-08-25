"""Tests for the expanded premium snapshot run report."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class PremiumSnapshotReportTest(unittest.TestCase):
    def test_report_separates_complete_partial_and_skipped_assets(self):
        from scripts.build_premium_snapshot import build_snapshot_report

        results = [
            {"ticker": "A", "category": "energy", "ma_500": 100},
            {"ticker": "B", "category": "crypto", "ma_500": None, "premium_pct_ma200": 2},
        ]
        report = build_snapshot_report(
            configured_count=4,
            unique_count=3,
            results=results,
            skipped=["C"],
        )
        self.assertEqual(report["configured_count"], 4)
        self.assertEqual(report["unique_count"], 3)
        self.assertEqual(report["fetched_count"], 2)
        self.assertEqual(report["complete_500d_count"], 1)
        self.assertEqual(report["partial_count"], 1)
        self.assertEqual(report["skipped_count"], 1)
        self.assertEqual(report["category_counts"], {"energy": 1, "crypto": 1})


if __name__ == "__main__":
    unittest.main()
